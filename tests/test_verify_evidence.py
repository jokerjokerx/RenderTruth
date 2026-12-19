"""Only archived bytes and the recorded reference qualify for historical verification."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import verify_all as verify


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ArchivedEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "checkout"
        self.demo = self.root / "results/demo"
        self.demo.mkdir(parents=True)
        (self.root / "assets").mkdir()
        for name in ("input", "export", "oracle"):
            (self.root / "assets" / name).write_bytes(name.encode())
        for name, value in (("ROOT", self.root), ("RESULTS", self.root / "results")):
            override = patch.object(verify, name, value)
            override.start()
            self.addCleanup(override.stop)
        self.record = {"schema": 1, "id": "synthetic", "captured_at": "test",
                       "experiment": "synthetic", "app": {"name": "Demo", "version": "1",
                                                            "export_params": "test"},
                       "notes": "synthetic", "machine": "test",
                       "input": {"file": r"assets\input", "sha256": digest(b"input")},
                       "export": {"file": r"assets\export", "sha256": digest(b"export"),
                                  "probe": {}},
                       "metrics": {"value": 10.0, "signals": {}}}

    def scan(self, value=10.0, analyzer=None, strict=False):
        (self.demo / "sample.json").write_text(json.dumps(self.record), encoding="utf-8")
        rows, report = [], {"demo_records": [], "fail_on_local_drift": strict}
        fn = analyzer or (lambda path, ref=None: {"value": value})
        verify.scan_demo_records(rows, report, {"synthetic": fn}, fast=False)
        return report["demo_records"][0], rows

    def test_native_and_windows_relative_names_refer_to_the_same_repo_file(self):
        self.assertEqual(verify.resolve_file(r"assets\input"), self.root / "assets/input")
        self.assertEqual(verify.resolve_file("assets/input"), self.root / "assets/input")
        outside = self.root.parent / "other-record"
        outside.write_text("not an input here", encoding="utf-8")
        for name in (str(outside), str(self.root / "assets/input"), "../other-record", r"..\other-record",
                     r"C:\projects\assets\input", r"\\server\share\input"):
            with self.subTest(name=name):
                self.assertIsNone(verify.resolve_file(name))

    def test_same_bytes_have_real_pass_and_fail_verdicts(self):
        self.record.update(ref=r"assets\oracle", ref_sha256=digest(b"oracle").upper())
        for value, status in ((10.0, "PASS"), (20.0, "FAIL")):
            with self.subTest(value=value):
                info, rows = self.scan(value)
                self.assertEqual(info["evidence"]["identity"], "original")
                self.assertEqual(info["recompute"]["status"], status)
                self.assertIn(status, [r["status"] for r in rows if r["case"].startswith("demo-recompute:")])
                report = {"demo_records": [info]}
                with redirect_stdout(io.StringIO()):
                    code = verify.finish(report, rows)
                self.assertEqual(code, int(status == "FAIL"))
                self.assertEqual(report["replay_coverage"]["historical_verdict"],
                                 "VERIFIED" if status == "PASS" else "MISMATCH")

    def test_new_export_agreement_is_not_verified_and_drift_is_visible(self):
        (self.root / "assets/export").write_bytes(b"another locally generated export")
        for value, status in ((10.0, "MATCH"), (20.0, "MISMATCH")):
            with self.subTest(value=value):
                info, rows = self.scan(value)
                self.assertEqual(info["evidence"]["identity"], "different")
                self.assertEqual(info["evidence"]["files"]["export"], "different")
                self.assertEqual(info["recompute"]["status"], "NOT_VERIFIED")
                local = info["recompute"]["local_comparison"]
                self.assertEqual(local["status"], status)
                self.assertEqual(bool(local["mismatches"]), status == "MISMATCH")
                self.assertFalse(any(r["case"].startswith("demo-recompute:") and r["status"] == "PASS"
                                     for r in rows))

    def test_unknown_or_missing_explicit_reference_never_falls_back_to_input(self):
        self.record["ref"] = r"assets\oracle"
        info, _ = self.scan()
        self.assertEqual(info["evidence"]["identity"], "unknown")
        self.assertEqual(info["evidence"]["files"]["reference"], "unknown")
        self.assertEqual(info["recompute"]["status"], "NOT_VERIFIED")
        self.record.update(ref=r"assets\missing-oracle", ref_sha256=digest(b"oracle"))
        info, _ = self.scan()
        self.assertEqual(info["reference"]["source"], "record.ref")
        self.assertIsNone(info["reference"]["file"])
        self.assertEqual(info["evidence"]["identity"], "missing")
        self.assertEqual(info["recompute"]["status"], "SKIP")

    def test_changed_oracle_is_not_verified_even_when_metrics_agree(self):
        self.record.update(ref=r"assets\oracle", ref_sha256=digest(b"other reference"))
        info, _ = self.scan()
        self.assertEqual(info["evidence"]["files"]["reference"], "different")
        self.assertEqual(info["recompute"]["status"], "NOT_VERIFIED")

    def test_reference_digest_is_not_discarded_when_falling_back_to_input_path(self):
        self.record["ref_sha256"] = digest(b"oracle")
        info, _ = self.scan()
        self.assertEqual(info["reference"]["source"], "input.file")
        self.assertEqual(info["evidence"]["files"]["reference"], "different")
        self.assertEqual(info["recompute"]["status"], "NOT_VERIFIED")

    def test_evidence_modified_while_being_analyzed_cannot_be_verified(self):
        def changed(path, ref=None):
            Path(path).write_bytes(b"new local version")
            return {"value": 10.0}
        info, _ = self.scan(analyzer=changed)
        self.assertEqual(info["recompute"]["status"], "SKIP")
        self.assertEqual(info["evidence"]["identity"], "different")
        self.assertIn("changed", info["recompute"]["reason"])

    def test_output_totals_keep_local_agreement_apart_from_original_pass(self):
        original, rows = self.scan()
        self.record["ref"] = r"assets\oracle"  # existing, not hash-identified
        local, other = self.scan()
        report = {"demo_records": [original, local]}
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(verify.finish(report, rows + other), 0)
        self.assertEqual(report["replay_coverage"]["historical_pass"], 1)
        self.assertEqual(report["replay_coverage"]["local_match"], 1)
        self.assertEqual(report["replay_coverage"]["identity"]["unknown"], 1)
        self.assertIn("1/2 verified", stdout.getvalue())


    def test_local_drift_is_visible_but_only_blocks_when_requested(self):
        self.record["input"]["sha256"] = digest(b"new local source")
        for strict, exit_code in ((False, 0), (True, 1)):
            with self.subTest(strict=strict):
                info, rows = self.scan(value=30, strict=strict)
                report = {"demo_records": [info], "fail_on_local_drift": strict}
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(verify.finish(report, rows), exit_code)
                self.assertEqual(report["replay_coverage"]["historical_verdict"], "NOT_VERIFIED")
                self.assertEqual(report["replay_coverage"]["local_mismatch"], 1)
                self.assertEqual(report["summary"]["failed"], int(strict))
                self.assertIn("0/1 verified", stdout.getvalue())
                self.assertIn("recorded=10.0 fresh=30", stdout.getvalue())
                self.assertIn("blocking" if strict else "informational", stdout.getvalue())

    def test_original_reference_without_a_compatible_analyzer_is_not_a_pass(self):
        self.record.update(ref="assets/oracle", ref_sha256=digest(b"oracle"))
        seen = []
        def measure_without_reference(path):
            seen.append(path)
            return {"value": 10.0}
        info, rows = self.scan(analyzer=measure_without_reference)
        self.assertEqual(info["evidence"]["identity"], "original")
        self.assertEqual(info["recompute"]["status"], "SKIP")
        self.assertIn("does not accept --ref", info["recompute"]["reason"])
        self.assertFalse(seen)
        self.assertFalse(any(r["case"].startswith("demo-recompute:") and r["status"] == "PASS"
                             for r in rows))

    def test_filename_consistency_uses_experiment_scoped_signals(self):
        self.record["experiment"] = "extension"
        for signals, triggered in (({"all_clear": False}, False),
                                  ({"reference_used": True}, True),
                                  ({"psnr_avg_ge_35db": True}, True)):
            with self.subTest(signals=signals):
                self.record["metrics"] = {"signals": signals}
                info, _ = self.scan()
                self.assertIs(info["consistency"]["trigger"], triggered)

    def test_unmeasured_quality_and_reference_metadata_cannot_trigger(self):
        for experiment, metrics, verdict in (
            ("hwenc", {"signals": {"vmaf_ge_90": False,
                                   "actual_bitrate_within_10pct": True}}, None),
            ("hwenc", {"signals": {"vmaf_ge_90": False,
                                   "actual_bitrate_within_10pct": False}}, True),
            ("hwenc", {"vmaf": {"mean": 87}, "signals": {"vmaf_ge_90": False}}, True),
            ("hwenc", {"vmaf": {"mean": 94}, "signals": {"vmaf_ge_90": True}}, False),
            ("subs", {"signals": {"reference_used": True}}, None),
            ("subs", {"signals": {"reference_used": True, "all_clear": True}}, False),
            ("fps", {"repeat_token_ratio": 0.07}, False),
            ("fps", {"repeat_token_ratio": 0.27}, True),
        ):
            with self.subTest(experiment=experiment, metrics=metrics):
                self.record["experiment"] = experiment
                self.record["metrics"] = metrics
                info, _ = self.scan()
                self.assertIs(info["consistency"]["trigger"], verdict)
