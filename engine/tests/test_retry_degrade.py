"""M-3: retry-then-degrade, proved with a FAKE pipeline script (fictional job, no real audio, no real models).

The fake crp.py fails on demand the way the real one does: a MemoryError on the big model, a LibreOffice
timeout on the PDF step.  Every test asserts what the person sees (one plain line), what the audit log says,
and that a run that never worked is never marked done.
"""
import dataclasses
import json
import os
import sys
import time

import pytest

from pro_scripts import audit, stages
from pro_scripts.config import load_settings
from pro_scripts.store import JobFiles

FAKE_CRP = r'''
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(argv) + "\n")
mode = os.environ.get("FAKE_MODE", "ok")
n = sum(1 for _ in open(os.environ["FAKE_LOG"]))
stage = argv[1]
if mode == "oom_big" and "--model" in argv and argv[argv.index("--model") + 1] == "medium.en":
    sys.stderr.write("Traceback (most recent call last):\nMemoryError\n"); sys.exit(1)
if mode == "oom_always":
    sys.stderr.write("MemoryError\n"); sys.exit(1)
if mode == "crash_other":
    sys.stderr.write("ValueError: something else\n"); sys.exit(1)
if mode == "pdf_always" and "--no-pdf" not in argv:
    sys.stderr.write("subprocess.TimeoutExpired: Command soffice --headless timed out after 600 seconds\n"); sys.exit(1)
if mode == "pdf_once" and n == 1:
    sys.stderr.write("subprocess.TimeoutExpired: soffice timed out\n"); sys.exit(1)
if mode == "build_checks_fail":
    sys.stderr.write("CHECK: paragraph count 7 is not a multiple of 25\n"); sys.exit(1)
if stage == "transcribe":          # a real pass always leaves the recognizer output (the engine checks it, M-5)
    jid = json.load(open(argv[0], encoding="utf-8-sig"))["job_id"]
    d = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", jid)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "asr_main.jsonl"), "a").close()
if stage == "build":               # a real build always leaves the Word file and work/checks.json naming it (M-5)
    jd = os.path.dirname(os.path.abspath(argv[0]))
    docx = os.environ.get("CRP_OUT_DOCX") or os.path.join(jd, "out", "fake.docx")
    os.makedirs(os.path.dirname(docx), exist_ok=True)
    open(docx, "wb").write(b"PK fake docx")
    os.makedirs(os.path.join(jd, "work"), exist_ok=True)
    json.dump({"docx": docx, "total_pages": 7, "pdf": None, "blocking": 0, "items": []},
              open(os.path.join(jd, "work", "checks.json"), "w"))
print("DONE", stage)
'''


