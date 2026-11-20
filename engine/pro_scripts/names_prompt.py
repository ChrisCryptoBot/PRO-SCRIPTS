"""The recognizer's "expected names" prompt: built automatically, ranked, capped, and always editable (E-2).

Whisper reads only a short prompt, about the last 200 tokens, so which names go in matters.  This module is the ONE
place that decides.  It gathers names from the job, the case papers, the per-case glossary and the court directory,
ranks them, draws a cut line where the budget runs out, and writes the exact prompt to the job (`asr_prompt` in
job.json, which the pipeline reads) and to the audit log.

Rules it keeps:
  - the reporter's edits always win: a name they added, pinned, reordered, respelled or removed stays that way, and
    a later automatic refresh only ever appends new candidates (a removed name is remembered, not re-added);
  - pinned names are never dropped by the cut line;
  - names the first pass wrote two ways are SUGGESTIONS only, never added without a person;
  - nothing here is final until the reporter has had the chance to edit: `confirmed` stays false until they save.

Names are the user's own data and are never sent anywhere; the stored file lives in the job's pro_scripts folder.
"""
import hashlib
import os
import re

from . import audit
from .store import JobFiles, now_iso, read_json, write_json

STORE = "expected_names.json"
TOKEN_LIMIT = 200                 # what the recognizer effectively reads; names past it are not sent
PREFIX = "Court hearing. "
SOURCE_WEIGHT = {"reporter": 120, "job": 100, "papers": 80, "case": 70, "curriculum": 50, "directory": 40}
ROLE_WEIGHT = {"judge": 12, "party": 15, "attorney": 10, "witness": 8, "clerk": 3}
SOURCE_LABEL = {"reporter": "added by you", "job": "from the job", "papers": "from the case papers",
                "case": "from the case glossary", "curriculum": "from the course glossary", "directory": "from the court directory"}

_TITLES = {"mr", "mrs", "ms", "miss", "dr", "judge", "hon", "honorable", "justice", "atty"}
_STOP = {
    "THE", "AND", "FOR", "OF", "STATE", "TEXAS", "COUNTY", "DISTRICT", "COURT", "CAUSE", "NO", "NUMBER", "PLAINTIFF",
    "DEFENDANT", "NOTICE", "DEPOSITION", "SUBPOENA", "EXHIBIT", "ATTORNEY", "COUNSEL", "ASSISTANT", "HEARING",
    "MOTION", "ORDER", "PEOPLE", "UNITED", "STATES", "AMERICA", "YOUR", "HONOR", "JANUARY", "FEBRUARY", "MARCH", "APRIL",
    "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER", "MONDAY", "TUESDAY", "WEDNESDAY",
    "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY", "REPORTER", "CLERK", "BAILIFF", "WITNESS", "DEPONENT", "JUDICIAL",
    "PROCEEDINGS", "TRANSCRIPT", "VOLUME", "PAGE", "SAMPLE", "DEFENSE", "PROSECUTION", "INC", "LLC", "ESQ",
}
_HEARING_WORDS = {"hearing", "motion", "deposition", "trial", "arraignment", "bond", "sentencing", "plea", "docket",
                  "conference", "revocation", "pretrial", "status", "continuance", "suppress", "matter"}
_NAME = r"[A-Z][A-Za-z'’\-]+(?:[ \t]+(?:[A-Z]\.|[A-Z][A-Za-z'’\-]+)){0,3}"      # a name never runs over a line break


# --------------------------------------------------------------------------- small helpers
def norm(name):
    """A comparison key: lower case, no punctuation, no titles."""
    toks = [t for t in re.sub(r"[^a-z0-9 ]", " ", (name or "").lower().replace("’", "'")).split() if t not in _TITLES]
    return " ".join(toks)


