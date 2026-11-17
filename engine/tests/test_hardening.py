"""Hardening of the local engine: host names, upload types, unreadable files.  Fictional data only."""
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


def _job(c):
    return c.post("/api/jobs", json={"who": "Riley Scopist", "fields": {"title": "Hardening probe"}}).json()["job_id"]


def test_only_local_host_names_are_served(client):
    assert client.get("/api/health", headers={"Host": "127.0.0.1:8770"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "localhost:5173"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "attacker.example.com"}).status_code == 400   # DNS rebinding


def test_audio_upload_accepts_audio_types_only(client):
    j = _job(client)
    ok = client.post("/api/jobs/%s/audio?filename=hearing.wav&who=Riley" % j, content=b"RIFF....WAVEfmt ")
    assert ok.status_code == 200
    for bad in ("evil.exe", "notes.txt", "noextension"):
        r = client.post("/api/jobs/%s/audio?filename=%s&who=Riley" % (j, bad), content=b"x" * 50)
        assert r.status_code == 400 and "unsupported recording type" in r.json()["detail"], bad


def test_unreadable_document_is_a_400_not_a_server_error(client):
    j = _job(client)
    r = client.post("/api/jobs/%s/attachments?filename=draft.docx&who=Riley&force_transcript=true" % j, content=b"not a zip")
    assert r.status_code == 400 and "could not be read" in r.json()["detail"]


def test_importing_a_non_job_file_is_a_400(client, tmp_path):
    f = tmp_path / "something.json"
    f.write_text("[1, 2, 3]")
    r = client.post("/api/jobs/import", json={"who": "Riley", "job_path": str(f)})
    assert r.status_code == 400
