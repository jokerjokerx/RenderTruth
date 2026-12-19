"""Public CLI checks for the offline, self-contained FPS quick start."""
import contextlib
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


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


class OutputPublication(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(CLI.parent))
        self.addCleanup(sys.path.remove, str(CLI.parent))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.target = self.root / "新父目录" / "合成 输出"

    def invoke(self, run_demo):
        import fps_demo
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
                patch.object(fps_demo, "run_demo", run_demo), \
                patch.object(fps_demo, "exe", lambda name: name), \
                patch.object(fps_demo, "shutil", SimpleNamespace(which=lambda name: name)), \
                patch.dict(sys.modules, {"numpy": SimpleNamespace()}):
            try:
                code = fps_demo.main(["--out-dir", str(self.target)])
            except SystemExit as error:
                code = error.code
        return code, stdout.getvalue(), stderr.getvalue()

    @staticmethod
    def successful_encode(directory, _):
        (directory / "native-60.mp4").write_bytes(b"complete native")
        (directory / "duplicated-30-to-60.mp4").write_bytes(b"complete doubled")
        return 0

    def test_encoder_failure_cleans_staging_and_same_destination_can_be_retried(self):
        def failed_encode(directory, program):
            (directory / "native-60.mp4").write_bytes(b"unfinished output")
            raise OSError("simulated write failure")

        result, _, stderr = self.invoke(failed_encode)
        self.assertEqual(result, 2)
        self.assertIn("simulated write failure", stderr)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.target.parent.exists())
        self.assertEqual(list(self.root.iterdir()), [])
        result, stdout, stderr = self.invoke(self.successful_encode)
        self.assertEqual(result, 0, stderr)
        self.assertIn("Clips: ", stdout)
        self.assertEqual((self.target / "native-60.mp4").read_bytes(), b"complete native")
        self.assertEqual((self.target / "duplicated-30-to-60.mp4").read_bytes(), b"complete doubled")

    def test_failed_frame_validation_does_not_publish_even_when_both_clips_exist(self):
        def failed_validation(directory, program):
            self.successful_encode(directory, program)
            return 1

        result, stdout, _ = self.invoke(failed_validation)
        self.assertEqual(result, 1)
        self.assertNotIn("Clips: ", stdout)
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_destination_created_during_render_is_not_modified(self):
        def finished_with_competitor(directory, program):
            self.successful_encode(directory, program)
            self.target.mkdir(parents=True, exist_ok=True)
            (self.target / "untouched.txt").write_bytes(b"someone else's file")
            return 0

        result, stdout, stderr = self.invoke(finished_with_competitor)
        self.assertEqual(result, 2)
        self.assertIn("already exists", stderr)
        self.assertNotIn("Clips: ", stdout)
        expected = self.target / "untouched.txt"
        self.assertEqual(list(self.target.iterdir()), [expected])
        self.assertEqual(expected.read_bytes(), b"someone else's file")

    def test_publish_failure_removes_only_our_clip_and_allows_retry(self):
        import fps_demo
        promote = fps_demo.promote_clip

        def fail_second(source, target):
            if target.name == "duplicated-30-to-60.mp4":
                self.assertEqual((self.target / "native-60.mp4").read_bytes(), b"complete native")
                raise OSError("simulated publication failure")
            promote(source, target)

        with patch.object(fps_demo, "promote_clip", side_effect=fail_second):
            result, stdout, stderr = self.invoke(self.successful_encode)
        self.assertEqual(result, 2)
        self.assertIn("simulated publication failure", stderr)
        self.assertNotIn("Clips: ", stdout)
        self.assertFalse(self.target.exists())
        result, _, stderr = self.invoke(self.successful_encode)
        self.assertEqual(result, 0, stderr)

    def test_competing_output_file_is_never_overwritten_or_cleaned_up(self):
        import fps_demo
        promote = fps_demo.promote_clip

        def collision(source, target):
            if target.name == "duplicated-30-to-60.mp4":
                target.write_bytes(b"the other process's output")
            promote(source, target)

        with patch.object(fps_demo, "promote_clip", side_effect=collision):
            result, _, _ = self.invoke(self.successful_encode)
        self.assertEqual(result, 2)
        foreign = self.target / "duplicated-30-to-60.mp4"
        self.assertEqual(list(self.target.iterdir()), [foreign])
        self.assertEqual(foreign.read_bytes(), b"the other process's output")

    def test_cleanup_does_not_delete_a_file_that_replaced_ours(self):
        import fps_demo
        promote = fps_demo.promote_clip

        def replace_first(source, target):
            if target.name == "duplicated-30-to-60.mp4":
                previous = self.target / "native-60.mp4"
                previous.unlink()
                previous.write_bytes(b"a replacement created by another writer")
                raise OSError("simulated publication failure")
            promote(source, target)

        with patch.object(fps_demo, "promote_clip", side_effect=replace_first):
            result, _, _ = self.invoke(self.successful_encode)
        self.assertEqual(result, 2)
        foreign = self.target / "native-60.mp4"
        self.assertEqual(list(self.target.iterdir()), [foreign])
        self.assertEqual(foreign.read_bytes(), b"a replacement created by another writer")

    def test_posix_without_hard_links_gives_actionable_error(self):
        import fps_demo
        def unsupported(source, target):
            raise OSError(errno.EXDEV, "unsupported operation")

        posix = SimpleNamespace(name="posix", link=unsupported)
        with patch.object(fps_demo, "os", posix):
            with self.assertRaisesRegex(OSError, "choose --out-dir.*supports hard links"):
                fps_demo.promote_clip(self.root / "staged", self.target / "native-60.mp4")
        self.assertFalse(self.target.exists())
