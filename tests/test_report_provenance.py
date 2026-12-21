"""Evidence labels must come from the collection, not producer names or claims."""
import json
from html.parser import HTMLParser
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from build_site import build


class EvidenceScope(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.results = Path(temp.name, "results")
        self.results.mkdir()
        self.site = Path(temp.name, "output")

    def record(self, filename, experiment):
        path = self.results / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"id": filename, "experiment": experiment,
                                    "app": {"name": "Example editor"},
                                    "metrics": {"pixel_duplicate_ratio": 0.4958}}),
                        encoding="utf-8")

    def page(self, name="index.html"):
        return (self.site / name).read_text(encoding="utf-8")

    def test_mixed_input_counts_each_page_and_preserves_evidence(self):
        self.record("demo/one.json", "fps")
        self.record("demonstration/two.json", "color")  # similar prefix is not demo/
        self.record("other/demo.json", "fps")  # neither is the basename demo.json
        self.assertEqual(build(self.results, self.site)["errors"], [])
        self.assertIn("示例集 1 条，其他来源 2 条", self.page())
        self.assertIn("示例集 1 条，其他来源 1 条", self.page("experiment-fps.html"))
        self.assertIn("示例集 0 条，其他来源 1 条", self.page("experiment-color.html"))
        self.assertIn("近似静态帧对比例仅作辅助", self.page("experiment-fps.html"))
        self.assertNotIn("近似静态帧对比例仅作辅助", self.page("experiment-color.html"))
        self.assertIn("来源文件：other/demo.json", self.page())
        self.assertIn("其他来源 · 待核对", self.page())
        data = json.loads(self.page("data.js").split("window.RT_DATA = ", 1)[1].rstrip(";\n"))
        self.assertEqual({r["source"]: r["in_demo_set"] for r in data},
                         {"demo/one.json": True, "demonstration/two.json": False,
                          "other/demo.json": False})
        self.assertEqual(data[0]["metrics"]["pixel_duplicate_ratio"], 0.4958)

    def test_empty_and_direct_demo_directory(self):
        build(self.results, self.site)
        self.assertIn("暂无测量记录", self.page())
        self.record("demo/one.json", "fps")
        build(self.results / "demo", self.site)
        page = self.page()
        self.assertIn("1 条记录全部来自示例集", page)
        self.assertLess(page.index("数据来源"), page.index("<noscript>"))

    def test_archived_fps_note_is_visible_with_or_without_scripts(self):
        demo = self.results / "demo"
        demo.mkdir()
        archive = Path(__file__).resolve().parents[1] / "results" / "demo"
        for name in ("fps_true.json", "fps_fake.json"):
            (demo / name).write_bytes((archive / name).read_bytes())
        self.record("other/color.json", "color")
        build(self.results, self.site)
        for name in ("index.html", "experiment-fps.html"):
            with self.subTest(name=name):
                html = self.page(name)
                self.assertIn('aria-label="帧率存档读数">', html)
                note = html.split('aria-label="帧率存档读数">', 1)[1].split("</aside>", 1)[0]
                self.assertLess(html.index(note), html.index("<main"))
                for value in ("59.5 fps", "29.5 fps", "60 fps", "30 fps", "0/119",
                              "60/119", "python tools/fps_demo.py", "都不是剪映实测"):
                    self.assertIn(value, note)
        self.assertNotIn("帧率存档读数", self.page("experiment-color.html"))

    def test_same_filenames_do_not_make_new_fps_records_historical(self):
        for name in ("fps_true.json", "fps_fake.json"):
            self.record("demo/" + name, "fps")
        build(self.results, self.site)
        for name in ("index.html", "experiment-fps.html"):
            self.assertNotIn("帧率存档读数", self.page(name))

    def test_editor_experiment_link_is_static_and_not_counted_as_a_record(self):
        self.record("demo/one.json", "fps")
        self.record("demo/two.json", "color")
        stats = build(self.results, self.site)
        url = ("https://github.com/jokerjokerx/RenderTruth/blob/main/"
               "docs/experiments/blender-vse-fps.md")

        class Links(HTMLParser):
            def __init__(self):
                super().__init__()
                self.in_noscript = False
                self.experiment_links = []

            def handle_starttag(self, tag, attrs):
                if tag == "noscript":
                    self.in_noscript = True
                if tag == "a" and dict(attrs).get("href") == url:
                    self.experiment_links.append(self.in_noscript)

            def handle_endtag(self, tag):
                if tag == "noscript":
                    self.in_noscript = False

        for name in ("index.html", "experiment-fps.html", "experiment-color.html"):
            with self.subTest(name=name):
                page = self.page(name)
                parser = Links()
                parser.feed(page)
                if name == "experiment-color.html":
                    self.assertEqual(parser.experiment_links, [])
                else:
                    self.assertEqual(parser.experiment_links, [False])
                    self.assertIn("不是剪映实测", page)
                    self.assertIn("不计入本页记录", page)

        self.assertEqual(stats["record_count"], 2)
        self.assertEqual(stats["experiments"], {"color": 1, "fps": 1})
        self.assertNotIn(url, self.page("data.js"))
        manifest = json.loads(self.page("site_manifest.json"))
        self.assertEqual(manifest["record_count"], 2)
        self.assertEqual(manifest["experiment_count"], 2)
