"""Dynamic experiment discovery for the RenderTruth CLI layer.

New experiment modules follow this naming contract:
  tools/gen_<exp>.py      -> `python tools/gen_<exp>.py` writes assets/<exp>/
  tools/analyze_<exp>.py  -> analyze_<exp>(path, ref=None) -> dict (+ __main__ CLI)
  tools/exp_<exp>.py      -> optional custom driver (e.g. multigen, hwenc)

The three built-in experiments (pseudo4k, fps, color) stay in analyze.py;
everything else is discovered from the file names.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
BUILTIN = ["pseudo4k", "fps", "color"]


def discover(kind: str) -> dict[str, Path]:
    """Find `tools/{kind}_<exp>.py` modules -> {exp: path}, sorted."""
    out: dict[str, Path] = {}
    for p in sorted(TOOLS.glob(f"{kind}_*.py")):
        name = p.stem[len(kind) + 1:]
        if name and p.name != f"{kind}.py":
            out[name] = p
    return out


def analyzer_experiments() -> list[str]:
    extra = [e for e in discover("analyze") if e not in BUILTIN]
    return BUILTIN + extra


def generator_experiments() -> list[str]:
    extra = sorted(e for e in discover("gen") if e not in BUILTIN and e != "assets")
    return BUILTIN + extra


def load_analyzer(exp: str):
    """Return the analyze_<exp> callable for a non-builtin experiment."""
    sys.path.insert(0, str(TOOLS))
    mod = importlib.import_module(f"analyze_{exp}")
    return getattr(mod, f"analyze_{exp}")
