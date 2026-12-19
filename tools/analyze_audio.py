#!/usr/bin/env python3
"""RenderTruth audio authenticity analyzer.

Usage:
  python tools/analyze_audio.py EXPORT [--ref REF]

Decodes audio with ffmpeg (native rate, f32le) and reports container/stream
metadata plus decoded-waveform measurements: peak dBFS, RMS dBFS, clipping
ratio, pooled Welch spectrum, 60 dB bandwidth, high-frequency retention above
the 44.1 kHz Nyquist, reference channel correlations (swap/mono/delay) and
optional THD of the 500 Hz peak tone. Prints one JSON object to stdout.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rtcommon import OptionalDependencyError, exe, ffprobe_json

try:
    from gen_audio import PEAK_TONE
except Exception:
    PEAK_TONE = {"t0": 1.80, "t1": 2.50, "freq": 500.0, "amp": 0.97}

# Thresholds (mirrored in specs/05-audio.md)
CLIP_THRESHOLD = 0.999
CLIP_RATIO_DELTA = 0.002
HF_BAND_HZ = (22100.0, 23450.0)
HF_ROLLOFF_DB = -10.0
BANDWIDTH_60DB_REL_DB = -60.0
BANDWIDTH_DROP_HZ = 500.0
CORR_BEST_MIN = 0.8
CORR_SWAP_MARGIN = 0.1
MONO_OUT_CORR = 0.98
MONO_REF_CORR = 0.9
MAX_LAG_S = 0.02

LOSSY_CODECS = {
    "aac", "aac_latm", "mp1", "mp2", "mp3", "mp3float", "opus", "vorbis",
    "libvorbis", "wmav1", "wmav2", "ac3", "eac3", "dts", "cook", "atrac3",
    "atrac3p", "speex", "amr_nb", "amr_wb", "ilbc",
}
LAYOUT_BY_COUNT = {1: "mono", 2: "stereo", 3: "2.1", 4: "quad", 5: "5.0",
                   6: "5.1", 7: "6.1", 8: "7.1"}


def _audio_stream(info: dict) -> dict:
    for s in info.get("streams", []):
        if s.get("codec_type") == "audio":
            return s
    raise RuntimeError("no audio stream found")


def audio_probe(path) -> dict:
    """Container/stream metadata from ffprobe (first audio stream)."""
    info = ffprobe_json(path)
    s = _audio_stream(info)
    fmt = info.get("format", {})
    ch = int(s.get("channels") or 0)
    raw_layout = s.get("channel_layout")
    layout = raw_layout or LAYOUT_BY_COUNT.get(ch)
    bps = int(s.get("bits_per_sample") or 0)
    raw_bps = s.get("bits_per_raw_sample")
    try:
        raw_bps_i = int(raw_bps) if raw_bps is not None else None
    except (TypeError, ValueError):
        raw_bps_i = None
    if bps <= 0 and raw_bps_i:
        bps = raw_bps_i
    stream_br = int(s["bit_rate"]) if s.get("bit_rate") else None
    fmt_br = int(fmt["bit_rate"]) if fmt.get("bit_rate") else None
    codec = s.get("codec_name")
    dur = s.get("duration") or fmt.get("duration") or 0
    return {
        "codec": codec,
        "codec_long_name": s.get("codec_long_name"),
        "sample_fmt": s.get("sample_fmt"),
        "sample_rate": int(s["sample_rate"]) if s.get("sample_rate") else None,
        "channels": ch,
        "channel_layout": layout,
        "channel_layout_raw": raw_layout,
        "bits_per_sample": bps if bps > 0 else None,
        "bits_per_raw_sample": raw_bps_i,
        "bitrate": stream_br if stream_br is not None else fmt_br,
        "stream_bitrate": stream_br,
        "format_bitrate": fmt_br,
        "duration": float(dur or 0),
        "nb_frames": s.get("nb_frames"),
        "format_name": fmt.get("format_name"),
        "format_long_name": fmt.get("format_long_name"),
        "lossy": bool(codec in LOSSY_CODECS),
    }


def decode_audio(path) -> tuple[int, int, np.ndarray]:
    """Decode first audio stream to native-rate float32 PCM; return (sr, ch, x)."""
    info = ffprobe_json(path)
    s = _audio_stream(info)
    sr = int(s.get("sample_rate") or 0)
    ch = int(s.get("channels") or 0)
    cmd = [exe("ffmpeg"), "-v", "error", "-i", str(path), "-map", "0:a:0",
           "-f", "f32le", "-acodec", "pcm_f32le", "-"]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("audio decode failed: "
                           + p.stderr.decode("utf-8", errors="replace"))
    if sr <= 0 or ch <= 0:
        raise RuntimeError("invalid audio stream metadata: sr=%r ch=%r" % (sr, ch))
    x = np.frombuffer(p.stdout, dtype="<f4")
    if x.size % ch != 0:
        raise RuntimeError("decoded sample count %d not divisible by %d" % (x.size, ch))
    x = x.reshape(-1, ch).astype(np.float64) if x.size else np.zeros((0, ch), dtype=np.float64)
    return sr, ch, x


def _dbfs(v: float) -> float:
    return round(20.0 * math.log10(v), 3) if v and v > 0 else -240.0


def _levels(x: np.ndarray) -> dict:
    if x.size == 0:
        return {"peak_linear": 0.0, "peak_dbfs": -240.0,
                "rms_linear": 0.0, "rms_dbfs": -240.0,
                "clip_threshold": CLIP_THRESHOLD,
                "clip_count": 0, "clip_ratio": 0.0, "per_channel": []}
    absx = np.abs(x)
    mask = absx >= CLIP_THRESHOLD
    peak = float(absx.max())
    rms = float(np.sqrt(np.mean(x * x)))
    per = []
    for i in range(x.shape[1]):
        ci = mask[:, i]
        per.append({
            "channel": i,
            "peak_linear": round(float(absx[:, i].max()), 6),
            "peak_dbfs": _dbfs(float(absx[:, i].max())),
            "rms_dbfs": _dbfs(float(np.sqrt(np.mean(x[:, i] ** 2)))),
            "clip_count": int(ci.sum()),
            "clip_ratio": round(float(ci.mean()), 6),
            "dc_offset": round(float(x[:, i].mean()), 6),
        })
    return {
        "peak_linear": round(peak, 6),
        "peak_dbfs": _dbfs(peak),
        "rms_linear": round(rms, 6),
        "rms_dbfs": _dbfs(rms),
        "clip_threshold": CLIP_THRESHOLD,
        "clip_count": int(mask.sum()),
        "clip_ratio": round(float(mask.mean()), 6),
        "per_channel": per,
    }


def _spectral(x: np.ndarray, sr: int, welch) -> dict:
    """Welch PSD pooled over all channels (channel-swap invariant)."""
    if len(x) < 64 or sr <= 0:
        return {"welch_nperseg": None, "hf_band_hz": list(HF_BAND_HZ),
                "hf_band_ratio_db": None, "bandwidth_60db_hz": None,
                "bandwidth_60db_rel_db": BANDWIDTH_60DB_REL_DB}
    nper = min(8192, len(x))
    noverlap = nper // 2
    f = None
    psd = None
    for c in range(x.shape[1]):
        f, p = welch(x[:, c], fs=sr, nperseg=nper, noverlap=noverlap,
                     detrend=False, scaling="density")
        psd = p if psd is None else psd + p
    if psd is None or f is None:
        return {"welch_nperseg": nper, "hf_band_hz": list(HF_BAND_HZ),
                "hf_band_ratio_db": None, "bandwidth_60db_hz": None,
                "bandwidth_60db_rel_db": BANDWIDTH_60DB_REL_DB}
    thr = float(psd.max()) * (10.0 ** (BANDWIDTH_60DB_REL_DB / 10.0))
    idx = np.where(psd > thr)[0]
    bw = float(f[idx[-1]]) if idx.size else None
    e_total = float(psd[f >= 50.0].sum())
    m_hf = (f >= HF_BAND_HZ[0]) & (f <= HF_BAND_HZ[1])
    if m_hf.any():
        e_hf = float(psd[m_hf].sum())
        hf_ratio = 10.0 * math.log10(max(e_hf, 1e-30) / max(e_total, 1e-30))
    else:
        hf_ratio = None
    return {
        "welch_nperseg": nper,
        "hf_band_hz": list(HF_BAND_HZ),
        "hf_band_ratio_db": round(hf_ratio, 3) if hf_ratio is not None else None,
        "bandwidth_60db_hz": round(bw, 1) if bw is not None else None,
        "bandwidth_60db_rel_db": BANDWIDTH_60DB_REL_DB,
    }


def _thd_peak_tone(x: np.ndarray, sr: int, channel: int = 0) -> dict:
    """THD of the 500 Hz peak-tone segment, harmonics 2..5."""
    f0 = float(PEAK_TONE["freq"])
    t0 = float(PEAK_TONE["t0"])
    t1 = float(PEAK_TONE["t1"])
    res = {"fundamental_hz": f0, "segment_s": [t0, t1], "channel": channel,
           "thd_pct": None, "harmonics_2_5_db": None}
    if sr <= 0 or x.shape[1] <= channel or len(x) == 0:
        return res
    a = max(0, int(round(t0 * sr)))
    b = min(len(x), int(round(t1 * sr)))
    if b - a < 128:
        return res
    seg = x[a:b, channel]
    n = len(seg)
    mag = np.abs(np.fft.rfft(seg * np.hanning(n)))
    df = sr / n

    def amp(h: int):
        k = int(round(h * f0 / df))
        if k <= 0 or k >= len(mag):
            return None
        lo = max(0, k - 2)
        hi = min(len(mag), k + 3)
        return float(mag[lo:hi].max())

    a1 = amp(1)
    if not a1 or a1 <= 0:
        return res
    vals = []
    for h in range(2, 6):
        v = amp(h)
        if v is None:
            break
        vals.append(v)
    if not vals:
        return res
    thd = 100.0 * math.sqrt(sum(v * v for v in vals)) / a1
    res["thd_pct"] = round(thd, 3)
    res["harmonics_2_5_db"] = [round(20.0 * math.log10(max(v, 1e-12) / a1), 2)
                               for v in vals]
    return res


def _pearson(a, b) -> float:
    n = min(len(a), len(b))
    if n < 2:
        return 0.0
    a = np.asarray(a[:n], dtype=np.float64)
    b = np.asarray(b[:n], dtype=np.float64)
    a = a - a.mean()
    b = b - b.mean()
    den = math.sqrt(float(np.dot(a, a)) * float(np.dot(b, b)))
    if den <= 0.0:
        return 0.0
    return float(np.dot(a, b) / den)


def _best_lag_corr(a, b, max_lag: int) -> tuple[float, int]:
    """Max normalized cross-correlation within +/- max_lag samples.

    Positive lag means the first signal (a) is delayed relative to b.
    """
    n = min(len(a), len(b))
    if n < 2:
        return 0.0, 0
    a = np.asarray(a[:n], dtype=np.float64)
    b = np.asarray(b[:n], dtype=np.float64)
    a = a - a.mean()
    b = b - b.mean()
    ea = float(np.dot(a, a))
    eb = float(np.dot(b, b))
    if ea <= 0.0 or eb <= 0.0:
        return 0.0, 0
    size = 1
    while size < 2 * n - 1:
        size <<= 1
    cc = np.fft.irfft(np.fft.rfft(a, size) * np.conj(np.fft.rfft(b, size)), size)
    kmax = max(0, min(int(max_lag), n - 1))
    if kmax == 0:
        return float(cc[0]) / math.sqrt(ea * eb), 0
    vals = np.empty(2 * kmax + 1, dtype=np.float64)
    lags = np.empty(2 * kmax + 1, dtype=np.int64)
    vals[:kmax] = cc[size - kmax:].real
    lags[:kmax] = np.arange(-kmax, 0)
    vals[kmax:] = cc[:kmax + 1].real
    lags[kmax:] = np.arange(0, kmax + 1)
    idx = int(np.argmax(np.abs(vals)))
    return float(vals[idx]) / math.sqrt(ea * eb), int(lags[idx])


def _empty_signals() -> dict:
    return {
        "sample_rate_mismatch": False,
        "channel_count_mismatch": False,
        "channel_layout_mismatch": False,
        "bit_depth_lowered": False,
        "resample_hf_rolloff": False,
        "resample_bandwidth_drop": False,
        "clip_increased": False,
        "channel_swap": False,
        "mono_collapse": False,
    }


def analyze_audio(path, ref=None) -> dict:
    """Analyze one audio export; compare against ref when supplied."""
    # Import only for audio; the video experiments do not require SciPy.
    try:
        from scipy.signal import welch
    except ModuleNotFoundError as error:
        if error.name not in ("scipy", "scipy.signal"):
            raise
        raise OptionalDependencyError("audio spectrum analysis requires SciPy; "
                                      "install it with: python -m pip install scipy") from error
    oprobe = audio_probe(path)
    sr, out_ch, x = decode_audio(path)
    levels = _levels(x)
    spectrum = _spectral(x, sr, welch)
    thd = _thd_peak_tone(x, sr, 0)
    if out_ch >= 2 and len(x):
        out_lr = _pearson(x[:, 0], x[:, 1])
        out_lr_best, out_lr_lag = _best_lag_corr(
            x[:, 0], x[:, 1], int(round(MAX_LAG_S * sr)))
    else:
        out_lr = None
        out_lr_best = None
        out_lr_lag = None

    signals = _empty_signals()
    result = {
        "probe": oprobe,
        "sample_rate": sr,
        "channels": out_ch,
        "channel_layout": oprobe.get("channel_layout"),
        "decoded_samples": int(len(x)),
        "decoded_duration": round(len(x) / sr, 6) if sr else None,
        **levels,
        "spectrum": spectrum,
        "out_lr_corr": round(out_lr, 6) if out_lr is not None else None,
        "out_lr_best_corr": round(out_lr_best, 6) if out_lr_best is not None else None,
        "out_lr_best_lag_samples": out_lr_lag,
        "thd_peak_tone": thd,
    }

    if ref is None:
        signals["clip_increased"] = bool(levels["clip_ratio"] > CLIP_RATIO_DELTA)
        result["signals"] = signals
        return result

    rprobe = audio_probe(ref)
    rsr, rch, rx = decode_audio(ref)
    rlevels = _levels(rx)
    rspectrum = _spectral(rx, rsr, welch)
    r_lr = _pearson(rx[:, 0], rx[:, 1]) if rch >= 2 and len(rx) else None

    max_lag = int(round(MAX_LAG_S * (rsr or sr)))
    zero_mat = []
    best_mat = []
    lag_mat = []
    for i in range(min(out_ch, 8)):
        zrow, brow, lrow = [], [], []
        for j in range(min(rch, 8)):
            zrow.append(round(_pearson(x[:, i], rx[:, j]), 6))
            bc, bl = _best_lag_corr(x[:, i], rx[:, j], max_lag)
            brow.append(round(bc, 6))
            lrow.append(int(bl))
        zero_mat.append(zrow)
        best_mat.append(brow)
        lag_mat.append(lrow)

    hf_delta = None
    if (spectrum.get("hf_band_ratio_db") is not None
            and rspectrum.get("hf_band_ratio_db") is not None):
        hf_delta = round(spectrum["hf_band_ratio_db"] - rspectrum["hf_band_ratio_db"], 3)
    bw_drop = None
    if (spectrum.get("bandwidth_60db_hz") is not None
            and rspectrum.get("bandwidth_60db_hz") is not None):
        bw_drop = round(rspectrum["bandwidth_60db_hz"] - spectrum["bandwidth_60db_hz"], 1)
    clip_delta = round(levels["clip_ratio"] - rlevels["clip_ratio"], 6)

    lo = oprobe.get("channel_layout")
    lr = rprobe.get("channel_layout")
    layout_mismatch = bool(lo is not None and lr is not None and lo != lr)
    bits_o = oprobe.get("bits_per_sample")
    bits_r = rprobe.get("bits_per_sample")
    bit_depth_lowered = bool(bits_o is not None and bits_r is not None and bits_o < bits_r)

    signals["sample_rate_mismatch"] = bool(sr != rsr)
    signals["channel_count_mismatch"] = bool(out_ch != rch)
    signals["channel_layout_mismatch"] = layout_mismatch
    signals["bit_depth_lowered"] = bit_depth_lowered
    signals["resample_hf_rolloff"] = bool(hf_delta is not None and hf_delta < HF_ROLLOFF_DB)
    signals["resample_bandwidth_drop"] = bool(bw_drop is not None and bw_drop > BANDWIDTH_DROP_HZ)
    signals["clip_increased"] = bool(clip_delta > CLIP_RATIO_DELTA)
    if out_ch == 2 and rch == 2:
        c00, c01 = best_mat[0][0], best_mat[0][1]
        c10, c11 = best_mat[1][0], best_mat[1][1]
        left_flips = (c01 > CORR_BEST_MIN) and ((c01 - c00) > CORR_SWAP_MARGIN)
        right_flips = (c10 > CORR_BEST_MIN) and ((c10 - c11) > CORR_SWAP_MARGIN)
        signals["channel_swap"] = bool(left_flips and right_flips)
    signals["mono_collapse"] = bool(
        out_ch >= 2 and rch >= 2 and out_lr is not None and r_lr is not None
        and out_lr > MONO_OUT_CORR and r_lr < MONO_REF_CORR)

    result["signals"] = signals
    result["ref"] = {
        "probe": rprobe,
        "peak_dbfs": rlevels["peak_dbfs"],
        "rms_dbfs": rlevels["rms_dbfs"],
        "clip_count": rlevels["clip_count"],
        "clip_ratio": rlevels["clip_ratio"],
        "spectrum": rspectrum,
        "out_lr_corr": round(r_lr, 6) if r_lr is not None else None,
    }
    result["vs_ref"] = {
        "sample_rate_diff": int(sr - rsr),
        "channels_diff": int(out_ch - rch),
        "peak_dbfs_delta": round(levels["peak_dbfs"] - rlevels["peak_dbfs"], 3),
        "rms_dbfs_delta": round(levels["rms_dbfs"] - rlevels["rms_dbfs"], 3),
        "clip_ratio_delta": clip_delta,
        "hf_band_ratio_delta_db": hf_delta,
        "bandwidth_drop_hz": bw_drop,
        "codec_changed": bool(oprobe.get("codec") != rprobe.get("codec")),
        "lossy_out": bool(oprobe.get("lossy")),
        "corr_zero_lag": zero_mat,
        "corr_best": best_mat,
        "best_lag_samples": lag_mat,
    }
    return result


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="RenderTruth audio authenticity analyzer")
    ap.add_argument("file", help="exported audio file")
    ap.add_argument("--ref", default=None,
                    help="reference file (normally assets/audio/source.wav)")
    a = ap.parse_args(argv)
    try:
        result = analyze_audio(a.file, a.ref)
    except OptionalDependencyError as error:
        ap.exit(2, f"analyze_audio.py: {error}\n")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
