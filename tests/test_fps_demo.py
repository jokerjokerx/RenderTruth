"""Public CLI checks for the offline, self-contained FPS quick start."""
import importlib.util
import json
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

    @unittest.skipUnless(HAVE_MEDIA_TOOLS, "requires ffmpeg, ffprobe and numpy")
    def test_chinese_paths_and_redirected_output_survive_legacy_encoding(self):
        # Reproduce a Windows non-UTF-8 console code page on either CI platform.
        # Files and child command arguments stay native Unicode.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "中文 工作目录"
            tools = root / "tools"
            shutil.copytree(CLI.parent, tools, ignore=shutil.ignore_patterns("__pycache__"))
            env = dict(os.environ, PYTHONIOENCODING="cp1252")
            clips = root / "合成 素材"
            demo = subprocess.run([sys.executable, str(tools / "fps_demo.py"),
                                   "--out-dir", str(clips)], cwd=root, env=env,
                                  capture_output=True, timeout=60)
            self.assertEqual(demo.returncode, 0, demo.stderr.decode(errors="replace"))
            self.assertIn(str(clips.resolve()), demo.stdout.decode("utf-8"))
            native = clips / "原生 视频.mp4"
            doubled = clips / "补帧 视频.mp4"
            (clips / "native-60.mp4").rename(native)
            (clips / "duplicated-30-to-60.mp4").rename(doubled)
            capture = subprocess.run([sys.executable, str(tools / "record.py"),
                                      "--experiment", "fps", "--app", "合成 对照",
                                      "--version", "synthetic", "--machine", "test",
                                      "--input", str(native), "--export", str(doubled)],
                                     cwd=root, env=env, capture_output=True, timeout=60)
            self.assertEqual(capture.returncode, 0, capture.stderr.decode(errors="replace"))
            out = Path(json.loads(capture.stdout.decode("utf-8"))["written"])
            self.assertEqual(out.parent, root / "results" / "fps")
            self.assertIn("合成-对照", out.name)
            saved = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(saved["input"]["file"], str(native))
            self.assertEqual(saved["export"]["file"], str(doubled))
            self.assertEqual(saved["metrics"]["effective_content_fps"], 30)
