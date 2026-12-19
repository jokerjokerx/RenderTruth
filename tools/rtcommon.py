"""RenderTruth shared helpers (paths, ffmpeg lookup, colour patch layout, probing)."""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
RESULTS = ROOT / "results"


class OptionalDependencyError(ValueError):
    """An experiment needs a Python package not required by the core CLI."""


def nonfinite_json_path(value, path="metrics"):
    """Return the first non-finite number's path, including nested arrays."""
    if isinstance(value, float) and not math.isfinite(value):
        return path
    if isinstance(value, dict):
        children = ((child, f"{path}.{name}") for name, child in value.items())
    elif isinstance(value, (list, tuple)):
        children = ((child, f"{path}[{i}]") for i, child in enumerate(value))
    else:
        return None
    for child, label in children:
        found = nonfinite_json_path(child, label)
        if found:
            return found
    return None


def require_finite_measurement(value, path="metrics"):
    invalid = nonfinite_json_path(value, path)
    if invalid:
        raise ValueError(f"non-finite measurement at {invalid}")


def exe(name: str) -> str:
    env = os.environ.get("RT_" + name.upper())
    if env:
        return env
    p = shutil.which(name)
    if p:
        return p
    raise FileNotFoundError(
        f"{name} not found on PATH; install ffmpeg or set RT_{name.upper()}"
    )


# ---- colour test patch layout (shared by generator and analyzer) ----
# 4 x 4 grid, nominal source RGB values (8-bit, full-range style code values).
PATCHES = [
    ("white",   (235, 235, 235)),
    ("gray50",  (128, 128, 128)),
    ("black",   (16, 16, 16)),
    ("light",   (200, 200, 200)),
    ("dark",    (40, 40, 40)),
    ("red",     (235, 16, 16)),
    ("green",   (16, 235, 16)),
    ("blue",    (16, 16, 235)),
    ("cyan",    (16, 235, 235)),
    ("magenta", (235, 16, 235)),
    ("yellow",  (235, 235, 16)),
    ("skin",    (191, 140, 117)),
    ("orange",  (235, 128, 16)),
    ("purple",  (123, 44, 173)),
    ("teal",    (0, 128, 128)),
    ("pink",    (235, 120, 160)),
]


def patch_rects(w: int, h: int, margin_x: int = 32, margin_y: int = 32):
    cols = rows = 4
    cell_w = (w - 2 * margin_x) // cols
    cell_h = (h - 2 * margin_y) // rows
    out = []
    for i, (name, rgb) in enumerate(PATCHES):
        r, c = divmod(i, cols)
        x = margin_x + c * cell_w
        y = margin_y + r * cell_h
        out.append((name, rgb, x, y, cell_w, cell_h))
    return out


def ffprobe_json(path) -> dict:
    cmd = [
        exe("ffprobe"), "-v", "error", "-count_frames",
        "-print_format", "json", "-show_format", "-show_streams", str(path),
    ]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="replace"))
    return json.loads(p.stdout.decode("utf-8", errors="replace"))


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def spectral_crop_size(w: int, h: int) -> int:
    """Largest power-of-two square (<=2048) centred in the frame, used for FFT."""
    import math
    return min(2048, 1 << int(math.floor(math.log2(min(w, h)))))


def video_stream(info: dict) -> dict:
    return next(s for s in info["streams"] if s["codec_type"] == "video")
