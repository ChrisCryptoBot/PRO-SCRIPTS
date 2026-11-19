"""Workspace-wide store and deterministic local AI-free helpers.

Stored atomically in settings.data_root (PLAN.md §2.2):
    workspace.json   billing defaults, local model defaults, optional AI provider config
    profile.json     default reporter certificate identity
    members.json     team roster & roles
    cases.json       case directory, speaker rosters, and spelling glossaries
    invoices.json    client invoices backed by job deliverable page counts

Everything here runs 100% locally with zero external AI API dependencies.
"""
import datetime as _dt
import difflib
import html as _html
import os
import re

from . import audit, items as items_mod
from .parts import parts_hash, read_parts
from .store import JobFiles, now_iso, read_json, write_json

DEFAULT_WORKSPACE = {
    "default_rate_per_page": 2.0,
    # Decided 2026-11-16: $2.00/page, Net 30; human finishing is what the page rate buys.
    # No finishing surcharge and no rush premium have been decided, so both start neutral.
    "human_finishing_rate": 0.0,
    "rush_multiplier": 1.0,
    "net_days": 30,
    # The proven first-pass model (PROCESS.md step 2).
    "default_whisper_model": "medium.en",
    # E-4: where the recognizer runs ("auto" = an NVIDIA card with CUDA when there is one, else the processor) and how
    # many processor threads it uses (4 = what every run used before E-4)
    "compute_device": "auto",
    "cpu_threads": 4,
    # E-1: a folder the engine watches for new recordings (off until a person turns it on)
    "watch_folder": "",
    "watch_enabled": False,
    "watch_move_processed": False,      # off: the inbox is never written to; on: finished files move to _processed
    "ai_assist": {
        "mode": "local_only",
        "provider": "none",
        "endpoint": "",
        "model": "",
        "external_api_configured": False,
        "note": "Transcription, multi-decode consensus, voice-printing, glossary scans, and index extraction run locally on this PC with no API key required.",
    },
}

DEFAULT_PROFILE = {
    "full_name": "",
    "short_name": "",
    "csr": "",
    "expires": "",
    "title": "Official Court Reporter",
}

DEFAULT_MEMBERS = [
    {
        "id": "mem-1",
        "name": "Riley Scopist",
        "email": "riley@local.workstation",
        "role": "Admin",
        "active": True,
        "csr": "",
        "expires": "",
        "short_name": "R. Scopist",
        "title": "Senior Scopist",
        "pin": "",
        "license_key": "VKPRO-LOCAL-WORKSTATION",
        "created_at": "2026-01-01T00:00:00",
    },
    {
        "id": "mem-2",
        "name": "Pat Example",
        "email": "pat.example@example.com",
        "role": "Reporter",
        "active": True,
        "csr": "0000",
        "expires": "12/31/2030",
        "short_name": "P. Example",
        "title": "Official Court Reporter",
        "pin": "",
        "license_key": "VKPRO-DEMO-0000",
        "created_at": "2026-01-01T00:00:00",
    },
]


def _p(settings, name):
    return os.path.join(settings.data_root, name)


# --------------------------------------------------------------------------- workspace settings & profile
def get_workspace(settings):
    raw = read_json(_p(settings, "workspace.json"), {}) or {}
    out = dict(DEFAULT_WORKSPACE)
    ai = dict(DEFAULT_WORKSPACE["ai_assist"])
    ai.update(raw.get("ai_assist") or {})
    out.update({k: v for k, v in raw.items() if k != "ai_assist"})
    out["ai_assist"] = ai
    out["delivery_dir"] = settings.delivery_dir
    out["jobs_root"] = settings.jobs_root
    return out


