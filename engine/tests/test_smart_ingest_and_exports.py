"""Tests for AutoScript-style intake, smart speaker naming, spelled-word resolution, and instant exports."""
import importlib
import json

import pytest

from pro_scripts import drafts, smart_draft
from pro_scripts.store import JobFiles, read_json

SAMPLE_RAW_DEPO = """
        Speaker A:  It's.  It's.  It.  Mr. Delaney, this is the court reporter, Pat Example.  Can you hear me okay?
        Speaker B:  Yes, ma', am, I can.
        Speaker E:  Is Michael the attorney for Ms. Whitlock?
        Speaker D:  Mr. Delaney?
        Speaker B:  Yes, I am for Planta.
        Speaker D:  Do you mind if I do a quick audio check with Ms. Whitlock?  Count to 10 for me.
        Speaker F:  1, 2, 3, 4, 5, 6, 7, 8, 9, 10.
        Speaker D:  All right, I'll turn everything over to Pat.  We are recording just for transcript purposes.
        Speaker G:  Recording in progress.
        Speaker A:  Do you solemnly swear or affirm that the testimony you're about to give will be the truth?  So I'll help you, God.
        Speaker F:  Yes, I will.
        Speaker A:  Would council please state their appearances, starting with the plaintiff.
        Speaker B:  Michael Delaney for plaintiff, located in Dallas, Texas.
        Speaker E:  Then Rachel Okafor for the defendant, located in Tarant County, Texas.
        Speaker B:  Yes, I am for Planta.
        Speaker E:  Can you please state your full legal name for the record?
        Speaker F:  It's D. Ann Whitlock.  D, D E E and A N, N.  Whitlock.  W H I T L A C K.
        Speaker E:  What is your date of birth and last four digits of your Social Security number?
        Speaker F:  1031, 1970, and 8,000, 546.
        Speaker E:  Have you ever gone by any other names?
        Speaker F:  D. Ann Pemberton.  P E M B E R T O N.
        Speaker F:  My mother is Edith Louise pemberten.
"""


@pytest.fixture
def client(tmp_path, sample_job, monkeypatch):
    s = {
        "jobs_root": str(tmp_path / "jobs"),
        "data_root": str(tmp_path / "ws"),
        "delivery_dir": str(tmp_path / "out"),
    }
    sp = tmp_path / "settings.json"
    sp.write_text(json.dumps(s))
    monkeypatch.setenv("PRO_SCRIPTS_SETTINGS", str(sp))
    monkeypatch.setenv("PRO_SCRIPTS_SERVE_WEB", "0")
    import pro_scripts.app as appmod
    appmod = importlib.reload(appmod)
    from fastapi.testclient import TestClient

    with TestClient(appmod.app) as c:
        yield c


