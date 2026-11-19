"""Fault-injection test mode (M-5): make a named stage fail on demand, the way it fails for real.

Honored ONLY when the engine's environment has PRO_SCRIPTS_FAULT_MODE=1 (tests and development).  A normal start
never sets it, and with it unset nothing in this file changes what a stage runs.

    PRO_SCRIPTS_FAULT_MODE=1
    PRO_SCRIPTS_FAULTS="transcribe=oom,findcall=malformed_output*1"

Each entry is  <stage>=<kind>  or  <stage>=<kind>*<n>  (fire on the first n attempts only, then run for real).
Kinds (each mimics the real failure's own output, so the engine's real handling is what gets tested):

    corrupt_audio     the decoder cannot read the recording            (stderr like PyAV's InvalidDataError, exit 1)
    killed            the process dies with no traceback              (terminates itself)
    malformed_output  exits 0 after writing garbage to its result file
    missing_output    exits 0 without writing its result file
    timeout           hangs with no output (the stall watchdog must stop it)
    oom               out of memory                                   (MemoryError, exit 1)
    disk_full         full disk part-way through writing its result  (half-written file, Errno 28, exit 1)
    file_locked       a file held by another program (OneDrive)       (PermissionError WinError 32, exit 1)

The fault runs as its own small process (`faults.py <kind> <result file or ->`) in place of the stage command,
started by the same runner code path as a real stage.
"""
import os
import signal
import sys
import threading
import time

KINDS = ("corrupt_audio", "killed", "malformed_output", "missing_output", "timeout", "oom", "disk_full",
         "file_locked")
_fired = {}
_lock = threading.Lock()


def enabled():
    return os.environ.get("PRO_SCRIPTS_FAULT_MODE") == "1"


def parse(spec):
    """'a=oom,b=killed*1' -> {'a': ('oom', None), 'b': ('killed', 1)}.  Unknown kinds are an error (a typo in a
    test must not silently test nothing)."""
    out = {}
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        stage, _, kind = part.partition("=")
        n = None
        if "*" in kind:
            kind, _, cnt = kind.partition("*")
            n = int(cnt)
        kind = kind.strip()
        if kind not in KINDS:
            raise ValueError("unknown fault kind %r (use one of %s)" % (kind, ", ".join(KINDS)))
        out[stage.strip()] = (kind, n)
    return out


def take(stage):
    """The fault to inject for this attempt of `stage`, or None.  Counts attempts for `*n` faults."""
    if not enabled():
        return None
    spec = parse(os.environ.get("PRO_SCRIPTS_FAULTS"))
    if stage not in spec:
        return None
    kind, n = spec[stage]
    with _lock:
        used = _fired.get(stage, 0)
        if n is not None and used >= n:
            return None
        _fired[stage] = used + 1
    return kind


def reset():
    with _lock:
        _fired.clear()


def command(python, kind, result_path):
    return [python, os.path.abspath(__file__), kind, result_path or "-"]


# --------------------------------------------------------------------------- the stand-in process
def _main(kind, result):
    err = sys.stderr.write
    if kind == "corrupt_audio":
        err("Traceback (most recent call last):\n  File \"asr.py\", line 12, in audio\n"
            "av.error.InvalidDataError: [Errno 1094995529] Invalid data found when processing input: 'hearing.wav'\n")
        sys.exit(1)
    if kind == "oom":
        err("Traceback (most recent call last):\nMemoryError\n")
        sys.exit(1)
    if kind == "file_locked":
        err("PermissionError: [WinError 32] The process cannot access the file because it is being used by another "
            "process: 'part01.txt'\n")
        sys.exit(1)
    if kind == "disk_full":
        if result != "-":
            os.makedirs(os.path.dirname(result), exist_ok=True)
            if result.endswith(".jsonl"):                     # the first-pass file is appended to, line by line
                with open(result, "a", encoding="utf-8") as f:
                    f.write('{"t": 1.0, "e": 2.0, "c": 0, "step": 240, "text": "This next mat')
            else:
                with open(result, "w", encoding="utf-8") as f:
                    f.write('{"candidates": [{"kind": "start", "time": 12.')      # cut off mid-write
        err("OSError: [Errno 28] No space left on device\n")
        sys.exit(1)
    if kind == "malformed_output":
        if result != "-":
            os.makedirs(os.path.dirname(result), exist_ok=True)
            with open(result, "w", encoding="utf-8") as f:
                f.write("<<not json>>")
        print("DONE")
        sys.exit(0)
    if kind == "missing_output":
        print("DONE")
        sys.exit(0)
    if kind == "killed":
        sys.stdout.flush()
        if os.name == "nt":
            os.kill(os.getpid(), signal.SIGTERM)          # TerminateProcess: no traceback, like Task Manager
        else:
            os.kill(os.getpid(), signal.SIGKILL)
        time.sleep(5)
        sys.exit(1)
    if kind == "timeout":
        while True:
            time.sleep(1)
    err("unknown fault %s\n" % kind)
    sys.exit(2)


if __name__ == "__main__":
    _main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "-")
