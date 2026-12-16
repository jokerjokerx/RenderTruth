#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RenderTruth 04 - HDR realism analyzer (HDR10 / PQ / BT.2020 / 10-bit).

CLI:
  python tools/analyze_hdr.py EXPORT.mkv [--ref SOURCE.mkv]

Interface:
  analyze_hdr(path, ref=None) -> dict with "signals" (bool dict) and "probe".

The analyzer measures pixels after decoding, not just ffprobe labels:
  * probe: bit depth (from pix_fmt), transfer / primaries / matrix / range,
    ST 2086 mastering display, MaxCLL / MaxFALL;
  * luma: mid-frame decode at the file's native bit depth, codes rescaled to
    10-bit-equivalent and normalized to 0..1 by the declared range, peak
    brightness via SMPTE ST 2084 EOTF (nits), ratio of codes >= 0.95 full
    scale, staircase bar means, highlight ROI mean / clip / peak;
  * colour: six saturated BT.2020 patches decoded with the file's own
    declared tags to HDR-Lab (D65, white Y = 10000 nits), dE2000;
  * vs reference: highlight ROI mean / p95 dE2000, patch dE2000, peak-nit
    and highlight-mean retention, clip-ratio delta, normalized code diffs.

All criteria compare with --ref; without a reference they compare with the
documented HDR10 nominal layout declared in tools/gen_hdr.py.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import delta_e2000
from rtcommon import exe, ffprobe_json, video_stream

# ---------------------------------------------------------------------------
# Test-pattern layout, shared with tools/gen_hdr.py (fractions of frame)
# ---------------------------------------------------------------------------
HDR_W, HDR_H, HDR_FPS, HDR_FRAMES = 1280, 720, 30, 60

STAIR_X0, STAIR_X1, STAIR_Y0, STAIR_Y1 = 0.02, 0.45, 0.06, 0.36
STAIR_BARS = 16
STAIR_LEVELS = [round(0.04 + 0.85 * i / (STAIR_BARS - 1), 4) for i in range(STAIR_BARS)]

HL_X0, HL_X1, HL_Y0, HL_Y1 = 0.50, 0.96, 0.06, 0.36
HL_LEVEL = 0.995
HL_AREA_FRACTION = (HL_X1 - HL_X0) * (HL_Y1 - HL_Y0)

COLOR_X0, COLOR_Y0, COLOR_X1, COLOR_Y1 = 0.50, 0.40, 0.96, 0.94
COLOR_COLS, COLOR_ROWS = 3, 2
COLOR_PATCHES = [
    ("red", (0.95, 0.25, 0.25)),
    ("green", (0.25, 0.95, 0.25)),
    ("blue", (0.25, 0.25, 0.95)),
    ("yellow", (0.95, 0.95, 0.25)),
    ("cyan", (0.25, 0.95, 0.95)),
    ("magenta", (0.95, 0.25, 0.95)),
]

THRESHOLDS = {
    "highlight_peak_retention_min": 0.85,
    "highlight_mean_retention_min": 0.90,
    "clip_ratio_delta_max": 0.05,
    "highlight_delta_e_max": 5.0,
    "colour_delta_e_max": 2.0,
}

KR2020 = 0.2627
KB2020 = 0.0593


# ---------------------------------------------------------------------------
# Sampling rects
# ---------------------------------------------------------------------------
def _inset(rect, f):
    x0, y0, x1, y1 = rect
    dx = (x1 - x0) * f
    dy = (y1 - y0) * f
    return (x0 + dx, y0 + dy, x1 - dx, y1 - dy)


HL_ROI = _inset((HL_X0, HL_Y0, HL_X1, HL_Y1), 0.10)


def stair_bar_rect(i):
    bw = (STAIR_X1 - STAIR_X0) / STAIR_BARS
    xa = STAIR_X0 + i * bw
    return _inset((xa, STAIR_Y0, xa + bw, STAIR_Y1), 0.20)


def color_cell_rect(i):
    r, c = divmod(i, COLOR_COLS)
    cw = (COLOR_X1 - COLOR_X0) / COLOR_COLS
    ch = (COLOR_Y1 - COLOR_Y0) / COLOR_ROWS
    xa = COLOR_X0 + c * cw
    ya = COLOR_Y0 + r * ch
    return _inset((xa, ya, xa + cw, ya + ch), 0.25)


