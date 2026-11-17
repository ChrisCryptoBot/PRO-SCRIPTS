"""A failed step shows a plain sentence in the app; the full traceback stays in the step's log file."""
import os

from pro_scripts.stages import Runner, friendly_failure, runs
from pro_scripts.store import JobFiles

AV = ['Traceback (most recent call last):', '  File "common.py", line 34, in audio', '    c = av.open(job["audio"])',
      "av.error.InvalidDataError: [Errno 1094995529] Invalid data found when processing input: 'C:/x/evil.exe'"]


def test_known_failures_become_one_plain_sentence():
    assert "could not be read as audio" in friendly_failure(AV)
    assert "ran out of memory" in friendly_failure(["MemoryError"])
    assert "not installed" in friendly_failure(["ModuleNotFoundError: No module named 'faster_whisper'"])
    assert "could not be found" in friendly_failure(["FileNotFoundError: [Errno 2] No such file or directory"])
    assert "speech model could not be loaded" in friendly_failure(["huggingface_hub.errors.LocalEntryNotFoundError: x"])


def test_an_unknown_failure_is_still_a_sentence_never_a_traceback():
    msg = friendly_failure(["Traceback (most recent call last):", "ZeroDivisionError: division by zero"])
    assert "stopped unexpectedly" in msg and "Traceback" not in msg and "ZeroDivisionError" not in msg


def test_a_failed_run_stores_the_summary_and_points_at_the_full_log(sample_job, tmp_path):
    """Run a step that dies with a Python traceback; the run record must carry the sentence, not the traceback."""
    import sys
    import time
    from types import SimpleNamespace
    bad = tmp_path / "boom.py"
    bad.write_text("raise MemoryError('simulated')\n")
    stub = SimpleNamespace(pipeline_python=sys.executable, crp=str(bad), pipeline_dir=str(tmp_path))
    files = JobFiles(sample_job)
    r = Runner(stub, publish=lambda e: None)
    run_id = r.enqueue(sample_job, "findcall", "Riley Scopist")
    rec = None
    for _ in range(100):
        rec = next((x for x in runs(files) if x["run_id"] == run_id), None)
        if rec and rec.get("status") in ("failed", "done"):
            break
        time.sleep(0.1)
    assert rec["status"] == "failed"
    assert rec["error_tail"] == [rec["error_summary"]] and "ran out of memory" in rec["error_summary"]
    assert "Traceback" not in rec["error_summary"]
    log = open(os.path.join(files.dir, rec["error_log"]), encoding="utf-8").read()
    assert "MemoryError" in log and "Traceback" in log               # everything is in the log
