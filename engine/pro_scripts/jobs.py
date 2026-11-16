"""Jobs: registry, create/import, decisions on review items, versioned builds, delivery gate."""
import datetime as _dt
import hashlib
import json
import os
import re
import shutil

from . import audit, items as items_mod
from .apply import Conflict, apply_decision
from .parts import parts_hash, read_parts
from .stages import STAGES, runs, stage_table
from .store import JobFiles, now_iso, read_json, write_json

RECORD_DEFAULTS = {"title": "", "client": "", "case_id": None, "format_profile": "texas_ufm_hearing",
                   "hearing_type": "", "hearing_date": "", "volume": 1, "deadline": None, "rush": False,
                   "assignee": None, "rate_per_page": 2.0, "human_finishing": False, "expected_names": [],
                   "notes": "", "tags": [], "created_at": None, "created_by": None, "status": "active"}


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


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper() or "JOB"


def create_job(settings, reg, f, who):
    """Create a new job folder in the PROCESS.md layout and register it.
    f: title, case_surname, hearing_type, hearing_date (YYYY-MM-DD), cause, audio_path, expected_names,
       labels {key: "MR. NAME:"}, client, deadline, rush, assignee, rate_per_page, human_finishing ..."""
    date = f["hearing_date"]
    case = f.get("case_surname") or "Case"
    jd = os.path.join(settings.jobs_root, slug(case).title(), "%s_%s" % (date, slug(f.get("hearing_type") or "HEARING")))
    if os.path.exists(os.path.join(jd, "job.json")):
        raise Conflict("a job already exists at %s" % jd)
    os.makedirs(os.path.join(jd, "parts"), exist_ok=True)
    audio = f.get("audio_path") or ""
    if audio:
        adir = os.path.join(os.path.dirname(jd), "audio")
        os.makedirs(adir, exist_ok=True)
        dst = os.path.join(adir, os.path.basename(audio))
        if os.path.abspath(audio) != os.path.abspath(dst):
            shutil.copy2(audio, dst)
        audio = dst
    job_id = "%s_%s_%s" % (case.lower(), date, slug(f.get("hearing_type") or "hearing").lower())
    names = [n for n in f.get("expected_names", []) if n.strip()]
    prompt = "Court hearing. %s%s, Your Honor." % (", ".join(names), (", Number " + f["cause"]) if f.get("cause") else "")
    pj = {"job_id": job_id, "case": f.get("case_title", ""), "audio": audio, "asr_prompt": prompt,
          "body_minutes": [0, 9999],
          "out_docx": os.path.join(jd, "pro_scripts", "deliverables", "current", "%s.docx" % slug(f.get("title") or job_id)),
          "allow_placeholders": ["[________]", "[____]"], "labels": f.get("labels", {}),
          "speakers": {"names": f.get("speaker_names", {}), "label_for": {}, "refs": {}},
          "front": {}, "cert": {}}
    write_json(os.path.join(jd, "job.json"), pj)
    jp = os.path.join(jd, "job.json")
    files = JobFiles(jp)
    rec = dict(RECORD_DEFAULTS)
    rec.update({k: v for k, v in f.items() if k in RECORD_DEFAULTS})
    rec.update(created_at=now_iso(), created_by=who, expected_names=names)
    write_json(files.record, rec)
    reg.add(job_id, jp, "created")
    audit.log(files, job_id, "imported", reviewer=who, after={"created": jd})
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
    return pj["job_id"]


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


def summary(job_path):
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, dict(RECORD_DEFAULTS))
    data = items_mod.load(files)
    st = stage_table(files)
    vs = versions(files)
    body = pj.get("body_minutes", [0, 9999])
    return {"job_id": pj["job_id"], "record": rec, "case": pj.get("case"), "audio": pj.get("audio"),
            "body_minutes": body, "record_confirmed": not (body[0] == 0 and body[1] >= 9999),
            "stages": st, "open_items": items_mod.counts(data),
            "pages": vs[-1]["pages"] if vs else None, "versions": vs,
            "alignment": alignment_state(files), "gate": gate(job_path, files=files, data=data, st=st, vs=vs)}


