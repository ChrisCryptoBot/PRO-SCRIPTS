"""Dynamic Proceeding Type and Jurisdiction Rules Engine.

Drives page geometry, lines-per-page (25 or 28), character-column CAT indentation,
Q/A punctuation (`Q   `/`A   ` vs `Q.  `/`A.  `), punctuation normalization,
bracket/vertical borders, proceeding-type cover/front/index/ending wrappers,
and metadata scrubbing across live Workspace preview and TXT/RTF/DOCX/PDF exports.
"""
from __future__ import annotations

import datetime as _dt
import os
import re
from typing import Any

from .parts import STRUCTURE, read_parts
from .store import JobFiles, read_json

JURISDICTIONS: dict[str, dict[str, Any]] = {
    "texas_ufm": {
        "id": "texas_ufm",
        "label": "Texas (UFM 55)",
        "lines_per_page": 25,
        "width": 56,
        "border": "box_4sided",
        "qa_periods": False,
        "page_number_pos": "top_right_outside",
        "margin_timestamps_default": False,
    },
    "federal_jcus": {
        "id": "federal_jcus",
        "label": "Federal (JCUS)",
        "lines_per_page": 25,
        "width": 58,
        "border": "double_left_single_right",
        "qa_periods": True,
        "page_number_pos": "top_right_above",
        "margin_timestamps_default": False,
    },
    "california_crc": {
        "id": "california_crc",
        "label": "California (CRC 28-Line)",
        "lines_per_page": 28,
        "width": 58,
        "border": "vertical_margins",
        "qa_periods": True,
        "page_number_pos": "bottom_center",
        "margin_timestamps_default": False,
    },
    "general_other": {
        "id": "general_other",
        "label": "General / Other State",
        "lines_per_page": 25,
        "width": 58,
        "border": "double_left_single_right",
        "qa_periods": True,
        "page_number_pos": "top_right_above",
        "margin_timestamps_default": False,
    },
}

PROCEEDING_TYPES: dict[str, dict[str, Any]] = {
    "court_hearing": {
        "id": "court_hearing",
        "label": "Court Hearing / Trial",
        "cover_title_tx": "REPORTER'S RECORD",
        "cover_title_other": "TRANSCRIPT OF PROCEEDINGS",
        "identifier_label": "CAUSE NO.",
        "has_appearances": True,
        "has_index": True,
        "has_court": True,
        "body_opening": "P-R-O-C-E-E-D-I-N-G-S:",
        "allow_qa": True,
        "ending_pages": ["Official CSR Certificate", "Billing Disclosure"],
    },
    "oral_deposition": {
        "id": "oral_deposition",
        "label": "Oral Deposition",
        "cover_title": "ORAL DEPOSITION OF {witness}",
        "identifier_label": "CAUSE NO.",
        "taken_note": "Taken Pursuant to Notice",
        "has_appearances": True,
        "has_also_present": True,
        "has_index": True,
        "has_court": True,
        "body_opening": "ORAL DEPOSITION",
        "allow_qa": True,
        "ending_pages": ["Witness Signature Page", "Errata Sheet", "Rule 203 Certificate"],
    },
    "euo": {
        "id": "euo",
        "label": "Examination Under Oath (EUO)",
        "cover_title": "EXAMINATION UNDER OATH OF {witness}",
        "identifier_fields": ("Claim No.", "Policy No.", "Date of Loss"),
        "has_appearances": True,
        "has_index": True,
        "has_court": False,
        "body_opening": "EXAMINATION UNDER OATH",
        "allow_qa": True,
        "ending_pages": ["Witness Signature / Errata", "Notary Certificate"],
    },
    "arbitration_admin": {
        "id": "arbitration_admin",
        "label": "Arbitration / Admin Hearing",
        "cover_title": "TRANSCRIPT OF PROCEEDINGS",
        "identifier_label": "DOCKET / AGENCY NO.",
        "has_appearances": True,
        "has_index": True,
        "has_court": False,
        "body_opening": "P-R-O-C-E-E-D-I-N-G-S:",
        "allow_qa": True,
        "ending_pages": ["Reporter / Transcriber Certificate"],
    },
    "recorded_media": {
        "id": "recorded_media",
        "label": "Recorded Media / Bodycam / 911",
        "cover_title": "TRANSCRIPT OF RECORDED AUDIO/VIDEO",
        "identifier_fields": ("File / Incident No.", "Source Device"),
        "has_appearances": False,
        "has_index": False,
        "has_court": False,
        "body_opening": "(Beginning of recording)",
        "allow_qa": False,
        "ending_pages": ["Transcriber's Accuracy Certificate"],
    },
}

