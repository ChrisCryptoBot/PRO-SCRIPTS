"""Audio for the workspace: full recording streaming, real waveform peaks, and short clips.

Clips are cut from the pipeline's decoded cache (16 kHz mono, the same time base every stage
used) when present, with direct WAV fallback so newly uploaded recordings can be previewed
before transcription runs.
"""
import io
import os
import re
import wave

import numpy as np

SR = 16000
MAX_CLIP_S = 120


def cache_npy(job):
    return os.path.join(
        os.path.expanduser("~"), ".court-pipeline", "cache", job["job_id"], "audio_16k.npy"
    )


def _apply_gain(x, gain):
    if gain == "x8":
        return np.clip(x * 8.0, -32768.0, 32767.0)
    if gain == "agc":
        if x.size == 0:
            return x
        peak = float(np.max(np.abs(x)))
        rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
        if peak < 1.0:
            return x
        # Boost toward -3 dBFS (~23170) without extreme amplification of pure silence
        target_peak = 23170.0
        max_boost = 16.0 if rms >= 25.0 else 6.0
        factor = min(max_boost, target_peak / peak)
        if factor > 1.05:
            return np.clip(x * factor, -32768.0, 32767.0)
    return np.clip(x, -32768.0, 32767.0)


def _read_wav_mono_16k_like(wav_path, t0=None, t1=None):
    with wave.open(wav_path, "rb") as w:
        ch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        nframes = w.getnframes()
        if sr <= 0 or nframes <= 0:
            return np.zeros(0, dtype="float32"), SR
        if t0 is not None and t1 is not None:
            f0 = max(0, min(nframes, int(t0 * sr)))
            f1 = max(f0 + 1, min(nframes, int(t1 * sr)))
            w.setpos(f0)
            raw = w.readframes(f1 - f0)
        else:
            raw = w.readframes(nframes)
        if sw == 2:
            arr = np.frombuffer(raw, dtype="<i2").astype("float32")
        elif sw == 1:
            arr = ((np.frombuffer(raw, dtype=np.uint8).astype("float32") - 128.0) * 256.0)
        elif sw == 4:
            arr = (np.frombuffer(raw, dtype="<i4").astype("float32") / 65536.0)
        else:
            raise ValueError("unsupported WAV sample width: %d bytes" % sw)
        if ch > 1:
            arr = arr.reshape(-1, ch).mean(axis=1)
        return arr, sr


def clip_wav(job, t0, t1, gain="none"):
    """WAV bytes for [t0, t1] seconds. gain: none | agc | x8."""
    t0 = max(0.0, float(t0))
    t1 = max(t0 + 0.1, float(t1))
    if t1 - t0 > MAX_CLIP_S:
        raise ValueError("clips are limited to %d seconds" % MAX_CLIP_S)

    p = cache_npy(job)
    out_sr = SR
    if os.path.exists(p):
        a = np.load(p, mmap_mode="r")
        x = np.array(a[int(t0 * SR) : int(t1 * SR)]).astype("float32")
    else:
        audio_path = job.get("audio")
        if not audio_path or not os.path.exists(audio_path):
            raise FileNotFoundError("no audio attached or decoded for this job")
        if not audio_path.lower().endswith(".wav"):
            raise FileNotFoundError("audio has not been decoded yet (run transcription first)")
        x, out_sr = _read_wav_mono_16k_like(audio_path, t0, t1)

    x = _apply_gain(x, gain)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(out_sr))
        w.writeframes(x.astype("<i2").tobytes())
    return buf.getvalue()


def duration_s(job):
    p = cache_npy(job)
    if os.path.exists(p):
        return round(len(np.load(p, mmap_mode="r")) / SR, 2)
    audio_path = job.get("audio")
    if audio_path and os.path.exists(audio_path) and audio_path.lower().endswith(".wav"):
        try:
            with wave.open(audio_path, "rb") as w:
                sr = w.getframerate()
                if sr > 0:
                    return round(w.getnframes() / sr, 2)
        except wave.Error:
            return None
    return None


def _downsample_peaks(samples, bins):
    if samples.size == 0 or bins <= 0:
        return []
    bins = max(16, min(400, int(bins)))
    # Uniformly subsample inside large blocks so long 4-hour hearings stay instant
    edges = np.linspace(0, samples.size, bins + 1, dtype=np.int64)
    peaks = []
    for i in range(bins):
        s, e = int(edges[i]), int(edges[i + 1])
        if e <= s:
            peaks.append(0.0)
            continue
        span = e - s
        step = max(1, span // 2000)
        val = float(np.max(np.abs(samples[s:e:step])))
        peaks.append(val)
    max_val = max(peaks) if peaks else 0.0
    if max_val <= 1.0:
        return [0.1 for _ in peaks]
    return [round(min(1.0, max(0.06, v / max_val)), 3) for v in peaks]


def waveform_peaks(job, bins=96):
    """Normalized [0..1] amplitude peaks plus audio duration in seconds."""
    p = cache_npy(job)
    if os.path.exists(p):
        a = np.load(p, mmap_mode="r")
        dur = round(len(a) / SR, 2)
        return {"duration_s": dur, "peaks": _downsample_peaks(a, bins), "source": "cache"}
    audio_path = job.get("audio")
    if audio_path and os.path.exists(audio_path) and audio_path.lower().endswith(".wav"):
        try:
            arr, sr = _read_wav_mono_16k_like(audio_path)
            dur = round(len(arr) / sr, 2) if sr > 0 else None
            return {"duration_s": dur, "peaks": _downsample_peaks(arr, bins), "source": "wav"}
        except Exception:
            pass
    return {"duration_s": duration_s(job), "peaks": [], "source": "none"}


def safe_audio_filename(name):
    base = os.path.basename(name or "hearing.wav").strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    stem, ext = os.path.splitext(cleaned)
    cleaned = (stem[:60].rstrip("._-") + ext) if len(stem) > 60 else cleaned      # Windows 260-character path limit
    return cleaned or "hearing.wav"
