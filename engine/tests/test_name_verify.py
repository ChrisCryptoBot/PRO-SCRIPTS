"""Unit tests for automatic name verification at the audio (E-7)."""
import json
import os
from pro_scripts import items as items_mod, jobs, name_verify, names_prompt
from pro_scripts.store import JobFiles, read_json, write_json


def test_contains_and_judge_pure():
    """Pure logic tests for token containment and decode judging."""
    assert name_verify.contains(["officer", "dale", "whitcomb"], ["whitcomb"]) is True
    assert name_verify.contains(["officer", "dale", "whitcomb"], ["dale", "whitcomb"]) is True
    assert name_verify.contains(["officer", "whitcomb"], ["dale", "whitcomb"]) is False

    # Propose: preferred spelling agrees on 3 of 4 decodes
    decodes = ["Officer Dale Whitcomb", "Officer Dale Whitcomb", "Dale Whitcomb", "Unknown voice"]
    res = name_verify.judge("Whitfield", "Whitcomb", decodes)
    assert res["outcome"] == "propose"
    assert res["n_preferred"] == 3
    assert res["n_found"] == 0

    # Verified: draft's spelling agrees on 2 of 4 decodes
    decodes = ["Officer Dale Whitcomb", "Officer Dale Whitcomb", "Noise", "Other"]
    res = name_verify.judge("Whitcomb", "Whitcomb", decodes)
    assert res["outcome"] == "verified"
    assert res["n_found"] == 2

    # Unconfirmed: neither spelling reaches min_agree and the decodes agree on nothing else: no item (precision)
    decodes = ["Officer Dale Whitfield", "Officer Unknown", "Noise", "Other"]
    res = name_verify.judge("Whitfield", "Whitcomb", decodes)
    assert res["outcome"] == "unconfirmed"
    assert res["n_found"] == 1
    assert res["n_preferred"] == 0

    # Doubt: the decodes agree on one specific different spelling: a person must listen
    decodes = ["Officer Dale Whitcom", "Officer Whitcom here", "Whitcom", "Noise"]
    res = name_verify.judge("Whitcomb", "Whitcomb", decodes)
    assert res["outcome"] == "doubt" and res["heard"] == "whitcom" and res["n_heard"] == 3


def test_find_occurrences_and_build_clips():
    """Test finding name occurrences in draft text and merging overlapping clips."""
    parts = [
        {"id": "p1", "code": "Q", "raw": "Q. Officer Whitcomb, state your name.", "text": "Officer Whitcomb, state your name."},
        {"id": "p2", "code": "A", "raw": "A. Dale Whitcomb.", "text": "Dale Whitcomb."},
    ]
    entries = [
        {"id": "e1", "name": "Dale Whitcomb", "variants": ["Whitcomb"]}
    ]
    alignment = {
        "p1": {"id": "p1", "start": 10.0, "end": 14.0},
        "p2": {"id": "p2", "start": 14.5, "end": 17.0},
    }
    occ, skipped = name_verify.find_occurrences(parts, entries, alignment, [0, 9999])
    assert skipped == 0
    assert len(occ) >= 2

    clips = name_verify.build_clips(occ)
    # Since p1 (10-14s) and p2 (14.5-17s) overlap within PAD_S (1s), they merge into 1 clip
    assert len(clips) == 1
    assert clips[0]["t0"] <= 9.0
    assert clips[0]["t1"] >= 18.0