def color_patch_rects(w=HDR_W, h=HDR_H):
    """Integer pixel rects for the generator: [(name, rgb_pq, x, y, cw, ch)]."""
    x0 = int(round(w * COLOR_X0))
    y0 = int(round(h * COLOR_Y0))
    cw = (w - x0) // COLOR_COLS
    ch = (h - y0) // COLOR_ROWS
    out = []
    for i, (name, rgb) in enumerate(COLOR_PATCHES):
        r, c = divmod(i, COLOR_COLS)
        out.append((name, rgb, x0 + c * cw, y0 + r * ch, cw, ch))
    return out


# ---------------------------------------------------------------------------
# Colour science
# ---------------------------------------------------------------------------
def pq_eotf(e):
    """SMPTE ST 2084 EOTF: E' in [0, 1] -> luminance in cd/m^2 (0..10000)."""
    e = np.clip(np.asarray(e, dtype=np.float64), 0.0, 1.0)
    m1 = 2610.0 / 16384.0
    m2 = 2523.0 / 32.0
    c1 = 3424.0 / 4096.0
    c2 = 2413.0 / 128.0
    c3 = 2392.0 / 128.0
    p = np.power(e, 1.0 / m2)
    return 10000.0 * np.power(
        np.maximum(p - c1, 0.0) / np.maximum(c2 - c3 * p, 1e-12), 1.0 / m1)


def _bt709_eotf(v):
    v = np.clip(np.asarray(v, dtype=np.float64), 0.0, 1.0)
    lin = np.where(v < 0.081, v / 4.5, ((v + 0.099) / 1.099) ** (1.0 / 0.45))
    return lin * 100.0


def _hlg_eotf(v):
    v = np.clip(np.asarray(v, dtype=np.float64), 0.0, 1.0)
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    lin = np.where(v <= 0.5, v * v / 3.0, (np.exp((v - c) / a) + b) / 12.0)
    return lin * 1000.0


def _eotf_rgb(rp, gp, bp, transfer):
    t = (transfer or "bt709").lower()
    if t == "smpte2084":
        return np.stack([pq_eotf(rp), pq_eotf(gp), pq_eotf(bp)], axis=-1)
    if t in ("arib-std-b67", "hlg"):
        return np.stack([_hlg_eotf(rp), _hlg_eotf(gp), _hlg_eotf(bp)], axis=-1)
    # bt709, bt2020-10, unknown or missing -> SDR 100 nits
    return np.stack([_bt709_eotf(rp), _bt709_eotf(gp), _bt709_eotf(bp)], axis=-1)


_M_BT2020 = np.array([
    [0.636958, 0.144617, 0.168881],
    [0.262700, 0.677998, 0.059302],
    [0.000000, 0.028073, 1.060985],
])
_M_BT709 = np.array([
    [0.4124564, 0.3575761, 0.1804375],
    [0.2126729, 0.7151522, 0.0721750],
    [0.0193339, 0.1191920, 0.9503041],
])
_M_P3 = np.array([
    [0.4865709, 0.2656677, 0.1982173],
    [0.2289746, 0.6917385, 0.0792869],
    [0.0000000, 0.0451134, 1.0439444],
])
_D65 = np.array([0.95047, 1.0, 1.08883])
_WHITE_NITS = 10000.0


def _range_is_full(color_range):
    return (color_range or "").lower() in ("pc", "full", "jpeg", "jpeg2000")


def _normalize_codes(yv, cbv, crv, color_range):
    yv = np.asarray(yv, dtype=np.float64)
    cbv = np.asarray(cbv, dtype=np.float64)
    crv = np.asarray(crv, dtype=np.float64)
    if _range_is_full(color_range):
        return yv / 1023.0, (cbv - 512.0) / 1023.0, (crv - 512.0) / 1023.0
    return (yv - 64.0) / 876.0, (cbv - 512.0) / 896.0, (crv - 512.0) / 896.0


def _matrix_coefs(matrix):
    m = (matrix or "bt709").lower()
    if m.startswith("bt2020"):
        return KR2020, KB2020
    if "601" in m:
        return 0.299, 0.114
    if "240m" in m:
        return 0.212, 0.087
    return 0.2126, 0.0722


