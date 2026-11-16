"""Index builder write-back (G-22): validate and save index_spec.json, preview the index pages.

make_index.py (the production tool) writes pages 3 and 4 from index_spec.json + buildinfo.json and
stops with an assertion if the chronological index does not fit one page.  This module checks that
before anything is written, and against the part files (witness keys, MARK names) so the index can
never point at something that is not in the transcript.
"""
import os

from . import audit
from .parts import read_parts
from .store import JobFiles, read_json, write_json


def anchors(parts_dir):
    wit, marks, heads = set(), set(), []
    for p in read_parts(parts_dir):
        if p["code"] in ("S", "WIT"):
            wit.add(p["text"].strip())
        elif p["code"] == "SW":
            wit.update(x.strip() for x in p["text"].split(","))
        elif p["code"] == "MARK":
            marks.add(p["text"].strip())
        elif p["code"] == "X":
            heads.append(p["text"].strip())
    return {"witnesses": sorted(wit), "marks": sorted(marks), "headings": heads}


def chrono_lines(spec, info=None):
    """How many lines make_index will write on page 3 (it must be <= 25)."""
    info = info or {"idx": {}}
    n = 4 + len(spec.get("items_before", []))
    for w in spec.get("witnesses", []):
        n += (1 if "sworn" in info.get("idx", {}).get(w["key"], {}) else 0) + 2 + (1 if w.get("last") else 0)
    return n + 1 + len(spec.get("items", [])) + 2


def validate(job_path, spec):
    files = JobFiles(job_path)
    a = anchors(files.parts_dir())
    info = read_json(os.path.join(files.work_dir(), "buildinfo.json")) or {"idx": {}}
    probs = []
    if not spec.get("vol"):
        probs.append("volume is required")
    if not spec.get("date"):
        probs.append("date line is required")
    for w in spec.get("witnesses", []):
        if w.get("key") not in a["witnesses"]:
            probs.append("witness key %r is not sworn or named (S:/SW:/WIT:) in the transcript" % w.get("key"))
        if not w.get("first"):
            probs.append("witness %r needs a first name" % w.get("key"))
    for label, key in spec.get("items_before", []) + spec.get("items", []):
        if key not in a["marks"]:
            probs.append("index item %r points at mark %r, which is not in the transcript (add MARK: %s)" % (label, key, key))
    for side in ("state", "def"):
        for r in spec.get(side, []):
            if "mark" in r and r["mark"] not in a["marks"]:
                probs.append("exhibit %r points at missing mark %r" % (r.get("desc"), r["mark"]))
            if "mark" not in r and not r.get("nums"):
                probs.append("exhibit %r needs its exhibit number(s)" % r.get("desc"))
            if len(r.get("desc", "")) > 32:
                probs.append("exhibit description %r will be cut to 32 characters" % r.get("desc"))
    n = chrono_lines(spec, info)
    if n > 25:
        probs.append("the chronological index needs %d lines but a page has 25" % n)
    if len(spec.get("state", [])) + len(spec.get("def", [])) + 5 > 25:
        probs.append("the exhibit index does not fit one page")
    return {"problems": probs, "anchors": a, "chrono_lines": n}


def save(job_path, spec, who):
    v = validate(job_path, spec)
    if v["problems"]:
        return v
    files = JobFiles(job_path)
    path = os.path.join(files.dir, "index_spec.json")
    before = read_json(path)
    write_json(path, spec)
    audit.log(files, files.pipeline_job()["job_id"], "index_written", reviewer=who, before=before, after=spec)
    return v
