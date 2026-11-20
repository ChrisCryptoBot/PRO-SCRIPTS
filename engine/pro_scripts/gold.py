"""Gold-set scoring (M-8): the machine's draft against a person-verified reference transcript.

Pure functions, no engine state: `tools/gold_eval.py` runs the chain on each gold hearing and hands the results here.
The metrics are those of PRODUCTION_READINESS.md section 6.2; the regression rule is section 6.4.

Inputs for one hearing
  reference   the verified transcript, one turn per line "CODE: text" (codes as in the gold config's speakers);
              "(inaudible)" where the audio is truly inaudible.  Structure lines (MARK:, N:, ...) are ignored.
  lines       the machine draft BEFORE any person's edit: [{id, code, text, start, end}] (spoken turns only;
              start/end in seconds from the alignment, None where unknown).
  items       the review items the machine raised: [{id, kind, line_id, clip|start/end, proposal, occurrence}].
  names       the expected proper names (for name accuracy).
  speaker_map machine speaker code -> reference code (None for UNIDENTIFIED or no match).

How words are compared: lower case, punctuation dropped, hyphens split ("R-E-Y-E-S" -> r e y e s), "(inaudible)"
is one token.  The word alignment is an exact edit-distance alignment inside each stretch that differs, anchored on
the longest matching runs (difflib), so a 3-hour hearing scores in seconds; the word error rate can be very slightly
above the true minimum on long, heavily wrong stretches, never below it.
"""
import difflib
import re
import unicodedata

