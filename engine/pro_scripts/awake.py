"""Keep the PC from going to sleep while a stage runs (M-6).

A laptop that slips into standby mid-run stops the recognizer for hours (seen 2026-11-19: Modern Standby six minutes
into a benchmark run).  While a run is active, the thread doing it tells Windows the system is required
(SetThreadExecutionState with ES_CONTINUOUS | ES_SYSTEM_REQUIRED); the request is always withdrawn afterwards, even
when the run fails.  The display may still turn off; a closed lid or choosing Sleep still sleeps.  On other systems
this does nothing.

The request belongs to the calling thread (Windows rule), so it is made by the thread that runs the stage.
"""
import contextlib
import os

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def _set(flags):
    """The one call into Windows (replaced in tests).  Returns the previous state, or None when unavailable."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        return ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        return None


@contextlib.contextmanager
def keep_awake():
    _set(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    try:
        yield
    finally:
        _set(ES_CONTINUOUS)                       # back to normal: Windows may sleep again
