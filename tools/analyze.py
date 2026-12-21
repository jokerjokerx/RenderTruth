#!/usr/bin/env python3
"""RenderTruth analyzers: objective measurements on exported video files.

CLI:
  python tools/analyze.py pseudo4k EXPORT [--ref SOURCE_4K.mp4]
  python tools/analyze.py fps      EXPORT
  python tools/analyze.py color    EXPORT [--ref SOURCE_BARS.mp4]

Every subcommand prints one JSON object to stdout.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _parse_cli():
    from plugins import analyzer_experiments

    parser = argparse.ArgumentParser()
    parser.add_argument("experiment", choices=analyzer_experiments())
    parser.add_argument("file")
    parser.add_argument("--ref", default=None)
    return parser, parser.parse_args()


if __name__ == "__main__":
    # Help and usage errors need only argparse, not the analysis dependencies.
    _parsed_cli = _parse_cli()

import numpy as np

from fps_tokens import repeat_token_runs
from rtcommon import OptionalDependencyError, PATCHES, exe, ffprobe_json, patch_rects, require_finite_measurement, spectral_crop_size, video_stream

# ------------------------- shared decode -------------------------

def read_frame_rgb(path, t: float = 0.5) -> np.ndarray:
    info = ffprobe_json(path)
    v = video_stream(info)
    w, h = int(v["width"]), int(v["height"])
    cmd = [
        exe("ffmpeg"), "-v", "error", "-ss", f"{t}", "-i", str(path),
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0 or len(p.stdout) != w * h * 3:
        raise RuntimeError(p.stderr.decode(errors="replace") or f"frame decode failed ({len(p.stdout)} bytes)")
    return np.frombuffer(p.stdout, np.uint8).reshape(h, w, 3)


def rgb_to_lab(rgb) -> np.ndarray:
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    M = np.array([
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ])
    xyz = c @ M.T
    Xn, Yn, Zn = 0.95047, 1.0, 1.08883

    def f(t):
        return np.where(t > 0.008856, np.cbrt(t), 7.787 * t + 16.0 / 116.0)

    fx, fy, fz = f(xyz[..., 0] / Xn), f(xyz[..., 1] / Yn), f(xyz[..., 2] / Zn)
    return np.stack([116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)], axis=-1)


def delta_e2000(lab1, lab2) -> float:
    L1, a1, b1 = (float(v) for v in lab1)
    L2, a2, b2 = (float(v) for v in lab2)
    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    Cm = (C1 + C2) / 2
    G = 0.5 * (1 - math.sqrt(Cm ** 7 / (Cm ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if C1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if C2p else 0.0
    dLp, dCp = L2 - L1, C2p - C1p
    if C1p * C2p == 0:
        dhp = 0.0
    elif abs(h2p - h1p) <= 180:
        dhp = h2p - h1p
    elif h2p - h1p > 180:
        dhp = h2p - h1p - 360
    else:
        dhp = h2p - h1p + 360
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2))
    Lpm, Cpm = (L1 + L2) / 2, (C1p + C2p) / 2
    if C1p * C2p == 0:
        hpm = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hpm = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hpm = (h1p + h2p + 360) / 2
    else:
        hpm = (h1p + h2p - 360) / 2
    T = (1 - 0.17 * math.cos(math.radians(hpm - 30))
         + 0.24 * math.cos(math.radians(2 * hpm))
         + 0.32 * math.cos(math.radians(3 * hpm + 6))
         - 0.20 * math.cos(math.radians(4 * hpm - 63)))
    dtheta = 30 * math.exp(-(((hpm - 275) / 25) ** 2))
    Rc = 2 * math.sqrt(Cpm ** 7 / (Cpm ** 7 + 25.0 ** 7))
    Sl = 1 + 0.015 * (Lpm - 50) ** 2 / math.sqrt(20 + (Lpm - 50) ** 2)
    Sc = 1 + 0.045 * Cpm
    Sh = 1 + 0.015 * Cpm * T
    Rt = -math.sin(math.radians(2 * dtheta)) * Rc
    return math.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2
                     + Rt * (dCp / Sc) * (dHp / Sh))


def probe_summary(path) -> dict:
    info = ffprobe_json(path)
    audio_streams = [
        {"codec": s.get("codec_name"), "sample_rate": s.get("sample_rate"),
         "channels": s.get("channels"), "channel_layout": s.get("channel_layout")}
        for s in info["streams"] if s["codec_type"] == "audio"
    ]
    try:
        vs = video_stream(info)
    except StopIteration:
        vs = None
    if vs is None:
        # audio-only export (audio experiments): give an audio-shaped probe summary
        a = next((s for s in info["streams"] if s["codec_type"] == "audio"), {})
        return {
            "width": None, "height": None, "pix_fmt": None, "codec": None,
            "r_frame_rate": None, "avg_frame_rate": None, "nb_read_frames": None,
            "bit_rate": a.get("bit_rate") or info["format"].get("bit_rate"),
            "duration": float(info["format"].get("duration", 0) or 0),
            "audio": {
                "codec": a.get("codec_name"),
                "sample_rate": int(a.get("sample_rate") or 0),
                "channels": a.get("channels"),
                "channel_layout": a.get("channel_layout"),
                "bits_per_sample": a.get("bits_per_sample") or a.get("bits_per_raw_sample"),
                "codec_tag": a.get("codec_tag_string"),
            },
            "audio_streams": audio_streams,
        }
    out = {
        "width": int(vs["width"]), "height": int(vs["height"]),
        "pix_fmt": vs.get("pix_fmt"), "codec": vs.get("codec_name"),
        "r_frame_rate": vs.get("r_frame_rate"), "avg_frame_rate": vs.get("avg_frame_rate"),
        "nb_read_frames": vs.get("nb_read_frames"),
        "bit_rate": vs.get("bit_rate") or info["format"].get("bit_rate"),
        "duration": float(info["format"].get("duration", 0) or 0),
        "color_range": vs.get("color_range"), "color_space": vs.get("color_space"),
        "color_transfer": vs.get("color_transfer"),
        "color_primaries": vs.get("color_primaries"),
        "bits_per_raw_sample": vs.get("bits_per_raw_sample"),
    }
    out["audio_streams"] = [
        {"codec": s.get("codec_name"), "sample_rate": s.get("sample_rate"),
         "channels": s.get("channels"), "channel_layout": s.get("channel_layout")}
        for s in info["streams"] if s["codec_type"] == "audio"
    ]
    return out


# ------------------------- experiment 1: pseudo 4K -------------------------

def radial_spectrum(gray: np.ndarray, n_bins: int = 64, f_max: float = 0.5):
    """Mean power per radial frequency bin (cycles/px) of a square luma crop."""
    N = gray.shape[0]
    win = np.hanning(N).astype(np.float32)
    x = gray.astype(np.float32) / 255.0
    x = (x - x.mean()) * (win[:, None] * win[None, :])
    F = np.fft.fftshift(np.fft.fft2(x))
    P = F.real ** 2 + F.imag ** 2
    f = np.fft.fftshift(np.fft.fftfreq(N))
    fr = np.sqrt(f[:, None] ** 2 + f[None, :] ** 2)
    edges = np.linspace(0, f_max, n_bins + 1)
    idx = np.digitize(fr.ravel(), edges) - 1
    ok = (idx >= 0) & (idx < n_bins)
    sums = np.bincount(idx[ok], weights=P.ravel()[ok], minlength=n_bins)
    cnts = np.bincount(idx[ok], minlength=n_bins)
    prof = sums / np.maximum(cnts, 1)
    centers = (edges[:-1] + edges[1:]) / 2
    return centers, prof


BANDS = {"low": (0.02, 0.08), "mid": (0.10, 0.20), "hi": (0.30, 0.45)}


def band_power(centers, prof, lo, hi) -> float:
    m = (centers >= lo) & (centers < hi)
    return float(prof[m].mean())


def _pseudo4k_frame(path):
    frame = read_frame_rgb(path, t=0.5)
    h, w = frame.shape[:2]
    gray = (0.2126 * frame[..., 0] + 0.7152 * frame[..., 1] + 0.0722 * frame[..., 2])
    n = spectral_crop_size(w, h)
    y0, x0 = (h - n) // 2, (w - n) // 2
    crop = gray[y0:y0 + n, x0:x0 + n]
    return radial_spectrum(crop), n


def analyze_pseudo4k(path, ref=None) -> dict:
    (c, prof), n = _pseudo4k_frame(path)
    out = {"crop_size": n,
           "bands_linear": {k: band_power(c, prof, *v) for k, v in BANDS.items()}}
    lo = out["bands_linear"]["low"]
    hi = out["bands_linear"]["hi"]
    out["hi_vs_low_db"] = round(10 * math.log10(max(hi, 1e-30) / max(lo, 1e-30)), 2)
    if ref:
        (c2, p2), _ = _pseudo4k_frame(ref)
        r_lo = band_power(c2, p2, *BANDS["low"])
        r_hi = band_power(c2, p2, *BANDS["hi"])
        out["ref_bands_linear"] = {k: band_power(c2, p2, *v) for k, v in BANDS.items()}
        out["hi_retention_vs_ref_db"] = round(
            10 * math.log10(max(hi, 1e-30) / max(r_hi, 1e-30)), 2)
        out["ref_hi_vs_low_db"] = round(
            10 * math.log10(max(r_hi, 1e-30) / max(r_lo, 1e-30)), 2)
        out["hi_deficit_vs_ref_db"] = round(out["hi_retention_vs_ref_db"] - out["ref_hi_vs_low_db"], 2)
        out["signals"] = {
            "hf_above_1080p_nyquist_collapsed": out["hi_deficit_vs_ref_db"] < -10.0,
        }
    out["probe"] = probe_summary(path)
    return out


# ------------------------- experiment 2: frame rate duplicates -------------------------

FPS_W, FPS_H, FPS_BITS, TOK_BLOCK, TOK_GAP, TOK_X0, TOK_Y0 = 1280, 720, 10, 56, 8, 40, 40


def _decode_token(gray, w, h):
    sx, sy = w / FPS_W, h / FPS_H
    val = 0
    for i in range(FPS_BITS):
        x = int(round((TOK_X0 + i * (TOK_BLOCK + TOK_GAP)) * sx))
        bw = max(2, int(round(TOK_BLOCK * sx)))
        y = int(round(TOK_Y0 * sy))
        bh = max(2, int(round(TOK_BLOCK * sy)))
        roi = gray[y + bh // 4: y + bh * 3 // 4, x + bw // 4: x + bw * 3 // 4]
        if roi.size == 0:
            return None
        if float(roi.mean()) > 128:
            val |= (1 << i)
    return val


def positive_duration(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def fps_timing(video, container):
    """Prefer the selected video's elapsed time; the container may include an audio tail."""
    stream_duration = None
    try:
        ticks = int(str(video.get("duration_ts")))
        time_base = Fraction(str(video.get("time_base")))
        if ticks > 0 and time_base > 0:
            stream_duration = positive_duration(ticks * time_base)
    except (ValueError, ZeroDivisionError, OverflowError):
        pass
    stream_duration = stream_duration or positive_duration(video.get("duration"))
    if stream_duration is not None:
        return {"duration_seconds": stream_duration, "source": "video_stream"}
    container_duration = positive_duration(container.get("duration"))
    if container_duration is not None:
        return {"duration_seconds": container_duration, "source": "container_fallback"}
    return {"duration_seconds": None, "source": "unknown"}


