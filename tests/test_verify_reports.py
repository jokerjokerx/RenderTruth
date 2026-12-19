"""Local re-runs must never replace the historical demo report or earlier runs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"


class VerificationReportPaths(unittest.TestCase):
    def test_cli_preflight_failure_preserves_old_evidence_across_two_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp).resolve()
            shutil.copytree(TOOLS, checkout / "tools", ignore=shutil.ignore_patterns("__pycache__"))
            archive = checkout / "results" / "demo" / "verify_report.json"
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b'{"kind":"verify_report","historical":true}\n')
            expected = archive.read_bytes()

            # Prevent media generation by presenting the four preflight input filenames.
            for key in ("pseudo4k/source_4k.mp4", "fps/source_60fps.mp4",
                        "color/source_bars.mp4", "color/bars_nominal.json"):
                path = checkout / "assets" / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            absent = str(checkout / "not-installed")
            env = dict(os.environ, RT_FFMPEG=absent, RT_FFPROBE=absent)
            reports = []
            for _ in range(2):
                result = subprocess.run([sys.executable, "-S", str(checkout / "tools/verify_all.py"),
                                         "--fast"], cwd=checkout, env=env, timeout=30,
                                        capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(archive.read_bytes(), expected)
                marker = next(line for line in result.stdout.splitlines() if "report -> " in line)
                out = Path(marker.split("report -> ", 1)[1])
                self.assertEqual(out.parent, checkout / "verification-reports")
                self.assertNotIn(out, reports)
                self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["overall"], "FAIL")
                reports.append(out)
            self.assertEqual(set(out.parent.iterdir()), set(reports))
            self.assertEqual(list(archive.parent.iterdir()), [archive])
