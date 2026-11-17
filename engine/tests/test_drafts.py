import json
import os

import pytest

from pro_scripts import audit, drafts
from pro_scripts.pages import render_pages
from pro_scripts.store import JobFiles

SEGS = [  # (start s, end s, text) -- fictional
    {"t": 5.0, "e": 9.0, "text": "Is the next one ready?"},             # before the record: left out
    {"t": 12.4, "e": 18.0, "text": "All right. This next matter is Number 99017-B."},
    {"t": 18.5, "e": 21.0, "text": " Marisol Reyes for the State. "},
    {"t": 22.0, "e": 22.4, "text": "..."},                              # no words: skipped
    {"t": 110.2, "e": 111.1, "text": "We are in recess."},
    {"t": 115.0, "e": 118.0, "text": "Do you want the next file now?"},  # after the record: left out
]


def test_draft_covers_only_the_record_and_starts_unidentified():
    lines, n = drafts.draft_lines(SEGS, [0.2, 1.86], "2026-01-05")
    turns = [l for l in lines if l.startswith("U: ")]
    assert n == 3 and turns == ["U: All right. This next matter is Number 99017-B.",
                                "U: Marisol Reyes for the State.", "U: We are in recess."]
    assert "N:                   P-R-O-C-E-E-D-I-N-G-S:" in lines
    assert any("(January 5th, 2026)" in l for l in lines)
    assert lines[-1] == "MARK: adjourn"


def _set_body(sample_job, body):
    pj = json.load(open(sample_job))
    pj["body_minutes"] = body
    json.dump(pj, open(sample_job, "w"))


def _job_with_draft_inputs(sample_job, monkeypatch):
    jd = os.path.dirname(sample_job)
    _set_body(sample_job, [0.2, 1.86])
    for f in os.listdir(os.path.join(jd, "parts")):
        os.remove(os.path.join(jd, "parts", f))
    monkeypatch.setattr(drafts, "_asr_segments", lambda job, tag="main": SEGS)
    return jd


def test_first_draft_renders_and_is_audited(sample_job, monkeypatch):
    _job_with_draft_inputs(sample_job, monkeypatch)
    res = drafts.make_first_draft(sample_job, "Riley Scopist")
    assert res["turns"] > 0 and not res["replaced"]
    page5 = [ln["text"] for ln in render_pages(sample_job)["pages"][0]["lines"]]
    assert page5[0] == "                  P-R-O-C-E-E-D-I-N-G-S:"
    assert any(t.startswith("              UNIDENTIFIED SPEAKER:  All right.") for t in page5)
    e = audit.entries(JobFiles(sample_job))[-1]
    assert e["action"] == "drafted" and e["reviewer"] == "Riley Scopist"


def test_never_overwrites_without_confirmation(sample_job, monkeypatch):
    _set_body(sample_job, [0.2, 1.86])
    monkeypatch.setattr(drafts, "_asr_segments", lambda job, tag="main": SEGS)
    before = open(os.path.join(os.path.dirname(sample_job), "parts", "part01.txt"), encoding="utf-8").read()
    with pytest.raises(drafts.DraftError, match="already have text"):
        drafts.make_first_draft(sample_job, "Riley Scopist")
    assert open(os.path.join(os.path.dirname(sample_job), "parts", "part01.txt"), encoding="utf-8").read() == before
    res = drafts.make_first_draft(sample_job, "Riley Scopist", overwrite=True)
    assert res["replaced"]
    snaps = os.listdir(JobFiles(sample_job).snapshots)
    assert any(s.startswith("before_redraft_") for s in snaps)


def test_needs_a_confirmed_record(sample_job, monkeypatch):
    _job_with_draft_inputs(sample_job, monkeypatch)
    pj = json.load(open(sample_job))
    pj["body_minutes"] = [0, 9999]
    json.dump(pj, open(sample_job, "w"))
    with pytest.raises(drafts.DraftError, match="record start"):
        drafts.make_first_draft(sample_job, "Riley Scopist")
