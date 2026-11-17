"""E-2 through the HTTP API.  Invented cast only."""
import importlib
import json

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    s = {"jobs_root": str(tmp_path / "jobs"), "data_root": str(tmp_path / "ws"), "delivery_dir": str(tmp_path / "out")}
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps(s))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        yield c


def _new_job(c, **fields):
    body = {"title": "State v. Theron Vask", "hearing_date": "2026-03-02", "judge": "Corwin Hale",
            "expected_names": ["Odalys Brandt"], "cause": "77123-Q"}
    body.update(fields)
    r = c.post("/api/jobs", json={"who": "Riley Scopist", "fields": body})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def test_a_new_job_gets_a_ranked_editable_list_and_a_prompt_automatically(client):
    jid = _new_job(client)
    p = client.get("/api/jobs/%s/expected-names" % jid).json()
    names = [e["name"] for e in p["entries"]]
    assert "Corwin Hale" in names and "Odalys Brandt" in names and "Theron Vask" in names
    assert p["confirmed"] is False                                          # nothing is final until the reporter looks
    assert p["prompt"]["sent"].startswith("Court hearing. ") and "Number 77123-Q" in p["prompt"]["sent"]
    assert p["prompt"]["cut_index"] is None and p["prompt"]["limit"] == 200
    assert all(e["rank"] == i + 1 and e["reason"] for i, e in enumerate(p["entries"]))


def test_the_prompt_the_pipeline_will_read_is_the_prompt_the_panel_shows(client):
    jid = _new_job(client)
    p = client.get("/api/jobs/%s/expected-names" % jid).json()
    job = client.get("/api/jobs/%s" % jid).json()
    from pro_scripts.store import JobFiles
    assert JobFiles(job["job_path"]).pipeline_job()["asr_prompt"] == p["prompt"]["sent"]


def test_reporter_edits_are_saved_confirmed_and_survive_a_refresh(client):
    jid = _new_job(client)
    p = client.get("/api/jobs/%s/expected-names" % jid).json()
    by = {e["name"]: e for e in p["entries"]}
    items = [{"id": by["Theron Vask"]["id"], "name": "Theron Vask", "pinned": True, "variants": ["Therin Vasc"]},
             {"name": "Zephyrine Okoro"},
             {"id": by["Odalys Brandt"]["id"], "name": "Odalys Brandt"}]
    r = client.put("/api/jobs/%s/expected-names" % jid, json={"who": "Riley Scopist", "items": items})
    assert r.status_code == 200
    q = r.json()
    assert [e["name"] for e in q["entries"]] == ["Theron Vask", "Zephyrine Okoro", "Odalys Brandt"]
    assert q["confirmed"] is True and q["confirmed_by"] == "Riley Scopist"
    assert "Corwin Hale" not in q["prompt"]["sent"]                         # the reporter removed the judge
    again = client.post("/api/jobs/%s/expected-names/refresh" % jid, json={"who": "Riley Scopist"}).json()
    assert [e["name"] for e in again["entries"]][:3] == ["Theron Vask", "Zephyrine Okoro", "Odalys Brandt"]
    assert "Corwin Hale" not in [e["name"] for e in again["entries"]]
    # the name check and the draft read the record's list: it has every live name
    job = client.get("/api/jobs/%s" % jid).json()
    assert set(job["details"]["expected_names"]) == {"Theron Vask", "Zephyrine Okoro", "Odalys Brandt"}


def test_nobody_named_means_no_edit(client):
    jid = _new_job(client)
    r = client.put("/api/jobs/%s/expected-names" % jid, json={"who": "", "items": [{"name": "X Y Zed"}]})
    assert r.status_code == 400


def test_uploading_a_case_paper_adds_its_names_as_suggestions_in_the_list(client):
    jid = _new_job(client)
    paper = (b"NOTICE OF HEARING\nPlease take notice that this matter is set before the Honorable Corwin Hale.\n"
             b"Odalys Brandt, Attorney for the Defendant, has been notified.\n"
             b"Deposition of Wilhelmina Dray is also requested.\n")
    r = client.post("/api/jobs/%s/attachments?filename=notice.txt&who=Riley%%20Scopist" % jid, content=paper)
    assert r.status_code == 200 and "Wilhelmina Dray" in r.json()["extracted_names"]
    p = client.get("/api/jobs/%s/expected-names" % jid).json()
    e = next(x for x in p["entries"] if x["name"] == "Wilhelmina Dray")
    assert "case papers" in e["reason"]
    brandt = next(x for x in p["entries"] if x["name"] == "Odalys Brandt")
    assert "case papers" in brandt["reason"] and "from the job" in brandt["reason"]      # two sources, one entry


def test_court_directory_roundtrip_feeds_new_jobs(client):
    r = client.put("/api/court-directory", json={"entries": [
        {"name": "Hollis Wren", "role": "clerk", "always": True}, {"name": "  "}, {"name": "Marlo Cade", "court": "999th"}]})
    assert [e["name"] for e in r.json()["entries"]] == ["Hollis Wren", "Marlo Cade"]
    assert client.get("/api/court-directory").json()["entries"][0]["always"] is True
    jid = _new_job(client)
    names = [e["name"] for e in client.get("/api/jobs/%s/expected-names" % jid).json()["entries"]]
    assert "Hollis Wren" in names                                           # marked "always"
    assert "Marlo Cade" not in names                                        # tied to another court: not offered here
