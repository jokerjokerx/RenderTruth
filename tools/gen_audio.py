#!/usr/bin/env python3
"""RenderTruth audio authenticity experiment - deterministic test asset generator.

Generates assets/audio/source.wav (48 kHz / stereo / 16-bit PCM / 2.6 s):
  [0.00, 1.00]  left: log sweep 100 Hz -> 23.5 kHz (above 44.1 kHz Nyquist 22.05 kHz)
                right: 1 kHz short burst at 0.35-0.40 s
  [1.30, 1.70]  both channels 440 Hz anti-phase (+/-0.5)
  t = 1.72      single-sample impulse on both channels (amplitude 0.8)
  [1.80, 2.50]  both channels 500 Hz sine, amplitude 0.97 (near full scale, no clipping)
  [2.50, 2.60]  silence

Usage:
  python tools/gen_audio.py                  # only source.wav
  python tools/gen_audio.py --demo-exports   # also render 4 simulated exports via ffmpeg

Simulated exports:
  assets/audio/export_true.flac          PCM -> FLAC, 48 kHz / stereo / 16-bit
  assets/audio/export_fake_resample.wav  -ar 44100 then back to -ar 48000
  assets/audio/export_fake_clip.wav      volume=2.0
  assets/audio/export_fake_swap.wav      pan=stereo|c0=c1|c1=c0
"""
from __future__ import annotations

import argparse
import math
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import ASSETS, exe

AUDIO_DIR = ASSETS / "audio"

SR = 48000
CHANNELS = 2
DURATION = 2.6

# Shared asset parameters (analyze_audio.py imports these).
SWEEP = {"t0": 0.0, "t1": 1.0, "f0": 100.0, "f1": 23500.0, "amp": 0.5, "channel": 0, "fade_s": 0.002}
BURST_1K = {"t0": 0.35, "t1": 0.40, "freq": 1000.0, "amp": 0.5, "channel": 1}
ANTIPHASE = {"t0": 1.30, "t1": 1.70, "freq": 440.0, "amp": 0.5}
IMPULSE = {"t": 1.72, "amp": 0.8}
PEAK_TONE = {"t0": 1.80, "t1": 2.50, "freq": 500.0, "amp": 0.97}

SOURCE_NAME = "source.wav"


def _fade_envelope(n: int, n_fade: int) -> np.ndarray:
    env = np.ones(n, dtype=np.float64)
    if n_fade > 0:
        k = np.arange(n_fade, dtype=np.float64)
        ramp = 0.5 - 0.5 * np.cos(np.pi * k / n_fade)
        env[:n_fade] = ramp
        env[n - n_fade:] = ramp[::-1]
    return env


def build_signal() -> np.ndarray:
    """Return a float64 (n, 2) signal; amplitude 1.0 = 0 dBFS."""
    n = int(round(DURATION * SR))
    x = np.zeros((n, CHANNELS), dtype=np.float64)

    # (a) Left channel exponential (log) sweep 100 Hz -> 23.5 kHz.
    s = SWEEP
    i0, i1 = int(round(s["t0"] * SR)), int(round(s["t1"] * SR))
    local = np.arange(i1 - i0, dtype=np.float64) / SR
    T = (i1 - i0) / SR
    r = s["f1"] / s["f0"]
    phase = 2.0 * math.pi * s["f0"] * T / math.log(r) * (np.power(r, local / T) - 1.0)
    env = _fade_envelope(i1 - i0, int(round(s["fade_s"] * SR)))
    x[i0:i1, s["channel"]] += s["amp"] * env * np.sin(phase)

    # (b) Right channel 1 kHz short burst (50 ms).
    b = BURST_1K
    j0, j1 = int(round(b["t0"] * SR)), int(round(b["t1"] * SR))
    x[j0:j1, b["channel"]] += b["amp"] * np.sin(
        2.0 * math.pi * b["freq"] * np.arange(j1 - j0, dtype=np.float64) / SR
    )

    # (c) Anti-phase 440 Hz on both channels: left +0.5, right -0.5.
    a = ANTIPHASE
    k0, k1 = int(round(a["t0"] * SR)), int(round(a["t1"] * SR))
    tone = a["amp"] * np.sin(2.0 * math.pi * a["freq"] * np.arange(k1 - k0, dtype=np.float64) / SR)
    x[k0:k1, 0] += tone
    x[k0:k1, 1] -= tone

    # (d) Single-sample impulse at 1.72 s on both channels.
    idx = int(round(IMPULSE["t"] * SR))
    x[idx, :] += IMPULSE["amp"]

    # (e) Near-full-scale peak segment: 500 Hz, amplitude 0.97.
    p = PEAK_TONE
    m0, m1 = int(round(p["t0"] * SR)), int(round(p["t1"] * SR))
    tone = p["amp"] * np.sin(2.0 * math.pi * p["freq"] * np.arange(m1 - m0, dtype=np.float64) / SR)
    x[m0:m1, 0] += tone
    x[m0:m1, 1] += tone

    return x


