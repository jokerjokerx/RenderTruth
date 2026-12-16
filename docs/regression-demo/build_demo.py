#!/usr/bin/env python3
"""Build synthetic old/new record fixtures and run tools/regress.py on each.

Run from the RenderTruth repo root:
  python docs/regression-demo/build_demo.py

Writes:
  docs/regression-demo/fixtures/<name>/{old,new}/record.json
  docs/regression-demo/thresholds.json
  docs/regression-demo/reports/<name>.json
  results/demo/regression_demo.json          (combined demo conclusion)
"""
from __future__ import annotations

import datetime
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DEMO = Path(__file__).resolve().parent
ROOT = DEMO.parents[1]
TOOL = ROOT / "tools" / "regress.py"
THRESH = DEMO / "thresholds.json"
FIX = DEMO / "fixtures"
REPORTS = DEMO / "reports"
RESULT = ROOT / "results" / "demo" / "regression_demo.json"

INPUT_SHA = hashlib.sha256(b"renderTruth-fixture-source-bars").hexdigest()
INPUT_FILE = "assets/color/source_bars.mp4"
PROBE = {
    "width": 1920,
    "height": 1080,
    "codec": "h264",
    "bit_rate": "4000000",
    "audio_streams": [],
}
SIGNAL = "colour_shift_vs_ref_gt2"

THRESHOLD_OBJ = {
    "default": {"abs": 0.1, "rel": 0.05},
    "metrics": {
        "mean_dE2000_vs_ref": {"abs": 2.0},
        "max_dE2000_vs_ref": {"abs": 2.0},
        "mean_dE2000_vs_nominal": {"abs": 2.0},
        "max_dE2000_vs_nominal": {"abs": 2.0},
        "hi_retention_vs_ref_db": {"abs": 0.5},
        "hi_deficit_vs_ref_db": {"abs": 0.5},
        "effective_content_fps": {"abs": 0.5, "rel": 0.02},
        "repeat_token_ratio": {"abs": 0.02},
        "pixel_duplicate_ratio": {"abs": 0.02},
    },
    "ignore": ["*.got_rgb", "*.nominal_rgb", "*.ref_rgb", "*.dRGB_vs_nominal"],
    "info": ["custom_score"],
}

EXPECT = {
    "fixture1_signal_flip_and_metric": {
        "exit": 1, "paired": 1, "unpaired": 0, "regressions": 2,
        "signal_regressions": 1, "numeric_regressions": 1,
    },
    "fixture2_small_drift": {
        "exit": 0, "paired": 1, "unpaired": 0, "regressions": 0,
        "signal_regressions": 0, "numeric_regressions": 0,
    },
    "fixture3_unpaired": {
        "exit": 0, "paired": 0, "unpaired": 2, "regressions": 0,
        "signal_regressions": 0, "numeric_regressions": 0,
    },
}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def record(tag, version, export_name, metrics, when, note):
    return {
        "schema": 1,
        "id": "%s_color_demoeditor_v%s" % (tag, version),
        "captured_at": when,
        "experiment": "color",
        "app": {
            "name": "DemoEditor",
            "version": version,
            "export_params": "1920x1080 / 30fps / crf18",
        },
        "machine": {
            "platform": "synthetic-fixture",
            "python": "3.14.3",
            "gpu": "synthetic",
        },
        "input": {"file": INPUT_FILE, "sha256": INPUT_SHA},
        "export": {
            "file": export_name,
            "sha256": digest("export:%s:%s:%s" % (tag, version, export_name)),
            "probe": dict(PROBE),
        },
        "metrics": metrics,
        "notes": note,
    }


def color_metrics(mean_ref, max_ref, mean_nom, max_nom, signal, extra=None):
    m = {
        "mean_dE2000_vs_ref": mean_ref,
        "max_dE2000_vs_ref": max_ref,
        "mean_dE2000_vs_nominal": mean_nom,
        "max_dE2000_vs_nominal": max_nom,
        "signals": {SIGNAL: signal},
        "probe": dict(PROBE),
    }
    if extra:
        m.update(extra)
    return m


