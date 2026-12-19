"""Evidence labels must come from the collection, not producer names or claims."""
import json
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
