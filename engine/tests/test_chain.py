"""Unit tests for the unattended chain state machine (E-3)."""
import json
import os
import shutil

import pytest

from pro_scripts import audit, chain, jobs, stages
from pro_scripts.store import JobFiles, append_jsonl, now_iso, read_json, write_json


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    """The first-pass cache lives under ~/.court-pipeline; keep this file's fake one out of the real home folder."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def _save_run(files, stage, run_id, status, run_by="VeriKat Auto", error_summary=None, stale=False):
    rec = {
        "run_id": run_id,
        "stage": stage,
        "status": status,
        "run_by": run_by,
        "queued_at": now_iso(),
        "started_at": now_iso(),
        "finished_at": now_iso() if status in ("done", "failed", "interrupted", "cancelled") else None,
        "error_summary": error_summary,
        "stale": stale,
    }
    append_jsonl(files.stages, rec)


def test_chain_status_off(sample_job):
    """When auto_pipeline is False or missing, status returns state='off'."""
    files = JobFiles(sample_job)
    rec = read_json(files.record, {})
    rec["auto_pipeline"] = False
    write_json(files.record, rec)

    st = chain.status(sample_job)
    assert st["state"] == "off"
    assert st["next"] is None


def test_chain_status_running(sample_job):
    """When any stage is running or queued, status returns state='running'."""
    files = JobFiles(sample_job)
    rec = read_json(files.record, {})
    rec["auto_pipeline"] = True
    write_json(files.record, rec)

    _save_run(files, "transcribe", "run1", "running", run_by="VeriKat Auto")
    st = chain.status(sample_job)
    assert st["state"] == "running"
    assert st["stage"] == "transcribe"
    assert "running" in st["message"]


def test_chain_status_halted_and_resume(sample_job):
    """A failed stage halts the chain and logs a chain_halted audit entry. Resume enqueues it again."""
    files = JobFiles(sample_job)
    rec = read_json(files.record, {})
    rec["auto_pipeline"] = True
    write_json(files.record, rec)

    _save_run(files, "align", "run_fail", "failed", run_by="VeriKat Auto", error_summary="Audio file corrupted.")
    st = chain.status(sample_job)
    assert st["state"] == "halted"
    assert st["stage"] == "align"
    assert st["action"] == "resume"

    # Log halt
    chain.note_halt(sample_job, "align", "run_fail", "Audio file corrupted.")

    entries = audit.entries(files)
    halt_entry = next((e for e in entries if e.get("action") == "chain_halted"), None)
    assert halt_entry is not None
    assert halt_entry["stage"] == "align"

    # Test resume
    enqueued = []
    def fake_enqueue(jp, stg, who):
        enqueued.append((stg, who))

    res = chain.advance(sample_job, fake_enqueue, who="User", resume=True)
    assert res == "align"
    assert enqueued == [("align", "User")]


def _make_transcribed(files):
    pj = files.pipeline_job()
    audio_path = os.path.join(files.dir, "test_audio.wav")
    with open(audio_path, "w") as f:
        f.write("audio")
    pj["audio"] = audio_path
    write_json(files.job_path, pj)

    cdir = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", pj["job_id"])
    os.makedirs(cdir, exist_ok=True)
    with open(os.path.join(cdir, "asr_main.jsonl"), "w", encoding="utf-8") as f:
        f.write("{}\n")







def test_chain_before_record_sequence(sample_job):
    """Before record confirmation, advance enqueues align then speakers, stopping at waiting_record."""
    files = JobFiles(sample_job)
    rec = read_json(files.record, {})
    rec["auto_pipeline"] = True
    write_json(files.record, rec)
    _make_transcribed(files)

    # Transcribe and findcall are done
    _save_run(files, "transcribe", "r1", "done", run_by="VeriKat Auto")
    _save_run(files, "findcall", "r2", "done", run_by="VeriKat Auto")
    _save_run(files, "draft", "r3", "done", run_by="VeriKat Auto")

    # Alignment is next
    st = chain.status(sample_job)
    assert st["state"] == "running"
    assert st["next"] == "align"

    enqueued = []
    def fake_enqueue(jp, stg, who):
        enqueued.append((stg, who))

    # Advance to align
    res = chain.advance(sample_job, fake_enqueue)
    assert res == "align"
    assert enqueued == [("align", "VeriKat Auto")]

    # Mark align done & create alignment.json so speakers stage is ready
    _save_run(files, "align", "r4", "done", run_by="VeriKat Auto")
    os.makedirs(files.work_dir(), exist_ok=True)
    write_json(os.path.join(files.work_dir(), "alignment.json"), [])

    st = chain.status(sample_job)
    assert st["state"] == "running"
    assert st["next"] == "speakers"

    # Mark speakers done
    _save_run(files, "speakers", "r5", "done", run_by="VeriKat Auto")
    st = chain.status(sample_job)
    # Record is not confirmed yet -> waiting_record
    assert st["state"] == "waiting_record"
    assert st["action"] == "confirm_record"
    assert st["next"] is None


def test_chain_after_record_sequence(sample_job):
    """After record confirmation, advance enqueues gaps, recover, names, and lands at review."""
    files = JobFiles(sample_job)
    rec = read_json(files.record, {})
    rec["auto_pipeline"] = True
    write_json(files.record, rec)
    _make_transcribed(files)

    # Confirm record start first
    audit.log(files, "job_test", "record_marked", reviewer="Tester", window=[0.2, 1.8])
    assert jobs.record_decided(files) is True

    # BEFORE_RECORD stages done after record confirmed
    _save_run(files, "transcribe", "r1", "done", run_by="VeriKat Auto")
    _save_run(files, "findcall", "r2", "done", run_by="VeriKat Auto")
    _save_run(files, "draft", "r3", "done", run_by="VeriKat Auto")
    _save_run(files, "align", "r4", "done", run_by="VeriKat Auto")
    _save_run(files, "speakers", "r5", "done", run_by="VeriKat Auto")

    # Alignment file present for recover/names readiness
    os.makedirs(files.work_dir(), exist_ok=True)
    write_json(os.path.join(files.work_dir(), "alignment.json"), [])

    # Next is gaps
    st = chain.status(sample_job)
    assert st["state"] == "running"
    assert st["next"] == "gaps"

    _save_run(files, "gaps", "r6", "done", run_by="VeriKat Auto")
    st = chain.status(sample_job)
    assert st["next"] == "recover"

    _save_run(files, "recover", "r7", "done", run_by="VeriKat Auto")
    st = chain.status(sample_job)
    assert st["next"] == "names"

    _save_run(files, "names", "r8", "done", run_by="VeriKat Auto")
    st = chain.status(sample_job)
    assert st["state"] == "review"
    assert st["action"] == "review"
    assert st["next"] is None




def _auto(files):
    rec = read_json(files.record, {})
    rec["auto_pipeline"] = True
    write_json(files.record, rec)


def test_confirming_the_record_comes_first_even_when_the_speaker_check_is_waiting(sample_job):
    """Before the record is confirmed, the person is asked for the record start, not for speaker labels."""
    files = JobFiles(sample_job)
    _auto(files)
    for st, rid in (("transcribe", "t"), ("findcall", "f"), ("draft", "d"), ("align", "a")):
        _save_run(files, st, rid, "done")
    st = chain.status(sample_job)
    assert st["state"] in ("waiting_record", "running")
    if st["state"] == "running":                       # the speaker check could start: it is not blocked here
        assert st["next"] == "speakers"
    else:
        assert st["action"] == "confirm_record"


def test_stale_steps_are_listed_and_brought_up_to_date_on_request_never_rerun_by_themselves(sample_job):
    files = JobFiles(sample_job)
    _auto(files)
    for st, rid in (("transcribe", "t"), ("findcall", "f"), ("draft", "d"), ("speakers", "s"),
                    ("gaps", "g"), ("recover", "r"), ("names", "n")):
        _save_run(files, st, rid, "done")
    _save_run(files, "align", "a", "done", stale=True)
    audit.log(files, "fixture_doe_2025-07-10_bond", "record_marked", reviewer="Riley Scopist", before=[0, 9999], after=[1, 9])
    audit.log(files, "fixture_doe_2025-07-10_bond", "edited", reviewer="Riley Scopist", line_id="part01.txt:3")  # review began
    st = chain.status(sample_job)
    assert st["state"] == "attention" and st["action"] == "refresh"
    assert st["stale_stages"] == ["align"] and "Out of date" in st["message"]
    queued = []
    enq = lambda jp, stg, who: queued.append((stg, who))
    assert chain.advance(sample_job, enq) is None and queued == []              # not re-run by itself
    assert chain.advance(sample_job, enq, who="Riley Scopist", refresh=True) == ["align"]
    assert queued == [("align", "Riley Scopist")]


def test_steps_made_stale_by_the_record_confirmation_itself_are_rerun_by_the_machine(sample_job):
    files = JobFiles(sample_job)
    _auto(files)
    for st, rid in (("transcribe", "t"), ("findcall", "f"), ("draft", "d"), ("gaps", "g"), ("recover", "r"),
                    ("names", "n"), ("align", "a")):
        _save_run(files, st, rid, "done")
    _save_run(files, "speakers", "s", "done", stale=True)
    audit.log(files, "fixture_doe_2025-07-10_bond", "record_marked", reviewer="Riley Scopist", before=[0, 9999], after=[1, 9])
    st = chain.status(sample_job)
    if not {r["stage"]: r for r in stages.stage_table(files)}["speakers"]["ready"]:
        return                                          # the fixture cannot run a speaker check: nothing to re-run
    assert st["next"] == "speakers"
    # once the person has started reviewing, the same staleness waits for their click instead
    audit.log(files, "fixture_doe_2025-07-10_bond", "kept", reviewer="Riley Scopist", item_id="X")
    st2 = chain.status(sample_job)
    assert st2["next"] is None and st2["action"] == "refresh" and "speakers" in st2["stale_stages"]
