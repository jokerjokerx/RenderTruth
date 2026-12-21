"""Portable checks for the recipe; real Kdenlive renders are documented separately."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as XML

RECIPE = Path(__file__).resolve().parents[1] / "docs" / "experiments" / "kdenlive_fps_timing.py"
spec = importlib.util.spec_from_file_location("kdenlive_fps_recipe", RECIPE)
recipe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recipe)


class KdenliveRecipe(unittest.TestCase):
    def test_new_native_project_carries_clip_bin_and_explicit_timeline_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            env, profile = recipe.isolated_settings(work)
            source = work / "clip & source.mp4"
            source.write_bytes(b"synthetic placeholder, no decoding needed")
            project = work / "test.kdenlive"
            recipe.write_project(project, source, 30, profile)
            before = project.read_bytes()
            node = XML.parse(project).getroot()
            self.assertEqual(node.find("profile").get("frame_rate_num"), "60")
            self.assertEqual(node.find("profile").get("width"), "320")
            self.assertEqual(node.find("playlist[@id='clips']/entry").attrib,
                             {"producer": "timeline_clip", "in": "0", "out": "119"})
            self.assertEqual(node.find("playlist[@id='main_bin']/property[@name='xml_retain']").text, "1")
            self.assertEqual(node.find("playlist[@id='main_bin']/property"
                                       "[@name='kdenlive:docproperties.profile']").text, str(profile))
            self.assertEqual(node.find("chain/property[@name='resource']").text, str(source))
            self.assertEqual(node.find("chain/property[@name='meta.media.frame_rate_num']").text, "30")
            self.assertEqual(env["QT_QPA_PLATFORM"], "offscreen")
            custom = Path(env["XDG_DATA_HOME"]) / "kdenlive" / "export" / "customprofiles.xml"
            preset = XML.parse(custom).find("profile")
            self.assertEqual(preset.get("name"), recipe.PRESET)
            self.assertIn("audio_off=1", preset.get("args"))
            with self.assertRaises(FileExistsError):
                recipe.write_project(project, source, 60, profile)
            self.assertEqual(project.read_bytes(), before)

    def invoke(self, cwd, output, env=None):
        return subprocess.run([sys.executable, str(RECIPE), "--out-dir", str(output)],
                              cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=20)

    def test_missing_editor_or_unsupported_system_cannot_create_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "not-created"
            run = self.invoke(root, output, env=dict(os.environ, PATH=str(root)))
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            expected = "Install Kdenlive" if sys.platform == "linux" else "Linux only"
            self.assertIn(expected, run.stderr)
            self.assertFalse(output.exists())

    def test_wrong_program_is_not_accepted_as_kdenlive(self):
        with patch.object(recipe.subprocess, "check_output", return_value="ffmpeg version 7.1.6"):
            with self.assertRaisesRegex(ValueError, "unexpected kdenlive --version"):
                recipe.identify_editor("wrong-kdenlive")

    def test_existing_directory_is_not_touched_even_if_editor_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sentinel = root / "measurements.json"
            sentinel.write_text(json.dumps({"existing": True}), encoding="utf-8")
            before = sentinel.read_bytes()
            run = self.invoke(root, root, env=dict(os.environ, PATH=str(root)))
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertIn("already exists", run.stderr)
            self.assertEqual(sentinel.read_bytes(), before)
            self.assertEqual(list(root.iterdir()), [sentinel])

    def test_expected_counts_distinguish_frames_from_fps_and_require_video_timing(self):
        example = Path("example.mp4")
        metric = {"fps_timing": {"duration_seconds": 2.0, "source": "video_stream"},
                  "repeat_token_runs": [], "duration": 2.005, "nominal_fps_value": 60,
                  "frames_decoded": 120, "unique_tokens": 120, "effective_content_fps": 60,
                  "tokens_first16": list(range(16)), "probe": {"width": 320, "height": 180}}
        probe = {"streams": [{"codec_type": "audio", "codec_name": "aac"}]}

        def row(data):
            return recipe.measure(example, example, data, probe, lambda _: "not media", "native-60", "default")

        self.assertTrue(row(metric)["matches_expected"])
        self.assertFalse(row({**metric, "unique_tokens": 60})["matches_expected"])
        self.assertFalse(row({**metric, "duration": 2.0})["matches_expected"])
        self.assertFalse(row({**metric, "fps_timing": {"duration_seconds": 2.0,
                                                     "source": "container_fallback"}})["matches_expected"])

    def test_empty_or_wrong_media_version_is_rejected_without_pinning_builds(self):
        for name, other in (("ffmpeg", "ffprobe"), ("ffprobe", "ffmpeg")):
            for output in ("", "\n  ", "Python 3.12.16", f"{other} version 7.1", f"{name} version"):
                with self.subTest(name=name, output=output), \
                        patch.object(recipe.subprocess, "check_output", return_value=output):
                    with self.assertRaisesRegex(ValueError, f"unexpected {name} -version"):
                        recipe.identify_media_tool(name, name)

            line = f"{name} version N-custom+git build"
            with patch.object(recipe.subprocess, "check_output", return_value=line + "\nconfiguration") as run:
                self.assertEqual(recipe.identify_media_tool(name, name), line)
                self.assertEqual(run.call_args.args[0], [name, "-version"])
