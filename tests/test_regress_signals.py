"""End-to-end polarity tests. Run: python -m unittest discover -s tests -v"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "tools" / "regress.py"


class SignalPolarity(unittest.TestCase):
    def compare(self, experiment, old, new, expected_exit):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("old.json", "new.json")]
            for path, metrics in zip(paths, (old, new)):
                record = {
                    "schema": 1, "experiment": experiment, "metrics": metrics,
                    "app": {"name": "Demo", "version": path.stem},
                    "input": {"file": "reference.mp4"}, "export": {"file": "export.mp4"},
                }
                path.write_text(json.dumps(record), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(CLI), "--old", str(paths[0]), "--new", str(paths[1]),
                 "--json-only"], capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
        self.assertEqual(run.returncode, expected_exit, run.stderr or run.stdout)
        report = json.loads(run.stdout)
        self.assertEqual(report["summary"]["paired"], 1)
        self.assertEqual(report["summary"]["regressions"], expected_exit)
        return {s["path"]: (s["old"], s["new"], s["status"])
                for s in report["pairs"][0]["signals"]}

    @staticmethod
    def measured(mean):
        return {"vmaf": {"mean": mean}, "signals": {"vmaf_ge_90": mean >= 90}}

    def test_vmaf_both_directions_and_inclusive_threshold(self):
        for old, new, code, label in [(90.01, 89.99, 1, "regression"),
                                       (89.99, 90.01, 0, "improved"),
                                       (90, 90.01, 0, "ok")]:
            with self.subTest(old=old, new=new):
                result = self.compare("hwenc", self.measured(old), self.measured(new), code)
                self.assertEqual(result["signals.vmaf_ge_90"], (old >= 90, new >= 90, label))

    def test_unavailable_vmaf_is_not_a_failed_measurement(self):
        measured = self.measured(91)
        for missing in [
            {"vmaf": {}, "signals": {"vmaf_ge_90": False}},  # legacy producer
            {"vmaf": {"mean": None}, "signals": {}},        # no usable measurement
        ]:
            with self.subTest(missing=missing):
                fwd = self.compare("hwenc", measured, missing, 0)
                rev = self.compare("hwenc", missing, measured, 0)
                self.assertEqual(fwd["signals.vmaf_ge_90"], (True, None, "info_only_old"))
                self.assertEqual(rev["signals.vmaf_ge_90"], (None, True, "info_only_new"))

    def test_other_signals_keep_their_documented_meanings(self):
        for exp, name, on, off in [
            ("hwenc", "actual_bitrate_within_10pct", "improved", "regression"),
            ("hwenc", "psnr_avg_ge_35db", "improved", "regression"),
            ("subs", "all_clear", "improved", "regression"),
            ("subs", "reference_used", "info", "info"),
            ("fps", "duplicate_frames_gt_5pct", "regression", "improved"),
            ("my_plugin", "all_clear", "regression", "improved"),  # no name guessing
        ]:
            for a, b, label in [(False, True, on), (True, False, off)]:
                with self.subTest(exp=exp, name=name, new=b):
                    result = self.compare(exp, {"signals": {name: a}}, {"signals": {name: b}},
                                          int(label == "regression"))
                    self.assertEqual(result["signals." + name], (a, b, label))


if __name__ == "__main__":
    unittest.main()
