"""Jobs: registry, create/import, decisions on review items, versioned builds, delivery gate."""
import datetime as _dt
import glob
import hashlib
import json
import os
import re
import shutil

from . import audit, items as items_mod
from .apply import Conflict, apply_decision
from .parts import parts_hash, read_parts
from .rules_engine import DEFAULT_JURISDICTION, DEFAULT_PROCEEDING_TYPE, get_jurisdiction_rule, get_proceeding_rule
from .stages import STAGES, runs, stage_table
from .store import JobFiles, atomic_write_text, now_iso, read_json, write_json

RECORD_DEFAULTS = {"title": "", "client": "", "case_id": None, "format_profile": "none",
                   "jurisdiction": None, "proceeding_type": None,
                   "margin_timestamps": False, "text_only": False,
                   "hearing_type": "", "hearing_date": "", "volume": 1, "deadline": None, "rush": False,
                   "assignee": None, "rate_per_page": 2.0, "human_finishing": False,
                   "billing_status": "unbilled", "billed_at": None, "paid_at": None,
                   "expected_names": [],
                   "notes": "", "tags": [], "workflow_status": "draft", "auto_pipeline": False,
                   "attachments": [], "duration_s": None, "created_at": None, "created_by": None, "status": "active"}


# --------------------------------------------------------------------------- registry
class Registry:
    def __init__(self, settings):
        self.s = settings
        self.path = os.path.join(settings.data_root, "jobs.json")

    def all(self):
        return read_json(self.path, {"jobs": {}})["jobs"]

    def add(self, job_id, job_path, how):
        data = read_json(self.path, {"jobs": {}})
        data["jobs"][job_id] = {"path": os.path.abspath(job_path), "how": how, "added_at": now_iso()}
        write_json(self.path, data)

    def path_of(self, job_id):
        j = self.all().get(job_id)
        if not j:
            raise KeyError(job_id)
        return j["path"]


def slug(s, n=40):
    """Folder / file name part.  Capped: the title is repeated in the job folder, the job id and the deliverable
    names, and Windows rejects paths over 260 characters (long audio file names become long titles)."""
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()[:n].strip("_") or "JOB"


def create_job(settings, reg, f, who):
    """Create a new job folder in the PROCESS.md layout and register it.
    f: title, case_surname (or case), hearing_type (or hearing_title), hearing_date (YYYY-MM-DD), cause,
       judge, audio_path, expected_names, labels, client, deadline, rush, assignee, rate_per_page, human_finishing."""
    # The hearing date is a fact about the proceeding, never "today".  When it is not known the job still
    # needs a date for its folder and id, so the creation date is used THERE ONLY; the hearing date itself
    # stays blank (the transcript's date line is left out and the cover check asks for the real date).
    hearing_date_given = (f.get("hearing_date") or "").strip()
    date = hearing_date_given or _dt.date.today().isoformat()
    title = (f.get("title") or "").strip()
    case = (f.get("case_surname") or f.get("case") or title or "Job").strip() or "Job"
    htype = (f.get("hearing_type") or f.get("hearing_title") or title or "HEARING").strip() or "HEARING"
    base_jd = os.path.join(settings.jobs_root, slug(case).title(), "%s_%s" % (date, slug(htype)))
    jd = base_jd
    suffix = 1
    while os.path.exists(os.path.join(jd, "job.json")):
        suffix += 1
        jd = "%s_%d" % (base_jd, suffix)
    os.makedirs(os.path.join(jd, "parts"), exist_ok=True)
    audio_path = (f.get("audio_path") or "").strip()
    if audio_path and os.path.exists(audio_path):
        adir = os.path.join(jd, "audio")
        os.makedirs(adir, exist_ok=True)
        dst = os.path.join(adir, os.path.basename(audio_path))
        if os.path.abspath(audio_path) != os.path.abspath(dst):
            shutil.copy2(audio_path, dst)
        audio_path = dst
    job_id = "%s_%s_%s%s" % (
        slug(case).lower(),
        date,
        slug(htype).lower(),
        ("_%d" % suffix) if suffix > 1 else "",
    )
    raw_names = f.get("expected_names", [])
    if isinstance(raw_names, str):
        names = [n.strip() for n in re.split(r"[,;\n]+", raw_names) if n.strip()]
    else:
        names = [str(n).strip() for n in (raw_names or []) if str(n).strip()]
    case_title = (f.get("case_title") or f.get("case") or title or case).strip()
    if f.get("cause") and f["cause"] not in case_title:
        case_title = "%s, Cause No. %s" % (case_title, f["cause"])
    pj = {"job_id": job_id, "case": case_title, "audio": audio_path, "asr_prompt": "",
          "jurisdiction": get_jurisdiction_rule(f.get("jurisdiction"))["id"],
          "proceeding_type": get_proceeding_rule(f.get("proceeding_type"))["id"],
          "margin_timestamps": bool(f.get("margin_timestamps", False)),
          "body_minutes": [0, 0] if (f.get("text_only") and not audio_path) else [0, 9999],
          "out_docx": os.path.join(jd, "pro_scripts", "deliverables", "current", "%s.docx" % slug(f.get("title") or job_id)),
          "allow_placeholders": ["[________]", "[____]"], "labels": f.get("labels", {}),
          "speakers": {"names": f.get("speaker_names", {}), "label_for": {}, "refs": {}},
          "front": {}, "cert": {}}
    write_json(os.path.join(jd, "job.json"), pj)
    jp = os.path.join(jd, "job.json")
    files = JobFiles(jp)
    rec = dict(RECORD_DEFAULTS)
    rec.update({k: v for k, v in f.items() if k in RECORD_DEFAULTS})
    rec["jurisdiction"] = pj["jurisdiction"]
    rec["proceeding_type"] = pj["proceeding_type"]
    rec["margin_timestamps"] = pj["margin_timestamps"]
    rec["title"] = rec.get("title") or title or htype
    rec["hearing_date"] = rec.get("hearing_date") or hearing_date_given
    rec["hearing_type"] = rec.get("hearing_type") or htype
    if f.get("judge"):
        rec["judge"] = f["judge"]
    if f.get("cause"):
        rec["cause"] = f["cause"]
    rec.update(created_at=now_iso(), created_by=who, expected_names=names)
    write_json(files.record, rec)
    reg.add(job_id, jp, "created")
    audit.log(files, job_id, "imported", reviewer=who, after={"created": jd})
    # the recognizer's expected-names prompt: built here from what is known, editable by the reporter afterwards
    from . import names_prompt, workspace
    names_prompt.set_job_names(jp, names, "VeriKat Auto", directory=workspace.get_court_directory(settings))
    return jp


