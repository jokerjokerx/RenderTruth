#!/usr/bin/env python3
"""RenderTruth test-asset generator.

Generates (under assets/):
  pseudo4k/source_4k.mp4          3840x2160 30fps 1s, flat-spectrum luma noise
  pseudo4k/source_1080.mp4        1920x1080 30fps 1s, flat-spectrum noise, 1080p grid
  pseudo4k/upscale_reference.mp4  source_4k -> 1080p -> bicubic 4K (simulated fake 4K)
  pseudo4k/_true_export.mp4       simulated true 4K export (demo fixture)
  fps/source_60fps.mp4            1280x720 60fps 2s, per-frame unique 10-bit token
  fps/_true_60fps.mp4             simulated true 60fps export (demo fixture)
  fps/_fake_60fps.mp4             simulated 30fps->60fps duplicate export (demo fixture)
  color/source_bars.mp4           1920x1080 30fps 1s, 16 patches
  color/_shifted.mp4              simulated gamma/brightness shift (demo fixture)
  color/bars_nominal.json         patch name -> nominal RGB

`all` then chains the plugin generators (gen_audio --demo-exports, gen_hdr
--assets-only, gen_subs all), so every asset used by the analyzable demo
records in results/demo/ exists after one command.

`missing-core` generates only missing inputs for the fast verification harness.

Usage:  python tools/gen_assets.py all
"""
from __future__ import annotations

import argparse
import errno
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import ASSETS, PATCHES, exe, patch_rects, spectral_crop_size

# ---------------- ffmpeg helpers ----------------

