"""Capture guards use the existing input.sha256, never the export's name or digest."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import shutil
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"
HAVE_MEDIA = (all(shutil.which(os.environ.get("RT_" + name.upper()) or name)
                  for name in ("ffmpeg", "ffprobe"))
              and importlib.util.find_spec("numpy") is not None)


def capture(source, export, out, *args):
    return subprocess.run(
        [sys.executable, str(TOOLS / "record.py"), "--experiment", "fps",
         "--app", "FFmpeg synthetic control", "--version", "test", "--machine", "test",
         "--input", str(source), "--export", str(export), "--out", str(out), *args],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )


class RecordSource(unittest.TestCase):
    def test_wrong_source_is_rejected_before_decoding_or_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "reference.mp4"
            source.write_bytes(b"different synthetic source; not a video")
            expected = hashlib.sha256(b"first synthetic source").hexdigest()
            out = root / "record.json"
            out.write_bytes(b"existing evidence")
            run = capture(source, root / "absent-export.mp4", out, "--expect-input-sha256", expected)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("input SHA-256 mismatch", run.stderr)
            self.assertIn(expected, run.stderr)
            self.assertIn(hashlib.sha256(source.read_bytes()).hexdigest(), run.stderr)
            self.assertNotIn("Traceback", run.stderr)
            self.assertEqual(out.read_bytes(), b"existing evidence")
            self.assertEqual(run.stdout, "")

    def test_malformed_digest_explains_format_without_touching_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for invalid in ("a" * 63, "Z" * 64, "a" * 65):
                with self.subTest(value=invalid):
                    run = capture(root / "missing", root / "missing", root / "out.json",
                                  "--expect-input-sha256", invalid)
                    self.assertEqual(run.returncode, 2)
                    self.assertIn("64 hex", run.stderr)
                    self.assertEqual(list(root.iterdir()), [])

    def test_existing_report_or_media_is_not_overwritten_with_valid_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.mp4"
            source.write_bytes(b"known input")
            expected = hashlib.sha256(source.read_bytes()).hexdigest()
            saved = root / "saved.json"
            saved.write_bytes(b"previous evidence")
            for path in (saved, source):
                with self.subTest(path=path):
                    before = path.read_bytes()
                    run = capture(source, root / "export.mp4", path, "--expect-input-sha256", expected)
                    self.assertEqual(run.returncode, 2)
                    self.assertIn("already exists", run.stderr)
                    self.assertEqual(path.read_bytes(), before)

    def test_change_while_analyzer_runs_cancels_record(self):
        # Model an accidental save in another program during analysis.
        spec = importlib.util.spec_from_file_location("capture_source_test", TOOLS / "record.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, export, out = [root / n for n in ("source.mp4", "export.mp4", "out.json")]
            source.write_bytes(b"original")
            export.write_bytes(b"synthetic export")
            original = hashlib.sha256(source.read_bytes()).hexdigest()
            def save_new_source(_):
                source.write_bytes(b"revised")
                return {"signals": {}}
            analyzer = SimpleNamespace(analyze_fps=save_new_source, analyze_color=None,
                                       analyze_pseudo4k=None, probe_summary=lambda _: {})
            args = SimpleNamespace(expect_input_sha256=original, input=str(source), out=str(out),
                                   export=str(export), experiment="fps", app="synthetic", ref=None,
                                   version="test", params="", machine="test", notes="")
            with mock.patch.dict(sys.modules, {"analyze": analyzer}):
                with self.assertRaisesRegex(ValueError, "input changed during capture"):
                    module.capture(args)
            self.assertFalse(out.exists())

    @unittest.skipUnless(HAVE_MEDIA, "requires ffmpeg, ffprobe and numpy")
    def test_matching_control_uses_source_digest_and_preserves_legacy_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "media"
            demo = subprocess.run([sys.executable, str(TOOLS / "fps_demo.py"), "--out-dir", str(media)],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(demo.returncode, 0, demo.stderr)
            source, export = media / "native-60.mp4", media / "duplicated-30-to-60.mp4"
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            for flags in ([], ["--expect-input-sha256", digest.upper()]):
                with self.subTest(guarded=bool(flags)):
                    out = root / ("guarded.json" if flags else "legacy.json")
                    run = capture(source, export, out, *flags)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    record = json.loads(out.read_text(encoding="utf-8"))
                    self.assertEqual(record["schema"], 1)
                    self.assertEqual(record["input"]["sha256"], digest)
                    self.assertNotEqual(record["input"]["sha256"], record["export"]["sha256"])
                    self.assertEqual(record["app"]["name"], "FFmpeg synthetic control")
                    self.assertEqual(record["metrics"]["effective_content_fps"], 30)

            # The same media may legitimately be both the source and export for a self-control.
            out = root / "self-control.json"
            run = capture(source, source, out, "--expect-input-sha256", digest)
            self.assertEqual(run.returncode, 0, run.stderr)
            record = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(record["input"]["sha256"], record["export"]["sha256"])
            self.assertEqual(record["metrics"]["effective_content_fps"], 60)