def test_smart_speaker_naming_and_spelled_resolution():
    turns = smart_draft.parse_raw_transcript(SAMPLE_RAW_DEPO)
    lines, labels, names, meta = smart_draft.infer_speakers_and_labels(turns, hearing_date="2026-10-27")
    joined = "\n".join(lines)

    # Real labels identified instead of Speaker A..G
    assert "MR. DELANEY:" in labels.values()
    assert labels["C1" if "C1" in labels else next(k for k, v in labels.items() if "OKAFOR" in v)] == "MS. OKAFOR:"
    assert "VG" in labels and labels["VG"] == "THE VIDEOGRAPHER:"
    assert names["R"] == "Pat Example"
    # Zero-guess rule (2026-11-19): what the recognizer heard is kept; nothing is replaced from context.
    # Spelled-out sequences are formatted (that is what was said), and a person fixes the rest at the audio.
    assert "P-E-M-B-E-R-T-O-N" in joined
    assert "Edith Louise pemberten" in joined            # NOT replaced by the spelling given elsewhere
    assert "D-E-E" in joined and "W-H-I-T-L-A-C-K" in joined or "W-H-I-T-L-O-C-K" in joined
    assert "D.  Ann Whitlock" in joined and "Dee Ann" not in joined   # NOT rewritten from the spelling elsewhere
    assert "Michael Delaney" in joined
    assert "Mr. Delaney" in joined

    # Format-only cleanup stays: same sounds, capitals, digits
    assert "ma'am" in joined
    assert "Would counsel please" in joined
    assert "Tarrant County" in joined
    assert "10/31/1970" in joined
    # Guesses from context are gone
    assert "So I'll help you, God" in joined and "So help you God" not in joined
    assert "for Planta" in joined and "for Plaintiff" not in joined
    assert "8546" not in joined
    # heard stutters are words the recognizer heard: kept (zero-guess rule), whether said is decided at the audio
    assert "It's.  It's.  It." in joined
    # the spelling differences are offered to a person, never applied
    cands = meta["spelling_candidates"]
    assert any(c["heard"] == "pemberten" and c["near"] == "Pemberton" for c in cands)
    assert any(c["kind"] == "spelling_vs_word" and c["heard"] == "W-H-I-T-L-A-C-K" for c in cands)


