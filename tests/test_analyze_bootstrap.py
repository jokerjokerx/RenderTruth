"""The public argument parser should work without the media packages."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest

CLI = Path(__file__).resolve().parents[1] / "tools" / "analyze.py"


class AnalyzeBootstrap(unittest.TestCase):
    def invoke(self, *args):
        # -I ignores environment-injected modules, -S skips site packages.
        env = dict(os.environ, PATH="", RT_FFMPEG="missing-ffmpeg", RT_FFPROBE="missing-ffprobe")
        return subprocess.run([sys.executable, "-I", "-S", str(CLI), *args], env=env,
                              capture_output=True, encoding="utf-8", timeout=20)

    def test_help_lists_real_experiments_without_numpy_or_scipy(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                run = self.invoke(flag)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn("pseudo4k,fps,color,audio,hdr,subs", run.stdout)
                self.assertIn("--ref", run.stdout)
                self.assertEqual(run.stderr, "")

    def test_invalid_experiment_keeps_usage_error_without_importing_numpy(self):
        run = self.invoke("not-an-experiment", "clip.mp4")
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("invalid choice", run.stderr)
        self.assertNotIn("Traceback", run.stderr)

    def test_real_analysis_still_requires_the_dependency(self):
        run = self.invoke("fps", "clip.mp4")
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertIn("No module named 'numpy'", run.stderr)
        self.assertEqual(run.stdout, "")

    @unittest.skipUnless(importlib.util.find_spec("numpy") is not None, "requires NumPy")
    def test_importers_keep_their_module_contract_without_parsing_caller_args(self):
        program = """
import sys
sys.path.insert(0, sys.argv[1])
sys.argv = ["another-program", "--this-is-not-analyze-usage"]
import analyze
import analyze_hdr
import analyze_subs
import plugins
import verify_all

assert plugins.load_analyzer("fps") is analyze.analyze_fps
assert analyze_hdr.delta_e2000 is analyze.delta_e2000
assert analyze_subs.probe_summary is analyze.probe_summary
assert verify_all.A is analyze
"""
        run = subprocess.run([sys.executable, "-c", program, str(CLI.parent)],
                             capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, "")