DEFAULT_JURISDICTION = "texas_ufm"
DEFAULT_PROCEEDING_TYPE = "court_hearing"


def get_jurisdiction_rule(jurisdiction: str | None) -> dict[str, Any]:
    key = (jurisdiction or DEFAULT_JURISDICTION).strip().lower()
    return dict(JURISDICTIONS.get(key, JURISDICTIONS[DEFAULT_JURISDICTION]))


def get_proceeding_rule(proceeding_type: str | None) -> dict[str, Any]:
    key = (proceeding_type or DEFAULT_PROCEEDING_TYPE).strip().lower()
    return dict(PROCEEDING_TYPES.get(key, PROCEEDING_TYPES[DEFAULT_PROCEEDING_TYPE]))


def resolve_job_rules(pj: dict | None, rec: dict | None = None) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Resolve effective jurisdiction rule, proceeding type rule, and margin_timestamps flag."""
    pj = pj or {}
    rec = rec or {}
    jur = rec.get("jurisdiction") or pj.get("jurisdiction") or DEFAULT_JURISDICTION
    pt = rec.get("proceeding_type") or pj.get("proceeding_type") or DEFAULT_PROCEEDING_TYPE
    jr = get_jurisdiction_rule(jur)
    pr = get_proceeding_rule(pt)
    if "margin_timestamps" in rec:
        ts_on = bool(rec["margin_timestamps"])
    elif "margin_timestamps" in pj:
        ts_on = bool(pj["margin_timestamps"])
    else:
        ts_on = bool(jr["margin_timestamps_default"])
    return jr, pr, ts_on


def normalize_punctuation(text: str) -> str:
    """Convert smart/curly quotes to ASCII straight quotes, em-dashes to '--', and fix common spelling typos."""
    if not text:
        return ""
    s = (
        text.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u201e", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201a", "'")
        .replace("\u2014", "--")
        .replace("\u2013", "--")
        .replace("\u00a0", " ")
    )
    s = re.sub(r"\bExerpted\b", "Excerpted", s)
    s = re.sub(r"\bexerpted\b", "excerpted", s)
    return s


def sentence_spacing(t: str) -> str:
    """Apply canonical two-space sentence breaks after punctuation and colons."""
    t = normalize_punctuation(t)
    t = re.sub(r"\s+", " ", t.strip())
    t = re.sub(r'([.?!]["\')]?) (?=["\'(]?[A-Z0-9])', r"\1  ", t)
    t = re.sub(r'([:]) (?=["\']?[A-Z])', r"\1  ", t)
    t = re.sub(r"\b(Mr|Mrs|Ms|Dr|Jr|Sr|St|Mt|vs)\.  (?=[A-Za-z0-9])", r"\1. ", t)
    t = re.sub(r"\b(No|Nos)\.  (?=\d)", r"\1. ", t)
    return t


def wrap_cat_lines(first: str, text: str, width: int, cont: str = "") -> list[str]:
    """Wrap text onto fixed-width monospace lines starting with `first` and continuing with `cont`."""
    cleaned = sentence_spacing(text)
    if not cleaned:
        return [first.rstrip()]
    toks = re.findall(r"\S+ {1,2}", cleaned + " ")
    lines: list[str] = []
    cur = first
    fresh = True
    for tk in toks:
        if not fresh and len((cur + tk).rstrip()) > width:
            lines.append(cur.rstrip())
            cur = cont
            fresh = True
        cur += tk
        fresh = False
    lines.append(cur.rstrip())
    return lines


def dot_leader(label: str, page: str | int, vol: str | int = "", width: int = 56) -> str:
    """Format an index row with exact monospace dot-leaders so Page and Vol. columns align vertically."""
    label_clean = normalize_punctuation(str(label or "")).strip()
    page_str = str(page)
    vol_str = str(vol).strip()
    if vol_str:
        right = f"{page_str:>5}   {vol_str:>3}"
    else:
        right = f"{page_str:>5}"
    # Reserve 1 space before right-aligned page/vol block
    dots_end = max(12, width - len(right) - 1)
    if len(label_clean) >= dots_end:
        prefix = label_clean[: dots_end - 1] + "."
    else:
        prefix = label_clean + "." * (dots_end - len(label_clean))
    return f"{prefix} {right}".rstrip()


def _ordinal(n: int) -> str:
    n = int(n)
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def _parse_date(s: str | None) -> _dt.date | None:
    if not s:
        return None
    try:
        return _dt.date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def center_line(text: str, width: int = 56) -> str:
    t = normalize_punctuation(text).strip()
    return " " * max(0, (width - len(t)) // 2) + t


def asterisk_divider(width: int = 56) -> str:
    """Full-width classic centered asterisk divider (`* * *` / `***`)."""
    count = min(width, 55)
    return "*" * count


def caption_spine_row(left: str, right: str, width: int = 56) -> str:
    """Classic centered asterisk spine caption row."""
    col = min(27, max(22, (width // 2) - 1))
    l_txt = normalize_punctuation(left or "")[: col - 1]
    r_txt = normalize_punctuation(right or "")
    return f"{l_txt.ljust(col)}*  {r_txt}"[:width]


def build_front_and_ending_pages(
    f: dict[str, Any],
    profile: dict[str, Any] | None,
    jurisdiction: str | None,
    proceeding_type: str | None,
    last_body_page: int | None = None,
    index_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate paginated cover, appearances, index, and ending certificate pages per rules engine."""
    jr = get_jurisdiction_rule(jurisdiction)
    pr = get_proceeding_rule(proceeding_type)
    lpp = int(jr["lines_per_page"])
    w = int(jr["width"])

    def pad_page(lines: list[str]) -> list[str]:
        clean = [normalize_punctuation(ln)[:w] for ln in lines[:lpp]]
        return clean + [""] * (lpp - len(clean))

    witness_name = str(f.get("witness_name") or f.get("defendant") or "[WITNESS]").strip().upper()
    cause = str(f.get("cause") or "[CAUSE NO.]").strip()
    vol = str(f.get("volume") or "1").strip()
    county = str(f.get("county") or "[COUNTY]").strip().upper()
    court_num = str(f.get("court_number") or "").strip()
    hearing_title = str(f.get("hearing_title") or "").strip().upper()
    hd = _parse_date(f.get("hearing_date"))
    date_str = (
        f"{hd.strftime('%B')} {_ordinal(hd.day)}, {hd.year}"
        if hd
        else str(f.get("hearing_date") or "[DATE]")
    )

    if pr["id"] == "court_hearing":
        cover_title = pr["cover_title_tx"] if jr["id"] == "texas_ufm" else pr["cover_title_other"]
    elif "{witness}" in pr.get("cover_title", ""):
        cover_title = pr["cover_title"].format(witness=witness_name)
    else:
        cover_title = pr.get("cover_title", "TRANSCRIPT OF PROCEEDINGS")

    # Page 1: Cover Page with classic asterisk spine + full-width dividers
    cover: list[str] = [""]
    if pr["id"] in ("court_hearing", "oral_deposition"):
        cover.append(center_line(f"CAUSE NO. {cause}", w))
        cover.append(center_line(f"VOLUME {vol}", w))
    elif pr["id"] == "euo":
        cover.append(center_line(f"CLAIM NO. {f.get('claim_no') or cause or '[CLAIM NO.]'}", w))
        cover.append(center_line(f"POLICY NO. {f.get('policy_no') or '[POLICY NO.]'}", w))
        cover.append(center_line(f"DATE OF LOSS: {f.get('date_of_loss') or '[DATE OF LOSS]'}", w))
    elif pr["id"] == "arbitration_admin":
        cover.append(center_line(f"DOCKET / AGENCY NO. {f.get('docket_no') or cause or '[DOCKET NO.]'}", w))
        cover.append(center_line(f"VOLUME {vol}", w))
    elif pr["id"] == "recorded_media":
        cover.append(center_line(f"FILE / INCIDENT NO. {f.get('incident_no') or cause or '[FILE NO.]'}", w))
        cover.append(center_line(f"SOURCE DEVICE: {f.get('source_device') or '[SOURCE DEVICE]'}", w))

    cover.append("")
    if pr.get("has_court"):
        state_side = (f.get("plaintiff_caption") or "IN THE MATTER OF / PLAINTIFF").upper()
        def_side = (f.get("defendant") or "[PARTY / DEFENDANT]").upper()
        if pr["id"] == "court_hearing" and jr["id"] == "texas_ufm" and not f.get("plaintiff_caption"):
            state_side = "THE STATE OF TEXAS"
        court_line = (
            f"{_ordinal(court_num).upper()} JUDICIAL DISTRICT"
            if court_num.isdigit()
            else (court_num.upper() or "IN THE TRIAL COURT")
        )
        cover.append(caption_spine_row(state_side, court_line if pr["id"] == "court_hearing" else "IN THE DISTRICT COURT", w))
        cover.append(caption_spine_row("VS.", f"{county} COUNTY" if county else "", w))
        cover.append(caption_spine_row(def_side, pr.get("taken_note", "") if pr["id"] == "oral_deposition" else "", w))
        cover.append(caption_spine_row("", ")", w))
    else:
        cover.append(center_line(f.get("defendant") or "[MATTER / PARTY]", w))

    cover.append("")
    cover.append(asterisk_divider(w))
    cover.append("")
    cover.append(center_line(cover_title, w))
    if hearing_title and hearing_title not in cover_title:
        cover.append(center_line(hearing_title, w))
    cover.append("")
    cover.append(asterisk_divider(w))
    cover.append("")
    cover.append(center_line(f"Taken / Recorded: {date_str}", w))
    if pr["id"] == "court_hearing" and f.get("judge"):
        cover.append(center_line(f"Honorable {f['judge']}, Presiding", w))
    if pr["id"] == "recorded_media":
        cover.append(center_line("Prepared from Audio/Video Media Recording", w))
    cover = pad_page(cover)

    front_pages: list[dict[str, Any]] = [{"label": "Cover Page", "page": 1, "lines": cover}]

    # Page 2+: Appearances + Index (omitted cleanly for Recorded Media / Bodycam / 911)
    st = f.get("state") or {}
    de = f.get("defense") or {}
    raw_atts = st.get("attorneys")
    if isinstance(raw_atts, str):
        atts = [{"name": s.strip(), "sbot": ""} for s in raw_atts.replace(";", "\n").splitlines() if s.strip()]
    else:
        atts = raw_atts or []

    if pr.get("has_appearances"):
        app_lines: list[str] = [center_line("APPEARANCES", w), ""]
        app_lines.append("FOR PLAINTIFF / STATE / CLAIMANT:" if pr["id"] != "recorded_media" else "")
        for a in atts:
            if a.get("name"):
                app_lines.append(f"     {a['name']}")
            if a.get("sbot"):
                app_lines.append(f"     Bar No. {a['sbot']}")
        for k in ("office", "address", "city_state_zip", "phone"):
            if st.get(k):
                app_lines.append(f"     {st[k]}")
        app_lines.append("")
        app_lines.append("FOR DEFENDANT / RESPONDENT:")
        if de.get("name"):
            app_lines.append(f"     {de['name']}")
        if de.get("sbot"):
            app_lines.append(f"     Bar No. {de['sbot']}")
        for k in ("address", "suite", "city_state_zip", "phone"):
            if de.get(k):
                app_lines.append(f"     {de[k]}")
        raw_also = f.get("also_present")
        also = (
            [ln.strip() for ln in raw_also.splitlines() if ln.strip()]
            if isinstance(raw_also, str)
            else list(raw_also or [])
        )
        if also or pr.get("has_also_present"):
            app_lines.append("")
            app_lines.append("ALSO PRESENT:")
            for item in (also or ["[None listed]"]):
                app_lines.append(f"     {item}")
        front_pages.append({"label": "Appearances", "page": len(front_pages) + 1, "lines": pad_page(app_lines)})

    if pr.get("has_index"):
        if pr["id"] == "court_hearing":
            # Page 3: Chronological Index + Page 4: Exhibit Index (so body opens on Page 5)
            body_start_pg = len(front_pages) + 3
            idx_lines: list[str] = [
                center_line("CHRONOLOGICAL INDEX", w),
                "",
                (f"{date_str}".ljust(w - 11) + " Page   Vol.")[:w],
                dot_leader("Proceedings", body_start_pg, vol, w),
            ]
            for w_row in (index_summary or {}).get("witnesses", []):
                idx_lines.append(dot_leader(f"Witness: {w_row.get('name', '')}", w_row.get("page", "--"), vol, w))
            idx_lines.extend(["", "Witness       DX    CX    RD    RX    VD   Vol."])
            front_pages.append({"label": "Chronological Index", "page": len(front_pages) + 1, "lines": pad_page(idx_lines)})

            ex_lines: list[str] = [
                center_line("EXHIBIT INDEX", w),
                "",
                f"{'No.':<8}{'Description':<34}{'Off':>5} {'Adm':>5}"[:w],
                dot_leader("No exhibits marked unless noted", "--", vol, w),
            ]
            front_pages.append({"label": "Exhibit Index", "page": len(front_pages) + 1, "lines": pad_page(ex_lines)})
        elif pr["id"] in ("oral_deposition", "euo"):
            idx_lines = [
                center_line("INDEX", w),
                "",
                f"{date_str}".ljust(w - 6) + "  Page",
            ]
            examiner = str(de.get("name") or (atts[0].get("name") if atts else "") or "[Attorney]").strip()
            idx_lines.append(dot_leader(f"Examination by {examiner}", len(front_pages) + 2, "", w))
            if pr["id"] == "oral_deposition":
                idx_lines.append(dot_leader("Signature and Changes", (last_body_page or 5) + 1, "", w))
            else:
                idx_lines.append(dot_leader("Witness Signature / Errata", (last_body_page or 5) + 1, "", w))
            idx_lines.append(dot_leader("Exhibits Marked", "--", "", w))
            front_pages.append({"label": "Index", "page": len(front_pages) + 1, "lines": pad_page(idx_lines)})
        else:
            idx_lines = [
                center_line("INDEX", w),
                "",
                f"{date_str}".ljust(w - 6) + "  Page",
                dot_leader("Proceedings", len(front_pages) + 2, vol, w),
                dot_leader("Exhibits", "--", vol, w),
            ]
            front_pages.append({"label": "Index", "page": len(front_pages) + 1, "lines": pad_page(idx_lines)})

    # Ending pages tailored per Proceeding Type
    prof = profile or {}
    rep_name = (prof.get("full_name") or "[CERTIFYING REPORTER NAME]").strip()
    csr_num = (prof.get("csr") or "[CSR #]").strip()
    rep_title = (prof.get("title") or ("Certified Transcriber" if pr["id"] == "recorded_media" else "Certified Shorthand Reporter")).strip()
    cert_date = (f.get("cert") or {}).get("date") or _dt.date.today().isoformat()
    amt = (f.get("cert") or {}).get("amount") or "[____]"
    paid_by = (f.get("cert") or {}).get("paid_by") or "[________]"

    ending_pages: list[dict[str, Any]] = []
    if pr["id"] == "court_hearing":
        cert_lines = [
            center_line("REPORTER'S CERTIFICATE", w),
            "",
            f"THE STATE OF {'TEXAS' if jr['id'] == 'texas_ufm' else '[STATE]'}   *",
            f"COUNTY OF {county}        *",
            "",
            f"     I, {rep_name}, Certified Shorthand",
            "Reporter, hereby certify that the above and",
            "foregoing contains a true and correct",
            "transcription of all proceedings held.",
            "",
            f"     WITNESS MY OFFICIAL HAND on {cert_date}.",
            "",
            f"               /s/ {rep_name}",
            f"               {rep_name}, CSR {csr_num}",
            f"               {rep_title}",
        ]
        disc_lines = [
            center_line("DISCLOSURE", w),
            "",
            f"     I, {rep_name}, certify that the charge",
            f"for the completed record in the amount of ${amt}",
            f"was paid by {paid_by}.",
            "",
            f"               /s/ {rep_name}",
            f"               CSR {csr_num}",
        ]
        ending_pages.append({"label": "Official CSR Certificate", "lines": pad_page(cert_lines)})
        ending_pages.append({"label": "Billing Disclosure", "lines": pad_page(disc_lines)})
    elif pr["id"] == "oral_deposition":
        sig_lines = [
            center_line("CHANGES AND SIGNATURE", w),
            "",
            f"WITNESS NAME: {witness_name}",
            f"DATE OF DEPOSITION: {date_str}",
            "",
            "PAGE   LINE   CHANGE                        REASON",
            "____   ____   ____________________________  __________",
            "____   ____   ____________________________  __________",
            "",
            "     I have read the foregoing deposition and",
            "hereby affix my signature that same is true.",
            "",
            f"               _____________________________",
            f"               {witness_name}",
        ]
        r203_lines = [
            center_line("RULE 203 REPORTER'S CERTIFICATE", w),
            "",
            f"     I, {rep_name}, Certified Shorthand Reporter,",
            f"certify that the witness {witness_name} was duly",
            "sworn and the transcript is a true record.",
            "",
            f"     Transcript submitted on {cert_date}.",
            f"     Fee: ${amt} paid by {paid_by}.",
            "",
            f"               /s/ {rep_name}",
            f"               {rep_name}, CSR {csr_num}",
        ]
        ending_pages.append({"label": "Witness Signature & Errata", "lines": pad_page(sig_lines)})
        ending_pages.append({"label": "Rule 203 Certificate", "lines": pad_page(r203_lines)})
    elif pr["id"] == "euo":
        err_lines = [
            center_line("SIGNATURE AND ERRATA", w),
            "",
            f"INSURED / WITNESS: {witness_name}",
            f"CLAIM NO.: {f.get('claim_no') or cause}",
            "",
            "PAGE   LINE   CORRECTION",
            "____   ____   ______________________________________",
            "",
            "               _____________________________",
            f"               {witness_name}",
        ]
        notary_lines = [
            center_line("NOTARY & REPORTER CERTIFICATE", w),
            "",
            f"     Subscribed and sworn before me on {cert_date}.",
            "",
            f"               /s/ {rep_name}",
            f"               {rep_title} / Notary Public",
        ]
        ending_pages.append({"label": "Witness Signature / Errata", "lines": pad_page(err_lines)})
        ending_pages.append({"label": "Notary Certificate", "lines": pad_page(notary_lines)})
    elif pr["id"] == "arbitration_admin":
        arb_lines = [
            center_line("REPORTER / TRANSCRIBER CERTIFICATE", w),
            "",
            f"     I, {rep_name}, certify that the foregoing",
            "hearing transcript is a true and accurate record",
            f"of the proceedings held on {date_str}.",
            "",
            f"               /s/ {rep_name}",
            f"               {rep_title}",
        ]
        ending_pages.append({"label": "Reporter / Transcriber Certificate", "lines": pad_page(arb_lines)})
    else:  # recorded_media
        acc_lines = [
            center_line("TRANSCRIBER'S ACCURACY CERTIFICATE", w),
            "",
            f"     I, {rep_name}, certify that the foregoing is",
            "a true and accurate verbatim transcription to the",
            "best of my ability from the recorded media file.",
            "",
            f"     Dated: {cert_date}",
            f"               /s/ {rep_name}",
            f"               {rep_title}",
        ]
        ending_pages.append({"label": "Transcriber's Accuracy Certificate", "lines": pad_page(acc_lines)})

    return {
        "jurisdiction": jr,
        "proceeding_type": pr,
        "front_pages": front_pages,
        "ending_pages": ending_pages,
    }


