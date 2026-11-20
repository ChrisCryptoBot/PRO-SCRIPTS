"""M-7: structural edge cases of a recording, with hand-made (fictional) record-search candidates.

Rules (PRODUCTION_READINESS.md section 9 C, and M-7): the same case called twice -> a person chooses; a second case in
the same file -> the record is limited to this case and the screen says so; no case call -> nothing is proposed and
delivery stays blocked; several recordings for one hearing -> never silently joined or dropped.
"""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pro_scripts import inbox, items, jobs
from pro_scripts.apply import Conflict
from pro_scripts.store import JobFiles, write_json

from test_fault_injection import WHO, assert_blocked, assert_plain, eng, settle, stages_run, start  # noqa: F401
from test_inbox import make_wav, rig  # noqa: F401


def cand(kind, t, text, cause=False, name=False, score=None):
    return {"kind": kind, "time": t, "end_time": t + 3, "text": text, "cause_match": cause, "name_match": name,
            "score": score if score is not None else (1 + (3 if cause else 0) + (1 if name else 0))}


CALL = "This next matter is Number 99017-B, State of Texas versus Avery Stone."
OTHER = "The next matter is Number 99018-C, State of Texas versus Dana Hill."


# --------------------------------------------------------------------------- the decision, case by case
def test_one_clear_call_is_proposed_as_before():
    r = items.record_structure([cand("start", 5, CALL, cause=True, name=True), cand("end", 300, "We are in recess.")])
    assert r["problem"] is None and r["notice"] is None
    assert r["proposal"] == {"op": "record", "start": 5, "end": 303}


def test_pieces_of_one_call_are_one_call():
    r = items.record_structure([cand("start", 5, "This next matter is Number 99017-B,", cause=True),
                                cand("start", 9, "State of Texas versus Avery Stone.", name=True)])
    assert r["problem"] is None and r["proposal"]["start"] == 5


def test_the_same_case_called_twice_is_the_persons_choice():
    r = items.record_structure([cand("start", 5, CALL, cause=True, name=True),
                                cand("end", 200, "We'll pass this one until the attorney gets here."),
                                cand("start", 1500, CALL, cause=True, name=True),
                                cand("end", 2400, "We are in recess.")])
    assert r["problem"] == "called_twice" and r["proposal"] is None
    assert [c["start"] for c in r["choices"]] == [5, 1500]
    assert "0:05" in r["notice"] and "25:00" in r["notice"]
    assert_plain(r["notice"])


def test_a_later_mention_of_the_cause_number_is_not_a_second_call():
    r = items.record_structure([cand("start", 5, CALL, cause=True, name=True),
                                cand("start", 900, "In cause number 99017-B the Court finds the motion well taken.",
                                     cause=True)])
    assert r["problem"] is None and r["proposal"]["start"] == 5


def test_calling_a_witness_is_not_a_case_call():
    r = items.record_structure([cand("start", 5, CALL, cause=True, name=True),
                                cand("start", 600, "The State calls Officer Dale Whitcomb, number 4 on our list.")])
    assert r["problem"] is None and r["other_calls"] == [] and r["proposal"]["end"] is None


def test_a_second_case_in_the_same_file_ends_the_record_before_it():
    r = items.record_structure([cand("start", 5, CALL, cause=True, name=True),
                                cand("start", 700, OTHER),
                                cand("end", 1300, "We are in recess.")])          # the recess belongs to the other case
    assert r["problem"] is None
    assert r["proposal"]["start"] == 5 and r["proposal"]["end"] == 699.5
    assert "Another case is called at 11:40" in r["notice"]
    assert [c["start"] for c in r["other_calls"]] == [700]
    assert_plain(r["notice"])


def test_a_recess_before_the_next_case_is_still_the_end():
    r = items.record_structure([cand("start", 5, CALL, cause=True, name=True), cand("end", 600, "We are in recess."),
                                cand("start", 700, OTHER)])
    assert r["proposal"]["end"] == 603 and "11:40" in r["notice"]


def test_this_case_called_after_another_starts_at_its_own_call():
    r = items.record_structure([cand("start", 5, OTHER), cand("start", 700, CALL, cause=True, name=True)])
    assert r["proposal"]["start"] == 700 and r["proposal"]["end"] is None
    assert "called earlier (at 0:05)" in r["notice"]


def test_two_calls_neither_matching_the_job_is_the_persons_choice():
    r = items.record_structure([cand("start", 5, OTHER), cand("start", 700,
                                                                "This next matter is Number 99019-D, State versus Lee.")])
    assert r["problem"] == "ambiguous" and r["proposal"] is None and len(r["choices"]) == 2
    assert_plain(r["notice"])


