"""Tests for the Four-State Delivery Gate (M-1).

Every gate standard must resolve strictly to one of:
  - passed: stage ran cleanly, current for latest draft, zero pending/blocking findings
  - flagged: stage ran cleanly, N undecided or blocking findings remain
  - failed: stage crashed, timed out, was skipped, never ran, produced no results, or is running
  - stale: stage ran on an older draft (parts / transcript / record bounds changed afterward)

Delivery must be refused server-side whenever any item is not cleared (passed or overridden).
A failed stage must NEVER appear as "0 pending" or green.
Fictional fixtures only.
"""
import json
import os
import pytest

from pro_scripts import audit, items as items_mod, jobs
from pro_scripts.config import Settings, load_settings
from pro_scripts.parts import parts_hash
from pro_scripts.store import JobFiles, append_jsonl, now_iso, read_json, write_json

_DEF_SETTINGS = load_settings()


def _set_stage(files, stage, status, stale=False, ts=None):
    append_jsonl(files.stages, {
        "run_id": f"test:{stage}:1",
        "job_id": files.pipeline_job()["job_id"],
        "stage": stage,
        "status": status,
        "stale": stale,
        "finished_at": ts or now_iso(),
    })


def test_gate_has_eight_rows_and_four_states_structure(sample_job):
    g = jobs.gate(sample_job, settings=_DEF_SETTINGS)
    assert g["of"] == 8
    row_ids = [r["id"] for r in g["rows"]]
    assert row_ids == ["record", "inaudible", "gaps", "undrafted", "speakers", "names", "checks", "current"]
    for r in g["rows"]:
        assert r["state"] in jobs.GATE_STATES
        assert isinstance(r["clear"], bool)
        assert isinstance(r["ok"], bool)
        assert isinstance(r["overridable"], bool)


# --------------------------------------------------------------------------- Record start
def test_record_start_four_states(sample_job):
    files = JobFiles(sample_job)
    pj = files.pipeline_job()

    # 1. Failed: no window set, findcall not started
    pj["body_minutes"] = [0, 9999]
    write_json(sample_job, pj)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "record")
    assert r["state"] == "failed" and not r["clear"]

    # 2. Flagged: proposed window exists in job.json, but unconfirmed by person
    pj["body_minutes"] = [1.5, 10.0]
    write_json(sample_job, pj)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "record")
    assert r["state"] == "flagged" and not r["clear"]

    # 3. Stale: findcall was marked stale
    _set_stage(files, "findcall", "done", stale=True)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "record")
    assert r["state"] == "stale" and not r["clear"]

    # 4. Passed: a person explicitly marked the record
    jobs.set_record(sample_job, 90.0, 600.0, "Riley Scopist")
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "record")
    assert r["state"] == "passed" and r["clear"] and r["ok"]


# --------------------------------------------------------------------------- Inaudibles
def test_inaudibles_four_states(sample_job):
    files = JobFiles(sample_job)
    rec_out = os.path.join(files.review_dir(), "recover_out.json")

    # 1. Failed: recovery not run
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "inaudible")
    assert r["state"] == "failed" and not r["clear"]

    # Also failed if stage status is "done" but recover_out.json is missing
    _set_stage(files, "recover", "done")
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "inaudible")
    assert r["state"] == "failed" and "results are missing" in r["detail"]

    # 2. Flagged: recover done, recover_out.json present, pending items > 0
    write_json(rec_out, {"clips": []})
    data = items_mod.load(files)
    data["items"].append({
        "id": "INA-001", "kind": "inaudible", "key": "ina|test|0", "status": "pending",
        "line_id": "part01.txt:1", "evidence": {}, "proposal": None
    })
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "inaudible")
    assert r["state"] == "flagged" and r["pending"] == 1

    # 3. Stale: stage marked stale
    _set_stage(files, "recover", "done", stale=True)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "inaudible")
    assert r["state"] == "stale" and not r["clear"]

    # 4. Passed: recover done, recover_out.json present, 0 pending
    _set_stage(files, "recover", "done", stale=False)
    data["items"][0]["status"] = "accepted"
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "inaudible")
    assert r["state"] == "passed" and r["clear"] and r["ok"]