def import_job(settings, reg, job_path, who, record=None):
    """Register an existing job folder.  Only pro_scripts/ is written; pipeline files are untouched."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    if not os.path.exists(files.record):
        rec = dict(RECORD_DEFAULTS)
        rec.update(record or {})
        rec.update(title=rec["title"] or pj.get("case") or pj["job_id"], created_at=now_iso(), created_by=who)
        write_json(files.record, rec)
    reg.add(pj["job_id"], job_path, "imported")
    audit.log(files, pj["job_id"], "imported", reviewer=who, after={"job_path": os.path.abspath(job_path)})
    body = pj.get("body_minutes")
    if body and not (body[0] == 0 and body[1] >= 9999) and not record_decided(files):
        # a job that arrives with its record window already set was confirmed by a person on the
        # command line; carry that decision into the audit log instead of silently re-asking
        audit.log(files, pj["job_id"], "record_marked", reviewer=who, before=None, after=body,
                  note="record window carried over from the existing job.json (confirmed before import)")
    return pj["job_id"]


def record_decided(files):
    """True only when a person has explicitly confirmed the record window (standard 1).
    A window that merely exists in job.json (for example one proposed by the Transcribe shortcut) is not
    a decision; only a 'record_marked' audit entry is."""
    return any(e.get("action") == "record_marked" for e in audit.entries(files))


# --------------------------------------------------------------------------- reading
def alignment_state(files):
    meta = read_json(os.path.join(files.work_dir(), "alignment.meta.json"))
    al = os.path.join(files.work_dir(), "alignment.json")
    if not os.path.exists(al):
        return "none"
    if meta is None:
        # legacy alignment: current only if it covers exactly today's line ids
        cur = {p["id"] for p in read_parts(files.parts_dir()) if p["code"] not in
               {"X", "B", "N", "P", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK", "+"}}
        have = {u["id"] for u in read_json(al, [])}
        return "current" if cur == have else "stale"
    return "current" if meta["parts_sha256"] == parts_hash(files.parts_dir()) else "stale"


def versions(files):
    d = files.deliverables
    out = []
    if os.path.isdir(d):
        for name in sorted(os.listdir(d)):
            m = read_json(os.path.join(d, name, "manifest.json"))
            if m:
                out.append(m)
    return sorted(out, key=lambda m: m["version"])


def summary(job_path, settings):
    from . import audio as audio_mod
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, dict(RECORD_DEFAULTS))
    data = items_mod.load(files)
    st = stage_table(files)
    vs = versions(files)
    body = pj.get("body_minutes", [0, 9999])
    latest = vs[-1] if vs else None
    delivered = latest["delivered"][-1] if latest and latest.get("delivered") else None
    cause = rec.get("cause") or pj.get("front", {}).get("1", "").replace("CAUSE NO.", "").strip()
    g = gate(job_path, settings=settings, files=files, data=data, st=st, vs=vs)
    try:
        from . import chain as chain_mod
        chain_state = chain_mod.status(job_path)
    except Exception:                                    # the list of jobs must still load
        chain_state = {"state": "off"}
    has_parts = any(
        open(f, encoding="utf-8-sig").read().strip()
        for f in glob.glob(os.path.join(files.parts_dir(), "part*.txt"))
    )
    has_audio = bool(pj.get("audio") and os.path.exists(pj["audio"]))
    # A text-only ingested transcript (no audio file attached) or auto-drafted job shouldn't flag
    # fake "(0:00 - 9999:00) bounds unconfirmed" blockers in the dashboard.
    is_text_only = bool(rec.get("text_only") or (has_parts and not has_audio))
    rec_confirmed = record_decided(files) or is_text_only
    any_running = any(r.get("status") in ("running", "queued") for r in st)
    if delivered:
        wf = "delivered"
    elif any_running:
        wf = "processing"
    elif g["ready"]:
        wf = "ready_for_proofreading"
    elif has_parts or any(
        r.get("status") == "done" and r["stage"] in ("draft", "align", "recover", "speakers", "build")
        for r in st
    ):
        wf = "ready_for_editing"
    else:
        wf = "draft"
    dur_s = (audio_mod.duration_s(pj) or rec.get("duration_s")) if has_audio else None
    jur_id = get_jurisdiction_rule(rec.get("jurisdiction") or pj.get("jurisdiction"))["id"]
    pt_id = get_proceeding_rule(rec.get("proceeding_type") or pj.get("proceeding_type"))["id"]
    ts_flag = bool(rec.get("margin_timestamps", pj.get("margin_timestamps", False)))
    total_pages = latest["pages"] if latest else None
    first_body = 5 if (latest and latest.get("pages")) else None
    last_body = (latest["pages"] - 2) if (latest and latest.get("pages") and latest["pages"] >= 7) else None
    if total_pages is None and has_parts and (pj.get("jurisdiction") or pj.get("proceeding_type") or rec.get("jurisdiction") or rec.get("proceeding_type")):
        try:
            from .pages import render_pages
            rp = render_pages(job_path)
            total_pages = rp.get("total_pages")
            first_body = rp.get("first_body_page")
            last_body = rp.get("last_body_page")
        except Exception:
            pass
    return {
        "job_id": pj["job_id"],
        "job_path": files.job_path,
        # record = the on-record window in minutes (end None = to the end of the file);
        # details = the app-level job fields (title, client, deadline, rate ...)
        "record": {"start": body[0] if (has_audio and not (body[0] == 0 and body[1] >= 9999)) else None,
                   "end": None if (not has_audio or body[1] >= 9999) else body[1]},
        "details": rec,
        "jurisdiction": jur_id,
        "proceeding_type": pt_id,
        "margin_timestamps": ts_flag,
        "text_only_mode": is_text_only,
        "case": pj.get("case"),
        "title": rec.get("title") or rec.get("hearing_type") or "",
        "hearing_date": rec.get("hearing_date") or "",
        "cause": cause,
        "judge": rec.get("judge") or "",
        "audio": pj.get("audio"),
        "audio_exists": has_audio,
        "duration_s": dur_s,
        "body_minutes": body,
        "record_confirmed": rec_confirmed,
        "stages": st,
        "open_items": items_mod.counts(data),
        "pages": {
            "total": total_pages,
            "first_body": first_body,
            "last_body": last_body,
        },
        "latest_version": latest["version"] if latest else None,
        "versions": vs,
        "delivered": delivered,
        "alignment": alignment_state(files),
        "gate": g,
        "chain": chain_state,
        "workflow_status": wf,
        "has_transcript": bool(has_parts),
        "speaker_roster": {
            "labels": pj.get("labels", {}),
            "names": (pj.get("speakers") or {}).get("names", {}),
        },
    }


GATE_STATES = ("passed", "flagged", "failed", "stale")
_FAILED_STATUSES = {"failed", "interrupted", "cancelled", "skipped", "timed_out", "timeout"}
# Rows a person may deliver past with a typed, logged reason (only while FLAGGED or STALE, and only if the owner has
# switched overrides on, see Settings.allow_gate_overrides).  The record start is never overridable: standard 1 is a
# decision a person makes at the audio.  The two build rows are not overridable either: delivering an older or
# broken build is not a judgment call about the transcript.
# M-12 (owner's decision 2026-11-18): HARD rows can never be overridden, whatever the settings say: the record start,
# every (inaudible), skipped speech, heard-but-not-drafted speech and possible crosstalk, blocking format problems,
# and a build that is not from the current draft.  ADVISORY rows may be delivered past with a typed reason, only
# when overrides are switched on (`allow_gate_overrides`, off by default): the speaker check, the name check, and a
# format check whose ONLY problem is the PDF page count (the Word file is right).  Speakers: also when the voice
# prints could not be built (a reporter who knows the voices attests to them).  Names: only when STALE.
HARD_ROWS = ("record", "inaudible", "gaps", "undrafted", "current")
OVERRIDABLE_ROWS = ("speakers", "names", "checks")
PDF_ONLY_DETAIL = "PDF page count mismatch"


def row_overridable(rid, state, detail):
    if rid in HARD_ROWS or rid not in OVERRIDABLE_ROWS or state not in ("flagged", "stale"):
        return False
    if rid == "checks":                               # only the PDF-only problem; blocking format problems are hard
        return state == "flagged" and detail == PDF_ONLY_DETAIL
    if rid == "names":
        # a name check made stale by a small edit may be delivered past; open name findings are decided one by one
        # in the Workspace (section 6.3: a person confirms every name), never waved through in bulk
        return state == "stale"
    return True
# gap items found by comparing the first pass with the draft: heard-but-not-drafted, and possible crosstalk
FIRST_PASS_GAPS = ("undrafted", "overlap")
OVERRIDE_MIN_REASON = 10
MIN_SELF_TEST = 0.90          # PROCESS.md step 8: voice prints are trusted only when the self-test exceeds 90%


def _json_ok(path):
    """True when a pipeline results file exists and parses.  A stage that exited 0 without writing its results
    must not read as a stage that found nothing."""
    try:
        return read_json(path) is not None
    except (OSError, ValueError):
        return False


def _eval_stage_gate(by_stage, stage_key, pending_count, run_label, pending_suffix, clean_detail,
                     files=None, output=None):
    """Resolve a stage-backed checklist standard strictly to one of the 4 gate states."""
    r = by_stage.get(stage_key, {})
    status = r.get("status", "not_started")
    if status in _FAILED_STATUSES:
        return "failed", "%s %s - re-run required" % (run_label, status), 0
    if status in ("running", "queued"):
        return "failed", "%s %s" % (run_label, status), 0
    if status != "done":
        return "failed", "%s not run" % run_label, 0
    if files is not None and output and not _json_ok(os.path.join(files.review_dir(), output)):
        return "failed", "%s finished but its results are missing - re-run required" % run_label, 0
    if r.get("stale"):
        return "stale", "stale - draft changed since %s; re-run required" % run_label, pending_count
    if pending_count > 0:
        return "flagged", "%d %s" % (pending_count, pending_suffix), pending_count
    return "passed", clean_detail, 0


def _voice_print_problem(meta):
    """(state, why) when the speaker check cannot be trusted, or None.  `meta` is the speaker_audit summary.
    Missing results are a FAILED check (never overridable).  A clean run that could not build reliable voice prints
    is FLAGGED: a reporter who knows the voices may deliver past it with a typed attestation (M-12, advisory)."""
    if meta is None:
        return "failed", "speaker check finished but its results are missing - re-run required"
    st = meta.get("self_test") or {}
    total, ok = int(st.get("total") or 0), int(st.get("ok") or 0)
    if meta.get("single_print"):
        return "flagged", "not voice-checked - only one speaker's voice could be learned, so there is nothing to compare"
    if meta.get("no_prints") or total == 0 or not meta.get("prints"):
        return "flagged", "not voice-checked - too little labeled speech to make a voice print"
    if ok / total <= MIN_SELF_TEST:
        return "flagged", "not voice-checked - the voice prints are not reliable (self-test %d%%, needs over %d%%)" % (
            round(100.0 * ok / total), round(100 * MIN_SELF_TEST))
    return None


def _eval_undrafted(data, text_only, body, cur_parts, pending):
    """Heard-but-not-drafted: PASSED only when the check actually ran on the current draft and record window."""
    if text_only:
        return "passed", "not applicable - no recording to compare the draft against", 0
    chk = data.get("undrafted_check")
    if not chk:
        return "failed", "heard-but-not-drafted check not run", 0
    if chk.get("state") == "failed":
        return "failed", chk.get("reason") or "heard-but-not-drafted check failed - run it again", 0
    if chk.get("state") != "ran":
        return "failed", "heard-but-not-drafted check not run - %s" % (chk.get("reason") or "it had nothing to compare"), 0
    if chk.get("parts_sha256") != cur_parts or list(chk.get("window") or []) != list(body):
        return "stale", "stale - draft or record window changed since the check; re-run required", pending
    if pending > 0:
        return "flagged", "%d pending" % pending, pending
    return "passed", "0 pending (%d first-pass words compared)" % int(chk.get("words") or 0), 0


def _eval_names(data, has_parts, cur_parts, pending, audio_run=None):
    """Names: a name check that never ran, or ran against nothing, is not 'no problems found'.
    `audio_run` is the latest run of the name check at the audio (E-7) when this job requires it (an automatic job
    with a recording); then that check must also have run cleanly on the current draft."""
    nc = data.get("name_check")
    if not has_parts:
        return "failed", "no transcript drafted yet", 0
    if not nc:
        return "failed", "name check not run - run Scan names against glossary", 0
    if not int(nc.get("terms") or 0):
        return "failed", "no expected names are set up, so no name could be checked - add the case names and run the name check", 0
    if nc.get("parts_sha256") != cur_parts:
        return "stale", "stale - draft changed since the name check; run it again", pending
    nv = data.get("name_verify") or {}
    if audio_run is not None:
        st = audio_run.get("status", "not_started")
        if st in _FAILED_STATUSES:
            return "failed", "name check at the audio %s - run it again" % st, 0
        if st != "done":
            return "failed", "name check at the audio %s" % ("not run" if st == "not_started" else st), 0
        if audio_run.get("stale") or nv.get("parts_sha256") != cur_parts:
            return "stale", "stale - draft changed since the name check at the audio; run it again", pending
    if pending > 0:
        return "flagged", "%d pending" % pending, pending
    heard = (" ; %d of %d heard as written at the audio" % (nv.get("verified", 0), nv.get("occurrences", 0))
             if audio_run is not None and nv.get("occurrences") else "")
    return "passed", "0 pending (%d name(s) compared%s)" % (int(nc["terms"]), heard), 0


def _row_pending_hash(data, rid):
    """Stable hash of pending item IDs for this row.
    If a stage re-runs and adds, removes, or changes pending items, the hash changes,
    invalidating any prior override."""
    if not data:
        return ""
    items = data.get("items", [])
    if rid == "inaudible":
        ids = [it["id"] for it in items if it.get("kind") == "inaudible" and it.get("status") == "pending"]
    elif rid == "gaps":
        ids = [it["id"] for it in items if it.get("kind") == "gap" and it.get("subkind") not in FIRST_PASS_GAPS and it.get("status") == "pending"]
    elif rid == "undrafted":
        ids = [it["id"] for it in items if it.get("kind") == "gap" and it.get("subkind") in FIRST_PASS_GAPS and it.get("status") == "pending"]
    elif rid == "speakers":
        ids = [it["id"] for it in items if it.get("kind") == "speaker" and it.get("status") == "pending"]
    elif rid == "names":
        ids = [it["id"] for it in items if it.get("kind") == "name" and it.get("status") == "pending"]
    else:
        ids = []
    ids.sort()
    return hashlib.sha256(",".join(ids).encode()).hexdigest()[:16]


def _valid_overrides(entries, rows_state, cur_parts, data=None, settings=None, details=None):
    """The latest logged override per row that still applies.
    Must have:
      1. allow_gate_overrides enabled in settings (turning off overrides immediately revokes all of them);
      2. same row state as when overridden;
      3. same draft parts_sha256;
      4. same pending items hash (if a stage re-runs and adds new findings, old override does not cover them).
    """
    if not (settings and getattr(settings, "allow_gate_overrides", False)):
        return {}
    out = {}
    for e in entries:
        if e.get("action") != "gate_override":
            continue
        rid = e.get("row")
        expected_pend_hash = e.get("pending_hash")
        cur_pend_hash = _row_pending_hash(data, rid) if data else None
        pend_ok = (expected_pend_hash is None) or (expected_pend_hash == cur_pend_hash)
        if (row_overridable(rid, rows_state.get(rid), (details or {}).get(rid, e.get("detail")))
            and rows_state.get(rid) == e.get("state")
            and e.get("parts_sha256") == cur_parts
            and pend_ok):
            out[rid] = {"by": e.get("reviewer"), "reason": e.get("note") or "", "at": e.get("ts"), "state": e.get("state")}
    return out


def gate(job_path, settings, files=None, data=None, st=None, vs=None):
    """The delivery standards from the design (PROCESS.md as checks).

    Every standard resolves strictly to one of four states:
      - passed: stage ran cleanly, current for latest draft, zero undecided/blocking findings
      - flagged: stage ran cleanly, N undecided or blocking items remain
      - failed: stage crashed, timed out, was skipped, never ran, produced no results, or is running
      - stale: stage ran on an older draft (parts / transcript / record bounds changed afterward)
    A row a person has deliberately overridden keeps its real state and carries an `overridden` record; it no longer
    blocks delivery.  Overrides apply only to FLAGGED/STALE review rows and only while the draft is unchanged.
    """
    if settings is None:
        raise TypeError("gate() needs the settings: they say whether overrides are allowed")
    files = files or JobFiles(job_path)
    data = data or items_mod.load(files)
    st = st or stage_table(files)
    vs = vs if vs is not None else versions(files)
    by_stage = {r["stage"]: r for r in st}
    pend = lambda k: sum(1 for it in data["items"] if it["kind"] == k and it["status"] == "pending")
    pend_und = sum(1 for it in data["items"] if it["kind"] == "gap" and it["status"] == "pending"
                   and it.get("subkind") in FIRST_PASS_GAPS)
    pend_gap = pend("gap") - pend_und
    pj = files.pipeline_job()
    rec = read_json(files.record, dict(RECORD_DEFAULTS))
    has_audio = bool(pj.get("audio") and os.path.exists(pj["audio"]))
    text_only_gate = bool(rec.get("text_only") and not has_audio)
    has_parts = any(
        open(f, encoding="utf-8-sig").read().strip()
        for f in glob.glob(os.path.join(files.parts_dir(), "part*.txt"))
    )
    body = pj.get("body_minutes", [0, 9999])
    latest = vs[-1] if vs else None
    cur_in = _inputs_hash(files)
    cur_parts = parts_hash(files.parts_dir()) if os.path.isdir(files.parts_dir()) else None
    jur_id = get_jurisdiction_rule(rec.get("jurisdiction") or pj.get("jurisdiction"))["id"]
    pt_id = get_proceeding_rule(rec.get("proceeding_type") or pj.get("proceeding_type"))["id"]
    entries = audit.entries(files)

    # 1. Record start confirmed
    if text_only_gate:
        rec_state, rec_detail, rec_pend = "passed", "text-only mode (no audio)", 0
    elif any(e.get("action") == "record_marked" for e in entries):
        rec_state, rec_detail, rec_pend = "passed", "body %s-%s min" % tuple(body), 0
    else:
        r_fc = by_stage.get("findcall", {})
        fc_status = r_fc.get("status", "not_started")
        if fc_status in _FAILED_STATUSES:
            rec_state, rec_detail, rec_pend = "failed", "findcall %s - confirm the record start manually" % fc_status, 0
        elif fc_status in ("running", "queued"):
            rec_state, rec_detail, rec_pend = "failed", "findcall %s - confirm the record start" % fc_status, 0
        elif r_fc.get("stale"):
            rec_state, rec_detail, rec_pend = "stale", "stale - re-run findcall or confirm the record start", pend("record")
        elif pend("record") > 0 or not (body[0] == 0 and body[1] >= 9999):
            p_rec = max(1, pend("record"))
            d_rec = (
                "proposed %s-%s min - confirm the record start" % tuple(body)
                if not (body[0] == 0 and body[1] >= 9999)
                else "%d pending - confirm the record start" % p_rec
            )
            rec_state, rec_detail, rec_pend = "flagged", d_rec, p_rec
        else:
            rec_state, rec_detail, rec_pend = "failed", "record start not confirmed", 0

    # 2-5. Audio-backed checks (inaudible, skipped speech, heard-but-not-drafted, speakers)
    if text_only_gate:
        # no recording means there is nothing to re-listen to: say so instead of showing a clean pass
        p_ina, p_spk = pend("inaudible"), pend("speaker")
        ina_res = ("flagged", "%d still pending" % p_ina, p_ina) if p_ina > 0 else ("passed", "not applicable - no recording attached", 0)
        gap_res = ("flagged", "%d pending" % pend_gap, pend_gap) if pend_gap > 0 else ("passed", "not applicable - no recording attached", 0)
        spk_res = ("flagged", "%d flags pending" % p_spk, p_spk) if p_spk > 0 else ("passed", "not applicable - no recording (text roster mode)", 0)
    else:
        ina_res = _eval_stage_gate(by_stage, "recover", pend("inaudible"), "recovery", "still pending", "all re-listened",
                                   files, "recover_out.json")
        gap_res = _eval_stage_gate(by_stage, "gaps", pend_gap, "sweep", "pending", "0 pending", files, "gaps_out.json")
        spk_res = _eval_stage_gate(by_stage, "speakers", pend("speaker"), "speaker check", "flags pending", "voice-checked",
                                   files, "speaker_audit.json")
        if spk_res[0] in ("passed", "flagged"):
            prob = _voice_print_problem(data.get("speaker_meta"))
            if prob:
                spk_res = (prob[0], prob[1], max(1, spk_res[2]) if prob[0] == "flagged" else 0)
    und_res = _eval_undrafted(data, text_only_gate, body, cur_parts, pend_und)

    # 6. Names verified
    # E-7: an automatic job with a recording must also have had its names checked at the audio
    nv_needed = has_audio and not text_only_gate and (
        rec.get("auto_pipeline") or by_stage.get("names", {}).get("status", "not_started") != "not_started")
    nam_res = _eval_names(data, has_parts, cur_parts, pend("name"),
                          audio_run=by_stage.get("names", {}) if nv_needed else None)

    # 7-8. Build checks and currency
    r_build = by_stage.get("build", {})
    b_status = r_build.get("status", "not_started")
    build_failed = b_status in _FAILED_STATUSES
    build_running = b_status in ("running", "queued")
    build_stale = bool(latest) and (bool(r_build.get("stale")) or latest.get("inputs_sha256") != cur_in)

    if build_failed:
        chk_res = ("failed", "build %s - fix error and rebuild" % b_status, 0)
        cur_res = ("failed", "build %s - rebuild required" % b_status, 0)
    elif build_running:
        chk_res = ("failed", "build %s" % b_status, 0)
        cur_res = ("failed", "build %s" % b_status, 0)
    elif not latest:
        chk_res = ("failed", "not built", 0)
        cur_res = ("failed", "not built", 0)
    elif build_stale:
        chk_res = ("stale", "stale - edited since v%d; rebuild" % latest["version"], latest.get("blocking") or 0)
        cur_res = ("stale", "stale - edited since v%d; rebuild" % latest["version"], 0)
    else:
        blocking = latest.get("blocking")
        if blocking is None:
            chk_res = ("failed", "format checks did not run", 0)
        elif blocking > 0:
            chk_res = ("flagged", "%d blocking" % blocking, blocking)
        elif latest.get("pdf_pages_ok") is False:
            chk_res = ("flagged", PDF_ONLY_DETAIL, 1)
        else:
            chk_res = ("passed", "0 blocking" + (" - Word file only, no PDF was made" if latest.get("degraded") else ""), 0)
        cur_res = ("passed", "v%d" % latest["version"], 0)

    rows = [
        ("record", "Record starts at the Court's case call", rec_state, rec_detail, rec_pend, "findcall"),
        ("inaudible", "Every (inaudible) re-listened", ina_res[0], ina_res[1], ina_res[2], "recover"),
        ("gaps", "Skipped speech reviewed (word for word)", gap_res[0], gap_res[1], gap_res[2], "gaps"),
        ("undrafted", "Heard-but-not-drafted speech reviewed", und_res[0], und_res[1], und_res[2], None),
        ("speakers", "Speaker labels voice-checked", spk_res[0], spk_res[1], spk_res[2], "speakers"),
        ("names", "Names verified at the audio or sent to reporter", nam_res[0], nam_res[1], nam_res[2], None),
        ("checks", "No blocking format problems", chk_res[0], chk_res[1], chk_res[2], "build"),
        ("current", "Built from the current version", cur_res[0], cur_res[1], cur_res[2], "build"),
    ]
    states = {rid: state for rid, _l, state, *_ in rows}
    details = {rid: detail for rid, _l, _s, detail, *_ in rows}
    overrides = _valid_overrides(entries, states, cur_parts, data, settings, details)
    out = [
        {
            "id": rid,
            "label": label,
            "state": state,
            "ok": state == "passed",
            "clear": state == "passed" or rid in overrides,
            "detail": detail,
            "pending": int(pending_n),
            "stage": stage_name,
            "overridden": overrides.get(rid),
            "overridable": row_overridable(rid, state, detail),
            "hard": rid in HARD_ROWS or (rid == "checks" and detail != PDF_ONLY_DETAIL),
        }
        for rid, label, state, detail, pending_n, stage_name in rows
    ]
    counts = {s: sum(1 for r in out if r["state"] == s) for s in GATE_STATES}
    counts["overridden"] = sum(1 for r in out if r["overridden"])
    return {
        "rows": out,
        "ready": all(r["clear"] for r in out),
        "met": sum(1 for r in out if r["clear"]),
        "of": len(out),
        "counts": counts,
        "jurisdiction": jur_id,
        "proceeding_type": pt_id,
        "overrides": {"enabled": bool(settings and getattr(settings, "allow_gate_overrides", False)),
                      "eligible": [r["id"] for r in out if r["overridable"] and not r["overridden"]],
                      "min_reason": OVERRIDE_MIN_REASON},
    }


def blocked_sentence(g):
    """One plain sentence naming the first open item, for a refused delivery."""
    open_rows = [r for r in g["rows"] if not r["clear"]]
    if not open_rows:
        return ""
    first = open_rows[0]
    how = {"failed": "could not be confirmed", "stale": "is out of date", "flagged": "still has open items"}[first["state"]]
    more = len(open_rows) - 1
    tail = (", and %d other check%s %s open" % (more, "" if more == 1 else "s", "is" if more == 1 else "are")) if more else ""
    return 'Delivery is blocked: "%s" %s (%s)%s.' % (first["label"], how, first["detail"], tail)


def override_gate(settings, job_path, row_id, reason, who):
    """A person delivers past one FLAGGED or STALE review row, with a typed reason.  Logged; shown on the delivery
    record; void as soon as the draft or the row's state changes.  Never for the record start or the build rows."""
    if not getattr(settings, "allow_gate_overrides", False):
        raise Conflict("Overrides are turned off on this PC, so open checklist items must be fixed or decided.")
    files = JobFiles(job_path)
    reason = (reason or "").strip()
    if len(reason) < OVERRIDE_MIN_REASON:
        raise Conflict("Type the reason for the override (at least %d characters)." % OVERRIDE_MIN_REASON)
    if row_id == "record":
        raise Conflict("The record start can't be overridden; a person has to confirm it at the audio.")
    if row_id in HARD_ROWS:
        raise Conflict("That checklist item can never be overridden for a certified transcript; review or fix it "
                       "(an uncertified copy can still be exported as a draft).")
    if row_id not in OVERRIDABLE_ROWS:
        raise Conflict("That checklist item can't be overridden; fix it and rebuild.")
    g = gate(job_path, files=files, settings=settings)
    row = next((r for r in g["rows"] if r["id"] == row_id), None)
    if row_id == "checks" and row["detail"] != PDF_ONLY_DETAIL and row["state"] in ("flagged", "stale"):
        raise Conflict("Blocking format problems can't be overridden; fix them and rebuild.")
    if row_id == "names" and row["state"] == "flagged":
        raise Conflict("Open name findings are decided one by one in the Workspace (a person confirms every name); "
                       "only an out-of-date name check can be overridden.")
    if row["state"] not in ("flagged", "stale"):
        raise Conflict("Only an item that is flagged or out of date can be overridden; this one %s, so fix it instead." % (
            "is fine already" if row["state"] == "passed" else "did not run or failed"))
    data = items_mod.load(files)
    pend_hash = _row_pending_hash(data, row_id)
    audit.log(files, files.pipeline_job()["job_id"], "gate_override", reviewer=who, before=row["state"],
              after="overridden", note=reason, row=row_id, state=row["state"], detail=row["detail"],
              pending=row["pending"], parts_sha256=parts_hash(files.parts_dir()),
              pending_hash=pend_hash)
    return gate(job_path, files=files, settings=settings)


