"""Exercise the optional minimum paired-record gate through the public CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "docs" / "regression-demo"


class MinPairs(unittest.TestCase):
    def compare(self, fixture, *args, json_only=True):
        data = DEMO / "fixtures" / fixture
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "regress.py"),
             "--old", str(data / "old"), "--new", str(data / "new"),
             "--thresholds", str(DEMO / "thresholds.json"),
             *(["--json-only"] if json_only else []), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )

    def test_default_still_allows_unpaired_inputs(self):
        run = self.compare("fixture3_unpaired")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)["summary"]["verdict"], "ok")

    def test_zero_pairs_is_inconclusive_in_json_and_saved_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            run = self.compare("fixture3_unpaired", "--min-pairs", "1", "--out", str(report))
            self.assertEqual(run.returncode, 3, run.stderr)
            parsed = json.loads(run.stdout)
            self.assertEqual(parsed, json.loads(report.read_text(encoding="utf-8")))
        summary = parsed["summary"]
        self.assertEqual((summary["paired"], summary["min_pairs"], summary["regressions"],
                          summary["verdict"]), (0, 1, 0, "insufficient_pairs"))

    def test_threshold_boundary_with_one_comparable_pair(self):
        for minimum, code, verdict in [(1, 0, "ok"), (2, 3, "insufficient_pairs")]:
            with self.subTest(minimum=minimum):
                run = self.compare("fixture2_small_drift", "--min-pairs", str(minimum))
                self.assertEqual(run.returncode, code, run.stderr)
                summary = json.loads(run.stdout)["summary"]
                self.assertEqual((summary["paired"], summary["verdict"]), (1, verdict))

    def test_detected_regression_takes_precedence_over_insufficient_pairs(self):
        run = self.compare("fixture1_signal_flip_and_metric", "--min-pairs", "2")
        self.assertEqual(run.returncode, 1, run.stderr)
        summary = json.loads(run.stdout)["summary"]
        self.assertEqual((summary["paired"], summary["min_pairs"], summary["verdict"]),
                         (1, 2, "regression"))
        self.assertGreater(summary["regressions"], 0)

    def test_table_explains_how_to_investigate(self):
        run = self.compare("fixture3_unpaired", "--min-pairs", "1", json_only=False)
        self.assertEqual(run.returncode, 3, run.stderr)
        self.assertIn("0 of 1", run.stdout)
        self.assertIn("unpaired", run.stdout.lower())

    def test_invalid_minimum_is_a_configuration_error(self):
        for invalid in ("-1", "1.5"):
            with self.subTest(invalid=invalid):
                run = self.compare("fixture3_unpaired", "--min-pairs", invalid)
                self.assertEqual(run.returncode, 2)
                self.assertIn("--min-pairs", run.stderr)
                self.assertEqual(run.stdout, "")
