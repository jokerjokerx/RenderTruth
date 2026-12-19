"""Run inside Blender 4.3: generate two actual Video Sequence Editor projects.

See blender-vse-fps.md for the source videos and exact commands.
"""
import bpy
import json
import sys
from pathlib import Path

if "--" not in sys.argv or len(sys.argv[sys.argv.index("--") + 1:]) != 1:
    raise SystemExit("pass one experiment workspace after --")
root = Path(sys.argv[-1]).resolve(strict=True)
for tag in ("native-60", "source-30"):
    if not (root / "media" / f"{tag}.mp4").is_file():
        raise FileNotFoundError(f"missing media/{tag}.mp4")
    if (root / f"{tag}.blend").exists():
        raise FileExistsError(f"choose a workspace without {tag}.blend")
(root / "exports").mkdir(exist_ok=False)
settings = []
for tag, nominal in (("native-60", 60), ("source-30", 30)):
    bpy.ops.wm.read_factory_settings(use_empty=False)
    context = bpy.context
    scene = context.scene
    scene.render.fps, scene.render.fps_base = 60, 1.0
    scene.render.resolution_x, scene.render.resolution_y = 320, 180
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1.0
    scene.frame_start, scene.frame_end, scene.frame_step = 1, 120, 1
    scene.render.use_sequencer = True
    scene.render.use_compositing = False
    scene.render.image_settings.file_format = "FFMPEG"
    codec = scene.render.ffmpeg
    codec.format, codec.codec = "MPEG4", "H264"
    codec.constant_rate_factor, codec.ffmpeg_preset = "HIGH", "GOOD"
    codec.audio_codec = "NONE"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.render.filepath = f"//exports/blender-{tag}.mp4"
    bpy.context.preferences.filepaths.save_version = 0
    scene.sequence_editor_create()
    area = next(area for area in context.screen.areas if area.type == "VIEW_3D")
    area.type = "SEQUENCE_EDITOR"
    region = next(region for region in area.regions if region.type == "WINDOW")
    # Save once first so Blender's normal import operator can generate a portable relative path.
    project = root / f"{tag}.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(project))
    with context.temp_override(area=area, region=region):
        result = bpy.ops.sequencer.movie_strip_add(
            filepath=str(root / "media" / f"{tag}.mp4"),
            frame_start=1, channel=1, relative_path=True, fit_method="FIT",
            adjust_playback_rate=True, use_framerate=False, sound=False,
            set_view_transform=False,
        )
    assert result == {"FINISHED"}
    strip = scene.sequence_editor.active_strip
    assert strip.fps == nominal
    assert strip.frame_final_start == 1 and strip.frame_final_end == 121
    assert strip.filepath.startswith("//media/") and len(scene.sequence_editor.sequences) == 1
    assert scene.render.fps == 60 and scene.render.fps_base == 1.0
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(project))
    settings.append({
        "application": "Blender Video Sequence Editor", "version": bpy.app.version_string,
        "mode": "Blender background; no GUI interaction",
        "project": project.name, "input": strip.filepath,
        "input_reported_fps": strip.fps, "timeline_fps": scene.render.fps,
        "timeline_frames": [1, 120], "playback_rate_adjustment": True,
        "editor_auto_change_scene_fps": False, "strip_fit": "fit",
        "output_resolution": [scene.render.resolution_x,scene.render.resolution_y],
        "format": codec.format, "codec": codec.codec, "quality": codec.constant_rate_factor,
        "preset": codec.ffmpeg_preset, "audio_codec": codec.audio_codec,
        "colors": scene.view_settings.view_transform, "output": scene.render.filepath,
    })
(root / "project-settings.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
print(json.dumps(settings))