def test_autoscript_minimal_create_ingest_and_exports(client):
    # Create job with title only (no case_surname or hearing_date required)
    created = client.post(
        "/api/jobs",
        json={"who": "Riley Scopist", "fields": {"title": "whitlock depo"}},
    )
    assert created.status_code == 200
    job = created.json()
    jid = job["job_id"]
    assert job["workflow_status"] == "draft"
    assert job["has_transcript"] is False

    # Upload raw Speaker A/B transcript as an attachment -> immediately ingests & upgrades
    att = client.post(
        f"/api/jobs/{jid}/attachments?filename=whitlock+depo.txt&who=Riley+Scopist",
        content=SAMPLE_RAW_DEPO.encode("utf-8"),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert att.status_code == 200
    att_json = att.json()
    assert att_json["ingested_transcript"] is True

    # Auto-transcribe confirms ready_for_editing & renders cleanly via UFM pages()
    auto = client.post(
        f"/api/jobs/{jid}/auto-transcribe",
        json={"who": "Riley Scopist", "layout": "none"},
    )
    assert auto.status_code == 200
    assert auto.json()["status"] == "ready_for_editing"

    refreshed = client.get(f"/api/jobs/{jid}").json()
    assert refreshed["workflow_status"] == "ready_for_editing"
    assert refreshed["has_transcript"] is True

    pages = client.get(f"/api/jobs/{jid}/pages")
    assert pages.status_code == 200
    all_page_text = "\n".join(ln["text"] for pg in pages.json()["pages"] for ln in pg["lines"])
    assert "THE REPORTER:" in all_page_text
    assert "MS. OKAFOR:" in all_page_text
    assert "THE WITNESS:" in all_page_text

    # Instant exports: TXT, RTF, DOCX
    import re
    r_txt = client.get(f"/api/jobs/{jid}/export/txt")
    assert r_txt.status_code == 200
    assert "MS. OKAFOR:" in r_txt.text
    assert "Edith Louise pemberten" in re.sub(r"\s+", " ", r_txt.text)   # kept as heard (zero-guess rule)
    for marker in ("verikat", "pro-scripts", "pro_scripts", "python-docx"):
        assert marker not in r_txt.text.lower()

    r_rtf = client.get(f"/api/jobs/{jid}/export/rtf")
    assert r_rtf.status_code == 200
    assert r_rtf.text.startswith(r"{\rtf1")
    assert "THE REPORTER:" in r_rtf.text
    for marker in ("verikat", "pro-scripts", "pro_scripts", "python-docx"):
        assert marker not in r_rtf.text.lower()

    r_docx = client.get(f"/api/jobs/{jid}/export/docx")
    assert r_docx.status_code == 200
    assert r_docx.content[:2] == b"PK"  # ZIP-based .docx archive
    import io, zipfile
    with zipfile.ZipFile(io.BytesIO(r_docx.content)) as z:
        for xml_name in z.namelist():
            if xml_name.endswith(".xml"):
                xml_txt = z.read(xml_name).decode("utf-8", "ignore").lower()
                for marker in ("verikat", "pro-scripts", "pro_scripts", "python-docx"):
                    assert marker not in xml_txt, f"Unexpected {marker} in {xml_name}"


def test_undiarized_asr_smart_draft_keeps_turns_distinct(sample_job, monkeypatch):
    segs = [
        {"t": 10.0, "e": 14.0, "text": "My name is Pat Example, Texas CSR 0000."},
        {"t": 15.0, "e": 19.0, "text": "Rachel Okafor for the defendant."},
        {"t": 20.0, "e": 23.0, "text": "Did you see the vehicle before impact?"},
    ]
    monkeypatch.setattr(drafts, "_asr_segments", lambda j, tag="main": segs)
    pj = read_json(sample_job)
    pj["body_minutes"] = [0, 9999]
    json.dump(pj, open(sample_job, "w"))
    files = JobFiles(sample_job)
    import os
    os.makedirs(os.path.dirname(files.record), exist_ok=True)
    rec = read_json(files.record, {}) or {}
    rec["proceeding_type"] = "oral_deposition"          # reporter cues belong to depositions (court: see below)
    json.dump(rec, open(files.record, "w"))

    res = drafts.make_first_draft(sample_job, "Riley Scopist", overwrite=True, smart_speakers=True, auto_record=True)
    assert res["turns"] == 3
    files = JobFiles(sample_job)
    part = open(files.parts_dir() + "/part01.txt", encoding="utf-8").read()
    assert "R: My name is Pat Example" in part
    assert "Rachel Okafor for the defendant." in part
    # Must NOT have labeled the defendant counsel turn as R:
    lines = [l for l in part.splitlines() if l.startswith(("R:", "C:"))]
    assert len(lines) == 1


def test_scoped_user_profiles_and_member_csr_isolation(client):
    # Default workstation profiles include a demo reporter (Pat Example) with a scoped CSR
    members = client.get("/api/members").json()["members"]
    names = {m["name"] for m in members}
    assert "Riley Scopist" in names and "Pat Example" in names

    # Scoped GET returns each person's own CSR # and Expiration
    pat = client.get("/api/profile?who=Pat+Example").json()
    assert pat["csr"] == "0000"
    assert pat["expires"] == "12/31/2030"

    riley = client.get("/api/profile?who=Riley+Scopist").json()
    assert riley["csr"] == ""

    # Updating Riley's CSR # must NOT overwrite the demo reporter's CSR
    saved_riley = client.put(
        "/api/profile",
        json={"who": "Riley Scopist", "full_name": "Riley Scopist", "csr": "1234", "expires": "05/01/2029"},
    ).json()
    assert saved_riley["csr"] == "1234"

    pat_after = client.get("/api/profile?who=Pat+Example").json()
    assert pat_after["csr"] == "0000"
    assert pat_after["expires"] == "12/31/2030"

    # Creating a new member with optional PIN & scoped CSR seeds their own scoped profile without touching Pat or Riley
    added = client.post(
        "/api/members",
        json={
            "who": "Riley Scopist",
            "name": "Jordan Vance",
            "role": "Reporter",
            "csr": "9412",
            "expires": "11/30/2028",
            "pin": "",
        },
    )
    assert added.status_code == 200
    jordan = client.get("/api/profile?who=Jordan+Vance").json()
    assert jordan["csr"] == "9412" and jordan["expires"] == "11/30/2028"
    assert client.get("/api/profile?who=Pat+Example").json()["csr"] == "0000"
    assert client.get("/api/profile?who=Riley+Scopist").json()["csr"] == "1234"
