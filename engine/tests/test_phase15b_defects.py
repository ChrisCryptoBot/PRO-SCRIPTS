import dataclasses
import os
import pytest
from fastapi.testclient import TestClient

from pro_scripts import exports, items as items_mod, jobs
from pro_scripts.config import load_settings
from pro_scripts.parts import parts_hash
from pro_scripts.store import JobFiles, read_json, write_json
from test_gate_four_states import _setup_cleared_job


def test_defect2_overrides_enabled_and_disabled_exports_and_summary(sample_job, tmp_path):
    """DEFECT 2 tests:
    a) With overrides enabled and a valid override logged, the export (TXT, RTF, DOCX, PDF)
       of the current built job is NOT marked and the job summary says ready.
    b) With overrides disabled, the same job's exports ARE marked and the summary says not ready.
    c) Both a) and b) call the real export and summary code paths, not gate() directly.
    """
    files, enabled_settings = _setup_cleared_job(sample_job, tmp_path)

    # Attach dummy built PDF so LibreOffice is not required for the PDF export check
    from pro_scripts import draftmark
    v1_dir = os.path.join(files.deliverables, "v1")
    pdf_path = os.path.join(v1_dir, "transcript.pdf")
    with open(pdf_path, "wb") as f:
        f.write(draftmark._overlay_pdf(612.0, 792.0))
    m_path = os.path.join(v1_dir, "manifest.json")
    m = read_json(m_path)
    m["pdf"] = os.path.relpath(pdf_path, files.dir)
    write_json(m_path, m)

    # 1. Add one pending inaudible item (flagged row)
    data = items_mod.load(files)
    data["items"].append({
        "id": "INA-901",
        "kind": "inaudible",
        "key": "ina|1|0",
        "status": "pending",
        "proposal": None,
    })
    items_mod.save(files, data)

    # 2. Log a valid override
    jobs.override_gate(
        enabled_settings,
        sample_job,
        "inaudible",
        "Confirmed inaudible with audio; cannot be recovered.",
        "Riley",
    )

    # --- (a) With overrides ENABLED ---
    # Real summary path
    sum_en = jobs.summary(sample_job, settings=enabled_settings)
    assert sum_en["gate"]["ready"] is True
    assert sum_en["workflow_status"] == "ready_for_proofreading"

    # Real exports paths (TXT, RTF, DOCX, PDF)
    txt_b, txt_name = exports.export_txt(sample_job, settings=enabled_settings)
    assert not txt_name.endswith("_DRAFT.txt")
    assert b"*** DRAFT: NOT CERTIFIED ***" not in txt_b

    rtf_b, rtf_name = exports.export_rtf(sample_job, settings=enabled_settings)
    assert not rtf_name.endswith("_DRAFT.rtf")
    assert b"*** DRAFT: NOT CERTIFIED ***" not in rtf_b

    docx_b, docx_name = exports.export_docx(sample_job, settings=enabled_settings)
    assert not docx_name.endswith("_DRAFT.docx")

    pdf_b, pdf_name = exports.export_pdf(sample_job, settings=enabled_settings)
    assert not pdf_name.endswith("_DRAFT.pdf")

    # --- (b) With overrides DISABLED ---
    disabled_settings = dataclasses.replace(enabled_settings, allow_gate_overrides=False)

    # Real summary path
    sum_dis = jobs.summary(sample_job, settings=disabled_settings)
    assert sum_dis["gate"]["ready"] is False
    assert sum_dis["workflow_status"] != "ready_for_proofreading"

    # Real exports paths (TXT, RTF, DOCX, PDF)
    txt_b_dis, txt_name_dis = exports.export_txt(sample_job, settings=disabled_settings)
    assert "_DRAFT.txt" in txt_name_dis
    assert b"*** DRAFT: NOT CERTIFIED ***" in txt_b_dis

    rtf_b_dis, rtf_name_dis = exports.export_rtf(sample_job, settings=disabled_settings)
    assert "_DRAFT.rtf" in rtf_name_dis
    assert b"*** DRAFT: NOT CERTIFIED ***" in rtf_b_dis

    docx_b_dis, docx_name_dis = exports.export_docx(sample_job, settings=disabled_settings)
    assert "_DRAFT.docx" in docx_name_dis

    pdf_b_dis, pdf_name_dis = exports.export_pdf(sample_job, settings=disabled_settings)
    assert "_DRAFT.pdf" in pdf_name_dis


def test_defect3_builder_missing_returns_plain_sentence_error(sample_job, tmp_path, monkeypatch):
    """DEFECT 3 test:
    When the transcript builder cannot be loaded, the API must return a one-plain-sentence error:
    "The transcript builder could not be found on this PC; check Settings."
    not a bare "Internal Server Error", with detail in the logs.
    """
    import pro_scripts.app as app_mod
    from pro_scripts.app import app

    empty_cr = tmp_path / "empty_cr"
    empty_cr.mkdir()

    bad_settings = dataclasses.replace(load_settings(), court_reporting_root=str(empty_cr))
    monkeypatch.setattr(app_mod, "S", bad_settings)

    # Ensure builder is loaded via bad_settings
    client = TestClient(app)
    job_id = JobFiles(sample_job).pipeline_job()["job_id"]
    app_mod.REG.add(job_id, sample_job, "created")
    resp = client.get(f"/api/jobs/{job_id}/pages")

    assert resp.status_code == 500
    data = resp.json()
    assert data["detail"] == "The transcript builder could not be found on this PC; check Settings."
    assert data["error"] == "The transcript builder could not be found on this PC; check Settings."
