"""Phase 6 review fixes (2026-11-18): possible-crosstalk flag, wider case-call wording, a half-finished
transcription, build results, process-tree stop, cancel during the locked-file wait, and the gold harness's
tolerances, record-finding gate and name merging.  Fictional data only."""
import json
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pro_scripts import gold, items, stages, undrafted
from pro_scripts.store import JobFiles, append_jsonl, write_json

from test_fault_injection import WHO, assert_blocked, eng, settle, start  # noqa: F401
from test_record_structure import CALL, cand


# --------------------------------------------------------------------------- possible crosstalk
def _w(t0, t1, w):
    return (t0, t1, w)


def test_crowded_words_are_found_and_normal_speech_is_not():
    words = [_w(30.0, 30.4, "review"), _w(30.4, 30.6, "it."),
             _w(38.72, 38.72, "Judge,"), _w(38.72, 38.72, "if"), _w(38.72, 38.72, "I"), _w(38.72, 38.72, "may,"),
             _w(38.72, 38.84, "was"), _w(38.84, 39.0, "sent")]
    assert undrafted.squeezed_runs(words) == [(38.72, 38.72, "Judge, if I may,")]
    assert undrafted.squeezed_runs(words[:2] + words[6:]) == []
    two = [_w(1.0, 1.01, "a"), _w(1.01, 1.02, "b"), _w(1.02, 1.5, "c")]
    assert undrafted.squeezed_runs(two) == []                          # two crowded words are not a run
    assert undrafted.squeezed_runs(words, window=(0, 35)) == []        # outside the record window: ignored


def test_a_crosstalk_item_points_at_its_line_and_proposes_nothing(sample_job):
    files = JobFiles(sample_job)
    job = files.pipeline_job()
    job["body_minutes"] = [0.0, 2.0]
    write_json(sample_job, job)
    write_json(os.path.join(files.work_dir(), "alignment.json"),
               [{"id": "part01.txt:9", "start": 30.7, "end": 39.8, "conf": "ok"}])
    words = [_w(38.72, 38.72, "Judge,"), _w(38.72, 38.72, "if"), _w(38.72, 38.72, "I")]
    it = undrafted.overlap_items(files, job, words)[0]
    assert it["kind"] == "gap" and it["subkind"] == "overlap" and it["proposal"] is None
    assert it["line_id"] == "part01.txt:9" and it["clip"] == [35.72, 41.72]
    assert it["summary"].startswith("Possible crosstalk: listen")


def test_gold_counts_a_crosstalk_flag_on_a_garbled_line_as_real():
    lines = [{"id": "p:1", "code": "C", "text": "I understand. I Judge, if may, report the was sent.", "start": 30.0,
              "end": 40.0}]
    ref = "C: I understand.\nM: Judge, if I may, the report was sent."
    flag = {"id": "GAP-009", "kind": "gap", "subkind": "overlap", "line_id": "p:1", "clip": [35.7, 41.7]}
    s = gold.score(ref, lines, [flag], smap={"C": "C", "M": "M"})
    assert s["flags"] == 1 and s["flags_real"] == 1


# --------------------------------------------------------------------------- case-call wording
@pytest.mark.parametrize("call", ["The Court calls Cause No. 99017-B, State versus Avery Stone.",
                                  "We are on the record in Cause Number 99017-B.",
                                  "We are here on cause number 99017-B, the State versus Stone."])
def test_other_ways_of_calling_the_case_are_calls(call):
    r = items.record_structure([cand("start", 5, call, cause=True), cand("start", 900, call, cause=True)])
    assert r["problem"] == "called_twice" and r["proposal"] is None


def test_the_cause_number_heard_twice_without_a_recognised_call_is_the_persons_choice():
    r = items.record_structure([cand("start", 5, "Number 99017-B, Avery Stone.", cause=True),
                                cand("start", 900, "On 99017-B the motion is granted.", cause=True)])
    assert r["problem"] == "called_twice" and "none of them is clearly the case call" in r["notice"]