def update_workspace(settings, patch):
    cur = get_workspace(settings)
    cur.pop("delivery_dir", None)
    cur.pop("jobs_root", None)
    if "ai_assist" in patch and isinstance(patch["ai_assist"], dict):
        cur["ai_assist"] = dict(cur["ai_assist"], **patch["ai_assist"])
    for k in ("default_rate_per_page", "human_finishing_rate", "rush_multiplier", "net_days", "default_whisper_model",
              "watch_folder", "watch_enabled", "watch_move_processed", "compute_device", "cpu_threads"):
        if k in patch and patch[k] is not None:
            cur[k] = patch[k]
    if cur.get("compute_device") not in ("auto", "cpu", "cuda"):
        cur["compute_device"] = "auto"
    try:
        cur["cpu_threads"] = max(1, int(cur.get("cpu_threads") or 4))
    except (TypeError, ValueError):
        cur["cpu_threads"] = 4
    write_json(_p(settings, "workspace.json"), cur)
    return get_workspace(settings)


# --------------------------------------------------------------------------- court directory (E-2)
def get_court_directory(settings):
    """Judges, clerks and regular attorneys a reporter meets again and again: [{name, role, court, always}]."""
    data = read_json(_p(settings, "court_directory.json"), {"entries": []}) or {"entries": []}
    return [e for e in data.get("entries", []) if isinstance(e, dict) and (e.get("name") or "").strip()]


def set_court_directory(settings, entries):
    clean = []
    for e in entries or []:
        name = re.sub(r"\s+", " ", str((e or {}).get("name") or "")).strip()
        if name:
            clean.append({"name": name, "role": str(e.get("role") or "").strip(),
                          "court": str(e.get("court") or "").strip(), "always": bool(e.get("always"))})
    write_json(_p(settings, "court_directory.json"), {"entries": clean})
    return clean


def names_context(settings, reg, job_path):
    """What the expected-names prompt needs beyond the job itself: the job's case glossary and the court directory."""
    rec = read_json(JobFiles(job_path).record, {}) or {}
    case = None
    if rec.get("case_id"):
        try:
            case = next((c for c in list_cases(settings, reg) if c["id"] == rec["case_id"]), None)
        except Exception:
            case = None
    return case, get_court_directory(settings)


def _default_member_profile(member):
    out = dict(DEFAULT_PROFILE)
    out["full_name"] = member.get("name", "")
    out["short_name"] = member.get("short_name", "")
    out["csr"] = member.get("csr", "")
    out["expires"] = member.get("expires", "")
    out["title"] = member.get("title") or (
        "Official Court Reporter" if member.get("role") == "Reporter" else "Senior Scopist"
    )
    return out


def get_profile(settings, who=None):
    raw = read_json(_p(settings, "profile.json"), {}) or {}
    if who and who.strip():
        who_key = who.strip().lower()
        by_user = raw.get("by_user") or {}
        if who_key in by_user and isinstance(by_user[who_key], dict):
            out = dict(DEFAULT_PROFILE)
            for k in DEFAULT_PROFILE:
                if k in by_user[who_key]:
                    out[k] = str(by_user[who_key][k] or "")
            return out
        # Seed from matching member roster entry if not saved yet in profile.json
        for m in list_members(settings):
            if (m.get("name") or "").strip().lower() == who_key or (m.get("email") or "").strip().lower() == who_key:
                return _default_member_profile(m)
        out = dict(DEFAULT_PROFILE)
        out["full_name"] = who.strip()
        return out

    out = dict(DEFAULT_PROFILE)
    for k in DEFAULT_PROFILE:
        if k in raw and raw[k] is not None:
            out[k] = str(raw[k])
    return out


