#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RenderTruth 04 - deterministic HDR10 material and simulated exports.

Usage:
  python tools/gen_hdr.py                  rebuild assets/hdr/*.mkv + results JSON
  python tools/gen_hdr.py --assets-only    rebuild assets only

Assets under assets/hdr/:
  source_hdr10.mkv                reference: PQ / BT.2020 / yuv420p10le / HEVC
  export_true_10bit_hdr10.mkv     true   : same 10-bit HEVC, same tags, re-encode
  export_fakeA_sdr8_bt709.mkv     fake-A : 8-bit SDR direct clip (no tone-map), BT.709 tags
  export_fakeB_meta_stripped.mkv  fake-B1: 10-bit + HDR tags, ST2086/CLL dropped
  export_fakeB_badmeta_tag.mkv    fake-B2: 10-bit, tags changed to BT.709

The source pattern: dark background, 16-step luma staircase (top-left),
one highlight block at PQ 0.995 (~9950 nits, top-right), and six saturated
BT.2020 colour patches (bottom-right). All frames are identical.
"""
from __future__ import annotations

import argparse
import datetime
import json
import platform
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze_hdr import (COLOR_PATCHES, HDR_FPS, HDR_FRAMES, HDR_H, HDR_W,
                         HL_LEVEL, HL_X0, HL_X1, HL_Y0, HL_Y1,
                         KB2020, KR2020, STAIR_BARS, STAIR_LEVELS,
                         STAIR_X0, STAIR_X1, STAIR_Y0, STAIR_Y1,
                         analyze_hdr, color_patch_rects)
from record import gpu_string
from rtcommon import RESULTS, ROOT, exe, ffprobe_json, sha256_file, video_stream

OUT = ROOT / "assets" / "hdr"
SRC = OUT / "source_hdr10.mkv"
TRUE = OUT / "export_true_10bit_hdr10.mkv"
FAKE_A = OUT / "export_fakeA_sdr8_bt709.mkv"
FAKE_B1 = OUT / "export_fakeB_meta_stripped.mkv"
FAKE_B2 = OUT / "export_fakeB_badmeta_tag.mkv"

MASTER_DISPLAY = "G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"
X265_HDR10 = ("log-level=error:repeat-headers=1:colorprim=bt2020:transfer=smpte2084"
              ":colormatrix=bt2020nc:master-display=" + MASTER_DISPLAY + ":max-cll=1000,400")
X265_HDR10_NO_META = ("log-level=error:repeat-headers=1:colorprim=bt2020:transfer=smpte2084"
                      ":colormatrix=bt2020nc")
X265_BT709 = "log-level=error:repeat-headers=1:colorprim=bt709:transfer=bt709:colormatrix=bt709"

TONEMAP_FILTER = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                  "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,"
                  "scale=in_range=full:out_range=tv")
FAKE_A_FILTER = ("zscale=t=bt709:p=bt709:m=bt709:r=tv,format=yuv420p,"
                 "scale=in_range=full:out_range=tv")


def frame_codes():
    """Build the 10-bit yuv420p10le test frame as little-endian uint16 codes."""
    h, w = HDR_H, HDR_W
    r = np.full((h, w), 0.10, dtype=np.float64)
    g = r.copy()
    b = r.copy()

    def put(rect, rgb):
        xa = max(0, min(w, int(round(rect[0]))))
        xb = max(0, min(w, int(round(rect[2]))))
        ya = max(0, min(h, int(round(rect[1]))))
        yb = max(0, min(h, int(round(rect[3]))))
        if xb > xa and yb > ya:
            r[ya:yb, xa:xb] = rgb[0]
            g[ya:yb, xa:xb] = rgb[1]
            b[ya:yb, xa:xb] = rgb[2]

    for i, level in enumerate(STAIR_LEVELS):
        xa = w * (STAIR_X0 + i * (STAIR_X1 - STAIR_X0) / STAIR_BARS)
        xb = w * (STAIR_X0 + (i + 1) * (STAIR_X1 - STAIR_X0) / STAIR_BARS)
        put((xa, h * STAIR_Y0, xb, h * STAIR_Y1), (level, level, level))

    put((w * HL_X0, h * HL_Y0, w * HL_X1, h * HL_Y1),
        (HL_LEVEL, HL_LEVEL, HL_LEVEL))

    for _name, rgb, x, y, cw, ch in color_patch_rects(w, h):
        put((x, y, x + cw, y + ch), rgb)

    kr, kb = KR2020, KB2020
    kg = 1.0 - kr - kb
    yp = kr * r + kg * g + kb * b
    cb = (b - yp) / (2.0 * (1.0 - kb))
    cr = (r - yp) / (2.0 * (1.0 - kr))
    y_code = np.clip(np.round(64.0 + 876.0 * yp), 64, 940).astype("<u2")

    cb2 = cb.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    cr2 = cr.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    cb_code = np.clip(np.round(512.0 + 896.0 * cb2), 64, 960).astype("<u2")
    cr_code = np.clip(np.round(512.0 + 896.0 * cr2), 64, 960).astype("<u2")

    cw, ch = w // 2, h // 2
    buf = np.empty(w * h + 2 * cw * ch, dtype="<u2")
    buf[:w * h] = y_code.ravel()
    off = w * h
    buf[off:off + cw * ch] = cb_code.ravel()
    buf[off + cw * ch:] = cr_code.ravel()
    return buf


def _run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise SystemExit("ffmpeg failed: " + p.stderr.decode(errors="replace")[-2500:])
    return p


def _encode_raw(data, in_fmt, out_fmt, crf, params, out, preset="fast"):
    """Encode raw frames from stdin with libx265; tags come from x265-params only.

    On this ffmpeg 8.1.1 build, output flags alone (-color_trc/-color_primaries,
    rawvideo->MKV) left transfer/primaries as 'unknown', and a lavfi test with
    both flags and x265-params also showed 'unknown'. x265-params alone gave the
    intended VUI every time, so colour metadata is set only there.
    Raw input also carries no container side data, so mastering display / CLL
    can only exist when master-display / max-cll are in the x265 params.
    """
    cmd = [exe("ffmpeg"), "-y", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", in_fmt,
           "-s", f"{HDR_W}x{HDR_H}", "-r", str(HDR_FPS), "-i", "-",
           "-c:v", "libx265", "-preset", preset, "-crf", str(crf),
           "-pix_fmt", out_fmt,
           "-x265-params", params, "-an", "-frames:v", str(HDR_FRAMES), str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        proc.stdin.write(data)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read()
    rc = proc.wait()
    if rc != 0:
        raise SystemExit("encode failed: " + err.decode(errors="replace")[-2500:])


def _fake_a_sdr8():
    """Decode source through a direct (non-tone-mapped) HDR->BT.709 map as raw yuv420p.

    The direct PQ->BT.709 map hard-clips highlights; zscale emits full-range
    pixels here, so the trailing scale compresses them to tv/limited range
    (otherwise the pixels would be range-mistagged).
    """
    cmd = [exe("ffmpeg"), "-y", "-v", "error", "-i", str(SRC),
           "-vf", FAKE_A_FILTER, "-frames:v", str(HDR_FRAMES),
           "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"]
    p = _run(cmd)
    expected = HDR_W * HDR_H * 3 // 2 * HDR_FRAMES
    if len(p.stdout) != expected:
        raise SystemExit("tone-map pipe returned %d bytes, expected %d" % (len(p.stdout), expected))
    return p.stdout


def _ffmpeg_version():
    try:
        r = subprocess.run([exe("ffmpeg"), "-version"], capture_output=True, timeout=15)
        first = r.stdout.decode(errors="replace").splitlines()[0]
        for tok in first.split():
            if tok[:1].isdigit() and "." in tok:
                return tok
    except Exception:
        pass
    return "unknown"


def _side_data_names(vs):
    return [d.get("side_data_type") for d in (vs.get("side_data_list") or [])]


def _print_summary(label, path, analysis, ref):
    vs = video_stream(ffprobe_json(path))
    sig = [k for k, v in analysis["signals"].items() if v]
    print(f"[{label}] {Path(path).name}")
    print("   pix_fmt=%s bit_depth=%s transfer=%s primaries=%s matrix=%s range=%s" % (
        vs.get("pix_fmt"), analysis["probe"].get("bit_depth"),
        vs.get("color_transfer"), vs.get("color_primaries"),
        vs.get("color_space"), vs.get("color_range")))
    print("   mastering_display=%s content_light=%s stream_side_data=%s" % (
        analysis["probe"].get("mastering_display") is not None,
        analysis["probe"].get("content_light"), _side_data_names(vs)))
    v = analysis["vs_ref"]
    if v.get("highlight_delta_e2000") is not None:
        print("   dE_out_ref: highlight_mean=%s p95=%s colours=%s" % (
            v.get("highlight_delta_e2000"), v.get("highlight_delta_e2000_p95"),
            v.get("colour_patches_delta_e2000")))
    print("   luma_peak_tagged=%s clip_ratio=%s hl_mean_ret=%s peak_ret=%s clip_delta=%s" % (
        analysis["luma"].get("peak_nits_tagged"),
        analysis["luma"].get("clip_ratio_ge_0.95"),
        v.get("highlight_mean_retention"), v.get("peak_nits_retention"),
        v.get("clip_ratio_increased")))
    print("   signals_true=%s" % (sig,))


def _write_result(kind, export_path, app_name, export_params, notes, analysis):
    now = datetime.datetime.now().astimezone()
    exp_name = "true" if kind == "true" else "fake"
    rid = f"{now:%Y%m%d-%H%M%S}_hdr_{exp_name}"
    rec = {
        "schema": 1,
        "id": rid,
        "captured_at": now.isoformat(timespec="seconds"),
        "experiment": "hdr",
        "app": {"name": app_name, "version": _ffmpeg_version(), "export_params": export_params},
        "machine": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "gpu": gpu_string(),
        },
        "input": {"file": str(Path(SRC)), "sha256": sha256_file(SRC)},
        "export": {
            "file": str(Path(export_path)),
            "sha256": sha256_file(export_path),
            "probe": analysis["probe"],
        },
        "metrics": analysis,
        "notes": notes,
    }
    out = RESULTS / "demo" / ("hdr_true.json" if kind == "true" else "hdr_fake.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="RenderTruth 04 HDR material generator")
    ap.add_argument("--assets-only", action="store_true", help="skip results JSON")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)

    raw10 = np.ascontiguousarray(frame_codes()).tobytes() * HDR_FRAMES
    _encode_raw(raw10, "yuv420p10le", "yuv420p10le", 12, X265_HDR10, SRC, preset="medium")
    _encode_raw(raw10, "yuv420p10le", "yuv420p10le", 14, X265_HDR10, TRUE)
    sdr8 = _fake_a_sdr8()
    _encode_raw(sdr8, "yuv420p", "yuv420p", 16, X265_BT709, FAKE_A)
    _encode_raw(raw10, "yuv420p10le", "yuv420p10le", 14, X265_HDR10_NO_META, FAKE_B1)
    _encode_raw(raw10, "yuv420p10le", "yuv420p10le", 14, X265_BT709, FAKE_B2)

    analyses = {}
    for label, path in (("source", SRC), ("true", TRUE), ("fakeA", FAKE_A),
                        ("fakeB_meta_stripped", FAKE_B1), ("fakeB_badtag", FAKE_B2)):
        analyses[label] = analyze_hdr(path, ref=SRC)
        _print_summary(label, path, analyses[label], SRC)

    if not args.assets_only:
        true_params = ("libx265 10-bit CRF14, yuv420p10le, tags smpte2084/bt2020/bt2020nc, "
                       "ST2086 master-display max 1000 nits / min 0.0001 nits, "
                       "MaxCLL 1000 / MaxFALL 400 (x265 clamps higher values on this build)")
        fake_params = ("zscale direct PQ->BT.709, no tone-map, hard clip; libx265 8-bit CRF16, "
                       "yuv420p, tags bt709, no ST2086/CLL")
        _write_result(
            "true", TRUE, "ffmpeg (simulated true 10-bit HDR10 re-encode)", true_params,
            "positive control: same 10-bit HEVC yuv420p10le and HDR10 tags, ST2086/CLL kept. "
            "All signals expected false.",
            analyses["true"])
        _write_result(
            "fake", FAKE_A, "ffmpeg (simulated fake-A SDR 8-bit direct clip)", fake_params,
            "negative control: HDR->BT.709 direct transfer (no tone-map) and 8-bit BT.709 export. "
            "Expect bit_depth_degraded, transfer/primaries/matrix changed, metadata lost, "
            "highlight collapse and dE signals true.",
            analyses["fakeA"])
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


if __name__ == "__main__":
    main()
