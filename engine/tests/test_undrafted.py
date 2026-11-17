"""'Heard in the first pass, missing from the draft': a quiet remark must raise a review item, not drop silently.
Fictional hearing; timings modelled on a real miss ("Sorry, one moment, Judge.")."""
from pro_scripts import undrafted as u


def W(text, t0, step=0.35):
    """first-pass words for a sentence starting at t0: [(start, end, word)]"""
    out, t = [], t0
    for w in text.split():
        out.append((round(t, 2), round(t + step - 0.05, 2), w))
        t += step
    return out


LINES = [{"id": "part01.txt:3", "code": "C", "text": "When do you expect him back at work?"},
         {"id": "part01.txt:4", "code": "M", "text": "I spoke with him on Friday.  He expects to return the first week of December."},
         {"id": "part01.txt:5", "code": "M", "text": "We would ask for a setting in the second week of December."}]
HEARD = (W("When do you expect him back at work?", 50.0) + W("I spoke with him on Friday.", 56.0)
         + W("He expects to return the first week of December.", 59.0))


def test_a_quiet_remark_heard_but_not_drafted_is_raised_with_an_insert_after_the_line_before_it():
    heard = HEARD + W("Sorry, one moment, Judge.", 73.4) + W("We would ask for a setting in the second week of December.", 80.0)
    runs = u.find_undrafted(heard, LINES, (49.0, 95.0))
    assert len(runs) == 1
    r = runs[0]
    assert r["text"] == "Sorry, one moment, Judge." and r["after"] == "part01.txt:4"
    assert 73.0 <= r["t0"] <= 73.8 and r["t1"] < 76.0


def test_a_fully_drafted_hearing_raises_nothing():
    heard = HEARD + W("We would ask for a setting in the second week of December.", 80.0)
    assert u.find_undrafted(heard, LINES, (49.0, 95.0)) == []


def test_reworded_text_is_not_reported_as_missing():
    lines = [{"id": "p:1", "code": "A", "text": "It was 10:01 a.m. and I went straight to dock four."}]
    heard = W("It was ten zero one am and I went straight to dock four", 10.0)     # numbers drafted as figures
    assert u.find_undrafted(heard, lines, (0.0, 60.0)) == []


def test_filler_loops_short_bits_and_speech_outside_the_record_are_ignored():
    base = HEARD + W("We would ask for a setting in the second week of December.", 80.0)
    assert u.find_undrafted(base + W("Okay yeah right so", 70.0), LINES, (49.0, 95.0)) == []          # only filler
    assert u.find_undrafted(base + W("Thank you. " * 10, 70.0), LINES, (49.0, 95.0)) == []           # recognizer loop
    assert u.find_undrafted(base + W("Uh hold on", 70.0), LINES, (49.0, 95.0)) == []                 # < 4 words
    assert u.find_undrafted(base + W("Is the next one ready right now", 20.0), LINES, (49.0, 95.0)) == []   # before the record


def test_wording_already_in_the_draft_or_next_to_an_inaudible_mark_is_not_raised():
    base = HEARD + W("We would ask for a setting in the second week of December.", 80.0)
    # the same wording appears later in the draft (an in-order match could not place it): reworded, not missing
    lines = LINES + [{"id": "part01.txt:6", "code": "M", "text": "As I said, we would ask for a setting soon."}]
    assert u.find_undrafted(base + W("we would ask for a setting soon", 70.0), lines, (49.0, 95.0)) == []
    # the draft marks the spot (inaudible): the recovery step owns it, so no second item
    inaud = [LINES[0], {"id": "part01.txt:4", "code": "M", "text": "I spoke with him on Friday.  (Inaudible.)"}, LINES[2]]
    heard = HEARD[:12] + W("Sorry, one moment, Judge.", 63.0) + W("We would ask for a setting in the second week of December.", 80.0)
    assert u.find_undrafted(heard, inaud, (49.0, 95.0)) == []


def test_refresh_raises_it_as_a_skipped_speech_item_with_a_proposal(sample_job, monkeypatch):
    import json, os
    from pro_scripts import audit, items
    from pro_scripts.store import JobFiles
    heard = HEARD + W("Sorry, one moment, Judge.", 73.4) + W("We would ask for a setting in the second week of December.", 80.0)
    seg = {"t": heard[0][0], "e": heard[-1][1], "text": " ".join(w[2] for w in heard),
           "words": [[a, b, w] for a, b, w in heard]}
    monkeypatch.setattr(u, "_asr_segments", lambda job, tag="main": [seg])
    files = JobFiles(sample_job)
    pj = files.pipeline_job()
    pj["body_minutes"] = [0.8, 1.6]
    json.dump(pj, open(sample_job, "w"))
    # run_check requires the record start to have been confirmed by a person (G1)
    audit.log(files, pj["job_id"], "record_marked", reviewer="Riley Scopist",
              before=[0, 9999], after=[0.8, 1.6])
    parts = os.path.join(files.parts_dir(), "part01.txt")
    open(parts, "w", encoding="utf-8").write("\n".join(
        ["N:                   P-R-O-C-E-E-D-I-N-G-S:", "N:"] + ["%s: %s" % (l["code"], l["text"]) for l in LINES]) + "\n")
    data = items.refresh(sample_job)
    und = [i for i in data["items"] if i["kind"] == "gap" and i.get("subkind") == "undrafted"]
    assert len(und) == 1 and und[0]["status"] == "pending" and und[0]["id"].startswith("GAP-")
    assert und[0]["found"] == "Sorry, one moment, Judge."
    assert und[0]["proposal"]["op"] == "insert" and und[0]["proposal"]["text"] == "Sorry, one moment, Judge."
    assert items.counts(data)["gaps"] >= 1                              # it counts toward the delivery gate
