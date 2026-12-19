"""Fast verification fills only required missing sources; no unrelated renders."""
import errno
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))


@unittest.skipUnless(importlib.util.find_spec("numpy"), "requires numpy")
class MissingCoreAssets(unittest.TestCase):
    def test_cli_fills_only_missing_file_and_keeps_all_existing_sources_byte_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp).resolve()
            shutil.copytree(TOOLS, checkout / "tools", ignore=shutil.ignore_patterns("__pycache__"))
            assets = checkout / "assets"
            existing = {
                "pseudo4k/source_4k.mp4": b"pre-existing 4K source",
                "fps/source_60fps.mp4": b"pre-existing FPS source",
                "color/source_bars.mp4": b"pre-existing color source",
            }
            for rel, contents in existing.items():
                path = assets / rel
                path.parent.mkdir(parents=True)
                path.write_bytes(contents)
            for _ in range(2):
                run = subprocess.run([sys.executable, str(checkout / "tools/gen_assets.py"), "missing-core"],
                                     cwd=checkout, timeout=25, capture_output=True, encoding="utf-8")
                self.assertEqual(run.returncode, 0, run.stderr)
                nominal = assets / "color/bars_nominal.json"
                self.assertEqual(len(json.loads(nominal.read_text(encoding="utf-8"))), 16)
                self.assertEqual({p.relative_to(assets).as_posix() for p in assets.rglob("*") if p.is_file()},
                                 set(existing) | {"color/bars_nominal.json"})
                for rel, contents in existing.items():
                    self.assertEqual((assets / rel).read_bytes(), contents)

    def test_media_generation_error_does_not_publish_partial_source(self):
        from gen_assets import create_missing_source
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "source.mp4"
            def broken(path):
                path.write_bytes(b"incomplete")
                raise OSError("test encoder failure")
            with self.assertRaisesRegex(OSError, "test encoder failure"):
                create_missing_source(out, broken)
            self.assertEqual(list(out.parent.iterdir()), [])

    def test_source_appears_only_through_complete_staged_promotion(self):
        from gen_assets import create_missing_source
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve() / "source.mp4"
            source_bytes = b"header-and-complete-video"
            path_open = Path.open

            def guard(path, mode="r", *args, **kwargs):
                if path == out and any(ch in mode for ch in "wax+"):
                    self.fail("the final path may not be opened for a streaming copy")
                return path_open(path, mode, *args, **kwargs)

            def generate(path):
                with path.open("wb") as f:
                    f.write(b"header-")
                    f.flush()
                    self.assertFalse(out.exists())
                    f.write(b"and-complete-video")
                self.assertFalse(out.exists())

            with patch.object(Path, "open", guard):
                self.assertTrue(create_missing_source(out, generate))
                self.assertEqual(out.read_bytes(), source_bytes)
            self.assertEqual(list(out.parent.iterdir()), [out])

    def test_unsupported_atomic_promotion_leaves_no_partial_file(self):
        from gen_assets import create_missing_source
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "source.mp4"
            primitive = "rename" if os.name == "nt" else "link"
            with patch.object(os, primitive, side_effect=OSError(errno.EXDEV, "unsupported")):
                with self.assertRaisesRegex(OSError, "cannot atomically publish.*use a local filesystem"):
                    create_missing_source(out, lambda path: path.write_bytes(b"complete source"))
            self.assertEqual(list(out.parent.iterdir()), [])

    def test_missing_source_created_by_another_run_is_not_overwritten(self):
        from gen_assets import create_missing_source
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "source.mp4"
            def generate(path):
                path.write_bytes(b"replacement candidate")
                out.write_bytes(b"file that appeared during the encode")
            self.assertFalse(create_missing_source(out, generate))
            self.assertEqual(out.read_bytes(), b"file that appeared during the encode")
            self.assertEqual(list(out.parent.iterdir()), [out])

    def test_fast_selects_only_core_sources_but_default_keeps_full_generation(self):
        import verify_all
        for fast, generator in ((True, "missing-core"), (False, "all")):
            with self.subTest(fast=fast), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                calls = []
                def run(args, **kwargs):
                    if str(args[1]).endswith("gen_assets.py"):
                        calls.append(args[2])
                        for rel in verify_all.NEEDED_ASSETS:
                            path = root / rel
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.touch()
                    return subprocess.CompletedProcess(args, 0, b"test version", b"")
                with patch.object(verify_all, "ASSETS", root), patch.object(verify_all, "exe", lambda n: n), \
                        patch.object(verify_all, "subprocess", SimpleNamespace(run=run)):
                    report = {"fast_mode": fast}
                    self.assertEqual(verify_all.preflight(report, []), [])
                self.assertEqual(calls, [generator])
                self.assertTrue(report["assets"]["generated"])
