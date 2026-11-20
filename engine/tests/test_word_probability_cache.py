"""The first-pass cache may carry a 4th element per word, the recognizer's probability (pipeline change 2026-11-19).
Every engine reader must give the same result with 3- and 4-element words.  Fictional data only."""
import json
import os

from pro_scripts import drafts, items as items_mod, name_verify, undrafted

WORDS4 = [[1.0, 1.3, "This", 0.97], [1.3, 1.6, "next", 0.95], [1.6, 2.0, "matter", 0.9], [2.0, 2.2, "is", 0.99],
          [2.2, 2.6, "Number", 0.88], [2.6, 3.2, "99030-A,", 0.41], [3.4, 3.8, "Pat", 0.8], [3.8, 4.2, "Doe.", None],
          [5.0, 5.4, "Good", 0.99], [5.4, 5.8, "morning.", 0.97]]


def _segs(n):
    return [{"t": 1.0, "e": 4.2, "c": 0.0, "step": 240, "text": "This next matter is Number 99030-A, Pat Doe.",
             "words": [w[:n] for w in WORDS4[:8]]},
            {"t": 5.0, "e": 5.8, "c": 0.0, "step": 240, "text": "Good morning.", "words": [w[:n] for w in WORDS4[8:]]}]


def _cache(tmp_path, monkeypatch, n):
    home = tmp_path / ("home%d" % n)
    d = home / ".court-pipeline" / "cache" / "job_x"
    d.mkdir(parents=True)
    with open(d / "asr_main.jsonl", "w", encoding="utf-8") as f:
        for s in _segs(n):
            f.write(json.dumps(s) + "\n")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    return {"job_id": "job_x"}


def test_every_reader_gives_the_same_result_with_or_without_the_probability(tmp_path, monkeypatch):
    got = {}
    for n in (3, 4):
        job = _cache(tmp_path, monkeypatch, n)
        segs = drafts._asr_segments(job)
        words = undrafted._first_pass_words(job)
        got[n] = {
            "turns": drafts._turns_timed(segs, 0, 60),
            "words": words,
            "window": name_verify.word_window(words, 3.0, 4.5, "Doe", "Doe"),
            "record": items_mod.refine_candidate({"kind": "start", "time": 1.0, "score": 4}, segs),
        }
    assert got[3] == got[4]
    assert got[4]["words"][0] == (1.0, 1.3, "This") and got[4]["turns"] and got[4]["window"]
    assert got[4]["record"].get("start_at") is not None
