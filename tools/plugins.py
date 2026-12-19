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
import inspect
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
    """Return the analyzer for a built-in or dynamically discovered experiment."""
    if exp in BUILTIN:
        return getattr(importlib.import_module("analyze"), f"analyze_{exp}")
    sys.path.insert(0, str(TOOLS))
    mod = importlib.import_module(f"analyze_{exp}")
    return getattr(mod, f"analyze_{exp}")


class AnalyzerReferenceError(ValueError):
    """The requested reference cannot be passed to this analyzer."""


def invoke_analyzer(fn, path, reference=None, *, explicit_reference=False, legacy_aliases=False):
    """Bind the documented ref argument before one invocation; never retry an analyzer error."""
    signature = inspect.signature(fn)
    parameters = list(signature.parameters.values())[1:]
    reference_param = next((p for p in parameters if p.name == "ref" and
                            p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)), None)
    if reference_param is None and legacy_aliases:
        # The archive verifier historically supports named reference aliases.
        aliases = ("ref", "source", "oracle", "input", "original")
        reference_param = next((p for p in parameters if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
                                and any(token in p.name.lower() for token in aliases)), None)
    accepts_kwargs = any(p.kind == p.VAR_KEYWORD for p in parameters)
    args, kwargs = [path], {}
    if reference_param is not None and (reference is not None or explicit_reference):
        if reference_param.kind == reference_param.POSITIONAL_ONLY:
            for param in parameters[:parameters.index(reference_param)]:
                if param.default is param.empty:
                    raise AnalyzerReferenceError(f"cannot pass --ref without parameter {param.name}")
                args.append(param.default)
            args.append(reference)
        else:
            kwargs[reference_param.name] = reference
    elif accepts_kwargs and (reference is not None or explicit_reference):
        kwargs["ref"] = reference
    elif explicit_reference:
        name = getattr(fn, "__name__", type(fn).__name__)
        raise AnalyzerReferenceError(f"{name} does not accept --ref; omit it for this experiment")
    signature.bind(*args, **kwargs)
    return fn(*args, **kwargs)