def _inputs_hash(files):
    h = hashlib.sha256()
    h.update(parts_hash(files.parts_dir()).encode())
    pj = files.pipeline_job()
    keep = {k: pj.get(k) for k in ("front", "cert", "labels", "allow_placeholders")}
    h.update(json.dumps(keep, sort_keys=True).encode())
    spec = os.path.join(files.dir, "index_spec.json")
    if os.path.exists(spec):
        h.update(open(spec, "rb").read())
    return h.hexdigest()


# --------------------------------------------------------------------------- decisions
def decide(job_path, item_id, action, who, edit_text=None, note=None, confirm_protected=False):
    """action: accept (the proposal as shown) | edit (accept with your words) | reject | keep.
    Returns {"item", "applied", "remap"}.  Nothing is applied for reject/keep."""
    files = JobFiles(job_path)
    data = items_mod.load(files)
    it = next((x for x in data["items"] if x["id"] == item_id), None)
    if it is None:
        raise Conflict("no review item %s" % item_id)
    if it["status"] != "pending":
        raise Conflict("%s was already decided (%s by %s)" % (item_id, it["status"], it.get("decided_by")))
    if action not in ("accept", "edit", "reject", "keep"):
        raise Conflict("unknown action %r" % action)
    ev = {"clip": it.get("clip"), "evidence": it.get("evidence")}
    if it["kind"] == "record":
        if action in ("reject", "keep"):
            res = {"changed": False, "remap": {}}
            audit.log(files, files.pipeline_job()["job_id"], "rejected", reviewer=who, item_id=item_id, note=note)
        else:
            p = dict(it["proposal"] or {})
            if action == "edit":
                p.update(edit_text or {})
            elif p.get("start") is None:
                # M-7: no single start was proposed (the case is called twice, no call was heard, ...); a person chooses
                raise Conflict(it.get("notice") or "There is no proposed record start to accept. Choose where the "
                                                   "record starts and enter it.")
            if action == "accept" and p.get("end") is None:
                # no end was heard (no "recess"): the automatic draft already runs from this start to the end of the
                # recording; accepting the proposal keeps that end instead of an open one, which would read as a
                # changed window and send the job back to "make the first draft again"
                body = files.pipeline_job().get("body_minutes") or [0, 9999]
                if body[1] < 9999 and abs(body[0] * 60 - float(p["start"])) < 0.5:
                    p["end"] = body[1] * 60
            res = set_record(job_path, p.get("start"), p.get("end"), who, item_id=item_id)
        status = {"accept": "accepted", "edit": "edited", "reject": "rejected", "keep": "kept"}[action]
        items_mod.mark_decided(files, item_id, status, who, {"action": action, "value": edit_text})
        return {"item": item_id, "applied": res.get("changed", False), "remap": {}}

    prop = it.get("proposal")
    lid = it.get("line_id")
    if action in ("reject", "keep"):
        d = {"op": action, "line_id": lid, "expect": it.get("line_raw"), "decided_by": who, "item_id": item_id,
             "evidence": ev, "note": note}
    elif it["kind"] == "inaudible":
        if action == "accept" and not (prop and prop.get("fill")):
            raise Conflict("there is no agreed proposal to accept; type the words instead (edit)")
        fill = prop["fill"] if action == "accept" else edit_text
        d = {"op": "fill", "line_id": lid, "expect": _current_raw(files, lid, it), "fill": fill,
             "occurrence": it.get("occurrence", 0), "decided_by": who, "item_id": item_id, "evidence": ev,
             "source": "machine" if action == "accept" else "human"}
    elif it["kind"] == "speaker":
        code = (prop or {}).get("code") if action == "accept" else edit_text
        if not code:
            raise Conflict("choose the speaker to relabel to")
        d = {"op": "relabel", "line_id": lid, "expect": _current_raw(files, lid, it), "code": code,
             "decided_by": who, "item_id": item_id, "evidence": ev,
             "source": "machine" if action == "accept" else "human"}
    elif it["kind"] == "gap":
        if action == "accept" and not prop:
            raise Conflict("nothing was heard in this gap; mark it reviewed (keep) instead")
        p = dict(prop or {})
        if action == "edit":
            if isinstance(edit_text, dict):
                p.update(edit_text)
            else:
                p["text"] = edit_text
        anchor = p.get("after") or lid
        d = {"op": "insert", "line_id": anchor, "expect": _current_raw(files, anchor, it), "code": p.get("code", "U"),
             "text": p["text"], "decided_by": who, "item_id": item_id, "evidence": ev,
             "source": "machine" if action == "accept" else "human"}
    elif it["kind"] == "name":
        new_text = edit_text if action == "edit" else (prop or {}).get("text")
        if not new_text:
            raise Conflict("choose replacement text for this name item")
        d = {"op": "edit", "line_id": lid, "expect": _current_raw(files, lid, it), "text": new_text,
             "decided_by": who, "item_id": item_id, "evidence": ev,
             "source": "machine" if action == "accept" else "human"}
    else:
        raise Conflict("items of kind %s are decided elsewhere" % it["kind"])
    d["confirm_protected"] = confirm_protected
    res = apply_decision(job_path, d)
    status = {"accept": "accepted", "edit": "edited", "reject": "rejected", "keep": "kept"}[action]
    items_mod.mark_decided(files, item_id, status, who, {"action": action, "op": d["op"],
                                                        "value": d.get("fill") or d.get("code") or d.get("text")})
    items_mod.apply_remap(files, res["remap"])
    return {"item": item_id, "applied": res["changed"], "remap": res["remap"], "parts_sha256": res["parts_sha256"]}