def update_profile(settings, patch, who=None):
    raw = read_json(_p(settings, "profile.json"), {}) or {}
    by_user = dict(raw.get("by_user") or {})
    target_who = (who or (patch or {}).get("who") or "").strip()

    if target_who:
        cur = get_profile(settings, who=target_who)
        for k in DEFAULT_PROFILE:
            if k in patch and patch[k] is not None:
                cur[k] = str(patch[k]).strip()
        by_user[target_who.lower()] = dict(cur)
        # Update active top-level snapshot as well, while preserving by_user map for every user
        next_raw = {k: cur[k] for k in DEFAULT_PROFILE}
        next_raw["by_user"] = by_user
        write_json(_p(settings, "profile.json"), next_raw)

        # Keep matching member roster record in sync with scoped CSR/expiration
        members = list_members(settings)
        changed_mem = False
        for m in members:
            if (m.get("name") or "").strip().lower() == target_who.lower():
                m["csr"] = cur["csr"]
                m["expires"] = cur["expires"]
                m["short_name"] = cur["short_name"]
                m["title"] = cur["title"]
                changed_mem = True
        if changed_mem:
            write_json(_p(settings, "members.json"), {"members": members})
        return cur

    cur = get_profile(settings)
    for k in DEFAULT_PROFILE:
        if k in patch and patch[k] is not None:
            cur[k] = str(patch[k]).strip()
    next_raw = dict(cur)
    if by_user:
        next_raw["by_user"] = by_user
    if cur.get("full_name"):
        by_user[cur["full_name"].lower()] = dict(cur)
        next_raw["by_user"] = by_user
    write_json(_p(settings, "profile.json"), next_raw)
    return cur


# --------------------------------------------------------------------------- team members
def _normalize_member(m):
    out = dict(m)
    out.setdefault("csr", "")
    out.setdefault("expires", "")
    out.setdefault("short_name", "")
    out.setdefault("title", "")
    out.setdefault("pin", "")
    out.setdefault("license_key", "VKPRO-LOCAL-WORKSTATION")
    return out


def list_members(settings):
    path = _p(settings, "members.json")
    data = read_json(path)
    if data is None:
        data = {"members": [dict(m) for m in DEFAULT_MEMBERS]}
        write_json(path, data)
    return [_normalize_member(m) for m in data.get("members", [])]


def upsert_member(settings, payload, member_id=None):
    members = list_members(settings)
    name = (payload.get("name") or "").strip()
    if not name and not member_id:
        raise ValueError("member name is required")
    extra_keys = ("name", "email", "role", "active", "csr", "expires", "short_name", "title", "pin", "license_key")
    if member_id:
        for m in members:
            if m["id"] == member_id:
                for k in extra_keys:
                    if k in payload and payload[k] is not None:
                        m[k] = str(payload[k]).strip() if isinstance(payload[k], str) else payload[k]
                write_json(_p(settings, "members.json"), {"members": members})
                if any(k in payload and payload[k] is not None for k in ("csr", "expires", "short_name", "title")):
                    update_profile(
                        settings,
                        {k: payload[k] for k in ("csr", "expires", "short_name", "title") if payload.get(k) is not None},
                        who=m["name"],
                    )
                return _normalize_member(m)
        raise KeyError(member_id)
    next_n = len(members) + 1
    existing_ids = {m["id"] for m in members}
    while f"mem-{next_n}" in existing_ids:
        next_n += 1
    entry = {
        "id": f"mem-{next_n}",
        "name": name,
        "email": (payload.get("email") or "").strip(),
        "role": payload.get("role") or "Scopist",
        "active": bool(payload.get("active", True)),
        "csr": str(payload.get("csr") or "").strip(),
        "expires": str(payload.get("expires") or "").strip(),
        "short_name": str(payload.get("short_name") or "").strip(),
        "title": str(payload.get("title") or "").strip(),
        "pin": str(payload.get("pin") or "").strip(),
        "license_key": str(payload.get("license_key") or "VKPRO-LOCAL-WORKSTATION").strip(),
        "created_at": now_iso(),
    }
    members.append(entry)
    write_json(_p(settings, "members.json"), {"members": members})
    update_profile(
        settings,
        {
            "full_name": entry["name"],
            "short_name": entry["short_name"],
            "csr": entry["csr"],
            "expires": entry["expires"],
            "title": entry["title"] or ("Official Court Reporter" if entry["role"] == "Reporter" else "Senior Scopist"),
        },
        who=entry["name"],
    )
    return entry


def delete_member(settings, member_id):
    members = list_members(settings)
    kept = [m for m in members if m["id"] != member_id]
    if len(kept) == len(members):
        raise KeyError(member_id)
    write_json(_p(settings, "members.json"), {"members": kept})
    return {"deleted": member_id}