def build_fixtures():
    old_ts = "2026-12-16T01:00:00-08:00"
    new_ts = "2026-12-16T02:00:00-08:00"
    fx = []

    fx.append({
        "name": "fixture1_signal_flip_and_metric",
        "description": "app 1.0 -> 2.0: mean_dE2000_vs_ref 0.30 -> 3.40, signal false -> true",
        "old": record(
            "f1", "1.0", "demoeditor_export.mp4",
            color_metrics(0.30, 1.20, 0.35, 1.40, False),
            old_ts, "clean baseline (synthetic)",
        ),
        "new": record(
            "f1", "2.0", "demoeditor_export.mp4",
            color_metrics(3.40, 2.00, 0.38, 1.50, True),
            new_ts, "regressed (synthetic)",
        ),
    })

    fx.append({
        "name": "fixture2_small_drift",
        "description": "app 1.0 -> 1.1: tiny drift inside thresholds, signal stays false",
        "old": record(
            "f2", "1.0", "demoeditor_export.mp4",
            color_metrics(0.30, 1.20, 0.35, 1.40, False,
                          {"custom_metric": 1.00, "custom_score": 5.0}),
            old_ts, "baseline (synthetic)",
        ),
        "new": record(
            "f2", "1.1", "demoeditor_export.mp4",
            color_metrics(0.34, 1.25, 0.355, 1.42, False,
                          {"custom_metric": 1.03, "custom_score": 5.2}),
            new_ts, "small drift (synthetic)",
        ),
    })

    fx.append({
        "name": "fixture3_unpaired",
        "description": "export filename changed -> no pair; drift in unpaired record must not be reported",
        "old": record(
            "f3", "1.0", "demoeditor_export.mp4",
            color_metrics(0.30, 1.20, 0.35, 1.40, False),
            old_ts, "unpaired old (synthetic)",
        ),
        "new": record(
            "f3", "2.0", "demoeditor_export_v2.mp4",
            color_metrics(4.00, 6.00, 0.40, 1.50, True),
            new_ts, "unpaired new (synthetic)",
        ),
    })
    return fx


def check_fixture(name, exit_code, report):
    problems = []
    exp = EXPECT[name]
    if exit_code != exp["exit"]:
        problems.append("exit code %s != expected %s" % (exit_code, exp["exit"]))
    s = report["summary"]
    for field in ("paired", "unpaired", "regressions",
                  "signal_regressions", "numeric_regressions"):
        if s[field] != exp[field]:
            problems.append("summary.%s=%s != expected %s" % (field, s[field], exp[field]))
    want_verdict = "regression" if exp["regressions"] else "ok"
    if s["verdict"] != want_verdict:
        problems.append("verdict=%s != expected %s" % (s["verdict"], want_verdict))

    if name == "fixture1_signal_flip_and_metric":
        paths = sorted(r["path"] for r in report["regressions"])
        want = ["mean_dE2000_vs_ref", "signals.colour_shift_vs_ref_gt2"]
        if paths != want:
            problems.append("regression paths %s != %s" % (paths, want))
    if name == "fixture2_small_drift":
        rows = [r for p in report["pairs"] for r in p["results"]
                if r["path"] == "custom_metric"]
        if len(rows) != 1:
            problems.append("custom_metric row missing")
        elif not rows[0]["threshold"]["unthresholded"]:
            problems.append("custom_metric should be marked unthresholded")
        elif rows[0]["status"] != "ok":
            problems.append("custom_metric should not regress")
    if name == "fixture3_unpaired":
        sides = sorted(u["side"] for u in report["unpaired"])
        if sides != ["new", "old"]:
            problems.append("unpaired sides %s != ['new', 'old']" % sides)
        if report["pairs"]:
            problems.append("unexpectedly paired %d" % len(report["pairs"]))
    return problems


def main():
    write_json(THRESH, THRESHOLD_OBJ)
    REPORTS.mkdir(parents=True, exist_ok=True)
    results = []
    for fx in build_fixtures():
        name = fx["name"]
        old_path = FIX / name / "old" / "record.json"
        new_path = FIX / name / "new" / "record.json"
        write_json(old_path, fx["old"])
        write_json(new_path, fx["new"])
        report_path = REPORTS / (name + ".json")
        cmd = [
            sys.executable, str(TOOL),
            "--old", str(old_path), "--new", str(new_path),
            "--thresholds", str(THRESH), "--out", str(report_path),
        ]
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True,
                              text=True, encoding="utf-8")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        problems = check_fixture(name, proc.returncode, report)
        if proc.stderr.strip():
            problems.append("unexpected stderr: " + proc.stderr.strip()[:200])
        rel = lambda p: p.relative_to(ROOT).as_posix()
        command = (
            "python tools/regress.py --old %s --new %s --thresholds %s --out %s"
            % (rel(old_path), rel(new_path), rel(THRESH), rel(report_path))
        )
        results.append({
            "name": name,
            "description": fx["description"],
            "old": rel(old_path),
            "new": rel(new_path),
            "command": command,
            "expected_exit": EXPECT[name]["exit"],
            "exit_code": proc.returncode,
            "passed": not problems,
            "problems": problems,
            "stdout_table": proc.stdout,
            "report": report,
        })

    all_passed = all(r["passed"] for r in results)
    combined = {
        "schema": 1,
        "tool": "tools/regress.py",
        "demo_builder": "docs/regression-demo/build_demo.py",
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "thresholds_file": THRESH.relative_to(ROOT).as_posix(),
        "summary": {
            "fixtures": len(results),
            "passed": sum(1 for r in results if r["passed"]),
            "all_passed": all_passed,
        },
        "fixtures": results,
    }
    write_json(RESULT, combined)
    for r in results:
        print("%s: exit=%d expected=%d passed=%s" % (
            r["name"], r["exit_code"], r["expected_exit"], r["passed"]))
        for p in r["problems"]:
            print("  PROBLEM: %s" % p)
    print("wrote %s" % RESULT)
    print("all_passed=%s" % all_passed)
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
