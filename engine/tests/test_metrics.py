"""E-12: the efficiency measures, worked out from MADE-UP logs so every number can be checked by hand."""
import json

import pytest

from pro_scripts import audit, metrics
from pro_scripts.store import JobFiles, append_jsonl


def T(sec):
    """A time `sec` seconds after 10:00:00 on a fictional day, written the way the engine writes it."""
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return "2026-11-17T%02d:%02d:%02d-06:00" % (10 + h, m, s)


def run(stage, q, s, f, dur, status="done", **kw):
    return dict({"stage": stage, "run_id": "j:%s:1" % stage, "status": status, "queued_at": T(q), "started_at": T(s),
                 "finished_at": T(f), "duration_s": dur, "exit": 0 if status == "done" else 1}, **kw)


def act(sec, action, item_id=None):
    return {"ts": T(sec), "action": action, "reviewer": "Riley Scopist", "item_id": item_id}


# one hour of audio; the machine takes 30 min to review-ready (RTF 0.5)
RUNS = [
    run("transcribe", 0, 2, 1202, 1200),           # waited 2 s, ran 20 min
    run("findcall", 1203, 1204, 1264, 60),
    run("align", 1270, 1271, 1471, 200),            # 6 s after findcall ended
    run("speakers", 1472, 1473, 1673, 200),
    run("build", 4000, 4001, 4061, 60),             # not part of "review ready"
]


def test_real_time_factor_counts_machine_time_to_review_ready_per_audio_minute():
    m = metrics.compute(RUNS, [], [], audio_s=3600)
    assert m["audio_minutes"] == 60.0
    assert m["machine"]["minutes_to_review_ready"] == round((1200 + 60 + 200 + 200) / 60.0, 1)   # 27.7, build left out
    assert m["machine"]["minutes_all_stages"] == round((1200 + 60 + 200 + 200 + 60) / 60.0, 1)
    assert m["machine"]["real_time_factor"] == round(1660 / 60.0 / 60.0, 2)                       # 0.46
    assert m["machine"]["runs"] == 5 and m["machine"]["failed_runs"] == 0


def test_queue_wait_attempts_and_failures_are_reported_per_stage():
    runs = [run("transcribe", 0, 5, 305, 300, attempts=2, retried=True),
            run("build", 400, 400, 410, 10, status="failed")]
    m = metrics.compute(runs, [], [], audio_s=600)
    t, b = m["machine"]["stages"]
    assert t["queue_wait_s"] == 5.0 and t["attempts"] == 2 and t["retried"] is True
    assert b["status"] == "failed" and m["machine"]["failed_runs"] == 1 and m["machine"]["retried_runs"] == 1


def test_unknown_audio_length_gives_no_rate_instead_of_a_wrong_one():
    m = metrics.compute(RUNS, [], [], audio_s=None)
    assert m["audio_minutes"] is None and m["machine"]["real_time_factor"] is None
    assert m["human"]["minutes_per_audio_hour"] is None


def test_human_time_is_the_sum_of_gaps_with_breaks_left_out():
    # 0s, +30s, +90s, then a 20-minute break, then +60s  -> active 30 + 90 + 60 = 180 s
    audit_entries = [act(1000, "accepted", "A"), act(1030, "rejected", "B"), act(1120, "edited", "C"),
                     act(1120 + 1200, "kept", "D"), act(1120 + 1200 + 60, "accepted", "E")]
    m = metrics.compute([], audit_entries, [], audio_s=3600, idle_cap_s=300)
    h = m["human"]
    assert h["actions"] == 5 and h["breaks_over_cap"] == 1
    assert h["active_minutes"] == 3.0
    assert h["minutes_per_audio_hour"] == 3.0                         # 3 active minutes over 1 audio hour
    assert h["elapsed_minutes_first_to_last"] == round((120 + 1200 + 60) / 60.0, 1)


def test_seconds_per_item_median_p90_and_what_is_left_out():
    # decisions at gaps of 10, 20, 30, 40, 50 s; one batch (same second); one after a 10-minute break
    t, es = 1000, [act(1000, "record_marked")]
    for g, item in zip((10, 20, 30, 40, 50), "ABCDE"):
        t += g
        es.append(act(t, "accepted", item))
    es.append(act(t, "accepted", "F"))                    # same second as E: a batch
    es.append(act(t + 600, "kept", "G"))                  # after a break
    m = metrics.compute([], es, [], audio_s=3600, idle_cap_s=300)
    s = m["items"]["seconds_per_item"]
    assert s["n"] == 5 and s["median"] == 30.0 and s["p90"] == 50.0
    assert s["batch_decisions_left_out"] == 1 and s["after_a_break_left_out"] == 1


