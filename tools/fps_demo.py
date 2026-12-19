#!/usr/bin/env python3
"""One-command offline comparison of two synthetic 60 fps exports."""
import argparse
from contextlib import nullcontext
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from rtcommon import exe


def run_demo(directory, ffmpeg):
    from analyze import analyze_fps
    from gen_assets import fps_frame, write_clip

    native = directory / "native-60.mp4"
    doubled = directory / "duplicated-30-to-60.mp4"
    # Downsample the existing marked source spatially, not temporally:
    # all 120 frame IDs survive. This is a lightweight control, not editor data.
    try:
        write_clip(native, (fps_frame(i)[::4, ::4] for i in range(120)),
                   320, 180, 60, crf=12, gop=60)
    except SystemExit as error:  # shared encoder reports its failure as a CLI exit
        raise RuntimeError(str(error)) from error
    subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-n", "-i", str(native),
                    "-vf", "fps=30,fps=60", "-an", "-c:v", "libx264", "-crf", "12",
                    "-pix_fmt", "yuv420p", str(doubled)], check=True)

    print("FFmpeg synthetic controls only (not an editor benchmark).")
    print("clip                     nominal fps    content fps    repeated pairs")
    rows = [analyze_fps(path) for path in (native, doubled)]
    for path, row in zip((native, doubled), rows):
        print(f"{path.stem:23} {row['nominal_fps_value']:11.2f} "
              f"{row['effective_content_fps']:14.2f} {row['repeat_token_ratio']:16.2%}")

    # 120 frames contain 119 adjacent pairs. In the second clip, 60 repeat.
    ok = (all(r["frames_decoded"] == 120 and r["nominal_fps_value"] == 60 for r in rows)
          and rows[0]["unique_tokens"] == 120 and rows[0]["repeat_token_ratio"] == 0
          and rows[0]["effective_content_fps"] == 60
          and rows[1]["unique_tokens"] == 60 and rows[1]["repeat_token_ratio"] == round(60 / 119, 4)
          and rows[1]["effective_content_fps"] == 30)
    print("PASS: controls match the expected frame counts." if ok
          else "FAIL: measured controls differ from the expected frame counts.")
    return 0 if ok else 1


def main(argv=None):
    # A redirected Windows stream can otherwise use a legacy code page.
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, metavar="NEW_DIR",
                        help="keep both clips in a new directory; existing paths are not reused")
    args = parser.parse_args(argv)
    if args.out_dir is not None and args.out_dir.exists():
        parser.exit(2, f"fps_demo: --out-dir already exists; choose a new path: {args.out_dir}\n")
    try:
        programs = {}
        for name in ("ffmpeg", "ffprobe"):
            programs[name] = shutil.which(exe(name))
            if not programs[name]:
                raise FileNotFoundError(f"{name} not found; install it or set RT_{name.upper()}")
        try:
            import numpy  # noqa: F401; fail before creating an output directory
        except ImportError:
            parser.exit(2, "fps_demo: numpy is required; install it with python -m pip install numpy\n")

        if args.out_dir is None:
            workspace = tempfile.TemporaryDirectory(prefix="rendertruth-fps-")
        else:
            args.out_dir.mkdir(parents=True, exist_ok=False)
            workspace = nullcontext(args.out_dir)
        with workspace as directory:
            status = run_demo(Path(directory), programs["ffmpeg"])
            if args.out_dir:
                print(f"Clips: {args.out_dir.resolve()}")
            return status
    except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
        parser.exit(2, f"fps_demo: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
