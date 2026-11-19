"""Which processor the speech recognizer runs on (E-4).

The recognizer (faster-whisper on CTranslate2) can use an NVIDIA graphics card through CUDA, and nothing else: it has
no DirectML (Windows, Intel/AMD graphics) or Apple MPS support.  So "auto" means: use CUDA when the pipeline's Python
can see a CUDA device, otherwise the processor with int8, which is what every run used before E-4.

The engine passes the choice to every pipeline step as CRP_DEVICE / CRP_COMPUTE_TYPE / CRP_CPU_THREADS (the pipeline
reads them in common.model_options(); with none set it behaves exactly as before).  If the card cannot take a model,
the pipeline falls back to the processor by itself and says so in the step's log.

Settings (workspace.json):  compute_device  "auto" (default) | "cpu" | "cuda"
                            cpu_threads     processor threads for the recognizer (default 4, as before)
Environment overrides (tests, the gold harness):  PRO_SCRIPTS_COMPUTE_DEVICE, PRO_SCRIPTS_CPU_THREADS.
"""
import os
import subprocess
import threading

_PROBE = ("import ctranslate2\n"
          "n = ctranslate2.get_cuda_device_count()\n"
          "types = sorted(ctranslate2.get_supported_compute_types('cuda')) if n else []\n"
          "print(n)\n"
          "print(','.join(types))\n")
_cache = {}
_lock = threading.Lock()
CPU_NOTE = ("No graphics card the recognizer can use was found (it needs an NVIDIA card with CUDA), so speech "
            "recognition runs on the processor.")


def probe(pipeline_python, timeout=120):
    """-> {"cuda_devices": n, "cuda_types": [...], "error": None | short reason}.  Cached per interpreter path."""
    with _lock:
        if pipeline_python in _cache:
            return _cache[pipeline_python]
    res = {"cuda_devices": 0, "cuda_types": [], "error": None}
    try:
        r = subprocess.run([pipeline_python, "-c", _PROBE], capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = (r.stdout or "").strip().splitlines()
        if r.returncode != 0 or not lines:
            res["error"] = "the recognizer could not be asked about graphics cards"
        else:
            res["cuda_devices"] = int(lines[0].strip() or 0)
            res["cuda_types"] = [t for t in (lines[1] if len(lines) > 1 else "").split(",") if t]
    except (OSError, subprocess.SubprocessError, ValueError):
        res["error"] = "the recognizer could not be asked about graphics cards"
    with _lock:
        _cache[pipeline_python] = res
    return res


def reset():
    with _lock:
        _cache.clear()


def choose(pipeline_python, preference="auto", cpu_threads=None):
    """-> {"device", "compute_type", "cpu_threads", "note", "probe"}.  Never raises: anything unclear is the CPU."""
    pref = (os.environ.get("PRO_SCRIPTS_COMPUTE_DEVICE") or preference or "auto").strip().lower()
    try:
        threads = int(os.environ.get("PRO_SCRIPTS_CPU_THREADS") or cpu_threads or 4)
    except ValueError:
        threads = 4
    threads = max(1, min(threads, os.cpu_count() or threads))
    cpu = {"device": "cpu", "compute_type": "int8", "cpu_threads": threads}
    if pref == "cpu":
        return dict(cpu, note="Speech recognition runs on the processor (set in Settings).", probe=None)
    p = probe(pipeline_python)
    if p["cuda_devices"] > 0:
        types = p["cuda_types"]
        ct = next((t for t in ("float16", "int8_float16", "int8") if t in types), "float16")
        return {"device": "cuda", "compute_type": ct, "cpu_threads": threads, "probe": p,
                "note": "Speech recognition runs on the graphics card (CUDA, %s)." % ct}
    return dict(cpu, note=CPU_NOTE, probe=p)


def env_for(choice):
    return {"CRP_DEVICE": choice["device"], "CRP_COMPUTE_TYPE": choice["compute_type"],
            "CRP_CPU_THREADS": str(choice["cpu_threads"])}