def write_clip(path: Path, frames, w: int, h: int, fps: int, crf: int = 8, gop: int | None = None):
    """Pipe raw rgb24 frames into libx264 (yuv420p, bt709, limited range)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        exe("ffmpeg"), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt709:out_range=limited,format=yuv420p",
        "-c:v", "libx264", "-preset", "fast", "-crf", str(crf), "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv",
    ]
    if gop:
        cmd += ["-g", str(gop)]
    cmd += [str(path)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for f in frames:
            p.stdin.write(f.tobytes())
    finally:
        p.stdin.close()
    if p.wait() != 0:
        raise SystemExit(f"ffmpeg encode failed: {path}")


def run(cmd):
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise SystemExit("ffmpeg failed:\n" + r.stderr.decode(errors="replace"))


# ---------------- pseudo 4K ----------------

def broadband_noise_rgb(w: int, h: int, seed: int = 20261216) -> np.ndarray:
    """Flat-spectrum (white) luma noise: every radial frequency band gets equal
    excitation, so an encoder / resize chain's frequency response is directly
    readable from the spectrum. Zone-plate chirps were tried first and proved
    unsuitable (their radial power falls with frequency, so the >1080p band was
    empty before any software touched it)."""
    rng = np.random.default_rng(seed)
    g = rng.integers(0, 256, (h, w), dtype=np.uint8)
    return np.repeat(g[..., None], 3, axis=2)


def write_source_4k(path):
    n4 = broadband_noise_rgb(3840, 2160, seed=20261216)
    write_clip(path, (n4 for _ in range(30)), 3840, 2160, 30, crf=8)


def gen_pseudo4k():
    out = ASSETS / "pseudo4k"
    write_source_4k(out / "source_4k.mp4")
    n1 = broadband_noise_rgb(1920, 1080, seed=20261217)
    write_clip(out / "source_1080.mp4", (n1 for _ in range(30)), 1920, 1080, 30, crf=8)
    # Simulated fake 4K: take the 4K source, downscale to 1080p, upscale back to 4K.
    run([
        exe("ffmpeg"), "-y", "-loglevel", "error", "-i", str(out / "source_4k.mp4"),
        "-vf", "scale=1920:1080:flags=area,scale=3840:2160:flags=bicubic",
        "-c:v", "libx264", "-preset", "fast", "-crf", "8", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv", str(out / "upscale_reference.mp4"),
    ])
    # Simulated true 4K export; flags reproduce results/demo/pseudo4k_true.json.
    run([
        exe("ffmpeg"), "-y", "-loglevel", "error", "-i", str(out / "source_4k.mp4"),
        "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p",
        str(out / "_true_export.mp4"),
    ])
    print("pseudo4k assets ->", out)


# ---------------- fps token ----------------

FPS_W, FPS_H, FPS_BITS, TOK_BLOCK, TOK_GAP, TOK_X0, TOK_Y0 = 1280, 720, 10, 56, 8, 40, 40


def fps_frame(n: int) -> np.ndarray:
    img = np.full((FPS_H, FPS_W, 3), 128, dtype=np.uint8)
    for i in range(FPS_BITS):
        bit = (n >> i) & 1
        x = TOK_X0 + i * (TOK_BLOCK + TOK_GAP)
        img[TOK_Y0:TOK_Y0 + TOK_BLOCK, x:x + TOK_BLOCK] = 255 if bit else 0
    bx = (n * 17) % (FPS_W - 140)
    img[240:320, bx:bx + 140] = (0, 180, 255)
    by = (n * 9) % (FPS_H - 100)
    img[by:by + 100, 980:1080] = (255, 120, 0)
    return img


def write_source_fps(path):
    frames = (fps_frame(n) for n in range(120))
    write_clip(path, frames, FPS_W, FPS_H, 60, crf=12, gop=60)


def gen_fps():
    out = ASSETS / "fps"
    write_source_fps(out / "source_60fps.mp4")
    src = str(out / "source_60fps.mp4")
    # Simulated true 60fps export and 30fps-content-duplicated-to-60 export;
    # flags reproduce results/demo/fps_true.json and fps_fake.json.
    run([
        exe("ffmpeg"), "-y", "-loglevel", "error", "-i", src,
        "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
        "-r", "60", str(out / "_true_60fps.mp4"),
    ])
    run([
        exe("ffmpeg"), "-y", "-loglevel", "error", "-i", src,
        "-vf", "fps=30", "-r", "60",
        "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
        str(out / "_fake_60fps.mp4"),
    ])
    print("fps assets ->", out)


# ---------------- colour ----------------

def color_frame(w: int = 1920, h: int = 1080) -> np.ndarray:
    img = np.zeros((h, w, 3), dtype=np.uint8)
    for _name, rgb, x, y, cw, ch in patch_rects(w, h):
        img[y:y + ch, x:x + cw] = rgb
    return img


def write_source_color(path):
    fr = color_frame()
    write_clip(path, (fr for _ in range(30)), 1920, 1080, 30, crf=8, gop=30)


def write_bars_nominal(path):
    path.write_text(json.dumps({n: list(c) for n, c in PATCHES}, indent=2), encoding="utf-8")


def gen_color():
    out = ASSETS / "color"
    write_source_color(out / "source_bars.mp4")
    # Simulated gamma/brightness-shifted export; flags reproduce color_shift.json.
    run([
        exe("ffmpeg"), "-y", "-loglevel", "error", "-i", str(out / "source_bars.mp4"),
        "-vf", "eq=gamma=1.08:brightness=0.02",
        "-c:v", "libx264", "-preset", "fast", "-crf", "12", "-pix_fmt", "yuv420p",
        str(out / "_shifted.mp4"),
    ])
    write_bars_nominal(out / "bars_nominal.json")
    print("color assets ->", out)


def create_missing_source(path, write_source):
    """Finish encoding next to the destination and atomically publish without replacing it."""
    if path.is_file():
        return False
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"not a regular source file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".rt-source-", dir=path.parent) as directory:
        staged = Path(directory) / path.name
        write_source(staged)
        if not staged.is_file() or not staged.stat().st_size:
            raise OSError(f"no usable source was generated: {path}")
        try:
            if os.name == "nt":
                # Windows rename fails rather than replacing an existing file.
                os.rename(staged, path)
            else:
                # POSIX rename could replace the destination; a hard link will not.
                os.link(staged, path)
        except FileExistsError:
            if path.is_file():
                return False  # Another run finished first; preserve its file.
            raise
        except OSError as error:
            unsupported = {errno.EXDEV, errno.ENOSYS, errno.EPERM,
                           getattr(errno, "ENOTSUP", -1), getattr(errno, "EOPNOTSUPP", -1)}
            if error.errno not in unsupported:
                raise
            raise OSError(f"cannot atomically publish {path}: {error}; "
                          "use a local filesystem that supports atomic new-file promotion") from error
    return True


def gen_missing_core_sources():
    sources = {
        "pseudo4k/source_4k.mp4": write_source_4k,
        "fps/source_60fps.mp4": write_source_fps,
        "color/source_bars.mp4": write_source_color,
        "color/bars_nominal.json": write_bars_nominal,
    }
    for relative, writer in sources.items():
        if create_missing_source(ASSETS / relative, writer):
            print(f"core source created: {relative}")


def main():
    from plugins import generator_experiments

    ap = argparse.ArgumentParser()
    ap.add_argument("which", choices=["all", "missing-core"] + generator_experiments())
    a = ap.parse_args()
    if a.which == "missing-core":
        try:
            gen_missing_core_sources()
        except OSError as error:
            ap.exit(2, f"gen_assets.py: {error}\n")
        return
    if a.which in ("all", "pseudo4k"):
        gen_pseudo4k()
    if a.which in ("all", "fps"):
        gen_fps()
    if a.which in ("all", "color"):
        gen_color()
    if a.which == "all":
        extras = [e for e in generator_experiments() if e not in ("pseudo4k", "fps", "color")]
    elif a.which in ("pseudo4k", "fps", "color"):
        extras = []
    else:
        extras = [a.which]
    # Extra generators take flags: gen_subs needs a sub-command, gen_audio only
    # renders demo exports on request, and gen_hdr --assets-only avoids
    # rewriting its tracked results JSON while regenerating assets.
    extra_args = {"audio": ["--demo-exports"], "hdr": ["--assets-only"], "subs": ["all"]}
    for exp in extras:
        script = Path(__file__).resolve().parent / f"gen_{exp}.py"
        r = subprocess.run([sys.executable, str(script), *extra_args.get(exp, [])])
        if r.returncode != 0:
            raise SystemExit(f"gen_{exp}.py exited {r.returncode}")


if __name__ == "__main__":
    main()
