"""The index/adjacency contract runs without FFmpeg or NumPy."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fps_tokens import repeat_token_runs


class TokenRunBounds(unittest.TestCase):
    def test_empty_single_and_distinct_inputs(self):
        for tokens in ([], [0], [0, 1, 2, 3], [None, None]):
            with self.subTest(tokens=tokens):
                self.assertEqual(repeat_token_runs(tokens), [])

    def test_unknown_interrupts_equal_tokens(self):
        self.assertEqual(repeat_token_runs([0, 0, None, None, 0, 0, 0]), [
            {"token": 0, "start_frame": 0, "end_frame": 1, "repeat_pairs": 1},
            {"token": 0, "start_frame": 4, "end_frame": 6, "repeat_pairs": 2},
        ])


class RunCoordinateGates(unittest.TestCase):
    def test_location_only_is_not_a_regression_but_ratio_still_gates(self):
        cli = Path(__file__).resolve().parents[1] / "tools" / "regress.py"
        with tempfile.TemporaryDirectory() as tmp:
            old, new = (Path(tmp) / name for name in ("old.json", "new.json"))
            def record(experiment, start, ratio):
                return {"schema": 1, "experiment": experiment, "app": {"name": "control"},
                        "input": {"file": "s.mp4"}, "export": {"file": "e.mp4"},
                        "metrics": {"repeat_token_ratio": ratio, "repeat_token_runs": [
                            {"start_frame": start, "end_frame": start + 1, "repeat_pairs": 1,
                             "token": start}
                        ]}}
            for exp, new_ratio, code in (("fps", 0.2, 0), ("fps", 0.5, 1), ("plugin", 0.2, 1)):
                with self.subTest(exp=exp, ratio=new_ratio):
                    old.write_text(json.dumps(record(exp, 10, 0.2)), encoding="utf-8")
                    new.write_text(json.dumps(record(exp, 40, new_ratio)), encoding="utf-8")
                    run = subprocess.run([sys.executable, str(cli), "--old", str(old),
                                          "--new", str(new), "--min-pairs", "1", "--json-only"],
                                         capture_output=True, text=True, timeout=15)
                    self.assertEqual(run.returncode, code, run.stderr or run.stdout)
                    pair = json.loads(run.stdout)["pairs"][0]
                    paths = [r["path"] for r in pair["regressions"]]
                    if exp == "fps":
                        self.assertEqual(paths, ["repeat_token_ratio"] if code else [])
                    else:
                        self.assertIn("repeat_token_runs[0].start_frame", paths)
