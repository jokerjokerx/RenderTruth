#!/usr/bin/env python3
"""RenderTruth experiment 06: multi-generation re-encode loss (multigen).

Pipeline:
  1. deterministic 1280x720 / 30fps / 2s source -> assets/multigen/source.mp4
     (libx264 crf 8, yuv420p, bt709, limited range; gradient + temporal noise
      + colour bars + moving white marker + clean vertical ramp ROI)
  2. generation k = libx264 crf encode of generation k-1 (gen 0 = source)
  3. every generation is measured against the source with ffmpeg psnr, ssim
     and libvmaf, and against the previous generation.

Default chain run:
  python tools/exp_multigen.py --generations 10 --crf 20
Clean reference run:
  python tools/exp_multigen.py --generations 1 --crf 15 --tag clean \
      --out results/demo/multigen_clean.json

Output JSON mirrors tools/record.py (schema 1); per-generation arrays live in
metrics.generations.
"""
from __future__ import annotations

import argparse
import datetime
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import ASSETS, RESULTS, ROOT, exe, sha256_file
from analyze import probe_summary
from gen_assets import write_clip
from record import gpu_string

# ---------------- deterministic source parameters ----------------

SRC_W, SRC_H, SRC_FPS, SRC_FRAMES = 1280, 720, 30, 60
SRC_SEED = 20261216
SRC_CRF = 8
SRC_GOP = 60

# clean, noise-free vertical ramp ROI: (x0, x1, y0, y1)
RAMP = (1040, 1260, 160, 560)
BARS = [
    (235, 235, 235), (235, 235, 16), (16, 235, 235), (16, 235, 16),
    (235, 16, 235), (235, 16, 16), (16, 16, 235), (16, 16, 16),
]
MARKER = 80

# thresholds (calibrated against the source / clean baseline, see specs/06-multigen.md)
PSNR_DROP_DB = 0.5
VMAF_DROP_POINTS = 2.0
BITRATE_INFLATION_RATIO = 1.20
BANDING_RATIO = 1.4


# ---------------- deterministic source ----------------

def source_frames():
    """Yield 60 deterministic (720, 1280, 3) uint8 frames."""
    rng = np.random.default_rng(SRC_SEED)
    yy = np.linspace(0.0, 1.0, SRC_H, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, SRC_W, dtype=np.float32)[None, :]
    x0, x1, y0, y1 = RAMP
    ramp = 32.0 + 200.0 * np.linspace(0.0, 1.0, y1 - y0, dtype=np.float32)
    bar_h = 120
    bar_w = SRC_W // len(BARS)
    for n in range(SRC_FRAMES):
        t = n / SRC_FRAMES
        base = 20.0 + 190.0 * (0.62 * yy + 0.38 * xx) + 10.0 * np.sin(2 * np.pi * (t + 1.5 * xx))
        img = np.repeat(base[..., None], 3, axis=2)
        img = img + rng.normal(0.0, 8.0, (SRC_H, SRC_W)).astype(np.float32)[..., None]
        mx = 40 + (n * 17) % 820
        img[30:30 + MARKER, mx:mx + MARKER] = (235.0, 235.0, 235.0)
        for i, rgb in enumerate(BARS):
            img[580:580 + bar_h, i * bar_w:(i + 1) * bar_w] = rgb
        img[y0:y1, x0:x1] = ramp[:, None, None]
        yield np.clip(np.rint(img), 0, 255).astype(np.uint8)


def ensure_source(path: Path, force: bool, log):
    if force or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        log(f"[source] generating deterministic source -> {path}")
        write_clip(path, source_frames(), SRC_W, SRC_H, SRC_FPS, crf=SRC_CRF, gop=SRC_GOP)
        log("[source] done")
    else:
        log(f"[source] reusing {path}")


# ---------------- re-encode ----------------

def reencode(src: Path, dst: Path, crf: int, preset: str, gop: int):
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        exe("ffmpeg"), "-y", "-loglevel", "error", "-nostdin",
        "-i", str(src), "-map_metadata", "-1", "-an",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-g", str(gop),
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv", str(dst),
    ]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("re-encode failed:\n" + r.stderr.decode("utf-8", errors="replace"))


# ---------------- quality measurement ----------------