def _current_raw(files, line_id, it):
    """The raw line as the reviewer saw it.  Items store it at refresh time; if the line moved (remap)
    we still compare against what was shown, so a change by someone else is caught."""
    return it.get("line_raw") or next((p["raw"] for p in read_parts(files.parts_dir()) if p["id"] == line_id), None)


def set_record(job_path, start_s, end_s, who, item_id=None):
    """Confirm record start/end (seconds) -> job.json body_minutes.  Audited."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    before = pj.get("body_minutes")
    if start_s is None:
        raise Conflict("a record start is required")
    # 4 decimals of a minute (~6 ms): 2 decimals (0.6 s) could move the start past the case call's first word
    after = [round(start_s / 60.0, 4), round(end_s / 60.0, 4) if end_s else 9999]
    pj["body_minutes"] = after
    write_json(files.job_path, pj)
    audit.log(files, pj["job_id"], "record_marked", reviewer=who, item_id=item_id, before=before, after=after)
    return {"changed": before != after, "body_minutes": after}


def edit_line(job_path, line_id, expect, op, who, **kw):
    """A direct edit from the page (not from a review item): edit / relabel / split / merge / insert / delete."""
    files = JobFiles(job_path)
    d = dict(kw, op=op, line_id=line_id, expect=expect, decided_by=who, source="human")
    res = apply_decision(job_path, d)
    items_mod.apply_remap(files, res["remap"])
    return res


# --------------------------------------------------------------------------- builds and delivery
def next_version_dir(files):
    vs = versions(files)
    n = (vs[-1]["version"] + 1) if vs else 1
    return n, os.path.join(files.deliverables, "v%d" % n)


def finalize_build(job_path, version, vdir, who):
    """After a build run: write the manifest for this version (G-13)."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    checks = read_json(os.path.join(files.work_dir(), "checks.json")) or {}
    info = read_json(os.path.join(files.work_dir(), "buildinfo.json")) or {}
    docx = checks.get("docx")
    if not docx or not os.path.exists(docx):
        return None
    sha = hashlib.sha256(open(docx, "rb").read()).hexdigest()
    m = {"version": version, "built_at": now_iso(), "built_by": who, "pages": info.get("total_pages"),
         "docx": os.path.relpath(docx, files.dir), "docx_sha256": sha,
         "pdf": os.path.relpath(checks["pdf"]["path"], files.dir) if checks.get("pdf") else None,
         "pdf_pages_ok": (checks.get("pdf") or {}).get("pages_ok"),
         "blocking": checks.get("blocking"), "advisory": sum(1 for x in checks.get("items", []) if not x["blocking"]),
         "parts_sha256": parts_hash(files.parts_dir()), "inputs_sha256": _inputs_hash(files),
         "delivered": []}
    build_runs = [r for r in runs(files) if r.get("stage") == "build" and r.get("status") == "done"]
    deg = build_runs[-1].get("degraded") if build_runs else None
    if deg:                                  # the PDF could not be made: say so, and never list one for this version
        m["degraded"] = deg
        m["pdf"], m["pdf_pages_ok"] = None, None
    write_json(os.path.join(vdir, "manifest.json"), m)
    audit.log(files, pj["job_id"], "built", reviewer=who, after={"version": version, "pages": m["pages"],
                                                                  "blocking": m["blocking"]}, output_sha256=sha)
    return m


