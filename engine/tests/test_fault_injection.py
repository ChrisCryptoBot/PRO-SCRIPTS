"""M-5: fault injection through the real engine (app hooks, runner, chain, gate) on a fictional job.

The pipeline is a FAKE crp.py that behaves like the real one when nothing goes wrong (it writes the same result files,
from a fictional 30-second hearing).  Faults come from the engine's test mode (pro_scripts/faults.py,
PRO_SCRIPTS_FAULT_MODE=1), which swaps the named stage's command for a stand-in that fails the way the real failure
does.  Every fault test asserts the three things section 9 asks for:

  1. the person sees a plain message (one line, no traceback, no exception names, no file paths);
  2. the delivery gate stays blocked;
  3. nothing downstream ran on bad data (no later stage started, no half-written result is left looking finished).
"""
import importlib
import json
import os
import re
import sys
import time
import wave

import pytest

from pro_scripts import faults, stages
from pro_scripts.store import JobFiles, read_json, write_json

WHO = "Riley Scopist"
JOB_ID = "fault_stone_2026-01-05_motion"

# The fictional hearing the fake recognizer "hears": chatter, the case call, one turn, the recess.
SEGMENTS = [
    (1.0, "Give me one second."),
    (5.0, "This next matter is Number 99017-B, State of Texas versus Avery Stone."),
    (12.0, "Good morning, Your Honor. Marisol Reyes for the State."),
    (19.0, "We are in recess."),
]

FAKE_CRP = r'''
import hashlib, glob, json, os, re, sys
job_path, stage = sys.argv[1], sys.argv[2]
job = json.load(open(job_path, encoding="utf-8-sig"))
jd = os.path.dirname(os.path.abspath(job_path))
review, work, parts = (os.path.join(jd, d) for d in ("review", "work", "parts"))
for d in (review, work):
    os.makedirs(d, exist_ok=True)
segs = json.loads(os.environ["FAKE_SEGMENTS"])

def wj(path, obj):
    tmp = path + ".tmp"
    json.dump(obj, open(tmp, "w", encoding="utf-8"))
    os.replace(tmp, path)

def lines():
    out = []
    for p in sorted(glob.glob(os.path.join(parts, "part*.txt"))):
        for n, raw in enumerate(open(p, encoding="utf-8-sig").read().split("\n"), 1):
            m = re.match(r"^([A-Za-z0-9+]+):\s?(.*)$", raw)
            if m and not raw.startswith("//"):
                out.append((os.path.basename(p) + ":%d" % n, m.group(1), m.group(2)))
    return out

def phash():
    h = hashlib.sha256()
    for p in sorted(glob.glob(os.path.join(parts, "part*.txt"))):
        h.update(os.path.basename(p).encode()); h.update(b"\0"); h.update(open(p, "rb").read()); h.update(b"\0")
    return h.hexdigest()

if stage == "transcribe":
    d = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", job["job_id"])
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "asr_main.jsonl"), "w", encoding="utf-8") as f:
        for t, text in segs:
            ws = text.split()
            words = [[round(t + 0.4 * i, 2), round(t + 0.4 * i + 0.35, 2), w] for i, w in enumerate(ws)]
            f.write(json.dumps({"t": t, "e": round(t + 0.4 * len(ws), 2), "c": 0, "step": 240, "text": text,
                                "words": words}) + "\n")
    open(os.path.join(d, "asr_main.jsonl.done"), "w").write("240")
elif stage == "findcall":
    c = []
    for t, text in segs:
        e = round(t + 0.4 * len(text.split()), 2)
        if "next matter" in text:
            c.append({"kind": "start", "time": t, "end_time": e, "text": text, "cause_match": True, "name_match": True, "score": 6})
        if "recess" in text:
            c.append({"kind": "end", "time": t, "end_time": e, "text": text, "cause_match": False, "name_match": False, "score": 1})
    wj(os.path.join(review, "findcall.json"), {"candidates": c})
elif stage == "gaps":
    wj(os.path.join(review, "gaps_out.json"), {"min_gap": 5.0, "body": job["body_minutes"], "gaps": []})
elif stage == "recover":
    wj(os.path.join(review, "recover_out.json"), {"clips": []})
elif stage == "align":
    L = lines()
    wj(os.path.join(work, "alignment.json"),
       [{"id": i, "speaker": code, "text": text, "start": 5.0 + k, "end": 5.9 + k, "conf": "ok", "matched": 1.0}
        for k, (i, code, text) in enumerate(L)])
    wj(os.path.join(work, "alignment.meta.json"), {"parts_sha256": phash(), "tag": "main", "lines": len(L), "ok": len(L)})
elif stage == "speakers":
    wj(os.path.join(review, "speaker_audit.json"), {"no_prints": True, "prints": {}, "items": [],
                                                     "thresholds": {}, "self_test": {"ok": 0, "total": 0}})
print("DONE", stage, flush=True)
'''


