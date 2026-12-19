"""Capture identity is per invocation, not a rounded wall-clock filename."""
import contextlib
import datetime
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
import record
import regress


class CaptureIds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'source.mp4'
        self.export = self.root / 'export.mp4'
        self.source.write_bytes(b'test source')
        self.export.write_bytes(b'test export')
        self.time = datetime.datetime(2026, 1, 2, 12, 1, 4, 123456, datetime.timezone.utc)
        analyzer = SimpleNamespace(analyze_fps=lambda _: {}, analyze_color=None,
                                   analyze_pseudo4k=None, probe_summary=lambda _: {})
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(record, 'RESULTS', self.root / 'results'))
        stack.enter_context(mock.patch.dict(sys.modules, {'analyze': analyzer}))

    def capture(self, instant, destination=None, app="test app"):
        stdout = io.StringIO()
        args = SimpleNamespace(expect_input_sha256=None, input=str(self.source), out=destination,
                               export=str(self.export), experiment='fps', app=app, ref=None,
                               version='test', params='', machine='test', notes='')
        clock = mock.Mock()
        clock.datetime.now.return_value = instant
        with mock.patch.object(record, 'datetime', clock), contextlib.redirect_stdout(stdout):
            record.capture(args)
        written = Path(json.loads(stdout.getvalue())['written'])
        return written, json.loads(written.read_text(encoding='utf-8'))

    def test_default_paths_survive_identical_clock_and_preserve_first_record(self):
        first, old = self.capture(self.time)
        original = first.read_bytes()
        self.export.write_bytes(b'another test export')
        second, new = self.capture(self.time)
        self.assertNotEqual(old['id'], new['id'])
        self.assertNotEqual(old['export']['sha256'], new['export']['sha256'])
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), original)
        for path, rec in ((first, old), (second, new)):
            self.assertEqual(path.stem, rec['id'])
            self.assertEqual(path.parent, self.root / 'results' / 'fps')
            self.assertEqual(rec['schema'], 1)

    def test_custom_outputs_do_not_share_an_id_even_at_identical_clock(self):
        _, first = self.capture(self.time, self.root / 'a.json')
        _, second = self.capture(self.time, self.root / 'b.json')
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(first['captured_at'], second['captured_at'])

    def test_distinct_subsecond_captures_sort_by_time_not_random_id(self):
        _, earlier = self.capture(self.time, self.root / 'early.json')
        _, later = self.capture(self.time + datetime.timedelta(microseconds=1), self.root / 'late.json')
        self.assertEqual(regress.primary_key(earlier), regress.primary_key(later))
        self.assertLess(regress.rec_sort_key(earlier)[0], regress.rec_sort_key(later)[0])
        self.assertEqual(datetime.datetime.fromisoformat(earlier['captured_at']), self.time)

    def test_app_name_stays_intact_but_default_filename_is_portable_and_bounded(self):
        for app, expected in (("Studio / Preview: V2", "Studio-Preview-V2"),
                              ("剪映 专业版", "剪映-专业版"), ("!", "app"),
                              ("编辑器" * 100, None)):
            with self.subTest(app=app):
                path, rec = self.capture(self.time, app=app)
                self.assertEqual(path.parent, self.root / 'results' / 'fps')
                self.assertEqual(rec['app']['name'], app)
                slug = path.stem.split('_fps_', 1)[1].rsplit('_', 1)[0]
                self.assertLessEqual(len(slug.encode('utf-8')), 64)
                if expected is not None:
                    self.assertEqual(slug, expected)
        # Sanitizing app labels never renames an explicit output file.
        dest = self.root / 'my custom result.json'
        path, rec = self.capture(self.time, dest, app='My App / Preview: V3')
        self.assertEqual(path, dest)
        self.assertEqual(rec['app']['name'], 'My App / Preview: V3')
