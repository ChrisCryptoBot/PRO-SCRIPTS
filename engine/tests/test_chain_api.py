"""E-3 through the HTTP API: the chain moves on when a person confirms the record, by any route."""
import importlib
import json

import pytest

from pro_scripts import audit
from pro_scripts.store import JobFiles, append_jsonl, now_iso, read_json, write_json


@pytest.fixture
def rig(tmp_path, sample_job, monkeypatch):
    s = {"jobs_root": str(tmp_path / "jobs"), "data_root": str(tmp_path / "ws"), "delivery_dir": str(tmp_path / "out"),
         "index_db": str(tmp_path / "index.sqlite")}
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps(s))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    # the job has been transcribed: its first-pass cache exists (in this test's own home folder, never the real one)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    cdir = tmp_path / "home" / ".court-pipeline" / "cache" / "fixture_doe_2025-07-10_bond"
    cdir.mkdir(parents=True)
    (cdir / "asr_main.jsonl").write_text("{}" + chr(10))
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    queued = []
    appmod.RUNNER.enqueue = lambda jp, stage, who, *a, **k: queued.append(stage) or "run-x"   # no real pipeline here
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        jid = c.post("/api/jobs/import", json={"who": "Riley Scopist", "job_path": sample_job}).json()["job_id"]
        files = JobFiles(sample_job)
        rec = read_json(files.record, {})
        rec["auto_pipeline"] = True
        write_json(files.record, rec)
        earlier = "2026-01-01T09:00:00-06:00"                          # the machine's steps ran well before the person looks
        for st in ("transcribe", "findcall", "draft", "align", "speakers"):
            append_jsonl(files.stages, {"run_id": "r-" + st, "stage": st, "status": "done", "queued_at": earlier,
                                        "started_at": earlier, "finished_at": earlier, "run_by": "VeriKat Auto"})
        yield c, jid, queued, files


def test_confirming_the_window_the_draft_used_starts_the_rest_of_the_chain(rig):
    """The common case: the person accepts the proposed window (the one the first draft was made from).  Nothing on
    disk changes, but it is the decision the chain waits for."""
    c, jid, queued, files = rig
    assert queued == []
    b0, b1 = files.pipeline_job()["body_minutes"]
    r = c.post("/api/jobs/%s/record" % jid, json={"who": "Riley Scopist", "start": b0 * 60, "end": b1 * 60})
    assert r.status_code == 200
    assert queued and queued[0] in ("gaps", "recover", "names")


def test_confirming_a_different_window_asks_for_a_new_draft_instead_of_running_on_the_old_one(rig):
    c, jid, queued, files = rig
    r = c.post("/api/jobs/%s/record" % jid, json={"who": "Riley Scopist", "start": 60, "end": 600})
    assert r.status_code == 200 and queued == []                         # nothing runs on a draft made for another window
    st = c.get("/api/jobs/%s/chain" % jid).json()
    assert st["state"] == "attention" and st["action"] == "redraft"


def test_the_chain_state_is_on_the_job_summary_for_the_jobs_screen(rig):
    c, jid, queued, files = rig
    s = c.get("/api/jobs/%s" % jid).json()
    assert s["chain"]["state"] in ("waiting_record", "attention", "running")
    listed = c.get("/api/jobs").json()["jobs"][0]
    assert "chain" in listed


def test_turning_the_chain_on_for_a_job_starts_what_is_due(rig):
    c, jid, queued, files = rig
    rec = read_json(files.record, {})
    rec["auto_pipeline"] = False
    write_json(files.record, rec)
    body = files.pipeline_job()["body_minutes"]                         # confirmed as the draft already had it
    audit.log(files, "fixture_doe_2025-07-10_bond", "record_marked", reviewer="Riley Scopist", before=body, after=body)
    assert c.get("/api/jobs/%s/chain" % jid).json()["state"] == "off"
    r = c.patch("/api/jobs/%s" % jid, json={"who": "Riley Scopist", "patch": {"auto_pipeline": True}})
    assert r.status_code == 200 and queued


def test_refresh_needs_a_person(rig):
    c, jid, queued, files = rig
    assert c.post("/api/jobs/%s/chain/refresh" % jid, json={"who": ""}).status_code == 400
