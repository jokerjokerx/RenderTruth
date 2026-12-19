#!/usr/bin/env python3
"""One-command offline comparison of two synthetic 60 fps exports."""
import argparse
import errno
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from rtcommon import exe

CLIP_NAMES = ("native-60.mp4", "duplicated-30-to-60.mp4")


def run_demo(directory, ffmpeg):
    from analyze import analyze_fps
    from gen_assets import fps_frame, write_clip

    native, doubled = (directory / name for name in CLIP_NAMES)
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


def staging_parent(destination):
    """Stage on the destination volume without creating the requested directories."""
    parent = destination.absolute().parent
    while not parent.is_dir():
        if parent.exists() or parent.is_symlink() or parent == parent.parent:
            raise NotADirectoryError(f"not a usable output parent: {parent}")
        parent = parent.parent
    return parent


def promote_clip(source, target):
    if os.name == "nt":
        os.rename(source, target)  # Windows must not replace a destination.
    else:
        # POSIX rename could replace a destination; do not fall back to copying.
        try:
            os.link(source, target)
        except OSError as error:
            unsupported = {errno.EXDEV, errno.ENOSYS, errno.EPERM,
                           getattr(errno, "ENOTSUP", -1), getattr(errno, "EOPNOTSUPP", -1)}
            if error.errno not in unsupported:
                raise
            raise OSError(f"cannot safely publish {target.name}: {error}; "
                          "choose --out-dir on a filesystem that supports hard links") from error


def same_published_file(first, second):
    return (os.path.samestat(first, second) and first.st_mode == second.st_mode
            and first.st_size == second.st_size and first.st_mtime_ns == second.st_mtime_ns)


def rollback_publication(destination, owner, published):
    # Only remove files this invocation published and an empty directory it made.
    try:
        if not os.path.samestat(owner, destination.lstat()):
            return
    except OSError:
        return
    for path, previous in published:
        try:
            if same_published_file(previous, path.lstat()):
                path.unlink()
        except OSError:
            pass  # Do not mask the original publication error.
    try:
        if os.path.samestat(owner, destination.lstat()):
            destination.rmdir()
    except OSError:
        pass  # A concurrent writer's files keep the directory nonempty.


def publish_verified_clips(directory, destination):
    sources = [(directory / name, (directory / name).lstat()) for name in CLIP_NAMES]
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        destination.mkdir()
    except FileExistsError as error:
        raise RuntimeError(f"--out-dir already exists; choose a new path: {destination}") from error
    owner = destination.lstat()
    published = []
    try:
        for source, original in sources:
            if not os.path.samestat(owner, destination.lstat()):
                raise RuntimeError("output directory changed during publication")
            target = destination / source.name
            promote_clip(source, target)
            published.append((target, original))
    except (OSError, RuntimeError, KeyboardInterrupt):
        rollback_publication(destination, owner, published)
        raise


def main(argv=None):
    # A redirected Windows stream can otherwise use a legacy code page.
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, metavar="NEW_DIR",
                        help="keep both clips in a new directory; existing paths are not reused")
    args = parser.parse_args(argv)
    if args.out_dir is not None and (args.out_dir.exists() or args.out_dir.is_symlink()):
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

        parent = staging_parent(args.out_dir) if args.out_dir is not None else None
        with tempfile.TemporaryDirectory(prefix="rendertruth-fps-", dir=parent) as directory:
            status = run_demo(Path(directory), programs["ffmpeg"])
            if status == 0 and args.out_dir is not None:
                publish_verified_clips(Path(directory), args.out_dir)
                print(f"Clips: {args.out_dir.resolve()}")
            return status
    except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
        parser.exit(2, f"fps_demo: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
