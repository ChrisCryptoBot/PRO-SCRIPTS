"""Prompt bias (E-2 / handoff task 3): the same gold hearings transcribed with the expected-names prompt and without it.

    <app venv python> tools/prompt_compare.py <prompt-on run folder> <prompt-off run folder> [--json OUT]

Both folders are `tools/gold_eval.py` runs (the second with `--prompt-off`).  Per hearing and in total it reports word
error rate and name accuracy (before and after the name check), and the **names written where the verified transcript
has another word** (a substitution or an inserted word that is an expected-name word).  Those found with the prompt
on but not with it off are the prompt-induced ones; for each it says whether the name check at the audio (which
decodes WITHOUT the prompt) raised an item on that line (caught) or not (missed).  Nothing is written anywhere.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "engine"))

import gold_eval  # noqa: E402
from pro_scripts import gold  # noqa: E402


def _name_keys(g):
    keys = set()
    for n in g.get("expected_names") or []:
        keys.update(w for w in gold.tokens(str(n)) if w not in gold.TITLES and len(w) >= 3)
    return keys


def name_insertions(snap):
    """Expected-name words the draft wrote where the reference has a different word or none."""
    keys = _name_keys(snap["gold"])
    ref = [t for turn in gold.parse_reference(snap["reference"]) for t in gold.tokens(turn["text"])]
    hyp, owner = [], []
    for ln in snap["lines"]:
        for t in gold.tokens(ln["text"]):
            hyp.append(t)
            owner.append(ln["id"])
    out = []
    for op, i, j in gold.align(ref, hyp):
        if j is None or op == "eq" or hyp[j] not in keys:
            continue
        out.append({"word": hyp[j], "instead_of": ref[i] if i is not None else None, "line_id": owner[j],
                    "context": " ".join(hyp[max(0, j - 4):j + 5])})
    return out


def caught(snap, line_id):
    return any(it.get("kind") == "name" and it.get("line_id") == line_id for it in snap.get("items") or ())


def load(run):
    return {json.load(open(p, encoding="utf-8"))["hearing"]: json.load(open(p, encoding="utf-8"))
            for p in sorted(glob.glob(os.path.join(run, "*.json")))}


def compare(on_run, off_run):
    on, off = load(on_run), load(off_run)
    rows = []
    for h in sorted(set(on) & set(off)):
        a, b = on[h], off[h]
        if a.get("prompt_off") or not b.get("prompt_off"):
            raise SystemExit("%s: the first folder must be the prompt-on run and the second the prompt-off run" % h)
        sa, sb = gold_eval.score_snapshot(a), gold_eval.score_snapshot(b)
        ins_on, ins_off = name_insertions(a), name_insertions(b)
        off_keys = {(x["word"], x["instead_of"]) for x in ins_off}
        induced = [dict(x, caught=caught(a, x["line_id"])) for x in ins_on if (x["word"], x["instead_of"]) not in off_keys]
        rows.append({"hearing": h,
                     "on": {k: sa.get(k) for k in ("wer", "name_accuracy", "name_accuracy_checked")},
                     "off": {k: sb.get(k) for k in ("wer", "name_accuracy", "name_accuracy_checked")},
                     "name_check_on": a.get("name_check"), "name_check_off": b.get("name_check"),
                     "names_written_wrongly_on": len(ins_on), "names_written_wrongly_off": len(ins_off),
                     "prompt_induced": induced})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("on_run")
    ap.add_argument("off_run")
    ap.add_argument("--json")
    o = ap.parse_args(argv)
    rows = compare(o.on_run, o.off_run)
    if not rows:
        print("no hearing is in both runs")
        return 2
    print("%-10s %-22s %-22s %s" % ("hearing", "WER on / off", "names on / off", "name words written wrongly on/off"))
    for r in rows:
        print("%-10s %-22s %-22s %s / %s" % (
            r["hearing"], "%s / %s" % (r["on"]["wer"], r["off"]["wer"]),
            "%s->%s / %s->%s" % (r["on"]["name_accuracy"], r["on"]["name_accuracy_checked"],
                                 r["off"]["name_accuracy"], r["off"]["name_accuracy_checked"]),
            r["names_written_wrongly_on"], r["names_written_wrongly_off"]))
        for x in r["prompt_induced"]:
            print("    prompt-induced: %r instead of %r (%s) -> %s" % (
                x["word"], x["instead_of"], x["context"], "caught by the name check" if x["caught"] else "MISSED"))
        for arm in ("on", "off"):
            nc = r["name_check_" + arm] or {}
            print("    name check (%s): %s mentions, %s verified, %s proposed, %s doubted, %s unconfirmed" % (
                arm, nc.get("occurrences"), nc.get("verified"), nc.get("proposed"), nc.get("doubted"),
                nc.get("unconfirmed")))
    induced = [x for r in rows for x in r["prompt_induced"]]
    print("\nprompt-induced name words: %d (caught %d, missed %d)" % (
        len(induced), sum(x["caught"] for x in induced), sum(not x["caught"] for x in induced)))
    if o.json:
        json.dump(rows, open(o.json, "w", encoding="utf-8"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