def _xyz_to_hdr_lab(xyz_nits):
    x = xyz_nits[..., 0] / (_D65[0] * _WHITE_NITS)
    y = xyz_nits[..., 1] / (_D65[1] * _WHITE_NITS)
    z = xyz_nits[..., 2] / (_D65[2] * _WHITE_NITS)
    d = 6.0 / 29.0

    def f(t):
        t = np.asarray(t, dtype=np.float64)
        return np.where(t > d ** 3, np.cbrt(np.maximum(t, 0.0)),
                        t / (3.0 * d * d) + 4.0 / 29.0)

    fx, fy, fz = f(x), f(y), f(z)
    return np.stack([116.0 * fy - 16.0,
                     500.0 * (fx - fy),
                     200.0 * (fy - fz)], axis=-1)


def ycbcr_to_hdr_lab(yn, cb, cr, tags):
    kr, kb = _matrix_coefs(tags.get("color_space"))
    kg = 1.0 - kr - kb
    rp = yn + cr * (2.0 * (1.0 - kr))
    bp = yn + cb * (2.0 * (1.0 - kb))
    gp = (yn - kr * rp - kb * bp) / kg
    rp = np.clip(rp, 0.0, 1.0)
    gp = np.clip(gp, 0.0, 1.0)
    bp = np.clip(bp, 0.0, 1.0)
    rgb = _eotf_rgb(rp, gp, bp, tags.get("color_transfer"))
    prim = (tags.get("color_primaries") or "bt709").lower()
    if prim == "bt2020":
        M = _M_BT2020
    elif prim == "smpte432":
        M = _M_P3
    else:
        M = _M_BT709
    xyz = np.asarray(rgb) @ M.T
    return _xyz_to_hdr_lab(xyz)


def color_tags(probe):
    return {
        "color_range": probe.get("color_range"),
        "color_space": probe.get("color_space"),
        "color_transfer": probe.get("color_transfer"),
        "color_primaries": probe.get("color_primaries"),
    }


def _pix_fmt_depth(pix_fmt, bits_hint=None):
    s = (pix_fmt or "").lower()
    depth = 8
    m = re.search(r"(\d{2})(?:le|be)$", s)
    if m:
        depth = int(m.group(1))
    elif "p010" in s:
        depth = 10
    try:
        if bits_hint not in (None, "", "0"):
            depth = max(depth, int(bits_hint))
    except Exception:
        pass
    return depth


def _chroma_label(pix_fmt):
    s = (pix_fmt or "").lower()
    if "444" in s:
        return "4:4:4"
    if "422" in s:
        return "4:2:2"
    if "420" in s:
        return "4:2:0"
    return "unknown"


def _frame_side_data(path):
    """Read HDR side data from the first decoded frame (SEI mastering display / CLL)."""
    cmd = [exe("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_frames",
           "-read_intervals", "%+#1", "-show_entries", "frame=side_data_list",
           "-of", "json", str(path)]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=60)
        if p.returncode != 0:
            return []
        frames = json.loads(p.stdout.decode("utf-8", errors="replace")).get("frames") or []
        if not frames:
            return []
        return frames[0].get("side_data_list") or []
    except Exception:
        return []


def hdr_probe(path):
    info = ffprobe_json(path)
    vs = video_stream(info)
    fmt = info["format"]
    probe = {
        "width": int(vs["width"]),
        "height": int(vs["height"]),
        "pix_fmt": vs.get("pix_fmt"),
        "codec": vs.get("codec_name"),
        "profile": vs.get("profile"),
        "bit_rate": vs.get("bit_rate") or fmt.get("bit_rate"),
        "duration": round(float(fmt.get("duration", 0) or 0), 4),
        "r_frame_rate": vs.get("r_frame_rate"),
        "avg_frame_rate": vs.get("avg_frame_rate"),
        "nb_read_frames": vs.get("nb_read_frames"),
        "color_range": vs.get("color_range"),
        "color_space": vs.get("color_space"),
        "color_transfer": vs.get("color_transfer"),
        "color_primaries": vs.get("color_primaries"),
        "bits_per_raw_sample": vs.get("bits_per_raw_sample"),
        "mastering_display": None,
        "content_light": None,
    }
    probe["bit_depth"] = _pix_fmt_depth(vs.get("pix_fmt"), vs.get("bits_per_raw_sample"))
    probe["chroma_subsampling"] = _chroma_label(vs.get("pix_fmt"))
    probe["audio_streams"] = [
        {"codec": s.get("codec_name"), "sample_rate": s.get("sample_rate"),
         "channels": s.get("channels"), "channel_layout": s.get("channel_layout")}
        for s in info["streams"] if s.get("codec_type") == "audio"
    ]
    sds = list(vs.get("side_data_list") or [])
    sds.extend(_frame_side_data(path))
    for sd in sds:
        typ = (sd.get("side_data_type") or "").lower()
        if "mastering" in typ:
            probe["mastering_display"] = {k: v for k, v in sd.items() if k != "side_data_type"}
        elif "content light" in typ:
            probe["content_light"] = {
                "max_content": sd.get("max_content"),
                "max_average": sd.get("max_average"),
            }
    return probe


