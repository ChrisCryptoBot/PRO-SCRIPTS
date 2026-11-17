"""Tests for the DRAFT: NOT CERTIFIED export marker (M-2).

Any transcript export (TXT, RTF, DOCX, PDF) leaving the app from an uncleared job must carry
the "DRAFT: NOT CERTIFIED" marker and "_DRAFT" filename suffix.
Cleared exports (every gate checklist item passed or overridden) must leave clean without markers.
Fictional fixtures only.
"""
import io
import os
import docx
from pypdf import PdfReader
import pytest

from pro_scripts import draftmark, exports, jobs
from pro_scripts.store import JobFiles, write_json


def _fake_build(sample_job, marker="FICTIONAL COURT TEST TRANSCRIPT"):
    files = JobFiles(sample_job)
    vdir = os.path.join(files.deliverables, "v1")
    os.makedirs(vdir, exist_ok=True)
    path = os.path.join(vdir, "transcript.docx")
    d = docx.Document()
    d.add_paragraph(marker)
    d.add_paragraph("           THE COURT:  This is on the record.")
    d.save(path)
    write_json(os.path.join(vdir, "manifest.json"), {
        "version": 1, "docx": os.path.relpath(path, files.dir), "pdf": None, "pages": 1,
        "inputs_sha256": jobs._inputs_hash(files), "parts_sha256": "x", "delivered": []
    })
    return files, path


def test_draft_name_helper():
    assert draftmark.draft_name("State_v_Doe.docx") == "State_v_Doe_DRAFT.docx"
    assert draftmark.draft_name("transcript.pdf") == "transcript_DRAFT.pdf"
    assert draftmark.draft_name("noext") == "noext_DRAFT"


def test_mark_lines_adds_header_and_footer():
    lines = ["Line 1", "Line 2"]
    marked = draftmark.mark_lines(lines)
    assert marked[0] == "*** DRAFT: NOT CERTIFIED ***"
    assert marked[1] == ""
    assert marked[2:4] == lines
    assert marked[4] == ""
    assert marked[5] == "*** DRAFT: NOT CERTIFIED ***"


def test_mark_docx_adds_red_header_to_sections():
    doc = docx.Document()
    doc.add_paragraph("Some body text.")
    marked_doc = draftmark.mark_document(doc)
    found = False
    for sec in marked_doc.sections:
        for p in sec.header.paragraphs:
            if "DRAFT: NOT CERTIFIED" in p.text:
                found = True
                assert p.runs[0].bold is True
                assert p.runs[0].font.name == "Courier New"
                # Color is RGB(0xC0, 0x00, 0x00)
                rgb = p.runs[0].font.color.rgb
                assert (rgb[0], rgb[1], rgb[2]) == (192, 0, 0)
    assert found


def test_uncleared_export_txt_and_rtf_contain_draft_marker(sample_job, settings):
    # Job is uncleared by default
    txt, name = exports.export_txt(sample_job, settings)
    txt_str = txt.decode("utf-8")
    assert "*** DRAFT: NOT CERTIFIED ***" in txt_str
    assert name.endswith("_DRAFT.txt")

    rtf, name = exports.export_rtf(sample_job, settings)
    assert b"DRAFT: NOT CERTIFIED" in rtf
    assert name.endswith("_DRAFT.rtf")


def test_cleared_export_txt_and_rtf_are_unmarked(sample_job, settings, monkeypatch):
    _fake_build(sample_job)
    monkeypatch.setattr(exports, "_cleared", lambda jp, settings: True)
    txt, name = exports.export_txt(sample_job, settings)
    txt_str = txt.decode("utf-8")
    assert "DRAFT: NOT CERTIFIED" not in txt_str
    assert not name.endswith("_DRAFT.txt")

    rtf, name = exports.export_rtf(sample_job, settings)
    assert b"DRAFT: NOT CERTIFIED" not in rtf
    assert not name.endswith("_DRAFT.rtf")


def test_uncleared_built_docx_is_marked_on_export(sample_job, settings):
    files, path = _fake_build(sample_job)
    data, name = exports.export_docx(sample_job, settings)
    assert name.endswith("_DRAFT.docx")
    d = docx.Document(io.BytesIO(data))
    headers = [p.text for sec in d.sections for p in sec.header.paragraphs]
    assert any("DRAFT: NOT CERTIFIED" in h for h in headers)

    # But the file on disk was NOT altered
    clean_disk_doc = docx.Document(path)
    disk_headers = [p.text for sec in clean_disk_doc.sections for p in sec.header.paragraphs]
    assert not any("DRAFT: NOT CERTIFIED" in h for h in disk_headers)


def test_cleared_built_docx_leaves_clean(sample_job, settings, monkeypatch):
    files, path = _fake_build(sample_job)
    monkeypatch.setattr(exports, "_cleared", lambda jp, settings: True)
    data, name = exports.export_docx(sample_job, settings)
    assert not name.endswith("_DRAFT.docx")
    assert name.endswith(".docx")
    assert data == open(path, "rb").read()


def test_mark_pdf_bytes_overlays_draft_text():
    # Generate a minimal valid PDF using draftmark._overlay_pdf
    raw_pdf = draftmark._overlay_pdf(612.0, 792.0)
    reader_before = PdfReader(io.BytesIO(raw_pdf))
    assert len(reader_before.pages) == 1

    marked = draftmark.mark_pdf_bytes(raw_pdf)
    reader_after = PdfReader(io.BytesIO(marked))
    assert len(reader_after.pages) == 1
    # Check title / metadata and verify producer/creator scrubbing
    assert reader_after.metadata.title == "DRAFT: NOT CERTIFIED"
    assert not reader_after.metadata.producer
    assert not reader_after.metadata.creator


def test_mark_deliverable_helper():
    raw_docx = io.BytesIO()
    docx.Document().save(raw_docx)
    b_docx = raw_docx.getvalue()

    marked_docx, name_docx = exports.mark_deliverable(b_docx, "hearing.docx")
    assert name_docx == "hearing_DRAFT.docx"
    assert marked_docx != b_docx

    # Non-docx/pdf files are returned unchanged
    other_bytes = b"some plain data"
    out, name = exports.mark_deliverable(other_bytes, "notes.txt")
    assert out == other_bytes
    assert name == "notes.txt"