def gate(job_path, files=None, data=None, st=None, vs=None):
    """The seven delivery standards from the design (PROCESS.md as checks)."""
    files = files or JobFiles(job_path)
    data = data or items_mod.load(files)
    st = st or stage_table(files)
    vs = vs if vs is not None else versions(files)
    ran = {r["stage"]: r.get("status") == "done" for r in st}
    pend = lambda k: sum(1 for it in data["items"] if it["kind"] == k and it["status"] == "pending")
    pj = files.pipeline_job()
    body = pj.get("body_minutes", [0, 9999])
    latest = vs[-1] if vs else None
    cur_in = _inputs_hash(files)
    rows = [
        ("record", "Record starts at the Court's case call", not (body[0] == 0 and body[1] >= 9999),
         "body %s-%s min" % tuple(body)),
        ("inaudible", "Every (inaudible) re-listened", ran.get("recover", False) and pend("inaudible") == 0,
         "%d still pending" % pend("inaudible") if ran.get("recover") else "recovery not run"),
        ("gaps", "Skipped speech reviewed (word for word)", ran.get("gaps", False) and pend("gap") == 0,
         "%d pending" % pend("gap") if ran.get("gaps") else "sweep not run"),
        ("speakers", "Speaker labels voice-checked", ran.get("speakers", False) and pend("speaker") == 0,
         "%d flags pending" % pend("speaker") if ran.get("speakers") else "speaker check not run"),
        ("names", "Names verified at the audio or sent to reporter", pend("name") == 0, "%d pending" % pend("name")),
        ("checks", "No blocking format problems", bool(latest) and latest.get("blocking") == 0,
         ("%d blocking" % latest["blocking"]) if latest else "not built"),
        ("current", "Built from the current version", bool(latest) and latest.get("inputs_sha256") == cur_in,
         "v%d" % latest["version"] if latest else "not built"),
    ]
    out = [{"id": a, "label": b, "ok": bool(c), "detail": d} for a, b, c, d in rows]
    return {"rows": out, "ready": all(r["ok"] for r in out), "met": sum(r["ok"] for r in out), "of": len(out)}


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
    after = [round(start_s / 60.0, 2), round(end_s / 60.0, 2) if end_s else 9999]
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
    write_json(os.path.join(vdir, "manifest.json"), m)
    audit.log(files, pj["job_id"], "built", reviewer=who, after={"version": version, "pages": m["pages"],
                                                                  "blocking": m["blocking"]}, output_sha256=sha)
    return m


def deliver(settings, job_path, version, who, to=None):
    """Copy one built version to the delivery folder.  Refuses unless the gate is fully met."""
    files = JobFiles(job_path)
    g = gate(job_path)
    if not g["ready"]:
        raise Conflict("delivery is locked: %d of %d standards met" % (g["met"], g["of"]), gate=g)
    vs = {v["version"]: v for v in versions(files)}
    m = vs.get(version)
    if not m:
        raise Conflict("no version %s" % version)
    dest = os.path.join(settings.delivery_dir, os.path.basename(os.path.dirname(files.dir)) + " - " +
                        os.path.basename(files.dir))
    os.makedirs(dest, exist_ok=True)
    sent = []
    for k in ("docx", "pdf"):
        if m.get(k):
            shutil.copy2(os.path.join(files.dir, m[k]), dest)
            sent.append(os.path.basename(m[k]))
    notes = os.path.join(files.ps, "review_notes.txt")
    if os.path.exists(notes):
        stamp = _dt.date.today().strftime("%b_%d_%Y").upper()
        shutil.copy2(notes, os.path.join(dest, "REVIEW_NOTES_%s.txt" % stamp))
        sent.append("REVIEW_NOTES_%s.txt" % stamp)
    m["delivered"].append({"at": now_iso(), "by": who, "to": to or dest, "files": sent})
    write_json(os.path.join(files.deliverables, "v%d" % version, "manifest.json"), m)
    audit.log(files, files.pipeline_job()["job_id"], "delivered", reviewer=who, after={"version": version,
                                                                                      "to": to or dest, "files": sent})
    return {"to": dest, "files": sent}


__all__ = ["Registry", "create_job", "import_job", "summary", "gate", "decide", "set_record", "edit_line",
           "next_version_dir", "finalize_build", "deliver", "STAGES", "runs"]
