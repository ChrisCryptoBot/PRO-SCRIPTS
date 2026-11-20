"""Word-confidence calibration (tools/word_confidence.py) on a hand-made fictional snapshot and first-pass cache."""
import json
import os
import sys

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
sys.path.insert(0, TOOLS)

import word_confidence as wc  # noqa: E402


def _setup(tmp_path, words):
    run = tmp_path / "run"
    run.mkdir()
    snap = {"hearing": "h1", "job_id": "gold_x_h1", "record": {"verified": [0.0, 20.0]},
            "gold": {"expected_names": ["Marisol Reyes"]},
            "reference": "C: The defendant did not appear on May 5 2026.\nM: Marisol Reyes for the State.\n"}
    (run / "h1.json").write_text(json.dumps(snap))
    cache = tmp_path / "cache" / "gold_x_h1"
    cache.mkdir(parents=True)
    (cache / "asr_main.jsonl").write_text(json.dumps({"t": 0, "e": 20, "text": "", "words": words}) + "\n")
    return str(run), str(tmp_path / "cache")


WORDS = [[0.0, 0.2, "The", 0.99], [0.2, 0.5, "defendant", 0.95], [0.5, 0.7, "did", 0.9], [0.7, 0.9, "now", 0.15],
         [0.9, 1.2, "appear", 0.97], [1.2, 1.4, "on", 0.98], [1.4, 1.7, "May", 0.9], [1.7, 1.9, "9", 0.2],
         [1.9, 2.4, "2026.", 0.9], [3.0, 3.4, "Marisol", 0.8], [3.4, 3.8, "Reyez", 0.3], [3.8, 4.0, "for", 0.99],
         [4.0, 4.2, "the", 0.99], [4.2, 4.5, "State.", 0.99], [25.0, 25.5, "outside", 0.01]]


def test_words_are_labeled_against_the_reference_and_cutoffs_measured(tmp_path, capsys):
    run, cache = _setup(tmp_path, WORDS)
    out = tmp_path / "r.json"
    assert wc.main([run, "--cache", cache, "--json", str(out)]) == 0
    r = json.loads(out.read_text())
    allg = r["groups"]["all"]
    assert allg["words"] == 14 and allg["wrong"] == 3            # "now", "9", "Reyez"; the word outside the window is out
    row = next(x for x in allg["rows"] if x["cutoff"] == 0.4)
    assert row["flagged"] == 3 and row["precision"] == 1.0 and row["recall"] == 1.0
    assert r["groups"]["negations"]["wrong"] == 1                # "now" where the reference says "not"
    assert r["groups"]["numbers"]["wrong"] == 1 and r["groups"]["names"]["wrong"] == 1
    assert allg["best_cutoff_at_50pct_precision"]["cutoff"] == 0.4


def test_window_overlap_seams_are_heard_once_not_scored_as_inserted_words(tmp_path):
    """Windows are 258 s stepped by 240 s: the next window re-hears the seam.  Kept once, as the pipeline reads it."""
    run, cache = _setup(tmp_path, WORDS)
    snap_p = os.path.join(run, "h1.json")
    snap = json.load(open(snap_p, encoding="utf-8"))
    snap["record"] = {"verified": [0.0, 300.0]}
    json.dump(snap, open(snap_p, "w", encoding="utf-8"))
    late = [[w[0] + 239.6, w[1] + 239.6, w[2], w[3]] for w in WORDS[9:14]]       # "Marisol Reyez for the State."
    recs = [{"t": 0.0, "e": 2.4, "c": 0.0, "step": 240, "text": "", "words": WORDS[:9]},
            # the first window's tail (from 239.5 s on) is heard again by the next window: that copy is dropped
            {"t": late[0][0], "e": late[-1][1], "c": 0.0, "step": 240, "text": "", "words": late},
            {"t": late[0][0], "e": late[-1][1], "c": 4.0, "step": 240, "text": "", "words": late}]
    f = os.path.join(cache, "gold_x_h1", "asr_main.jsonl")
    with open(f, "w", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r) + chr(10))
    out = tmp_path / "r.json"
    wc.main([run, "--cache", cache, "--json", str(out)])
    allg = json.loads(out.read_text())["groups"]["all"]
    assert allg["words"] == 14 and allg["wrong"] == 3          # not 19 words with 5 false insertions


def test_an_old_cache_without_probabilities_is_refused_plainly(tmp_path):
    run, cache = _setup(tmp_path, [w[:3] for w in WORDS])
    try:
        wc.main([run, "--cache", cache])
    except SystemExit as e:
        assert "carry no probability" in str(e)
    else:
        raise AssertionError("an old cache must not be scored as if it had probabilities")
