"""Audio-only SciPy requirement and a real, short synthetic WAV spectrum."""
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


TOOLS = Path(__file__).resolve().parents[1] / "tools"
HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
HAVE_AUDIO = (HAVE_NUMPY and importlib.util.find_spec("scipy") is not None and
              all(shutil.which(os.environ.get("RT_" + n.upper()) or n) for n in ("ffmpeg", "ffprobe")))


class AudioDependencies(unittest.TestCase):
    @unittest.skipUnless(HAVE_NUMPY, "requires numpy to exercise the audio-only prerequisite")
    def test_missing_scipy_explained_before_media_access_on_all_capture_commands(self):
        # Model a normal FPS-only installation even when the CI machine has SciPy.
        launch = ("import sys,runpy; sys.modules['scipy']=None; sys.argv=sys.argv[1:]; "
                  "runpy.run_path(sys.argv[0],run_name='__main__')")
        with tempfile.TemporaryDirectory() as tmp:
            for script, args in [
                ("analyze_audio.py", ["missing.wav"]),
                ("analyze.py", ["audio", "missing.wav"]),
                ("record.py", ["--experiment", "audio", "--app", "Synthetic", "--version", "test",
                              "--input", "missing.wav", "--export", "missing.wav", "--out", "out.json"]),
            ]:
                with self.subTest(script=script):
                    run = subprocess.run([sys.executable, "-c", launch, str(TOOLS / script), *args],
                                         cwd=tmp, capture_output=True, text=True, timeout=15)
                    self.assertEqual(run.returncode, 2, run.stderr)
                    self.assertEqual(run.stdout, "")
                    self.assertIn("python -m pip install scipy", run.stderr)
                    self.assertNotIn("Traceback", run.stderr)
                    self.assertFalse((Path(tmp) / "out.json").exists())

    @unittest.skipUnless(HAVE_AUDIO, "requires ffmpeg, ffprobe, numpy and scipy")
    def test_known_mono_tone_has_a_real_welch_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "synthetic-tone.wav"
            # 0.2 s of 1 kHz PCM, no network or third-party samples.
            samples = [round(12000 * math.sin(2 * math.pi * 1000 * i / 48000)) for i in range(9600)]
            with wave.open(str(clip), "wb") as stream:
                stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                stream.writeframes(struct.pack(f"<{len(samples)}h", *samples))
            run = subprocess.run([sys.executable, str(TOOLS / "analyze_audio.py"), str(clip)],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual((result["sample_rate"], result["channels"], result["decoded_samples"]),
                             (48000, 1, 9600))
            self.assertEqual(result["spectrum"]["welch_nperseg"], 8192)
            self.assertTrue(900 < result["spectrum"]["bandwidth_60db_hz"] < 1300)
            self.assertFalse(result["signals"]["clip_increased"])
