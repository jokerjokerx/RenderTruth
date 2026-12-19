"""Report badges interpret known criteria, never mutate the supplied evidence."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from build_site import _normalize_record, _signal_badge_text
from regress import PASS_SIGNALS


class ReportSignalMeaning(unittest.TestCase):
    def classify(self, experiment, signals, **metrics):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "record.json"
            path.write_text("{}", encoding="utf-8")
            original = dict(metrics, signals=signals)
            record = {"experiment": experiment, "metrics": copy.deepcopy(original)}
            output = _normalize_record(record, path, root)
        self.assertEqual(record["metrics"], original)
        # The projection represents legacy non-JSON constants as null. The
        # original metrics and their on-disk evidence remain untouched.
        expected = json.loads(json.dumps(original), parse_constant=lambda _: None)
        self.assertEqual(output["metrics"], expected)
        return output

    def test_four_documented_positive_criteria_and_other_plugin_names(self):
        for exp, path in PASS_SIGNALS:
            name = path.removeprefix("signals.")
            for value in (True, False):
                with self.subTest(experiment=exp, name=name, value=value):
                    kw = {"vmaf": {"mean": 91 if value else 85}}
                    result = self.classify(exp, {name: value}, **kw)
                    self.assertEqual(result["signal_state"], "pass" if value else "fail")
                    self.assertEqual(result["signals"][0]["value"], value)
                    self.assertEqual(result["signals"][0]["triggered"], not value)
                    plugin = self.classify("third-party", {name: value}, **kw)
                    self.assertEqual(plugin["signal_state"], "fail" if value else "pass")

    def test_reference_alone_does_not_pass_or_fail(self):
        for used in (True, False):
            result = self.classify("subs", {"reference_used": used})
            self.assertEqual(result["signal_state"], "unknown")
            self.assertIsNone(result["signals"][0]["triggered"])
            self.assertTrue(result["signals"][0]["info_only"])
            self.assertEqual(self.classify("subs", {"reference_used": used,
                                                   "all_clear": True})["signal_state"], "pass")
        self.assertEqual(self.classify("third-party", {"reference_used": True})["signal_state"], "fail")
        self.assertEqual(self.classify("subs", {})["signal_state"], "unknown")

    def test_vmaf_requires_a_measurement_and_cannot_overrule_another_failed_gate(self):
        for value in (True, False):
            for vmaf in ({}, {"mean": None}, {"mean": "91"}, {"mean": True}, {"mean": float("inf")}):
                with self.subTest(value=value, vmaf=vmaf):
                    m = self.classify("hwenc", {"vmaf_ge_90": value,
                                               "actual_bitrate_within_10pct": True}, vmaf=vmaf)
                    self.assertEqual(m["signal_state"], "unknown")
                    self.assertIsNone(m["signals"][0]["triggered"])
                    self.assertIn("VMAF", m["signals"][0]["note"])
                    if vmaf.get("mean") == float("inf"):
                        self.assertIsNone(m["signals"][1]["triggered"])
                        self.assertIn("metrics.vmaf.mean", m["measurement_error"])
        result = self.classify("hwenc", {"vmaf_ge_90": True, "actual_bitrate_within_10pct": False},
                               vmaf={"mean": 95})
        self.assertEqual(result["signal_state"], "fail")
        self.assertEqual(_signal_badge_text(result), "FAIL · 有判据未通过")

    def test_explicit_list_direction_is_not_inverted_again(self):
        for key, value, state in (("triggered", True, "fail"), ("passed", True, "pass"),
                                  ("value", True, "pass")):
            self.assertEqual(self.classify("subs", [{"name": "all_clear", key: value}])
                             ["signal_state"], state)
        result = self.classify("hwenc", {"vmaf_ge_90": True}, vmaf={"mean": 95})
        self.assertEqual(_signal_badge_text(result), "PASS · 已测判据通过")
