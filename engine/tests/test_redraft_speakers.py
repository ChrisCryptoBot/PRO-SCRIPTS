"""A redraft for a changed record window keeps the speakers already named (fictional job, fake first pass)."""
import json
import os

import pytest

from pro_scripts import drafts
from pro_scripts.parts import parts_hash, read_parts
from pro_scripts.store import JobFiles, write_json

# (start, end, speaker, words) as the first pass heard them, and as the old draft labeled them
SPOKEN = [(10.0, 13.0, "C", "This next matter is Number 99040-A, State versus Pat Doe."),
          (14.0, 17.0, "M", "Good morning, Judge. Marisol Reyes for the State."),
          (18.0, 21.0, "C", "Good morning. Mr. Grant, are you ready?"),
          (22.0, 25.0, "T", "Ready, Your Honor. Thomas Grant for Mr. Doe."),
          (26.0, 29.0, "C", "All right. We are in recess.")]


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    jd = tmp_path / "job"
    (jd / "parts").mkdir(parents=True)
    (jd / "work").mkdir()
    pj = {"job_id": "redraft_fixture", "case": "State v. Pat Doe, Cause No. 99040-A", "audio": "",
          "asr_prompt": "", "body_minutes": [9.5 / 60, 30.0 / 60], "out_docx": str(jd / "o.docx"),
          "labels": {"M": "MS. REYES:", "T": "MR. GRANT:"},
          "speakers": {"names": {"C": "Judge", "M": "Reyes", "T": "Grant"}, "label_for": {}, "refs": {}},
          "front": {}, "cert": {}}
    write_json(str(jd / "job.json"), pj)
    cache = tmp_path / "home" / ".court-pipeline" / "cache" / "redraft_fixture"
    cache.mkdir(parents=True)
    with open(cache / "asr_main.jsonl", "w", encoding="utf-8") as f:
        for a, b, _c, text in SPOKEN:
            ws = text.split()
            step = (b - a) / len(ws)
            f.write(json.dumps({"t": a, "e": b, "text": text, "words": [
                [round(a + k * step, 2), round(a + (k + 1) * step - 0.05, 2), w] for k, w in enumerate(ws)]}) + "\n")
    # the old draft, labeled by a person, with an alignment that belongs to it
    lines = ["N:   P-R-O-C-E-E-D-I-N-G-S:"] + ["%s: %s" % (c, t) for _a, _b, c, t in SPOKEN] + ["MARK: adjourn"]
    open(jd / "parts" / "part01.txt", "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    al = [{"id": "part01.txt:%d" % (k + 2), "start": a, "end": b, "conf": "ok"} for k, (a, b, _c, _t) in enumerate(SPOKEN)]
    write_json(str(jd / "work" / "alignment.json"), al)
    write_json(str(jd / "work" / "alignment.meta.json"), {"parts_sha256": parts_hash(str(jd / "parts"))})
    os.makedirs(jd / "pro_scripts")
    write_json(str(jd / "pro_scripts" / "job.record.json"), {"expected_names": ["Marisol Reyes", "Thomas Grant"]})
    return str(jd / "job.json")


def _codes(jp):
    return [p["code"] for p in read_parts(JobFiles(jp).parts_dir()) if p["code"] not in ("N", "MARK")]


@pytest.mark.parametrize("smart", [False, True])
def test_a_redraft_for_a_shifted_window_keeps_the_named_speakers(job, smart):
    pj = json.load(open(job, encoding="utf-8"))
    pj["body_minutes"] = [13.5 / 60, 30.0 / 60]                      # the person moved the start past the call
    write_json(job, pj)
    res = drafts.make_first_draft(job, "Riley Scopist", overwrite=True, smart_speakers=smart)
    codes = _codes(job)
    assert codes and set(codes) != {"U"}, codes                       # not wiped to UNIDENTIFIED
    assert res["carried"] >= 3
    if not smart:
        assert codes == ["M", "C", "T", "C"]                          # exactly the old labels, line for line
    roster = json.load(open(job, encoding="utf-8"))
    assert roster["labels"].get("M") == "MS. REYES:" or smart          # the roster the reporter built is kept


def test_nothing_is_carried_when_the_alignment_belongs_to_an_older_draft(job):
    jd = os.path.dirname(job)
    write_json(os.path.join(jd, "work", "alignment.meta.json"), {"parts_sha256": "an-older-draft"})
    drafts.make_first_draft(job, "Riley Scopist", overwrite=True)
    assert set(_codes(job)) == {"U"}                                   # never a guess from mismatched times


def test_the_workspace_redraft_runs_the_same_speaker_naming_as_the_automatic_draft():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pro_scripts", "app.py"),
               encoding="utf-8").read()
    assert 'drafts.make_first_draft(p, who, overwrite="--overwrite" in b.args, smart_speakers=True)' in src
