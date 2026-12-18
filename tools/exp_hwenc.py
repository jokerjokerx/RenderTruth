#!/usr/bin/env python3
"""RenderTruth experiment 07: hardware vs software encoding at a fixed bitrate.

Run from the repository root:
  python tools/exp_hwenc.py --gen-source
  python tools/exp_hwenc.py --encoder libx264 --bitrate 6M --out results/demo/hwenc_sw_h264.json
  python tools/exp_hwenc.py --encoder h264_nvenc --bitrate 6M --out results/demo/hwenc_nvenc_h264.json
  python tools/exp_hwenc.py --compare results/demo --out results/demo/hwenc_comparison.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import ROOT, exe, sha256_file
from analyze import probe_summary
from record import gpu_string

HW_DIR = ROOT / "assets" / "hwenc"
SOURCE = HW_DIR / "source.mp4"
ENCODE_DIR = HW_DIR / "encodes"
SRC_W = 1920
SRC_H = 1080
SRC_FPS = 30
SRC_FRAMES = 80
SRC_SEED = 20261216
SRC_CRF = 4


def relpath(path) -> str:
    p = Path(path)
    try:
        return p.resolve().relative_to(ROOT.resolve()).as_posix()
    except Exception:
        return str(p)


def ffmpeg_exe() -> str:
    return exe("ffmpeg")


def ffmpeg_version_line() -> str:
    try:
        p = subprocess.run([ffmpeg_exe(), "-hide_banner", "-version"],
                           capture_output=True, timeout=30)
        lines = p.stdout.decode(errors="replace").splitlines()
        return lines[0] if lines else ""
    except Exception:
        return ""


def nvidia_info() -> list[str]:
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            capture_output=True, timeout=20)
        if p.returncode == 0:
            out = p.stdout.decode(errors="replace")
            return [x.strip() for x in out.splitlines() if x.strip()]
    except Exception:
        pass
    return []


def _shape_specs():
    rng = np.random.default_rng(SRC_SEED ^ 0x51A7)
    specs = []
    kinds = ("rect", "circle", "line")
    for k in range(30):
        kind = kinds[k % 3]
        color = tuple(int(v) for v in rng.integers(20, 256, 3))
        bx = float(rng.uniform(0, SRC_W))
        by = float(rng.uniform(0, SRC_H))
        vx = float(rng.uniform(-9.0, 9.0))
        vy = float(rng.uniform(-7.0, 7.0))
        if kind == "rect":
            geom = {"w": int(rng.integers(30, 240)),
                    "h": int(rng.integers(24, 180)),
                    "fill": bool(k % 5 not in (0, 1))}
        elif kind == "circle":
            geom = {"r": int(rng.integers(12, 110)),
                    "fill": bool(k % 4 != 0)}
        else:
            geom = {"length": float(rng.uniform(80.0, 420.0)),
                    "angle": float(rng.uniform(0.0, math.pi)),
                    "thick": int(rng.integers(2, 12))}
        specs.append({"kind": kind, "color": color, "bx": bx, "by": by,
                      "vx": vx, "vy": vy, "geom": geom})
    return specs


_SHAPES = _shape_specs()
_X = np.linspace(0.0, 1.0, SRC_W, dtype=np.float32)[None, :]
_Y = np.linspace(0.0, 1.0, SRC_H, dtype=np.float32)[:, None]
_CHK_Y, _CHK_X = np.mgrid[0:192, 0:320]
_ZP_R2 = ((np.arange(384, dtype=np.float32)[:, None] - 191.5) ** 2
          + (np.arange(384, dtype=np.float32)[None, :] - 191.5) ** 2)
_ZP_LAMBDA = 191.5 / 0.42
_ZP_BASE = math.pi * _ZP_R2 / _ZP_LAMBDA


def make_frame(i: int) -> np.ndarray:
    import cv2

    u = i / SRC_FRAMES
    img = np.empty((SRC_H, SRC_W, 3), dtype=np.float32)
    img[..., 0] = 25 + 165 * _X + 35 * np.sin(2 * math.pi * (_Y * 1.5 + 0.5 * u))
    img[..., 1] = 30 + 105 * _Y + 40 * np.cos(2 * math.pi * (_X * 1.25 - 0.5 * u))
    img[..., 2] = 60 + 110 * (1.0 - 0.5 * (_X + _Y)) + 45 * np.sin(2 * math.pi * (_X * 0.75 + _Y * 0.5 + u))
    img = np.clip(img, 0.0, 255.0).astype(np.uint8)

    chk = (((_CHK_X + 2 * i) // 4 + (_CHK_Y + i // 2) // 4) & 1).astype(np.uint8)
    chk = (chk * 225 + 15).astype(np.uint8)
    img[140:332, 140:460] = chk[..., None]

    zp = (128.0 + 108.0 * np.cos(_ZP_BASE + 2 * math.pi * 0.25 * u)).astype(np.uint8)
    img[110:494, 1500:1884] = zp[..., None]

    margin = 200
    span_x = SRC_W + 2 * margin
    span_y = SRC_H + 2 * margin
    for s in _SHAPES:
        x = int(round(s["bx"] + s["vx"] * i)) % span_x - margin
        y = int(round(s["by"] + s["vy"] * i)) % span_y - margin
        col = s["color"]
        g = s["geom"]
        if s["kind"] == "rect":
            thick = -1 if g["fill"] else 4
            cv2.rectangle(img, (x, y), (x + g["w"], y + g["h"]), col, thick)
        elif s["kind"] == "circle":
            thick = -1 if g["fill"] else 4
            cv2.circle(img, (x, y), g["r"], col, thick, lineType=cv2.LINE_AA)
        else:
            dx = int(round(g["length"] * math.cos(g["angle"])))
            dy = int(round(g["length"] * math.sin(g["angle"])))
            cv2.line(img, (x, y), (x + dx, y + dy), col, g["thick"], lineType=cv2.LINE_AA)

    cv2.rectangle(img, (80, 940), (860, 1062), (0, 0, 0), -1)
    cv2.putText(img, f"RT HWENC f{i:03d}", (100, 1000), cv2.FONT_HERSHEY_SIMPLEX,
                1.3, (255, 255, 255), 3, cv2.LINE_AA)
    cv2.putText(img, "1920x1080 | 30fps | 80 frames", (100, 1044),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 235, 60), 2, cv2.LINE_AA)

    rng = np.random.default_rng(SRC_SEED + 1000 + i)
    noise = rng.normal(0.0, 6.0, (SRC_H, SRC_W, 1)).astype(np.float32)
    out = np.clip(img.astype(np.float32) + noise, 0.0, 255.0).astype(np.uint8)
    return out


def generate_source(force: bool = False, crf: int = SRC_CRF) -> dict:
    if SOURCE.exists() and not force:
        return {"generated": False, "path": relpath(SOURCE)}
    HW_DIR.mkdir(parents=True, exist_ok=True)
    out_rel = relpath(SOURCE)
    err_rel = "assets/hwenc/.gen_source.err"
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SRC_W}x{SRC_H}",
        "-r", str(SRC_FPS), "-i", "-",
        "-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt709:out_range=limited,format=yuv420p",
        "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-g", "60",
        "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
        "-color_trc", "bt709", "-color_range", "tv", "-movflags", "+faststart",
        out_rel,
    ]
    err_path = ROOT / err_rel
    with open(err_path, "wb") as ef:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=ef, cwd=str(ROOT))
        try:
            for i in range(SRC_FRAMES):
                p.stdin.write(make_frame(i).tobytes())
        except BrokenPipeError:
            pass
        finally:
            try:
                p.stdin.close()
            except Exception:
                pass
        rc = p.wait()
    if rc != 0:
        msg = err_path.read_text(encoding="utf-8", errors="replace")
        raise SystemExit("source generation failed:\n" + msg)
    err_path.unlink(missing_ok=True)
    return {"generated": True, "path": out_rel}


def encoder_probe(encoder: str) -> dict:
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-f", "lavfi", "-i", "testsrc=duration=0.1:size=1280x720:rate=30",
        "-c:v", encoder, "-f", "null", "-",
    ]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=120)
    except Exception as e:
        return {"ok": False, "probe_cmd": " ".join(cmd), "returncode": None,
                "error": f"{type(e).__name__} : {e}"}
    err = p.stderr.decode(errors="replace").strip()
    ok = p.returncode == 0 and not err
    return {"ok": bool(ok), "probe_cmd": " ".join(cmd),
            "returncode": p.returncode, "error": err[-2000:]}


def parse_rate(text: str) -> int:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKmMgG]?)\s*", text)
    if not m:
        raise ValueError("bad bitrate: " + repr(text))
    unit = {"": 1, "k": 1000, "m": 1000000, "g": 1000000000}[m.group(2).lower()]
    return int(round(float(m.group(1)) * unit))


def default_preset(encoder: str) -> str:
    e = encoder.lower()
    if e.startswith("lib"):
        return "medium"
    if e.endswith("_nvenc"):
        return "p4"
    if e.endswith("_qsv"):
        return "medium"
    if e.endswith("_amf"):
        return "quality"
    return "medium"


def codec_of(encoder: str) -> str:
    e = encoder.lower()
    return "hevc" if ("265" in e or "hevc" in e) else "h264"


def build_encode_cmd(encoder: str, source_rel: str, out_rel: str,
                     bitrate_label: str, bps: int, preset: str | None = None,
                     rc: str | None = None):
    e = encoder.lower()
    nvenc = e.endswith("_nvenc")
    preset = preset or default_preset(e)
    rc_mode = (rc or "vbr").lower()
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-i", source_rel, "-map", "0:v:0", "-an", "-sn", "-dn", "-c:v", e,
    ]
    if e.endswith("_amf"):
        cmd += ["-quality", preset]
    else:
        cmd += ["-preset", preset]
    cmd += ["-b:v", bitrate_label, "-maxrate", bitrate_label,
            "-bufsize", str(bps * 2)]
    if nvenc:
        cmd += ["-rc", rc_mode, "-tune", "hq"]
        if rc_mode == "cbr":
            cmd += ["-minrate", bitrate_label]
    cmd += ["-g", "250", "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", "-color_range", "tv"]
    if codec_of(e) == "hevc":
        cmd += ["-tag:v", "hvc1"]
    cmd += ["-movflags", "+faststart", out_rel]
    settings = {
        "preset": preset,
        "rate_control": rc_mode if nvenc else "vbv_abr",
        "gop": 250,
        "pix_fmt": "yuv420p",
        "color": "bt709/tv",
        "maxrate": bitrate_label,
        "bufsize_bits": bps * 2,
        "tune": "hq" if nvenc else None,
    }
    return cmd, settings


def encode_timed(cmd: list[str], repeat: int = 3, timeout: int = 600) -> list[float]:
    runs: list[float] = []
    for _ in range(max(1, repeat)):
        t0 = time.perf_counter()
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(ROOT))
        dt = time.perf_counter() - t0
        if p.returncode != 0:
            raise RuntimeError("ffmpeg encode failed:\n"
                               + p.stderr.decode(errors="replace")[-2000:])
        runs.append(round(dt, 4))
    return runs


def _parse_num(s: str):
    return None if s.lower() == "inf" else float(s)


def measure_vmaf(export_rel: str, source_rel: str) -> dict:
    log_rel = f"assets/hwenc/_vmaf_{os.getpid()}_{int(time.time() * 1000)}.json"
    log_path = ROOT / log_rel
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", export_rel, "-i", source_rel,
        "-lavfi", f"[0:v][1:v]libvmaf=log_fmt=json:log_path={log_rel}:n_threads=8",
        "-f", "null", "-",
    ]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=600, cwd=str(ROOT))
        if p.returncode != 0:
            raise RuntimeError("libvmaf failed:\n" + p.stderr.decode(errors="replace")[-2000:])
        data = json.loads(log_path.read_text(encoding="utf-8"))
    finally:
        try:
            log_path.unlink(missing_ok=True)
        except Exception:
            pass
    pooled = data.get("pooled_metrics", {}).get("vmaf", {})
    out = {}
    for k in ("min", "max", "mean", "harmonic_mean"):
        if k in pooled:
            out[k] = round(float(pooled[k]), 4)
    out["frames"] = len(data.get("frames", []))
    out["model"] = "vmaf_v0.6.1"
    return out


def measure_psnr(export_rel: str, source_rel: str) -> dict:
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", export_rel, "-i", source_rel,
        "-lavfi", "[0:v][1:v]psnr", "-f", "null", "-",
    ]
    p = subprocess.run(cmd, capture_output=True, timeout=600, cwd=str(ROOT))
    if p.returncode != 0:
        raise RuntimeError("psnr failed:\n" + p.stderr.decode(errors="replace")[-2000:])
    txt = p.stderr.decode(errors="replace")
    m = re.search(r"PSNR y:(\S+) u:(\S+) v:(\S+) average:(\S+) min:(\S+) max:(\S+)", txt)
    if not m:
        raise RuntimeError("cannot parse psnr summary:\n" + txt[-4000:])
    keys = ("psnr_y_db", "psnr_u_db", "psnr_v_db", "psnr_avg_db", "psnr_min_db", "psnr_max_db")
    return dict(zip(keys, (_parse_num(x) for x in m.groups())))


def measure_ssim(export_rel: str, source_rel: str) -> dict:
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", export_rel, "-i", source_rel,
        "-lavfi", "[0:v][1:v]ssim", "-f", "null", "-",
    ]
    p = subprocess.run(cmd, capture_output=True, timeout=600, cwd=str(ROOT))
    if p.returncode != 0:
        raise RuntimeError("ssim failed:\n" + p.stderr.decode(errors="replace")[-2000:])
    txt = p.stderr.decode(errors="replace")
    m = re.search(r"SSIM Y:(\S+) \((\S+)\) U:(\S+) \((\S+)\) V:(\S+) \((\S+)\) All:(\S+) \((\S+)\)", txt)
    if not m:
        raise RuntimeError("cannot parse ssim summary:\n" + txt[-4000:])
    keys = ("ssim_y", "ssim_y_db", "ssim_u", "ssim_u_db", "ssim_v", "ssim_v_db",
            "ssim_all", "ssim_all_db")
    return dict(zip(keys, (_parse_num(x) for x in m.groups())))


def ffmpeg_version_short() -> str:
    line = ffmpeg_version_line()
    m = re.search(r"ffmpeg version (\S+)", line)
    return m.group(1) if m else line


def _default_video_out(encoder: str, bitrate_label: str, preset: str | None,
                       rc: str | None) -> str:
    e = encoder.lower()
    p = (preset or default_preset(e)).replace(" ", "")
    r = f"_{rc.lower()}" if (e.endswith("_nvenc") and rc) else ""
    return f"assets/hwenc/encodes/hwenc_{e}_{bitrate_label}_{p}{r}.mp4"


def run_experiment(encoder: str, bitrate_label: str, out_path, source_path=None,
                   video_out=None, preset: str | None = None, rc: str | None = None,
                   repeat: int = 3, notes: str = "") -> dict:
    source = Path(source_path) if source_path else SOURCE
    if not source.is_absolute():
        source = ROOT / source
    if not source.exists():
        generate_source()
    source_rel = relpath(source)
    bps = parse_rate(bitrate_label)
    codec = codec_of(encoder)
    now = datetime.datetime.now().astimezone()
    rid = f"{now:%Y%m%d-%H%M%S}_hwenc_{encoder}_{bitrate_label}"
    machine = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "gpu": gpu_string(),
        "nvidia_smi": nvidia_info(),
        "ffmpeg": ffmpeg_version_line(),
    }
    out_p = Path(out_path)
    if not out_p.is_absolute():
        out_p = ROOT / out_p
    out_p.parent.mkdir(parents=True, exist_ok=True)
    probe_result = encoder_probe(encoder)
    if not probe_result["ok"]:
        reason = ("encoder probe failed: "
                  + (probe_result.get("error") or f"exit {probe_result.get('returncode')}"))
        rec = {
            "schema": 1,
            "id": rid,
            "captured_at": now.isoformat(timespec="seconds"),
            "experiment": "hwenc",
            "skipped": True,
            "reason": reason,
            "app": {"name": f"ffmpeg ({encoder})", "version": ffmpeg_version_short(),
                    "export_params": ""},
            "machine": machine,
            "input": {"file": source_rel, "sha256": sha256_file(str(source))},
            "export": None,
            "metrics": {"encoder": encoder, "target_bitrate": bitrate_label,
                        "encoder_probe": probe_result},
            "notes": notes,
        }
        out_p.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"written": str(out_p), "skipped": True, "reason": reason},
                         ensure_ascii=False))
        return rec

    if video_out:
        vid = Path(video_out)
        if not vid.is_absolute():
            vid = ROOT / vid
    else:
        vid = ROOT / _default_video_out(encoder, bitrate_label, preset, rc)
    vid.parent.mkdir(parents=True, exist_ok=True)
    out_rel = relpath(vid)
    cmd, settings = build_encode_cmd(encoder, source_rel, out_rel, bitrate_label, bps,
                                     preset=preset, rc=rc)
    runs = encode_timed(cmd, repeat=repeat)
    encode_seconds = statistics.median(runs)
    if not vid.exists():
        raise RuntimeError("encoder reported success but output file is missing: " + str(vid))

    vmaf = measure_vmaf(out_rel, source_rel)
    psnr = measure_psnr(out_rel, source_rel)
    ssim = measure_ssim(out_rel, source_rel)
    export_probe = probe_summary(vid)
    duration = float(export_probe.get("duration") or 0.0)
    size_bytes = vid.stat().st_size
    if export_probe.get("bit_rate"):
        actual_bps = int(export_probe["bit_rate"])
    elif duration:
        actual_bps = int(round(size_bytes * 8 / duration))
    else:
        actual_bps = 0
    vmaf_mean = vmaf.get("mean")
    psnr_avg = psnr.get("psnr_avg_db")
    signals = {
        "actual_bitrate_within_10pct": abs(actual_bps - bps) <= 0.10 * bps,
        "psnr_avg_ge_35db": bool(psnr_avg is None or psnr_avg >= 35.0),
    }
    if vmaf_mean is not None and math.isfinite(vmaf_mean):
        signals["vmaf_ge_90"] = vmaf_mean >= 90.0
    metrics = {
        "encoder": encoder,
        "codec": codec,
        "target_bitrate": bitrate_label,
        "target_bitrate_bps": bps,
        "settings": settings,
        "ffmpeg_command": cmd,
        "encoder_probe": probe_result,
        "actual_bitrate_bps": actual_bps,
        "actual_bitrate_mbps": round(actual_bps / 1e6, 3),
        "container_bitrate_mbps": round(size_bytes * 8 / duration / 1e6, 3) if duration else None,
        "size_bytes": size_bytes,
        "encode_seconds_runs": runs,
        "encode_seconds": round(encode_seconds, 4),
        "encode_fps": round(SRC_FRAMES / encode_seconds, 2) if encode_seconds else None,
        "realtime_multiple": round((SRC_FRAMES / SRC_FPS) / encode_seconds, 2) if encode_seconds else None,
        "vmaf": vmaf,
        "psnr": psnr,
        "ssim": ssim,
        "signals": signals,
    }
    export_params = (f"{codec} / {bitrate_label} / preset={settings['preset']} / "
                     f"rc={settings['rate_control']} / gop=250 / yuv420p bt709 tv")
    rec = {
        "schema": 1,
        "id": rid,
        "captured_at": now.isoformat(timespec="seconds"),
        "experiment": "hwenc",
        "app": {"name": f"ffmpeg ({encoder})", "version": ffmpeg_version_short(),
                "export_params": export_params},
        "machine": machine,
        "input": {"file": source_rel, "sha256": sha256_file(str(source))},
        "export": {"file": out_rel, "sha256": sha256_file(str(vid)), "probe": export_probe},
        "metrics": metrics,
        "notes": notes,
    }
    out_p.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"written": str(out_p), "encoder": encoder, "skipped": False,
                      "vmaf_mean": vmaf_mean, "psnr_avg_db": psnr_avg,
                      "actual_bitrate_mbps": metrics["actual_bitrate_mbps"],
                      "encode_seconds": metrics["encode_seconds"], "size_bytes": size_bytes},
                     ensure_ascii=False))
    return rec


def compare_records(directory, out_path=None) -> dict:
    d = Path(directory)
    if not d.is_absolute():
        d = ROOT / d
    rows = []
    for f in sorted(d.glob("hwenc_*.json")):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if r.get("experiment") != "hwenc" or r.get("skipped"):
            continue
        m = r.get("metrics", {})
        if not m.get("vmaf"):
            continue
        rows.append({
            "file": relpath(f),
            "encoder": m.get("encoder"),
            "codec": m.get("codec"),
            "target_bitrate_bps": m.get("target_bitrate_bps"),
            "preset": (m.get("settings") or {}).get("preset"),
            "actual_bitrate_mbps": m.get("actual_bitrate_mbps"),
            "size_bytes": m.get("size_bytes"),
            "vmaf_mean": m["vmaf"].get("mean"),
            "psnr_avg_db": m["psnr"].get("psnr_avg_db"),
            "ssim_all": m["ssim"].get("ssim_all"),
            "encode_seconds": m.get("encode_seconds"),
            "encode_fps": m.get("encode_fps"),
        })
    groups = {}
    for row in rows:
        key = (row["codec"], row["target_bitrate_bps"])
        groups.setdefault(key, []).append(row)
    comparisons = []
    for (codec, bps), grp in sorted(groups.items()):
        base = None
        for r in grp:
            enc = (r.get("encoder") or "").lower()
            if enc.startswith("lib"):
                if base is None or (r.get("preset") == "medium" and base.get("preset") != "medium"):
                    base = r
        if base is None:
            continue
        for r in grp:
            if r is base:
                continue
            size_b = base.get("size_bytes")
            size_c = r.get("size_bytes")
            size_pct = (None if not size_b or size_c is None
                        else round((size_c - size_b) / size_b * 100.0, 3))
            es = r.get("encode_seconds")
            bes = base.get("encode_seconds")
            speedup = None if not es or not bes else round(bes / es, 3)
            comparisons.append({
                "codec": codec,
                "target_bitrate_bps": bps,
                "baseline_encoder": base.get("encoder"),
                "baseline_preset": base.get("preset"),
                "candidate_encoder": r.get("encoder"),
                "candidate_preset": r.get("preset"),
                "vmaf_delta_vs_baseline": _delta(r.get("vmaf_mean"), base.get("vmaf_mean")),
                "psnr_avg_db_delta_vs_baseline": _delta(r.get("psnr_avg_db"), base.get("psnr_avg_db")),
                "ssim_all_delta_vs_baseline": _delta(r.get("ssim_all"), base.get("ssim_all")),
                "size_pct_vs_baseline": size_pct,
                "speedup_baseline_over_candidate": speedup,
                "baseline_encode_seconds": bes,
                "candidate_encode_seconds": es,
            })
    summary = {
        "schema": 1,
        "experiment": "hwenc_compare",
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "rows": rows,
        "comparisons": comparisons,
    }
    if out_path:
        op = Path(out_path)
        if not op.is_absolute():
            op = ROOT / op
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def _delta(a, b):
    return None if a is None or b is None else round(a - b, 4)


def main():
    ap = argparse.ArgumentParser(description="RenderTruth hwenc experiment")
    ap.add_argument("--gen-source", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--encoder")
    ap.add_argument("--bitrate", default="6M")
    ap.add_argument("--out")
    ap.add_argument("--source", default=None)
    ap.add_argument("--video-out", default=None)
    ap.add_argument("--preset", default=None)
    ap.add_argument("--rc", default=None)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--notes", default="")
    ap.add_argument("--compare", default=None)
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if a.gen_source:
        print(json.dumps(generate_source(force=a.force), ensure_ascii=False))
        return
    if a.compare:
        summary = compare_records(a.compare, a.out)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    if not a.encoder:
        ap.error("--encoder is required unless --gen-source or --compare is used")
    out_path = a.out
    if not out_path:
        out_path = str(ROOT / "results" / "hwenc" / f"hwenc_{a.encoder}_{a.bitrate}.json")
    run_experiment(a.encoder, a.bitrate, out_path, source_path=a.source,
                   video_out=a.video_out, preset=a.preset, rc=a.rc,
                   repeat=a.repeat, notes=a.notes)


if __name__ == "__main__":
    main()
