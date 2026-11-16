"""Item refresh must survive line ids shifting after the pipeline wrote its report."""
import json
import os

from pro_scripts import items as items_mod
from pro_scripts.apply import apply_decision
from pro_scripts.parts import read_parts
from pro_scripts.store import JobFiles


def _dec(text):
    return {"model": "m", "gain": "agc", "segments": [{"start": 0, "end": 1, "text": text}], "text": text}


def test_inaudible_item_follows_its_line_after_an_insert(sample_job):
    files = JobFiles(sample_job)
    os.makedirs(files.review_dir(), exist_ok=True)
    line = next(p for p in read_parts(files.parts_dir()) if p["id"] == "part02.txt:1")
    rec = {"clips": [{"n": 1, "t0": 10, "t1": 20, "refs": [{"line_id": "part02.txt:1", "text": line["text"], "occurrence": 0}],
                      "decodes": [_dec("my boss' name is Aaron Mora. He's a finance director")] * 3}]}
    json.dump(rec, open(os.path.join(files.review_dir(), "recover_out.json"), "w"))
    d = items_mod.refresh(sample_job)
    ina = [i for i in d["items"] if i["kind"] == "inaudible"][0]
    assert ina["proposal"]["fill"] == "Aaron Mora"
    # a line lands above it (e.g. an editor outside the app): the report still says part02.txt:1
    p2 = os.path.join(files.parts_dir(), "part02.txt")
    body = open(p2, encoding="utf-8").read()
    open(p2, "w", encoding="utf-8", newline="\n").write("Q: Who is your boss?\n" + body)
    assert next(p for p in read_parts(files.parts_dir()) if p["id"] == "part02.txt:2")["text"] == line["text"]
    d = items_mod.refresh(sample_job)
    ina = [i for i in d["items"] if i["kind"] == "inaudible"]
    assert len(ina) == 1 and ina[0]["status"] == "pending" and ina[0]["id"] == "INA-001"
    assert ina[0]["line_id"] == "part02.txt:2" and ina[0]["proposal"]["fill"] == "Aaron Mora"
    # and deciding it edits the right line
    from pro_scripts.jobs import decide
    decide(sample_job, "INA-001", "accept", "Riley Scopist")
    assert next(p for p in read_parts(files.parts_dir()) if p["id"] == "part02.txt:2")["text"].startswith(
        "Uh, my boss' name is Aaron Mora.")