def deliver(settings, job_path, version, who, to=None):
    """Copy one built version to the delivery folder.  Refuses (here, not just in the UI) unless every checklist
    item is passed or deliberately overridden, and only ever delivers the newest build."""
    files = JobFiles(job_path)
    g = gate(job_path, settings=settings)
    if not g["ready"]:
        raise Conflict(blocked_sentence(g), gate=g)
    all_versions = versions(files)
    vs = {v["version"]: v for v in all_versions}
    m = vs.get(version)
    if not m:
        raise Conflict("There is no built copy numbered %s." % version)
    if all_versions and version != all_versions[-1]["version"]:
        raise Conflict("Copy %s is not the newest build (copy %d is); deliver the newest one." % (
            version, all_versions[-1]["version"]))
    dest = os.path.join(settings.delivery_dir, os.path.basename(os.path.dirname(files.dir)) + " - " +
                        os.path.basename(files.dir))
    os.makedirs(dest, exist_ok=True)
    sent = []
    for k in ("docx", "pdf"):
        if m.get(k):
            shutil.copy2(os.path.join(files.dir, m[k]), dest)
            sent.append(os.path.basename(m[k]))
    used = [{"row": r["id"], "label": r["label"], "state": r["overridden"]["state"], "detail": r["detail"],
             "by": r["overridden"]["by"], "reason": r["overridden"]["reason"], "at": r["overridden"]["at"]}
            for r in g["rows"] if r["overridden"]]
    notes = os.path.join(files.ps, "review_notes.txt")
    if os.path.exists(notes) or used:
        stamp = _dt.date.today().strftime("%b_%d_%Y").upper()
        out_notes = os.path.join(dest, "REVIEW_NOTES_%s.txt" % stamp)
        text = open(notes, encoding="utf-8-sig").read() if os.path.exists(notes) else ""
        if used:                                     # the reporter sees every item delivered past, and why
            nl = "\n"
            text = text.rstrip(nl) + (nl * 2 if text.strip() else "") + "CHECKLIST ITEMS DELIVERED PAST (OVERRIDES)" + nl
            for u in used:
                text += "- %s (%s): %s. Reason given by %s on %s: %s%s" % (
                    u["label"], u["state"], u["detail"], u["by"], (u["at"] or "")[:10], u["reason"], nl)
        atomic_write_text(out_notes, text)
        sent.append(os.path.basename(out_notes))
    entry = {"at": now_iso(), "by": who, "to": to or dest, "files": sent}
    if m.get("degraded"):                    # the delivery record carries the warning too
        entry["warnings"] = [m["degraded"]["note"]]
    if used:
        entry["overrides"] = used          # the delivery record shows every checklist item that was delivered past
    m["delivered"].append(entry)
    write_json(os.path.join(files.deliverables, "v%d" % version, "manifest.json"), m)
    audit.log(files, files.pipeline_job()["job_id"], "delivered", reviewer=who,
              after={"version": version, "to": to or dest, "files": sent, "overrides": used or None,
                     "warnings": entry.get("warnings")})
    return {"to": dest, "files": sent, "overrides": used, "warnings": entry.get("warnings") or []}