def _silent_wav(path, seconds=30):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000 * seconds)


@pytest.fixture
def eng(tmp_path, monkeypatch):
    root = tmp_path / "root"
    pipe = root / "AI INGESTION SOFTWARE" / "pipeline"
    pipe.mkdir(parents=True)
    (pipe / "crp.py").write_text(FAKE_CRP, encoding="utf-8")
    from pro_scripts.config import load_settings
    real = load_settings()
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps({"court_reporting_root": real.court_reporting_root, "pipeline_python": sys.executable,
                              "jobs_root": str(tmp_path / "jobs"), "data_root": str(tmp_path / "ws"),
                              "delivery_dir": str(tmp_path / "out"), "index_db": str(tmp_path / "index.sqlite")}))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FAKE_SEGMENTS", json.dumps(SEGMENTS))
    monkeypatch.setenv("PRO_SCRIPTS_FAULT_MODE", "1")
    monkeypatch.setenv("PRO_SCRIPTS_FAULTS", "")
    monkeypatch.setattr(stages, "POLL_S", 0.02)
    monkeypatch.setattr(stages, "LOCK_RETRY_S", 0.05)
    faults.reset()
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    # the builder lives in the real court-reporting folder; the pipeline is the fake one
    import dataclasses
    fake = dataclasses.replace(appmod.S, court_reporting_root=str(root), pipeline_python=sys.executable)
    appmod.RUNNER.s = fake

    jd = tmp_path / "jobs" / "Stone" / "2026-01-05_MOTION"
    (jd / "parts").mkdir(parents=True)
    (jd / "audio").mkdir()
    wav = jd / "audio" / "hearing.wav"
    _silent_wav(str(wav))
    job = {"job_id": JOB_ID, "case": "State v. Avery Stone, Cause No. 99017-B", "audio": str(wav), "asr_prompt": "",
           "body_minutes": [0, 9999], "out_docx": str(jd / "out" / "STONE.docx"),
           "allow_placeholders": ["[________]", "[____]"], "labels": {"M": "MS. REYES:"},
           "speakers": {"names": {"C": "Judge", "M": "Reyes"}, "label_for": {}, "refs": {}},
           "front": {}, "cert": {}}
    write_json(str(jd / "job.json"), job)

    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        jid = c.post("/api/jobs/import", json={"who": WHO, "job_path": str(jd / "job.json")}).json()["job_id"]
        assert c.patch("/api/jobs/%s" % jid, json={"who": WHO, "patch": {"auto_pipeline": True}}).status_code == 200
        yield type("Eng", (), {"c": c, "jid": jid, "files": JobFiles(str(jd / "job.json")), "dir": jd,
                               "app": appmod})


def _faults(monkeypatch, spec):
    monkeypatch.setenv("PRO_SCRIPTS_FAULTS", spec)
    faults.reset()


def settle(e, timeout=30):
    """Wait until the chain has stopped moving: no run queued or running, nothing due, and nothing changing (the first
    draft is made inside the engine right after the record search, so the run list alone is not enough)."""
    t0, calm, last = time.time(), 0, None
    while time.time() - t0 < timeout:
        runs = e.c.get("/api/jobs/%s/stages" % e.jid).json()["runs"]
        st = e.c.get("/api/jobs/%s/chain" % e.jid).json()
        sig = (json.dumps(runs, sort_keys=True), json.dumps(st, sort_keys=True))
        if not any(r.get("status") in ("queued", "running") for r in runs) and st["state"] != "running" and sig == last:
            calm += 1
            if calm >= 8:
                return st
        else:
            calm = 0
        last = sig
        time.sleep(0.05)
    raise AssertionError("the chain did not settle: %r" % st)


