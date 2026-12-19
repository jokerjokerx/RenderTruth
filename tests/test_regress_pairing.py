"""The version gate compares the same source, not just identical filenames."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "tools" / "regress.py"


class SourceIdentity(unittest.TestCase):
    def compare(self, old_sha, new_sha):
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("old.json", "new.json")]
            for path, sha, defect in zip(paths, (old_sha, new_sha), (False, True)):
                source = {"file": "reference.mp4"}
                if sha is not None:
                    source["sha256"] = sha
                record = {"schema": 1, "experiment": "fps", "app": {"name": "Demo"},
                          "input": source, "export": {"file": "export.mp4"},
                          "metrics": {"signals": {"duplicate_frames_gt_5pct": defect}}}
                path.write_text(json.dumps(record), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(CLI), "--old", str(paths[0]), "--new", str(paths[1]),
                 "--json-only"], capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
        self.assertIn(run.returncode, (0, 1), run.stderr)
        return run.returncode, json.loads(run.stdout)

    def test_conflicting_hashes_never_gate_on_a_shared_filename(self):
        code, report = self.compare("a" * 64, "b" * 64)
        self.assertEqual(code, 0)
        self.assertEqual(report["summary"]["paired"], 0)
        self.assertEqual(report["regressions"], [])
        self.assertEqual({(r["side"], r["input"]) for r in report["unpaired"]},
                         {("old", "sha:" + "a" * 64), ("new", "sha:" + "b" * 64)})

    def test_same_hash_case_insensitive_without_a_change_warning(self):
        code, report = self.compare("a" * 64, "A" * 64)
        self.assertEqual(code, 1)
        self.assertEqual(report["pairs"][0]["match"], "exact")
        self.assertEqual(report["pairs"][0]["warnings"], [])

    def test_missing_hashes_preserve_legacy_filename_matching(self):
        for old, new, match in [(None, "b" * 64, "fallback_names"),
                                ("a" * 64, None, "fallback_names"), (None, None, "exact")]:
            with self.subTest(old=old, new=new):
                code, report = self.compare(old, new)
                self.assertEqual(code, 1)
                self.assertEqual(report["pairs"][0]["match"], match)
                self.assertEqual(bool(report["pairs"][0]["warnings"]), match == "fallback_names")