def read_frame_yuv10(path):
    """Decode one frame at its native bit depth and rescale codes to 10-bit.

    Returns Y, Cb, Cr float planes expressed in 10-bit-equivalent code values
    (limited: Y 64..940 / C 64..960, full: 0..1023). Codec bit depth is read
    from the probe; no ffmpeg bit-depth upsampling is allowed to distort the
    luma statistics.
    """
    info = ffprobe_json(path)
    v = video_stream(info)
    w, h = int(v["width"]), int(v["height"])
    cw, ch = (w + 1) // 2, (h + 1) // 2
    depth = _pix_fmt_depth(v.get("pix_fmt"), v.get("bits_per_raw_sample"))
    full = _range_is_full(v.get("color_range"))
    if depth <= 8:
        raw_pix, dtype, bps = "yuv420p", np.uint8, 1
    elif depth <= 10:
        raw_pix, dtype, bps = "yuv420p10le", "<u2", 2
    else:
        raw_pix, dtype, bps = f"yuv420p{depth}le", "<u2", 2
    size = (w * h + 2 * cw * ch) * bps
    dur = float(info["format"].get("duration", 0) or 0)
    times = []
    if dur > 0:
        times.append(min(0.5, dur / 2.0))
    times.append(0.0)
    last_err = b""
    for t in times:
        cmd = [exe("ffmpeg"), "-v", "error"]
        if t > 0:
            cmd += ["-ss", f"{t:.3f}"]
        cmd += ["-i", str(path), "-frames:v", "1",
                "-f", "rawvideo", "-pix_fmt", raw_pix, "-"]
        p = subprocess.run(cmd, capture_output=True)
        if p.returncode == 0 and len(p.stdout) >= size:
            buf = np.frombuffer(p.stdout[:size], dtype=dtype).astype(np.float64)
            Y = buf[:w * h].reshape(h, w)
            off = w * h
            Cb = buf[off:off + cw * ch].reshape(ch, cw)
            Cr = buf[off + cw * ch:off + 2 * cw * ch].reshape(ch, cw)
            scale = 1 << max(0, depth - 8)
            if full:
                max_in = float((1 << depth) - 1)
                mid = float(1 << (depth - 1))
                Y = Y * (1023.0 / max_in)
                Cb = 512.0 + (Cb - mid) * (1023.0 / max_in)
                Cr = 512.0 + (Cr - mid) * (1023.0 / max_in)
            else:
                ymin, ymax = 16.0 * scale, 235.0 * scale
                cmin, cmax = 16.0 * scale, 240.0 * scale
                Y = 64.0 + (Y - ymin) * (876.0 / (ymax - ymin))
                Cb = 64.0 + (Cb - cmin) * (896.0 / (cmax - cmin))
                Cr = 64.0 + (Cr - cmin) * (896.0 / (cmax - cmin))
            return Y, Cb, Cr, w, h
        last_err = p.stderr
    raise RuntimeError("frame decode failed: " + last_err.decode(errors="replace"))


