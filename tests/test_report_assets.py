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

    def test_checked_in_generated_site_is_current(self):
        # app.js/style.css are author-maintained inputs, not generator outputs.
        # Ignore unrelated deployment assets, but catch orphaned experiment pages.
        shipped = ROOT / "site"
        fixed = {"index.html", "data.js", "site_manifest.json"}
        expected = fixed | set(self.stats["experiment_pages"].values())
        actual = {p.name for p in shipped.iterdir() if p.is_file() and
                  (p.name in fixed or (p.name.startswith("experiment-") and
                                       p.name.endswith(".html")))}
        missing, extra = sorted(expected - actual), sorted(actual - expected)
        changed = sorted(name for name in expected & actual
                         if (shipped / name).read_bytes() != (self.out / name).read_bytes())
        self.assertFalse(missing or extra or changed,
                         f"Run python tools/build_site.py and commit the generated site. "
                         f"Missing: {missing}; outdated: {changed}; obsolete: {extra}")

    @unittest.skipUnless(shutil.which("node"), "requires Node for a JavaScript syntax check")
    def test_rebuilt_scripts_parse_without_executing_them(self):
        for name in ("data.js", "app.js"):
            with self.subTest(script=name):
                p = subprocess.run(["node", "--check", str(self.out / name)], capture_output=True,
                                   text=True, timeout=15)
                self.assertEqual(p.returncode, 0, p.stderr)
