"""Downloads from the Jobs list must be the transcript that was built (Texas UFM court hearing), not a
second rendering with a different cover.  Fictional fixture only."""
import os

import docx

from pro_scripts import exports, jobs
from pro_scripts.store import JobFiles, write_json


def _fake_build(sample_job, marker="BUILT BY THE UFM BUILDER"):
    files = JobFiles(sample_job)
    vdir = os.path.join(files.deliverables, "v1")
    os.makedirs(vdir, exist_ok=True)
    path = os.path.join(vdir, "x.docx")
    d = docx.Document()
    d.add_paragraph(marker)
    d.add_paragraph("           THE COURT:  Fictional line.")
    d.save(path)
    write_json(os.path.join(vdir, "manifest.json"), {
        "version": 1, "docx": os.path.relpath(path, files.dir), "pdf": None, "pages": 1,
        "inputs_sha256": jobs._inputs_hash(files), "parts_sha256": "x", "delivered": []})
    return files, path


def test_exports_serve_the_current_built_transcript(sample_job, settings, monkeypatch):
    import io
    files, path = _fake_build(sample_job)
    # 1. Uncleared job: serves the built transcript, but carries the DRAFT marker (M-2)
    txt, name = exports.export_txt(sample_job, settings)
    assert "BUILT BY THE UFM BUILDER" in txt.decode("utf-8")
    assert "DRAFT: NOT CERTIFIED" in txt.decode("utf-8")
    assert name.endswith("_DRAFT.txt")
    rtf, name = exports.export_rtf(sample_job, settings)
    assert b"BUILT BY THE UFM BUILDER" in rtf
    assert b"DRAFT: NOT CERTIFIED" in rtf
    assert name.endswith("_DRAFT.rtf")
    data, name = exports.export_docx(sample_job, settings)
    assert name.endswith("_DRAFT.docx")
    d = docx.Document(io.BytesIO(data))
    doc_texts = [p.text for p in d.paragraphs]
    assert any("BUILT BY THE UFM BUILDER" in t for t in doc_texts)
    header_texts = [p.text for sec in d.sections for p in sec.header.paragraphs]
    assert any("DRAFT: NOT CERTIFIED" in t for t in header_texts)

    # 2. Cleared job: serves the exact built file without any draft markings
    monkeypatch.setattr(exports, "_cleared", lambda jp, settings: True)
    txt, name = exports.export_txt(sample_job, settings)
    assert txt.decode("utf-8").startswith("BUILT BY THE UFM BUILDER\r\n")
    assert "DRAFT: NOT CERTIFIED" not in txt.decode("utf-8")
    assert not name.endswith("_DRAFT.txt")
    rtf, name = exports.export_rtf(sample_job, settings)
    assert b"BUILT BY THE UFM BUILDER" in rtf
    assert b"DRAFT: NOT CERTIFIED" not in rtf
    assert not name.endswith("_DRAFT.rtf")
    data, name = exports.export_docx(sample_job, settings)
    assert data == open(path, "rb").read() and name.endswith(".docx") and not name.endswith("_DRAFT.docx")


def test_stale_build_is_not_served_as_current(sample_job, settings):
    files, _ = _fake_build(sample_job)
    part = os.path.join(files.parts_dir(), sorted(os.listdir(files.parts_dir()))[0])
    with open(part, "a", encoding="utf-8") as fh:
        fh.write("\nC: Said after the build was made.\n")       # the draft changed since the build
    assert exports._current_built(sample_job) is None
    txt, _ = exports.export_txt(sample_job, settings)
    assert b"BUILT BY THE UFM BUILDER" not in txt
