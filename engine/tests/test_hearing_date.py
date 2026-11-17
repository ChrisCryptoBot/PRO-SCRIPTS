"""A hearing date is a fact about the proceeding. A new job must never be stamped with today's date."""
import importlib
import json

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    s = {"jobs_root": str(tmp_path / "jobs"), "data_root": str(tmp_path / "ws"), "delivery_dir": str(tmp_path / "out")}
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps(s))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    monkeypatch.setenv("PRO_SCRIPTS_SERVE_WEB", "0")
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        yield c


def test_unknown_hearing_date_stays_blank_not_today(client):
    j = client.post("/api/jobs", json={"who": "Riley Scopist", "fields": {"title": "Sample depo"}}).json()
    assert j["hearing_date"] == ""
    assert j["details"]["hearing_date"] == ""


def test_a_given_hearing_date_is_kept(client):
    j = client.post("/api/jobs", json={"who": "Riley Scopist",
                                       "fields": {"title": "Sample hearing", "hearing_date": "2026-03-03"}}).json()
    assert j["hearing_date"] == "2026-03-03"