def test_time_the_machine_was_working_is_not_counted_as_the_persons_time():
    # a person decides at 1000, then a stage runs 1010-1290, then they decide again at 1300: they spent 20 s, not 300 s
    runs = [run("recover", 1005, 1010, 1290, 280)]
    es = [act(1000, "record_marked"), act(1300, "accepted", "A")]
    m = metrics.compute(runs, es, [], audio_s=3600, idle_cap_s=300)
    assert m["human"]["active_minutes"] == round(20 / 60.0, 1)
    assert m["human"]["breaks_over_cap"] == 0                       # waiting for the machine is not a break
    assert m["items"]["seconds_per_item"]["median"] == 20.0
    # without the stage, the same 300 s gap is a plain gap (not over the cap)
    m2 = metrics.compute([], es, [], audio_s=3600, idle_cap_s=300)
    assert m2["items"]["seconds_per_item"]["median"] == 300.0


def test_percentile_nearest_rank():
    v = list(range(1, 11))
    assert metrics.percentile(v, 90) == 9 and metrics.percentile(v, 50) == 5 and metrics.percentile(v, 100) == 10
    assert metrics.percentile([], 90) is None
    assert metrics.percentile([7], 90) == 7


def test_machine_actions_are_not_counted_as_human_work():
    es = [{"ts": T(5), "action": "stage_run", "reviewer": "VeriKat Auto", "item_id": None},
          {"ts": T(9), "action": "drafted", "reviewer": "VeriKat Auto", "item_id": None},
          act(30, "accepted", "A")]
    assert metrics.compute([], es, [], audio_s=60)["human"]["actions"] == 1


def test_idle_is_the_wait_between_a_finished_stage_and_the_next_thing():
    # findcall ended at 1264, the next stage was queued at 1270: a 6 s wait; transcribe to findcall is 1 s (not idle)
    m = metrics.compute(RUNS, [], [], audio_s=3600)
    waits = {w["after_stage"]: w["wait_s"] for w in m["idle"]["waits"]}
    assert waits["findcall"] == 6.0 and "transcribe" not in waits
    # speakers ended at 1673 and nothing happened until a person pressed Build at 4000
    m2 = metrics.compute(RUNS[:4], [act(4000, "built")], [], audio_s=3600)
    waits2 = {w["after_stage"]: w["wait_s"] for w in m2["idle"]["waits"]}
    assert waits2["speakers"] == 4000 - 1673
    assert m2["idle"]["minutes"] == round((6 + 4000 - 1673) / 60.0, 1)


def test_flags_by_type_with_what_was_decided():
    items = [{"kind": "inaudible", "status": "accepted"}, {"kind": "inaudible", "status": "rejected"},
             {"kind": "inaudible", "status": "pending"}, {"kind": "speaker", "subkind": "NAME", "status": "edited"},
             {"kind": "gap", "status": "kept"}]
    m = metrics.compute([], [], items, audio_s=60)
    k = m["items"]["by_kind"]
    assert k["inaudible"] == {"raised": 3, "pending": 1, "accepted": 1, "edited": 0, "rejected": 1, "kept": 0}
    assert k["speaker/NAME"]["edited"] == 1 and k["gap"]["kept"] == 1
    assert m["items"]["total"] == 5 and m["items"]["decided"] == 4 and m["items"]["pending"] == 1


def test_timeline_lists_each_human_action_with_time_since_the_last():
    m = metrics.compute([], [act(100, "record_marked"), act(112, "accepted", "A")], [], audio_s=60, timeline=True)
    assert [x["action"] for x in m["timeline"]] == ["record_marked", "accepted"]
    assert [x["elapsed_s"] for x in m["timeline"]] == [None, 12.0]


def test_report_holds_no_transcript_text(sample_job):
    """Run on the real job files with a secret phrase in the audit note and the items: it must not come out."""
    files = JobFiles(sample_job)
    secret = "XYZZY-CLIENT-SECRET-PHRASE"
    audit.log(files, "fixture_doe_2025-07-10_bond", "accepted", reviewer="Riley Scopist", item_id="INA-001",
              before=secret, after=secret, note=secret, evidence={"text": secret})
    append_jsonl(files.stages, {"run_id": "r1", "job_id": "x", "stage": "transcribe", "status": "done",
                                "queued_at": T(0), "started_at": T(1), "finished_at": T(61), "duration_s": 60,
                                "error_tail": [secret], "error_summary": secret})
    m = metrics.job_metrics(sample_job, timeline=True)
    blob = json.dumps(m) + metrics.format_report(m)
    assert secret not in blob
    assert "Riley" not in blob                                   # not even the reviewer's name
    assert m["job_id"] == "fixture_doe_2025-07-10_bond"
    assert m["machine"]["runs"] >= 1


def test_text_report_reads_plainly(sample_job):
    m = metrics.job_metrics(sample_job)
    text = metrics.format_report(m)
    for head in ("MACHINE", "PERSON (estimate)", "WAITING", "real-time factor", "seconds per item", "idle minutes"):
        assert head in text