INAUD = "<inaudible>"
STRUCTURE = {"X", "B", "N", "P", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK", "+"}
TITLES = {"mr", "ms", "mrs", "miss", "dr", "judge", "officer", "the", "of", "and", "your", "honor", "deputy",
          "detective", "sergeant", "attorney"}
_INA_RE = re.compile(r"\(\s*inaudible[^)]*\)", re.I)
_LINE = re.compile(r"^([A-Za-z0-9+]+):\s?(.*)$")

# the release-target metrics of section 6.3 (plus word error rate, so a speed change cannot quietly cost accuracy,
# section 7A) and which way is better.  A run that moves any of them the wrong way fails the change (6.4).
# Each has a tolerance: how much worse it may get before the change fails.  Zero for what must never slip (an
# omission nobody flagged, a wrong word written over true silence, a missed record start, a name); a little for rates
# that move by one word or one turn on a small set when the hardware or batching changes (E-4).  --strict sets all
# tolerances to zero.
GATED = (("undetected_omissions", "lower", 0), ("records_missed", "lower", 0),
         ("inaudible_false_negatives", "lower", 0), ("name_accuracy_checked", "higher", 0),
         ("omission_flag_recall", "higher", 0), ("flag_precision", "higher", 0.02),
         ("speaker_accuracy_checked", "higher", 0.01), ("wer", "lower", 0.005))


# --------------------------------------------------------------------------- words
_SPELLED = re.compile(r"(?<![a-z0-9])(?:[a-z]-){2,}[a-z](?![a-z0-9])")


def tokens(text):
    """Words to compare.  A name spelled out in the handbook's form ("R-E-Y-E-S") is ONE word, "spelled:reyes": the
    draft writing it some other way ("REYES", "R E Y E S") is one error, not five missing words."""
    t = unicodedata.normalize("NFKC", text or "").lower().replace("’", "'")
    t = _INA_RE.sub(" \x00 ", t)
    t = _SPELLED.sub(lambda m: " \x01" + m.group(0).replace("-", "") + " ", t)
    t = re.sub(r"[-–—/]", " ", t)
    t = re.sub(r"[^a-z0-9'\x00\x01 ]", " ", t)
    out = []
    for w in t.split():
        w = w.strip("'")
        if w == "\x00":
            out.append(INAUD)
        elif w.startswith("\x01"):
            out.append("spelled:" + w[1:])
        elif w:
            out.append(w)
    return out


def parse_reference(text):
    """'CODE: text' lines -> [{code, text}] spoken turns (structure codes and comments skipped)."""
    turns = []
    for raw in (text or "").splitlines():
        if not raw.strip() or raw.startswith("//"):
            continue
        m = _LINE.match(raw.strip())
        if not m or m.group(1).upper() in STRUCTURE:
            continue
        turns.append({"code": m.group(1), "text": m.group(2).strip()})
    return turns


def _dp(ref, hyp, i1, i2, j1, j2):
    """Exact edit-distance alignment of ref[i1:i2] with hyp[j1:j2] -> ops."""
    n, m = i2 - i1, j2 - j1
    if n == 0:
        return [("ins", None, j1 + k) for k in range(m)]
    if m == 0:
        return [("del", i1 + k, None) for k in range(n)]
    if n * m > 4_000_000:                                   # pathological stretch: pair in order, rest del/ins
        k = min(n, m)
        ops = [("eq" if ref[i1 + x] == hyp[j1 + x] else "sub", i1 + x, j1 + x) for x in range(k)]
        ops += [("del", i1 + x, None) for x in range(k, n)] + [("ins", None, j1 + x) for x in range(k, m)]
        return ops
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        ri = ref[i1 + i - 1]
        row, prev = d[i], d[i - 1]
        for j in range(1, m + 1):
            c = 0 if ri == hyp[j1 + j - 1] else 1
            row[j] = min(prev[j - 1] + c, prev[j] + 1, row[j - 1] + 1)
    ops, i, j = [], n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and d[i][j] == d[i - 1][j - 1] + (0 if ref[i1 + i - 1] == hyp[j1 + j - 1] else 1):
            ops.append(("eq" if ref[i1 + i - 1] == hyp[j1 + j - 1] else "sub", i1 + i - 1, j1 + j - 1))
            i, j = i - 1, j - 1
        elif i > 0 and d[i][j] == d[i - 1][j] + 1:
            ops.append(("del", i1 + i - 1, None))
            i -= 1
        else:
            ops.append(("ins", None, j1 + j - 1))
            j -= 1
    return ops[::-1]


_DP_CELLS = 4_000_000


def _align_range(ref, hyp, i0, i1, j0, j1, autojunk):
    ops = []
    sm = difflib.SequenceMatcher(None, ref[i0:i1], hyp[j0:j1], autojunk=autojunk)
    for tag, a1, a2, b1, b2 in sm.get_opcodes():
        a1, a2, b1, b2 = a1 + i0, a2 + i0, b1 + j0, b2 + j0
        if tag == "equal":
            ops += [("eq", a1 + k, b1 + k) for k in range(a2 - a1)]
        elif (a2 - a1) * (b2 - b1) <= _DP_CELLS or not autojunk:
            ops += _dp(ref, hyp, a1, a2, b1, b2)
        else:                       # very common words only: anchor again, this time on every word
            ops += _align_range(ref, hyp, a1, a2, b1, b2, autojunk=False)
    return ops


def align(ref, hyp):
    """-> [(op, i, j)] in order; op is eq / sub / del / ins; i indexes ref (None for ins), j hyp (None for del).
    Anchors skip very common words first (fast on long hearings); exact edit distance between the anchors."""
    return _align_range(ref, hyp, 0, len(ref), 0, len(hyp), autojunk=True)


# --------------------------------------------------------------------------- speakers
def _name_key(name):
    words = [w for w in re.findall(r"[a-z]+", (name or "").lower()) if w not in TITLES]
    if not words or "court" in (name or "").lower():
        return "court" if re.search(r"judge|court", name or "", re.I) else ""
    return words[-1]


def speaker_map(machine_names, machine_labels, gold_speakers):
    """Machine code -> reference code, matched by the speaker's surname ("C"/THE COURT is the Court on both sides).
    Codes nobody can match (U, a stray code) map to None: they count as wrong, never as a guess."""
    gold = {}
    for code, name in (gold_speakers or {}).items():
        k = "court" if code == "C" else _name_key(name)
        if k:
            gold.setdefault(k, code)
    out = {}
    for code in set(machine_names or {}) | set(machine_labels or {}) | {"C"}:
        if code == "U":
            continue
        k = "court" if code == "C" else _name_key((machine_names or {}).get(code) or (machine_labels or {}).get(code))
        out[code] = gold.get(k)
    for code in ("Q", "A"):                  # examination turns are question/answer on both sides, not names
        if code in (gold_speakers or {}):
            out[code] = code
    return out


# --------------------------------------------------------------------------- one hearing
def _span(it, line_times):
    clip = it.get("clip")
    if isinstance(clip, (list, tuple)) and len(clip) >= 2 and clip[0] is not None:
        return float(clip[0]), float(clip[1])
    if it.get("start") is not None:
        return float(it["start"]), float(it.get("end") if it.get("end") is not None else it["start"])
    return line_times.get(it.get("line_id"), (None, None))


def _overlap(a, b, tol):
    return a[0] is not None and b[0] is not None and a[0] - tol <= b[1] and b[0] - tol <= a[1]


# Which flag can catch which problem.  A flag is "real" only when it points at the kind of problem it is about:
#   gap (the sweep, heard-but-not-drafted)  -> missing speech near it (time overlap, or anchored on the line before)
#   gap / overlap (possible crosstalk)       -> any problem on its line or overlapping it in time
#   speaker                                  -> a wrong speaker on its line
#   inaudible, name                          -> wrong or missing words on its line
def _catches(it, prob, span, tol):
    kind = it.get("kind")
    if kind == "gap" and it.get("subkind") == "overlap":
        # possible crosstalk: real when there is missing speech, wrong words or a wrong speaker where it points
        return it.get("line_id") in prob["line_ids"] or _overlap(span, prob["span"], tol)
    if prob["kind"] == "omission":
        return kind == "gap" and (it.get("line_id") in prob["line_ids"] or _overlap(span, prob["span"], tol))
    if prob["kind"] == "speaker":
        return kind == "speaker" and it.get("line_id") in prob["line_ids"]
    return kind in ("inaudible", "name") and it.get("line_id") in prob["line_ids"]


def score(reference_text, lines, items=(), names=(), smap=None, omit_min_words=3, tol_s=2.0):
    """All section 6.2 measures for one hearing, as counts and rates (rates are None when there is nothing to
    measure).  See the module docstring for the inputs."""
    smap = smap or {}
    turns = parse_reference(reference_text)
    ref, ref_turn = [], []
    for ti, t in enumerate(turns):
        for w in tokens(t["text"]):
            ref.append(w)
            ref_turn.append(ti)
    spoken = [ln for ln in lines if (ln.get("code") or "").upper() not in STRUCTURE]
    hyp, hyp_line, hyp_occ = [], [], []
    for li, ln in enumerate(spoken):
        occ = 0
        for w in tokens(ln.get("text")):
            hyp.append(w)
            hyp_line.append(li)
            hyp_occ.append(occ if w == INAUD else None)
            occ += w == INAUD
    ops = align(ref, hyp)
    by_i = {i: (op, j) for op, i, j in ops if i is not None}
    by_j = {j: (op, i) for op, i, j in ops if j is not None}
    S = sum(op == "sub" for op, _, _ in ops)
    D = sum(op == "del" for op, _, _ in ops)
    I = sum(op == "ins" for op, _, _ in ops)
    words_ref = [i for i, w in enumerate(ref) if w != INAUD]
    missed = [i for i in words_ref if by_i[i][0] == "del"]
    line_times = {ln["id"]: (ln.get("start"), ln.get("end")) for ln in spoken}

    # inaudibles
    ina_items = {}
    for it in items or ():
        if it.get("kind") == "inaudible":
            occ = (it.get("proposal") or {}).get("occurrence", it.get("occurrence", 0)) or 0
            ina_items[(it.get("line_id"), occ)] = it
    fp, fn, recovered, proposed, fn_lines = [], 0, 0, 0, []
    for k, (op, i, j) in enumerate(ops):
        if op == "sub" and hyp[j] == INAUD and ref[i] != INAUD:
            # the other words the marker stands for are deletions right beside it (the alignment may put them on
            # either side of the marker)
            before = []
            for op2, i2, _ in reversed(ops[:k]):
                if op2 != "del" or ref[i2] == INAUD:
                    break
                before.append(ref[i2])
            span = before[::-1] + [ref[i]]
            for op2, i2, _ in ops[k + 1:]:
                if op2 != "del" or ref[i2] == INAUD:
                    break
                span.append(ref[i2])
            fp.append(j)
            it = ina_items.get((spoken[hyp_line[j]]["id"], hyp_occ[j]))
            fill = ((it or {}).get("proposal") or {}).get("fill")
            if fill:
                proposed += 1
                recovered += tokens(fill) == span
        if op == "sub" and ref[i] == INAUD and hyp[j] != INAUD:
            fn += 1
            fn_lines.append(hyp_line[j])

    # A word written where the verified transcript says (inaudible) is only a failure when nothing sent a person to
    # it (section 6.3: "0 accepted without a person").  Flagged for review on that line or overlapping it = it passes.
    flagged_lines = set()
    for it in items or ():
        if it.get("kind") not in ("inaudible", "gap", "name"):   # only a flag about the WORDS sends a person there
            continue
        sp = _span(it, line_times)
        for li, ln in enumerate(spoken):
            if it.get("line_id") == ln["id"] or _overlap(sp, (ln.get("start"), ln.get("end")), tol_s):
                flagged_lines.add(li)
    fn_unflagged = sum(1 for li in fn_lines if li not in flagged_lines)

    # names
    name_words = {w for n in names or () for w in tokens(n) if len(w) > 1 and w not in TITLES}
    name_idx = [i for i, w in enumerate(ref) if w in name_words]
    name_ok = sum(1 for i in name_idx if by_i[i][0] == "eq")

    # speakers: each reference turn takes the majority speaker of the draft words matched to it
    def mapped(li):
        code = spoken[li].get("code")
        return smap.get(code) if code != "U" else None
    turn_eval, turn_ok, turn_ident, turn_ident_ok = 0, 0, 0, 0
    line_ref_codes = {}
    turn_tokens, line_tokens = {}, {}
    for i, ti in enumerate(ref_turn):
        turn_tokens.setdefault(ti, []).append(i)
    for j, li in enumerate(hyp_line):
        line_tokens.setdefault(li, []).append(j)
    for ti, t in enumerate(turns):
        js = [by_i[i][1] for i in turn_tokens.get(ti, ()) if by_i[i][0] in ("eq", "sub")]
        if not js:
            continue
        votes = {}
        for j in js:
            votes[hyp_line[j]] = votes.get(hyp_line[j], 0) + 1
            line_ref_codes.setdefault(hyp_line[j], {}).setdefault(t["code"], 0)
            line_ref_codes[hyp_line[j]][t["code"]] += 1
        li = max(votes, key=votes.get)
        got = mapped(li)
        turn_eval += 1
        turn_ok += got == t["code"]
        if spoken[li].get("code") != "U":
            turn_ident += 1
            turn_ident_ok += got == t["code"]

    # the real problems a flag could point at
    problems = []
    k = 0
    while k < len(ops):
        if ops[k][0] == "del" and ref[ops[k][1]] != INAUD:
            s = k
            while k < len(ops) and ops[k][0] == "del" and ref[ops[k][1]] != INAUD:
                k += 1
            if k - s >= omit_min_words:
                prev_j = next((ops[x][2] for x in range(s - 1, -1, -1) if ops[x][2] is not None), None)
                next_j = next((ops[x][2] for x in range(k, len(ops)) if ops[x][2] is not None), None)
                pl = spoken[hyp_line[prev_j]] if prev_j is not None else None
                nl = spoken[hyp_line[next_j]] if next_j is not None else None
                t0 = (pl or {}).get("end") if pl else None
                t1 = (nl or {}).get("start") if nl else None
                if t0 is None:
                    t0 = t1
                if t1 is None:
                    t1 = t0
                # a gap item is anchored on the line it would be inserted after
                problems.append({"kind": "omission", "words": k - s, "span": (t0, t1),
                                 "line_ids": {pl["id"]} if pl else set(),
                                 "text": " ".join(ref[ops[x][1]] for x in range(s, k))})
            continue
        k += 1
    for li, ln in enumerate(spoken):
        js = line_tokens.get(li, ())
        wrong_words = any(by_j[j][0] in ("sub", "ins") for j in js)
        rc = line_ref_codes.get(li)
        wrong_speaker = bool(rc) and mapped(li) != max(rc, key=rc.get)
        if wrong_words:
            problems.append({"kind": "line", "span": (ln.get("start"), ln.get("end")), "line_ids": {ln["id"]}})
        if wrong_speaker:
            problems.append({"kind": "speaker", "span": (ln.get("start"), ln.get("end")), "line_ids": {ln["id"]}})

    flags = [it for it in items or () if it.get("kind") in ("gap", "inaudible", "speaker", "name")]
    flag_real, raised = 0, set()
    for it in flags:
        sp = _span(it, line_times)
        hit = [p for p in range(len(problems)) if _catches(it, problems[p], sp, tol_s)]
        flag_real += bool(hit)
        raised.update(hit)
    omissions = [p for p in range(len(problems)) if problems[p]["kind"] == "omission"]
    om_raised = [p for p in omissions if p in raised]

    def rate(a, b):
        return round(a / b, 4) if b else None
    return {
        "ref_words": len(words_ref), "draft_words": sum(w != INAUD for w in hyp),
        "substitutions": S, "deletions": D, "insertions": I, "wer": rate(S + D + I, len(ref)),
        "missed_words": len(missed), "missed_speech": rate(len(missed), len(words_ref)),
        "draft_inaudibles": hyp.count(INAUD), "ref_inaudibles": ref.count(INAUD),
        "inaudible_false_positives": len(fp), "inaudible_written_over": fn, "inaudible_false_negatives": fn_unflagged,
        "inaudible_proposed": proposed, "inaudible_recovered": recovered,
        "inaudible_recovery_rate": rate(recovered, len(fp)),
        "name_words": len(name_idx), "name_words_correct": name_ok, "name_accuracy": rate(name_ok, len(name_idx)),
        "turns_scored": turn_eval, "turns_correct": turn_ok, "speaker_accuracy": rate(turn_ok, turn_eval),
        "turns_identified": turn_ident, "turns_identified_correct": turn_ident_ok,
        "speaker_accuracy_identified": rate(turn_ident_ok, turn_ident),
        "flags": len(flags), "flags_real": flag_real, "flag_precision": rate(flag_real, len(flags)),
        "problems": len(problems), "problems_flagged": len(raised), "flag_recall": rate(len(raised), len(problems)),
        "omissions": len(omissions), "omissions_flagged": len(om_raised),
        "omission_flag_recall": rate(len(om_raised), len(omissions)),
        "undetected_omissions": len(omissions) - len(om_raised),
        "omission_list": [{"words": problems[p]["words"], "text": problems[p]["text"][:120],
                           "flagged": p in raised} for p in omissions],
    }


def apply_checks(lines, items):
    """The draft as it would read if a person accepted every speaker relabel and name spelling the machine proposed
    (used for the 'after check' / 'after verification' measures; nothing is written anywhere)."""
    out = [dict(ln) for ln in lines]
    by_id = {ln["id"]: ln for ln in out}
    edits = {}
    for it in items or ():
        ln = by_id.get(it.get("line_id"))
        prop = it.get("proposal") or {}
        if not ln:
            continue
        if it.get("kind") == "speaker" and prop.get("code"):
            ln["code"] = prop["code"]
        elif it.get("kind") == "name" and prop.get("text"):
            # each name proposal is the whole line with ONE name changed: keep only the changed stretch, so two
            # fixes on one line both apply instead of the second replacing the first
            old, new = ln["text"], prop["text"]
            a = 0
            while a < min(len(old), len(new)) and old[a] == new[a]:
                a += 1
            b = 0
            while b < min(len(old), len(new)) - a and old[len(old) - 1 - b] == new[len(new) - 1 - b]:
                b += 1
            edits.setdefault(ln["id"], []).append((a, len(old) - b, new[a:len(new) - b]))
    for lid, es in edits.items():
        text, last = by_id[lid]["text"], None
        for a, e, rep_ in sorted(es, reverse=True):          # right to left keeps the earlier offsets valid
            if last is not None and e > last:
                continue                                      # overlapping proposals: keep the first one applied
            text = text[:a] + rep_ + text[e:]
            last = a
        by_id[lid]["text"] = text
    return out


def score_hearing(reference_text, lines, items, names, smap, **kw):
    s = score(reference_text, lines, items, names, smap, **kw)
    c = score(reference_text, apply_checks(lines, items), (), names, smap, **kw)
    s["speaker_accuracy_checked"] = c["speaker_accuracy"]
    s["turns_correct_checked"] = c["turns_correct"]
    s["name_accuracy_checked"] = c["name_accuracy"]
    s["name_words_correct_checked"] = c["name_words_correct"]
    return s


# --------------------------------------------------------------------------- a whole set, and the regression rule
_SUMS = ("ref_words", "substitutions", "deletions", "insertions", "missed_words", "draft_inaudibles",
         "ref_inaudibles", "inaudible_false_positives", "inaudible_written_over", "inaudible_false_negatives", "inaudible_proposed",
         "inaudible_recovered", "name_words", "name_words_correct", "name_words_correct_checked", "turns_scored",
         "turns_correct", "turns_correct_checked", "turns_identified", "turns_identified_correct", "flags",
         "flags_real", "problems", "problems_flagged", "omissions", "omissions_flagged", "undetected_omissions",
         "records_missed")


def aggregate(per_hearing):
    """Counts summed over the hearings, rates recomputed from the sums (a long hearing weighs more than a short one)."""
    t = {k: sum((h.get(k) or 0) for h in per_hearing) for k in _SUMS}
    rate = lambda a, b: round(a / b, 4) if b else None
    ref_tokens = t["ref_words"] + t["ref_inaudibles"]
    t.update({
        "hearings": len(per_hearing),
        "wer": rate(t["substitutions"] + t["deletions"] + t["insertions"], ref_tokens),
        "missed_speech": rate(t["missed_words"], t["ref_words"]),
        "inaudible_recovery_rate": rate(t["inaudible_recovered"], t["inaudible_false_positives"]),
        "name_accuracy": rate(t["name_words_correct"], t["name_words"]),
        "name_accuracy_checked": rate(t["name_words_correct_checked"], t["name_words"]),
        "speaker_accuracy": rate(t["turns_correct"], t["turns_scored"]),
        "speaker_accuracy_checked": rate(t["turns_correct_checked"], t["turns_scored"]),
        "speaker_accuracy_identified": rate(t["turns_identified_correct"], t["turns_identified"]),
        "flag_precision": rate(t["flags_real"], t["flags"]),
        "flag_recall": rate(t["problems_flagged"], t["problems"]),
        "omission_flag_recall": rate(t["omissions_flagged"], t["omissions"]),
    })
    rtf = [h["real_time_factor"] for h in per_hearing if h.get("real_time_factor") is not None]
    t["real_time_factor"] = round(sum(rtf) / len(rtf), 2) if rtf else None
    return t


def regressions(before, after, gated=GATED, strict=False):
    """[{metric, before, after, tolerance}] for every gated measure that got worse by more than its tolerance.  A
    measure missing on either side (nothing to measure) is not compared."""
    out = []
    for name, better, tol in gated:
        a, b = (before or {}).get(name), (after or {}).get(name)
        if a is None or b is None:
            continue
        t = 0 if strict else tol
        worse = b > a + t + 1e-9 if better == "lower" else b < a - t - 1e-9
        if worse:
            out.append({"metric": name, "before": a, "after": b, "better": better, "tolerance": t})
    return out