def render_body_lines(job_path: str) -> dict[str, Any]:
    """Render transcript body lines using active Jurisdiction & Proceeding Type rules."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {})
    jr, pr, ts_on = resolve_job_rules(pj, rec)

    width = int(jr["width"])
    qa_periods = bool(jr["qa_periods"])
    q_prefix = "     Q.  " if qa_periods else "     Q   "
    a_prefix = "     A.  " if qa_periods else "     A   "
    allow_qa = bool(pr.get("allow_qa", True))

    labels = {
        "C": "THE COURT:",
        "W": "THE WITNESS:",
        "D": "THE DEFENDANT:",
        "U": "UNIDENTIFIED SPEAKER:",
        "K": "THE CLERK:",
        "R": "THE REPORTER:",
        "BF": "THE BAILIFF:",
        "V": "VENIREPERSON:",
    }
    labels.update(pj.get("labels") or {})

    parts = read_parts(files.parts_dir())
    al_map: dict[str, dict] = {}
    al_file = os.path.join(files.work_dir(), "alignment.json")
    if ts_on and os.path.exists(al_file):
        for u in (read_json(al_file) or []):
            if u.get("id"):
                al_map[u["id"]] = u

    out: list[str] = []
    owner: list[str | None] = []
    srcmap: dict[str, int] = {}

    def emit(wrapped: list[str], src_id: str | None) -> None:
        for idx, line in enumerate(wrapped):
            out.append(line[:width])
            owner.append(src_id)
            if idx == 0 and src_id and src_id not in srcmap:
                srcmap[src_id] = len(out) - 1

    # Add proceeding-appropriate opening header if part01 doesn't already start with N: P-R-O... / Beginning
    first_texts = " ".join(p["text"].upper() for p in parts[:4]) if parts else ""
    if parts:
        if pr["id"] == "recorded_media" and "BEGINNING OF RECORDING" not in first_texts:
            emit(["               (Beginning of recording)", ""], None)
        elif pr["id"] in ("oral_deposition", "euo") and "WITNESS SWORN" not in first_texts and "STIPULAT" not in first_texts:
            emit(["               (Witness duly sworn per stipulation)", ""], None)

    for p in parts:
        k = p["code"]
        t = normalize_punctuation(p["text"])
        src_id = p["id"]
        if k in ("MARK", "WIT", "SW"):
            continue
        # If recorded media (pure speaker colloquy only), skip P-R-O-C-E-E-D-I-N-G-S / BY headings and map Q/A -> speakers
        if pr["id"] == "recorded_media":
            if k == "N" and "P-R-O-C-E-E-D-I-N-G-S" in t.upper():
                continue
            if k in ("Q", "A"):
                fallback_spk = "Q. (EXAMINER):" if k == "Q" else "THE WITNESS:"
                k_prefix = " " * 10 + (labels.get("U", "SPEAKER:") if k == "Q" else labels.get("W", "SPEAKER 2:")) + "  "
                emit(wrap_cat_lines(k_prefix, t, width, cont=""), src_id)
                continue

        # In depositions/EUOs, avoid emitting THE COURT: if mistakenly auto-labeled
        if pr["id"] in ("oral_deposition", "euo") and k == "C":
            lab = "COUNSEL:"
            emit(wrap_cat_lines(" " * 10 + lab + "  ", t, width, cont=""), src_id)
            continue

        if k == "Q" and allow_qa:
            emit(wrap_cat_lines(q_prefix, t, width, cont=""), src_id)
        elif k == "A" and allow_qa:
            emit(wrap_cat_lines(a_prefix, t, width, cont=""), src_id)
        elif k == "+":
            emit(wrap_cat_lines("", t, width, cont=""), src_id)
        elif k == "P":
            # Parentheticals: col 16 (15 leading spaces), wrap at col 16
            emit(wrap_cat_lines(" " * 15, t, width, cont=" " * 15), src_id)
        elif k == "X":
            emit([" " * 15 + t.strip()], src_id)
        elif k in ("B", "N"):
            emit([t], src_id)
        elif k == "S":
            emit([" " * 15 + "(Witness sworn)"], src_id)
        elif k in ("EO", "EA", "DEO", "DEA"):
            kind = "offered" if k in ("EO", "DEO") else "admitted"
            emit(wrap_cat_lines(" " * 15, f"(Exhibit {t} {kind})", width, cont=" " * 15), src_id)
        elif k not in STRUCTURE:
            lab = labels.get(k, f"{k}:")
            if not lab.endswith(":"):
                lab += ":"
            # Colloquy: col 11 (10 leading spaces), wrap to col 0
            emit(wrap_cat_lines(" " * 10 + lab + "  ", t, width, cont=""), src_id)

    return {
        "lines": out,
        "owner": owner,
        "srcmap": srcmap,
        "jurisdiction": jr,
        "proceeding_type": pr,
        "margin_timestamps": ts_on,
    }


def build_metadata_dict(pj: dict | None = None, profile: dict | None = None) -> dict[str, str]:
    """Return clean metadata with zero tool fingerprints and Author set solely to certifying reporter."""
    author = ""
    if profile and isinstance(profile, dict):
        author = str(profile.get("full_name") or "").strip()
    if not author and pj and isinstance(pj, dict):
        author = str((pj.get("reporter") or {}).get("full_name") or "").strip()
    return {
        "author": author,
        "creator": "",
        "producer": "",
        "title": "",
        "subject": "",
        "keywords": "",
        "comments": "",
        "category": "",
        "identifier": "",
    }