def analyze_fps(path) -> dict:
    info = ffprobe_json(path)
    v = video_stream(info)
    w, h = int(v["width"]), int(v["height"])
    p = subprocess.Popen(
        [exe("ffmpeg"), "-v", "error", "-i", str(path), "-map", f"0:{v['index']}",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        stdout=subprocess.PIPE)
    size = w * h
    prev_gray = None
    tokens = []
    diffs = []
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            g = np.frombuffer(buf, np.uint8).reshape(h, w)
            tokens.append(_decode_token(g, w, h))
            if prev_gray is not None:
                diffs.append(float(np.abs(g.astype(np.int16) - prev_gray.astype(np.int16)).mean()))
            prev_gray = g.copy()
    finally:
        p.stdout.close()
        p.wait()
    if p.returncode:
        raise RuntimeError(f"FFmpeg frame decode failed (exit code {p.returncode})")

    container = info.get("format", {})
    duration = positive_duration(container.get("duration"))
    timing = fps_timing(v, container)
    elapsed = timing["duration_seconds"]
    n = len(tokens)
    changes = 0
    for i in range(1, n):
        if tokens[i] != tokens[i - 1]:
            changes += 1
    # The first frame starts a content run but does not form an adjacent pair.
    pairs = max(n - 1, 0)
    content_frames = 1 + changes if n else 0
    uniq = sorted(set(t for t in tokens if t is not None))
    seq_break = [i for i in range(1, n) if tokens[i] is not None and tokens[i - 1] is not None
                 and tokens[i] <= tokens[i - 1]]
    dup_pixel = [d for d in diffs if d < 1.0]
    out = {
        "frames_decoded": n,
        "duration": round(duration or 0.0, 4),
        "fps_timing": timing,
        "nominal_fps": v.get("avg_frame_rate"),
        "tokens_first16": tokens[:16],
        "unique_tokens": len(uniq),
        "token_range": [uniq[0], uniq[-1]] if uniq else None,
        "frames_with_changed_token": changes,
        "repeat_token_runs": repeat_token_runs(tokens),
        "repeat_token_ratio": round((pairs - changes) / pairs, 4) if pairs else 0.0,
        "effective_content_fps": round(content_frames / elapsed, 2) if elapsed else None,
        "pixel_duplicate_ratio": round(len(dup_pixel) / max(len(diffs), 1), 4),
        "adjacent_mean_abs_diff_min": round(min(diffs), 3) if diffs else None,
        "non_monotonic_token_steps": len(seq_break),
        "missing_tokens": sorted(set(range(0, 120)) - set(uniq)),
        "probe": probe_summary(path),
    }
    try:
        nf, df = (int(x) for x in str(v.get("avg_frame_rate") or "0/1").split("/"))
        nominal_val = (nf / df) if df else None
    except Exception:
        nominal_val = None
    out["nominal_fps_value"] = round(nominal_val, 3) if nominal_val else None
    out["signals"] = {
        "duplicate_frames_gt_5pct": out["repeat_token_ratio"] > 0.05,
        "content_fps_below_90pct_of_nominal": bool(
            nominal_val and out["effective_content_fps"] is not None
            and out["effective_content_fps"] < 0.9 * nominal_val),
        "non_monotonic_token_steps": out["non_monotonic_token_steps"] > 0,
    }
    return out


# ------------------------- experiment 3: colour -------------------------

def _sample_patches(frame):
    h, w = frame.shape[:2]
    res = {}
    for name, rgb, x, y, cw, ch in patch_rects(w, h):
        if cw < 4 or ch < 4:
            raise ValueError(f"{w}x{h} video is too small for the colour calibration grid")
        px, py = x + cw // 2, y + ch // 2
        half_w, half_h = max(2, cw // 8), max(2, ch // 8)
        roi = frame[py - half_h:py + half_h, px - half_w:px + half_w]
        res[name] = [round(float(v), 2) for v in roi.reshape(-1, 3).mean(axis=0)]
    return res


def analyze_color(path, ref=None) -> dict:
    frame = read_frame_rgb(path, t=0.5)
    got = _sample_patches(frame)
    ref_got = _sample_patches(read_frame_rgb(ref, t=0.5)) if ref else None
    lab_nom = rgb_to_lab(np.array([c for _, c in PATCHES], dtype=np.float64))
    rows = []
    for i, (name, rgb) in enumerate(PATCHES):
        got_rgb = np.array(got[name], dtype=np.float64)
        lab_got = rgb_to_lab(got_rgb)
        row = {
            "patch": name, "nominal_rgb": list(rgb), "got_rgb": got[name],
            "dE2000_vs_nominal": round(delta_e2000(lab_nom[i], lab_got), 3),
            "dRGB_vs_nominal": [round(float(got_rgb[j] - rgb[j]), 2) for j in range(3)],
        }
        if ref_got:
            ref_rgb = np.array(ref_got[name], dtype=np.float64)
            row["ref_rgb"] = ref_got[name]
            row["dE2000_vs_ref"] = round(delta_e2000(rgb_to_lab(ref_rgb), lab_got), 3)
        rows.append(row)
    de = [r["dE2000_vs_nominal"] for r in rows]
    out = {
        "patches": rows,
        "mean_dE2000_vs_nominal": round(sum(de) / len(de), 3),
        "max_dE2000_vs_nominal": round(max(de), 3),
        "worst_patch": rows[de.index(max(de))]["patch"],
        "probe": probe_summary(path),
    }
    if ref_got:
        de_ref = [r["dE2000_vs_ref"] for r in rows]
        out["mean_dE2000_vs_ref"] = round(sum(de_ref) / len(de_ref), 3)
        out["max_dE2000_vs_ref"] = round(max(de_ref), 3)
        out["signals"] = {"colour_shift_vs_ref_gt2": out["mean_dE2000_vs_ref"] > 2.0}
    return out


# ------------------------- CLI -------------------------

def main(parsed_cli=None):
    from plugins import invoke_analyzer, load_analyzer

    ap, a = _parse_cli() if parsed_cli is None else parsed_cli
    try:
        r = invoke_analyzer(load_analyzer(a.experiment), a.file, a.ref,
                            explicit_reference=a.ref is not None)
        require_finite_measurement(r)
        payload = json.dumps(r, ensure_ascii=False, indent=2, allow_nan=False)
    except (OptionalDependencyError, TypeError, ValueError) as error:
        ap.exit(2, f"analyze.py: {error}\n")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(payload)


if __name__ == "__main__":
    sys.modules.setdefault("analyze", sys.modules[__name__])
    main(_parsed_cli)
