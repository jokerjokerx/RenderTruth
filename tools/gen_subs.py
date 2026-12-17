#!/usr/bin/env python3
"""RenderTruth subtitle-experiment asset generator (experiment 08).

Generates under assets/subs/:
  bg.mp4            1280x720 30fps 2.5s dark textured background (75 frames)
  subs.ass          nominal libass spec: Microsoft YaHei, bottom-centre, two timed cues
  source.srt        the same cues in SubRip form (optional interchange reference)
  subs_time.ass     all cue times shifted by +0.4 s
  subs_pos.ass      Alignment 2 (bottom-centre) -> 1 (bottom-left)
  subs_margin.ass   MarginV 40 -> 200
  subs_alpha.ass    PrimaryColour alpha 00 -> 80 (about 50 % opacity)
  subs_font.ass     Fontname "RTNoSuchFontXYZ" (missing font -> libass fallback)
  subs_partial.ass  only the first cue (second cue omitted)
  ref_arial.ass     reference render with Arial (different-font shape baseline)
  clean.mp4         TRUE export: ffmpeg -vf ass=subs.ass
  fake_time.mp4     fake export: ass=subs_time.ass
  fake_pos.mp4      fake export: ass=subs_pos.ass
  fake_margin.mp4   fake export: ass=subs_margin.ass
  fake_alpha.mp4    fake export: ass=subs_alpha.ass
  fake_font.mp4     fake export: ass=subs_font.ass
  fake_nosubs.mp4   fake export: subtitle track dropped (all cues missing)
  fake_partial.mp4  fake export: ass=subs_partial.ass (second cue missing)
  ref_arial.mp4     reference export with Arial

Usage:  python tools/gen_subs.py all
        python tools/gen_subs.py bg      (only background + .ass variants)
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import ASSETS, exe

SUB_DIR = ASSETS / "subs"
W, H, FPS, N_FRAMES = 1280, 720, 30, 75
DURATION = N_FRAMES / FPS  # 2.5 s
PLAY_RES_X, PLAY_RES_Y = 1280, 720

# Nominal cue table: (start_s, end_s, text)
CUES = [
    (0.50, 1.50, "RT-SUB-01"),
    (1.50, 2.00, "RT-SUB-02 SECOND"),
]
FONT_NOMINAL = "Microsoft YaHei"
FONTSIZE = 48

STYLE_TEMPLATE = (
    "Style: Default,{font},{size},{primary},&H000000FF,&H00000000,&H80000000,"
    "0,0,0,0,100,100,0,0,1,2,1,{align},40,40,{marginv},1"
)
FIELDS = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
    "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
    "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
    "MarginV, Encoding"
)


def fmt_ass_time(t: float) -> str:
    """ASS timestamp H:MM:SS.cc (centisecond resolution)."""
    if t < 0:
        t = 0.0
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def fmt_srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ass_text(cues=None, *, font=FONT_NOMINAL, alignment=2, marginv=40,
             primary_colour="&H00FFFFFF", title="RenderTruth subtitle test") -> str:
    cues = CUES if cues is None else cues
    lines = [
        "[Script Info]",
        f"Title: {title}",
        "ScriptType: v4.00+",
        f"PlayResX: {PLAY_RES_X}",
        f"PlayResY: {PLAY_RES_Y}",
        "ScaledBorderAndShadow: yes",
        "WrapStyle: 2",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        FIELDS,
        STYLE_TEMPLATE.format(font=font, size=FONTSIZE, primary=primary_colour,
                              align=alignment, marginv=marginv),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for start, end, text in cues:
        lines.append(
            f"Dialogue: 0,{fmt_ass_time(start)},{fmt_ass_time(end)},Default,,0,0,0,,{text}"
        )
    return "\n".join(lines) + "\n"


def srt_text(cues=None) -> str:
    cues = CUES if cues is None else cues
    out = []
    for i, (start, end, text) in enumerate(cues, 1):
        out += [str(i), f"{fmt_srt_time(start)} --> {fmt_srt_time(end)}", text, ""]
    return "\n".join(out)


# ------------------------- background -------------------------

def background_frame() -> np.ndarray:
    """Dark blue-grey background with gentle low-frequency texture.

    Luma stays below ~70 everywhere (subtitle band included), so bright glyph
    pixels stand far above the background and a luma threshold segments ink.
    """
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    base = 20.0 + 8.0 * (y / H) + 3.0 * (x / W)
    texture = (
        6.0 * np.sin(x / 43.0 + 0.3) * np.cos(y / 57.0)
        + 4.0 * np.sin((x + 2.0 * y) / 91.0)
        + 2.5 * np.sin(x / 17.0) * np.sin(y / 29.0)
    )
    rng = np.random.default_rng(812)
    grain = rng.normal(0.0, 1.0, (H, W))
    luma = np.clip(base + texture + grain, 0.0, 68.0)
    img = np.empty((H, W, 3), dtype=np.float32)
    img[..., 0] = luma * 0.92
    img[..., 1] = luma * 1.00
    img[..., 2] = luma * 1.18 + 2.0
    return np.clip(img, 0, 90).astype(np.uint8)


def write_bg():
    SUB_DIR.mkdir(parents=True, exist_ok=True)
    frame = background_frame()
    cmd = [
        exe("ffmpeg"), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt709:out_range=limited,format=yuv420p",
        "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv", "-an", str(SUB_DIR / "bg.mp4"),
    ]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for _ in range(N_FRAMES):
            p.stdin.write(frame.tobytes())
    finally:
        p.stdin.close()
    if p.wait() != 0:
        raise SystemExit("ffmpeg background encode failed")


def write_ass_variants():
    SUB_DIR.mkdir(parents=True, exist_ok=True)
    (SUB_DIR / "subs.ass").write_text(ass_text(), encoding="utf-8")
    (SUB_DIR / "source.srt").write_text(srt_text(), encoding="utf-8")
    shifted = [(s + 0.4, e + 0.4, t) for s, e, t in CUES]
    (SUB_DIR / "subs_time.ass").write_text(ass_text(cues=shifted), encoding="utf-8")
    (SUB_DIR / "subs_pos.ass").write_text(ass_text(alignment=1), encoding="utf-8")
    (SUB_DIR / "subs_margin.ass").write_text(ass_text(marginv=200), encoding="utf-8")
    (SUB_DIR / "subs_alpha.ass").write_text(
        ass_text(primary_colour="&H80FFFFFF"), encoding="utf-8")
    (SUB_DIR / "subs_font.ass").write_text(ass_text(font="RTNoSuchFontXYZ"), encoding="utf-8")
    (SUB_DIR / "subs_partial.ass").write_text(ass_text(cues=CUES[:1]), encoding="utf-8")
    (SUB_DIR / "ref_arial.ass").write_text(ass_text(font="Arial"), encoding="utf-8")


# ------------------------- libass burn-in -------------------------

def burn(ass_name: str | None, out_name: str, loglevel: str = "error") -> subprocess.CompletedProcess:
    """Burn ass_name (relative to assets/subs) over bg.mp4 -> out_name.

    ass_name=None re-encodes bg.mp4 without a subtitle filter (simulated export
    whose subtitle track was dropped).
    """
    cmd = [exe("ffmpeg"), "-y", "-loglevel", loglevel, "-i", "bg.mp4"]
    if ass_name is not None:
        cmd += ["-vf", f"ass={ass_name}"]
    cmd += [
        "-frames:v", str(N_FRAMES), "-r", str(FPS),
        "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv", "-an", out_name,
    ]
    p = subprocess.run(cmd, cwd=str(SUB_DIR), capture_output=True)
    if p.returncode != 0:
        raise SystemExit("ffmpeg burn-in failed:\n" + p.stderr.decode(errors="replace"))
    return p


def render_all(verbose: bool = False):
    jobs = [
        ("subs.ass", "clean.mp4"),
        ("subs_time.ass", "fake_time.mp4"),
        ("subs_pos.ass", "fake_pos.mp4"),
        ("subs_margin.ass", "fake_margin.mp4"),
        ("subs_alpha.ass", "fake_alpha.mp4"),
        ("subs_font.ass", "fake_font.mp4"),
        (None, "fake_nosubs.mp4"),
        ("subs_partial.ass", "fake_partial.mp4"),
        ("ref_arial.ass", "ref_arial.mp4"),
    ]
    for ass, out in jobs:
        p = burn(ass, out, loglevel="info" if verbose else "error")
        if verbose:
            log = p.stderr.decode(errors="replace")
            keep = [ln for ln in log.splitlines()
                    if "fontselect" in ln.lower()
                    or ("not found" in ln.lower() and ("font" in ln.lower() or "glyph" in ln.lower()))]
            print(out, "|", " | ".join(keep) if keep else "(no font diagnostics)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("which", choices=["all", "bg", "ass"])
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if a.which in ("all", "bg"):
        write_bg()
        print("bg ->", SUB_DIR / "bg.mp4")
    if a.which in ("all", "ass"):
        write_ass_variants()
        print("ass variants ->", SUB_DIR)
    if a.which == "all":
        render_all(verbose=a.verbose)
        print("rendered exports ->", SUB_DIR)


if __name__ == "__main__":
    main()