def test_prepare_and_finish_integration(sample_job, settings):
    """Integration test for prepare() creating ranges and finish() writing review items."""
    files = JobFiles(sample_job)

    # 1. Setup expected names (Whitfield is a variant/misspelling of Dale Whitcomb)
    write_json(files.p("expected_names.json"), {
        "version": 1,
        "entries": [
            {"id": "n1", "name": "Dale Whitcomb", "sources": ["manual"], "variants": ["Whitfield"], "pinned": True}
        ],
        "removed": []
    })

    # 2. Setup alignment file (start: 800s, end: 804s inside body_minutes)
    os.makedirs(files.work_dir(), exist_ok=True)
    write_json(os.path.join(files.work_dir(), "alignment.json"), [
        {"id": "part01.txt:1", "start": 800.0, "end": 804.0}
    ])

    # Ensure parts has text matching variant
    pdir = files.parts_dir()
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "part01.txt"), "w", encoding="utf-8") as f:
        f.write("Q: Officer Whitfield, please state your full name for the record.\n")




    # 3. Run prepare()
    prep = name_verify.prepare(sample_job, settings)
    assert prep["skip"] is False
    assert prep["occurrences"] > 0
    assert os.path.exists(files.p(name_verify.RANGES))

    # 4. Write fake worker decodes to names_out.json
    rng = read_json(files.p(name_verify.RANGES))
    clips_out = []
    for i, c in enumerate(rng["clips"]):
        clips_out.append({
            "i": i, "t0": c["t0"], "t1": c["t1"],
            "decodes": [
                {"model": "medium.en", "gain": 1.0, "text": "Officer Dale Whitcomb, please state your full name"},
                {"model": "medium.en", "gain": 1.5, "text": "Officer Dale Whitcomb, please state your full name"},
                {"model": "large", "gain": 1.0, "text": "Officer Dale Whitcomb"},
                {"model": "large", "gain": 1.5, "text": "Officer Dale Whitcomb"}
            ]
        })
    write_json(files.p(name_verify.OUT), {"clips": clips_out})

    # 5. Run finish()
    res = name_verify.finish(sample_job)
    assert res["occurrences"] > 0
    assert res["proposed"] > 0

    # Verify review_items.json
    items_data = items_mod.load(files)
    name_items = [it for it in items_data["items"] if it["kind"] == "name"]
    assert len(name_items) > 0
    assert name_items[0]["proposal"] is not None
    assert name_items[0]["proposal"]["preferred"] == "Dale Whitcomb"


def test_gate_eval_names(sample_job, settings):
    """Test gate checklist evaluation of name verification standard (_eval_names)."""
    files = JobFiles(sample_job)
    items_data = items_mod.load(files)

    # Before name check ran
    status, msg, pend = jobs._eval_names(items_data, has_parts=True, cur_parts="sha123", pending=0)
    assert status == "failed"

    # Stamp name_check done
    items_data["name_check"] = {
        "at": "2026-11-17T12:00:00Z",
        "parts_sha256": "sha123",
        "terms": 3,
        "matches": 2
    }
    items_mod.save(files, items_data)

    status, msg, pend = jobs._eval_names(items_data, has_parts=True, cur_parts="sha123", pending=0)
    assert status == "passed"



def test_the_gate_requires_the_audio_name_check_when_the_job_needs_it(sample_job):
    files = JobFiles(sample_job)
    data = items_mod.load(files)
    data["name_check"] = {"at": "x", "parts_sha256": "sha1", "terms": 3, "matches": 0}
    # not required (a manual job): the text check alone decides
    assert jobs._eval_names(data, True, "sha1", 0)[0] == "passed"
    # required and never run, failed, stale, or run on an older draft: never green
    assert jobs._eval_names(data, True, "sha1", 0, audio_run={"status": "not_started"})[0] == "failed"
    assert jobs._eval_names(data, True, "sha1", 0, audio_run={"status": "failed"})[0] == "failed"
    data["name_verify"] = {"parts_sha256": "old", "verified": 4, "occurrences": 5}
    assert jobs._eval_names(data, True, "sha1", 0, audio_run={"status": "done"})[0] == "stale"
    assert jobs._eval_names(data, True, "sha1", 0, audio_run={"status": "done", "stale": True})[0] == "stale"
    data["name_verify"]["parts_sha256"] = "sha1"
    state, detail, _ = jobs._eval_names(data, True, "sha1", 0, audio_run={"status": "done"})
    assert state == "passed" and "4 of 5 heard as written" in detail