# --------------------------------------------------------------------------- cases, glossaries & speaker rosters
def _slug_case(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "case"


def _load_raw_cases(settings):
    data = read_json(_p(settings, "cases.json"), {"cases": []}) or {"cases": []}
    return data.get("cases", [])


def _save_raw_cases(settings, cases):
    write_json(_p(settings, "cases.json"), {"cases": cases})


def _extract_cause(case_str):
    m = re.search(r"Cause\s+No\.?\s*([A-Za-z0-9-]+)", case_str or "", re.I)
    return m.group(1) if m else ""


def list_cases(settings, reg):
    stored = {c["id"]: dict(c) for c in _load_raw_cases(settings)}
    by_key = {}
    for c in stored.values():
        c.setdefault("glossary", [])
        c.setdefault("speakers", [])
        c["jobs"] = []
        by_key[(c.get("cause") or c.get("title") or c["id"]).lower()] = c

    for job_id, meta in reg.all().items():
        jpath = meta.get("path")
        if not jpath or not os.path.exists(jpath):
            continue
        files = JobFiles(jpath)
        pj = files.pipeline_job()
        rec = read_json(files.record, {}) or {}
        case_title = pj.get("case") or rec.get("title") or job_id
        cause = _extract_cause(case_title) or (pj.get("front", {}).get("1", "").replace("CAUSE NO.", "").strip())
        cid = rec.get("case_id")
        target = stored.get(cid) if cid and cid in stored else None
        if target is None:
            lookup = (cause or case_title).lower()
            target = by_key.get(lookup)
        if target is None:
            cid_new = _slug_case(cause or case_title)
            if cid_new in stored:
                target = stored[cid_new]
            else:
                speakers = []
                for code, label in (pj.get("labels") or {}).items():
                    speakers.append(
                        {
                            "code": code,
                            "label": label,
                            "name": (pj.get("speakers") or {}).get("names", {}).get(code, ""),
                            "role": "Counsel" if label.startswith(("MR.", "MS.")) else "Participant",
                        }
                    )
                target = {
                    "id": cid_new,
                    "title": case_title,
                    "cause": cause,
                    "court": "",
                    "judge": "",
                    "notes": "",
                    "glossary": [
                        {"term": n, "category": "Expected Name", "preferred": n, "notes": ""}
                        for n in (rec.get("expected_names") or [])
                    ],
                    "speakers": speakers,
                    "derived": True,
                    "jobs": [],
                }
                stored[cid_new] = target
                by_key[(cause or case_title).lower()] = target
        target.setdefault("jobs", []).append(
            {
                "job_id": job_id,
                "case": case_title,
                "hearing_date": rec.get("hearing_date") or "",
                "status": rec.get("status", "active"),
            }
        )
    return list(stored.values())


def upsert_case(settings, payload, case_id=None):
    cases = _load_raw_cases(settings)
    cid = case_id or payload.get("id") or _slug_case(payload.get("cause") or payload.get("title") or "case")
    existing = next((c for c in cases if c["id"] == cid), None)
    if existing is None:
        existing = {
            "id": cid,
            "title": (payload.get("title") or cid).strip(),
            "cause": (payload.get("cause") or "").strip(),
            "court": (payload.get("court") or "").strip(),
            "judge": (payload.get("judge") or "").strip(),
            "notes": payload.get("notes") or "",
            "glossary": payload.get("glossary") or [],
            "speakers": payload.get("speakers") or [],
            "updated_at": now_iso(),
        }
        cases.append(existing)
    else:
        for k in ("title", "cause", "court", "judge", "notes", "glossary", "speakers"):
            if k in payload and payload[k] is not None:
                existing[k] = payload[k]
        existing["updated_at"] = now_iso()
    _save_raw_cases(settings, cases)
    return existing


def delete_case(settings, case_id):
    cases = _load_raw_cases(settings)
    kept = [c for c in cases if c["id"] != case_id]
    if len(kept) == len(cases):
        raise KeyError(case_id)
    _save_raw_cases(settings, kept)
    return {"deleted": case_id}


def apply_case_to_job(settings, reg, case_id, job_path, who):
    all_cases = {c["id"]: c for c in list_cases(settings, reg)}
    case_obj = all_cases.get(case_id)
    if not case_obj:
        raise KeyError(case_id)
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {}) or {}
    before_names = list(rec.get("expected_names") or [])

    spk_labels = dict(pj.get("labels") or {})
    spk_names = dict((pj.get("speakers") or {}).get("names") or {})
    for sp in case_obj.get("speakers", []):
        code = (sp.get("code") or "").strip().upper()
        if not code:
            continue
        if sp.get("label"):
            spk_labels[code] = sp["label"].strip()
        if sp.get("name"):
            spk_names[code] = sp["name"].strip()

    pj["labels"] = spk_labels
    pj.setdefault("speakers", {})["names"] = spk_names
    rec["case_id"] = case_id
    if case_obj.get("cause") and not rec.get("cause"):
        rec["cause"] = case_obj["cause"]
    write_json(files.job_path, pj)
    write_json(files.record, rec)
    # the case glossary is one source of the recognizer's expected names; the prompt is built in ONE place
    from . import names_prompt
    names_prompt.rebuild(job_path, who, "case glossary applied", case=case_obj, directory=get_court_directory(settings))
    merged_names = list((read_json(files.record, {}) or {}).get("expected_names") or [])
    audit.log(
        files,
        pj["job_id"],
        "comment",
        reviewer=who,
        before={"expected_names": before_names},
        after={"case_id": case_id, "expected_names": merged_names, "labels": spk_labels},
        note="Synced case glossary and speaker roster",
    )
    return {"case_id": case_id, "expected_names": merged_names, "labels": spk_labels}