def write_wav_pcm16(path: Path, x: np.ndarray, sr: int = SR) -> None:
    """Deterministic standard 44-byte-header PCM16 WAV."""
    pcm = np.clip(np.round(x * 32767.0), -32768, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def _run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise SystemExit("ffmpeg failed:\n" + r.stderr.decode("utf-8", errors="replace"))


def gen_demo_exports(source: Path | None = None) -> dict[str, Path]:
    """Render the 4 simulated exports with ffmpeg."""
    source = source or (AUDIO_DIR / SOURCE_NAME)
    if not source.exists():
        raise SystemExit(f"missing {source}; run python tools/gen_audio.py first")
    ff = exe("ffmpeg")
    out = source.parent
    exports = {
        "true": out / "export_true.flac",
        "fake_resample": out / "export_fake_resample.wav",
        "fake_clip": out / "export_fake_clip.wav",
        "fake_swap": out / "export_fake_swap.wav",
    }

    # true control: PCM -> FLAC, keep 48 kHz / stereo / 16-bit.
    _run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
          "-c:a", "flac", "-sample_fmt", "s16", "-compression_level", "5",
          str(exports["true"])])

    # fake-resample: -ar 44100 (intermediate) then -ar 48000.
    tmp = out / "_tmp_44100.wav"
    _run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
          "-ar", "44100", "-c:a", "pcm_s16le", str(tmp)])
    _run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp),
          "-ar", "48000", "-c:a", "pcm_s16le", str(exports["fake_resample"])])
    try:
        tmp.unlink()
    except OSError:
        pass

    # fake-clip: volume=2.0, PCM16 output.
    _run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
          "-af", "volume=2.0", "-c:a", "pcm_s16le", str(exports["fake_clip"])])

    # fake-swap: swap L and R without changing layout metadata.
    _run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
          "-af", "pan=stereo|c0=c1|c1=c0", "-c:a", "pcm_s16le", str(exports["fake_swap"])])

    return exports


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Generate RenderTruth audio test assets")
    ap.add_argument("--demo-exports", action="store_true",
                    help="also render the 4 simulated exports")
    a = ap.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    x = build_signal()
    peak = float(np.abs(x).max())
    assert peak < 0.999, f"source would clip: {peak}"
    path = AUDIO_DIR / SOURCE_NAME
    write_wav_pcm16(path, x)
    print(f"audio asset -> {path}")
    print(f"  {SR} Hz, {CHANNELS} ch, 16-bit PCM, {DURATION:.1f} s, "
          f"{x.shape[0]} samples, peak {20 * math.log10(peak):.2f} dBFS")
    print(f"  sweep 0-1 s L {SWEEP['f0']:.0f}->{SWEEP['f1']:.0f} Hz; burst R; "
          f"anti-phase; impulse {IMPULSE['t']}s; peak tone {PEAK_TONE['freq']:.0f} Hz x{PEAK_TONE['amp']}")

    if a.demo_exports:
        exports = gen_demo_exports(path)
        for k, p in exports.items():
            print(f"  export {k:14s} -> {p}")


if __name__ == "__main__":
    main()
