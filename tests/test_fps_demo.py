"""Public CLI checks for the offline, self-contained FPS quick start."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "tools" / "fps_demo.py"
HAVE_MEDIA_TOOLS = (all(shutil.which(os.environ.get("RT_" + name.upper()) or name)
                        for name in ("ffmpeg", "ffprobe"))
                    and importlib.util.find_spec("numpy") is not None)


class FpsDemo(unittest.TestCase):
    def invoke(self, workdir, *args, env=None):
        return subprocess.run([sys.executable, str(CLI), *args], cwd=workdir,
                              env=env, capture_output=True, text=True, timeout=60)

    def test_missing_tools_are_explained_without_creating_output(self):
        for name in ("ffmpeg", "ffprobe"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                env = dict(os.environ, RT_FFMPEG=sys.executable, RT_FFPROBE=sys.executable)
                env["RT_" + name.upper()] = str(Path(tmp) / "not-installed")
                run = self.invoke(tmp, "--out-dir", "clips", env=env)
                self.assertEqual(run.returncode, 2)
                self.assertIn(name + " not found", run.stderr)
                self.assertNotIn("Traceback", run.stderr)
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_existing_directory_is_never_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = Path(tmp) / "native-60.mp4"
            sentinel.write_bytes(b"existing clip")
            run = self.invoke(tmp, "--out-dir", tmp)
            self.assertEqual(run.returncode, 2)
            self.assertIn("already exists", run.stderr)
            self.assertEqual(sentinel.read_bytes(), b"existing clip")
            self.assertEqual(list(Path(tmp).iterdir()), [sentinel])

    @unittest.skipUnless(HAVE_MEDIA_TOOLS, "requires ffmpeg, ffprobe and numpy")
    def test_actual_controls_and_default_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self.invoke(tmp, env=dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp))
            self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
            self.assertIn("synthetic", run.stdout)
            self.assertRegex(run.stdout, r"native-60\s+60\.00\s+60\.00\s+0\.00%")
            self.assertRegex(run.stdout, r"duplicated-30-to-60\s+60\.00\s+30\.00\s+50\.42%")
            self.assertIn("PASS", run.stdout)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    @unittest.skipUnless(HAVE_MEDIA_TOOLS, "requires ffmpeg, ffprobe and numpy")
    def test_optional_keep_saves_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self.invoke(tmp, "--out-dir", "clips")
            self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
            paths = list((Path(tmp) / "clips").iterdir())
            self.assertEqual({p.name for p in paths}, {"native-60.mp4", "duplicated-30-to-60.mp4"})
            self.assertTrue(all(p.stat().st_size > 0 for p in paths))
