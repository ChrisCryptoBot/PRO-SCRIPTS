"""Audio for the workspace: the full recording (with seeking) and short clips.

Clips are cut from the pipeline's decoded cache (16 kHz mono, the same time base every stage
used), so "play this clip" is exactly the audio the decoders heard.
"""
import io
import os
import wave

SR = 16000
MAX_CLIP_S = 120


def cache_npy(job):
    return os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", job["job_id"], "audio_16k.npy")


def clip_wav(job, t0, t1, gain="none"):
    """WAV bytes for [t0, t1] seconds.  gain: none | x8 (the recovery pass that finds quiet speech)."""
    import numpy as np
    p = cache_npy(job)
    if not os.path.exists(p):
        raise FileNotFoundError("audio has not been decoded yet (run transcription first)")
    t0 = max(0.0, float(t0))
    t1 = max(t0 + 0.1, float(t1))
    if t1 - t0 > MAX_CLIP_S:
        raise ValueError("clips are limited to %d seconds" % MAX_CLIP_S)
    a = np.load(p, mmap_mode="r")
    x = np.array(a[int(t0 * SR):int(t1 * SR)]).astype("float32")
    if gain == "x8":
        x = np.clip(x * 8, -32768, 32767)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(x.astype("<i2").tobytes())
    return buf.getvalue()


def duration_s(job):
    import numpy as np
    p = cache_npy(job)
    if os.path.exists(p):
        return len(np.load(p, mmap_mode="r")) / SR
    return None