def test_the_court_calling_a_witness_is_still_not_a_case_call():
    r = items.record_structure([cand("start", 5, CALL, cause=True, name=True),
                                cand("start", 600, "The Court calls the next witness.")])
    assert r["problem"] is None and r["proposal"]["start"] == 5


# --------------------------------------------------------------------------- a half-finished transcription
def test_nothing_is_drafted_or_searched_from_a_transcription_that_did_not_finish(eng, monkeypatch):
    from pro_scripts import faults
    monkeypatch.setenv("PRO_SCRIPTS_FAULTS", "transcribe=disk_full")
    faults.reset()
    start(eng)
    cache = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", eng.files.pipeline_job()["job_id"],
                         "asr_main.jsonl")
    assert os.path.exists(cache) and open(cache, encoding="utf-8").read().endswith("This next mat")   # half a line
    ok, why = stages.readiness(eng.files, {})["findcall"]
    assert not ok
    r = eng.c.post("/api/jobs/%s/stages/findcall" % eng.jid, json={"who": WHO, "args": []})
    assert r.status_code == 409
    assert_blocked(eng)


# --------------------------------------------------------------------------- build results
def test_a_build_must_leave_a_fresh_word_file(sample_job, tmp_path):
    files = JobFiles(sample_job)
    t0 = time.time()
    os.makedirs(files.work_dir(), exist_ok=True)
    docx = str(tmp_path / "v1" / "x.docx")
    checks = os.path.join(files.work_dir(), "checks.json")
    assert "missing result file" in stages.check_outputs(files, "build", t0)
    write_json(checks, {"docx": docx, "total_pages": 9, "blocking": 0})
    assert "does not exist" in stages.check_outputs(files, "build", t0)
    os.makedirs(os.path.dirname(docx))
    open(docx, "wb").write(b"PK")
    os.utime(docx, (t0 - 600, t0 - 600))
    assert "not written by this build" in stages.check_outputs(files, "build", t0)
    os.utime(docx, None)
    assert stages.check_outputs(files, "build", t0) is None


# --------------------------------------------------------------------------- stopping
def test_stopping_a_stage_also_stops_what_it_started(tmp_path):
    pidfile = tmp_path / "child.pid"
    parent = ("import subprocess, sys, time\n"
              "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
              "open(sys.argv[1], 'w').write(str(c.pid))\n"
              "time.sleep(120)\n")
    p = subprocess.Popen([sys.executable, "-c", parent, str(pidfile)])
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text().strip():
            break
        time.sleep(0.05)
    child = int(pidfile.read_text())
    assert stages.pid_alive(child)
    stages.kill_tree(p)
    p.wait(timeout=30)
    for _ in range(100):
        if not stages.pid_alive(child):
            break
        time.sleep(0.05)
    assert not stages.pid_alive(child)                      # terminate() alone would have left the child running


def test_cancel_during_the_locked_file_wait_stops_without_a_second_try(eng, monkeypatch):
    from pro_scripts import faults
    monkeypatch.setattr(stages, "LOCK_RETRY_S", 20.0)
    start(eng)
    monkeypatch.setenv("PRO_SCRIPTS_FAULTS", "align=file_locked")
    faults.reset()
    rid = eng.c.post("/api/jobs/%s/stages/align" % eng.jid, json={"who": WHO, "args": []}).json()["run_id"]
    for _ in range(400):                                     # wait until the first attempt failed and the wait began
        r = next(x for x in stages.runs(eng.files) if x["run_id"] == rid)
        if r.get("retried"):
            break
        time.sleep(0.02)
    t = time.time()
    eng.c.post("/api/runs/%s/cancel" % rid, json={"who": WHO})
    settle(eng)
    r = next(x for x in stages.runs(eng.files) if x["run_id"] == rid)
    assert r["status"] == "cancelled" and time.time() - t < 10
    log = open(os.path.join(eng.files.dir, r["log"]), encoding="utf-8").read()
    assert "--- attempt 2" not in log


