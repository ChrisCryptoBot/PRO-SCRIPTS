import os
import shutil

import pytest

from pro_scripts import audit
from pro_scripts.apply import Conflict, apply_decision
from pro_scripts.parts import parts_hash, read_parts
from pro_scripts.store import JobFiles

WHO = "Riley Scopist"


def parts_dir(job):
    return os.path.join(os.path.dirname(job), "parts")


def line(job, line_id):
    return next(p["raw"] for p in read_parts(parts_dir(job)) if p["id"] == line_id)


def test_no_decision_means_no_change(sample_job):
    """G1: without a decision the part files are byte-identical."""
    h = parts_hash(parts_dir(sample_job))
    with pytest.raises(Conflict):
        apply_decision(sample_job, {"op": "edit", "line_id": "part01.txt:7", "expect": line(sample_job, "part01.txt:7"),
                                    "text": "x"})  # nobody named
    assert parts_hash(parts_dir(sample_job)) == h
    assert audit.entries(JobFiles(sample_job)) == []


def test_fill_inaudible_is_logged_with_before_after(sample_job):
    raw = line(sample_job, "part02.txt:1")
    r = apply_decision(sample_job, {"op": "fill", "line_id": "part02.txt:1", "expect": raw, "fill": "Aaron Mora",
                                    "decided_by": WHO, "source": "machine", "item_id": "INA-017",
                                    "evidence": {"agree": "3 of 4"}})
    assert r["changed"]
    assert line(sample_job, "part02.txt:1") == "A: Uh, my boss' name is Aaron Mora.  He's a finance director."
    e = audit.entries(JobFiles(sample_job))[-1]
    assert e["action"] == "accepted" and e["reviewer"] == WHO and e["item_id"] == "INA-017"
    assert e["before"] == raw and "Aaron Mora" in e["after"]
    assert e["input_sha256"] != e["output_sha256"] and e["snapshot"]


def test_stale_line_is_refused(sample_job):
    with pytest.raises(Conflict) as ei:
        apply_decision(sample_job, {"op": "edit", "line_id": "part01.txt:7", "expect": "T: something else",
                                    "text": "x", "decided_by": WHO})
    assert "changed since" in str(ei.value)


def test_relabel_unidentified(sample_job):
    raw = line(sample_job, "part02.txt:8")
    assert raw == "U: Absolutely."
    apply_decision(sample_job, {"op": "relabel", "line_id": "part02.txt:8", "expect": raw, "code": "C", "decided_by": WHO})
    assert line(sample_job, "part02.txt:8") == "C: Absolutely."
    with pytest.raises(Conflict):
        apply_decision(sample_job, {"op": "relabel", "line_id": "part02.txt:8", "expect": "C: Absolutely.",
                                    "code": "ZZ", "decided_by": WHO})


def test_insert_shifts_ids_and_returns_remap(sample_job):
    raw = line(sample_job, "part02.txt:3")
    r = apply_decision(sample_job, {"op": "insert", "line_id": "part02.txt:3", "expect": raw, "code": "M",
                                    "text": "No objection.", "decided_by": WHO, "item_id": "GAP-03"})
    assert line(sample_job, "part02.txt:4") == "M: No objection."
    assert r["remap"]["part02.txt:8"] == "part02.txt:9"
    assert line(sample_job, "part02.txt:9") == "U: Absolutely."
    assert "part01.txt:7" not in r["remap"]  # other files untouched


def test_split_and_merge_round_trip(sample_job):
    from pro_scripts.pages import render_pages
    before_pages = render_pages(sample_job)["pages"]
    raw = line(sample_job, "part01.txt:7")  # T: That's right.
    full = line(sample_job, "part01.txt:11")  # long COURT turn
    text = full.split(": ", 1)[1]
    at = text.index("Is that")
    r = apply_decision(sample_job, {"op": "split", "line_id": "part01.txt:11", "expect": full, "at": at,
                                    "decided_by": WHO})
    assert line(sample_job, "part01.txt:12") == "C: Is that what we're going to hear, Counsel?"
    assert r["remap"]["part01.txt:12"] == "part01.txt:13"
    r2 = apply_decision(sample_job, {"op": "merge", "line_id": "part01.txt:11", "expect": line(sample_job, "part01.txt:11"),
                                     "next_id": "part01.txt:12", "next_expect": line(sample_job, "part01.txt:12"),
                                     "decided_by": WHO})
    assert r2["remap"]["part01.txt:13"] == "part01.txt:12"
    assert line(sample_job, "part01.txt:7") == raw
    # split then merge prints exactly the same pages (spacing inside a turn is the builder's job)
    assert [[ln["text"] for ln in p["lines"]] for p in render_pages(sample_job)["pages"]] == \
           [[ln["text"] for ln in p["lines"]] for p in before_pages]