def update_record_meta(job_path, patch, who):
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, dict(RECORD_DEFAULTS))
    before = dict(rec)
    allowed = {
        "title", "client", "case_id", "hearing_type", "hearing_date", "volume", "deadline",
        "rush", "assignee", "rate_per_page", "human_finishing", "billing_status", "billed_at", "paid_at",
        "expected_names", "notes", "tags",
        "jurisdiction", "proceeding_type", "margin_timestamps", "text_only",
        "status", "cause", "judge", "format_profile", "auto_pipeline", "duration_s", "workflow_status",
    }
    for k, v in (patch or {}).items():
        if k in allowed:
            if k == "jurisdiction":
                rec[k] = get_jurisdiction_rule(str(v))["id"]
            elif k == "proceeding_type":
                rec[k] = get_proceeding_rule(str(v))["id"]
            else:
                rec[k] = v
    write_json(files.record, rec)
    pj_dirty = False
    for k in ("jurisdiction", "proceeding_type", "margin_timestamps"):
        if k in (patch or {}):
            pj[k] = rec[k]
            pj_dirty = True
    if pj_dirty:
        write_json(files.job_path, pj)
    # Sync front_matter.json if present so Workspace Step 2 stays aligned
    if any(k in (patch or {}) for k in ("jurisdiction", "proceeding_type", "margin_timestamps")):
        fm_path = files.p("front_matter.json")
        if os.path.exists(fm_path):
            fm = read_json(fm_path, {"fields": {}, "profile": None})
            fm.setdefault("fields", {})
            if "jurisdiction" in rec:
                fm["fields"]["jurisdiction"] = rec["jurisdiction"]
            if "proceeding_type" in rec:
                fm["fields"]["proceeding_type"] = rec["proceeding_type"]
            if "margin_timestamps" in rec:
                fm["fields"]["margin_timestamps"] = rec["margin_timestamps"]
            write_json(fm_path, fm)
    audit.log(files, pj["job_id"], "comment", reviewer=who, before=before, after=rec, note="Updated job metadata")
    if any(k in (patch or {}) for k in ("expected_names", "judge", "cause", "title", "court")):
        from . import names_prompt
        if "expected_names" in patch:
            names_prompt.set_job_names(job_path, [str(n) for n in (patch.get("expected_names") or [])], who)
        else:
            names_prompt.rebuild(job_path, who, "job details changed")
        rec = read_json(files.record, {}) or rec
    return rec


