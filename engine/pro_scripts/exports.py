"""Multi-format transcript exports (TXT, RTF, DOCX, PDF) driven by the Jurisdiction & Proceeding Type rules engine.

Enforces native CAT typography (12pt Courier New, fixed-baseline grid, 25 or 28 lines/page,
character-column indentation, ASCII punctuation normalization), proceeding-type wrappers,
jurisdiction borders/page numbers, and metadata scrubbing (Author = certifying reporter only).
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET

import docx
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from . import draftmark, jobs as jobs_mod
from .drafts import _asr_segments
from .rules_engine import (
    build_front_and_ending_pages,
    build_metadata_dict,
    get_jurisdiction_rule,
    get_proceeding_rule,
    normalize_punctuation,
    render_body_lines,
)
from .store import JobFiles, read_json

SOFFICE = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
]


def _safe_filename(name: str, fallback: str = "transcript") -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip()).strip("_.")
    return s or fallback


def _reporter_profile(files: JobFiles, pj: dict) -> dict | None:
    fm = read_json(files.p("front_matter.json"), {}) or {}
    prof = fm.get("profile") or pj.get("reporter")
    return prof if isinstance(prof, dict) else None


def _all_export_pages(job_path: str) -> dict:
    """Return full paginated lines (front + body + ending) + rule metadata."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {})
    body = render_body_lines(job_path)
    jr = body["jurisdiction"]
    pr = body["proceeding_type"]
    fm = read_json(files.p("front_matter.json"), {"fields": {}, "profile": None}) or {}
    prof = _reporter_profile(files, pj)

    lines = list(body["lines"])
    if not lines:
        segs = _asr_segments(pj)
        if not segs:
            raise ValueError("No transcript available to export yet. Attach a draft or run Transcribe first.")
        for s in segs:
            txt = normalize_punctuation(re.sub(r"\s+", " ", s.get("text") or "").strip())
            if txt:
                lines.append("          UNIDENTIFIED SPEAKER:  " + txt)

    lpp = int(jr["lines_per_page"])
    w = int(jr["width"])
    wrapper = build_front_and_ending_pages(
        fm.get("fields") or {},
        prof,
        jr["id"],
        pr["id"],
    )
    front_pages = wrapper["front_pages"]
    ending_pages = wrapper["ending_pages"]

    body_padded = list(lines) + [""] * ((-len(lines)) % lpp)
    body_pages = []
    start_pg = len(front_pages) + 1
    for i in range(0, len(body_padded), lpp):
        pg_num = start_pg + (i // lpp)
        body_pages.append({"label": pr["label"], "page": pg_num, "lines": body_padded[i : i + lpp]})

    # Re-build wrapper with known last_body_page for accurate index numbers
    last_body_pg = body_pages[-1]["page"] if body_pages else len(front_pages)
    wrapper = build_front_and_ending_pages(
        fm.get("fields") or {},
        prof,
        jr["id"],
        pr["id"],
        last_body_page=last_body_pg,
    )
    front_pages = wrapper["front_pages"]
    ending_pages = wrapper["ending_pages"]

    all_pages = []
    for p in front_pages:
        all_pages.append({"page": len(all_pages) + 1, "lines": p["lines"]})
    for p in body_pages:
        all_pages.append({"page": len(all_pages) + 1, "lines": p["lines"]})
    for p in ending_pages:
        all_pages.append({"page": len(all_pages) + 1, "lines": p["lines"]})

    return {
        "pj": pj,
        "rec": rec,
        "profile": prof,
        "jurisdiction": jr,
        "proceeding_type": pr,
        "width": w,
        "lines_per_page": lpp,
        "pages": all_pages,
        "body_lines": lines,
    }


def _current_built(job_path: str):
    """The latest built Texas UFM version of a court hearing, if it was built from the CURRENT draft.

    For that case the built file (UFM builder + base template) IS the transcript the reporter certifies,
    so every download must be that file or its text -- not a second, differently laid-out rendering
    (different cover and appearances pages).  Returns (manifest, docx_path, base_name) or None; None means
    nothing is built yet, or the draft changed since the build (then the quick draft export below is used)."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {}) or {}
    if get_jurisdiction_rule(rec.get("jurisdiction") or pj.get("jurisdiction"))["id"] != "texas_ufm":
        return None
    if get_proceeding_rule(rec.get("proceeding_type") or pj.get("proceeding_type"))["id"] != "court_hearing":
        return None
    vs = jobs_mod.versions(files)
    if not vs:
        return None
    m = vs[-1]
    path = os.path.join(files.dir, m["docx"]) if m.get("docx") else None
    if not path or not os.path.exists(path) or m.get("inputs_sha256") != jobs_mod._inputs_hash(files):
        return None
    return m, path, _safe_filename(rec.get("title") or pj.get("case") or pj["job_id"])


def _built_lines(docx_path: str) -> list[str]:
    return [p.text.rstrip() for p in docx.Document(docx_path).paragraphs]


def _cleared(job_path: str, settings) -> bool:
    """True only when every delivery-checklist item is passed or deliberately overridden.  If that cannot be
    worked out, the answer is no: an export that cannot prove it is cleared is marked."""
    try:
        return bool(jobs_mod.gate(job_path, settings=settings)["ready"])
    except Exception:
        return False


def _final(job_path: str, built, settings) -> bool:
    """An export is final (unmarked) only when it IS the current built transcript and the gate is green."""
    if not built:
        return False
    return _cleared(job_path, settings)


def deliverable_is_final(job_path: str, version: int, settings) -> bool:
    """May this built copy leave the app unmarked?  Yes when it was delivered (the gate was green then) or it is the
    newest build and the gate is green now.  Any other copy of an uncleared job is a draft."""
    files = JobFiles(job_path)
    vs = jobs_mod.versions(files)
    m = next((v for v in vs if v.get("version") == version), None)
    if not m:
        return False
    if m.get("delivered"):
        return True
    cleared = _cleared(job_path, settings)
    return version == vs[-1]["version"] and cleared


def mark_deliverable(data: bytes, filename: str) -> tuple[bytes, str]:
    """A marked copy of a built file for an uncleared job (.docx and .pdf; anything else is returned as is)."""
    low = filename.lower()
    if low.endswith(".docx"):
        return draftmark.mark_docx_bytes(data), draftmark.draft_name(filename)
    if low.endswith(".pdf"):
        return draftmark.mark_pdf_bytes(data), draftmark.draft_name(filename)
    return data, filename


def export_txt(job_path: str, settings) -> tuple[bytes, str]:
    built = _current_built(job_path)
    if built:
        _m, path, base = built
        lines = _built_lines(path)
    else:
        bundle = _all_export_pages(job_path)
        pj, rec = bundle["pj"], bundle["rec"]
        base = _safe_filename(rec.get("title") or pj.get("case") or pj["job_id"])
        lines = [normalize_punctuation(ln) for pg in bundle["pages"] for ln in pg["lines"]]
    if not _final(job_path, built, settings=settings):
        lines, base = draftmark.mark_lines(lines), base + draftmark.DRAFT_SUFFIX
    return ("\r\n".join(lines) + "\r\n").encode("utf-8"), f"{base}.txt"


def _rtf_escape(s: str) -> str:
    buf = []
    for ch in s:
        o = ord(ch)
        if ch in ("\\", "{", "}"):
            buf.append("\\" + ch)
        elif 32 <= o < 127:
            buf.append(ch)
        elif ch == "\t":
            buf.append("\\tab ")
        else:
            val = o if o < 32768 else o - 65536
            buf.append(f"\\u{val}?")
    return "".join(buf)


def export_rtf(job_path: str, settings) -> tuple[bytes, str]:
    built = _current_built(job_path)
    if built:
        _m, path, base = built
        all_lines = _built_lines(path)
    else:
        bundle = _all_export_pages(job_path)
        pj, rec = bundle["pj"], bundle["rec"]
        base = _safe_filename(rec.get("title") or pj.get("case") or pj["job_id"])
        all_lines = [normalize_punctuation(ln) for pg in bundle["pages"] for ln in pg["lines"]]
    if not _final(job_path, built, settings=settings):
        all_lines, base = draftmark.mark_lines(all_lines), base + draftmark.DRAFT_SUFFIX
    header = (
        r"{\rtf1\ansi\ansicpg1252\deff0"
        r"{\fonttbl{\f0\fmodern\fcharset0 Courier New;}}"
        r"\margl1440\margr1440\margt1440\margb1440"
        r"\f0\fs24\sl480\slmult1 "
    )
    body_parts = [_rtf_escape(ln) + r"\par" + "\r\n" for ln in all_lines]
    rtf = header + "\r\n" + "".join(body_parts) + "}"
    return rtf.encode("ascii"), f"{base}.rtf"


def _apply_jurisdiction_header_footer(doc: docx.Document, jr: dict) -> None:
    """Attach native Word margin line numbering, header border rules, and page numbers."""
    sec = doc.sections[0]
    sec.page_width = Inches(8.5)
    sec.page_height = Inches(11.0)
    sec.top_margin = Inches(1.0)
    sec.bottom_margin = Inches(0.65 if jr["lines_per_page"] == 28 else 0.75)
    sec.left_margin = Inches(1.75)
    sec.right_margin = Inches(0.6)
    sec.header_distance = Inches(0.45)
    sec.footer_distance = Inches(0.45)

    # Enable native Word left-margin line numbering (1-25 or 1-28, restart every page)
    sect_pr = sec._sectPr
    for old in sect_pr.findall(qn("w:lnNumType")):
        sect_pr.remove(old)
    ln_num = OxmlElement("w:lnNumType")
    ln_num.set(qn("w:countBy"), "1")
    ln_num.set(qn("w:restart"), "newPage")
    ln_num.set(qn("w:distance"), "360")
    sect_pr.append(ln_num)

    border_kind = jr.get("border", "box_4sided")
    pg_pos = jr.get("page_number_pos", "top_right_outside")

    # Apply border rule using section pgBorders so it matches cleanly in Word & LibreOffice
    for old in sect_pr.findall(qn("w:pgBorders")):
        sect_pr.remove(old)
    pg_bdr = OxmlElement("w:pgBorders")
    pg_bdr.set(qn("w:offsetFrom"), "text")
    if border_kind == "box_4sided":
        for side in ("top", "left", "bottom", "right"):
            el = OxmlElement(f"w:{side}")
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), "8")
            el.set(qn("w:space"), "10")
            el.set(qn("w:color"), "000000")
            pg_bdr.append(el)
    elif border_kind == "double_left_single_right":
        left = OxmlElement("w:left")
        left.set(qn("w:val"), "double")
        left.set(qn("w:sz"), "6")
        left.set(qn("w:space"), "10")
        left.set(qn("w:color"), "000000")
        right = OxmlElement("w:right")
        right.set(qn("w:val"), "single")
        right.set(qn("w:sz"), "6")
        right.set(qn("w:space"), "10")
        right.set(qn("w:color"), "000000")
        pg_bdr.append(left)
        pg_bdr.append(right)
    else:  # vertical_margins
        for side in ("left", "right"):
            el = OxmlElement(f"w:{side}")
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), "6")
            el.set(qn("w:space"), "10")
            el.set(qn("w:color"), "000000")
            pg_bdr.append(el)
    sect_pr.append(pg_bdr)

    def _add_page_field(paragraph) -> None:
        ppr = paragraph._p.get_or_add_pPr()
        sup = OxmlElement("w:suppressLineNumbers")
        ppr.append(sup)
        run_b = paragraph.add_run()
        run_b.font.name = "Courier New"
        run_b.font.size = Pt(12)
        run_b._r.append(OxmlElement("w:fldChar"))
        run_b._r[-1].set(qn("w:fldCharType"), "begin")
        instr = OxmlElement("w:instrText")
        instr.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        instr.text = "PAGE"
        run_b._r.append(instr)
        sep = OxmlElement("w:fldChar")
        sep.set(qn("w:fldCharType"), "separate")
        run_b._r.append(sep)
        end = OxmlElement("w:fldChar")
        end.set(qn("w:fldCharType"), "end")
        run_b._r.append(end)

    sec.header.is_linked_to_previous = False
    sec.footer.is_linked_to_previous = False
    hp = sec.header.paragraphs[0]
    hp.text = ""
    fp = sec.footer.paragraphs[0]
    fp.text = ""
    if pg_pos == "bottom_center":
        fp.alignment = 1  # CENTER
        _add_page_field(fp)
    else:
        hp.alignment = 2  # RIGHT
        _add_page_field(hp)


def _scrub_docx_archive(docx_bytes: bytes, author: str) -> bytes:
    """Scrub all tool signatures in XML metadata and set core author solely to certifying reporter."""
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zin, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name == "docProps/app.xml":
                # Replace LibreOffice / python-docx Application strings with neutral empty element
                app_xml = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                    "<Application></Application></Properties>"
                ).encode("utf-8")
                zout.writestr(name, app_xml)
            else:
                zout.writestr(name, data)
    return buf.getvalue()


def export_docx(job_path: str, settings) -> tuple[bytes, str]:
    built = _current_built(job_path)
    if built:
        _m, path, base = built
        with open(path, "rb") as fh:
            raw = fh.read()
        if _final(job_path, built, settings=settings):
            return raw, f"{base}.docx"
        return draftmark.mark_docx_bytes(raw), f"{base}{draftmark.DRAFT_SUFFIX}.docx"
    files = JobFiles(job_path)
    bundle = _all_export_pages(job_path)
    pj, rec = bundle["pj"], bundle["rec"]
    jr = bundle["jurisdiction"]
    lpp = bundle["lines_per_page"]
    base = _safe_filename(rec.get("title") or pj.get("case") or pj["job_id"])

    d = docx.Document()
    normal = d.styles["Normal"]
    normal.font.name = "Courier New"
    normal.font.size = Pt(12)

    _apply_jurisdiction_header_footer(d, jr)
    base += draftmark.DRAFT_SUFFIX          # a quick-draft rendering is never the certified transcript

    line_twips = 452 if lpp == 28 else 506
    for pg_idx, pg in enumerate(bundle["pages"]):
        for ln_idx, text in enumerate(pg["lines"]):
            p = d.add_paragraph()
            pPr = p._p.get_or_add_pPr()
            if pg_idx > 0 and ln_idx == 0:
                pb = OxmlElement("w:pageBreakBefore")
                pb.set(qn("w:val"), "1")
                pPr.append(pb)
            sp = OxmlElement("w:spacing")
            sp.set(qn("w:before"), "0")
            sp.set(qn("w:after"), "0")
            sp.set(qn("w:line"), str(line_twips))
            sp.set(qn("w:lineRule"), "exact")
            pPr.append(sp)
            run = p.add_run(normalize_punctuation(text))
            run.font.name = "Courier New"
            run.font.size = Pt(12)

    # Set Author solely to certifying reporter's name and clear all other metadata fields
    meta = build_metadata_dict(pj, bundle["profile"])
    cp = d.core_properties
    cp.author = meta["author"]
    cp.comments = ""
    cp.last_modified_by = meta["author"]
    cp.title = ""
    cp.subject = ""
    cp.keywords = ""
    cp.category = ""
    cp.identifier = ""

    raw_buf = io.BytesIO()
    d.save(raw_buf)
    d_marked = draftmark.mark_docx_bytes(raw_buf.getvalue())
    clean_bytes = _scrub_docx_archive(d_marked, meta["author"])
    return clean_bytes, f"{base}.docx"


def export_pdf(job_path: str, settings) -> tuple[bytes, str]:
    """Convert jurisdiction-formatted DOCX to PDF cleanly and scrub all PDF tool metadata."""
    built = _current_built(job_path)
    if built and built[0].get("pdf"):
        m, _path, base = built
        pdf_path = os.path.join(JobFiles(job_path).dir, m["pdf"])
        if os.path.exists(pdf_path):
            with open(pdf_path, "rb") as fh:
                raw = fh.read()
            if _final(job_path, built, settings=settings):
                return raw, f"{base}.pdf"
            return draftmark.mark_pdf_bytes(raw), f"{base}{draftmark.DRAFT_SUFFIX}.pdf"
    docx_bytes, docx_name = export_docx(job_path, settings=settings)      # already marked when the job has not cleared the gate
    base_pdf = os.path.splitext(docx_name)[0] + ".pdf"
    bundle = _all_export_pages(job_path)
    meta = build_metadata_dict(bundle["pj"], bundle["profile"])

    so = next((p for p in SOFFICE if os.path.exists(p)), None)
    if not so:
        raise ValueError("LibreOffice is not installed on this PC to render PDF.")

    tmp = tempfile.mkdtemp(prefix="ps_pdf_")
    try:
        src = os.path.join(tmp, docx_name)
        with open(src, "wb") as f:
            f.write(docx_bytes)
        subprocess.run(
            [so, "--headless", "--convert-to", "pdf", "--outdir", tmp, src],
            check=True,
            timeout=180,
            capture_output=True,
        )
        raw_pdf = os.path.join(tmp, base_pdf)
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(raw_pdf)
        writer = PdfWriter()
        writer.append(reader)
        writer.add_metadata({
            "/Author": meta["author"],
            "/Creator": "",
            "/Producer": "",
            "/Title": "",
            "/Subject": "",
            "/Keywords": "",
        })
        out_buf = io.BytesIO()
        writer.write(out_buf)
        return out_buf.getvalue(), base_pdf
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
