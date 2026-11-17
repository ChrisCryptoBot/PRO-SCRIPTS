"""Comprehensive tests for Jurisdiction & Proceeding Type rules engine, rough draft parsers,
CAT typography/indentation, metadata Author attribution, and zero tool fingerprints.
"""
import importlib
import io
import json
import zipfile

import docx
import pytest

from pro_scripts import rules_engine, smart_draft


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


def test_punctuation_normalization_and_cat_indentation():
    norm = rules_engine.normalize_punctuation("“Hello,” she said—it’s ‘fine.’ Exerpted Testimony")
    assert norm == '"Hello," she said--it\'s \'fine.\' Excerpted Testimony'

    # Parentheticals wrap at column 16 (15 leading spaces on continuation lines too)
    lines = rules_engine.wrap_cat_lines(
        " " * 15,
        "(Whereupon a brief recess was taken in the proceedings by agreement)",
        width=56,
        cont=" " * 15,
    )
    assert len(lines) >= 2
    assert all(ln.startswith(" " * 15) for ln in lines)
    assert all(len(ln) <= 56 for ln in lines)

    # Index dot-leaders align right column cleanly at target width
    d1 = rules_engine.dot_leader("Proceedings", 5, 1, width=56)
    d2 = rules_engine.dot_leader("Witness sworn", 12, 1, width=56)
    assert len(d1) == len(d2)
    assert "." in d1 and "." in d2


def test_rough_draft_extractors_and_batch_speaker_rename(client):
    # 1. Create rough draft job in Text & Formatting Mode (California CRC + Oral Deposition)
    created = client.post(
        "/api/jobs",
        json={
            "who": "Jordan Vance",
            "fields": {
                "title": "Whitlock Rough Draft",
                "jurisdiction": "california_crc",
                "proceeding_type": "oral_deposition",
                "text_only": True,
            },
        },
    )
    assert created.status_code == 200
    jid = created.json()["job_id"]
    assert created.json()["jurisdiction"] == "california_crc"
    assert created.json()["proceeding_type"] == "oral_deposition"
    assert created.json()["text_only_mode"] is True

    # 2. Build a .docx rough draft with generic Speaker_01, Q:, A:, and smart quotes/em-dash
    d = docx.Document()
    d.add_paragraph("SPEAKER_01: Please state your full name—for the record.")
    d.add_paragraph("Speaker 2: My name is “Dee Ann Whitlock.”")
    d.add_paragraph("Q: Where do you live?")
    d.add_paragraph("A: Dallas, Texas.")
    buf = io.BytesIO()
    d.save(buf)

    att = client.post(
        f"/api/jobs/{jid}/attachments?filename=rough_draft.docx&who=Jordan+Vance&force_transcript=true",
        content=buf.getvalue(),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert att.status_code == 200
    assert att.json()["ingested_transcript"] is True
    labels = att.json()["upgrade"]["labels"]
    assert len(labels) >= 2

    # 3. Verify California 28-line pagination + Q./A. punctuation + column 6 Q/A indent + ASCII punctuation
    pg_res = client.get(f"/api/jobs/{jid}/pages").json()
    assert pg_res["lines_per_page"] == 28
    assert pg_res["jurisdiction"]["id"] == "california_crc"
    first_page_texts = [ln["text"] for ln in pg_res["pages"][0]["lines"]]
    import re
    joined = re.sub(r"\s+", " ", "\n".join(first_page_texts))
    assert "     Q.  Where do you live?" in first_page_texts
    assert "     A.  Dallas, Texas." in first_page_texts
    assert '"Dee Ann Whitlock."' in joined
    assert "--for the record" in joined

    # 4. Batch-rename extracted speaker code S1 -> MS. OKAFOR: and S2 -> W
    src_code = sorted(labels.keys())[0]
    ren = client.post(
        f"/api/jobs/{jid}/speakers/batch-rename",
        json={"who": "Jordan Vance", "mapping": {src_code: "MS. OKAFOR:"}},
    )
    assert ren.status_code == 200
    assert ren.json()["labels"][src_code] == "MS. OKAFOR:"

    # 5. Switch Jurisdiction -> Texas (UFM 55) & Proceeding -> Recorded Media (no Q/A, omit Appearances/Index)
    client.patch(
        f"/api/jobs/{jid}",
        json={"who": "Jordan Vance", "patch": {"jurisdiction": "texas_ufm", "proceeding_type": "recorded_media"}},
    )
    pg_rec = client.get(f"/api/jobs/{jid}/pages").json()
    assert pg_rec["lines_per_page"] == 25
    assert pg_rec["first_body_page"] == 2  # Cover Page 1 only; Appearances/Index omitted
    rec_texts = [ln["text"] for ln in pg_rec["pages"][0]["lines"]]
    assert any("(Beginning of recording)" in ln for ln in rec_texts)
    assert not any(ln.startswith("     Q.") or ln.startswith("     Q   ") for ln in rec_texts)

    # 6. Export DOCX with Reporter Author attribution & zero tool fingerprints
    client.put(
        f"/api/jobs/{jid}/front-matter",
        json={
            "who": "Jordan Vance",
            "fields": {"jurisdiction": "texas_ufm", "proceeding_type": "recorded_media", "incident_no": "INC-911-4", "source_device": "BWC Unit 42"},
            "profile": {"full_name": "Jordan Vance", "short_name": "J. Vance", "csr": "9981", "expires": "12/31/2027", "title": "Certified Transcriber"},
        },
    )
    exp = client.get(f"/api/jobs/{jid}/export/docx")
    assert exp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exp.content)) as z:
        core_xml = z.read("docProps/core.xml").decode("utf-8", "ignore")
        assert "<dc:creator>Jordan Vance</dc:creator>" in core_xml
        for xml_name in z.namelist():
            if xml_name.endswith(".xml"):
                lowered = z.read(xml_name).decode("utf-8", "ignore").lower()
                for forbidden in ("verikat", "chromium", "electron", "puppeteer", "python-docx", "libreoffice"):
                    assert forbidden not in lowered, f"Forbidden string {forbidden!r} found in {xml_name}"


def test_srt_and_rtf_rough_draft_extraction():
    srt_bytes = (
        "1\n00:00:01,000 --> 00:00:04,500\nSPEAKER_01: Dispatch, Unit 14 responding.\n\n"
        "2\n00:00:05,000 --> 00:00:08,000\nSPEAKER_02: Copy, Unit 14.\n"
    ).encode("utf-8")
    srt_txt = smart_draft.extract_text_from_upload("bodycam.srt", srt_bytes)
    assert "SPEAKER_01: Dispatch, Unit 14 responding." in srt_txt
    assert "-->" not in srt_txt

    rtf_bytes = (
        rb"{\rtf1\ansi\deff0 Speaker 1: Calling Cause Number 99017-B.\par Speaker 2: Ready, Your Honor.\par}"
    )
    rtf_txt = smart_draft.extract_text_from_upload("hearing.rtf", rtf_bytes)
    assert "Speaker 1: Calling Cause Number 99017-B." in rtf_txt
    assert "Speaker 2: Ready, Your Honor." in rtf_txt
