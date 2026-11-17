"""Tests for complete local-first backend operations (no external AI API required)."""
import importlib
import io
import json
import os
import wave

import numpy as np
import pytest


@pytest.fixture
def client(tmp_path, sample_job, monkeypatch):
    s = {
        "jobs_root": str(tmp_path / "jobs"),
        "data_root": str(tmp_path / "ws"),
        "delivery_dir": str(tmp_path / "delivered"),
    }
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps(s))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    monkeypatch.setenv("PRO_SCRIPTS_SERVE_WEB", "0")
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    from fastapi.testclient import TestClient

    with TestClient(appmod.app) as c:
        yield c, sample_job, tmp_path


def _make_wav_bytes(freq=440.0, sec=1.5, amp=1200):
    sr = 16000
    t = np.linspace(0, sec, int(sr * sec), endpoint=False)
    samples = (amp * np.sin(2 * np.pi * freq * t)).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(samples.tobytes())
    return buf.getvalue()


def test_create_job_empty_pages_upload_audio_waveform_and_clips(client):
    c, _, _ = client
    created = c.post(
        "/api/jobs",
        json={
            "who": "Riley Scopist",
            "fields": {
                "case": "Morgan",
                "hearing_title": "Motion to Suppress",
                "hearing_date": "2026-08-12",
                "cause": "26-1001",
                "judge": "Judge Hollis",
                "expected_names": "Alex Morgan, Officer Lane",
            },
        },
    )
    assert created.status_code == 200
    job = created.json()
    jid = job["job_id"]
    assert job["cause"] == "26-1001"
    assert job["judge"] == "Judge Hollis"

    # Empty pre-transcription job should not crash pages()
    pages = c.get(f"/api/jobs/{jid}/pages")
    assert pages.status_code == 200
    assert pages.json()["empty_transcript"] is True

    # Upload WAV stream cleanly and test waveform + AGC/x8 clip extraction before transcription
    wav = _make_wav_bytes(sec=2.0, amp=900)
    up = c.post(
        f"/api/jobs/{jid}/audio?filename=suppression.wav&who=Riley+Scopist",
        content=wav,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert up.status_code == 200
    assert up.json()["duration_s"] == pytest.approx(2.0, abs=0.05)

    wf = c.get(f"/api/jobs/{jid}/waveform?bins=32")
    assert wf.status_code == 200
    assert len(wf.json()["peaks"]) == 32

    clip_agc = c.get(f"/api/jobs/{jid}/clip?t0=0.2&t1=1.2&gain=agc")
    assert clip_agc.status_code == 200 and clip_agc.content[:4] == b"RIFF"
    clip_x8 = c.get(f"/api/jobs/{jid}/clip?t0=0.2&t1=1.2&gain=x8")
    assert clip_x8.status_code == 200 and clip_x8.content[:4] == b"RIFF"

    # Update job metadata + delete cleanly
    patched = c.patch(
        f"/api/jobs/{jid}",
        json={"who": "Riley Scopist", "patch": {"rush": True, "notes": "Morning setting"}},
    )
    assert patched.status_code == 200 and patched.json()["rush"] is True

    removed = c.delete(f"/api/jobs/{jid}?who=Riley+Scopist&delete_files=true")
    assert removed.status_code == 200
    assert c.get(f"/api/jobs/{jid}").status_code == 404


def test_workspace_profile_members_and_cases_roundtrip(client):
    c, sample_job, _ = client
    imp = c.post("/api/jobs/import", json={"who": "Riley Scopist", "job_path": sample_job}).json()
    jid = imp["job_id"]

    ws = c.get("/api/workspace").json()
    assert ws["ai_assist"]["mode"] == "local_only"
    ws_upd = c.put("/api/workspace", json={"default_rate_per_page": 2.5}).json()
    assert ws_upd["default_rate_per_page"] == 2.5

    prof = c.put(
        "/api/profile",
        json={"full_name": "Pat Example", "csr": "9999", "expires": "12/31/2029"},
    ).json()
    assert prof["csr"] == "9999"
    # Front-matter GET on job without saved profile picks up saved workstation profile
    fm = c.get(f"/api/jobs/{jid}/front-matter").json()
    assert fm["profile"]["csr"] == "9999"

    # Members CRUD
    mem = c.post(
        "/api/members",
        json={"who": "Riley Scopist", "name": "Jordan Verifier", "role": "Verifier"},
    ).json()
    assert mem["role"] == "Verifier"
    m_patch = c.patch(
        f"/api/members/{mem['id']}",
        json={"who": "Riley Scopist", "active": False},
    ).json()
    assert m_patch["active"] is False

    # Case + Glossary creation & apply to job
    created_case = c.post(
        "/api/cases",
        json={
            "who": "Riley Scopist",
            "title": "State v. Jordan Sample",
            "cause": "00000-A",
            "judge": "Hon. Judge Sample",
            "glossary": [{"term": "Mora", "preferred": "Aaron Mora", "category": "Witness"}],
            "speakers": [{"code": "C", "name": "Judge Sample", "label": "THE COURT:"}],
        },
    ).json()
    cid = created_case["id"]
    applied = c.post(f"/api/cases/{cid}/apply-to-job/{jid}", json={"who": "Riley Scopist"})
    assert applied.status_code == 200
    assert "Aaron Mora" in applied.json()["expected_names"]


def test_local_glossary_scan_index_suggest_roster_and_name_decide(client):
    c, sample_job, _ = client
    jid = c.post("/api/jobs/import", json={"who": "Riley Scopist", "job_path": sample_job}).json()["job_id"]

    # Update speaker roster preserving active transcript codes
    cur_roster = c.get(f"/api/jobs/{jid}/speakers/roster").json()
    bad = c.put(f"/api/jobs/{jid}/speakers/roster", json={"who": "Riley Scopist", "labels": {}, "names": {}})
    assert bad.status_code == 409
    r = c.put(
        f"/api/jobs/{jid}/speakers/roster",
        json={
            "who": "Riley Scopist",
            "labels": {**cur_roster["labels"], "M": "MS. REYES:"},
            "names": {**cur_roster["names"], "M": "Marisol Reyes"},
        },
    )
    assert r.status_code == 200 and r.json()["labels"]["M"] == "MS. REYES:"

    # Deterministic index suggestion (zero AI API)
    idx_sug = c.post(f"/api/jobs/{jid}/index/suggest").json()
    assert "spec" in idx_sug and isinstance(idx_sug["spec"]["witnesses"], list)

    # Local glossary scan catches lowercase/typo name -> creates NAM-001 -> decide(accept) edits transcript
    scan = c.post(
        f"/api/jobs/{jid}/assist/glossary-scan",
        json={"who": "Riley Scopist", "extra_terms": ["Finance Director"]},
    ).json()
    assert scan["matches"] >= 1 and scan["added"] >= 1
    items = c.get(f"/api/jobs/{jid}/items").json()["items"]
    nam = next(x for x in items if x["kind"] == "name")
    assert nam["id"].startswith("NAM-")
    dec = c.post(
        f"/api/jobs/{jid}/items/{nam['id']}/decide",
        json={"who": "Riley Scopist", "action": "accept"},
    )
    assert dec.status_code == 200 and dec.json()["applied"] is True


def test_comments_and_portal(client):
    c, sample_job, _ = client
    jid = c.post("/api/jobs/import", json={"who": "Riley Scopist", "job_path": sample_job}).json()["job_id"]

    # Client-facing VeriKat invoice routes intentionally removed
    assert c.get("/api/invoices").status_code == 404

    # Internal billing status tracker persisted on job record
    patched = c.patch(
        f"/api/jobs/{jid}",
        json={"who": "Riley Scopist", "patch": {"billing_status": "billed", "rate_per_page": 3.5}},
    )
    assert patched.status_code == 200
    assert patched.json()["billing_status"] == "billed"
    assert patched.json()["rate_per_page"] == 3.5

    # Job comments + portal
    cmt = c.post(
        f"/api/jobs/{jid}/comments",
        json={"who": "Riley Scopist", "text": "Please verify spelling of exhibit caption.", "page_line": "p5:5", "role": "Reporter"},
    )
    assert cmt.status_code == 200
    portal = c.get(f"/api/jobs/{jid}/portal").json()
    assert len(portal["comments"]) == 1
    assert portal["ai_mode"]["mode"] == "local_only"

    actions = [e["action"] for e in c.get(f"/api/jobs/{jid}/audit").json()["entries"]]
    assert "comment" in actions
