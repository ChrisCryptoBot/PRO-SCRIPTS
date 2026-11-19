"""Speech the recognizer heard inside the record but the draft does not contain ("heard but not drafted").

The record is word for word.  The skipped-speech sweep finds speech the first pass never heard; this finds the
other way a line goes missing: it WAS heard (it is in the first-pass transcript) but the draft left it out, so
nothing downstream (alignment, inaudible recovery, speaker check, build) ever mentions it.

Method: match the draft's words, in order, against the first-pass words inside the record window; the first-pass
words left over are speech that is not in the draft.  Consecutive leftovers become one run.  A run is raised as a
review item only when it is clearly missing text, not merely worded differently:
  * at least MIN_WORDS words;
  * not only filler words, and not a recognizer repetition loop;
  * not text the draft has nearby under different wording ("ten:zero one am" vs "10:01 a.m.").
Each item carries an "insert" proposal anchored after the draft line that precedes it; nothing is applied until a
person accepts it (guardrail G1).
"""
import bisect
import difflib
import os
import re
from collections import Counter

from .drafts import _asr_segments

MIN_WORDS = 4
MAX_WORD_GAP_S = 1.2          # leftover words closer together than this are one remark
COVERED = 0.6                 # share of a run's words already in nearby draft lines -> it was reworded, not omitted
ELSEWHERE = 0.33              # share of a run's word pairs/triples that occur anywhere in the draft -> reworded (the
                              # in-order matching could not align a heavily reworded passage, but its wording is there)
FILLER = {"uh", "um", "er", "ah", "hmm", "mm", "mmhmm", "uhhuh", "okay", "ok", "yeah", "yes", "no", "right", "so",
          "well", "and", "the", "a", "i", "you", "thank", "thanks", "for", "watching", "please", "subscribe"}
# a spoken number or time ("ten zero one am") that the draft writes in figures ("10:01 a.m.") is reworded, not missing
NUMBER_WORDS = {"zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
                "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "am", "pm",
                "a", "m", "p", "clock", "and"}