# --------------------------------------------------------------------------- gold harness rules
def test_small_moves_within_tolerance_pass_and_strict_fails_them():
    before = {"wer": 0.050, "flag_precision": 0.60, "speaker_accuracy_checked": 0.80, "undetected_omissions": 0}
    after = {"wer": 0.053, "flag_precision": 0.59, "speaker_accuracy_checked": 0.795, "undetected_omissions": 0}
    assert gold.regressions(before, after) == []
    assert {r["metric"] for r in gold.regressions(before, after, strict=True)} == {
        "wer", "flag_precision", "speaker_accuracy_checked"}
    assert [r["metric"] for r in gold.regressions(before, dict(after, wer=0.06))] == ["wer"]


def test_a_missed_record_start_fails_the_set():
    r = gold.regressions({"records_missed": 0}, {"records_missed": 1})
    assert [x["metric"] for x in r] == ["records_missed"] and r[0]["tolerance"] == 0


def test_record_finding_is_scored_from_the_snapshot():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                    "tools"))
    import gold_eval
    from test_gold_harness import _snapshot
    snap = _snapshot()
    assert gold_eval.score_snapshot(snap)["records_missed"] == 0
    snap["record"] = {"proposed": True, "verified": [0.8, 13.5], "start_error_s": 7.2}
    assert gold_eval.score_snapshot(snap)["records_missed"] == 1
    snap["record"] = {"proposed": False, "verified": [0.8, 13.5]}
    assert gold_eval.score_snapshot(snap)["records_missed"] == 1


def test_two_name_fixes_on_one_line_both_apply():
    line = {"id": "p:1", "code": "M", "text": "Marisol Rays and Dale Witcom for the State."}
    fixes = [{"kind": "name", "line_id": "p:1", "proposal": {"text": "Marisol Reyes and Dale Witcom for the State."}},
             {"kind": "name", "line_id": "p:1", "proposal": {"text": "Marisol Rays and Dale Whitcomb for the State."}}]
    out = gold.apply_checks([line], fixes)
    assert out[0]["text"] == "Marisol Reyes and Dale Whitcomb for the State."


PIPE_PY = os.path.join(os.path.expanduser("~"), ".court-pipeline", "venv", "Scripts", "python.exe")


@pytest.mark.skipif(not os.path.exists(PIPE_PY), reason="the pipeline's Python is not on this PC")
def test_the_pipeline_offers_a_bare_cause_number_as_a_weak_start(tmp_path):
    from pro_scripts.config import load_settings
    home = tmp_path / "home"
    cache = home / ".court-pipeline" / "cache" / "fc_fixture"
    cache.mkdir(parents=True)
    segs = [(5.0, "Give me one second."), (96.4, "99017B, Avery Stone."), (300.0, "This next matter is Number 99018-C."),
            (900.0, "We are in recess.")]
    with open(cache / "asr_main.jsonl", "w", encoding="utf-8") as f:
        for t, text in segs:
            f.write(json.dumps({"t": t, "e": t + 2, "text": text, "words": []}) + "\n")
    code = ("import json, sys, asr; job={'job_id':'fc_fixture','_cache':sys.argv[1],"
            "'case':'State v. Avery Stone, Cause No. 99017-B'}; print(json.dumps(asr.findcall_candidates(job)))")
    env = dict(os.environ, USERPROFILE=str(home), HOME=str(home))
    r = subprocess.run([PIPE_PY, "-c", code, str(cache)], cwd=load_settings().pipeline_dir, env=env,
                       capture_output=True, text=True, timeout=120)
    c = json.loads(r.stdout.strip().splitlines()[-1])
    bare = [x for x in c if x.get("cause_only")]
    assert len(bare) == 1 and bare[0]["time"] == 96.4 and bare[0]["name_match"] and bare[0]["score"] == 2
    worded = next(x for x in c if x["time"] == 300.0)
    assert worded["kind"] == "start" and not worded.get("cause_only") and worded["score"] > bare[0]["score"]
