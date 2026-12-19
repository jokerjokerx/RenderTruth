"""Report destinations must not overwrite a benchmark's inputs."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


CLI = Path(__file__).resolve().parents[1] / "tools" / "regress.py"
SPEC = importlib.util.spec_from_file_location("regress_output_test", CLI)
regress = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(regress)


class ReportDestination(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.old, self.new = [self.root / name / "export.json" for name in ("old", "new")]
        record = {"schema": 1, "app": {"name": "Demo"}, "experiment": "fps",
                  "input": {"file": "source.mp4"}, "export": {"file": "export.mp4"},
                  "metrics": {"sample": 1}}
        for path in (self.old, self.new):
            path.parent.mkdir()
            path.write_text(json.dumps(record), encoding="utf-8")
        self.thresholds = self.root / "thresholds.json"
        self.thresholds.write_text("{}", encoding="utf-8")

    def compare(self, out, old=None, new=None):
        return subprocess.run(
            [sys.executable, str(CLI), "--old", str(old or self.old), "--new", str(new or self.new),
             "--out", str(out), "--thresholds", str(self.thresholds), "--json-only"],
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )

    def test_explicit_inputs_and_thresholds_remain_byte_identical(self):
        for dest in (self.old, self.new, self.thresholds):
            with self.subTest(dest=dest.name):
                before = dest.read_bytes()
                run = self.compare(dest.parent / ".." / dest.parent.name / dest.name)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertEqual(run.stdout, "")
                self.assertIn("--out", run.stderr)
                self.assertEqual(dest.read_bytes(), before)

    def test_scanned_roots_do_not_gain_report_json(self):
        for source in (self.old, self.new):
            with self.subTest(source=source):
                dest = source.parent / "subfolder" / "report.json"
                run = self.compare(dest, self.old.parent, self.new.parent)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertFalse(dest.parent.exists())
                self.assertIn("--out", run.stderr)

    def test_linked_shared_baseline_is_also_an_input(self):
        shared = self.root / "shared-record.json"
        self.old.rename(shared)
        try:
            self.old.symlink_to(shared)
        except (NotImplementedError, OSError):
            self.skipTest("file links not available on this filesystem")
        before = shared.read_bytes()
        run = self.compare(shared, self.old.parent, self.new.parent)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertEqual(shared.read_bytes(), before)

    def test_explicit_files_can_share_a_folder_with_the_report(self):
        dest = self.old.parent / "report.json"
        dest.write_text("previous report", encoding="utf-8")
        run = self.compare(dest)
        self.assertEqual(run.returncode, 0, run.stderr)
        data = json.loads(dest.read_text(encoding="utf-8"))
        self.assertEqual(data, json.loads(run.stdout))
        self.assertEqual(data["summary"]["paired"], 1)

    def test_unscanned_non_json_output_inside_scan_root_is_allowed(self):
        dest = self.old.parent / "report.txt"
        run = self.compare(dest, self.old.parent, self.new.parent)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(dest.read_text(encoding="utf-8"))["summary"]["paired"], 1)

    def test_bad_destination_is_an_input_output_error_without_traceback(self):
        run = self.compare(self.root / "thresholds.json" / "report.json")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, "")
        self.assertIn("--out", run.stderr)
        self.assertNotIn("Traceback", run.stderr)

    def test_failed_write_preserves_previous_report_and_removes_temporary_file(self):
        dest = self.root / "report.json"
        dest.write_text("previous report", encoding="utf-8")
        before = set(self.root.iterdir())

        def unavailable(obj, stream, **kwargs):
            stream.write("partial")
            raise OSError("no space left")

        with mock.patch.object(regress.json, "dump", side_effect=unavailable):
            with self.assertRaises(OSError):
                regress.write_report(dest, {"data": "new report"})
        self.assertEqual(dest.read_text(encoding="utf-8"), "previous report")
        self.assertEqual(set(self.root.iterdir()), before)
