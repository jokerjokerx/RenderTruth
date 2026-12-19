"""Exercise evidence recording through the CLI and its public analyzer plugin contract."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"


@unittest.skipUnless(importlib.util.find_spec("numpy") and
                     shutil.which(os.environ.get("RT_FFPROBE") or "ffprobe"),
                     "requires numpy and ffprobe")
class ReferenceCapture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tools = self.root / "tools"
        shutil.copytree(TOOLS, self.tools, ignore=shutil.ignore_patterns("__pycache__"))
        self.ref = self.root / "oracle.ppm"
        self.ref.write_bytes(b"P6\n1 1\n255\n\xff\xff\xff")
        self.clip = self.root / "export.ppm"
        self.clip.write_bytes(b"P6\n1 1\n255\n\0\0\0")
        self.out = self.root / "record.json"

    def record(self, plugin, *flags, experiment="fixture"):
        (self.tools / "analyze_fixture.py").write_text(textwrap.dedent(plugin), encoding="utf-8")
        return subprocess.run([sys.executable, str(self.tools / "record.py"),
                               "--experiment", experiment, "--app", "control", "--version", "1",
                               "--input", str(self.clip), "--export", str(self.clip), "--machine", "test",
                               "--out", str(self.out), *map(str, flags)], capture_output=True,
                              text=True, encoding="utf-8", timeout=30)

    def test_error_inside_reference_analysis_never_writes_fallback_evidence(self):
        run = self.record("""
            import sys
            def analyze_fixture(path, ref=None):
                print("starting measurement", file=sys.stderr)
                if ref is not None:
                    raise TypeError("oracle decode failed")
                return {"measurement": "reference-free"}
        """, "--ref", self.ref)
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertIn("oracle decode failed", run.stderr)
        self.assertEqual(run.stderr.splitlines().count("starting measurement"), 1)
        self.assertFalse(self.out.exists())

    def test_fps_cannot_claim_an_explicit_oracle(self):
        run = self.record("", "--ref", self.ref, experiment="fps")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("--ref", run.stderr)
        self.assertFalse(self.out.exists())

    def test_reference_goes_to_ref_not_an_unrelated_optional_argument(self):
        plugin = """
            def analyze_fixture(path, ass_spec=None, ref=None):
                return {"reference": ref, "subtitle_spec": ass_spec}
        """
        for flags, expected in ((["--ref", self.ref], self.ref), ([], self.clip)):
            with self.subTest(flags=flags):
                run = self.record(plugin, *flags)
                self.assertEqual(run.returncode, 0, run.stderr)
                record = json.loads(self.out.read_text(encoding="utf-8"))
                self.assertEqual(record["schema"], 1)
                self.assertEqual(record["metrics"], {"reference": str(expected), "subtitle_spec": None})
                self.assertEqual(record["ref"], str(self.ref) if flags else None)
                self.assertEqual(record["ref_sha256"], hashlib.sha256(self.ref.read_bytes()).hexdigest()
                                 if flags else None)
                self.out.unlink()

    def test_legacy_plugin_remains_available_only_without_an_explicit_oracle(self):
        plugin = "def analyze_fixture(path): return {'value': 7}"
        run = self.record(plugin, "--ref", self.ref)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("--ref", run.stderr)
        self.assertFalse(self.out.exists())
        run = self.record(plugin)
        self.assertEqual(run.returncode, 0, run.stderr)
        record = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertIsNone(record["ref"])
        self.assertEqual(record["metrics"], {"value": 7})

    def test_analyze_fps_explains_unsupported_reference_before_decode(self):
        run = subprocess.run([sys.executable, str(self.tools / "analyze.py"), "fps",
                              str(self.clip), "--ref", str(self.root / "missing.mp4")],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("does not accept --ref", run.stderr)
        self.assertNotIn("Traceback", run.stderr)