def test_merge_refuses_different_speakers(sample_job):
    with pytest.raises(Conflict):
        apply_decision(sample_job, {"op": "merge", "line_id": "part01.txt:6", "expect": line(sample_job, "part01.txt:6"),
                                    "next_id": "part01.txt:7", "next_expect": line(sample_job, "part01.txt:7"),
                                    "decided_by": WHO})


def test_protected_needs_confirm_and_machine_is_dropped(sample_job):
    """G2: a machine proposal can never change uh-huh / mm-hmm; a person must confirm."""
    raw = line(sample_job, "part01.txt:28")
    with pytest.raises(Conflict) as ei:
        apply_decision(sample_job, {"op": "edit", "line_id": "part01.txt:28", "expect": raw, "text": "Uh-huh.",
                                    "decided_by": WHO})
    assert ei.value.detail.get("needs_confirm")
    apply_decision(sample_job, {"op": "edit", "line_id": "part01.txt:28", "expect": raw, "text": "Uh-huh.",
                                "decided_by": WHO, "confirm_protected": True})
    raw2 = line(sample_job, "part01.txt:28")
    with pytest.raises(Conflict):
        apply_decision(sample_job, {"op": "edit", "line_id": "part01.txt:28", "expect": raw2, "text": "Uh-uh.",
                                    "decided_by": WHO, "source": "machine"})
    assert line(sample_job, "part01.txt:28") == "A: Uh-huh."
    acts = [e["action"] for e in audit.entries(JobFiles(sample_job))]
    assert acts == ["edited", "dropped_by_guardrail"]


def test_keep_is_audit_only(sample_job):
    h = parts_hash(parts_dir(sample_job))
    r = apply_decision(sample_job, {"op": "keep", "line_id": "part02.txt:1", "expect": line(sample_job, "part02.txt:1"),
                                    "decided_by": WHO, "item_id": "INA-048", "note": "truly inaudible after re-listen"})
    assert not r["changed"] and parts_hash(parts_dir(sample_job)) == h
    assert audit.entries(JobFiles(sample_job))[-1]["action"] == "kept"


def test_same_decisions_same_bytes(sample_job, tmp_path):
    """G7: replaying the same decisions on the same input gives identical part files."""
    other = tmp_path / "copy"
    shutil.copytree(os.path.dirname(sample_job), other)
    job2 = str(other / "job.json")
    for j in (sample_job, job2):
        apply_decision(j, {"op": "fill", "line_id": "part02.txt:1", "expect": line(j, "part02.txt:1"),
                           "fill": "Aaron Mora", "decided_by": WHO})
        apply_decision(j, {"op": "relabel", "line_id": "part02.txt:8", "expect": line(j, "part02.txt:8"),
                           "code": "C", "decided_by": WHO})
    assert parts_hash(parts_dir(sample_job)) == parts_hash(parts_dir(job2))


def test_a_fill_keeps_the_sentence_punctuation_the_mark_stood_for():
    from pro_scripts.apply import _fill_text
    assert _fill_text("(Inaudible.)", "Preferably a morning docket", "") == "Preferably a morning docket."
    assert _fill_text("(inaudible)", "Preferably a morning docket", "") == "Preferably a morning docket."   # mark ends the line
    assert _fill_text("(inaudible)", "of last year", "  and then we left.") == "of last year"               # mid-sentence
    assert _fill_text("(inaudible)", "Preferably a morning docket", ".") == "Preferably a morning docket"    # period already follows
    assert _fill_text("(Inaudible.)", "Is that correct?", "") == "Is that correct?"                          # never doubled
