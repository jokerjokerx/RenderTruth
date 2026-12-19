"""FFmpeg round-trip controls for the token-based CFR analyzer (no editor required)."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "tools" / "analyze.py"
FFMPEG = shutil.which(os.environ.get("RT_FFMPEG") or "ffmpeg")
FFPROBE = shutil.which(os.environ.get("RT_FFPROBE") or "ffprobe")


@unittest.skipUnless(FFMPEG and FFPROBE and importlib.util.find_spec("numpy"),
                     "requires ffmpeg, ffprobe and numpy")
class FpsCounts(unittest.TestCase):
    def measure(self, tokens, fps, pts_gap=False, *, mp4=False, audio_seconds=None, offset=None):
        # Independent fixture: the spec's 1280x720 grid at 1/8 scale. Encode
        # explicit known IDs losslessly so the oracle does not use analyzer code.
        frames = []
        for token in tokens:
            frame = bytearray(160 * 90)
            for bit in range(10):
                if token & (1 << bit):
                    x = 5 + 8 * bit
                    for y in range(5, 12):
                        frame[y * 160 + x:y * 160 + x + 7] = b"\xff" * 7
            frames.append(frame)
        with tempfile.TemporaryDirectory() as tmp:
            clip = str(Path(tmp) / ("control.mp4" if mp4 else "control.mkv"))
            timing = (["-vf", "setpts=PTS+4*gte(N\\,2)", "-fps_mode", "vfr"]
                      if pts_gap else [])
            source_clip = str(Path(tmp) / "pre-mux.mp4") if audio_seconds is not None else clip
            codec = ["libx264", "-crf", "0", "-pix_fmt", "yuv420p"] if mp4 else ["ffv1"]
            subprocess.run([FFMPEG, "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray",
                            "-s", "160x90", "-r", str(fps), "-i", "pipe:0", *timing,
                            "-c:v", *codec, source_clip], input=b"".join(frames), check=True, timeout=30)
            if audio_seconds is not None:
                # Shift only the video stream; mux the audio independently so it can outlast video.
                start = ["-itsoffset", str(offset)] if offset is not None else []
                subprocess.run([FFMPEG, "-v", "error", "-copyts", *start, "-i", source_clip,
                                "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono:d={audio_seconds}",
                                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", clip],
                               check=True, timeout=30)
            if offset is not None:
                raw = subprocess.check_output([FFPROBE, "-v", "error", "-select_streams", "v:0",
                                               "-show_entries", "stream=start_time,duration",
                                               "-of", "json", clip], encoding="utf-8", timeout=30)
                start_time = float(json.loads(raw)["streams"][0]["start_time"])
                self.assertGreaterEqual(start_time, offset)
            if pts_gap:
                pts = subprocess.check_output([FFPROBE, "-v", "error", "-select_streams", "v:0",
                                               "-show_entries", "frame=best_effort_timestamp_time",
                                               "-of", "json", clip], encoding="utf-8", timeout=30)
                stamps = [float(f["best_effort_timestamp_time"]) for f in json.loads(pts)["frames"]]
                self.assertGreater(stamps[2] - stamps[1], 2 * (stamps[1] - stamps[0]))
            output = subprocess.check_output([sys.executable, str(CLI), "fps", clip],
                                             encoding="utf-8", timeout=30)
        metrics = json.loads(output)
        self.assertEqual(metrics["frames_decoded"], len(tokens))
        self.assertEqual(metrics["tokens_first16"], tokens[:16])
        return metrics

    def test_unique_120(self):
        m = self.measure(list(range(120)), 60)
        self.assertEqual(m["repeat_token_runs"], [])
        self.assertEqual(m["frames_with_changed_token"], 119)
        self.assertEqual(m["repeat_token_ratio"], 0.0)
        self.assertEqual(m["effective_content_fps"], 60.0)

    def test_doubled_60(self):
        m = self.measure([i // 2 for i in range(120)], 60)
        self.assertEqual(m["frames_with_changed_token"], 59)
        self.assertEqual(m["repeat_token_ratio"], round(60 / 119, 4))
        self.assertEqual(m["effective_content_fps"], 30.0)

    def test_single_frame_has_no_duplicate(self):
        m = self.measure([7], 25)
        self.assertEqual(m["repeat_token_runs"], [])
        self.assertEqual(m["repeat_token_ratio"], 0.0)
        self.assertEqual(m["effective_content_fps"], 25.0)
        self.assertFalse(m["signals"]["duplicate_frames_gt_5pct"])

    def test_constant_clip_is_bounded(self):
        m = self.measure([7] * 25, 25)
        self.assertEqual(m["repeat_token_ratio"], 1.0)
        self.assertEqual(m["effective_content_fps"], 1.0)

    def test_reports_bursts_and_separate_recurrence_at_eof(self):
        m = self.measure([4, 4, 5, 8, 8, 8, 6, 4, 4], 25)
        self.assertEqual(m["repeat_token_runs"], [
            {"token": 4, "start_frame": 0, "end_frame": 1, "repeat_pairs": 1},
            {"token": 8, "start_frame": 3, "end_frame": 5, "repeat_pairs": 2},
            {"token": 4, "start_frame": 7, "end_frame": 8, "repeat_pairs": 1},
        ])
        self.assertEqual(m["repeat_token_ratio"], 4 / 8)

    def test_vfr_timestamp_gap_does_not_create_extra_frames(self):
        m = self.measure([0, 1, 2, 2], 25, pts_gap=True)
        self.assertEqual(m["repeat_token_runs"], [
            {"token": 2, "start_frame": 2, "end_frame": 3, "repeat_pairs": 1}
        ])

    def test_audio_tail_does_not_lower_effective_video_fps(self):
        m = self.measure(list(range(10)), 25, mp4=True, audio_seconds=0.8)
        self.assertGreater(m["duration"], 0.7)  # retain the observed container duration
        self.assertEqual(m["effective_content_fps"], 25.0)
        self.assertEqual(m["fps_timing"], {"duration_seconds": 0.4, "source": "video_stream"})

    def test_vfr_and_nonzero_stream_start_use_own_video_span(self):
        # PTS 0.40, 0.44, 0.64, 0.68; each displayed frame lasts 0.04 s.
        m = self.measure([0, 1, 2, 2], 25, pts_gap=True, mp4=True, audio_seconds=0.8, offset=0.4)
        self.assertGreater(m["duration"], 0.7)
        self.assertAlmostEqual(m["fps_timing"]["duration_seconds"], 0.32, places=3)
        self.assertEqual(m["fps_timing"]["source"], "video_stream")
        self.assertAlmostEqual(m["effective_content_fps"], 9.38, places=2)

    def test_clock_marks_fallback_and_unknown_without_guessing(self):
        sys.path.insert(0, str(CLI.parent))
        self.addCleanup(sys.path.remove, str(CLI.parent))
        from analyze import fps_timing
        self.assertEqual(fps_timing({"duration_ts": "10", "time_base": "1/100", "duration": "5"},
                                    {"duration": "10"}),
                         {"duration_seconds": 0.1, "source": "video_stream"})
        self.assertEqual(fps_timing({"duration_ts": -20, "time_base": "-1/0", "duration": "0.04"},
                                    {"duration": "9"}),
                         {"duration_seconds": 0.04, "source": "video_stream"})
        self.assertEqual(fps_timing({"duration": "N/A"}, {"duration": "0.32"}),
                         {"duration_seconds": 0.32, "source": "container_fallback"})
        self.assertEqual(fps_timing({"duration": "nan"}, {"duration": "inf"}),
                         {"duration_seconds": None, "source": "unknown"})