_NUM = r"([0-9]+(?:\.[0-9]+)?|inf|nan)"
_PSNR_SUM = re.compile(
    rf"PSNR y:{_NUM} u:{_NUM} v:{_NUM} average:{_NUM} min:{_NUM} max:{_NUM}"
)
_SSIM_SUM = re.compile(
    rf"SSIM Y:{_NUM} \([^)]*\) U:{_NUM} \([^)]*\) V:{_NUM} \([^)]*\) All:{_NUM}"
)


def _f(s: str) -> float:
    return float(s)


def _run(cmd, cwd: Path):
    r = subprocess.run(cmd, capture_output=True, cwd=str(cwd))
    return r.returncode, r.stderr.decode("utf-8", errors="replace")


def _parse_psnr_frames(log_path: Path):
    rows = []
    if not log_path.exists():
        return rows
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.search(r"psnr_avg:(\S+) psnr_y:(\S+)", line)
        if not m:
            continue
        nm = re.match(r"n:(\d+)", line)
        rows.append((int(nm.group(1)) if nm else len(rows) + 1, _f(m.group(1)), _f(m.group(2))))
    return rows


def _parse_ssim_frames(log_path: Path):
    rows = []
    if not log_path.exists():
        return rows
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        my = re.search(r"Y:([0-9.]+)", line)
        ma = re.search(r"All:([0-9.]+)", line)
        if not (my and ma):
            continue
        nm = re.match(r"n:(\d+)", line)
        rows.append((int(nm.group(1)) if nm else len(rows) + 1, _f(my.group(1)), _f(ma.group(1))))
    return rows


def measure_quality(dist: Path, ref: Path, work: Path, tag: str, vmaf_state: dict) -> dict:
    """PSNR / SSIM / VMAF of dist vs ref (both decoded yuv420p by ffmpeg)."""
    d = work / tag
    d.mkdir(parents=True, exist_ok=True)
    out = {
        "psnr_y": None, "psnr_u": None, "psnr_v": None, "psnr_avg": None,
        "psnr_min_y": None, "psnr_min_y_frame": None, "psnr_min_avg": None,
        "ssim_y": None, "ssim_all": None, "ssim_min_all": None,
        "vmaf_mean": None, "vmaf_min": None, "vmaf_harmonic_mean": None,
    }

    pstat = d / "psnr.log"
    cmd = [
        exe("ffmpeg"), "-hide_banner", "-nostats", "-v", "info",
        "-i", str(dist), "-i", str(ref),
        "-lavfi", f"[0:v][1:v]psnr=stats_file={pstat.name}",
        "-f", "null", "-",
    ]
    rc, err = _run(cmd, d)
    if rc != 0:
        raise RuntimeError("psnr failed:\n" + err[-2000:])
    m = _PSNR_SUM.search(err)
    if m:
        out["psnr_y"] = round(_f(m.group(1)), 4)
        out["psnr_u"] = round(_f(m.group(2)), 4)
        out["psnr_v"] = round(_f(m.group(3)), 4)
        out["psnr_avg"] = round(_f(m.group(4)), 4)
    psnr_frames = _parse_psnr_frames(pstat)
    if psnr_frames:
        out["psnr_min_avg"] = round(min(r[1] for r in psnr_frames), 4)
        worst_y = min(psnr_frames, key=lambda r: r[2])
        out["psnr_min_y"] = round(worst_y[2], 4)
        out["psnr_min_y_frame"] = worst_y[0]

    sstat = d / "ssim.log"
    cmd = [
        exe("ffmpeg"), "-hide_banner", "-nostats", "-v", "info",
        "-i", str(dist), "-i", str(ref),
        "-lavfi", f"[0:v][1:v]ssim=stats_file={sstat.name}",
        "-f", "null", "-",
    ]
    rc, err = _run(cmd, d)
    if rc != 0:
        raise RuntimeError("ssim failed:\n" + err[-2000:])
    m = _SSIM_SUM.search(err)
    if m:
        out["ssim_y"] = round(_f(m.group(1)), 6)
        out["ssim_all"] = round(_f(m.group(4)), 6)
    ssim_frames = _parse_ssim_frames(sstat)
    if ssim_frames:
        out["ssim_min_all"] = round(min(r[2] for r in ssim_frames), 6)

    if vmaf_state.get("available") is not False:
        vlog = d / "vmaf.json"
        cmd = [
            exe("ffmpeg"), "-hide_banner", "-nostats", "-v", "info",
            "-i", str(dist), "-i", str(ref),
            "-lavfi", f"[0:v][1:v]libvmaf=log_fmt=json:log_path={vlog.name}:n_threads=8:shortest=1",
            "-f", "null", "-",
        ]
        rc, err = _run(cmd, d)
        if rc == 0 and vlog.exists():
            try:
                vd = json.loads(vlog.read_text(encoding="utf-8", errors="replace"))
                pm = vd.get("pooled_metrics", {}).get("vmaf")
                if pm:
                    out["vmaf_mean"] = round(float(pm["mean"]), 4)
                    out["vmaf_min"] = round(float(pm["min"]), 4)
                    out["vmaf_harmonic_mean"] = round(float(pm["harmonic_mean"]), 4)
                    vmaf_state["available"] = True
                else:
                    vmaf_state["available"] = False
                    vmaf_state["error"] = "no pooled_metrics.vmaf in log"
            except Exception as e:  # noqa: BLE001
                vmaf_state["available"] = False
                vmaf_state["error"] = f"vmaf log parse error: {e}"
        else:
            vmaf_state["available"] = False
            vmaf_state["error"] = (err or "libvmaf run failed")[-500:]

    return out


