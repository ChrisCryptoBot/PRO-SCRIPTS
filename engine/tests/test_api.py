"""HTTP API on the fictional fixture (no audio, no pipeline runs)."""
import importlib
import json
import os

import pytest


@pytest.fixture
def client(tmp_path, sample_job, monkeypatch):
    s = {"jobs_root": str(tmp_path / "jobs"), "data_root": str(tmp_path / "ws"), "delivery_dir": str(tmp_path / "out")}
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps(s))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        yield c, sample_job


def test_import_pages_and_line_edit(client):
    c, job = client
    r = c.post("/api/jobs/import", json={"who": "", "job_path": job})
    assert r.status_code == 400                                    # nobody named -> refused
    s = c.post("/api/jobs/import", json={"who": "Riley Scopist", "job_path": job}).json()
    jid = s["job_id"]
    assert s["gate"]["ready"] is False
    pages = c.get("/api/jobs/%s/pages" % jid).json()
    assert pages["pages"][0]["page"] == 5 and pages["alignment"] == "none"
    assert pages["pages"][0]["lines"][4]["text"].startswith("              THE COURT:  Okay.")
    lines = c.get("/api/jobs/%s/lines" % jid).json()["lines"]
    u = next(x for x in lines if x["code"] == "U")
    assert u["page_line"] == "p7:12"
    bad = c.post("/api/jobs/%s/lines/edit" % jid, json={"who": "Riley Scopist", "line_id": u["id"], "expect": "U: something else",
                                                        "op": "relabel", "code": "C"})
    assert bad.status_code == 409 and "changed since" in bad.json()["error"]
    ok = c.post("/api/jobs/%s/lines/edit" % jid, json={"who": "Riley Scopist", "line_id": u["id"], "expect": u["raw"],
                                                       "op": "relabel", "code": "C"})
    assert ok.status_code == 200
    log = c.get("/api/jobs/%s/audit" % jid).json()["entries"]
    assert [e["action"] for e in log] == ["imported", "record_marked", "relabeled"]


def test_stage_options_are_restricted(client):
    c, job = client
    jid = c.post("/api/jobs/import", json={"who": "R", "job_path": job}).json()["job_id"]
    r = c.post("/api/jobs/%s/stages/speakers" % jid, json={"who": "R", "args": ["--apply"]})
    assert r.status_code == 400   # bulk relabel only through individual recorded decisions
    r = c.post("/api/jobs/%s/stages/build" % jid, json={"who": "R"})
    assert r.status_code == 400


def test_front_matter_preview_and_refusal(client):
    c, job = client
    jid = c.post("/api/jobs/import", json={"who": "R", "job_path": job}).json()["job_id"]
    p = c.post("/api/front-matter/preview", json={"who": "R", "fields": {"cause": "1-A", "volume": 2}}).json()
    assert p["front"]["2"] == "                      VOLUME 2"
    r = c.put("/api/jobs/%s/front-matter" % jid, json={"who": "R", "fields": {"judge": "X" * 60}})
    assert r.status_code == 422


def test_redraft_needs_confirmation_then_replaces(client, monkeypatch):
    c, job = client
    from pro_scripts import drafts
    segs = [{"t": 760.0, "e": 764.0, "text": "This next matter is Number 99001-A."}]
    monkeypatch.setattr(drafts, "_asr_segments", lambda j, tag="main": segs)
    jid = c.post("/api/jobs/import", json={"who": "R", "job_path": job}).json()["job_id"]
    import os
    asr_dir = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", "fixture_doe_2025-07-10_bond")
    made_dir = not os.path.isdir(asr_dir)
    os.makedirs(asr_dir, exist_ok=True)
    marker = os.path.join(asr_dir, "asr_main.jsonl")
    created = not os.path.exists(marker)
    if created:
        open(marker, "w").write("")
    try:
        r = c.post("/api/jobs/%s/stages/draft" % jid, json={"who": "R", "args": []})
        assert r.status_code == 409 and r.json().get("needs_confirm")      # the fixture already has text
        r = c.post("/api/jobs/%s/stages/draft" % jid, json={"who": "R", "args": ["--overwrite"]})
        assert r.status_code == 200 and r.json()["replaced"] and r.json()["turns"] == 1
    finally:
        if created:
            os.remove(marker)
        if made_dir:
            os.rmdir(asr_dir)