def start(e):
    r = e.c.post("/api/jobs/%s/stages/transcribe" % e.jid, json={"who": WHO, "args": []})
    assert r.status_code == 200, r.text
    return settle(e)


def confirm_record(e):
    items = e.c.get("/api/jobs/%s/items" % e.jid).json()["items"]
    rec = next(i for i in items if i["kind"] == "record")
    r = e.c.post("/api/jobs/%s/items/%s/decide" % (e.jid, rec["id"]), json={"who": WHO, "action": "accept"})
    assert r.status_code == 200, r.text
    return settle(e)


def stages_run(e):
    return [r["stage"] for r in stages.runs(e.files) if r.get("status")]


def latest(e, stage):
    return next(r for r in reversed(stages.runs(e.files)) if r["stage"] == stage)


_TECH = re.compile(r"Traceback|\b\w+(Error|Exception)\b|File \"|\[Errno|WinError|[A-Za-z]:\\|/[a-z_]+\.py|0x[0-9a-f]+")


def assert_plain(msg):
    assert msg and "\n" not in msg, msg
    assert not _TECH.search(msg), "technical detail shown to the person: %r" % msg
    assert len(msg) < 300 and msg.rstrip().endswith("."), msg


def assert_blocked(e):
    g = e.c.get("/api/jobs/%s/gate" % e.jid).json()
    assert g["ready"] is False
    d = e.c.post("/api/jobs/%s/deliver" % e.jid, json={"who": WHO, "version": 1})
    assert d.status_code >= 400                                     # the server refuses, whatever the screen shows
    return g


# --------------------------------------------------------------------------- the happy path the faults break
def test_without_faults_the_fake_pipeline_runs_the_chain_to_the_person(eng, monkeypatch):
    st = start(eng)
    assert st["state"] in ("waiting_record", "attention"), st
    ran = stages_run(eng)
    assert ran[:2] == ["transcribe", "findcall"] and "align" in ran
    assert all(r["status"] == "done" for r in stages.runs(eng.files) if r["stage"] != "draft")
    st = confirm_record(eng)
    assert {"gaps", "recover"} <= set(stages_run(eng))
    assert_blocked(eng)                                              # nothing is built or reviewed yet


# --------------------------------------------------------------------------- audio and the recognizer
@pytest.mark.parametrize("kind, says", [
    ("corrupt_audio", "could not be read as audio"),
    ("oom", "ran out of memory"),
    ("killed", "stopped unexpectedly"),
    ("disk_full", "disk is full"),
])
def test_transcription_faults_halt_everything_after_it(eng, monkeypatch, kind, says):
    _faults(monkeypatch, "transcribe=%s" % kind)
    st = start(eng)
    r = latest(eng, "transcribe")
    assert r["status"] == "failed"
    assert says in r["error_summary"]
    assert_plain(r["error_summary"])
    assert st["state"] == "halted" and st["stage"] == "transcribe" and st["action"] == "resume"
    assert_plain(st["message"])
    assert set(stages_run(eng)) == {"transcribe"}                  # no record search, no draft, no alignment
    assert not any(open(os.path.join(eng.dir, "parts", f)).read().strip() for f in os.listdir(eng.dir / "parts"))
    assert_blocked(eng)
    if kind == "oom":                                               # tried once more with a smaller model first
        assert r.get("retried") and "smaller model" in r["error_summary"]


def test_the_halt_is_in_the_audit_log_once(eng, monkeypatch):
    _faults(monkeypatch, "transcribe=killed")
    start(eng)
    log = eng.c.get("/api/jobs/%s/audit" % eng.jid).json()["entries"]
    assert sum(1 for x in log if x["action"] == "chain_halted") == 1


