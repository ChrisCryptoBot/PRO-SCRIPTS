"""Word confidence calibration (handoff task 2 / plan 7A): is the recognizer's own word probability a useful flag?

    <app venv python> tools/word_confidence.py <gold run folder> [<gold run folder> ...] [--json OUT]

Each run folder is one `tools/gold_eval.py ... --keep` run (its snapshots `<hearing>.json`; `--keep` leaves each job's
first-pass cache `~/.court-pipeline/cache/<job_id>/asr_main.jsonl`, whose words carry the probability as a 4th
element since the 2026-11 pipeline change).  For every first-pass word inside the verified record window:

  right   the word matches the verified transcript at that place (exact edit-distance alignment, gold.align);
  wrong   a substitution or an inserted word;
  (words aligned to a verified "(inaudible)" are left out: whether they are right is not known)

and then, for each cutoff, "flag every word below it": precision = wrong among flagged, recall = flagged among wrong.
Reported overall and for numbers, negations, dates and names (where a wrong word does the most harm).  Nothing is
written anywhere; it only measures.  Section 6.3 bar for any new flag: precision >= 50%.

Caveat printed with the result: the first pass is compared before the draft's formatting (spelled names, figures),
so some "wrong" words are formatting differences, not mishearings; they mostly carry high probability and so lower
recall, not precision.
"""
import argparse
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "engine"))

from pro_scripts import gold  # noqa: E402

CUTOFFS = (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
NUMBER_WORDS = {"zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
                "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million",
                "first", "second", "third", "fourth", "fifth"}
NEGATIONS = {"not", "no", "never", "nor", "none", "nothing", "nobody", "neither", "cannot", "without"}
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
          "today", "yesterday", "tomorrow"}


def categories(tok, raw, name_keys):
    cats = []
    if re.search(r"\d", tok) or tok in NUMBER_WORDS:
        cats.append("numbers")
    if tok in NEGATIONS or tok.endswith("n't"):
        cats.append("negations")
    if tok in MONTHS or re.fullmatch(r"(?:19|20)\d\d|\d{1,2}(?:st|nd|rd|th)", tok):
        cats.append("dates")
    if tok in name_keys:
        cats.append("names")
    return cats


def read_segments(cache_file):
    """The first pass's segments with the window-overlap seams removed: windows are 258 s stepped by 240 s, so each
    seam is heard twice.  Same rule as the pipeline's common.read_asr() and drafts._asr_segments(); without it every
    overlap word would align as an inserted (wrong) word."""
    recs = [json.loads(ln) for ln in open(cache_file, encoding="utf-8") if ln.strip()]
    kept = [r for r in recs if r.get("c") is None or r["t"] < r["c"] * 60 + r.get("step", 240) - 0.5]
    kept.sort(key=lambda r: r["t"])
    return kept


def asr_words(cache_file, window):
    out = []
    for seg in read_segments(cache_file):
        for w in seg.get("words") or []:
            if len(w) < 4 or w[3] is None:
                continue                                      # an old cache without probabilities
            if window and not (window[0] - 0.05 <= float(w[0]) <= window[1] + 0.05):
                continue
            for t in gold.tokens(str(w[2])):
                out.append((t, float(w[3]), str(w[2])))
    return out


def label_hearing(snap, cache_root):
    g = snap["gold"]
    rec = snap.get("record") or {}
    window = rec.get("verified") or rec.get("proposal")
    if window and window[1] is None:
        window = [window[0], 1e9]
    cache = os.path.join(cache_root, snap["job_id"], "asr_main.jsonl")
    if not os.path.exists(cache):
        raise SystemExit("%s: no first-pass cache at %s (run gold_eval with --keep)" % (snap["hearing"], cache))
    hyp = asr_words(cache, window)
    if not hyp:
        raise SystemExit("%s: the first-pass words carry no probability (cache made before the pipeline change)"
                         % snap["hearing"])
    ref = []
    for t in gold.parse_reference(snap["reference"]):
        for tok in gold.tokens(t["text"]):
            # the first pass hears a spelling as separate letters; compare it that way
            ref += list(tok[len("spelled:"):]) if tok.startswith("spelled:") else [tok]
    name_keys = set()
    for n in list(g.get("expected_names") or []) + list((g.get("speakers") or {}).values()):
        name_keys.update(w for w in gold.tokens(str(n)) if w not in gold.TITLES)
    words = []
    for op, i, j in gold.align(ref, [h[0] for h in hyp]):
        if j is None:
            continue
        if op in ("eq", "sub") and ref[i] == gold.INAUD:
            continue
        tok, p, raw = hyp[j]
        cats = set(categories(tok, raw, name_keys))
        if i is not None:                                     # what should have been there counts too ("now" for "not")
            cats.update(categories(ref[i], ref[i], name_keys))
        words.append({"wrong": op != "eq", "p": p, "cats": sorted(cats)})
    return words


def table(words):
    rows = []
    wrong = sum(w["wrong"] for w in words)
    for c in CUTOFFS:
        fl = [w for w in words if w["p"] < c]
        hit = sum(w["wrong"] for w in fl)
        rows.append({"cutoff": c, "flagged": len(fl), "wrong_flagged": hit,
                     "precision": round(hit / len(fl), 3) if fl else None,
                     "recall": round(hit / wrong, 3) if wrong else None})
    return {"words": len(words), "wrong": wrong, "rows": rows}


def best(t):
    ok = [r for r in t["rows"] if r["precision"] is not None and r["precision"] >= 0.5 and r["wrong_flagged"] >= 3]
    return max(ok, key=lambda r: (r["recall"] or 0)) if ok else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--cache", default=os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache"))
    ap.add_argument("--json")
    o = ap.parse_args(argv)
    allw, per = [], {}
    for run in o.runs:
        for p in sorted(glob.glob(os.path.join(run, "*.json"))):
            snap = json.load(open(p, encoding="utf-8"))
            ws = label_hearing(snap, o.cache)
            per[snap["hearing"]] = table(ws)
            allw += ws
    groups = {"all": allw}
    for cat in ("numbers", "negations", "dates", "names"):
        groups[cat] = [w for w in allw if cat in w["cats"]]
    result = {"hearings": per, "groups": {k: table(v) for k, v in groups.items()}}
    for k, t in result["groups"].items():
        b = best(t)
        t["best_cutoff_at_50pct_precision"] = b
        print("\n%s: %d words, %d wrong (%.1f%%)" % (k, t["words"], t["wrong"], 100.0 * t["wrong"] / max(1, t["words"])))
        print("  %-7s %8s %8s %10s %7s" % ("cutoff", "flagged", "wrong", "precision", "recall"))
        for r in t["rows"]:
            print("  %-7s %8d %8d %10s %7s" % ("< %.2f" % r["cutoff"], r["flagged"], r["wrong_flagged"],
                                               r["precision"], r["recall"]))
        print("  best cutoff with precision >= 50%%: %s" % (
            "none" if not b else "< %.2f (precision %s, recall %s)" % (b["cutoff"], b["precision"], b["recall"])))
    for h, t in per.items():
        print("  - %s: %d words, %d wrong" % (h, t["words"], t["wrong"]))
    print("\n(first-pass words before the draft's formatting: some 'wrong' words are formatting, not mishearings)")
    if o.json:
        json.dump(result, open(o.json, "w", encoding="utf-8"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
