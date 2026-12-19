#!/usr/bin/env python3
"""Record one experiment run as a reproducible JSON result.

Usage:
  python tools/record.py --experiment pseudo4k --app "CapCut" --version "6.0" \
     --params "4K / 60fps / 100Mbps" \
     --input assets/pseudo4k/source_4k.mp4 --export D:/exports/capcut_4k.mp4 \
     [--expect-input-sha256 DIGEST] [--ref assets/pseudo4k/source_4k.mp4] [--notes "..."] [--out results/....json]

The record stores: environment, input/export sha256 + ffprobe summary, computed metrics.
"""
from __future__ import annotations

import argparse
import datetime
import json
import platform
import re
import sys
import unicodedata
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import RESULTS, sha256_file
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


def sha256_argument(value):
    if not re.fullmatch("[0-9a-fA-F]{64}", value):
        raise argparse.ArgumentTypeError("expected exactly 64 hexadecimal digits")
    return value.lower()


def app_slug(name):
    """Filename-only label: preserve Unicode words, not separators or device punctuation."""
    label = re.sub(r"[^\w.-]+", "-", unicodedata.normalize("NFC", name)).strip("._-")
    # Bound bytes, not characters, so long CJK names also fit a path component.
    return label.encode("utf-8")[:64].decode("utf-8", errors="ignore").rstrip("._-") or "app"


def source_stamp(path):
    stat = Path(path).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def check_source(path, expected, stamp):
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError(f"input SHA-256 mismatch: expected {expected}, got {actual}")
    if source_stamp(path) != stamp:
        raise ValueError("input changed during capture; keep the source unchanged and retry")
    return actual


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", required=True, choices=analyzer_experiments())
    ap.add_argument("--app", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--params", default="", help="export settings as shown by the app")
    ap.add_argument("--input", required=True)
    ap.add_argument("--expect-input-sha256", type=sha256_argument, metavar="DIGEST",
                    help="only record if the source matches this previous input.sha256")
    ap.add_argument("--export", required=True)
    ap.add_argument("--ref", default=None, help="reference file for the analyzer (source/oracle)")
    ap.add_argument("--notes", default="")
    ap.add_argument("--out", default=None, help="new output file; existing files are not overwritten")
    ap.add_argument("--machine", default=None)
    a = ap.parse_args(argv)
    try:
        capture(a)
    except (ValueError, OSError) as error:
        ap.exit(2, f"record.py: {error}\n")


def capture(a):
    stamp = digest = None
    if a.expect_input_sha256:
        stamp = source_stamp(a.input)
        digest = check_source(a.input, a.expect_input_sha256, stamp)
    if a.out and Path(a.out).exists():
        raise ValueError(f"--out already exists; choose a new record path: {a.out}")

    from analyze import analyze_color, analyze_fps, analyze_pseudo4k, probe_summary
    exp = a.export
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
    # Parallel captures may finish at the same clock tick, even with different exports.
    rid = f"{now:%Y%m%d-%H%M%S}_{a.experiment}_{app_slug(a.app)}_{uuid.uuid4().hex}"
    rec = {
        "schema": 1,
        "id": rid,
        "captured_at": now.isoformat(timespec="microseconds"),
        "experiment": a.experiment,
        "app": {"name": a.app, "version": a.version, "export_params": a.params},
        "machine": a.machine or {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "gpu": gpu_string(),
        },
        "input": {"file": str(Path(a.input)), "sha256": digest or sha256_file(a.input)},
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
    payload = json.dumps(rec, ensure_ascii=False, indent=2)
    out.parent.mkdir(parents=True, exist_ok=True)
    if digest is not None:
        try:
            check_source(a.input, digest, stamp)
        except (OSError, ValueError) as error:
            raise ValueError(f"input changed during capture; no record written: {error}") from error
    try:
        with out.open("x", encoding="utf-8") as stream:
            stream.write(payload)
    except FileExistsError as error:
        raise ValueError(f"output already exists; choose a new record path: {out}") from error
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(json.dumps({"written": str(out), "signals": metrics.get("signals", {})},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