# --------------------------------------------------------------------------- results that cannot be trusted
@pytest.mark.parametrize("kind", ["malformed_output", "disk_full"])
def test_a_garbled_record_search_result_is_never_read_as_no_case_call(eng, monkeypatch, kind):
    _faults(monkeypatch, "findcall=%s" % kind)
    st = start(eng)
    r = latest(eng, "findcall")
    assert r["status"] == "failed"
    assert_plain(r["error_summary"])
    if kind == "malformed_output":
        assert "did not leave a readable result" in r["error_summary"]
    found = os.path.join(eng.dir, "review", "findcall.json")
    assert not os.path.exists(found) and os.path.exists(found + ".incomplete")   # set aside, not left looking done
    assert r.get("set_aside") == ["findcall.json"]
    assert st["state"] == "halted" and st["stage"] == "findcall"
    assert set(stages_run(eng)) == {"transcribe", "findcall"}       # no draft was made from a guessed window
    items = eng.c.get("/api/jobs/%s/items" % eng.jid)
    assert items.status_code == 200 and not [i for i in items.json()["items"] if i["kind"] == "record"]
    assert_blocked(eng)


def test_a_step_that_writes_nothing_cannot_pass_off_an_old_result_as_new(eng, monkeypatch):
    os.makedirs(eng.dir / "review", exist_ok=True)
    old = eng.dir / "review" / "findcall.json"
    old.write_text(json.dumps({"candidates": []}))                  # left from an earlier run: "no case call"
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    _faults(monkeypatch, "findcall=missing_output")
    st = start(eng)
    r = latest(eng, "findcall")
    assert r["status"] == "failed" and "did not leave a readable result" in r["error_summary"]
    assert_plain(r["error_summary"])
    assert old.exists()                                              # an older result is not touched
    assert st["state"] == "halted" and "draft" not in stages_run(eng)
    assert_blocked(eng)


def test_a_hung_step_is_stopped_and_says_so(eng, monkeypatch):
    monkeypatch.setattr(stages, "STALL_S", 0.6)
    _faults(monkeypatch, "align=timeout")
    st = start(eng)
    r = latest(eng, "align")
    assert r["status"] == "failed" and "stopped making progress" in r["error_summary"]
    assert_plain(r["error_summary"])
    assert st["state"] == "halted" and st["stage"] == "align"
    assert "speakers" not in stages_run(eng)
    assert not os.path.exists(os.path.join(eng.dir, "work", "alignment.json"))
    assert_blocked(eng)
    log = open(os.path.join(eng.files.dir, latest(eng, "align")["error_log"]), encoding="utf-8").read()
    assert "no output or progress" in log                           # the detail is in the log, not on the screen


# --------------------------------------------------------------------------- system faults
def test_a_file_locked_once_is_tried_again_and_the_chain_goes_on(eng, monkeypatch):
    _faults(monkeypatch, "align=file_locked*1")
    st = start(eng)
    r = latest(eng, "align")
    assert r["status"] == "done" and r.get("retried")
    assert "tried again" in r["attention"]
    assert st["state"] != "halted"
    log = eng.c.get("/api/jobs/%s/audit" % eng.jid).json()["entries"]
    assert any(x["action"] == "stage_retry" and x.get("reason") == "file_locked" for x in log)


def test_a_file_that_stays_locked_fails_plainly_after_one_retry(eng, monkeypatch):
    _faults(monkeypatch, "align=file_locked")
    st = start(eng)
    r = latest(eng, "align")
    assert r["status"] == "failed" and "OneDrive" in r["error_summary"] and "tried again (once more)" in r["error_summary"]
    assert_plain(r["error_summary"])
    assert st["state"] == "halted" and "speakers" not in stages_run(eng)
    assert_blocked(eng)