@pytest.fixture
def rig(tmp_path, monkeypatch, sample_job):
    root = tmp_path / "root"
    pipe = root / "AI INGESTION SOFTWARE" / "pipeline"
    pipe.mkdir(parents=True)
    (pipe / "crp.py").write_text(FAKE_CRP, encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # the ASR cache lives under ~/.court-pipeline
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(stages, "POLL_S", 0.02)
    s = dataclasses.replace(load_settings(), court_reporting_root=str(root), pipeline_python=sys.executable,
                            allow_gate_overrides=False)
    log = tmp_path / "calls.jsonl"
    log.write_text("")
    events = []
    runner = stages.Runner(s, publish=events.append)

    def run(stage, args, mode):
        rid = runner.enqueue(sample_job, stage, "Riley Scopist", args, env={"FAKE_MODE": mode, "FAKE_LOG": str(log)})
        files = JobFiles(sample_job)
        for _ in range(400):
            r = next(x for x in stages.runs(files) if x["run_id"] == rid)
            if r.get("status") in ("done", "failed", "cancelled"):
                return r
            time.sleep(0.05)
        raise AssertionError("run did not finish: %r" % r)

    def calls():
        return [json.loads(x) for x in log.read_text().splitlines() if x.strip()]

    return type("Rig", (), {"run": staticmethod(run), "calls": staticmethod(calls), "job": sample_job,
                            "events": events, "tmp": tmp_path})


def _models(calls):
    return [c[c.index("--model") + 1] for c in calls if "--model" in c]


# --------------------------------------------------------------------------- transcribe
def test_memory_failure_is_retried_once_with_a_smaller_model(rig):
    r = rig.run("transcribe", ["--model", "medium.en"], "oom_big")
    assert r["status"] == "done"
    assert _models(rig.calls()) == ["medium.en", "small.en"]
    assert r["retried"] is True and r["attempts"] == 2
    assert r["retry"]["model_from"] == "medium.en" and r["retry"]["model_to"] == "small.en"
    assert r["retry"]["reason"] == "out_of_memory"
    assert "ran out of memory" in r["attention"] and "small.en instead of medium.en" in r["attention"]
    assert "\n" not in r["attention"]
    acts = [e for e in audit.entries(JobFiles(rig.job)) if e["action"] == "stage_retry"]
    assert len(acts) == 1 and "small.en" in acts[0]["note"]
    assert any(e.get("type") == "stage_retry" for e in rig.events)


def test_retry_that_also_fails_stops_with_one_plain_sentence_and_is_never_done(rig):
    r = rig.run("transcribe", ["--model", "medium.en"], "oom_always")
    assert r["status"] == "failed"
    assert len(rig.calls()) == 2                              # exactly one retry, not a loop
    assert "ran out of memory" in r["error_summary"] and "tried again" in r["error_summary"]
    assert "Traceback" not in r["error_summary"] and "\n" not in r["error_summary"]
    assert r["attention"].endswith("It failed again.")
    # the gate/stage table must not read this stage as done
    row = next(x for x in stages.stage_table(JobFiles(rig.job)) if x["stage"] == "transcribe")
    assert row["status"] == "failed"


def test_other_failures_are_not_retried(rig):
    r = rig.run("transcribe", ["--model", "medium.en"], "crash_other")
    assert r["status"] == "failed" and len(rig.calls()) == 1
    assert not r.get("retried")


def test_nothing_smaller_than_the_smallest_model_means_no_retry(rig):
    r = rig.run("transcribe", ["--model", "base.en"], "oom_always")
    assert r["status"] == "failed" and len(rig.calls()) == 1


def test_smaller_model_ladder():
    assert stages.smaller_model("large-v3") == "medium.en"
    assert stages.smaller_model("medium.en") == "small.en"
    assert stages.smaller_model("small.en") == "base.en"
    assert stages.smaller_model("base.en") is None
    assert stages.smaller_model("tiny") is None
    assert stages.smaller_model("some-custom-model") == "small.en"


def test_unfinished_window_is_trimmed_before_the_retry(rig):
    job_id = JobFiles(rig.job).pipeline_job()["job_id"]
    cache = stages._asr_cache(job_id)
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    lines = [{"t": 1.0, "c": 0.0, "text": "first window"}, {"t": 2.0, "c": 0.0, "text": "first window b"},
             {"t": 250.0, "c": 4.0, "text": "half of the window the crash interrupted"}]
    open(cache, "w", encoding="utf-8").write("".join(json.dumps(x) + "\n" for x in lines) + '{"t": 3, "c"')
    open(cache + ".done", "w").write("240")                   # the checkpoint: window 0-4 min is complete
    r = rig.run("transcribe", ["--model", "medium.en"], "oom_big")
    assert r["status"] == "done" and r["retry"]["resumed_at_min"] == 4.0
    kept = [json.loads(x)["text"] for x in open(cache, encoding="utf-8").read().splitlines()]
    assert kept == ["first window", "first window b"]         # no duplicate of the interrupted window
    assert "keeping the first 4.0 minutes" in r["attention"]


# --------------------------------------------------------------------------- build / PDF
def test_pdf_failure_is_retried_once_then_degrades_to_word_only(rig):
    r = rig.run("build", [], "pdf_always")
    assert r["status"] == "done"                              # the Word file was built
    assert [("--no-pdf" in c) for c in rig.calls()] == [False, False, True]
    assert r["degraded"]["what"] == "pdf"
    assert "only the Word file" in r["attention"] and "do not send one" in r["attention"]
    assert any(e["action"] == "stage_retry" for e in audit.entries(JobFiles(rig.job)))


def test_pdf_failure_that_recovers_on_retry_is_not_degraded(rig):
    r = rig.run("build", [], "pdf_once")
    assert r["status"] == "done" and r["retried"] is True and not r.get("degraded")
    assert len(rig.calls()) == 2


def test_build_failure_that_is_not_the_pdf_is_not_retried(rig):
    r = rig.run("build", [], "build_checks_fail")
    assert r["status"] == "failed" and len(rig.calls()) == 1 and not r.get("retried")


def test_a_build_the_person_asked_to_make_without_pdf_is_not_a_degrade(rig):
    r = rig.run("build", ["--no-pdf"], "ok")
    assert r["status"] == "done" and not r.get("degraded") and not r.get("attention")


# --------------------------------------------------------------------------- the degraded build travels with the version
def test_word_only_build_is_flagged_on_the_version_the_gate_and_the_delivery_record(sample_job, tmp_path):
    from test_gate_four_states import _setup_cleared_job
    from pro_scripts import jobs
    from pro_scripts.store import append_jsonl, write_json

    files, settings = _setup_cleared_job(sample_job, tmp_path)
    vdir = os.path.join(files.deliverables, "v1")
    docx_path = os.path.join(vdir, "transcript.docx")
    # what a build leaves behind: checks.json even lists a PDF from an earlier try
    write_json(os.path.join(files.work_dir(), "checks.json"), {
        "docx": docx_path, "blocking": 0, "items": [], "pdf": {"path": os.path.join(vdir, "old.pdf"), "pages_ok": True}})
    note = "The PDF could not be made, so only the Word file (.docx) was produced. No PDF exists for this version; do not send one."
    append_jsonl(files.stages, {"run_id": "x:build:1", "job_id": "x", "stage": "build", "status": "done",
                                "finished_at": "2026-11-17T03:00:00", "degraded": {"what": "pdf", "note": note}})
    m = jobs.finalize_build(sample_job, 1, vdir, "Riley Scopist")
    assert m["degraded"]["what"] == "pdf"
    assert m["pdf"] is None and m["pdf_pages_ok"] is None          # the PDF is never marked as produced

    row = next(r for r in jobs.gate(sample_job, settings=settings)["rows"] if r["id"] == "checks")
    assert row["state"] == "passed" and "Word file only" in row["detail"]

    res = jobs.deliver(settings, sample_job, 1, "Riley Scopist")
    assert res["files"] == ["transcript.docx"] and res["warnings"] == [note]
    delivered = jobs.versions(files)[-1]["delivered"][0]
    assert delivered["warnings"] == [note]
    deliv = next(e for e in audit.entries(files) if e.get("action") == "delivered")
    assert deliv["after"]["warnings"] == [note]