# --------------------------------------------------------------------------- Gaps / Skipped speech
def test_skipped_speech_failed_never_looks_green(sample_job):
    """Core bug in M-1: a stage that crashed or was skipped must not show as 0 pending / passed."""
    files = JobFiles(sample_job)

    # Failed run
    _set_stage(files, "gaps", "failed")
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "gaps")
    assert r["state"] == "failed"
    assert not r["clear"]
    assert "re-run required" in r["detail"]

    # Interrupted run
    _set_stage(files, "gaps", "interrupted")
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "gaps")
    assert r["state"] == "failed"
    assert not r["clear"]


def test_skipped_speech_four_states(sample_job):
    files = JobFiles(sample_job)
    gaps_out = os.path.join(files.review_dir(), "gaps_out.json")

    # 1. Failed: not run
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "gaps")
    assert r["state"] == "failed"

    # 2. Flagged: stage done, output present, 1 pending gap item
    _set_stage(files, "gaps", "done")
    write_json(gaps_out, {"gaps": []})
    data = items_mod.load(files)
    data["items"].append({
        "id": "GAP-001", "kind": "gap", "key": "gap|10.0|15.0", "status": "pending",
        "clip": [10.0, 15.0], "evidence": {}, "proposal": None
    })
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "gaps")
    assert r["state"] == "flagged" and r["pending"] == 1

    # 3. Stale: stage marked stale
    _set_stage(files, "gaps", "done", stale=True)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "gaps")
    assert r["state"] == "stale"

    # 4. Passed: stage done, output present, 0 pending
    _set_stage(files, "gaps", "done", stale=False)
    data["items"][0]["status"] = "kept"
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "gaps")
    assert r["state"] == "passed" and r["clear"] and r["ok"]


# --------------------------------------------------------------------------- Heard-but-not-drafted (undrafted)
def test_undrafted_four_states(sample_job):
    files = JobFiles(sample_job)
    pj = files.pipeline_job()
    cur_parts = parts_hash(files.parts_dir())
    body = pj.get("body_minutes")

    # 1. Failed: undrafted check never ran
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "undrafted")
    assert r["state"] == "failed" and "not run" in r["detail"]

    # Also failed if undrafted_check state == "failed"
    data = items_mod.load(files)
    data["undrafted_check"] = {"state": "failed", "reason": "Check crashed unexpectedly"}
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "undrafted")
    assert r["state"] == "failed"

    # 2. Flagged: check ran, 1 pending undrafted item
    data["undrafted_check"] = {
        "state": "ran", "words": 150, "parts_sha256": cur_parts,
        "window": list(body), "reason": ""
    }
    data["items"].append({
        "id": "GAP-002", "kind": "gap", "subkind": "undrafted", "key": "und|20.0|25.0",
        "status": "pending", "proposal": {"op": "insert", "text": "fictional phrase"}
    })
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "undrafted")
    assert r["state"] == "flagged" and r["pending"] == 1

    # 3. Stale: draft changed after check
    data["undrafted_check"]["parts_sha256"] = "old_sha"
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "undrafted")
    assert r["state"] == "stale"

    # 4. Passed: check ran, matching sha & window, 0 pending
    data["undrafted_check"]["parts_sha256"] = cur_parts
    data["items"][-1]["status"] = "accepted"
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "undrafted")
    assert r["state"] == "passed" and r["clear"] and r["ok"]
    assert "150 first-pass words compared" in r["detail"]


# --------------------------------------------------------------------------- Speaker check
def test_speaker_check_unreliable_voice_prints_are_flagged_not_passed(sample_job):
    """M-12: a clean run that could not build reliable voice prints is FLAGGED (never passed; a reporter who knows
    the voices may attest to them when overrides are on).  Missing results stay FAILED."""
    files = JobFiles(sample_job)
    spk_out = os.path.join(files.review_dir(), "speaker_audit.json")
    write_json(spk_out, {"items": [], "thresholds": {}, "prints": {}, "self_test": {}})
    _set_stage(files, "speakers", "done")

    # Too little speech to enroll voice print (no_prints)
    data = items_mod.load(files)
    data["speaker_meta"] = {"no_prints": True, "prints": {}, "self_test": {"total": 0, "ok": 0}}
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "speakers")
    assert r["state"] == "flagged" and not r["clear"]
    assert "too little labeled speech" in r["detail"]

    # Low self-test accuracy (< 90%)
    data["speaker_meta"] = {"no_prints": False, "prints": {"C": "vec"}, "self_test": {"total": 10, "ok": 8}}
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "speakers")
    assert r["state"] == "flagged" and not r["clear"]
    assert "self-test 80%" in r["detail"]


    # results missing: a failed check, not a flag
    data.pop("speaker_meta")
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "speakers")
    assert r["state"] == "failed" and not r["overridable"]


