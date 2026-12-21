"""Exercise the single-record replay CLI with moved media and real analyzers."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

TOOLS = Path(__file__).resolve().parents[1] / "tools"
HAVE_MEDIA = (all(shutil.which(os.environ.get("RT_" + tool.upper()) or tool)
                  for tool in ("ffmpeg", "ffprobe"))
              and importlib.util.find_spec("numpy") is not None)
HAVE_AUDIO = HAVE_MEDIA and importlib.util.find_spec("scipy") is not None


def run_tool(name, cwd, *args):
    return subprocess.run([sys.executable, str(TOOLS / (name + ".py")), *map(str, args)],
                          cwd=cwd, capture_output=True, encoding="utf-8", timeout=60)


class ReplayCli(unittest.TestCase):
    def capture(self, root, experiment, source, export, ref=None):
        record = root / "原始 记录.json"
        run = run_tool("record", root, "--experiment", experiment, "--app", "Synthetic",
                       "--version", "1", "--machine", "test", "--input", source,
                       "--export", export, "--out", record,
                       *(("--ref", ref) if ref is not None else ()))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return record

    def replay(self, root, record, source, export, *extra):
        run = run_tool("replay", root, record, "--input", source, "--export", export, *extra)
        self.assertTrue(run.stdout, run.stderr)
        return run.returncode, json.loads(run.stdout)

    @unittest.skipUnless(HAVE_MEDIA, "requires ffmpeg, ffprobe and NumPy")
    def test_moved_fps_evidence_matches_wrong_bytes_dont_and_numeric_drift_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "原始 素材"
            run = run_tool("fps_demo", root, "--out-dir", original)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            native = original / "native-60.mp4"
            duplicate = original / "duplicated-30-to-60.mp4"
            record = self.capture(root, "fps", native, duplicate)
            record_bytes = record.read_bytes()
            moved = original.rename(root / "迁移 后")
            source, export = moved / native.name, moved / duplicate.name
            snapshot = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            code, data = self.replay(root, record, source, export)
            self.assertEqual((code, data["status"]), (0, "match"))
            self.assertGreater(data["compared"], 0)
            self.assertEqual(data["evidence"], dict(input="original", export="original",
                                                    reference="original"))

            code, data = self.replay(root, record, source, source)
            self.assertEqual((code, data["status"], data["compared"]), (3, "unverified", 0))
            self.assertEqual(data["evidence"]["export"], "different")
            self.assertEqual(snapshot, {p.relative_to(root): p.read_bytes()
                                        for p in root.rglob("*") if p.is_file()})
            self.assertEqual(record.read_bytes(), record_bytes)

            drift = json.loads(record_bytes)
            drift["metrics"]["effective_content_fps"] = 60.0
            variant = root / "漂移 记录.json"
            variant.write_text(json.dumps(drift), encoding="utf-8")
            code, data = self.replay(root, variant, source, export)
            self.assertEqual((code, data["status"]), (1, "mismatch"))
            self.assertTrue(any("effective_content_fps" in item for item in data["mismatches"]))

    @unittest.skipUnless(HAVE_AUDIO, "requires ffmpeg, ffprobe, NumPy and SciPy")
    def test_reference_is_not_silently_replaced_with_the_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ffmpeg = os.environ.get("RT_FFMPEG") or "ffmpeg"
            source = root / "素材 2 kHz.wav"
            ref = root / "参考 1 kHz.wav"
            for frequency, path in ((2000, source), (1000, ref)):
                subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                f"sine=frequency={frequency}:sample_rate=48000:duration=0.35",
                                str(path)], check=True, capture_output=True, timeout=30)
                with wave.open(str(path)) as stream:
                    self.assertEqual(stream.getframerate(), 48000)
            record = self.capture(root, "audio", source, source, ref)
            moved = ref.rename(root / "迁移 的参考.wav")
            code, data = self.replay(root, record, source, source)
            self.assertEqual((code, data["status"]), (3, "unverified"))
            self.assertEqual(data["evidence"]["reference"], "missing")
            code, data = self.replay(root, record, source, source, "--ref", source)
            self.assertEqual((code, data["status"]), (3, "unverified"))
            self.assertEqual(data["evidence"]["reference"], "different")
            code, data = self.replay(root, record, source, source, "--ref", moved)
            self.assertEqual((code, data["status"]), (0, "match"))
            self.assertEqual(data["reference_source"], "record.ref")
            self.assertGreater(data["compared"], 0)


class ReplayCoverage(unittest.TestCase):
    def test_unchanged_auxiliary_number_does_not_mask_missing_or_nonboolean_signal(self):
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "tools"
            shutil.copytree(TOOLS, tools, ignore=shutil.ignore_patterns("__pycache__"))
            plugin = tools / "analyze_fixture.py"
            media = root / "selected-media.bin"
            media.write_bytes(b"only selected media is read")
            record = root / "legacy.json"
            file = {"file": "C:/path/unavailable-on-this-host.mkv",
                    "sha256": hashlib.sha256(media.read_bytes()).hexdigest()}
            record.write_text(json.dumps({
                "schema": 1, "id": "legacy", "captured_at": "2026-12-21T00:00:00Z",
                "experiment": "fixture", "app": {"name": "sample", "version": "1",
                                                  "export_params": ""},
                "machine": "fixture", "notes": "", "input": file,
                "export": {**file, "probe": {}}, "metrics": {"frames": 7, "signals": {"issue": True}},
            }), encoding="utf-8")
            original = record.read_bytes()
            for result, expected in (
                    ({"frames": 7}, (3, "unverified", ["signals.issue"])),
                    ({"frames": 7, "signals": {"issue": 1}}, (3, "unverified", ["signals.issue"])),
                    ({"frames": 7, "signals": {"issue": False}}, (1, "mismatch", [])),
                    ({"frames": 7, "signals": {"issue": True}}, (0, "match", []))):
                with self.subTest(result=result):
                    # Clear any cached module so same-size edits in one second don't reuse it.
                    plugin.write_text(f"def analyze_fixture(path):\n    return {result!r}\n",
                                      encoding="utf-8")
                    run = subprocess.run([sys.executable, "-B", str(tools / "replay.py"), str(record),
                                          "--input", str(media), "--export", str(media)],
                                         cwd=root, capture_output=True, encoding="utf-8", timeout=30)
                    self.assertTrue(run.stdout, run.stderr)
                    replay = json.loads(run.stdout)
                    self.assertEqual((run.returncode, replay["status"], replay["uncovered"]), expected)
                    self.assertEqual(record.read_bytes(), original)

    def test_ambiguous_reference_descriptors_do_not_become_an_implicit_input(self):
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "tools"
            shutil.copytree(TOOLS, tools, ignore=shutil.ignore_patterns("__pycache__"))
            (tools / "analyze_fixture.py").write_text(
                "def analyze_fixture(path, ref=None):\n    return {'frames': 7, 'reference': 12}\n",
                encoding="utf-8")
            media = root / "media.bin"
            media.write_bytes(b"only chosen input")
            digest = hashlib.sha256(media.read_bytes()).hexdigest()
            evidence = {"file": "previous/location.bin", "sha256": digest}
            record = root / "demo.json"
            base = {"schema": 1, "id": "id", "captured_at": "2026-12-21T00:00:00Z",
                    "experiment": "fixture", "app": {"name": "sample", "version": "1",
                                                      "export_params": ""},
                    "machine": "test", "notes": "", "input": evidence,
                    "export": {**evidence, "probe": {}}, "metrics": {"frames": 7}}
            cases = (
                ({"ref": {"path": "separate.mp4"}}, 2, "record.ref"),
                ({"ref": ""}, 2, "record.ref"),
                ({"ref": "   "}, 2, "record.ref"),
                ({"ref": None, "ref_sha256": digest}, 2, "requires a reference path"),
                ({"metrics": {"frames": 7, "reference": {"path": False, "video": "later.mp4"}}},
                 2, "metrics.reference.path"),
                ({"metrics": {"frames": 7, "reference": ["other.mp4"]}}, 2, "cannot be a list"),
                ({"metrics": {"frames": 7, "reference": {"sha256": digest}}},
                 2, "requires a reference path"),
                ({}, 0, ""),
                ({"ref": None, "ref_sha256": None}, 0, ""),
                ({"metrics": {"frames": 7, "reference": 12}}, 0, ""),
                ({"metrics": {"frames": 7, "reference": {"description": "metadata"}}}, 0, ""),
            )
            for fields, expected, message in cases:
                with self.subTest(fields=fields):
                    record.write_text(json.dumps({**base, **fields}), encoding="utf-8")
                    run = subprocess.run([sys.executable, "-B", str(tools / "replay.py"), str(record),
                                          "--input", str(media), "--export", str(media)],
                                         cwd=root, capture_output=True, encoding="utf-8", timeout=30)
                    self.assertTrue(run.stdout, run.stderr)
                    replay = json.loads(run.stdout)
                    self.assertEqual(run.returncode, expected, replay)
                    if expected == 2:
                        self.assertEqual(replay["status"], "error")
                        self.assertIn(message, replay["reason"])
                    else:
                        self.assertEqual(replay["status"], "match")
