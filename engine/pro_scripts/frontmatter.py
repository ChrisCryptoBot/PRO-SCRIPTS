"""Front matter, appearances and certificate as structured fields (G-23).

The builder fills the base template by paragraph index (job.json "front" / "cert"; field map in
UFM_HEARING_BUILDER/README.md).  This module turns form fields into those exact lines: centered
cover lines, the "*" caption column, the fixed appearance slots, the certificate and the reporter
identity.  It never wraps across template lines (the lines around each slot are fixed text), so a
value that does not fit is reported as a problem instead of being squeezed.
"""
import datetime as _dt

from . import audit
from .rules_engine import (
    DEFAULT_JURISDICTION,
    DEFAULT_PROCEEDING_TYPE,
    build_front_and_ending_pages,
    get_jurisdiction_rule,
    get_proceeding_rule,
)
from .store import JobFiles, read_json, write_json

W = 55          # UFM maximum line length
BOX = 53        # width the cover lines are centered in (the ***** rule is 53 wide)
CAPTION_COL = 27
INDENT_SIG = " " * 15


def ordinal(n):
    n = int(n)
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return "%d%s" % (n, suf)


def center(text):
    return " " * max(0, (BOX - len(text)) // 2) + text


def caption(left, right):
    return left.ljust(CAPTION_COL) + "*  " + right


def _date(s):
    return _dt.date.fromisoformat(s) if s else None


def build_lines(f, profile=None):
    """f: cause, volume, court_number (e.g. 188), county, city, zip, defendant, hearing_title,
          hearing_date (YYYY-MM-DD), judge, state {attorneys:[{name,sbot}], title, office, address,
          city_state_zip, phone}, defense {name, sbot, address, suite, city_state_zip, phone},
          also_present [lines], cert {date, amount, paid_by}
    profile (reporter): full_name, short_name, csr, expires, title
    -> {"front": {idx: line}, "cert": {idx: line}, "problems": [...]}"""
    front, cert, problems = {}, {}, []

    def put(d, idx, text, label):
        if text is None:
            return
        if len(text) > W:
            problems.append({"field": label, "slot": idx, "message": "%s is too long for its line (%d of %d characters)"
                             % (label, len(text), W), "text": text})
        d[str(idx)] = text

    if f.get("cause"):
        put(front, 1, center("CAUSE NO. %s" % f["cause"]), "Cause number")
    if f.get("volume"):
        put(front, 2, center("VOLUME %s" % f["volume"]), "Volume")
    if f.get("court_number"):
        put(front, 6, caption("VS.", "%s JUDICIAL DISTRICT" % ordinal(f["court_number"]).upper()), "Court")
    if f.get("defendant") or f.get("county"):
        d = (f.get("defendant") or "").upper()
        if len(d) >= CAPTION_COL:
            problems.append({"field": "Defendant", "slot": 9, "message": "defendant name is too long for the caption column"})
        put(front, 9, caption(d, "%s COUNTY, TEXAS" % (f.get("county") or "").upper()), "Defendant / county")
    if f.get("hearing_title"):
        put(front, 11, center(f["hearing_title"].upper()), "Hearing title")
    if f.get("defendant"):
        put(front, 13, center(f["defendant"].upper()), "Defendant")
    hd = _date(f.get("hearing_date"))
    if hd:
        put(front, 17, "     On the %s day of %s %d, the" % (ordinal(hd.day), hd.strftime("%B"), hd.year), "Hearing date")
    if f.get("judge"):
        put(front, 20, "Honorable %s, Presiding, held in the" % f["judge"], "Judge")
    if f.get("court_number") and f.get("city"):
        put(front, 21, "%s Judicial District Court in %s, %s" % (ordinal(f["court_number"]), f["city"], f.get("county") or ""),
            "Court / city / county")

    st = f.get("state") or {}
    raw_atts = st.get("attorneys")
    if isinstance(raw_atts, str):
        atts = [{"name": s.strip(), "sbot": ""} for s in raw_atts.replace(";", "\n").splitlines() if s.strip()]
    else:
        atts = raw_atts or []
    if atts:
        put(front, 27, atts[0].get("name"), "State attorney 1")
        put(front, 28, atts[1].get("name") if len(atts) > 1 else "", "State attorney 2")
        if len(atts) > 2:
            problems.append({"field": "State attorneys", "slot": 28, "message": "the template has room for two State attorneys"})
        sb = "; ".join(a["sbot"] for a in atts[:2] if a.get("sbot"))
        put(front, 31, "SBOT: %s" % (sb or "[________]"), "State SBOT")
    for idx, key, label in ((29, "title", "State title"), (30, "office", "State office"), (32, "address", "State address"),
                            (33, "city_state_zip", "State city/ZIP"), (34, "phone", "State phone")):
        if key in st:
            put(front, idx, ("Telephone: %s" % st[key]) if key == "phone" else st[key], label)
    de = f.get("defense") or {}
    for idx, key, label in ((37, "name", "Defense attorney"), (38, "sbot", "Defense SBOT"), (39, "address", "Defense address"),
                            (40, "suite", "Defense suite"), (41, "city_state_zip", "Defense city/ZIP"), (42, "phone", "Defense phone")):
        if key in de:
            v = de[key] or ""
            v = ("SBOT: %s" % (v or "[________]")) if key == "sbot" else ("Telephone: %s" % v) if key == "phone" else v
            put(front, idx, v, label)
    raw_also = f.get("also_present")
    if isinstance(raw_also, str):
        also = [ln.strip() for ln in raw_also.splitlines() if ln.strip()]
    else:
        also = raw_also or []
    if len(also) > 7:
        problems.append({"field": "Also present", "slot": 43, "message": "only 7 free appearance lines (43-49)"})
    for i, line in enumerate(also[:7]):
        put(front, 43 + i, line, "Also present line %d" % (i + 1))

    c = f.get("cert") or {}
    cd = _date(c.get("date"))
    if cd:
        put(cert, 115, "     WITNESS MY OFFICIAL HAND this %s day of" % ordinal(cd.day), "Certificate date")
        amt = c.get("amount")
        put(cert, 116, "%s, %d.  The transcript in the amount of $ %s" % (cd.strftime("%B"), cd.year,
                                                                        ("%.2f" % amt) if isinstance(amt, (int, float)) else "[____]"),
            "Certificate amount")
    if c.get("paid_by"):
        put(cert, 117, "was paid by %s." % c["paid_by"], "Paid by")
    if f.get("court_number"):
        for idx in (123, 140):
            put(cert, idx, INDENT_SIG + "%s Judicial District Court" % ordinal(f["court_number"]), "Court (signature)")
    if f.get("city"):
        for idx in (124, 141):
            put(cert, idx, INDENT_SIG + "%s, Texas %s" % (f["city"], f.get("zip") or ""), "City (signature)")
    if profile and profile.get("full_name"):
        p = profile
        put(cert, 101, "     I, %s, Certified Shorthand" % p["full_name"], "Reporter name")
        put(cert, 128, "     I, %s, certify that I was" % p["full_name"], "Reporter name (disclosure)")
        for base in (119, 136):
            put(cert, base, INDENT_SIG + "/s/ %s" % p["full_name"], "Signature")
            put(cert, base + 1, INDENT_SIG + "%s, Texas CSR %s" % (p.get("short_name") or p["full_name"], p.get("csr", "")), "CSR line")
            put(cert, base + 2, INDENT_SIG + "Expiration date: %s" % p.get("expires", ""), "CSR expiration")
            put(cert, base + 3, INDENT_SIG + (p.get("title") or "Official Court Reporter"), "Reporter title")
    jur_id = get_jurisdiction_rule(f.get("jurisdiction"))["id"]
    pt_id = get_proceeding_rule(f.get("proceeding_type"))["id"]
    # For non-TX or non-hearing proceedings, bypass fixed TX-district width complaints when fields intentionally differ
    if jur_id != "texas_ufm" or pt_id != "court_hearing":
        problems = []
    wrapped = build_front_and_ending_pages(f, profile, jur_id, pt_id)
    return {
        "front": front,
        "cert": cert,
        "problems": problems,
        "front_pages": wrapped["front_pages"],
        "ending_pages": wrapped["ending_pages"],
        "jurisdiction": wrapped["jurisdiction"],
        "proceeding_type": wrapped["proceeding_type"],
    }


def save(job_path, fields, profile, who):
    """Write the structured fields (pro_scripts/front_matter.json) and their lines into job.json.
    Refuses if any value does not fit its line; nothing is written in that case."""
    files = JobFiles(job_path)
    out = build_lines(fields, profile)
    if out["problems"]:
        return out
    pj = files.pipeline_job()
    before = {"front": pj.get("front", {}), "cert": pj.get("cert", {})}
    pj["front"] = dict(pj.get("front", {}), **out["front"])
    pj["cert"] = dict(pj.get("cert", {}), **out["cert"])
    if fields.get("jurisdiction"):
        pj["jurisdiction"] = get_jurisdiction_rule(fields["jurisdiction"])["id"]
    if fields.get("proceeding_type"):
        pj["proceeding_type"] = get_proceeding_rule(fields["proceeding_type"])["id"]
    if "margin_timestamps" in fields:
        pj["margin_timestamps"] = bool(fields["margin_timestamps"])
    if profile and isinstance(profile, dict):
        pj["reporter"] = profile
    write_json(files.job_path, pj)
    # Keep record.json synchronized with front_matter.json jurisdiction / proceeding_type
    rec = read_json(files.record, {})
    rec_dirty = False
    for k in ("jurisdiction", "proceeding_type", "margin_timestamps"):
        if k in pj and rec.get(k) != pj[k]:
            rec[k] = pj[k]
            rec_dirty = True
    if rec_dirty and rec:
        write_json(files.record, rec)
    write_json(files.p("front_matter.json"), {"fields": fields, "profile": profile})
    audit.log(files, pj["job_id"], "front_matter_written", reviewer=who, before=before,
              after={"front": pj["front"], "cert": pj["cert"]})
    return out


def load(job_path):
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {})
    d = read_json(files.p("front_matter.json"), {"fields": {}, "profile": None})
    fields = dict(d.get("fields") or {})
    fields.setdefault("jurisdiction", rec.get("jurisdiction") or pj.get("jurisdiction") or DEFAULT_JURISDICTION)
    fields.setdefault("proceeding_type", rec.get("proceeding_type") or pj.get("proceeding_type") or DEFAULT_PROCEEDING_TYPE)
    if "margin_timestamps" not in fields:
        fields["margin_timestamps"] = bool(rec.get("margin_timestamps", pj.get("margin_timestamps", False)))
    return {"fields": fields, "profile": d.get("profile")}
