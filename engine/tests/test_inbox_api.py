"""E-1 through the HTTP API: the Settings screen's watch folder and the Jobs screen's indicator."""
import importlib
import json
import os

import pytest

from test_inbox import make_wav


@pytest.fixture
def rig(tmp_path, monkeypatch):
    s = {"jobs_root": str(tmp_path / "jobs"), "data_root": str(tmp_path / "ws"), "delivery_dir": str(tmp_path / "out"),
         "index_db": str(tmp_path / "index.sqlite")}
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps(s))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    started = []
    appmod.INBOX.enqueue = lambda jp, who: started.append((jp, who)) or "run-1"      # never start a real pipeline here
    appmod.S.watch_stable_s = 0
    inbox_dir = tmp_path / "INBOX"
    inbox_dir.mkdir()
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        yield c, inbox_dir, started, tmp_path


def put(c, who="Riley Scopist", folder="", enabled=True, move=False):
    return c.put("/api/inbox", json={"who": who, "folder": str(folder), "enabled": enabled, "move_processed": move})


def test_it_is_off_by_default_and_says_so(rig):
    c, d, started, _ = rig
    st = c.get("/api/inbox").json()
    assert st["enabled"] is False and st["watching"] is False and st["folder"] == "" and st["recent"] == []


def test_turning_it_on_needs_a_person_and_a_real_separate_folder(rig):
    c, d, started, tmp = rig
    assert put(c, who="", folder=d).status_code == 400                          # nobody named
    r = put(c, folder="")
    assert r.status_code == 400 and "Choose the folder" in r.json()["detail"]
    r = put(c, folder=tmp / "nope")
    assert r.status_code == 400 and "could not be found" in r.json()["detail"]
    for own in ("jobs", "ws", "out"):
        (tmp / own).mkdir(exist_ok=True)
        r = put(c, folder=tmp / own)
        assert r.status_code == 400 and "cannot be one of this app's own folders" in r.json()["detail"], own
    assert c.get("/api/inbox").json()["enabled"] is False                       # none of the refusals changed anything


def test_a_dropped_file_becomes_a_job_through_the_api_and_the_indicator_shows_it(rig):
    c, d, started, _ = rig
    st = put(c, folder=d).json()
    assert st["enabled"] is True and st["watching"] is True and st["folder"] == str(d)
    make_wav(str(d / "2026-11-17_State_v_Stone_Bond_Hearing.wav"))
    c.post("/api/inbox/scan")
    after = c.post("/api/inbox/scan").json()
    assert len(started) == 1 and after["recent"][0]["status"] == "imported"
    jobs_list = c.get("/api/jobs").json()["jobs"]
    assert len(jobs_list) == 1 and jobs_list[0]["details"]["created_by"] == "VeriKat Inbox"
    names = c.get("/api/jobs/%s/expected-names" % jobs_list[0]["job_id"]).json()
    assert names["confirmed"] is False                                          # built for them, still theirs to edit
    assert any(e["name"] == "Stone" for e in names["entries"])


def test_the_move_setting_round_trips_and_turning_it_off_stops_watching(rig):
    c, d, started, _ = rig
    assert put(c, folder=d, move=True).json()["move_processed"] is True
    off = put(c, folder=d, enabled=False).json()
    assert off["enabled"] is False and off["watching"] is False and off["folder"] == str(d)
    make_wav(str(d / "x.wav"))
    c.post("/api/inbox/scan"); c.post("/api/inbox/scan")
    assert started == []