def unregister_job(reg, job_id, settings, who, delete_files=False):
    jpath = reg.path_of(job_id)
    data = read_json(reg.path, {"jobs": {}})
    data["jobs"].pop(job_id, None)
    write_json(reg.path, data)
    if delete_files and os.path.exists(jpath):
        jdir = os.path.dirname(os.path.abspath(jpath))
        root = os.path.abspath(settings.jobs_root)
        # Safety check: only delete directory when inside settings.jobs_root
        if os.path.commonpath([root, jdir]) == root and jdir != root:
            shutil.rmtree(jdir, ignore_errors=True)
    return {"deleted": job_id, "files_removed": bool(delete_files)}


def update_speaker_roster(job_path, labels, names, who):
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    before = {"labels": pj.get("labels", {}), "names": pj.get("speakers", {}).get("names", {})}
    if labels is not None:
        cleaned = {str(k).strip().upper(): str(v).strip() for k, v in labels.items() if str(k).strip()}
        builtin = {"C", "W", "D", "U", "K", "R", "BF", "V", "Q", "A", "+", "P", "X", "B", "N", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK"}
        used_codes = {p["code"] for p in read_parts(files.parts_dir())}
        missing = sorted(c for c in used_codes if c not in builtin and c not in cleaned)
        if missing:
            raise Conflict("speaker code(s) still used in transcript lines: %s" % ", ".join(missing))
        pj["labels"] = cleaned
    if names is not None:
        pj.setdefault("speakers", {})["names"] = {
            str(k).strip().upper(): str(v).strip() for k, v in names.items() if str(k).strip()
        }
    write_json(files.job_path, pj)
    audit.log(
        files,
        pj["job_id"],
        "comment",
        reviewer=who,
        before=before,
        after={"labels": pj.get("labels"), "names": pj.get("speakers", {}).get("names")},
        note="Updated speaker roster",
    )
    return {"labels": pj.get("labels", {}), "names": pj.get("speakers", {}).get("names", {})}


def batch_rename_speakers(job_path, mapping, who):
    """Batch-rename generic speaker codes (e.g. {'S1': 'THE COURT:', 'S2': 'MS. REYES:'} or {'S1': 'C'}).

    If the target value matches a built-in role code ('C', 'W', 'D', 'K', 'R', 'BF', 'V', 'U')
    or exact built-in role label ('THE COURT:', 'THE WITNESS:', etc.), rewrites part*.txt lines to
    that canonical built-in code; otherwise updates the roster label/display name for that code.
    """
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    labels = dict(pj.get("labels") or {})
    names = dict((pj.get("speakers") or {}).get("names") or {})
    builtin_codes = {"C": "THE COURT:", "W": "THE WITNESS:", "D": "THE DEFENDANT:", "U": "UNIDENTIFIED SPEAKER:",
                     "K": "THE CLERK:", "R": "THE REPORTER:", "BF": "THE BAILIFF:", "V": "VENIREPERSON:"}
    label_to_builtin = {v.rstrip(":").upper(): k for k, v in builtin_codes.items()}
    code_remap: dict[str, str] = {}

    for src_code_raw, target_raw in (mapping or {}).items():
        src = str(src_code_raw).strip().upper()
        tgt = str(target_raw or "").strip()
        if not src or not tgt:
            continue
        tgt_upper = tgt.rstrip(":").strip().upper()
        if tgt_upper in builtin_codes:
            code_remap[src] = tgt_upper
            labels.pop(src, None)
        elif tgt_upper in label_to_builtin:
            code_remap[src] = label_to_builtin[tgt_upper]
            labels.pop(src, None)
        else:
            printed = tgt.rstrip(":").strip().upper() + ":"
            labels[src] = printed
            names[src] = tgt.rstrip(":").strip().title()

    if code_remap:
        for path in sorted(glob.glob(os.path.join(files.parts_dir(), "part*.txt"))):
            lines = open(path, encoding="utf-8-sig").read().splitlines()
            changed = False
            new_lines = []
            for ln in lines:
                m = re.match(r"^([A-Za-z0-9+]+):(\s?.*)$", ln)
                if m and m.group(1).upper() in code_remap:
                    new_lines.append(f"{code_remap[m.group(1).upper()]}:{m.group(2)}")
                    changed = True
                else:
                    new_lines.append(ln)
            if changed:
                atomic_write_text(path, "\n".join(new_lines) + "\n")

    pj["labels"] = labels
    pj.setdefault("speakers", {})["names"] = names
    write_json(files.job_path, pj)
    items_mod.refresh(job_path)
    audit.log(files, pj["job_id"], "comment", reviewer=who, after={"mapping": mapping, "code_remap": code_remap},
              note="Batch-renamed speaker roster")
    return {"labels": labels, "names": names, "remapped": code_remap}


def list_comments(files):
    return read_json(files.p("comments.json"), {"comments": []})["comments"]


def add_comment(job_path, text, page_line, role, who):
    files = JobFiles(job_path)
    clean = (text or "").strip()
    if not clean:
        raise Conflict("comment text cannot be empty")
    comments = list_comments(files)
    entry = {
        "id": "CMT-%03d" % (len(comments) + 1),
        "text": clean,
        "page_line": page_line or None,
        "role": role or "Reviewer",
        "author": who,
        "ts": now_iso(),
    }
    comments.append(entry)
    write_json(files.p("comments.json"), {"comments": comments})
    audit.log(files, files.pipeline_job()["job_id"], "comment", reviewer=who, after=entry)
    return entry


__all__ = ["Registry", "create_job", "import_job", "summary", "gate", "blocked_sentence", "override_gate", "decide",
           "set_record", "edit_line",
           "next_version_dir", "finalize_build", "deliver", "STAGES", "runs", "versions",
           "update_record_meta", "unregister_job", "update_speaker_roster", "list_comments", "add_comment"]
