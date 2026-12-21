#!/usr/bin/env python3
"""Rerun the four Kdenlive frame-marker exports without an existing project."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4
from xml.etree import ElementTree as XML

TOOLS = Path(__file__).resolve().parents[2] / "tools"
CASES = {"native-60": 60, "source-30": 30}
PRESET = "RenderTruth H264 video only"
PROFILE = {
    "description": "RenderTruth 320x180 60 fps",
    "frame_rate_num": 60, "frame_rate_den": 1, "width": 320, "height": 180,
    "progressive": 1, "sample_aspect_num": 1, "sample_aspect_den": 1,
    "display_aspect_num": 16, "display_aspect_den": 9, "colorspace": 709,
}
RANGE = {"in": "0", "out": "119"}


def element(parent, tag, **attrs):
    return XML.SubElement(parent, tag, {key: str(value) for key, value in attrs.items()})


def properties(parent, values):
    for key, value in values.items():
        element(parent, "property", name=key).text = str(value)


def uid():
    return "{" + str(uuid4()) + "}"


def write_project(project, source, source_fps, profile):
    """Construct a one-track Kdenlive bin, sequence and project tractor."""
    document, sequence, clip = uid(), uid(), uid()
    root = XML.Element("mlt", {"LC_NUMERIC": "C", "producer": "main_bin",
                               "root": str(source.parent), "version": "7.28.0"})
    element(root, "profile", **PROFILE)
    properties(element(root, "producer", id="black", **{"in": "0", "out": "600"}), {
        "length": 2147483647, "eof": "continue", "resource": "black", "mlt_service": "color",
        "mlt_image_format": "rgba", "set.test_audio": 0, "kdenlive:playlistid": "black_track",
    })
    # Kdenlive's project-bin and timeline copies share one clip ID. The short
    # synthetic clip fits in the whole-file hash that Kdenlive uses for small media.
    clip_hash = hashlib.md5(source.read_bytes(), usedforsecurity=False).hexdigest()
    for name in ("bin_clip", "timeline_clip"):
        properties(element(root, "chain", id=name, out=RANGE["out"]), {
            "length": 120, "eof": "pause", "resource": source, "mlt_service": "avformat-novalidate",
            "audio_index": -1, "video_index": 0, "vstream": 0, "seekable": 1, "format": 3,
            "meta.media.nb_streams": 1, "meta.media.0.stream.type": "video",
            "meta.media.frame_rate_num": source_fps, "meta.media.frame_rate_den": 1,
            "meta.media.0.stream.frame_rate": source_fps, "meta.media.0.codec.name": "h264",
            "meta.media.0.codec.width": 320, "meta.media.0.codec.height": 180,
            "meta.media.width": 320, "meta.media.height": 180,
            "kdenlive:file_size": source.stat().st_size, "kdenlive:file_hash": clip_hash,
            "kdenlive:id": 3, "kdenlive:originalurl": source, "kdenlive:control_uuid": clip,
            "kdenlive:clip_type": 2, "kdenlive:proxy": "-", "set.test_audio": 1, "set.test_image": 0,
        })
    playlist = element(root, "playlist", id="clips")
    element(playlist, "entry", producer="timeline_clip", **RANGE)
    element(root, "playlist", id="overlaps")
    track = element(root, "tractor", id="video_track", **RANGE)
    properties(track, {"kdenlive:timeline_active": 1})
    for name in ("clips", "overlaps"):
        element(track, "track", producer=name, hide="audio")
    timeline = element(root, "tractor", id=sequence, **RANGE)
    properties(timeline, {
        "kdenlive:sequenceproperties.hasAudio": 0, "kdenlive:sequenceproperties.hasVideo": 1,
        "kdenlive:clip_type": 2, "kdenlive:maxduration": 120, "kdenlive:clipname": "RenderTruth synthetic",
        "kdenlive:uuid": sequence, "kdenlive:producer_type": 17, "kdenlive:id": 4,
        "kdenlive:control_uuid": uid(), "kdenlive:folderid": 2,
        "kdenlive:sequenceproperties.activeTrack": 0, "kdenlive:sequenceproperties.documentuuid": document,
        "kdenlive:sequenceproperties.position": 0, "kdenlive:sequenceproperties.tracks": 3,
        "kdenlive:sequenceproperties.tracksCount": 1, "kdenlive:sequenceproperties.zonein": 0,
        "kdenlive:sequenceproperties.zoneout": 119, "kdenlive:sequenceproperties.groups": "[]",
        "kdenlive:sequenceproperties.guides": "[]",
    })
    element(timeline, "track", producer="black")
    element(timeline, "track", producer="video_track")
    properties(element(timeline, "transition", id="blend"), {
        "a_track": 0, "b_track": 1, "mlt_service": "qtblend", "kdenlive_id": "qtblend",
        "internal_added": 237, "always_active": 1,
    })
    bin_ = element(root, "playlist", id="main_bin")
    properties(bin_, {
        "kdenlive:folder.-1.2": "Sequences", "kdenlive:sequenceFolder": 2,
        "kdenlive:docproperties.activetimeline": sequence, "kdenlive:docproperties.audioChannels": 2,
        "kdenlive:docproperties.documentid": 1752861662545, "kdenlive:docproperties.enableTimelineZone": 0,
        "kdenlive:docproperties.enableproxy": 0, "kdenlive:docproperties.kdenliveversion": "24.12.3",
        "kdenlive:docproperties.opensequences": sequence, "kdenlive:docproperties.profile": profile,
        "kdenlive:docproperties.uuid": document, "kdenlive:docproperties.version": "1.1",
        "xml_retain": 1,
    })
    element(bin_, "entry", producer="bin_clip", **RANGE)
    element(bin_, "entry", producer=sequence, **RANGE)
    tractor = element(root, "tractor", id="project", **RANGE)
    properties(tractor, {"kdenlive:projectTractor": 1})
    element(tractor, "track", producer=sequence, **RANGE)
    tree = XML.ElementTree(root)
    XML.indent(tree, space="  ")
    with project.open("xb") as stream:
        tree.write(stream, encoding="utf-8", xml_declaration=True)


def isolated_settings(work):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "TMPDIR"):
        directory = work / key.lower()
        directory.mkdir(mode=0o700)
        env[key] = str(directory)
    data = Path(env["XDG_DATA_HOME"]) / "kdenlive"
    profile = data / "profiles" / "rendertruth60"
    profile.parent.mkdir(parents=True)
    profile.write_text("".join(f"{key}={value}\n" for key, value in PROFILE.items()), encoding="utf-8")
    custom = data / "export" / "customprofiles.xml"
    custom.parent.mkdir()
    presets = XML.Element("profiles", version="1")
    element(presets, "profile", name=PRESET, extension="mp4", qualities="15,45", defaultquality="23",
            args="f=mp4 movflags=+faststart vcodec=libx264 crf=%quality preset=veryfast "
                 "pix_fmt=yuv420p g=15 an=1 audio_off=1")
    XML.ElementTree(presets).write(custom, encoding="utf-8", xml_declaration=True)
    return env, profile


def identify_editor(editor):
    with tempfile.TemporaryDirectory(prefix="rt-kdenlive-version-") as temporary:
        env, _ = isolated_settings(Path(temporary))
        value = subprocess.check_output([editor, "--version"], env=env, stderr=subprocess.DEVNULL,
                                        timeout=30, encoding="utf-8").strip()
    if not re.fullmatch(r"kdenlive +[0-9]+[.][0-9]+[.][0-9]+.*", value, re.IGNORECASE):
        raise ValueError(f"unexpected kdenlive --version output: {value!r}")
    return value


def identify_media_tool(program, name):
    value = subprocess.check_output([program, "-version"], stderr=subprocess.DEVNULL,
                                    timeout=30, encoding="utf-8").strip()
    first_line = value.splitlines()[0].strip() if value else ""
    if not re.match(rf"^{name} version +[^ ]", first_line, re.IGNORECASE):
        raise ValueError(f"unexpected {name} -version output: {first_line!r}")
    return first_line


def measure(source, output, metrics, probe, sha, case, preset):
    timing = metrics["fps_timing"]
    repeat_pairs = sum(run["repeat_pairs"] for run in metrics["repeat_token_runs"])
    audio = [s.get("codec_name") for s in probe["streams"] if s.get("codec_type") == "audio"]
    last_run = next(reversed(metrics["repeat_token_runs"]), None)
    row = {
        "input": f"media/{source.name}", "input_sha256": sha(source),
        "output": output.name, "output_sha256": sha(output), "preset": preset, "source_fps": CASES[case],
        "video_stream_seconds": timing["duration_seconds"], "time_source": timing["source"],
        "container_seconds": metrics["duration"], "audio_codecs": audio, "nominal_fps": metrics["nominal_fps_value"],
        "frame_count": metrics["frames_decoded"], "distinct_markers": metrics["unique_tokens"],
        "effective_fps": metrics["effective_content_fps"], "adjacent_repeat_pairs": repeat_pairs,
        "first_16_markers": metrics["tokens_first16"], "last_repeat_run": last_run,
    }
    default = preset == "default"
    source_fps = CASES[case]
    row["matches_expected"] = (
        timing == {"duration_seconds": 2.0, "source": "video_stream"} and
        row["container_seconds"] == (2.005 if default else 2.0) and
        audio == (["aac"] if default else []) and row["nominal_fps"] == 60 and row["frame_count"] == 120 and
        row["effective_fps"] == source_fps and row["distinct_markers"] == 2 * source_fps and
        (metrics["probe"]["width"], metrics["probe"]["height"]) == (320, 180) and
        ((repeat_pairs == 0 and not last_run) if source_fps == 60 else
         (repeat_pairs == 60 and last_run == {"token": 118, "start_frame": 117, "end_frame": 119,
                                              "repeat_pairs": 2}))
    )
    return row


def run(work, editor):
    sys.path.insert(0, str(TOOLS))
    from analyze import analyze_fps
    from rtcommon import exe, ffprobe_json, sha256_file

    version = identify_editor(editor)
    tool_versions = {name: identify_media_tool(exe(name), name) for name in ("ffmpeg", "ffprobe")}
    work.mkdir()
    env, profile = isolated_settings(work)
    media = work / "media"
    subprocess.run([sys.executable, str(TOOLS / "fps_demo.py"), "--out-dir", str(media)],
                   check=True, timeout=120)
    subprocess.run([exe("ffmpeg"), "-v", "error", "-nostdin", "-n", "-i", str(media / "native-60.mp4"),
                    "-vf", "fps=30", "-an", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p",
                    str(media / "source-30.mp4")], check=True, timeout=90)
    rows = []
    for case, source_fps in CASES.items():
        project, source = work / f"{case}.kdenlive", media / f"{case}.mp4"
        write_project(project, source, source_fps, profile)
        for key, options in (("default", []), ("video-only", ["--render-preset", PRESET])):
            out = work / f"{case}-{key}.mp4"
            log = out.with_suffix(".log")
            with log.open("xb") as stream:
                result = subprocess.run([editor, *options, "--render", str(project), str(out)],
                                        env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=180)
            if result.returncode or not out.is_file() or not out.stat().st_size:
                raise RuntimeError(f"Kdenlive did not complete {out.name}: see {log}")
            rows.append(measure(source, out, analyze_fps(out), ffprobe_json(out),
                                sha256_file, case, key))
    summary = work / "measurements.json"
    with summary.open("x", encoding="utf-8") as stream:
        json.dump({"kind": "synthetic Kdenlive headless exports",
                   "environment": {**tool_versions, "editor": version,
                                   "os": platform.freedesktop_os_release().get("PRETTY_NAME", "Linux"),
                                   "architecture": platform.machine(), "python": platform.python_version()},
                   "measurements": rows}, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"Kdenlive measures: {summary}")
    return 0 if all(row["matches_expected"] for row in rows) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="new directory; existing runs are never overwritten")
    args = parser.parse_args(argv)
    work = args.out_dir.absolute()
    if work.exists() or work.is_symlink():
        parser.exit(2, f"Choose a new output directory; already exists: {work}\n")
    if sys.platform != "linux":
        parser.exit(2, "This offscreen recipe is tested on Linux only.\n")
    editor = shutil.which("kdenlive")
    if editor is None:
        parser.exit(2, "Install Kdenlive (this experiment used 24.12.3).\n")
    try:
        return run(work, editor)
    except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"Kdenlive replay did not finish: {exc}\n")


if __name__ == "__main__":
    sys.exit(main())
