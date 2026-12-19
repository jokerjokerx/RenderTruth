"""Invalid measurements must not become successful capture, replay or site evidence."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
FFMPEG = shutil.which(os.environ.get("RT_FFMPEG") or "ffmpeg")
FFPROBE = shutil.which(os.environ.get("RT_FFPROBE") or "ffprobe")


def strict_loads(text):
    def reject(token):
        raise ValueError(f"invalid JSON constant: {token}")
    return json.loads(text, parse_constant=reject)


class MeasurementFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, name, *args, tools=TOOLS):
        return subprocess.run([sys.executable, str(tools / name), *map(str, args)],
                              capture_output=True, text=True, encoding="utf-8", timeout=45,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})

    def capture(self, name, media, output, tools=TOOLS):
        return self.cli("record.py", "--experiment", name, "--app", "FFmpeg synthetic control",
                        "--version", "test", "--machine", "test", "--input", media,
                        "--export", media, "--out", output, tools=tools)


@unittest.skipUnless(HAVE_NUMPY and FFMPEG and FFPROBE, "requires NumPy and FFmpeg tools")
class MeasurementCapture(MeasurementFolder):
    def test_too_small_colour_calibration_cannot_save_false_pass(self):
        clip = self.root / "preview.mp4"
        p = subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                            "color=c=white:s=16x16:r=4:d=1", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", str(clip)], capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        output = self.root / "record.json"
        for run in (self.capture("color", clip, output), self.cli("analyze.py", "color", clip)):
            with self.subTest(args=run.args):
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn("too small for the colour calibration grid", run.stderr)
                self.assertNotIn("Traceback", run.stderr)
                self.assertFalse(run.stdout)
        self.assertFalse(output.exists())

    def test_standard_1080p_colour_control_writes_strict_json(self):
        from gen_assets import color_frame, write_clip
        clip = self.root / "calibration.mp4"
        frame = color_frame()
        write_clip(clip, [frame] * 4, 1920, 1080, 4)
        output = self.root / "record.json"
        run = self.capture("color", clip, output)
        self.assertEqual(run.returncode, 0, run.stderr)
        metrics = strict_loads(output.read_text(encoding="utf-8"))["metrics"]
        self.assertEqual(len(metrics["patches"]), 16)
        self.assertEqual(metrics["mean_dE2000_vs_ref"], 0.0)
        self.assertFalse(metrics["signals"]["colour_shift_vs_ref_gt2"])

    def test_new_capture_and_direct_analysis_reject_nested_nonfinite_readings(self):
        tools = self.root / "tools"
        shutil.copytree(TOOLS, tools, ignore=shutil.ignore_patterns("__pycache__"))
        media = self.root / "sample.ppm"
        media.write_bytes(b"P6\n1 1\n255\n\0\0\0")
        for token in ("nan", "inf", "-inf"):
            (tools / "analyze_fixture.py").write_text(
                f"def analyze_fixture(path, ref=None): return {{'nested': [float({token!r})]}}\n",
                encoding="utf-8")
            output = self.root / "record.json"
            for run in (self.capture("fixture", media, output, tools=tools),
                        self.cli("analyze.py", "fixture", media, tools=tools)):
                with self.subTest(token=token, entry=run.args[1]):
                    self.assertEqual(run.returncode, 2, run.stderr)
                    self.assertIn("non-finite", run.stderr)
                    self.assertIn("metrics.nested[0]", run.stderr)
                    self.assertFalse(run.stdout)
            self.assertFalse(output.exists())


class ArchivedMeasurements(MeasurementFolder):
    def setUp(self):
        super().setUp()
        self.results = self.root / "results"
        demo = self.results / "demo"
        demo.mkdir(parents=True)
        payload = b"synthetic measurement data"
        (self.root / "media").write_bytes(payload)
        media = {"file": "media", "sha256": hashlib.sha256(payload).hexdigest()}
        self.record_path = demo / "legacy_true.json"
        self.record = {
            "schema": 1, "id": "synthetic", "captured_at": "test", "experiment": "color",
            "app": {"name": "Control", "version": "test", "export_params": "test"},
            "machine": "test", "notes": "local fixture", "input": media, "export": {**media, "probe": {}},
            "metrics": {"value": 0.0, "signals": {"colour_shift_vs_ref_gt2": False}},
        }

    def scan(self, value):
        import verify_all
        rows, report = [], {"demo_records": []}
        with patch.object(verify_all, "ROOT", self.root), patch.object(verify_all, "RESULTS", self.results):
            verify_all.scan_demo_records(rows, report, {"color": lambda path: {"value": value}}, fast=False)
        return report["demo_records"][0], rows

    def test_original_bytes_with_invalid_recorded_or_fresh_measurement_are_not_verified(self):
        for recorded, fresh in ((float("nan"), 0.0), (0.0, float("inf")), (float("-inf"), float("-inf"))):
            with self.subTest(recorded=recorded, fresh=fresh):
                self.record["metrics"]["value"] = recorded
                raw = json.dumps(self.record).encode()
                self.record_path.write_bytes(raw)
                info, rows = self.scan(fresh)
                self.assertEqual(info["evidence"]["identity"], "original")
                self.assertNotEqual(info["recompute"]["status"], "PASS")
                self.assertIn("non-finite", info["recompute"]["reason"])
                if not info["schema_ok"]:
                    self.assertIsNone(info["consistency"]["pass"])
                    self.assertIn("non-finite", info["consistency"]["skip_reason"])
                self.assertFalse(any(r["case"].startswith("demo-recompute:") and r["status"] == "PASS"
                                     for r in rows))
                self.assertEqual(self.record_path.read_bytes(), raw)

    def test_site_marks_old_invalid_numeric_evidence_unknown_without_editing_it(self):
        self.record["metrics"]["value"] = float("nan")
        raw = json.dumps(self.record).encode()
        self.record_path.write_bytes(raw)
        out = self.root / "site"
        p = self.cli("build_site.py", "--results", self.results, "--out", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        data = (out / "data.js").read_text(encoding="utf-8").split("window.RT_DATA = ", 1)[1].rstrip().rstrip(";")
        record, = strict_loads(data)
        self.assertEqual(record["signal_state"], "unknown")
        self.assertIsNone(record["metrics"]["value"])
        self.assertIn("metrics.value", record["notes"])
        self.assertIn("metrics.value", (out / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(self.record_path.read_bytes(), raw)
