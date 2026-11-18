"""M-4: a saved edit survives a hard kill.

Saved edits go through the one audit-logged edit path.  The engine writes the part file with a temp file,
fsync and an atomic rename, so a kill at any moment leaves either the old file or the new one, never half.
(Text typed in an editor box and not yet saved is kept by the browser; see web/src/lib/editDrafts.ts.)
"""
import glob
import os
import subprocess
import sys

import pytest

from pro_scripts import audit, jobs, store
from pro_scripts.parts import read_parts
from pro_scripts.store import JobFiles


def _parts_text(files):
    out = {}
    for f in sorted(glob.glob(os.path.join(files.parts_dir(), "part*.txt"))):
        out[os.path.basename(f)] = open(f, encoding="utf-8-sig").read()
    return out


def _a_line(sample_job):
    """An ordinary spoken line of the fictional sample job (the same list the Workspace edits)."""
    lines = read_parts(JobFiles(sample_job).parts_dir())
    return next(x for x in lines if x["code"] not in ("N", "X", "B", "S", "P", "+") and x["text"].strip())


def test_saved_edit_is_on_disk_and_in_the_audit_log_before_the_call_returns(sample_job):
    files = JobFiles(sample_job)
    ln = _a_line(sample_job)
    new_text = ln["text"] + " Thank you."
    jobs.edit_line(sample_job, ln["id"], ln["raw"], "edit", "Riley Scopist", text=new_text)
    # a brand-new reader (what a restarted engine would be) sees it
    assert new_text in [l["text"] for l in read_parts(files.parts_dir())]
    assert any(e.get("action") == "edited" and e.get("reviewer") == "Riley Scopist" for e in audit.entries(files))


def test_a_kill_between_writing_and_renaming_leaves_the_old_file_whole(sample_job, monkeypatch):
    files = JobFiles(sample_job)
    before = _parts_text(files)
    ln = _a_line(sample_job)

    def killed(*a, **k):
        raise KeyboardInterrupt("simulated hard kill after the temp file was written")

    monkeypatch.setattr(store.os, "replace", killed)
    with pytest.raises(KeyboardInterrupt):
        jobs.edit_line(sample_job, ln["id"], ln["raw"], "edit", "Riley Scopist", text=ln["text"] + " lost?")
    monkeypatch.undo()

    assert _parts_text(files) == before                       # never half a file
    leftovers = [f for f in os.listdir(files.parts_dir()) if f.startswith(".tmp_")]
    assert leftovers == []                                    # the temp file is cleaned up
    assert not any(e.get("action") == "edited" for e in audit.entries(files))   # no audit entry for an edit that did not land


def test_a_real_hard_killed_process_never_leaves_a_half_written_part_file(sample_job):
    """Kill a real Python process in the middle of repeated atomic writes; the file is always whole."""
    target = os.path.join(os.path.dirname(sample_job), "atomic_probe.txt")
    code = (
        "import sys, os\n"
        "sys.path.insert(0, %r)\n"
        "from pro_scripts.store import atomic_write_text\n"
        "i = 0\n"
        "while True:\n"
        "    i += 1\n"
        "    atomic_write_text(%r, ('line %%d\\n' %% i) * 2000)\n"
    ) % (os.path.dirname(os.path.dirname(os.path.abspath(__file__))), target)
    p = subprocess.Popen([sys.executable, "-c", code])
    import time
    for _ in range(100):
        if os.path.exists(target):
            break
        time.sleep(0.05)
    time.sleep(0.3)
    p.kill()
    p.wait()
    for _ in range(100):                                      # Windows can hold the file for a moment after a kill
        try:
            text = open(target, encoding="utf-8").read()
            break
        except PermissionError:
            time.sleep(0.05)
    else:
        raise AssertionError("the file stayed locked after the process was killed")
    rows = text.splitlines()
    assert len(rows) == 2000 and len(set(rows)) == 1          # all 2000 lines, all from one write