def test_a_failure_after_the_record_is_confirmed_stops_the_checks_after_it(eng, monkeypatch):
    start(eng)
    _faults(monkeypatch, "gaps=oom")
    st = confirm_record(eng)
    r = latest(eng, "gaps")
    assert r["status"] == "failed" and "ran out of memory" in r["error_summary"]
    assert_plain(r["error_summary"])
    assert st["state"] == "halted" and st["stage"] == "gaps"
    ran = stages_run(eng)
    assert "recover" not in ran and "names" not in ran
    assert_blocked(eng)
    # Resume after the cause is fixed: the chain goes on from the step that failed
    _faults(monkeypatch, "")
    eng.c.post("/api/jobs/%s/chain/resume" % eng.jid, json={"who": WHO})
    settle(eng)
    assert latest(eng, "gaps")["status"] == "done" and "recover" in stages_run(eng)


def test_two_runs_on_the_same_job_are_queued_one_after_the_other(eng, monkeypatch):
    start(eng)
    a = eng.c.post("/api/jobs/%s/stages/gaps" % eng.jid, json={"who": WHO, "args": []})
    assert a.status_code in (200, 409)
    r1 = eng.c.post("/api/jobs/%s/stages/align" % eng.jid, json={"who": WHO, "args": []}).json()["run_id"]
    r2 = eng.c.post("/api/jobs/%s/stages/align" % eng.jid, json={"who": WHO, "args": []}).json()["run_id"]
    settle(eng)
    rr = {r["run_id"]: r for r in stages.runs(eng.files)}
    assert rr[r1]["status"] == "done" and rr[r2]["status"] == "done"
    assert rr[r1]["finished_at"] <= rr[r2]["started_at"]             # never at the same time


# --------------------------------------------------------------------------- the test mode itself
def test_fault_mode_is_off_unless_switched_on(monkeypatch):
    monkeypatch.delenv("PRO_SCRIPTS_FAULT_MODE", raising=False)
    monkeypatch.setenv("PRO_SCRIPTS_FAULTS", "transcribe=oom")
    faults.reset()
    assert faults.take("transcribe") is None


def test_fault_spec_typos_are_errors_not_silent_passes(monkeypatch):
    with pytest.raises(ValueError):
        faults.parse("transcribe=oops")
    monkeypatch.setenv("PRO_SCRIPTS_FAULT_MODE", "1")
    monkeypatch.setenv("PRO_SCRIPTS_FAULTS", "align=killed*2")
    faults.reset()
    assert [faults.take("align") for _ in range(3)] == ["killed", "killed", None]
    assert faults.take("gaps") is None


def test_the_sweep_finishing_after_the_draft_does_not_send_the_job_back_to_redraft(eng, monkeypatch):
    """Phase 5 bug found here: on an automatic job the sweep always runs after the first draft, and the stage table
    used to call the draft out of date for that, so the chain asked for a new draft after every sweep."""
    start(eng)
    st = confirm_record(eng)
    table = {r["stage"]: r for r in eng.c.get("/api/jobs/%s/stages" % eng.jid).json()["stages"]}
    assert table["gaps"]["status"] == "done" and not table["draft"]["stale"]
    assert st["action"] != "redraft"


def test_a_builder_refusal_is_an_ordinary_error_not_a_process_exit(sample_job, settings):
    """The builder exits (SystemExit) on a speaker code it does not know.  Inside the engine that would end the request,
    or the stage worker thread (and every later run with it), instead of reporting the problem."""
    from pro_scripts.pages import TranscriptError, render_pages
    files = JobFiles(sample_job)
    p = os.path.join(files.parts_dir(), "part01.txt")
    open(p, "a", encoding="utf-8").write("ZZ: a line under a speaker code nobody defined.\n")
    with pytest.raises(TranscriptError) as e:
        render_pages(sample_job, settings)
    assert "ZZ" in str(e.value)


def test_the_stage_worker_survives_a_system_exit(tmp_path, sample_job, settings, monkeypatch):
    runner = stages.Runner(settings)
    calls = []

    def boom(*a):
        calls.append(a)
        raise SystemExit("builder said no")
    monkeypatch.setattr(runner, "_run", boom)
    runner.q.put((sample_job, "align", "r1", WHO, [], {}))
    runner.q.put((sample_job, "align", "r2", WHO, [], {}))
    for _ in range(100):
        if len(calls) == 2:
            break
        time.sleep(0.02)
    assert len(calls) == 2 and runner.t.is_alive()
