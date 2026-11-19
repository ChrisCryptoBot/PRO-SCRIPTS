"""M-8: the gold harness's log and regression rule, on a hand-made (fictional) snapshot; no models, no engine.

`tools/gold_eval.py --rescore <run folder>` scores saved snapshots.  The first run on a set is the baseline; a run
that makes a gated measure worse exits 1 and is logged as not passed; later runs are compared with the last run
that PASSED (a failed change never becomes the new bar).
"""
import copy
import json
import os
import sys

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
sys.path.insert(0, TOOLS)

import gold_eval  # noqa: E402

REF = ("C: This next matter is Number 99030-A, State of Texas versus Pat Doe.\n"
       "M: Good morning, Your Honor. Marisol Reyes for the State.\n"
       "C: The motion is granted. We are in recess.\n")


def _snapshot():
    lines = [{"id": "part01.txt:2", "code": "C", "text": "This next matter is Number 99030-A, State of Texas versus Pat Doe.",
              "start": 1.0, "end": 5.0},
             {"id": "part01.txt:3", "code": "RE", "text": "Good morning, Your Honor. Marisol Reyes for the State.",
              "start": 6.0, "end": 9.0},
             {"id": "part01.txt:4", "code": "C", "text": "The motion is granted. We are in recess.", "start": 10.0,
              "end": 13.0}]
    return {"hearing": "sample", "job_id": "gold_x_sample", "chain": {"state": "review"},
            "record": {"proposed": True, "proposal": [0.8, 13.5], "verified": [0.8, 13.5]},
            "lines": lines, "alignment": "current", "items": [],
            "speakers": {"names": {"C": "Judge", "RE": "Marisol Reyes"}, "labels": {"RE": "MS. REYES:"}},
            "runs": [{"stage": "transcribe", "command": ["crp.py", "<job.json>", "transcribe", "--model", "medium.en"]}],
            "metrics": {"machine": {"real_time_factor": 2.0}, "audio_minutes": 0.25},
            "gold": {"case": "State v. Pat Doe, Cause No. 99030-A", "expected_names": ["Marisol Reyes", "Pat Doe"],
                     "speakers": {"C": "Judge", "M": "Marisol Reyes"}},
            "reference": REF}


def _setup(tmp_path, snap):
    gd = tmp_path / "gold" / "sample"
    gd.mkdir(parents=True)
    (gd / "gold.json").write_text(json.dumps(snap["gold"]))
    (gd / "reference.txt").write_text(REF)
    (gd / "hearing.wav").write_bytes(b"RIFF")
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)
    (run / "sample.json").write_text(json.dumps(snap))
    return str(tmp_path / "gold"), str(run), str(tmp_path / "results.jsonl")


def _rows(log):
    return [json.loads(x) for x in open(log, encoding="utf-8") if x.strip()]


def test_first_run_is_the_baseline_and_a_worse_run_fails_and_does_not_become_the_bar(tmp_path, capsys):
    snap = _snapshot()
    gd, run, log = _setup(tmp_path, snap)
    assert gold_eval.main([gd, "--rescore", run, "--log", log]) == 0
    assert "first run on this set" in capsys.readouterr().out
    base = _rows(log)[0]
    assert base["passed"] and base["aggregate"]["wer"] == 0.0 and base["aggregate"]["speaker_accuracy"] == 1.0
    assert base["versions"]["transcribe_model"] == "medium.en" and "commit" in base["versions"]

    worse = copy.deepcopy(snap)                      # deliberately worse: a misheard name and a lost speaker label
    worse["lines"][1]["text"] = "Good morning, Your Honor. Marisol Rays for the State."
    worse["lines"][1]["code"] = "U"
    (tmp_path / "run" / "sample.json").write_text(json.dumps(worse))
    assert gold_eval.main([gd, "--rescore", run, "--log", log]) == 1
    out = capsys.readouterr().out
    assert "FAIL:" in out and "wer" in out and "name_accuracy_checked" in out and "speaker_accuracy_checked" in out
    rows = _rows(log)
    assert len(rows) == 2 and rows[1]["passed"] is False
    assert {r["metric"] for r in rows[1]["regressions"]} >= {"wer", "name_accuracy_checked", "speaker_accuracy_checked"}

    (tmp_path / "run" / "sample.json").write_text(json.dumps(snap))   # the change is undone
    assert gold_eval.main([gd, "--rescore", run, "--log", log]) == 0
    assert _rows(log)[2]["baseline_run_at"] == base["run_at"]          # compared with the last PASSING run


def test_no_log_still_fails_a_worse_run_without_writing(tmp_path):
    snap = _snapshot()
    gd, run, log = _setup(tmp_path, snap)
    assert gold_eval.main([gd, "--rescore", run, "--log", log]) == 0
    worse = copy.deepcopy(snap)
    del worse["lines"][1]                            # a whole turn missing from the draft, nobody flagged it
    (tmp_path / "run" / "sample.json").write_text(json.dumps(worse))
    assert gold_eval.main([gd, "--rescore", run, "--log", log, "--no-log"]) == 1
    assert len(_rows(log)) == 1


def test_a_hearing_without_a_snapshot_is_not_scored(tmp_path):
    snap = _snapshot()
    gd, run, log = _setup(tmp_path, snap)
    os.remove(os.path.join(run, "sample.json"))
    assert gold_eval.main([gd, "--rescore", run, "--log", log]) == 2
    assert not os.path.exists(log)


def test_a_hearing_not_yet_verified_by_a_person_is_skipped_unless_asked(tmp_path, capsys):
    snap = _snapshot()
    snap["gold"]["verified"] = False
    gd, run, log = _setup(tmp_path, snap)
    assert gold_eval.main([gd, "--rescore", run, "--log", log]) == 2
    assert "skipping (not yet verified by a person): sample" in capsys.readouterr().out
    assert gold_eval.main([gd, "--rescore", run, "--log", log, "--include-unverified", "--no-log"]) == 0


def test_a_slice_with_no_case_call_is_not_scored_for_the_record_search(tmp_path):
    snap = _snapshot()
    snap["gold"]["no_case_call"] = True
    snap["record"] = {"scored": False, "proposed": False, "verified": [0.0, None]}
    s = gold_eval.score_snapshot(snap)
    assert s["records_missed"] is None and s["wer"] == 0.0