def _grid_codes(Y, Cb, Cr, rect, n):
    """Sample an n x n grid inside a fractional rect; return Y, Cb, Cr code arrays."""
    h, w = Y.shape
    ch, cw = Cb.shape
    x0, y0, x1, y1 = rect
    xs = np.clip(((x0 + (np.arange(n) + 0.5) / n * (x1 - x0)) * w).astype(int), 0, w - 1)
    ys = np.clip(((y0 + (np.arange(n) + 0.5) / n * (y1 - y0)) * h).astype(int), 0, h - 1)
    gx = xs[None, :]
    gy = ys[:, None]
    cxs = np.clip((gx * cw) // w, 0, cw - 1)
    cys = np.clip((gy * ch) // h, 0, ch - 1)
    return Y[gy, gx], Cb[cys, cxs], Cr[cys, cxs]


def _crop(arr, rect):
    h, w = arr.shape[:2]
    x0, y0, x1, y1 = rect
    xa = max(0, min(w - 1, int(round(x0 * w))))
    xb = max(xa + 1, min(w, int(round(x1 * w))))
    ya = max(0, min(h - 1, int(round(y0 * h))))
    yb = max(ya + 1, min(h, int(round(y1 * h))))
    return arr[ya:yb, xa:xb]


def _norm_grid(Y, Cb, Cr, tags, rect, n):
    yv, cbv, crv = _grid_codes(Y, Cb, Cr, rect, n)
    yn, cb, cr = _normalize_codes(yv, cbv, crv, tags.get("color_range"))
    return yn, cb, cr


def _lab_grid(Y, Cb, Cr, tags, rect, n):
    yn, cb, cr = _norm_grid(Y, Cb, Cr, tags, rect, n)
    return ycbcr_to_hdr_lab(yn.ravel(), cb.ravel(), cr.ravel(), tags)


def _tagged_eotf(v, transfer):
    t = (transfer or "bt709").lower()
    if t == "smpte2084":
        return pq_eotf(v)
    if t in ("arib-std-b67", "hlg"):
        return _hlg_eotf(v)
    return _bt709_eotf(v)


def _luma_stats(yn, tags):
    yn = np.asarray(yn, dtype=np.float64)
    nits_pq = pq_eotf(yn)
    nits_tag = _tagged_eotf(yn, tags.get("color_transfer"))
    return {
        "normalized_mean": round(float(yn.mean()), 5),
        "normalized_std": round(float(yn.std()), 5),
        "normalized_min": round(float(yn.min()), 5),
        "normalized_max": round(float(yn.max()), 5),
        "clip_ratio_ge_0.95": round(float((yn >= 0.95).mean()), 5),
        "peak_nits_pq": round(float(nits_pq.max()), 2),
        "p99_nits_pq": round(float(np.percentile(nits_pq, 99)), 2),
        "mean_nits_pq": round(float(nits_pq.mean()), 2),
        "peak_nits_tagged": round(float(nits_tag.max()), 2),
        "mean_nits_tagged": round(float(nits_tag.mean()), 2),
        "eotf_used": (tags.get("color_transfer") or "bt709"),
    }


def _hl_stats(yn, tags):
    crop = _crop(yn, HL_ROI)
    nits = _tagged_eotf(crop, tags.get("color_transfer"))
    return {
        "rect_fraction": [round(v, 4) for v in HL_ROI],
        "mean_norm": round(float(crop.mean()), 5),
        "clip_ratio_ge_0.95": round(float((crop >= 0.95).mean()), 5),
        "peak_nits_tagged": round(float(nits.max()), 2),
        "mean_nits_tagged": round(float(nits.mean()), 2),
    }


def _staircase_stats(yn, tags):
    out = []
    for i in range(STAIR_BARS):
        m = float(_crop(yn, stair_bar_rect(i)).mean())
        nit = float(np.asarray(_tagged_eotf(np.array([m]), tags.get("color_transfer"))).ravel()[0])
        out.append({
            "bar": i,
            "level_nominal": STAIR_LEVELS[i],
            "mean_norm": round(m, 5),
            "mean_nits_tagged": round(nit, 2),
        })
    return out


def _patch_stats(Y, Cb, Cr, tags):
    out = []
    for i, (name, _rgb) in enumerate(COLOR_PATCHES):
        rect = color_cell_rect(i)
        ym = float(_crop(Y, rect).mean())
        cbm = float(_crop(Cb, rect).mean())
        crm = float(_crop(Cr, rect).mean())
        yn, cb, cr = _normalize_codes(ym, cbm, crm, tags.get("color_range"))
        lab = _lab_grid(Y, Cb, Cr, tags, rect, 16).mean(axis=0)
        out.append({
            "patch": name,
            "mean_code_yuv": [round(ym, 2), round(cbm, 2), round(crm, 2)],
            "mean_norm_Y": round(float(yn), 5),
            "chroma_magnitude": round(float(np.hypot(cb, cr)), 5),
            "lab_hdr": [round(float(v), 3) for v in lab],
        })
    return out


def _chroma_rank(label):
    return {"4:4:4": 3, "4:2:2": 2, "4:2:1": 1, "4:2:0": 1, "mono": 0}.get(label, 0)


def _same(a, b):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return str(a).strip().lower() == str(b).strip().lower()


def analyze_hdr(path, ref=None):
    path = str(path)
    ref = str(ref) if ref else None
    probe = hdr_probe(path)
    tags = color_tags(probe)
    Y, Cb, Cr, w, h = read_frame_yuv10(path)
    yn, _, _ = _normalize_codes(Y, Cb, Cr, probe.get("color_range"))
    luma = _luma_stats(yn, tags)
    hl = _hl_stats(yn, tags)
    stairs = _staircase_stats(yn, tags)
    patches = _patch_stats(Y, Cb, Cr, tags)
    lab_hl = _lab_grid(Y, Cb, Cr, tags, HL_ROI, 64)

    nominal = {
        "bit_depth": 10,
        "chroma_subsampling": "4:2:0",
        "color_range": "tv",
        "color_space": "bt2020nc",
        "color_transfer": "smpte2084",
        "color_primaries": "bt2020",
        "mastering_display": {"assumed": "ST 2086"},
        "content_light": {"assumed": "MaxCLL / MaxFALL"},
    }
    ref_info = None
    if ref:
        rprobe = hdr_probe(ref)
        rtags = color_tags(rprobe)
        rY, rCb, rCr, _rw, _rh = read_frame_yuv10(ref)
        ryn, _, _ = _normalize_codes(rY, rCb, rCr, rprobe.get("color_range"))
        rluma = _luma_stats(ryn, rtags)
        rhl = _hl_stats(ryn, rtags)
        rlab_hl = _lab_grid(rY, rCb, rCr, rtags, HL_ROI, 64)
        de = [delta_e2000(a, b) for a, b in zip(lab_hl, rlab_hl)]
        hl_de = round(float(np.mean(de)), 3)
        hl_de_p95 = round(float(np.percentile(de, 95)), 3)
        pdes = []
        for i, (name, _rgb) in enumerate(COLOR_PATCHES):
            lo = _lab_grid(Y, Cb, Cr, tags, color_cell_rect(i), 16).mean(axis=0)
            lr = _lab_grid(rY, rCb, rCr, rtags, color_cell_rect(i), 16).mean(axis=0)
            pdes.append({"patch": name, "dE2000": round(delta_e2000(lo, lr), 3)})
        colour_de = round(float(np.mean([item["dE2000"] for item in pdes])), 3)
        oyn, ocb, ocr = _norm_grid(Y, Cb, Cr, tags, (0.0, 0.0, 1.0, 1.0), 64)
        ryg, rcbg, rcrg = _norm_grid(rY, rCb, rCr, rtags, (0.0, 0.0, 1.0, 1.0), 64)
        luma_diff = round(float(np.mean(np.abs(oyn - ryg))), 5)
        chroma_diff = round(float(np.mean((np.abs(ocb - rcbg) + np.abs(ocr - rcrg)) / 2.0)), 5)
        peak_ret = round(luma["peak_nits_tagged"] / max(rluma["peak_nits_tagged"], 1.0), 4)
        hl_ret = round(hl["mean_norm"] / max(rhl["mean_norm"], 1e-6), 4)
        clip_delta = round(luma["clip_ratio_ge_0.95"] - rluma["clip_ratio_ge_0.95"], 5)
        vs = {
            "highlight_delta_e2000": hl_de,
            "highlight_delta_e2000_p95": hl_de_p95,
            "colour_patches_delta_e2000": colour_de,
            "colour_patch_delta_e2000": pdes,
            "highlight_mean_retention": hl_ret,
            "peak_nits_retention": peak_ret,
            "clip_ratio_increased": clip_delta,
            "luma_code_diff_norm": luma_diff,
            "chroma_code_diff_norm": chroma_diff,
        }
        ref_info = {"probe": rprobe, "luma": rluma, "highlight": rhl}
        baseline = rprobe
    else:
        nom_peak = float(np.asarray(_tagged_eotf(np.array([HL_LEVEL]), "smpte2084")).ravel()[0])
        peak_ret = round(luma["peak_nits_tagged"] / max(nom_peak, 1.0), 4)
        hl_ret = round(hl["mean_norm"] / HL_LEVEL, 4)
        clip_delta = round(luma["clip_ratio_ge_0.95"] - HL_AREA_FRACTION, 5)
        vs = {
            "highlight_delta_e2000": None,
            "highlight_delta_e2000_p95": None,
            "colour_patches_delta_e2000": None,
            "colour_patch_delta_e2000": None,
            "highlight_mean_retention": hl_ret,
            "peak_nits_retention": peak_ret,
            "clip_ratio_increased": clip_delta,
            "luma_code_diff_norm": None,
            "chroma_code_diff_norm": None,
            "baseline_note": "no --ref: deltas compare with nominal HDR10 test-pattern layout; dE unavailable",
        }
        baseline = nominal

    base_md = baseline.get("mastering_display")
    out_md = probe.get("mastering_display")
    base_cl = baseline.get("content_light")
    out_cl = probe.get("content_light")

    signals = {
        "bit_depth_degraded": bool(probe.get("bit_depth") and baseline.get("bit_depth")
                                   and probe["bit_depth"] < baseline["bit_depth"]),
        "chroma_subsampling_degraded": bool(_chroma_rank(probe.get("chroma_subsampling"))
                                            < _chroma_rank(baseline.get("chroma_subsampling"))),
        "transfer_changed": not _same(probe.get("color_transfer"), baseline.get("color_transfer")),
        "primaries_changed": not _same(probe.get("color_primaries"), baseline.get("color_primaries")),
        "matrix_changed": not _same(probe.get("color_space"), baseline.get("color_space")),
        "range_changed": not _same(probe.get("color_range"), baseline.get("color_range")),
        "mastering_display_lost": bool(base_md and not out_md),
        "content_light_lost": bool(base_cl and not out_cl),
        "mastering_display_changed": bool(ref and base_md and out_md and base_md != out_md),
        "content_light_changed": bool(ref and base_cl and out_cl and base_cl != out_cl),
        "highlight_peak_collapsed_vs_ref": bool(peak_ret < THRESHOLDS["highlight_peak_retention_min"]),
        "highlight_mean_collapsed_vs_ref": bool(hl_ret < THRESHOLDS["highlight_mean_retention_min"]),
        "highlight_clip_ratio_increased_vs_ref": bool(vs["clip_ratio_increased"] > THRESHOLDS["clip_ratio_delta_max"]),
        "highlight_delta_e_gt5_vs_ref": bool(vs.get("highlight_delta_e2000") is not None
                                             and vs["highlight_delta_e2000"] > THRESHOLDS["highlight_delta_e_max"]),
        "colour_delta_e_gt2_vs_ref": bool(vs.get("colour_patches_delta_e2000") is not None
                                          and vs["colour_patches_delta_e2000"] > THRESHOLDS["colour_delta_e_max"]),
    }

    return {
        "probe": probe,
        "decode": {
            "resolution": [w, h],
            "sample": "middle frame at t=min(0.5, duration/2), fallback first frame",
            "decoded_pix_fmt": "native codec bit depth, code values rescaled to 10-bit-equivalent for the declared range",
            "normalization": ("full range: Y=code/1023, C=(code-512)/1023"
                              if _range_is_full(probe.get("color_range"))
                              else "limited tv: Y=(code-64)/876, C=(code-512)/896"),
        },
        "luma": luma,
        "highlight": hl,
        "staircase": stairs,
        "colour_patches": patches,
        "vs_ref": vs,
        "signals": signals,
        "thresholds": THRESHOLDS,
        "reference": ref_info,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="RenderTruth 04 HDR analyzer")
    ap.add_argument("file")
    ap.add_argument("--ref", default=None)
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(json.dumps(analyze_hdr(args.file, args.ref), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
