#!/usr/bin/env python3
"""RenderTruth subtitle rendering truthfulness lab (experiment 08).

Entry points:
  analyze_subs(path, ass_spec=None, ref=None) -> dict
  python tools/analyze_subs.py --video assets/subs/fake_time.mp4 \
      --ass assets/subs/subs.ass --ref assets/subs/clean.mp4 [--json-out OUT]
  python tools/analyze_subs.py --record
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import platform
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import ASSETS, RESULTS, ROOT, exe, sha256_file
from analyze import probe_summary

SUB_DIR = ASSETS / "subs"
NOMINAL_ASS = SUB_DIR / "subs.ass"

ACTIVE_DELTA = 25.0
MASK_FRAC = 0.35
INK_FRAC = 0.70
ROI_TOP_FRAC = 0.40
PEAK_PCT = 99.95

POS_TOL_PX = 5.0
OPACITY_TOL = 0.10
FONT_WIDTH_TOL = 0.06
FONT_HEIGHT_TOL = 0.06
FONT_INK_TOL = 0.12
WIDTH_CHANGE_FRAC = 0.12
INK_CHANGE_RATIO = 1.20


def _resolve(p) -> Path:
    q = Path(p)
    if q.is_absolute():
        return q
    return q.resolve() if q.exists() else (ROOT / q).resolve()


def _rel(p) -> str:
    q = Path(p).resolve()
    try:
        return str(q.relative_to(ROOT))
    except ValueError:
        return str(q)


def _fps_from_probe(probe: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = probe.get(key)
        if not raw:
            continue
        try:
            num, den = raw.split("/")
            v = float(num) / float(den)
            if v > 0:
                return v
        except Exception:
            pass
    return 30.0


def _ass_time(s: str) -> float:
    h, m, rest = s.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def _to_float(v):
    try:
        return float(str(v).split(",")[0])
    except Exception:
        return None


def _to_int(v):
    try:
        return int(float(str(v).split(",")[0]))
    except Exception:
        return None


def parse_ass(path) -> dict:
    """Parse first style and Dialogue events from an ASS file."""
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    section = ""
    style_format = None
    style_vals = None
    event_format = None
    cues = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line.lower()
            continue
        low = line.lower()
        if section == "[v4+ styles]":
            if low.startswith("format:"):
                style_format = [x.strip() for x in line.split(":", 1)[1].split(",")]
            elif low.startswith("style:"):
                vals = [x.strip() for x in line.split(":", 1)[1].split(",")]
                if style_format:
                    style_vals = dict(zip(style_format, vals))
        elif section == "[events]":
            if low.startswith("format:"):
                event_format = [x.strip() for x in line.split(":", 1)[1].split(",")]
            elif low.startswith("dialogue:"):
                if not event_format:
                    event_format = ["Layer", "Start", "End", "Style", "Name",
                                    "MarginL", "MarginR", "MarginV", "Effect", "Text"]
                body = line.split(":", 1)[1]
                vals = [x.strip() for x in body.split(",", len(event_format) - 1)]
                if len(vals) < len(event_format):
                    continue
                d = dict(zip(event_format, vals))
                start = _ass_time(d["Start"])
                end = _ass_time(d["End"])
                txt = re.sub(r"\{[^}]*\}", "", d.get("Text", ""))
                txt = txt.replace("\\N", " ").replace("\\n", " ").strip()
                cues.append({"start_s": start, "end_s": end, "text": txt})
    if not cues:
        raise ValueError(f"no Dialogue cues found in {p}")
    sv = style_vals or {}
    spec = {
        "ass": _rel(p),
        "title": None,
        "font": sv.get("Fontname"),
        "fontsize": _to_float(sv.get("Fontsize")),
        "alignment": _to_int(sv.get("Alignment")),
        "marginl": _to_int(sv.get("MarginL")),
        "marginr": _to_int(sv.get("MarginR")),
        "marginv": _to_int(sv.get("MarginV")),
        "primary_colour": sv.get("PrimaryColour"),
        "secondary_colour": sv.get("SecondaryColour"),
        "outline_colour": sv.get("OutlineColour"),
        "outline": _to_float(sv.get("Outline")),
        "shadow": _to_float(sv.get("Shadow")),
    }
    m = re.search(r"(?im)^Title:\s*(.+)$", text)
    if m:
        spec["title"] = m.group(1).strip()
    spec["cues"] = cues
    return spec


# ---------- frame metrics ----------

def _frame_metrics(rgb: np.ndarray, y0: int) -> dict:
    roi = rgb[y0:, :, :]
    h, w = roi.shape[:2]
    k = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    lum = (roi.astype(np.float32) * k).sum(axis=2)
    bg = float(np.median(lum))
    peak = float(np.percentile(lum, PEAK_PCT))
    rec = {"active": False, "bg": bg, "peak": peak, "mask_count": 0}
    if (peak - bg) <= ACTIVE_DELTA:
        return rec
    mask = lum > (bg + MASK_FRAC * (peak - bg))
    if int(mask.sum()) < 30:
        return rec
    ys, xs = np.nonzero(mask)
    cols = np.bincount(xs, minlength=w)
    rows = np.bincount(ys, minlength=h)
    x_ok = np.flatnonzero(cols >= 2)
    y_ok = np.flatnonzero(rows >= 2)
    if len(x_ok) == 0 or len(y_ok) == 0:
        return rec
    x0, x1 = int(x_ok[0]), int(x_ok[-1])
    ry0, ry1 = int(y_ok[0]), int(y_ok[-1])
    yb0, yb1 = ry0 + y0, ry1 + y0
    core = mask & (lum > (bg + INK_FRAC * (peak - bg)))
    if core.any():
        col = np.median(roi[core], axis=0)
    else:
        col = np.median(roi[mask], axis=0)
    ink_luma = float(np.percentile(lum[mask], 90))
    rec = {
        "active": True,
        "bg": bg,
        "peak": peak,
        "mask_count": int(mask.sum()),
        "bbox": [x0, yb0, x1, yb1],
        "center": [(x0 + x1) / 2.0, (yb0 + yb1) / 2.0],
        "size": [int(x1 - x0 + 1), int(yb1 - yb0 + 1)],
        "ink_pixels": int(core.sum()),
        "ink_luma": ink_luma,
        "primary_rgb": [float(v) for v in col],
    }
    return rec


def _scan_frames(path: Path, width: int, height: int, fps: float) -> list[dict]:
    y0 = int(round(ROI_TOP_FRAC * height))
    cmd = [
        exe("ffmpeg"), "-v", "error", "-noautorotate", "-i", str(path),
        "-map", "0:v:0", "-an", "-sn", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    frame_bytes = width * height * 3
    out = []
    idx = 0
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 3)
            m = _frame_metrics(frame, y0)
            m["frame"] = idx
            m["t_s"] = idx / fps
            out.append(m)
            idx += 1
    finally:
        proc.stdout.close()
        err = proc.stderr.read()
        proc.stderr.close()
        rc = proc.wait()
    if rc != 0:
        raise RuntimeError("ffmpeg decode failed: " + err.decode(errors="replace"))
    if not out:
        raise RuntimeError(f"no frames decoded from {path}")
    return out


def _active_spans(frames: list[dict]) -> list[list[int]]:
    spans = []
    cur = None
    for f in frames:
        if not f["active"]:
            continue
        if cur is not None and f["frame"] == cur[1]:
            cur[1] += 1
        else:
            cur = [f["frame"], f["frame"] + 1]
            spans.append(cur)
    return spans


def _split_segments(frames: list[dict]) -> list[list[dict]]:
    segments = []
    cur = []
    prev = None
    for f in frames:
        if not f["active"]:
            continue
        if prev is not None:
            gap = f["frame"] != prev["frame"] + 1
            w0, w1 = prev["size"][0], f["size"][0]
            w_change = abs(w1 - w0) > max(4.0, WIDTH_CHANGE_FRAC * min(w0, w1))
            i0 = max(prev["ink_pixels"], 1)
            i1 = max(f["ink_pixels"], 1)
            ink_change = (max(i0, i1) / min(i0, i1)) > INK_CHANGE_RATIO
            if gap or w_change or ink_change:
                segments.append(cur)
                cur = []
        cur.append(f)
        prev = f
    if cur:
        segments.append(cur)
    return segments


def _summary(seg: list[dict], fps: float) -> dict:
    rep = seg[len(seg) // 2]
    start = seg[0]["frame"]
    end_excl = seg[-1]["frame"] + 1
    return {
        "start_frame": int(start),
        "end_frame_exclusive": int(end_excl),
        "start_time_s": round(start / fps, 4),
        "end_time_s": round(end_excl / fps, 4),
        "frames": len(seg),
        "bbox": [float(v) for v in rep["bbox"]],
        "center": [round(float(v), 2) for v in rep["center"]],
        "size": [int(rep["size"][0]), int(rep["size"][1])],
        "mask_pixels": int(rep["mask_count"]),
        "ink_pixels": int(rep["ink_pixels"]),
        "ink_luma": round(float(rep["ink_luma"]), 2),
        "peak_luma": round(float(rep["peak"]), 2),
        "bg_luma": round(float(rep["bg"]), 2),
        "primary_rgb": [round(float(v), 1) for v in rep["primary_rgb"]],
    }


def _pair(segments: list[list[dict]], expected: list[dict]) -> list[list[dict] | None]:
    n = len(expected)
    if not segments:
        return [None] * n
    if len(segments) == n:
        return list(segments)
    used = set()
    out = [None] * n
    for k, c in enumerate(expected):
        mid_c = (c["expected_start_frame"] + c["expected_end_frame_exclusive"]) / 2
        best_j, best_d = None, None
        for j, seg in enumerate(segments):
            if j in used:
                continue
            mid_s = (seg[0]["frame"] + seg[-1]["frame"] + 1) / 2
            d = abs(mid_s - mid_c)
            if best_d is None or d < best_d:
                best_j, best_d = j, d
        if best_j is not None:
            used.add(best_j)
            out[k] = segments[best_j]
    return out


# ---------- main analyzer ----------

def analyze_subs(path, ass_spec=None, ref=None) -> dict:
    """Analyze subtitle rendering truthfulness of one export.

    ass_spec: expected ASS path or parsed dict (default nominal subs.ass).
    ref: optional clean reference video for position/opacity/font comparison.
    """
    video = _resolve(path)
    if not video.exists():
        raise FileNotFoundError(video)

    if ass_spec is None:
        spec = parse_ass(NOMINAL_ASS)
    elif isinstance(ass_spec, dict):
        spec = dict(ass_spec)
    else:
        spec = parse_ass(_resolve(ass_spec))

    probe = probe_summary(str(video))
    w, h = int(probe["width"]), int(probe["height"])
    fps = _fps_from_probe(probe)
    frames = _scan_frames(video, w, h, fps)
    frame_ms = 1000.0 / fps
    timing_tol_ms = frame_ms + 1e-6

    expected = []
    for i, c in enumerate(spec["cues"]):
        expected.append({
            "index": i,
            "text": c["text"],
            "start_s": c["start_s"],
            "end_s": c["end_s"],
            "expected_start_frame": int(math.ceil(c["start_s"] * fps - 1e-6)),
            "expected_end_frame_exclusive": int(math.ceil(c["end_s"] * fps - 1e-6)),
        })


    segments = _split_segments(frames)
    seg_summaries = [_summary(s, fps) for s in segments]
    matched = _pair(segments, expected)

    ref_info = None
    ref_matched = None
    ref_fps = None
    if ref is not None:
        ref_path = _resolve(ref)
        if not ref_path.exists():
            raise FileNotFoundError(ref_path)
        if ref_path == video:
            ref_frames = frames
            ref_fps = fps
            ref_probe = probe
        else:
            ref_probe = probe_summary(str(ref_path))
            ref_fps = _fps_from_probe(ref_probe)
            ref_frames = _scan_frames(ref_path, int(ref_probe["width"]),
                                      int(ref_probe["height"]), ref_fps)
        ref_segments = _split_segments(ref_frames)
        ref_matched = _pair(ref_segments, expected)
        ref_info = {
            "path": _rel(ref_path),
            "width": int(ref_probe["width"]),
            "height": int(ref_probe["height"]),
            "fps": round(ref_fps, 3),
            "frames": len(ref_frames),
            "segments": [_summary(s, ref_fps) for s in ref_segments],
        }

    cues_out = []
    diffs = []
    for i, c in enumerate(expected):
        entry = {
            "index": i,
            "text": c["text"],
            "expected_start_s": c["start_s"],
            "expected_end_s": c["end_s"],
            "expected_start_frame": c["expected_start_frame"],
            "expected_end_frame_exclusive": c["expected_end_frame_exclusive"],
            "detected": None,
            "reference": None,
            "differences": None,
        }
        rs = None
        if ref_matched is not None and ref_matched[i] is not None:
            rs = _summary(ref_matched[i], ref_fps)
            entry["reference"] = rs

        seg = matched[i] if i < len(matched) else None
        if seg is not None:
            s = _summary(seg, fps)
            det = {
                "start_frame": s["start_frame"],
                "end_frame_exclusive": s["end_frame_exclusive"],
                "start_time_s": s["start_time_s"],
                "end_time_s": s["end_time_s"],
                "start_error_ms": round(
                    (s["start_frame"] - c["expected_start_frame"]) / fps * 1000.0, 2),
                "end_error_ms": round(
                    (s["end_frame_exclusive"] - c["expected_end_frame_exclusive"]) / fps * 1000.0, 2),
                "bbox": s["bbox"],
                "center": s["center"],
                "size": s["size"],
                "mask_pixels": s["mask_pixels"],
                "ink_pixels": s["ink_pixels"],
                "ink_luma": s["ink_luma"],

                "peak_luma": s["peak_luma"],
                "bg_luma": s["bg_luma"],
                "primary_rgb": s["primary_rgb"],
            }
            entry["detected"] = det
            if rs is not None:
                dratio = round(det["size"][0] / max(rs["size"][0], 1), 4)
                hratio = round(det["size"][1] / max(rs["size"][1], 1), 4)
                iratio = round(det["ink_pixels"] / max(rs["ink_pixels"], 1), 4)
                denom = rs["ink_luma"] - rs["bg_luma"]
                opacity = round((det["ink_luma"] - det["bg_luma"]) / denom, 4) if denom != 0 else None
                dvec = [round(det["primary_rgb"][k] - rs["primary_rgb"][k], 1) for k in range(3)]
                dif = {
                    "center_dx_px": round(det["center"][0] - rs["center"][0], 2),
                    "center_dy_px": round(det["center"][1] - rs["center"][1], 2),
                    "width_ratio": dratio,
                    "height_ratio": hratio,
                    "ink_pixels_ratio": iratio,
                    "opacity_ratio": opacity,
                    "primary_rgb_delta": dvec,
                    "primary_rgb_delta_max": round(max(abs(v) for v in dvec), 1),
                }
                entry["differences"] = dif
                diffs.append(dif)
        cues_out.append(entry)

    start_errs = [abs(c["detected"]["start_error_ms"]) for c in cues_out if c["detected"]]
    end_errs = [abs(c["detected"]["end_error_ms"]) for c in cues_out if c["detected"]]
    max_start = max(start_errs, default=None)
    max_end = max(end_errs, default=None)

    max_err_vals = start_errs + end_errs
    max_err = max((abs(v) for v in max_err_vals), default=None)
    timing_shift = bool(max_err is not None and max_err > timing_tol_ms)

    max_dx = max((abs(d["center_dx_px"]) for d in diffs), default=None)

    max_dy = max((abs(d["center_dy_px"]) for d in diffs), default=None)
    max_center = max((max(abs(d["center_dx_px"]), abs(d["center_dy_px"])) for d in diffs), default=None)
    position_shift = bool(max_center is not None and max_center > POS_TOL_PX)

    ops = [d["opacity_ratio"] for d in diffs if d["opacity_ratio"] is not None]
    opacity_error = bool(any(abs(o - 1.0) > OPACITY_TOL for o in ops))

    w_devs = [abs(d["width_ratio"] - 1.0) for d in diffs]
    h_devs = [abs(d["height_ratio"] - 1.0) for d in diffs]
    i_devs = [abs(d["ink_pixels_ratio"] - 1.0) for d in diffs]
    max_wdev = max(w_devs, default=None)
    max_hdev = max(h_devs, default=None)
    max_idev = max(i_devs, default=None)
    font_fallback = bool(
        (max_wdev is not None and max_wdev > FONT_WIDTH_TOL)
        or (max_hdev is not None and max_hdev > FONT_HEIGHT_TOL)
        or (max_idev is not None and max_idev > FONT_INK_TOL)
    )

    expected_count = len(cues_out)
    detected_count = sum(1 for c in cues_out if c.get("detected") is not None)
    missing_count = expected_count - detected_count
    coverage = round(detected_count / expected_count, 4) if expected_count else None
    missing_cue = missing_count > 0

    issues = []
    if missing_cue:
        issues.append("missing_cue")
    if timing_shift:
        issues.append("timing_shift")
    if position_shift:
        issues.append("position_shift")
    if opacity_error:
        issues.append("opacity_error")
    if font_fallback:
        issues.append("font_fallback")

    checks = {
        "cues": {
            "expected_count": expected_count,
            "detected_count": detected_count,
            "missing_count": missing_count,
            "coverage": coverage,
        },
        "timing": {
            "tolerance_ms": round(timing_tol_ms, 3),

            "max_abs_start_error_ms": max_start,
            "max_abs_end_error_ms": max_end,
            "max_abs_error_ms": max_err,
        },
        "position": {
            "tolerance_px": POS_TOL_PX,
            "max_abs_center_dx_px": max_dx,
            "max_abs_center_dy_px": max_dy,
            "max_center_delta_px": max_center,
            "reference_used": ref_info is not None,
        },
        "opacity": {
            "tolerance_ratio": OPACITY_TOL,
            "ratios": ops,
            "min_ratio": min(ops) if ops else None,
            "max_ratio": max(ops) if ops else None,
        },
        "font_shape": {
            "width_ratio_tolerance": FONT_WIDTH_TOL,
            "height_ratio_tolerance": FONT_HEIGHT_TOL,
            "ink_pixels_ratio_tolerance": FONT_INK_TOL,
            "max_width_ratio_deviation": max_wdev,
            "max_height_ratio_deviation": max_hdev,
            "max_ink_pixels_ratio_deviation": max_idev,
        },
    }

    signals = {
        "missing_cue": missing_cue,
        "timing_shift": timing_shift,
        "position_shift": position_shift,
        "opacity_error": opacity_error,
        "font_fallback": font_fallback,
        "all_clear": not issues,
        "reference_used": ref_info is not None,
    }

    result = {
        "video": {
            "path": _rel(video),
            "width": w,
            "height": h,

            "fps": round(fps, 3),
            "frames": len(frames),
            "duration_s": round(len(frames) / fps, 3),
            "probe": probe,
        },
        "thresholds": {
            "active_peak_minus_bg": ACTIVE_DELTA,
            "mask_frac": MASK_FRAC,
            "ink_frac": INK_FRAC,
            "roi_top_frac": ROI_TOP_FRAC,
            "peak_percentile": PEAK_PCT,
            "timing_frame_ms": round(frame_ms, 3),
            "timing_tolerance_ms": round(timing_tol_ms, 3),
            "position_tolerance_px": POS_TOL_PX,
            "opacity_tolerance": OPACITY_TOL,
            "cue_coverage_required": 1.0,
            "font_width_tolerance": FONT_WIDTH_TOL,
            "font_height_tolerance": FONT_HEIGHT_TOL,
            "font_ink_ratio_tolerance": FONT_INK_TOL,
        },
        "spec": {
            "ass": spec.get("ass"),
            "title": spec.get("title"),
            "font": spec.get("font"),
            "fontsize": spec.get("fontsize"),
            "alignment": spec.get("alignment"),
            "marginl": spec.get("marginl"),
            "marginr": spec.get("marginr"),
            "marginv": spec.get("marginv"),
            "primary_colour": spec.get("primary_colour"),
            "outline": spec.get("outline"),
            "outline_colour": spec.get("outline_colour"),
            "shadow": spec.get("shadow"),
            "cues": expected,
        },
        "detected": {
            "active_spans": _active_spans(frames),
            "segments": seg_summaries,
        },
        "reference": ref_info,
        "cues": cues_out,
        "checks": checks,
        "issues": issues,
        "signals": signals,
    }
    return result


# ---------- result recording ----------

def _ffmpeg_version() -> str:
    try:
        p = subprocess.run([exe("ffmpeg"), "-version"], capture_output=True, timeout=20)
        m = re.search(r"ffmpeg version ([^\s]+)", p.stdout.decode(errors="replace"))
        return m.group(1) if m else ""
    except Exception:
        return ""


def _machine() -> dict:
    gpu = ""
    try:
        from record import gpu_string
        gpu = gpu_string()
    except Exception:
        pass
    return {"platform": platform.platform(), "python": platform.python_version(), "gpu": gpu}


CASES = [
    ("true", "clean.mp4", "subs.ass", [],
     "ass=subs.ass; font=Microsoft YaHei 48; Alignment=2; MarginV=40; PrimaryColour=&H00FFFFFF; Outline=2; expected_issues=[]",
     "clean oracle export; expected all_clear"),
    ("time", "fake_time.mp4", "subs_time.ass", ["timing_shift"],
     "ass=subs_time.ass; cue times +0.4 s; expected_issues=[timing_shift]",
     "all cue windows shifted +0.4 s"),
    ("pos", "fake_pos.mp4", "subs_pos.ass", ["position_shift"],
     "ass=subs_pos.ass; Alignment 2 -> 1; expected_issues=[position_shift]",
     "bottom-centre changed to bottom-left"),
    ("margin", "fake_margin.mp4", "subs_margin.ass", ["position_shift"],
     "ass=subs_margin.ass; MarginV 40 -> 200; expected_issues=[position_shift]",
     "vertical position changed by MarginV"),
    ("alpha", "fake_alpha.mp4", "subs_alpha.ass", ["opacity_error"],
     "ass=subs_alpha.ass; PrimaryColour alpha 00 -> 80; expected_issues=[opacity_error]",
     "semi-transparent text"),
    ("font", "fake_font.mp4", "subs_font.ass", ["font_fallback"],
     "ass=subs_font.ass; Fontname=RTNoSuchFontXYZ; expected_issues=[font_fallback]",
     "missing font -> libass fallback"),
    ("fake_nosubs", "fake_nosubs.mp4", "subs.ass", ["missing_cue"],
     "ass=none; subtitle track dropped; expected_issues=[missing_cue]",
     "negative control: export has no subtitle cues at all"),
    ("fake_partial", "fake_partial.mp4", "subs_partial.ass", ["missing_cue"],
     "ass=subs_partial.ass; second cue omitted; expected_issues=[missing_cue]",
     "negative control: only 1 of 2 cues burned"),
]


def record_results(out_dir=None, include_margin=True) -> list:
    out_dir = Path(out_dir) if out_dir else (ROOT / "results" / "demo")
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now().astimezone()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    captured = now.isoformat(timespec="seconds")
    ffver = _ffmpeg_version()
    machine = _machine()
    bg = SUB_DIR / "bg.mp4"
    results = []
    for name, video_name, ass_name, expected, params, notes in CASES:
        if name == "margin" and not include_margin:
            continue
        video = SUB_DIR / video_name
        metrics = analyze_subs(video, NOMINAL_ASS, ref=SUB_DIR / "clean.mp4")
        rec = {
            "schema": 1,
            "id": f"{stamp}_subs_{name}",
            "captured_at": captured,
            "experiment": "subs",
            "app": {"name": "FFmpeg libass", "version": ffver, "export_params": params},
            "machine": machine,
            "input": {"file": _rel(bg), "sha256": sha256_file(bg)},
            "export": {
                "file": _rel(video),
                "sha256": sha256_file(video),
                "probe": probe_summary(str(video)),
            },
            "ref": _rel(SUB_DIR / "clean.mp4"),
            "metrics": metrics,
            "notes": notes,
        }
        out = out_dir / f"subs_{name}.json"
        out.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        issues = metrics["issues"]
        results.append({"written": str(out), "issues": issues,
                        "expected": expected, "match": issues == expected})
    return results


def main():
    ap = argparse.ArgumentParser(description="RenderTruth subtitle analyzer")
    ap.add_argument("--video")
    ap.add_argument("--ass", default=None)
    ap.add_argument("--ref", default=None)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--no-margin", action="store_true")
    a = ap.parse_args()
    try:

        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if a.record:
        for r in record_results(include_margin=not a.no_margin):
            print(json.dumps(r, ensure_ascii=False))
        return
    if not a.video:
        ap.error("--video is required unless --record is used")
    r = analyze_subs(a.video, a.ass, ref=a.ref)
    text = json.dumps(r, ensure_ascii=False, indent=2)
    if a.json_out:
        Path(a.json_out).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