def _clean(name):
    n = re.sub(r"\s+", " ", (name or "").strip(" ,.;:()\"'"))
    n = re.sub(r"^(?:Mr|Mrs|Ms|Miss|Dr|Hon|Judge|Honorable|Justice)\.?\s+", "", n)
    return n.strip()


def _ok_name(name, allow_single=False):
    toks = name.split()
    if not toks or len(name) < 3:
        return False
    if any(t.strip(".,").upper() in _STOP for t in toks):
        return False
    if len(toks) == 1 and not allow_single:
        return False
    return True


def estimate_tokens(text):
    """A deliberately conservative token count: no tokenizer is available in the app environment, so count every
    word as one token per three letters (rounded up) and every punctuation mark as one."""
    words = re.findall(r"[A-Za-z0-9'’\-]+", text or "")
    punct = len(re.findall(r"[^\w\s'’\-]", text or ""))
    return sum(max(1, -(-len(w) // 3)) for w in words) + punct


def confusability(name):
    """0 to 30: how likely the recognizer is to mis-spell this name.  Unusual spellings score high."""
    s, why = 0, []
    for tok in re.split(r"\s+", name):
        t = tok.strip(".,")
        low = t.lower()
        if len(t) >= 8:
            s += 4
            why.append("long")
        if "'" in t or "’" in t or "-" in t:
            s += 4
            why.append("apostrophe or hyphen")
        if re.search(r"[qxz]|ph|gh|ck|ie|ae|ou|ow", low):
            s += 3
            why.append("unusual spelling")
        if re.search(r"(.)\1", low):
            s += 2
        if re.search(r"(ez|ski|sen|ova|ian|ois|eau|son|ley)$", low):
            s += 2
        if re.search(r"[a-z][A-Z]", t):
            s += 4
            why.append("capital inside the name")
    return min(30, s), sorted(set(why))


# --------------------------------------------------------------------------- reading names out of papers
def extract_from_papers(text):
    """Role-aware names from a notice, docket sheet, charging document, motion or earlier transcript.
    Returns {"names": [{"name", "role", "why"}], "cause": str|None, "court": str|None}.  Heuristics, not magic:
    every result is a candidate the reporter can remove."""
    text = text or ""
    found, seen = [], set()

    def add(raw, role, why, allow_single=False):
        n = _clean(raw)
        if not _ok_name(n, allow_single):
            return
        k = norm(n)
        if k in seen:
            return
        seen.add(k)
        found.append({"name": n, "role": role, "why": why})

    for m in re.finditer(r"(?:Presiding[ \t]+Judge|Judge|Hon\.|Honorable|Justice)[ \t]*[:.]?[ \t]*(" + _NAME + ")", text):
        add(m.group(1), "judge", "named as the judge")
    for m in re.finditer(r"(" + _NAME + r"),?[ \t]+(?:Assistant[ \t]+)?(?:District[ \t]+|County[ \t]+|State[ \t]+|Defense[ \t]+)?(?:Attorney|Counsel|Esq\.?)\b", text):
        add(m.group(1), "attorney", "named as an attorney")
    for m in re.finditer(r"(?:Attorney|Counsel)(?:[ \t]+for[ \t]+[A-Za-z ]{3,30})?[ \t]*[:,][ \t]*(" + _NAME + ")", text):
        add(m.group(1), "attorney", "named as an attorney")
    for m in re.finditer(r"(?:State of [A-Z][a-z]+|The State|People|United States)[ \t]+(?:v\.?|vs\.?|versus)[ \t]+(" + _NAME + ")", text):
        add(m.group(1), "party", "named as a party")
    for m in re.finditer(r"(" + _NAME + r"),?[ \t]+(?:the[ \t]+)?(?:Defendant|Plaintiff|Petitioner|Respondent)\b", text):
        add(m.group(1), "party", "named as a party")
    for m in re.finditer(r"(?:Defendant|Plaintiff|Petitioner|Respondent)[ \t]*[:,][ \t]*(" + _NAME + ")", text):
        add(m.group(1), "party", "named as a party")
    for m in re.finditer(r"(?:Witness|Deponent|Deposition[ \t]+of|Oral[ \t]+Deposition[ \t]+of)[ \t]*[:,]?[ \t]*(" + _NAME + ")", text):
        add(m.group(1), "witness", "named as a witness")
    for m in re.finditer(r"\b(?:MR|MS|MRS|MISS)\.[ \t]+([A-Z][A-Za-z'’\-]{2,})", text):
        add(m.group(1).title() if m.group(1).isupper() else m.group(1), "", "addressed as a Mr. or Ms.", allow_single=True)
    cause = None
    m = re.search(r"(?:Cause|Case)\s+(?:No\.?|Number)\s*[:.]?\s*([A-Z0-9][A-Z0-9\-]{2,})", text)
    if m:
        cause = m.group(1)
    court = None
    m = re.search(r"(\d+(?:st|nd|rd|th)\s+(?:Judicial\s+)?District\s+Court|[A-Z][a-z]+\s+County\s+Court(?:\s+at\s+Law)?)", text)
    if m:
        court = m.group(1)
    return {"names": found, "cause": cause, "court": court}


def _party_names_from_title(title):
    out = []
    t = re.sub(r",?\s*Cause\s+No\.?.*$", "", title or "", flags=re.I)
    m = re.search(r"\b(?:v\.?|vs\.?|versus)\s+(" + _NAME + ")", t)
    if m:
        keep = []
        for tok in _clean(m.group(1)).split():                     # stop where the case title turns into the hearing
            if tok.lower().strip(".,") in _HEARING_WORDS or tok.strip(".,").upper() in _STOP:
                break
            keep.append(tok)
        if keep:
            out.append(" ".join(keep))
    return [n for n in out if _ok_name(n, allow_single=True)]       # a surname alone is how a party is spoken of


# --------------------------------------------------------------------------- state
def _path(files):
    return files.p(STORE)


def load(files):
    s = read_json(_path(files), None)
    if not isinstance(s, dict) or s.get("version") != 1:
        s = {"version": 1, "entries": [], "job_names": [], "seeded": False, "manual_order": False, "confirmed": False,
             "prompt_off": False, "prompt": None, "updated_at": None}
    return s


def _new_id(entries):
    n = 1 + max([int(e["id"][1:]) for e in entries if re.fullmatch(r"n\d+", e.get("id", ""))] or [0])
    return "n%d" % n


def _find(entries, key):
    for e in entries:
        if norm(e["name"]) == key or key in {norm(v) for v in e.get("variants", [])}:
            return e
    return None


def merge_candidates(state, candidates):
    """Add new automatic candidates.  Existing entries (and removed ones) are never changed in order or removed;
    an existing entry only learns an extra source, role or spoken variant."""
    entries = state["entries"]
    for c in candidates:
        name = _clean(c["name"])
        key = norm(name)
        if not key:
            continue
        hit = _find(entries, key)
        if hit is None and len(key.split()) == 1:                       # a bare surname of a name we already have
            hit = next((e for e in entries if norm(e["name"]).split()[-1:] == [key]), None)
            if hit is not None and key not in {norm(v) for v in hit["variants"]}:
                hit["variants"].append(name)
        if hit is not None:
            if c["source"] not in hit["sources"]:
                hit["sources"].append(c["source"])
            if not hit.get("role") and c.get("role"):
                hit["role"] = c["role"]
            if c.get("why") and c["why"] not in hit.setdefault("whys", []):
                hit["whys"].append(c["why"])
            continue
        entries.append({"id": _new_id(entries), "name": name, "variants": [], "sources": [c["source"]],
                        "role": c.get("role") or "", "whys": [c["why"]] if c.get("why") else [],
                        "pinned": False, "origin": "reporter" if c["source"] == "reporter" else "auto",
                        "removed": False})
    return state


# --------------------------------------------------------------------------- ranking, cut line, prompt
def _score(e):
    best = max((SOURCE_WEIGHT.get(s, 0) for s in e["sources"]), default=0)
    conf, _ = confusability(e["name"])
    return best + ROLE_WEIGHT.get(e.get("role"), 0) + conf + 2 * (len(e["sources"]) - 1)


def _reason(e, rank, below):
    bits = []
    if e["pinned"]:
        bits.append("pinned")
    bits.append(", ".join(SOURCE_LABEL.get(s, s) for s in e["sources"]))
    if e.get("role"):
        bits.append(e["role"])
    conf, why = confusability(e["name"])
    if why:
        bits.append("easy to mis-hear (" + ", ".join(why) + ")")
    if below:
        bits.append("below the line: not sent to the recognizer")
    return "; ".join(bits)


def build(state, cause=None):
    """Rank the live entries, draw the cut line, and make the exact prompt.  Pure: touches only `state`."""
    live = [e for e in state["entries"] if not e.get("removed")]
    if state.get("manual_order"):
        order = {e["id"]: i for i, e in enumerate(live)}
        ranked = sorted(live, key=lambda e: (not e["pinned"], order[e["id"]]))
    else:
        order = {e["id"]: i for i, e in enumerate(live)}
        ranked = sorted(live, key=lambda e: (not e["pinned"], -_score(e), order[e["id"]]))
    tail = (", Number %s" % cause) if cause else ""
    base = estimate_tokens(PREFIX + tail + ".")
    used, included, over, cut = base, [], False, False
    for e in ranked:
        cost = estimate_tokens(e["name"]) + 1                           # the comma
        if e["pinned"]:
            included.append(e)                                          # never dropped, even over budget
            used += cost
            over = over or used > TOKEN_LIMIT
        elif not cut and used + cost <= TOKEN_LIMIT:
            included.append(e)
            used += cost
        else:
            cut = True                                                  # one straight line: everything below is cut
    inc_ids = {e["id"] for e in included}
    cut_index = len(included) if len(included) < len(ranked) else None
    # the recognizer drops the START of a long prompt, so the most important names go last
    text = PREFIX + ", ".join(e["name"] for e in reversed(included)) + tail + "." if included else ""
    out = []
    for i, e in enumerate(ranked):
        below = e["id"] not in inc_ids
        out.append(dict(e, rank=i + 1, below_line=below, reason=_reason(e, i + 1, below)))
    state["prompt"] = {"text": text, "tokens": estimate_tokens(text), "limit": TOKEN_LIMIT, "included": len(included),
                       "total": len(ranked), "cut_index": cut_index, "over_budget": over, "base_tokens": base,
                       "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                       "how": "conservative estimate: one token per three letters, one per punctuation mark"}
    return out


# --------------------------------------------------------------------------- gathering from a job
def _paper_texts(files):
    d = os.path.join(files.dir, "attachments")
    if not os.path.isdir(d):
        return
    from .smart_draft import extract_text_from_upload
    for fn in sorted(os.listdir(d)):
        if os.path.splitext(fn)[1].lower() not in (".txt", ".docx", ".rtf", ".md", ".text"):
            continue
        path = os.path.join(d, fn)
        try:
            if os.path.getsize(path) > 2_000_000:
                continue
            yield fn, extract_text_from_upload(fn, open(path, "rb").read())
        except Exception:
            continue                                                    # an unreadable paper adds nothing


def gather(job_path, state, case=None, directory=None):
    """Automatic candidates from every source.  `case` is the per-case glossary record (or None); `directory` is the
    court directory list.  Returns (candidates, cause_from_papers)."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {}) or {}
    c, cause = [], None

    def add(name, source, role="", why=""):
        if name and str(name).strip():
            c.append({"name": str(name).strip(), "source": source, "role": role, "why": why})

    add(rec.get("judge"), "job", "judge", "judge on the job")
    for n in state.get("job_names") or []:
        add(n, "job", "", "entered on the job")
    for n in _party_names_from_title(rec.get("title") or pj.get("case") or ""):
        add(n, "job", "party", "party in the case title")
    fm = read_json(files.p("front_matter.json"), {}) or {}
    f = fm.get("fields") or {}
    add(f.get("judge"), "job", "judge", "judge on the cover page")
    add(f.get("defendant"), "job", "party", "defendant on the cover page")
    for a in (f.get("state") or {}).get("attorneys") or []:
        add(a.get("name"), "job", "attorney", "attorney on the cover page")
    add((f.get("defense") or {}).get("name"), "job", "attorney", "defense attorney on the cover page")
    for fn, text in _paper_texts(files) or []:
        r = extract_from_papers(text)
        cause = cause or r["cause"]
        for n in r["names"]:
            add(n["name"], "papers", n["role"], "%s in %s" % (n["why"], fn))
    for g in (case or {}).get("glossary") or []:
        add(g.get("preferred") or g.get("term"), "case", "", "in the case glossary")
    try:
        from .curriculum import find_matching_terms
        papers_txt = " ".join([txt for _, txt in (_paper_texts(files) or [])])
        full_ctx = " ".join([rec.get("title") or "", rec.get("hearing_type") or "", papers_txt])
        for match in find_matching_terms(full_ctx):
            add(match.get("term"), "curriculum", "legal term", "matched in case text (course glossary)")
    except Exception:
        pass
    court = (rec.get("court") or "").strip().lower()
    for d in directory or []:
        dc = (d.get("court") or "").strip().lower()
        if d.get("always") or not dc or (court and (dc in court or court in dc)):
            add(d.get("name"), "directory", d.get("role") or "", "in the court directory")
    return c, cause


def _commit(files, state, who, reason, cause=None, log=True):
    """Rank, write the prompt to the job and the record, remember the state, and log what was sent."""
    if cause:
        state["paper_cause"] = cause
    ranked = build(state, (read_json(files.record, {}) or {}).get("cause") or state.get("paper_cause"))
    state["updated_at"] = now_iso()
    pj = files.pipeline_job()
    text = "" if state.get("prompt_off") else state["prompt"]["text"]
    before = pj.get("asr_prompt")
    if before != text:
        pj["asr_prompt"] = text
        write_json(files.job_path, pj)
    rec = read_json(files.record, {}) or {}
    rec["expected_names"] = [e["name"] for e in state["entries"] if not e.get("removed")]
    write_json(files.record, rec)
    write_json(_path(files), state)
    if log and (before != text or reason):
        audit.log(files, pj["job_id"], "names_prompt", reviewer=who, before=before, after=text, note=reason,
                  tokens=state["prompt"]["tokens"], names_sent=state["prompt"]["included"],
                  names_total=state["prompt"]["total"], confirmed=bool(state.get("confirmed")),
                  prompt_off=bool(state.get("prompt_off")))
    return ranked


def rebuild(job_path, who="VeriKat Auto", reason="built automatically", case=None, directory=None, rerank=False):
    """Gather from every source, add what is new, and write the prompt.  Safe to call at any time: it never
    removes or reorders anything the reporter has touched."""
    files = JobFiles(job_path)
    state = load(files)
    if rerank:
        state["manual_order"] = False
    if not state.get("seeded"):                       # a job from before this module: its list becomes the job's names
        rec0 = read_json(files.record, {}) or {}
        state["job_names"] = [str(n).strip() for n in (rec0.get("expected_names") or []) if str(n).strip()]
        state["seeded"] = True
    cands, cause = gather(job_path, state, case=case, directory=directory)
    merge_candidates(state, cands)
    rec = read_json(files.record, {}) or {}
    return _commit(files, state, who, reason, cause=rec.get("cause") or cause)


def set_job_names(job_path, names, who, case=None, directory=None):
    """The names typed on the job (new-job form, job details).  A name the reporter had removed comes back, because
    typing it again is an explicit act."""
    files = JobFiles(job_path)
    state = load(files)
    state["seeded"] = True
    state["job_names"] = [str(n).strip() for n in names if str(n).strip()]
    keys = {norm(n) for n in state["job_names"]}
    for e in state["entries"]:
        if e.get("removed") and norm(e["name"]) in keys:
            e["removed"] = False
    cands, cause = gather(job_path, state, case=case, directory=directory)
    merge_candidates(state, cands)
    rec = read_json(files.record, {}) or {}
    return _commit(files, state, who, "names on the job changed", cause=rec.get("cause") or cause)


# --------------------------------------------------------------------------- the reporter's edits
def save_edits(job_path, items, who, confirmed=True):
    """The reporter saves the list exactly as they arranged it.  `items`: ordered dicts with name, optional id,
    variants, pinned.  Names left out are removed (an automatic one is remembered so it is not re-added); the order
    given is the order used."""
    files = JobFiles(job_path)
    state = load(files)
    by_id = {e["id"]: e for e in state["entries"]}
    keep, seen = [], set()
    for it in items:
        name = _clean(it.get("name", ""))
        if not name:
            continue
        e = by_id.get(it.get("id"))
        if e is None:
            e = {"id": _new_id(state["entries"] + keep), "name": name, "variants": [], "sources": ["reporter"],
                 "role": it.get("role") or "", "whys": ["added by you"], "pinned": False, "origin": "reporter",
                 "removed": False}
        else:
            e = dict(e)
            if norm(name) != norm(e["name"]):
                e["origin"] = "reporter"
                e["name"] = name
            e["removed"] = False
        e["variants"] = [v for v in dict.fromkeys(_clean(v) for v in (it.get("variants") or [])) if v and norm(v) != norm(e["name"])]
        e["pinned"] = bool(it.get("pinned"))
        if it.get("role") is not None:
            e["role"] = it["role"]
        seen.add(e["id"])
        keep.append(e)
    for e in state["entries"]:
        if e["id"] in seen:
            continue
        if e["origin"] == "auto":
            keep.append(dict(e, removed=True))                          # remembered, so an automatic refresh skips it
    state["entries"] = keep
    state["manual_order"] = True
    if confirmed:
        state.update(confirmed=True, confirmed_by=who, confirmed_at=now_iso())
    rec = read_json(files.record, {}) or {}
    return _commit(files, state, who, "edited by the reporter", cause=rec.get("cause"))


def set_prompt_enabled(job_path, enabled, who="VeriKat Auto"):
    """The gold-set hook: run transcription with the prompt off and on, same names, and compare name accuracy.
    Off writes an empty `asr_prompt`; the list is kept untouched, and on writes back the exact same prompt."""
    files = JobFiles(job_path)
    state = load(files)
    state["prompt_off"] = not enabled
    return _commit(files, state, who, "prompt turned %s for a measurement" % ("on" if enabled else "off"))


# --------------------------------------------------------------------------- suggestions from the first pass
_COMMON_CAPS = {"the", "this", "that", "your", "honor", "court", "judge", "yes", "no", "okay", "all", "right", "counsel",
                "mister", "miss", "state", "texas", "defendant", "thank", "sir", "ma'am", "and", "but", "now", "well",
                "mr", "ms", "mrs", "dr", "monday", "tuesday", "wednesday", "thursday", "friday", "january", "february",
                "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"}


def _skeleton(w):
    w = re.sub(r"[^a-z]", "", w.lower())
    return w[:1] + re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouyhw]", "", w[1:]))


def suggest_from_first_pass(texts, known=()):
    """Names the first pass wrote two different ways.  `texts`: transcript strings.  Never added automatically."""
    known_keys = set()
    for k in known:
        known_keys.update(norm(k).split())
    counts = {}
    for t in texts:
        for m in re.finditer(r"\b([A-Z][a-z]{3,})\b", t):
            w = m.group(1)
            if w.lower() in _COMMON_CAPS:
                continue
            before = t[:m.start()]
            if re.search(r"(?:^|[.?!]\s+)$", before) and not re.search(r"\b(?:Mr|Ms|Mrs|Dr|Miss)\.\s+$", before):
                continue                                           # the first word of a sentence is capitalized anyway
            counts[w] = counts.get(w, 0) + 1
    groups = {}
    for w, n in counts.items():
        groups.setdefault(_skeleton(w), []).append((w, n))
    out = []
    for sk, ws in groups.items():
        if len(ws) >= 2 and not any(norm(w) in known_keys for w, _ in ws):
            ws.sort(key=lambda x: -x[1])
            out.append({"spellings": [w for w, _ in ws], "counts": [n for _, n in ws]})
    return sorted(out, key=lambda g: -sum(g["counts"]))


def spelled_suggestions(cand_file, texts, known=(), already=()):
    """A name spelled out in the hearing that the draft also heard another way (the draft's spelling candidates):
    both spellings are offered, the spelled one first.  Never added automatically; nothing already listed."""
    known_keys = set()
    for k in known:
        known_keys.update(norm(k).split())
    shown = {norm(s) for g in already for s in g.get("spellings") or []}
    joined = " ".join(texts)
    out, seen = [], set()
    for c in cand_file.get("candidates") or []:
        spelled = re.sub(r"[^A-Za-z]", "", c.get("spelled") or "").title()
        other = c.get("heard") if c.get("kind") == "word_vs_spelling" else c.get("near")
        other = re.sub(r"[^A-Za-z']", "", other or "")
        if len(spelled) < 3 or not other or norm(spelled) == norm(other):
            continue
        other = other[:1].upper() + other[1:]
        pair = (norm(spelled), norm(other))
        if pair in seen or any(p in known_keys or p in shown for p in pair):
            continue
        seen.add(pair)
        counts = [max(1, len(re.findall(r"\b%s\b" % re.escape(w), joined, re.I))) for w in (spelled, other)]
        out.append({"spellings": [spelled, other], "counts": counts, "source": "spelled"})
    return out


# --------------------------------------------------------------------------- what the API shows
def payload(job_path, ranked=None, last_sent_sha=None, texts=None):
    """The list as the panel shows it: ranked, with the cut line, the exact prompt and any suggestions."""
    files = JobFiles(job_path)
    state = load(files)
    if ranked is None:
        ranked = build(state, (read_json(files.record, {}) or {}).get("cause"))
    p = state.get("prompt") or {}
    sent = "" if state.get("prompt_off") else (p.get("text") or "")
    sent_sha = hashlib.sha256(sent.encode("utf-8")).hexdigest()
    known = [e["name"] for e in state["entries"]]
    sugg = suggest_from_first_pass(texts or [], known=known) if texts else []
    sugg += spelled_suggestions(read_json(files.spelling_candidates, {}) or {}, texts or [], known, sugg)
    return {
        "entries": ranked,
        "prompt": {k: p.get(k) for k in ("text", "tokens", "limit", "included", "total", "cut_index", "over_budget", "base_tokens", "how")}
                  | {"sent": sent, "sent_sha256": sent_sha, "prompt_off": bool(state.get("prompt_off"))},
        "confirmed": bool(state.get("confirmed")), "confirmed_by": state.get("confirmed_by"),
        "manual_order": bool(state.get("manual_order")),
        "changed_since_transcription": (last_sent_sha is not None and sent_sha != last_sent_sha),
        "suggestions": sugg,
        "warning": ("The pinned names alone are more than the recognizer reads; the earliest-listed pinned names may "
                    "be ignored." if p.get("over_budget") else None),
    }