def test_no_case_call_proposes_nothing():
    r = items.record_structure([cand("end", 60, "We are in recess.")])
    assert r["problem"] == "no_call" and r["proposal"] is None
    assert_plain(r["notice"])


# --------------------------------------------------------------------------- through the job and the API
def _findcall(files, cands):
    os.makedirs(files.review_dir(), exist_ok=True)
    write_json(os.path.join(files.review_dir(), "findcall.json"), {"candidates": cands})


def test_accepting_a_record_item_with_no_single_proposal_is_refused_plainly(sample_job, tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    files = JobFiles(sample_job)
    _findcall(files, [cand("start", 5, CALL, cause=True), cand("start", 1500, CALL, cause=True)])
    items.refresh(sample_job)
    rec = next(i for i in items.load(files)["items"] if i["kind"] == "record")
    assert rec["proposal"] is None and rec["notice"] and rec["summary"] == "Choose where the record starts"
    assert rec["evidence"]["problem"] == "called_twice" and len(rec["evidence"]["choices"]) == 2
    with pytest.raises(Conflict) as e:
        jobs.decide(sample_job, rec["id"], "accept", WHO)
    assert "called more than once" in str(e.value)
    assert not jobs.record_decided(files)
    # the person's own choice (an edit with the start they picked) is what confirms it
    jobs.decide(sample_job, rec["id"], "edit", WHO, edit_text={"start": 1500, "end": None})
    assert jobs.record_decided(files) and files.pipeline_job()["body_minutes"][0] == 25.0


def test_a_recording_with_no_case_call_keeps_delivery_blocked(eng, monkeypatch):
    """Very short or silent clip: the recognizer hears nothing.  Handled, not crashed: the record item says what to
    do, nothing is drafted, and delivery stays blocked."""
    monkeypatch.setenv("FAKE_SEGMENTS", "[]")
    st = start(eng)
    assert set(stages_run(eng)) == {"transcribe", "findcall"}
    rec = next(i for i in eng.c.get("/api/jobs/%s/items" % eng.jid).json()["items"] if i["kind"] == "record")
    assert rec["proposal"] is None and "No case call was found" in rec["notice"]
    assert st["state"] == "waiting_record"
    r = eng.c.post("/api/jobs/%s/items/%s/decide" % (eng.jid, rec["id"]), json={"who": WHO, "action": "accept"})
    assert r.status_code == 409 and "No case call was found" in r.text
    assert_blocked(eng)


def test_a_second_recording_never_silently_replaces_the_first(eng):
    url = "/api/jobs/%s/audio?filename=part2.wav&who=%s" % (eng.jid, WHO)
    first = eng.files.pipeline_job()["audio"]
    r = eng.c.post(url, content=b"RIFF....WAVEfmt ")
    assert r.status_code == 409 and "already has a recording" in r.text and "join the parts in order" in r.text
    assert eng.files.pipeline_job()["audio"] == first
    assert not os.path.exists(os.path.join(eng.dir, "audio", "part2.wav"))
    r = eng.c.post(url + "&replace=true", content=b"RIFF....WAVEfmt ")    # a person explicitly swaps it
    assert r.status_code == 200 and eng.files.pipeline_job()["audio"].endswith("part2.wav")


def test_nothing_recognized_says_so_instead_of_asking_for_transcription(eng, monkeypatch):
    from pro_scripts import drafts
    monkeypatch.setenv("FAKE_SEGMENTS", "[]")
    start(eng)
    with pytest.raises(drafts.DraftError) as e:
        drafts.make_first_draft(str(eng.files.job_path), WHO, auto_record=True)
    assert "No speech was recognized" in str(e.value)


# --------------------------------------------------------------------------- the watch folder
def test_numbered_parts_of_one_hearing_are_held_not_made_into_two_jobs(rig):  # noqa: F811
    make_wav(str(rig.dir / "Stone_motion_part1.wav"))
    make_wav(str(rig.dir / "Stone_motion_part2.wav"), fill=b"\x01\x00")
    assert rig.scan(times=3) == 0 and rig.started == [] and rig.registry.all() == {}
    held = [e for e in rig.watcher.status()["recent"] if e["status"] == "held"]
    assert sorted(e["file"] for e in held) == ["Stone_motion_part1.wav", "Stone_motion_part2.wav"]
    for e in held:
        assert "Join the parts in order into one file" in e["message"]
        assert_plain(e["message"].replace(".wav", " recording"))
    assert sorted(os.listdir(rig.dir)) == ["Stone_motion_part1.wav", "Stone_motion_part2.wav"]   # untouched


def test_a_lone_part_one_is_held_too(rig):  # noqa: F811
    """Part 1 downloaded a minute before Part 2 must not start as a whole hearing; a person joins or renames it."""
    make_wav(str(rig.dir / "Stone_motion_part1.wav"))
    assert rig.scan(times=3) == 0 and rig.started == []
    held = [e for e in rig.watcher.status()["recent"] if e["status"] == "held"]
    assert [e["file"] for e in held] == ["Stone_motion_part1.wav"]
    assert "rename it without the part number" in held[0]["message"]
    os.rename(rig.dir / "Stone_motion_part1.wav", rig.dir / "Stone_motion.wav")     # it was the whole recording
    assert rig.scan(times=3) == 1


def test_part_names_are_read_carefully():
    assert inbox.part_of("Stone_hearing_part2.mp3") == ("stone hearing", 2, None)
    assert inbox.part_of("tape 2 of 3.wav")[1:] == (2, 3)
    for n in ("2026-01-05_Stone_Bond_Hearing.mp3", "hearing (1).wav", "apartment 4.wav", "Court 1 of 1.wav"):
        assert inbox.part_of(n) is None, n


# --------------------------------------------------------------------------- the cause number read with no call words
def cause_only(t, text, name=False):
    c = cand("start", t, text, cause=True, name=name, score=1 + (1 if name else 0))
    c["cause_only"] = True
    return c


def test_a_bare_cause_number_with_the_defendants_name_is_the_call():
    r = items.record_structure([cause_only(96, "99017B, Avery Stone.", name=True)])
    assert r["problem"] is None and r["proposal"]["start"] == 96


def test_a_later_mention_of_the_number_does_not_split_a_bare_call():
    r = items.record_structure([cause_only(96, "99017B, Avery Stone.", name=True),
                                cause_only(1400, "the order in 99017B is signed")])
    assert r["problem"] is None and r["proposal"]["start"] == 96


def test_a_bare_number_never_outranks_a_worded_call():
    r = items.record_structure([cause_only(40, "99017B is on the list", name=False),
                                cand("start", 300, CALL, cause=True, name=True)])
    assert r["problem"] is None and r["proposal"]["start"] == 300


def test_two_bare_calls_with_the_name_are_still_the_persons_choice():
    r = items.record_structure([cause_only(96, "99017B, Avery Stone.", name=True),
                                cause_only(1400, "99017B, Avery Stone, again.", name=True)])
    assert r["problem"] == "called_twice" and r["proposal"] is None


def test_a_lone_okay_just_before_a_bare_call_starts_the_record():
    segs = [{"t": 60.0, "e": 62.0, "text": "My connection keeps dropping.", "words": []},
            {"t": 93.8, "e": 94.0, "text": "Okay.", "words": []},
            {"t": 96.4, "e": 98.0, "text": "99017B, Avery Stone.", "words": []}]
    c = cause_only(96.4, "99017B, Avery Stone.", name=True)
    assert items.refine_candidate(c, segs)["start_at"] == 93.55
    far = [dict(segs[1], t=90.0, e=90.2), segs[2]]                    # more than 3 s before: not part of the call
    assert items.refine_candidate(c, far).get("start_at") is None
    talk = [dict(segs[1], text="Okay, let me find it."), segs[2]]      # not a lone lead-in
    assert items.refine_candidate(c, talk).get("start_at") is None


def test_accepting_a_start_with_no_end_keeps_the_drafts_end_and_does_not_ask_for_a_redraft(sample_job, tmp_path, monkeypatch):
    """The record search heard the call but no recess; the automatic draft ran from the call to the end of the
    recording.  Accepting the proposal must confirm that same window (an open end read as a changed window)."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    files = JobFiles(sample_job)
    pj = files.pipeline_job()
    pj["body_minutes"] = [round(96.4 / 60, 4), 12.0]            # what the automatic draft set: call -> end of recording
    write_json(sample_job, pj)
    _findcall(files, [cause_only(96.4, "99017B, Avery Stone.", name=True)])
    items.refresh(sample_job)
    rec = next(i for i in items.load(files)["items"] if i["kind"] == "record")
    assert rec["proposal"]["end"] is None
    res = jobs.decide(sample_job, rec["id"], "accept", WHO)
    assert res["applied"] is False                               # nothing changed: the window the draft used
    assert files.pipeline_job()["body_minutes"] == [round(96.4 / 60, 4), 12.0]
    assert jobs.record_decided(files)