# --------------------------------------------------------------------------- deterministic local glossary scan & index assist
def scan_glossary_consistency(job_path, settings, reg, extra_terms=None):
    """Pure-Python spelling & capitalization consistency scanner (zero external AI API).

    Compares transcript lines against case glossary, job expected_names, and speaker names
    using exact lowercase matches and high-similarity difflib matching (>= 0.82), creating
    actionable `name` review items (`NAM-xxx`) in pro_scripts/review_items.json.
    """
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {}) or {}
    parts = read_parts(files.parts_dir())

    canonical = []
    for n in rec.get("expected_names") or []:
        if n and str(n).strip():
            canonical.append(str(n).strip())
    for n in (pj.get("speakers") or {}).get("names", {}).values():
        if n and str(n).strip():
            canonical.append(str(n).strip())
    cid = rec.get("case_id")
    if cid:
        for c in list_cases(settings, reg):
            if c["id"] == cid:
                for g in c.get("glossary", []):
                    val = (g.get("preferred") or g.get("term") or "").strip()
                    if val:
                        canonical.append(val)
    for n in extra_terms or []:
        if n and str(n).strip():
            canonical.append(str(n).strip())

    # Preserve order while deduplicating by lowercase form
    canon_map = {}
    for term in canonical:
        canon_map.setdefault(term.lower(), term)

    findings = []
    seen_keys = set()
    skip_codes = {"X", "B", "N", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK"}

    for part in parts:
        if part["code"] in skip_codes:
            continue
        text = part["text"]
        # 1) Multi-word or single-word exact case mismatches
        for low, target in canon_map.items():
            pat = re.compile(r"\b" + re.escape(target) + r"\b", re.I)
            for m in pat.finditer(text):
                found_str = m.group(0)
                if found_str != target:
                    suggested_line = text[: m.start()] + target + text[m.end() :]
                    k = f"name|{part['id']}|{target}|{found_str}"
                    if k not in seen_keys:
                        seen_keys.add(k)
                        findings.append(
                            {
                                "key": k,
                                "line_id": part["id"],
                                "line_raw": part["raw"],
                                "found": found_str,
                                "preferred": target,
                                "reason": "capitalization",
                                "suggested_text": suggested_line,
                            }
                        )

        # 2) Close fuzzy token variant for single-word proper names (>= 5 chars)
        word_matches = list(re.finditer(r"\b[A-Za-z][A-Za-z'-]{4,}\b", text))
        single_targets = {t.lower(): t for t in canon_map.values() if " " not in t and len(t) >= 5}
        for wm in word_matches:
            tok = wm.group(0)
            tlow = tok.lower()
            if tlow in single_targets:
                continue
            # Avoid suggesting near-misses against common lowercase function words unless capitalized
            if not tok[0].isupper():
                continue
            for clow, ctarget in single_targets.items():
                ratio = difflib.SequenceMatcher(None, tlow, clow).ratio()
                if ratio >= 0.82:
                    suggested_line = text[: wm.start()] + ctarget + text[wm.end() :]
                    k = f"name|{part['id']}|{ctarget}|{tok}"
                    if k not in seen_keys:
                        seen_keys.add(k)
                        findings.append(
                            {
                                "key": k,
                                "line_id": part["id"],
                                "line_raw": part["raw"],
                                "found": tok,
                                "preferred": ctarget,
                                "reason": f"spelling similarity ({int(ratio * 100)}%)",
                                "suggested_text": suggested_line,
                            }
                        )

    data = items_mod.load(files)
    existing_keys = {it["key"]: it for it in data["items"]}
    added = 0
    for f in findings:
        if f["key"] in existing_keys:
            continue
        n = data["counters"].get("name", 0) + 1
        data["counters"]["name"] = n
        data["items"].append(
            {
                "id": f"NAM-{n:03d}",
                "kind": "name",
                "key": f["key"],
                "status": "pending",
                "created_at": now_iso(),
                "decided_by": None,
                "decided_at": None,
                "decision": None,
                "line_id": f["line_id"],
                "line_raw": f["line_raw"],
                "summary": f"{f['found']} -> {f['preferred']} ({f['reason']})",
                "evidence": {"found": f["found"], "preferred": f["preferred"], "reason": f["reason"]},
                "proposal": {"op": "edit", "text": f["suggested_text"], "preferred": f["preferred"]},
            }
        )
        added += 1
    # Record that the check ran (and against what), so the delivery gate can tell "ran, found nothing" from
    # "never ran" and from "ran on an older draft".
    data["name_check"] = {"at": now_iso(), "parts_sha256": parts_hash(files.parts_dir()),
                          "terms": len(canon_map), "matches": len(findings)}
    items_mod.save(files, data)
    return {"terms_checked": len(canon_map), "matches": len(findings), "added": added}


def suggest_index_spec(job_path):
    """Deterministically build a draft index_spec.json from transcript tags & job metadata."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {}) or {}
    parts = read_parts(files.parts_dir())

    witnesses = []
    seen_wit = set()
    marks = []
    for p in parts:
        c, t = p["code"], p["text"].strip()
        if c in ("S", "WIT") and t and t not in seen_wit:
            seen_wit.add(t)
            segs = t.split()
            witnesses.append({"key": t, "first": segs[0] if segs else t, "last": " ".join(segs[1:])})
        elif c == "SW" and t:
            for w in [x.strip() for x in t.split(",") if x.strip()]:
                if w not in seen_wit:
                    seen_wit.add(w)
                    segs = w.split()
                    witnesses.append({"key": w, "first": segs[0], "last": " ".join(segs[1:])})
        elif c == "MARK" and t and t not in marks:
            marks.append(t)

    date_str = rec.get("hearing_date") or ""
    if date_str:
        try:
            d = _dt.date.fromisoformat(date_str)
            date_str = d.strftime("%B %d, %Y")
        except ValueError:
            pass
    if not date_str:
        date_str = "Hearing Date"

    items_before = []
    items_after = []
    for m in marks:
        low = m.lower()
        if "adjourn" in low or "conclud" in low or "recess" in low:
            items_after.append(["Proceedings Concluded", m])
        elif "call" in low or "order" in low:
            items_before.append(["Case Called", m])
        else:
            items_after.append([m.replace("_", " ").title(), m])

    return {
        "vol": str(rec.get("volume") or "1"),
        "date": date_str,
        "witnesses": witnesses,
        "items_before": items_before,
        "items": items_after,
        "state": [],
        "def": [],
    }