def test_speaker_check_four_states(sample_job):
    files = JobFiles(sample_job)
    spk_out = os.path.join(files.review_dir(), "speaker_audit.json")

    # 1. Failed: stage not run
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "speakers")
    assert r["state"] == "failed"

    # 2. Flagged: stage done, prints reliable, 1 pending item
    _set_stage(files, "speakers", "done")
    write_json(spk_out, {"items": []})
    data = items_mod.load(files)
    data["speaker_meta"] = {"no_prints": False, "prints": {"C": "vec"}, "self_test": {"total": 10, "ok": 10}}
    data["items"].append({
        "id": "SPK-001", "kind": "speaker", "key": "spk|CHECK|C|text", "status": "pending",
        "current": "C", "proposal": None
    })
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "speakers")
    assert r["state"] == "flagged" and r["pending"] == 1

    # 3. Stale: stage marked stale
    _set_stage(files, "speakers", "done", stale=True)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "speakers")
    assert r["state"] == "stale"

    # 4. Passed: stage done, reliable, 0 pending
    _set_stage(files, "speakers", "done", stale=False)
    data["items"][-1]["status"] = "accepted"
    items_mod.save(files, data)
    r = next(x for x in jobs.gate(sample_job, settings=_DEF_SETTINGS)["rows"] if x["id"] == "speakers")
    assert r["state"] == "passed" and r["clear"] and r["ok"]


def _setup_cleared_job(sample_job, tmp_path):
    """Sets up a complete fictional job where all 8 gate checks pass and a build exists."""
    import dataclasses
    import docx
    from pro_scripts.config import load_settings
    files = JobFiles(sample_job)
    pj = files.pipeline_job()
    cur_parts = parts_hash(files.parts_dir())
    body = [1.0, 10.0]
    pj["body_minutes"] = body
    write_json(sample_job, pj)

    # 1. Record start
    audit.log(files, pj["job_id"], "record_marked", reviewer="Riley", before=[0, 9999], after=body,
              ts="2026-11-17T01:00:00")

    # 2. Inaudibles
    _set_stage(files, "recover", "done", ts="2026-11-17T02:00:00")
    write_json(os.path.join(files.review_dir(), "recover_out.json"), {"clips": []})

    # 3. Gaps
    _set_stage(files, "gaps", "done", ts="2026-11-17T02:00:00")
    write_json(os.path.join(files.review_dir(), "gaps_out.json"), {"gaps": []})

    # 4. Undrafted
    data = items_mod.load(files)
    data["undrafted_check"] = {
        "state": "ran", "words": 120, "parts_sha256": cur_parts, "window": body, "reason": ""
    }

    # 5. Speakers
    _set_stage(files, "speakers", "done", ts="2026-11-17T02:00:00")
    write_json(os.path.join(files.review_dir(), "speaker_audit.json"), {"items": []})
    data["speaker_meta"] = {"no_prints": False, "prints": {"C": "vec"}, "self_test": {"total": 10, "ok": 10}}

    # 6. Names
    data["name_check"] = {"terms": 2, "parts_sha256": cur_parts, "matches": 2}
    items_mod.save(files, data)

    # 7-8. Build v1 & checks
    vdir = os.path.join(files.deliverables, "v1")
    os.makedirs(vdir, exist_ok=True)
    docx_path = os.path.join(vdir, "transcript.docx")
    d = docx.Document()
    d.add_paragraph("THE COURT: Fictional hearing line.")
    d.save(docx_path)
    write_json(os.path.join(vdir, "manifest.json"), {
        "version": 1, "docx": os.path.relpath(docx_path, files.dir), "pdf": None,
        "pages": 1, "blocking": 0, "pdf_pages_ok": True,
        "inputs_sha256": jobs._inputs_hash(files), "parts_sha256": cur_parts, "delivered": []
    })
    _set_stage(files, "build", "done", ts="2026-11-17T02:00:00")

    deliv_dir = str(tmp_path / "out")
    settings = dataclasses.replace(load_settings(), delivery_dir=deliv_dir, allow_gate_overrides=True)
    return files, settings