NON_SPEECH = {"X", "B", "N", "P", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK", "+"}
_WORD = re.compile(r"[a-z0-9']+")


def tokens(text):
    """Lower-case word tokens; (inaudible) marks and bracketed notes are not words."""
    text = re.sub(r"\((?:inaudible|[^)]*)\)", " ", text.lower())
    return _WORD.findall(text.replace("’", "'"))


def monotone_match(A, B, n=3):
    """Map tokens of A (the draft) to tokens of B (first pass) without ever going backwards:
    unique n-gram anchors, the longest in-order chain of them, then word matching in the small gaps between.
    (Same method as the pipeline's align.py; kept here so the engine does not import pipeline code.)"""
    def grams(S):
        return [tuple(S[i:i + n]) for i in range(len(S) - n + 1)]
    ga, gb = grams(A), grams(B)
    ca, cb = Counter(ga), Counter(gb)
    posb = {g: i for i, g in enumerate(gb) if cb[g] == 1}
    pairs = [(i, posb[g]) for i, g in enumerate(ga) if ca[g] == 1 and g in posb]
    tails, tails_i, prev = [], [], [-1] * len(pairs)
    for k, (_, b) in enumerate(pairs):
        j = bisect.bisect_left(tails, b)
        if j == len(tails):
            tails.append(b)
            tails_i.append(k)
        else:
            tails[j] = b
            tails_i[j] = k
        prev[k] = tails_i[j - 1] if j else -1
    chain, k = [], (tails_i[-1] if tails_i else -1)
    while k != -1:
        chain.append(pairs[k])
        k = prev[k]
    chain.reverse()
    hit = [None] * len(A)
    last_a = last_b = 0
    for ia, ib in chain + [(len(A), len(B))]:
        if ia < last_a or ib < last_b:
            continue
        ga_, gb_ = A[last_a:ia], B[last_b:ib]
        if ga_ and gb_ and len(ga_) * len(gb_) < 4_000_000:
            for blk in difflib.SequenceMatcher(None, ga_, gb_, autojunk=False).get_matching_blocks():
                for k2 in range(blk.size):
                    hit[last_a + blk.a + k2] = last_b + blk.b + k2
        if ia < len(A):
            for k2 in range(n):
                hit[ia + k2] = ib + k2
        last_a, last_b = ia + n, ib + n
    return hit


def find_undrafted(asr_words, draft_lines, window):
    """asr_words: [(start_s, end_s, text)] in time order; draft_lines: [{"id", "code", "text"}] in order;
    window: (start_s, end_s) of the record.  Returns [{"t0", "t1", "text", "after": line id or None}]."""
    w0, w1 = window
    words = [(s, e, t) for s, e, t in asr_words if s >= w0 - 0.3 and e <= w1 + 0.3]
    B, bmap = [], []                      # first-pass tokens, and which word each token came from
    for wi, (_, _, t) in enumerate(words):
        for tk in tokens(t):
            B.append(tk)
            bmap.append(wi)
    A, owner = [], []                     # draft tokens, and which line each came from
    for li, ln in enumerate(draft_lines):
        for tk in tokens(ln["text"]):
            A.append(tk)
            owner.append(li)
    if not A or not B:
        return []
    hit = monotone_match(A, B)
    matched_b = {bi for bi in hit if bi is not None}
    line_span = {}                        # draft line -> (first, last) time of its matched words
    for ai, bi in enumerate(hit):
        if bi is not None:
            w = words[bmap[bi]]
            lo, hi = line_span.get(owner[ai], (w[0], w[1]))
            line_span[owner[ai]] = (min(lo, w[0]), max(hi, w[1]))
    # leftover = words none of whose tokens matched
    tok_by_word = {}
    for bi, wi in enumerate(bmap):
        tok_by_word.setdefault(wi, []).append(bi)
    left = [wi for wi in range(len(words)) if tok_by_word.get(wi) and not any(bi in matched_b for bi in tok_by_word[wi])]
    runs, cur = [], []
    for wi in left:
        if cur and (words[wi][0] - words[cur[-1]][1] > MAX_WORD_GAP_S or wi != cur[-1] + 1):
            runs.append(cur)
            cur = []
        cur.append(wi)
    if cur:
        runs.append(cur)
    draft_toks = A

    def grams(seq, n):
        return {tuple(seq[i:i + n]) for i in range(len(seq) - n + 1)}
    d2, d3 = grams(draft_toks, 2), grams(draft_toks, 3)
    out = []
    for run in runs:
        toks = [tk for wi in run for tk in tokens(words[wi][2])]
        if len(toks) < MIN_WORDS or all(t in FILLER for t in toks):
            continue
        if len(toks) >= 6 and len(set(toks)) / len(toks) < 0.4:        # "Thank you. Thank you. ..." loop
            continue
        t0, t1 = words[run[0]][0], words[run[-1]][1]
        near = Counter(tk for li, (a, b) in line_span.items() if b >= t0 - 4 and a <= t1 + 4
                       for tk in tokens(draft_lines[li]["text"]))
        if sum(1 for t in toks if near[t] > 0) / len(toks) >= COVERED:  # reworded, not omitted
            continue
        if sum(1 for t in toks if t in NUMBER_WORDS) / len(toks) >= 0.6 and any(re.search(r"[0-9]", k) for k in near):
            continue                                                       # a spoken number the draft wrote in figures
        n = 3 if len(toks) >= 6 else 2
        g, pool = grams(toks, n), (d3 if n == 3 else d2)
        if g and sum(1 for x in g if x in pool) / len(g) >= ELSEWHERE:      # its wording is in the draft already
            continue
        before = [li for li, (a, b) in line_span.items() if b <= t0 + 0.3]
        anchor_li = max(before, key=lambda li: line_span[li][1]) if before else None
        anchor = draft_lines[anchor_li]["id"] if anchor_li is not None else None
        near_lines = draft_lines[anchor_li:anchor_li + 2] if anchor_li is not None else draft_lines[:1]
        if any("inaudible" in ln["text"].lower() for ln in near_lines):      # the inaudible recovery step covers this
            continue
        text = " ".join(words[wi][2].strip() for wi in run).strip()
        out.append({"t0": t0, "t1": t1, "text": text, "after": anchor})
    return out


def _first_pass_words(job):
    """Every first-pass word with its time: [(start_s, end_s, text)], sorted.  Empty when there is no cache."""
    words = []
    for s in _asr_segments(job):
        for w in s.get("words") or []:
            if str(w[2]).strip():
                words.append((float(w[0]), float(w[1]), str(w[2]).strip()))
    words.sort()
    return words


def _window_unset(body):
    return body[0] == 0 and body[1] >= 9999


def run_check(files, parts, job, gap_items, confirmed):
    """Run the check and say honestly whether it ran.  -> (items, status).

    Golden rule: a check that could not run must never look like a check that found nothing.  `status` is stored
    with the review items and read by the delivery gate:
        state   "ran" | "not_run" | "failed"
        reason  one plain sentence when it did not run
        words   how many first-pass words were compared (so "0 pending" is shown with what was looked at)
    `confirmed` is True only when a person has confirmed the record window (the audit log says so)."""
    from .parts import parts_hash
    from .store import now_iso
    body = job.get("body_minutes") or [0, 9999]
    status = {"state": "not_run", "reason": "", "window": list(body), "words": 0, "at": now_iso(),
              "parts_sha256": parts_hash(files.parts_dir()) if os.path.isdir(files.parts_dir()) else None}
    if _window_unset(body) or not confirmed:
        status["reason"] = "The record start has not been confirmed, so there is no record window to compare."
        return [], status
    try:
        words = _first_pass_words(job)
        if not words:
            status["reason"] = "There is no first-pass transcript for this recording to compare the draft against."
            return [], status
        items = undrafted_items(files, parts, job, gap_items, words=words)
        ovl = overlap_items(files, job, words)                  # possible crosstalk (same first-pass words)
        items += ovl
        status["overlaps"] = len(ovl)
    except Exception:
        import traceback
        log = files.p("logs", "undrafted.log")           # the full detail goes to a log, the screen gets one sentence
        try:
            os.makedirs(os.path.dirname(log), exist_ok=True)
            with open(log, "a", encoding="utf-8") as lf:
                lf.write(now_iso() + "\n" + traceback.format_exc() + "\n")
        except OSError:
            pass
        status.update(state="failed", reason="The heard-but-not-drafted check stopped unexpectedly. Run it again; "
                                              "the details are in the job's log folder.")
        return [], status
    status.update(state="ran", words=len(words), reason="")
    return items, status


def undrafted_items(files, parts, job, gap_items, words=None):
    """Review items (kind 'gap': skipped speech) for speech heard in the first pass but missing from the draft."""
    body = job.get("body_minutes") or [0, 9999]
    if _window_unset(body):
        return []                                                       # no record window yet
    if words is None:
        words = _first_pass_words(job)
    if not words:
        return []
    lines = [{"id": p["id"], "code": p["code"], "text": p["text"]} for p in parts if p["code"] not in NON_SPEECH]
    found_elsewhere = [(g["clip"][0], g["clip"][1]) for g in gap_items if g.get("found") and g.get("clip")]
    out = []
    for r in find_undrafted(words, lines, (body[0] * 60.0, body[1] * 60.0)):
        if any(r["t0"] < b and r["t1"] > a for a, b in found_elsewhere):
            continue                                                    # the sweep already reports this stretch
        out.append({
            "kind": "gap", "subkind": "undrafted", "key": "und|%.1f|%.1f" % (r["t0"], r["t1"]),
            "clip": [round(max(0.0, r["t0"] - 1.5), 2), round(r["t1"] + 1.5, 2)],
            "line_id": r["after"], "line_raw": None, "found": r["text"],
            "evidence": {"decodes": [{"model": "first pass", "gain": "agc", "text": r["text"]}],
                         "source": "first-pass transcript",
                         "note": "Heard in the first-pass transcript but not in the draft."},
            "proposal": ({"op": "insert", "after": r["after"], "code": "U", "text": r["text"]} if r["after"] else None),
        })
    return out


# --------------------------------------------------------------------------- possible crosstalk
# When two people talk at once, a single-channel recognizer does NOT give overlapping word times: it writes one
# stream and crowds the second voice's words into almost no time (seen on the synthetic crosstalk hearing: six words
# all stamped at the same instant).  A run of several such crowded words is raised for a person to listen to.
# Calibration (2026-11-18): on a 1.25-hour real hearing this finds about 4 runs an hour; on clean speech, none.
SQUEEZE_MAX_S = 0.03       # a word this short is "crowded"
SQUEEZE_MIN_WORDS = 3      # this many crowded words in a row is a run worth a listen


def squeezed_runs(words, window=None, max_s=SQUEEZE_MAX_S, min_words=SQUEEZE_MIN_WORDS):
    """[(t0, t1, text)] for runs of >= min_words consecutive first-pass words each <= max_s long."""
    out, cur = [], []

    def close():
        if len(cur) >= min_words:
            out.append((cur[0][0], cur[-1][1], " ".join(w[2] for w in cur)))
    for w in words:
        if window and not (window[0] <= w[0] <= window[1]):
            close()
            cur = []
            continue
        if w[1] - w[0] <= max_s:
            cur.append(w)
        else:
            close()
            cur = []
    close()
    return out


def overlap_items(files, job, words):
    """Review items (kind 'gap', subkind 'overlap') for possible crosstalk inside the confirmed record.  Nothing is
    proposed: a person listens and writes what each speaker said (or keeps the line as it is)."""
    from .store import read_json
    body = job.get("body_minutes") or [0, 9999]
    if _window_unset(body):
        return []
    al = read_json(os.path.join(files.work_dir(), "alignment.json"), []) or []
    out = []
    for t0, t1, text in squeezed_runs(words, (body[0] * 60.0, body[1] * 60.0)):
        line = next((u for u in al if u.get("start") is not None and u["start"] - 0.5 <= t0 <= u["end"] + 0.5), None)
        out.append({
            "kind": "gap", "subkind": "overlap", "key": "ovl|%.1f" % t0,
            "clip": [round(max(0.0, t0 - 3.0), 2), round(t1 + 3.0, 2)],
            "line_id": line["id"] if line else None, "line_raw": None, "found": text,
            "summary": "Possible crosstalk: listen (words crowded together at %d:%02d)" % (int(t0) // 60, int(t0) % 60),
            "evidence": {"source": "first-pass transcript", "crowded_words": text,
                         "note": "The recognizer crowded several words into almost no time, which happens when two "
                                 "people talk at once. Listen, and write what each person said."},
            "proposal": None,
        })
    return out
