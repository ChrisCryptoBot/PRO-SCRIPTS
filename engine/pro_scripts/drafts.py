"""First draft of the part files from the first-pass ASR (the "Drafting" step of PROCESS.md).

On the command line this step was done by hand.  In the app a person starts it with one click
after confirming the record window; it writes part01.txt with:
  * the proceedings heading and the hearing date line (Texas UFM page 5 layout),
  * one UNIDENTIFIED SPEAKER turn per ASR segment inside the confirmed record,
  * a MARK: adjourn anchor at the end for the index.
Every turn starts as U: on purpose: speakers are named by the reviewer and the voice check,
never guessed.  Nothing is overwritten: if part files with content already exist, it refuses
unless the person explicitly asks to replace them (the old files are kept as a snapshot).
"""
import datetime as _dt
import glob
import json
import os
import re
import shutil

from . import audit
from .parts import parts_hash
from .store import JobFiles, atomic_write_text, now_iso, write_json


class DraftError(Exception):
    pass


def _asr_segments(job, tag="main"):
    """Same reading and de-duplication rule as the pipeline's common.read_asr()."""
    p = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", job["job_id"], "asr_%s.jsonl" % tag)
    if not os.path.exists(p):
        return []
    recs = [json.loads(ln) for ln in open(p, encoding="utf-8") if ln.strip()]
    kept = [r for r in recs if r.get("c") is None or r["t"] < r["c"] * 60 + r.get("step", 240) - 0.5]
    kept.sort(key=lambda r: r["t"])
    return kept