# --------------------------------------------------------------------------- Delivery tests
def test_delivery_refused_on_uncleared_gate(sample_job, tmp_path):
    import dataclasses
    from pro_scripts.config import load_settings
    settings = dataclasses.replace(load_settings(), delivery_dir=str(tmp_path / "out"))
    with pytest.raises(jobs.Conflict) as exc:
        jobs.deliver(settings, sample_job, 1, "Riley Scopist")
    assert "Delivery is blocked" in str(exc.value)


def test_delivery_refused_on_failed_row_alone(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    # Break recovery stage alone
    _set_stage(files, "recover", "failed")
    with pytest.raises(jobs.Conflict) as exc:
        jobs.deliver(settings, sample_job, 1, "Riley Scopist")
    err = str(exc.value)
    assert "Delivery is blocked" in err
    assert "Every (inaudible) re-listened" in err
    assert "could not be confirmed" in err


def test_delivery_refused_on_stale_row_alone(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    # Mark gaps stage stale alone
    _set_stage(files, "gaps", "done", stale=True)
    with pytest.raises(jobs.Conflict) as exc:
        jobs.deliver(settings, sample_job, 1, "Riley Scopist")
    err = str(exc.value)
    assert "Delivery is blocked" in err
    assert "Skipped speech reviewed" in err
    assert "is out of date" in err


def test_delivery_refused_on_flagged_row_alone(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    # Add a pending inaudible item alone
    data = items_mod.load(files)
    data["items"].append({
        "id": "INA-101", "kind": "inaudible", "key": "ina|pending|0", "status": "pending",
        "proposal": None
    })
    items_mod.save(files, data)
    with pytest.raises(jobs.Conflict) as exc:
        jobs.deliver(settings, sample_job, 1, "Riley Scopist")
    err = str(exc.value)
    assert "Delivery is blocked" in err
    assert "Every (inaudible) re-listened" in err
    assert "still has open items" in err


def test_delivery_succeeds_when_gate_is_cleared(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    res = jobs.deliver(settings, sample_job, 1, "Riley Scopist")
    assert "transcript.docx" in res["files"]
    assert res["overrides"] == []
    # Verify file copied to delivery destination
    assert os.path.isfile(os.path.join(res["to"], "transcript.docx"))
    # Verify manifest updated
    m = jobs.versions(files)[-1]
    assert len(m["delivered"]) == 1
    assert m["delivered"][0]["by"] == "Riley Scopist"
    # Verify audit log recorded delivery
    entries = audit.entries(files)
    assert any(e.get("action") == "delivered" and e.get("reviewer") == "Riley Scopist" for e in entries)


def test_delivery_past_override_records_overrides_in_manifest_and_audit(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    # Flag the speakers row (advisory) with 1 item
    data = items_mod.load(files)
    data["items"].append({
        "id": "SPK-202", "kind": "speaker", "key": "spk|overridden|0", "status": "pending",
        "proposal": None
    })
    items_mod.save(files, data)

    # Delivery blocked before override
    with pytest.raises(jobs.Conflict):
        jobs.deliver(settings, sample_job, 1, "Riley")

    # Apply override
    jobs.override_gate(settings, sample_job, "speakers", "Listened: the labels are right.", "Riley")

    # Delivery now succeeds
    res = jobs.deliver(settings, sample_job, 1, "Riley")
    assert len(res["overrides"]) == 1
    assert res["overrides"][0]["row"] == "speakers"
    assert "labels are right" in res["overrides"][0]["reason"]

    # Manifest contains override record
    m = jobs.versions(files)[-1]
    assert len(m["delivered"]) == 1
    assert "overrides" in m["delivered"][0]
    assert m["delivered"][0]["overrides"][0]["row"] == "speakers"

    # Audit log contains override record
    deliv_entry = next(e for e in audit.entries(files) if e.get("action") == "delivered")
    assert deliv_entry["after"]["overrides"][0]["row"] == "speakers"


# --------------------------------------------------------------------------- Overrides
def test_override_policy_enforcement(sample_job):
    import dataclasses
    from pro_scripts.config import load_settings
    files = JobFiles(sample_job)
    base_settings = load_settings()
    disabled_settings = dataclasses.replace(base_settings, allow_gate_overrides=False)
    enabled_settings = dataclasses.replace(base_settings, allow_gate_overrides=True)

    # 1. Overrides disabled by settings -> rejected
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(disabled_settings, sample_job, "inaudible", "Reason for override here", "Riley")
    assert "turned off" in str(exc.value)

    # 2. Reason too short (< 10 chars) -> rejected
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(enabled_settings, sample_job, "inaudible", "short", "Riley")
    assert "at least 10 characters" in str(exc.value)

    # 3. Record start can NEVER be overridden
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(enabled_settings, sample_job, "record", "Valid length reason here", "Riley")
    assert "record start can't be overridden" in str(exc.value)

    # 4. Build checks that did not run cannot be overridden
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(enabled_settings, sample_job, "checks", "Valid length reason here", "Riley")
    assert "overridden" in str(exc.value)

    # 4b. Hard rows can NEVER be overridden (M-12): every (inaudible), skipped speech, heard-but-not-drafted, current build
    for hard in ("inaudible", "gaps", "undrafted", "current"):
        with pytest.raises(jobs.Conflict) as exc:
            jobs.override_gate(enabled_settings, sample_job, hard, "Valid length reason here", "Riley")
        assert "can never be overridden" in str(exc.value)

    # 5. Failed items cannot be overridden (only flagged or stale)
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(enabled_settings, sample_job, "speakers", "Valid length reason here", "Riley")
    assert "Only an item that is flagged or out of date can be overridden" in str(exc.value)

    # 6. Flagged item CAN be overridden
    _set_stage(files, "speakers", "done")
    write_json(os.path.join(files.review_dir(), "speaker_audit.json"), {"items": []})
    data = items_mod.load(files)
    data["speaker_meta"] = {"no_prints": False, "prints": {"C": "vec"}, "self_test": {"total": 10, "ok": 10}}
    items_mod.save(files, data)
    data = items_mod.load(files)
    data["items"].append({
        "id": "SPK-099", "kind": "speaker", "key": "spk|flagged|0", "status": "pending",
        "proposal": None
    })
    items_mod.save(files, data)

    # Gate shows flagged
    g = jobs.gate(sample_job, settings=enabled_settings)
    r = next(x for x in g["rows"] if x["id"] == "speakers")
    assert r["state"] == "flagged" and not r["clear"]

    # Now override it
    g_after = jobs.override_gate(enabled_settings, sample_job, "speakers", "Listened: the labels are right.", "Riley")
    r_after = next(x for x in g_after["rows"] if x["id"] == "speakers")
    assert r_after["state"] == "flagged"     # preserves honest state
    assert r_after["clear"] is True          # but clear for delivery
    assert r_after["ok"] is False
    assert r_after["overridden"]["by"] == "Riley"
    assert "labels are right" in r_after["overridden"]["reason"]

    # 7. Draft edit invalidates the override (parts sha changed)
    part1 = os.path.join(files.parts_dir(), "part01.txt")
    with open(part1, "a", encoding="utf-8") as f:
        f.write("\nC: A new line was spoken here.\n")
    g_void = jobs.gate(sample_job, settings=enabled_settings)
    r_void = next(x for x in g_void["rows"] if x["id"] == "speakers")
    assert r_void["overridden"] is None
    assert r_void["clear"] is False


def test_override_invalidated_when_pending_items_change(sample_job):
    """Overrides must NOT hide new findings: adding a new pending item changes pending_hash and voids override."""
    import dataclasses
    from pro_scripts.config import load_settings
    files = JobFiles(sample_job)
    settings = dataclasses.replace(load_settings(), allow_gate_overrides=True)

    _set_stage(files, "speakers", "done")
    write_json(os.path.join(files.review_dir(), "speaker_audit.json"), {"items": []})
    data = items_mod.load(files)
    data["speaker_meta"] = {"no_prints": False, "prints": {"C": "vec"}, "self_test": {"total": 10, "ok": 10}}
    items_mod.save(files, data)
    data = items_mod.load(files)
    data["items"].append({
        "id": "SPK-301", "kind": "speaker", "key": "spk|item1|0", "status": "pending",
        "proposal": None
    })
    items_mod.save(files, data)

    # Override row
    jobs.override_gate(settings, sample_job, "speakers", "Overriding single finding", "Riley")
    g = jobs.gate(sample_job, settings=settings)
    assert next(x for x in g["rows"] if x["id"] == "speakers")["clear"] is True

    # Re-running recover adds a second finding without changing the draft
    data = items_mod.load(files)
    data["items"].append({
        "id": "SPK-302", "kind": "speaker", "key": "spk|item2|0", "status": "pending",
        "proposal": None
    })
    items_mod.save(files, data)

    # Gate must now be blocked: old override does not cover new findings!
    g_new = jobs.gate(sample_job, settings=settings)
    r = next(x for x in g_new["rows"] if x["id"] == "speakers")
    assert r["clear"] is False
    assert r["overridden"] is None


def test_turning_off_overrides_immediately_revokes_them(sample_job):
    """When allow_gate_overrides is False, previously logged overrides do not clear rows."""
    import dataclasses
    from pro_scripts.config import load_settings
    files = JobFiles(sample_job)
    enabled = dataclasses.replace(load_settings(), allow_gate_overrides=True)
    disabled = dataclasses.replace(load_settings(), allow_gate_overrides=False)

    _set_stage(files, "speakers", "done")
    write_json(os.path.join(files.review_dir(), "speaker_audit.json"), {"items": []})
    data = items_mod.load(files)
    data["speaker_meta"] = {"no_prints": False, "prints": {"C": "vec"}, "self_test": {"total": 10, "ok": 10}}
    items_mod.save(files, data)
    data = items_mod.load(files)
    data["items"].append({
        "id": "SPK-401", "kind": "speaker", "key": "spk|item1|0", "status": "pending",
        "proposal": None
    })
    items_mod.save(files, data)

    # Override with settings enabled
    jobs.override_gate(enabled, sample_job, "speakers", "Valid length override reason.", "Riley")
    g_en = jobs.gate(sample_job, settings=enabled)
    assert next(x for x in g_en["rows"] if x["id"] == "speakers")["clear"] is True

    # Evaluate gate with overrides disabled -> immediately revoked!
    g_dis = jobs.gate(sample_job, settings=disabled)
    r_dis = next(x for x in g_dis["rows"] if x["id"] == "speakers")
    assert r_dis["clear"] is False
    assert r_dis["overridden"] is None


def test_gate_requires_settings(sample_job):
    """A caller that forgets the settings must fail loudly, not quietly drop every override."""
    with pytest.raises(TypeError):
        jobs.gate(sample_job)
    with pytest.raises(TypeError):
        jobs.gate(sample_job, None)


def _manifest(files):
    p = os.path.join(files.deliverables, "v1", "manifest.json")
    return p, read_json(p)


def test_blocking_format_problems_are_hard_but_a_pdf_only_mismatch_is_advisory(sample_job, tmp_path):
    """M-12: a Word file with blocking format problems is never delivered past; a PDF whose page count is off (the
    Word file is fine) may be, with a typed reason, when overrides are on."""
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    p, m = _manifest(files)
    m["blocking"] = 2
    write_json(p, m)
    row = next(r for r in jobs.gate(sample_job, settings=settings)["rows"] if r["id"] == "checks")
    assert row["state"] == "flagged" and row["hard"] and not row["overridable"]
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(settings, sample_job, "checks", "Valid length reason here", "Riley")
    assert "Blocking format problems can't be overridden" in str(exc.value)

    m["blocking"], m["pdf_pages_ok"] = 0, False
    write_json(p, m)
    row = next(r for r in jobs.gate(sample_job, settings=settings)["rows"] if r["id"] == "checks")
    assert row["detail"] == jobs.PDF_ONLY_DETAIL and row["overridable"] and not row["hard"]
    g = jobs.override_gate(settings, sample_job, "checks", "Sending the Word file; PDF to follow.", "Riley")
    assert next(r for r in g["rows"] if r["id"] == "checks")["clear"] and g["ready"]


def test_every_hard_row_is_marked_and_never_overridable_whatever_its_state(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    data = items_mod.load(files)
    data["items"] += [{"id": "INA-777", "kind": "inaudible", "key": "ina|h|0", "status": "pending", "proposal": None},
                      {"id": "GAP-777", "kind": "gap", "key": "gap|h", "status": "pending", "proposal": None},
                      {"id": "GAP-778", "kind": "gap", "subkind": "overlap", "key": "ovl|1.0", "status": "pending",
                       "proposal": None}]
    items_mod.save(files, data)
    rows = {r["id"]: r for r in jobs.gate(sample_job, settings=settings)["rows"]}
    for rid in ("inaudible", "gaps", "undrafted"):
        assert rows[rid]["state"] == "flagged" and rows[rid]["hard"] and not rows[rid]["overridable"], rid
    assert rows["undrafted"]["pending"] == 1                    # possible crosstalk counts in that row
    for rid in ("record", "inaudible", "gaps", "undrafted", "current"):
        with pytest.raises(jobs.Conflict):
            jobs.override_gate(settings, sample_job, rid, "Valid length reason here", "Riley")


def test_an_override_used_at_delivery_is_written_into_the_review_notes(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    _set_stage(files, "speakers", "done")
    data = items_mod.load(files)
    data["items"].append({"id": "SPK-555", "kind": "speaker", "key": "spk|n|0", "status": "pending", "proposal": None})
    items_mod.save(files, data)
    jobs.override_gate(settings, sample_job, "speakers", "Listened: the labels are right.", "Riley")
    res = jobs.deliver(settings, sample_job, 1, "Riley")
    notes = [f for f in res["files"] if f.startswith("REVIEW_NOTES_")]
    assert notes
    text = open(os.path.join(res["to"], notes[0]), encoding="utf-8").read()
    assert "DELIVERED PAST (OVERRIDES)" in text and "Listened: the labels are right." in text and "Riley" in text


def test_weak_voice_prints_can_be_attested_and_print_in_review_notes_but_an_unrun_check_cannot(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    data = items_mod.load(files)
    data["speaker_meta"] = {"no_prints": True, "prints": {}, "self_test": {"total": 0, "ok": 0}}
    items_mod.save(files, data)
    row = next(r for r in jobs.gate(sample_job, settings=settings)["rows"] if r["id"] == "speakers")
    assert row["state"] == "flagged" and row["overridable"] and not row["hard"]
    jobs.override_gate(settings, sample_job, "speakers", "I was in court; the Judge is Judge Hollis.", "Riley")
    res = jobs.deliver(settings, sample_job, 1, "Riley")
    notes = next(f for f in res["files"] if f.startswith("REVIEW_NOTES_"))
    assert "Judge Hollis" in open(os.path.join(res["to"], notes), encoding="utf-8").read()


def test_a_speaker_check_that_never_ran_cannot_be_overridden(sample_job):
    import dataclasses
    settings = dataclasses.replace(load_settings(), allow_gate_overrides=True)
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(settings, sample_job, "speakers", "I recognise every voice here.", "Riley")
    assert "did not run or failed" in str(exc.value)


def test_names_can_be_overridden_when_stale_but_not_when_flagged(sample_job, tmp_path):
    files, settings = _setup_cleared_job(sample_job, tmp_path)
    data = items_mod.load(files)
    data["items"].append({"id": "NAM-001", "kind": "name", "key": "nam|1", "status": "pending", "proposal": None})
    items_mod.save(files, data)
    row = next(r for r in jobs.gate(sample_job, settings=settings)["rows"] if r["id"] == "names")
    assert row["state"] == "flagged" and not row["overridable"]
    with pytest.raises(jobs.Conflict) as exc:
        jobs.override_gate(settings, sample_job, "names", "All names were checked by hand.", "Riley")
    assert "decided one by one" in str(exc.value)

    data = items_mod.load(files)
    data["items"][-1]["status"] = "accepted"
    data["name_check"]["parts_sha256"] = "an-older-draft"          # a small edit since the name check
    items_mod.save(files, data)
    row = next(r for r in jobs.gate(sample_job, settings=settings)["rows"] if r["id"] == "names")
    assert row["state"] == "stale" and row["overridable"]
    g = jobs.override_gate(settings, sample_job, "names", "Only a comma changed since the name check.", "Riley")
    assert next(r for r in g["rows"] if r["id"] == "names")["clear"]
