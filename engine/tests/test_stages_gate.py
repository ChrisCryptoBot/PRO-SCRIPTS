from pro_scripts import jobs
from pro_scripts.config import load_settings
from pro_scripts.stages import Runner, eta, pid_alive, runs, stage_table
from pro_scripts.store import JobFiles, append_jsonl


def test_interrupted_run_is_closed_out_on_restart(sample_job):
    files = JobFiles(sample_job)
    append_jsonl(files.stages, {"run_id": "j:transcribe:1", "job_id": "j", "stage": "transcribe", "status": "queued",
                                "queued_at": "2026-11-16T01:00:00", "run_by": "x"})
    append_jsonl(files.stages, {"run_id": "j:transcribe:1", "status": "running", "started_at": "2026-11-16T01:00:01",
                                "pid": 999999})
    Runner(load_settings(), publish=lambda e: None).recover_interrupted([sample_job])
    r = runs(files)[0]
    assert r["status"] == "interrupted" and "engine stopped" in r["note"]


def test_pid_alive_is_safe_and_correct():
    import os
    assert pid_alive(os.getpid()) is True
    assert pid_alive(999999) is False


def test_eta_from_transcription_windows():
    # 4-minute windows taking 120 s each, 20 minutes of audio left -> 5 windows -> 600 s
    assert eta({"done": 600, "total": 1800, "unit": "seconds", "window_s": 120, "ts": 0}, {}) == 600


def test_eta_generic():
    assert eta({"done": 10, "total": 40, "unit": "clips", "ts": 100}, {"started_ts": 50}) == 150


def test_gate_blocks_until_every_standard_is_met(sample_job):
    g = jobs.gate(sample_job, settings=load_settings())
    assert not g["ready"]
    by = {r["id"]: r for r in g["rows"]}
    # a record window sitting in job.json is only a proposal: standard 1 needs a person's decision
    assert not by["record"]["ok"] and "confirm the record start" in by["record"]["detail"]
    assert not by["inaudible"]["ok"] and by["inaudible"]["detail"] == "recovery not run"
    assert not by["checks"]["ok"] and by["checks"]["detail"] == "not built"


def test_stage_table_lists_every_stage_in_order(sample_job):
    st = stage_table(JobFiles(sample_job))
    assert [s["stage"] for s in st] == ["transcribe", "findcall", "gaps", "draft", "align", "recover", "speakers", "names", "build"]
    assert all(s["status"] == "not_started" for s in st)


def test_record_gate_passes_only_after_a_person_confirms(sample_job):
    files = JobFiles(sample_job)
    assert jobs.record_decided(files) is False
    jobs.set_record(sample_job, 12.0, 111.0, "Riley Scopist")
    assert jobs.record_decided(files) is True
    by = {r["id"]: r for r in jobs.gate(sample_job, settings=load_settings())["rows"]}
    assert by["record"]["ok"]


def test_transcribe_shortcut_drafts_from_the_proposed_window_but_never_confirms_it(sample_job, monkeypatch):
    import json, os
    from pro_scripts import drafts
    pj = json.load(open(sample_job))
    pj["body_minutes"] = [0, 9999]                          # nothing decided yet
    json.dump(pj, open(sample_job, "w"))
    for f in os.listdir(os.path.join(os.path.dirname(sample_job), "parts")):
        os.remove(os.path.join(os.path.dirname(sample_job), "parts", f))
    segs = [{"t": 5.0, "e": 9.0, "text": "Is the next one ready?"},
            {"t": 12.4, "e": 18.0, "text": "All right. This next matter is Number 99017-B."},
            {"t": 110.2, "e": 111.1, "text": "We are in recess."}]
    monkeypatch.setattr(drafts, "_asr_segments", lambda job, tag="main": segs)
    drafts.make_first_draft(sample_job, "Riley Scopist", window=(0.2, 1.86), auto_record=True)
    body = json.load(open(sample_job))["body_minutes"]
    assert body == [0.2, 1.86]                              # pre-call chatter left out
    text = open(os.path.join(os.path.dirname(sample_job), "parts", "part01.txt"), encoding="utf-8").read()
    assert "Is the next one ready" not in text and "This next matter" in text
    assert jobs.record_decided(JobFiles(sample_job)) is False   # proposed, not decided
    # and without any proposal it drafts the whole recording but is still unconfirmed
    for f in os.listdir(os.path.join(os.path.dirname(sample_job), "parts")):
        os.remove(os.path.join(os.path.dirname(sample_job), "parts", f))
    pj = json.load(open(sample_job)); pj["body_minutes"] = [0, 9999]; json.dump(pj, open(sample_job, "w"))
    drafts.make_first_draft(sample_job, "Riley Scopist", auto_record=True)
    assert jobs.record_decided(JobFiles(sample_job)) is False