def _ordinal(n):
    return "%d%s" % (n, "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def _date_line(hearing_date):
    try:
        d = _dt.date.fromisoformat(hearing_date)
    except (TypeError, ValueError):
        return None
    return "(%s %s, %d)" % (d.strftime("%B"), _ordinal(d.day), d.year)


def _clean(text):
    t = re.sub(r"\s+", " ", text or "").strip()
    return t


TURN_PAUSE_AFTER_SENTENCE = 0.45   # s of silence after . ? ! that usually means the speaker changed
TURN_PAUSE_ANY = 1.5               # s of silence that starts a new turn even mid-sentence


def _turns(segments, b0, b1):
    return [t for _s, _e, t in _turns_timed(segments, b0, b1)]


def _turns_timed(segments, b0, b1):
    """Turn texts inside the record.  Recognizer segments do not follow speakers (one segment can
    hold the Court and counsel; one sentence can be cut across two segments), so with word timings
    the words are re-grouped: a new turn starts after a sentence end followed by a pause, or after
    any long pause.  Words outside the record are dropped (standard 1)."""
    words, fallback = [], []
    for s in segments:
        if s.get("words"):
            words += [(w[0], w[1], w[2].strip()) for w in s["words"]
                      if w[0] >= b0 - 0.05 and w[1] <= b1 + 0.05 and w[2].strip()]
        else:
            mid = (s["t"] + s["e"]) / 2.0
            if b0 <= mid <= b1:
                fallback.append((s["t"], _clean(s.get("text"))))
    if not words:
        return [(t0, t0, t) for t0, t in sorted(fallback)]
    words.sort()
    turns, cur = [], [words[0]]
    for prev, w in zip(words, words[1:]):
        gap = w[0] - prev[1]
        if gap >= TURN_PAUSE_ANY or (gap >= TURN_PAUSE_AFTER_SENTENCE and re.search(r"[.?!][\"')]?$", prev[2])):
            turns.append(cur)
            cur = []
        cur.append(w)
    turns.append(cur)
    return [(t[0][0], t[-1][1], _join_words([x[2] for x in t])) for t in turns]


def _join_words(ws):
    """Join recognizer word tokens: contractions and punctuation tokens attach to the previous word
    ("o" + "'clock" -> "o'clock")."""
    out = ""
    for w in ws:
        if out and (w[0] in "'’.,?!;:%)" or w.lower() in ("n't",)):
            out += w
        else:
            out += (" " if out else "") + w
    return _clean(out)


def _carried_code(t0, t1, carry):
    """The speaker of the old line this new turn overlaps most (at least half of the new turn, or 1 s), else None."""
    best, best_ov = None, 0.0
    for a, b, code in carry or ():
        ov = min(t1, b) - max(t0, a)
        if ov > best_ov:
            best, best_ov = code, ov
    need = min(1.0, max(0.05, (t1 - t0) * 0.5))
    return best if best and best_ov >= need else None


def old_speakers(files):
    """[(start, end, code)] for the labeled spoken lines of the current draft, from its alignment, but only when that
    alignment belongs to this exact draft (otherwise times and lines would not match and nothing is carried)."""
    from .parts import read_parts
    meta = None
    try:
        meta = json.load(open(os.path.join(files.work_dir(), "alignment.meta.json"), encoding="utf-8"))
        al = json.load(open(os.path.join(files.work_dir(), "alignment.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not meta or meta.get("parts_sha256") != parts_hash(files.parts_dir()):
        return []
    codes = {p["id"]: p["code"] for p in read_parts(files.parts_dir())}
    return [(u["start"], u["end"], codes[u["id"]]) for u in al
            if u.get("start") is not None and codes.get(u["id"]) not in (None, "U", "N", "X", "B", "P", "S", "MARK", "+")]


def draft_lines(segments, body_minutes, hearing_date=None, carry=None):
    b0, b1 = body_minutes[0] * 60.0, body_minutes[1] * 60.0
    out = ["// First draft from the first-pass recognizer. Every turn starts as UNIDENTIFIED SPEAKER (U:).",
           "// Relabel speakers in the workspace; the voice check suggests names once a few lines are labeled.",
           "N:                   P-R-O-C-E-E-D-I-N-G-S:",
           "N:"]
    dl = _date_line(hearing_date)
    if dl:
        # same column as the builder's sample page 5 date line ("(July 10th, 2025)" after 25 spaces)
        out.append("N: " + " " * max(0, int(round(33.5 - len(dl) / 2.0))) + dl)
        out.append("N:")
    n = 0
    for t0, t1, t in _turns_timed(segments, b0, b1):
        if not re.search(r"[A-Za-z0-9]", t):
            continue
        out.append("%s: %s" % (_carried_code(t0, t1, carry) or "U", t))
        n += 1
    out.append("MARK: adjourn")
    return out, n


def make_first_draft(job_path, who, overwrite=False, smart_speakers=False, auto_record=False, window=None):
    """window: (start_min, end_min or None) -- a PROPOSED record window (for example the case call that
    findcall located).  The draft then covers only that window.  A proposed window is not a decision:
    the record is confirmed only when a person accepts it (jobs.record_decided), never by this function.
    Without a window, auto_record drafts the whole recording and still leaves the record unconfirmed."""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    body = pj.get("body_minutes") or [0, 9999]
    if body[0] == 0 and body[1] >= 9999 and not auto_record and not window:
        raise DraftError("Confirm the record start first: the draft only covers the record (standard 1).")
    segs = _asr_segments(pj)
    if not segs:
        asr = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", pj["job_id"], "asr_main.jsonl")
        if os.path.exists(asr):          # transcription ran and heard nothing (a silent or very short recording)
            raise DraftError("No speech was recognized in this recording, so there is nothing to draft. Check that "
                             "this is the right recording and that it plays on this PC.")
        raise DraftError("Run Transcription first: there is no first-pass text to draft from.")
    if body[0] == 0 and body[1] >= 9999 and (auto_record or window):
        max_e = max((float(s.get("e") or s.get("t") or 0) for s in segs), default=0.0)
        whole_end = round(max_e / 60.0 + 0.5, 4)
        if window and window[0] is not None:
            w_end = window[1] if window[1] else whole_end
            body = [round(float(window[0]), 4), round(float(w_end), 4)]
        else:
            body = [0.0, whole_end]
        pj["body_minutes"] = body
        write_json(files.job_path, pj)
    parts_dir = files.parts_dir()
    os.makedirs(parts_dir, exist_ok=True)
    existing = sorted(glob.glob(os.path.join(parts_dir, "part*.txt")))
    has_content = any(open(p, encoding="utf-8-sig").read().strip() for p in existing)
    before = parts_hash(parts_dir) if existing else None
    snapshot = None
    # a redraft (the record window changed) keeps the speakers already named: each new turn takes the label of the
    # old line it overlaps in time; lines nobody had named stay U
    carry = old_speakers(files) if has_content else []
    if has_content:
        if not overwrite:
            raise DraftError("Part files already have text. Replacing them needs an explicit confirmation.")
        snapshot = os.path.join(files.snapshots, "before_redraft_" + now_iso().replace(":", "").replace("-", ""))
        shutil.copytree(parts_dir, snapshot)
        for p in existing:
            os.remove(p)
    rec = json.load(open(files.record, encoding="utf-8")) if os.path.exists(files.record) else {}
    lines, n = draft_lines(segs, body, rec.get("hearing_date"), carry=carry)
    carried = sum(1 for ln in lines if re.match(r"^(?!U:|N:|MARK:|//)[A-Za-z0-9+]+:", ln))
    if n == 0:
        raise DraftError("No recognized speech falls inside the record window. Check the record start and end.")
    atomic_write_text(os.path.join(parts_dir, "part01.txt"), "\n".join(lines) + "\n")
    if smart_speakers:
        from .smart_draft import upgrade_job_transcript
        upg = upgrade_job_transcript(job_path, who, overwrite=True, keep_roster=bool(carry))
        return {**upg, "replaced": bool(has_content), "carried": carried}
    after = parts_hash(parts_dir)
    audit.log(files, pj["job_id"], "drafted", reviewer=who, before=before, after={"turns": n, "file": "part01.txt"},
              input_sha256=before, output_sha256=after, snapshot=os.path.basename(snapshot) if snapshot else None,
              source="first-pass ASR (asr_main.jsonl)", body_minutes=body, carried_speakers=carried)
    return {"turns": n, "parts_sha256": after, "replaced": bool(has_content), "carried": carried}