# ---------------- optional banding proxy ----------------

def _luma_middle_frame(path: Path, w: int, h: int) -> np.ndarray:
    cmd = [
        exe("ffmpeg"), "-v", "error", "-nostdin", "-ss", "1.0", "-i", str(path),
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-",
    ]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or len(r.stdout) < w * h:
        raise RuntimeError("luma decode failed: " + r.stderr.decode("utf-8", errors="replace"))
    return np.frombuffer(r.stdout, np.uint8, count=w * h).reshape(h, w)


def banding_metrics(path: Path, w: int, h: int) -> dict:
    """Plateau-width proxy on the noise-free ramp ROI (luma rows 160..560, x 1040..1260).

    Banding = a smooth ramp collapses into flat steps: fewer distinct levels and
    longer plateau runs along the ramp direction. The profile is the per-row
    mean across the ROI width, rounded to integer luma, then run-length encoded.
    """
    y = _luma_middle_frame(path, w, h)
    x0, x1, y0, y1 = RAMP
    roi = y[y0:y1, x0:x1].astype(np.float32)
    prof = roi.mean(axis=1)
    q = np.rint(prof).astype(np.int32)
    edges = np.flatnonzero(np.diff(q) != 0) + 1
    starts = np.concatenate(([0], edges))
    ends = np.concatenate((edges, [q.size]))
    runs = ends - starts
    return {
        "ramp_roi_xyxy": [x0, x1, y0, y1],
        "ramp_unique_levels": int(np.unique(q).size),
        "ramp_level_span": int(q.max() - q.min() + 1),
        "ramp_runs": int(runs.size),
        "ramp_mean_run_px": round(float(runs.mean()), 3),
        "ramp_p95_run_px": round(float(np.percentile(runs, 95)), 3),
        "ramp_max_run_px": int(runs.max()),
    }


# ---------------- record helpers ----------------

def rel(p: Path) -> str:
    p = Path(p).resolve()
    try:
        return str(p.relative_to(ROOT))
    except Exception:
        return str(p)


def ffmpeg_version() -> str:
    try:
        r = subprocess.run([exe("ffmpeg"), "-version"], capture_output=True)
        first = r.stdout.decode("utf-8", errors="replace").splitlines()[0]
        parts = first.split()
        return parts[2] if len(parts) > 2 else first
    except Exception:
        return "unknown"


def bitrate_kbps(size_bytes: int, duration: float) -> float:
    return round(size_bytes * 8.0 / max(duration, 1e-9) / 1000.0, 3)


