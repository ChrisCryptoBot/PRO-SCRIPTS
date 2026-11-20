"""Review items: every place a person has to decide something.

Built from the pipeline's machine-readable outputs:
    review/recover_out.json   -> inaudible   (4 decodes; words proposed only where >= 2 agree)
    review/gaps_out.json      -> gap         (speech found in a silence the first pass skipped)
    review/speaker_audit.json -> speaker     (NAME / MAYBE / CHECK / NOLOC)
    review/findcall.json      -> record      (confirm where the record starts and ends)
    work/checks.json          -> checks      (not decisions: they clear when the build is clean)

Items are merged on every refresh by a stable key, so decisions survive re-running a stage.
A proposal is only ever a proposal: it changes nothing until apply.apply_decision() records a
person's decision.
"""
import os
import re
from collections import Counter

from .parts import read_parts, PROTECTED
from .store import JobFiles, now_iso, read_json, write_json

PREFIX = {"inaudible": "INA", "gap": "GAP", "speaker": "SPK", "record": "REC", "name": "NAM"}
INAUDIBLE = re.compile(r"\(inaudible[^)]*\)", re.I)
TOK = re.compile(r"[A-Za-z0-9']+(?:-[A-Za-z0-9']+)*")   # keeps "uh-huh", "20-plus" whole
MIN_AGREE = 2   # PROCESS.md standard 3: a word goes in only when at least two decodes agree


def _norm(tokens):
    return [t.lower().replace("’", "'") for t in tokens]


def decode_text(d):
    return " ".join(s["text"] for s in d.get("segments", [])) if d.get("segments") is not None else d.get("text", "")


def _find(seq, sub, start=0):
    if not sub:
        return start
    for i in range(start, len(seq) - len(sub) + 1):
        if seq[i:i + len(sub)] == sub:
            return i
    return -1


def fill_from_decode(decode, before, after, n=3):
    """Words a decode puts between the last n words before the hole and the first n after it.
    Shrinks the anchors if a full anchor is not found.  Returns (fill_words or None, anchored)."""
    words = TOK.findall(decode)
    low = _norm(words)
    for k in range(min(n, len(before)), -1, -1):
        b = _norm(before[len(before) - k:]) if k else []
        i = _find(low, b) if b else 0
        if i < 0:
            continue
        s = i + len(b)
        for j in range(min(n, len(after)), -1, -1):
            a = _norm(after[:j]) if j else []
            if not a:
                if not b:
                    return None, False          # no anchors at all: cannot place the words
                return words[s:s + 8] or None, True
            e = _find(low, a, s)
            if e >= 0:
                return words[s:e], True
    return None, False


def propose_fill(line_text, occurrence, decodes, prev_text="", next_text=""):
    """-> {"fill", "agree", "of", "candidates": [[fill, count]], "per_decode": [...]}.
    `fill` is None unless at least MIN_AGREE decodes give exactly the same words."""
    hits = list(INAUDIBLE.finditer(line_text))
    h = hits[occurrence]
    before = TOK.findall(line_text[:h.start()])
    after = TOK.findall(line_text[h.end():])
    if not before:
        before = TOK.findall(prev_text)
    if not after:
        after = TOK.findall(next_text)
    per, votes = [], Counter()
    for d in decodes:
        words, _ = fill_from_decode(decode_text(d), before, after)
        key = " ".join(_norm(words)) if words else ""
        per.append({"model": d["model"], "gain": d["gain"], "fill": " ".join(words) if words else ""})
        if key:
            votes[key] += 1
    cands = votes.most_common()
    best = cands[0] if cands else ("", 0)
    fill = None
    if best[1] >= MIN_AGREE:
        # keep the original casing/punctuation from the first decode that produced it
        fill = next(p["fill"] for p in per if " ".join(_norm(p["fill"].split())) == best[0])
        squashed = re.sub(r"[^a-z]", "", fill.lower())
        if any(t.replace("-", "") in squashed for t in PROTECTED):
            fill = None   # never propose protected disfluencies (G2), however a decoder spells them
    return {"fill": fill, "agree": best[1], "of": len(decodes), "candidates": [[k, c] for k, c in cands],
            "per_decode": per}


