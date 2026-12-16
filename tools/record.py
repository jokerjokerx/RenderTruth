#!/usr/bin/env python3
"""Record one experiment run as a reproducible JSON result.

Usage:
  python tools/record.py --experiment pseudo4k --app "CapCut" --version "6.0" \
     --params "4K / 60fps / 100Mbps" \
     --input assets/pseudo4k/source_4k.mp4 --export D:/exports/capcut_4k.mp4 \
     [--ref assets/pseudo4k/source_4k.mp4] [--notes "..."] [--out results/....json]

The record stores: environment, input/export sha256 + ffprobe summary, computed metrics.
"""
from __future__ import annotations

import argparse
import datetime
import json
import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import RESULTS, sha256_file
from analyze import analyze_color, analyze_fps, analyze_pseudo4k, probe_summary
from plugins import analyzer_experiments, load_analyzer


def gpu_string() -> str:
    try:
        import subprocess
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name"],
            capture_output=True, timeout=20)
        if r.returncode == 0:
            return "; ".join(x.strip() for x in r.stdout.decode(errors="replace").splitlines() if x.strip())
    except Exception:
        pass
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", required=True, choices=analyzer_experiments())
    ap.add_argument("--app", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--params", default="", help="export settings as shown by the app")
    ap.add_argument("--input", required=True)
    ap.add_argument("--export", required=True)
    ap.add_argument("--ref", default=None, help="reference file for the analyzer (source/oracle)")
    ap.add_argument("--notes", default="")
    ap.add_argument("--out", default=None)
    ap.add_argument("--machine", default=None)
    a = ap.parse_args()

    exp = a.export if a.ref is None else a.export
    if a.experiment == "pseudo4k":
        metrics = analyze_pseudo4k(exp, a.ref or a.input)
    elif a.experiment == "fps":
        metrics = analyze_fps(exp)
    elif a.experiment == "color":
        metrics = analyze_color(exp, a.ref or a.input)
    else:
        fn = load_analyzer(a.experiment)
        try:
            metrics = fn(exp, ref=a.ref or a.input)
        except TypeError:
            metrics = fn(exp)

    now = datetime.datetime.now().astimezone()
    rid = f"{now:%Y%m%d-%H%M%S}_{a.experiment}_{a.app.replace(' ', '-')}"
    rec = {
        "schema": 1,
        "id": rid,
        "captured_at": now.isoformat(timespec="seconds"),
        "experiment": a.experiment,
        "app": {"name": a.app, "version": a.version, "export_params": a.params},
        "machine": a.machine or {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "gpu": gpu_string(),
        },
        "input": {"file": str(Path(a.input)), "sha256": sha256_file(a.input)},
        "ref": (str(Path(a.ref)) if a.ref else None),
        "ref_sha256": (sha256_file(a.ref) if a.ref else None),
        "export": {
            "file": str(Path(a.export)), "sha256": sha256_file(a.export),
            "probe": probe_summary(a.export),
        },
        "metrics": metrics,
        "notes": a.notes,
    }
    out = Path(a.out) if a.out else (RESULTS / a.experiment / (rid + ".json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(json.dumps({"written": str(out), "signals": metrics.get("signals", {})},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