def main():
    ap = argparse.ArgumentParser(description="RenderTruth multigen experiment")
    ap.add_argument("--generations", type=int, default=10)
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--gop", type=int, default=60)
    ap.add_argument("--tag", default="chain",
                    help="output subdir under assets/multigen and default record name")
    ap.add_argument("--source", default=None)
    ap.add_argument("--force-source", action="store_true")
    ap.add_argument("--no-vmaf", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--notes", default="")
    ap.add_argument("--keep-logs", action="store_true")
    a = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    def log(msg):
        print(msg, flush=True)

    if a.generations < 1:
        ap.error("--generations must be >= 1")

    source = Path(a.source) if a.source else (ASSETS / "multigen" / "source.mp4")
    if not source.is_absolute():
        source = Path.cwd() / source
    source = source.resolve()
    out_dir = ASSETS / "multigen" / a.tag
    out_dir.mkdir(parents=True, exist_ok=True)

    ensure_source(source, a.force_source, log)

    # remove stale generations from earlier runs with the same tag
    for old in out_dir.glob("gen_*.mp4"):
        old.unlink()

    src_probe = probe_summary(source)
    src_w, src_h = int(src_probe["width"]), int(src_probe["height"])
    src_dur = float(src_probe.get("duration") or 2.0)
    src_size = source.stat().st_size
    src_sha = sha256_file(source)
    src_band = banding_metrics(source, src_w, src_h)

    work = Path(tempfile.mkdtemp(prefix=f"rt_multigen_{a.tag}_"))
    if a.no_vmaf:
        vmaf_state = {"available": False, "error": "disabled by --no-vmaf"}
    else:
        vmaf_state = {"available": None, "error": None}

    rows = []
    prev = source
    for k in range(1, a.generations + 1):
        dst = out_dir / f"gen_{k:03d}.mp4"
        reencode(prev, dst, a.crf, a.preset, a.gop)
        probe = probe_summary(dst)
        dur = float(probe.get("duration") or src_dur)
        size = dst.stat().st_size
        vs_src = measure_quality(dst, source, work, f"g{k:03d}_src", vmaf_state)
        if k > 1:
            vs_prev = measure_quality(dst, prev, work, f"g{k:03d}_prev", vmaf_state)
        else:
            vs_prev = None
        band = banding_metrics(dst, int(probe["width"]), int(probe["height"]))
        row = {
            "generation": k,
            "file": rel(dst),
            "sha256": sha256_file(dst),
            "size_bytes": size,
            "bitrate_kbps": bitrate_kbps(size, dur),
            "probe": probe,
            "psnr_y": vs_src["psnr_y"],
            "psnr_u": vs_src["psnr_u"],
            "psnr_v": vs_src["psnr_v"],
            "psnr_avg": vs_src["psnr_avg"],
            "psnr_min_y": vs_src["psnr_min_y"],
            "psnr_min_y_frame": vs_src["psnr_min_y_frame"],
            "ssim_y": vs_src["ssim_y"],
            "ssim_all": vs_src["ssim_all"],
            "ssim_min_all": vs_src["ssim_min_all"],
            "vmaf_mean": vs_src["vmaf_mean"],
            "vmaf_min": vs_src["vmaf_min"],
            "vmaf_harmonic_mean": vs_src["vmaf_harmonic_mean"],
            "vs_source": vs_src,
            "vs_prev": vs_prev,
            "banding": band,
        }
        rows.append(row)
        log(
            f"[gen {k:02d}/{a.generations}] psnr_y={row['psnr_y']} ssim_all={row['ssim_all']} "
            f"vmaf={row['vmaf_mean']} bitrate_kbps={row['bitrate_kbps']} size={size} "
            f"banding_p95={band['ramp_p95_run_px']}"
        )
        prev = dst

    g1, gN = rows[0], rows[-1]
    psnr_drop = None
    vmaf_drop = None
    if a.generations >= 2 and g1["psnr_y"] is not None and gN["psnr_y"] is not None:
        psnr_drop = round(g1["psnr_y"] - gN["psnr_y"], 4)
    if a.generations >= 2 and g1["vmaf_mean"] is not None and gN["vmaf_mean"] is not None:
        vmaf_drop = round(g1["vmaf_mean"] - gN["vmaf_mean"], 4)
    br_ratio = (round(gN["bitrate_kbps"] / g1["bitrate_kbps"], 4)
                if g1["bitrate_kbps"] else None)
    size_ratio = (round(gN["size_bytes"] / g1["size_bytes"], 4)
                  if g1["size_bytes"] else None)
    banding_ratio = (
        round(gN["banding"]["ramp_p95_run_px"] / src_band["ramp_p95_run_px"], 4)
        if src_band["ramp_p95_run_px"] else None
    )

    summary = {
        "generations": a.generations,
        "psnr_y_gen1": g1["psnr_y"],
        "psnr_y_genN": gN["psnr_y"],
        "psnr_y_drop_gen1_to_genN": psnr_drop,
        "psnr_y_drop_per_step": (
            round(psnr_drop / (a.generations - 1), 4)
            if (psnr_drop is not None and a.generations > 1) else None
        ),
        "ssim_all_gen1": g1["ssim_all"],
        "ssim_all_genN": gN["ssim_all"],
        "ssim_all_drop_gen1_to_genN": (
            round(g1["ssim_all"] - gN["ssim_all"], 6)
            if (g1["ssim_all"] is not None and gN["ssim_all"] is not None
                and a.generations >= 2) else None
        ),
        "vmaf_mean_gen1": g1["vmaf_mean"],
        "vmaf_mean_genN": gN["vmaf_mean"],
        "vmaf_drop_gen1_to_genN": vmaf_drop,
        "bitrate_kbps_gen1": g1["bitrate_kbps"],
        "bitrate_kbps_genN": gN["bitrate_kbps"],
        "bitrate_ratio_last_first": br_ratio,
        "size_bytes_gen1": g1["size_bytes"],
        "size_bytes_genN": gN["size_bytes"],
        "size_ratio_last_first": size_ratio,
        "banding_ramp_p95_source": src_band["ramp_p95_run_px"],
        "banding_ramp_p95_gen1": g1["banding"]["ramp_p95_run_px"],
        "banding_ramp_p95_genN": gN["banding"]["ramp_p95_run_px"],
        "banding_p95_ratio_last_vs_source": banding_ratio,
    }

    if vmaf_state.get("available") is False:
        vmaf_signal = None
    else:
        vmaf_signal = bool(
            a.generations >= 2 and vmaf_drop is not None and vmaf_drop > VMAF_DROP_POINTS
        )

    signals = {
        "generation_loss_gt_0.5db": bool(
            a.generations >= 2 and psnr_drop is not None and psnr_drop > PSNR_DROP_DB
        ),
        "vmaf_drop_gt_2": vmaf_signal,
        "bitrate_inflation": bool(
            a.generations >= 2 and br_ratio is not None
            and br_ratio > BITRATE_INFLATION_RATIO
        ),
        "banding_risk": (
            None if banding_ratio is None
            else bool(banding_ratio > BANDING_RATIO)
        ),
    }

    metrics = {
        "config": {
            "generations": a.generations,
            "codec": "libx264",
            "crf": a.crf,
            "preset": a.preset,
            "gop": a.gop,
            "pix_fmt": "yuv420p",
            "measure_ref": "source decoded (= generation 0); every row also carries vs_prev",
            "source_crf": SRC_CRF,
            "source_gop": SRC_GOP,
            "source_seed": SRC_SEED,
            "vmaf_model": "vmaf_v0.6.1" if vmaf_state.get("available") else None,
            "vmaf_error": vmaf_state.get("error"),
        },
        "source": {
            "file": rel(source),
            "sha256": src_sha,
            "size_bytes": src_size,
            "bitrate_kbps": bitrate_kbps(src_size, src_dur),
            "probe": src_probe,
            "banding": src_band,
        },
        "generations": rows,
        "summary": summary,
        "signals": signals,
    }

    now = datetime.datetime.now().astimezone()
    rid = f"{now:%Y%m%d-%H%M%S}_multigen_ffmpeg-{a.tag}"
    out_path = Path(a.out) if a.out else (RESULTS / "demo" / f"multigen_{a.tag}.json")
    if not out_path.is_absolute():
        out_path = Path.cwd() / out_path
    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    notes = (
        f"multigen tag={a.tag}; source=assets/multigen/source.mp4 (crf {SRC_CRF}); "
        f"gen_k = libx264(crf {a.crf}, preset {a.preset}, gop {a.gop}) applied to gen_(k-1); "
        f"metrics relative to source (gen 0), vs_prev = relative to previous generation"
    )
    if a.notes:
        notes = notes + "; " + a.notes

    record = {
        "schema": 1,
        "id": rid,
        "captured_at": now.isoformat(timespec="seconds"),
        "experiment": "multigen",
        "app": {
            "name": f"ffmpeg libx264 re-encode chain ({a.tag})",
            "version": ffmpeg_version(),
            "export_params": (
                f"libx264 crf={a.crf} preset={a.preset} gop={a.gop}, "
                f"{a.generations} generation(s)"
            ),
        },
        "machine": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "gpu": gpu_string(),
        },
        "input": {"file": rel(source), "sha256": src_sha},
        "export": {
            "file": rel(prev),
            "sha256": rows[-1]["sha256"],
            "probe": rows[-1]["probe"],
        },
        "metrics": metrics,
        "notes": notes,
    }
    out_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    if a.keep_logs:
        log(f"[logs] kept in {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)

    log(json.dumps({"written": str(out_path), "signals": signals}, ensure_ascii=False))


if __name__ == "__main__":
    main()