# --------------------------------------------------------------------------- builders
def resolve_line(parts, by_id, line_id, text):
    """Pipeline reports name lines by id, but ids shift when a line is inserted or removed after the
    report was made.  Keep the id if it still holds that text; otherwise find the one line that does."""
    cur = by_id.get(line_id)
    if cur is not None and cur["text"] == text:
        return line_id
    same = [p["id"] for p in parts if p["text"] == text]
    return same[0] if len(same) == 1 else None


def _neighbors(parts):
    spoken = [p for p in parts if p["code"] not in {"X", "B", "N", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK"}]
    idx = {p["id"]: i for i, p in enumerate(spoken)}
    return spoken, idx


def inaudible_items(files, parts):
    rec = read_json(os.path.join(files.review_dir(), "recover_out.json"))
    if not rec:
        return []
    spoken, idx = _neighbors(parts)
    by_id = {p["id"]: p for p in parts}
    out = []
    for clip in rec["clips"]:
        for ref in clip["refs"]:
            lid = ref.get("line_id")
            if not lid:
                continue
            lid = resolve_line(parts, by_id, lid, ref.get("text")) or lid
            cur = by_id.get(lid)
            if cur is not None and cur["text"] != ref.get("text") and INAUDIBLE.search(ref.get("text", "")):
                cur = None   # the line was rewritten since recovery ran: stale
            text = cur["text"] if cur else ref.get("text", "")
            occ = int(ref.get("occurrence", 0))
            i = idx.get(lid)
            prev_t = spoken[i - 1]["text"] if i not in (None, 0) else ""
            next_t = spoken[i + 1]["text"] if i is not None and i + 1 < len(spoken) else ""
            stale = not cur or len(INAUDIBLE.findall(text)) <= occ
            prop = None if stale else propose_fill(text, occ, clip["decodes"], prev_t, next_t)
            out.append({
                "kind": "inaudible", "key": "ina|%s|%d" % (ref.get("text", text), occ),
                "line_id": lid, "line_raw": cur["raw"] if cur else None, "occurrence": occ,
                "clip": [clip["t0"], clip["t1"]], "t_est": ref.get("t_est"),
                "evidence": {"decodes": [{"model": d["model"], "gain": d["gain"], "text": decode_text(d)}
                                         for d in clip["decodes"]], "agreement": prop},
                "proposal": ({"op": "fill", "fill": prop["fill"], "occurrence": occ}
                             if prop and prop["fill"] else None),
                "stale": stale,
            })
    return out


SPELL_SKIP = {"X", "B", "N", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK"}   # structure lines, not speech


def spelling_items(files, parts):
    """Spelling differences the draft noticed and, by the zero-guess rule, did NOT apply
    (`pro_scripts/spelling_candidates.json`, written by the smart draft):
      word_vs_spelling   a heard word close to a name spelled out elsewhere ("pemberten", P-E-M-B-E-R-T-O-N):
                         the item proposes the spelled form; a person accepts it or keeps the line as it is;
      spelling_vs_word   a spelling one letter off the word beside it (W-H-I-T-L-A-C-K after "Whitlock"):
                         nothing is proposed (either could be what was said); a person listens.
    One item per line the heard form is still on; a line a person already changed no longer matches, so its item is
    superseded on the next refresh."""
    data = read_json(files.spelling_candidates)
    if not data or not data.get("candidates"):
        return []
    out = []
    for c in data["candidates"]:
        heard, near = c.get("heard") or "", c.get("near") or ""
        if not heard or not near:
            continue
        pat = re.compile(r"(?<![A-Za-z-])" + re.escape(heard) + r"(?![A-Za-z-])", re.I)
        for p in parts:
            if p.get("code") in SPELL_SKIP or not pat.search(p.get("text") or ""):
                continue
            proposal = None
            if c.get("kind") == "word_vs_spelling":
                proposal = {"op": "edit", "text": pat.sub(near, p["text"]), "preferred": near}
                summary = "%s -> %s? (%s): listen" % (heard, near, c.get("reason") or "spelled elsewhere")
            else:
                summary = "Spelled %s next to %s: listen" % (heard, near)
            out.append({
                "kind": "name", "subkind": "spelling", "origin": "spelling",
                # keyed by the line, not by a running count: deciding one line must never shift another line's
                # item onto the decided key (it would vanish); a line that moves gets a fresh item, never none
                "key": "spl|%s|%s|%s" % (heard, near, p["id"]),
                "line_id": p["id"], "line_raw": p.get("raw"), "summary": summary,
                "evidence": {"found": heard, "preferred": near, "spelled": c.get("spelled"),
                             "reason": c.get("reason"), "candidate": c.get("kind")},
                "proposal": proposal,
            })
    return out


def gap_items(files, parts, alignment):
    g = read_json(os.path.join(files.review_dir(), "gaps_out.json"))
    if not g:
        return []
    out = []
    for gap in g["gaps"]:
        # the sweep pads each silence by 1 s on both sides; speech in the padding is the
        # neighbouring line that is already in the transcript, not skipped speech
        segs = [s for s in (gap["decodes"][0].get("segments", []) if gap["decodes"] else [])
                if TOK.search(s["text"]) and s["start"] >= gap["t0"] + 0.75 and s["start"] < gap["t1"] - 1.0]
        found = " ".join(s["text"] for s in segs).strip()
        anchor = None
        for u in alignment or []:
            if u["end"] is not None and u["end"] <= gap["t0"] + 1.5:
                anchor = u
        out.append({
            "kind": "gap", "key": "gap|%.1f|%.1f" % (gap["t0"], gap["t1"]),
            "clip": [gap["t0"], gap["t1"]], "line_id": anchor["id"] if anchor else None,
            "line_raw": None, "found": found,
            "evidence": {"decodes": [{"model": d["model"], "gain": d["gain"], "text": decode_text(d)}
                                     for d in gap["decodes"]]},
            "proposal": ({"op": "insert", "after": anchor["id"], "code": "U", "text": found}
                         if found and anchor else None),
        })
    return out


def speaker_items(files, parts, job):
    s = read_json(os.path.join(files.review_dir(), "speaker_audit.json"))
    if not s:
        return [], None
    labels = set(job.get("labels", {})) | {"C", "W", "D", "U", "K", "R", "BF", "V"}
    label_for = job.get("speakers", {}).get("label_for", {})
    by_id = {p["id"]: p for p in parts}
    out = []
    for it in s["items"]:
        it = dict(it, line_id=resolve_line(parts, by_id, it["line_id"], it["text"]) or it["line_id"])
        cur = by_id.get(it["line_id"])
        if cur is not None and cur["text"] != it["text"]:
            cur = None
        target = label_for.get(it["suggested"], it["suggested"]) if it.get("suggested") else None
        can = bool(cur and target in labels and target != "U" and cur["code"] in labels | {"U"})
        out.append({
            "kind": "speaker", "subkind": it["kind"],
            "key": "spk|%s|%s|%s" % (it["kind"], it["current"], it["text"]),   # not the id: ids shift
            "line_id": it["line_id"], "line_raw": cur["raw"] if cur else None,
            "clip": it.get("span"), "current": it["current"], "suggested": target,
            "suggested_name": it.get("suggested_name"),
            "evidence": {k: it.get(k) for k in ("scores", "margin", "own_score", "slice_share")},
            "proposal": {"op": "relabel", "code": target} if can and it["kind"] in ("NAME", "MAYBE", "CHECK") else None,
        })
    return out, {"thresholds": s["thresholds"], "prints": s["prints"], "self_test": s["self_test"],
                 "no_prints": bool(s.get("no_prints")), "single_print": bool(s.get("single_print"))}


CALL_RE = re.compile(r"\b(?:this|the)\s+next\s+matter|\bthis\s+matter\b|\bcall(?:ing)?\s+the\s+case|\bcalling\b|"
                     r"\bcause\s+(?:number|no)\b|\bstate\s+of\s+texas\s+(?:v|versus)\b|\bnumber\s+\d", re.I)
END_RE = re.compile(r"\brecess\b|\badjourned\b", re.I)
_SENT_END = re.compile(r"[.?!][\"')]?$")


def _word_index_at(words, text, pos):
    """Index of the word that covers character `pos` of " ".join(words)."""
    at = 0
    for i, w in enumerate(words):
        if pos < at + len(w) + 1:
            return i
        at += len(w) + 1
    return len(words) - 1


_LEAD_IN = re.compile(r"^\s*(?:okay|ok|all right|alright)[.,!]?\s*$", re.I)


def _lead_in(c, segs):
    """A start candidate whose segment begins the call ("99017B, Avery Stone.") right after the Court's lone
    "Okay." / "All right." (its own short segment ending within 3 s): the record starts at that lead-in, as a
    reporter writes it ("THE COURT:  Okay.  99017-B, ...")."""
    if c["kind"] != "start":
        return c
    prev = [s for s in segs if s["e"] <= c["time"] + 0.05 and c["time"] - s["e"] <= 3.0 and s["t"] < c["time"] - 0.05]
    if prev and _LEAD_IN.match(prev[-1].get("text") or ""):
        return dict(c, start_at=round(max(0.0, prev[-1]["t"] - 0.25), 2))
    return c


def refine_candidate(c, segs):
    c = _refine_candidate(c, segs)
    return _lead_in(c, segs) if c.get("start_at") is None or c.get("cause_only") else c


def _refine_candidate(c, segs):
    """Snap a findcall candidate from its recognizer segment to the words themselves.

    A segment often holds chatter before the case call ("Give me one second. ... This next matter
    is ...").  Standard 1 says the record starts at the case call, so the start moves to the first
    word of the sentence that contains the call; an end moves to the end of the "recess" sentence."""
    seg = next((s for s in segs if abs(s["t"] - c["time"]) < 0.05 and s.get("words")), None)
    if not seg:
        return c
    W = seg["words"]
    words = [w[2] for w in W]
    text = " ".join(words)
    m = (CALL_RE if c["kind"] == "start" else END_RE).search(text)
    if not m:
        return c
    i = _word_index_at(words, text, m.start())
    if c["kind"] == "start":
        j = i
        while j > 0 and not _SENT_END.search(words[j - 1]):
            j -= 1
        floor = W[j - 1][1] if j > 0 else W[j][0] - 0.25
        return dict(c, start_at=round(max(floor, W[j][0] - 0.25), 2), text_at=" ".join(words[j:]))
    k = i
    while k < len(W) - 1 and not _SENT_END.search(words[k]):
        k += 1
    j = i
    while j > 0 and not _SENT_END.search(words[j - 1]):
        j -= 1
    ceil = W[k + 1][0] if k + 1 < len(W) else W[k][1] + 0.4
    return dict(c, end_at=round(min(ceil, W[k][1] + 0.4), 2), text_at=" ".join(words[j:k + 1]))


def record_item(files):
    f = read_json(os.path.join(files.review_dir(), "findcall.json"))
    if not f:
        return []
    from .drafts import _asr_segments
    segs = _asr_segments(files.pipeline_job())
    c = [refine_candidate(x, segs) for x in f["candidates"]]
    st = record_structure(c)
    ev = {"starts": sorted([x for x in c if x["kind"] == "start"], key=lambda x: -x["score"]),
          "ends": sorted([x for x in c if x["kind"] == "end"], key=lambda x: -x["score"])}
    for k in ("problem", "choices", "other_calls"):
        if st.get(k):
            ev[k] = st[k]
    it = {"kind": "record", "key": "rec|findcall", "line_id": None, "line_raw": None, "evidence": ev,
          "proposal": st["proposal"]}
    if st.get("notice"):
        it["notice"] = st["notice"]
    return [it]


# --------------------------------------------------------------------------- record structure (M-7)
# A call is "ours" when the recognizer heard this job's cause number or defendant's name in it (findcall marks that).
# Recognizer segments split one call into pieces; candidates this close together are one call.
CALL_GAP_S = 20.0
# Only clear case-call wording counts: "the State calls its first witness" and a later mention of the cause number
# are not calls of a case.
_CALL_PHRASE = re.compile(r"\bnext\s+(?:matter|case)\b|\bthis\s+matter\b|\bcall(?:s|ed|ing)?\s+(?:the\s+)?case\b|"
                          r"\bcalling\s+(?:cause|number|the\s+matter)\b|"
                          r"\bcourt(?:\s+will)?\s+call(?:s|ing)?\s+(?:cause|case|number|the\s+(?:case|matter))\b|"
                          r"\bon\s+the\s+record\s+(?:in|on)\s+(?:cause|case|number|the\s+matter)\b|"
                          r"\bnow(?:\s+(?:call|calling|take\s+up|taking up))\s+(?:cause|case|number|the\s+(?:case|matter))\b|"
                          r"\b(?:we're|we\s+are)\s+here\s+(?:on|in)\s+(?:cause|case|number)\b", re.I)
_CASE_ID = re.compile(r"\d{3,}|\bversus\b|\bvs?\.(?=\s)", re.I)


def _mmss(t):
    t = int(round(t or 0))
    return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60) if t >= 3600 else "%d:%02d" % (t // 60, t % 60)


def _calls(starts):
    groups = []
    for x in sorted(starts, key=lambda x: x["time"]):
        if groups and x["time"] - groups[-1][-1]["time"] <= CALL_GAP_S:
            groups[-1].append(x)
        else:
            groups.append([x])
    calls = []
    for g in groups:
        best = max(g, key=lambda x: (x["score"], -x["time"]))
        ours = any(m.get("cause_match") or m.get("name_match") for m in g)
        cause = any(m.get("cause_match") for m in g)
        named = any(m.get("cause_match") and m.get("name_match") for m in g)   # number AND defendant's name together
        phrased = any(_CALL_PHRASE.search(m.get("text") or "") for m in g)
        other = (not ours) and any(_CALL_PHRASE.search(m.get("text") or "") and _CASE_ID.search(m.get("text") or "")
                                   for m in g)
        calls.append({"time": best["time"], "start": best.get("start_at", best["time"]), "text": best.get("text_at")
                      or best.get("text"), "score": best["score"], "ours": ours, "cause": cause, "named": named, "phrased": phrased,
                      "other_case": other})
    return calls


def _choice(k):
    return {"start": k["start"], "at": _mmss(k["start"]), "text": (k["text"] or "")[:160], "this_case": k["ours"]}


def record_structure(c):
    """Where the record starts and ends, and what about the recording a person must decide (M-7, standard 1).

    -> {"proposal": {op, start, end} | None, "problem": None | "no_call" | "called_twice" | "ambiguous",
        "notice": one plain sentence or None, "choices": [...], "other_calls": [...]}
    The machine proposes only when there is one clear answer.  Never silently picks between two calls of this case,
    never runs the record on into another case without saying so, and never guesses a start that was not heard."""
    starts = [x for x in c if x["kind"] == "start"]
    ends = [x for x in c if x["kind"] == "end"]
    calls = _calls(starts)
    out = {"proposal": None, "problem": None, "notice": None, "choices": [], "other_calls": []}
    if not calls:
        out.update(problem="no_call", notice="No case call was found in this recording. Listen for where the Court "
                                             "calls this case and mark the record start, or check that this is the "
                                             "right recording.")
        return out
    ours = [k for k in calls if k["ours"]]
    ours_called = [k for k in ours if k["phrased"]]
    phrased = [k for k in calls if k["phrased"]]
    if len(ours_called) >= 2:
        out.update(problem="called_twice", choices=[_choice(k) for k in ours_called],
                   notice="This case is called more than once (at %s). Listen to each and choose where the record "
                          "starts." % " and ".join(_mmss(k["start"]) for k in ours_called))
        return out
    by_cause = [k for k in ours if k["cause"]]
    named = [k for k in by_cause if k["named"]]
    if not ours_called and len(by_cause) >= 2 and len(named) == 1:
        # no worded call, but exactly one place says the cause number together with the defendant's name: that is the
        # call (a later "in cause number ..." without the name is a mention, not a second call)
        ours_called = named
    if not ours_called and len(by_cause) >= 2:
        # the cause number is heard more than once and none of it in wording we recognise as a call: never guess
        out.update(problem="called_twice", choices=[_choice(k) for k in by_cause],
                   notice="This case's cause number is heard more than once (at %s) and none of them is clearly the "
                          "case call. Listen to each and choose where the record starts." % " and ".join(
                              _mmss(k["start"]) for k in by_cause))
        return out
    if not ours and len(phrased) >= 2:
        out.update(problem="ambiguous", choices=[_choice(k) for k in phrased],
                   notice="More than one case call was heard (at %s) and none could be matched to this job's cause "
                          "number or name. Choose where this case's record starts." % " and ".join(
                              _mmss(k["start"]) for k in phrased))
        return out
    # one clear call of this case; else the strongest mention of it; else the one call heard; else the best guess
    if ours_called:
        chosen = ours_called[0]
    elif ours:
        chosen = max(ours, key=lambda k: (k["score"], -k["time"]))
    elif phrased:
        chosen = phrased[0]
    else:
        chosen = max(calls, key=lambda k: (k["score"], -k["time"]))
    others = [k for k in calls if k is not chosen and k["other_case"]]
    after = [k for k in others if k["time"] > chosen["time"]]
    limit = after[0] if after else None
    pool = [x for x in ends if x["time"] > chosen["time"] and (limit is None or x["time"] < limit["time"])]
    e = max(pool, key=lambda x: (x["score"], x["time"])) if pool else None
    end = e.get("end_at", e["end_time"]) if e else None
    notes = []
    if limit is not None:
        if end is None:
            end = round(max(chosen["start"] + 1, limit["start"] - 0.5), 2)
        notes.append("Another case is called at %s, so the record is proposed to end before it." % _mmss(limit["start"]))
    before = [k for k in others if k["time"] < chosen["time"]]
    if before:
        notes.append("Another case is called earlier (at %s); the record starts at this case's call."
                     % _mmss(before[-1]["start"]))
    out["other_calls"] = [_choice(k) for k in others]
    out["proposal"] = {"op": "record", "start": chosen["start"], "end": end}
    out["notice"] = " ".join(notes) or None
    return out


def _record_proposal(c):
    """Kept for callers that want the proposal only."""
    return record_structure(c)["proposal"]


# --------------------------------------------------------------------------- the item file
def enrich(it):
    """Populate start/end timestamps and human-readable summary consistently without altering source keys."""
    clip = it.get("clip")
    if isinstance(clip, (list, tuple)) and len(clip) >= 2:
        if it.get("start") is None:
            it["start"] = clip[0]
        if it.get("end") is None:
            it["end"] = clip[1]
    elif it.get("kind") == "record" and isinstance(it.get("proposal"), dict):
        it.setdefault("start", it["proposal"].get("start"))
        it.setdefault("end", it["proposal"].get("end"))

    if not it.get("summary"):
        kind = it.get("kind")
        prop = it.get("proposal") or {}
        if kind == "inaudible":
            ag = (it.get("evidence") or {}).get("agreement") or {}
            if prop.get("fill"):
                it["summary"] = "Agreed %s/%s: %s" % (ag.get("agree", "?"), ag.get("of", "?"), prop["fill"])
            else:
                it["summary"] = "Uncertain speech (re-listen)"
        elif kind == "gap":
            it["summary"] = ("Recovered skipped speech: %s" % it["found"]) if it.get("found") else "Skipped audio span"
        elif kind == "speaker":
            sub = it.get("subkind") or "CHECK"
            cur = it.get("current") or "?"
            sug = it.get("suggested") or "?"
            name = it.get("suggested_name") or ""
            it["summary"] = ("%s: %s -> %s%s" % (sub, cur, sug, (" (%s)" % name) if name else ""))
        elif kind == "record":
            s = prop.get("start")
            e = prop.get("end")
            if s is not None:
                it["summary"] = "Record bounds: %.1fs%s" % (s, (" - %.1fs" % e) if e is not None else "")
            elif it.get("notice"):
                it["summary"] = "Choose where the record starts"
            else:
                it["summary"] = "Confirm record start and end"
        else:
            it["summary"] = it.get("id") or kind or "Review item"
    return it


def load(files):
    d = read_json(files.items, {"items": [], "counters": {}, "checks": [], "speaker_meta": None})
    for it in d.get("items", []):
        enrich(it)
    return d


def save(files, data):
    write_json(files.items, data)


def refresh(job_path):
    """Rebuild proposals from the latest pipeline outputs and merge with existing decisions."""
    files = JobFiles(job_path)
    job = files.pipeline_job()
    parts = read_parts(files.parts_dir())
    alignment = read_json(os.path.join(files.work_dir(), "alignment.json"), [])
    data = load(files)
    spk, meta = speaker_items(files, parts, job)
    gaps = gap_items(files, parts, alignment)
    from .undrafted import run_check                # heard in the first pass but missing from the draft
    from .jobs import record_decided
    und, und_status = run_check(files, parts, job, gaps, record_decided(files))
    fresh = record_item(files) + inaudible_items(files, parts) + gaps + und + spk + spelling_items(files, parts)
    existing = {it["key"]: it for it in data["items"]}
    seen = set()
    for f in fresh:
        seen.add(f["key"])
        old = existing.get(f["key"])
        if old:
            if old["status"] == "pending":
                old.update({k: v for k, v in f.items() if k != "key"})
            continue
        n = data["counters"].get(f["kind"], 0) + 1
        data["counters"][f["kind"]] = n
        f.update(id="%s-%03d" % (PREFIX[f["kind"]], n), status="pending", created_at=now_iso(),
                 decided_by=None, decided_at=None, decision=None)
        data["items"].append(f)
    for it in data["items"]:
        # name items come from the name checks, which merge their own; only the draft's spelling items are rebuilt here
        if it["status"] == "pending" and (it.get("kind") != "name" or it.get("origin") == "spelling") \
                and it["key"] not in seen:
            it["status"] = "superseded"
    checks = read_json(os.path.join(files.work_dir(), "checks.json"))
    data["checks"] = checks["items"] if checks else []
    data["checks_built_from"] = None
    data["speaker_meta"] = meta
    data["undrafted_check"] = und_status
    save(files, data)
    return data


def apply_remap(files, remap):
    if not remap:
        return
    data = load(files)
    for it in data["items"]:
        for k in ("line_id",):
            if it.get(k) in remap:
                it[k] = remap[it[k]]
        if it.get("proposal") and it["proposal"].get("after") in remap:
            it["proposal"]["after"] = remap[it["proposal"]["after"]]
    save(files, data)


def mark_decided(files, item_id, status, who, decision):
    data = load(files)
    for it in data["items"]:
        if it["id"] == item_id:
            it.update(status=status, decided_by=who, decided_at=now_iso(), decision=decision)
            save(files, data)
            return it
    raise KeyError(item_id)


def counts(data):
    c = Counter(it["kind"] for it in data["items"] if it["status"] == "pending")
    und = sum(1 for it in data["items"] if it["status"] == "pending" and it.get("subkind") == "undrafted")
    blocking = sum(1 for x in data.get("checks", []) if x.get("blocking"))
    return {"inaudible": c["inaudible"], "gaps": c["gap"], "undrafted": und, "speakers": c["speaker"], "names": c["name"],
            "record": c["record"], "checks_blocking": blocking,
            "checks_advisory": sum(1 for x in data.get("checks", []) if not x.get("blocking"))}
