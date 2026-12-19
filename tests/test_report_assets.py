"""Check the shipped offline page graph, including the JavaScript actually referenced."""
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_site import build


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = []
        self.inline = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._in_script = True
            self.sources.append(dict(attrs).get("src"))

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False


class ReportAssets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.out = Path(tmp.name)
        cls.stats = build(ROOT / "results", cls.out)

    def test_all_pages_use_only_the_two_parsed_local_scripts(self):
        self.assertEqual(self.stats["errors"], [])
        names = ["index.html", *self.stats["experiment_pages"].values()]
        for name in names:
            with self.subTest(page=name):
                parser = _Scripts()
                parser.feed((self.out / name).read_text(encoding="utf-8"))
                self.assertEqual(parser.sources, ["data.js", "app.js"])
                self.assertEqual(parser.inline, [])
                for src in parser.sources:
                    self.assertTrue((self.out / src).is_file())
        for asset in ("app.js", "style.css"):
            self.assertEqual((self.out / asset).read_text(encoding="utf-8"),
                             (ROOT / "site" / asset).read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("node"), "requires Node for a JavaScript syntax check")
    def test_rebuilt_scripts_parse_without_executing_them(self):
        for name in ("data.js", "app.js"):
            with self.subTest(script=name):
                p = subprocess.run(["node", "--check", str(self.out / name)], capture_output=True,
                                   text=True, timeout=15)
                self.assertEqual(p.returncode, 0, p.stderr)
