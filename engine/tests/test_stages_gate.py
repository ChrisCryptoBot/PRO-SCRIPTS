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
    g = jobs.gate(sample_job)
    assert not g["ready"]
    by = {r["id"]: r for r in g["rows"]}
    assert by["record"]["ok"]                     # fixture job.json has body_minutes set
    assert not by["inaudible"]["ok"] and by["inaudible"]["detail"] == "recovery not run"
    assert not by["checks"]["ok"] and by["checks"]["detail"] == "not built"


def test_stage_table_lists_every_stage_in_order(sample_job):
    st = stage_table(JobFiles(sample_job))
    assert [s["stage"] for s in st] == ["transcribe", "findcall", "gaps", "align", "recover", "speakers", "build"]
    assert all(s["status"] == "not_started" for s in st)
