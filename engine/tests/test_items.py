from pro_scripts.items import propose_fill, fill_from_decode, _record_proposal, refine_candidate


def dec(model, gain, text):
    return {"model": model, "gain": gain, "segments": [{"start": 0, "end": 1, "text": text}]}


LINE = "Uh, my boss' name is (inaudible).  He's a finance director."


def test_fill_needs_two_agreeing_decodes():
    ds = [dec("medium.en", "agc", "My boss' name is Aaron Mora Castillo. He's a finance director."),
          dec("medium.en", "x8", "My boss' name is Aaron Mora Castillo. He's a finance director."),
          dec("distil-large-v3", "agc", "My boss name is Aran, Mora Castillo. He's a finance director."),
          dec("distil-large-v3", "x8", "my boss name is aaron mora castillo he's a finance director")]
    p = propose_fill(LINE, 0, ds)
    assert p["fill"] == "Aaron Mora Castillo" and p["agree"] == 3 and p["of"] == 4


def test_no_agreement_no_proposal():
    ds = [dec("a", "agc", "my boss name is Aaron. He's a finance director"),
          dec("a", "x8", "my boss name is Erin. He's a finance director"),
          dec("b", "agc", "my boss name is Karen. He's a finance director"),
          dec("b", "x8", "my boss name is. He's a finance director")]
    p = propose_fill(LINE, 0, ds)
    assert p["fill"] is None and p["agree"] == 1


def test_protected_words_are_never_proposed():
    line = "(inaudible).  Yes, sir."
    ds = [dec("a", "agc", "Uh-huh. Yes, sir."), dec("a", "x8", "Uh-huh. Yes, sir.")]
    assert propose_fill(line, 0, ds, prev_text="Is that right?")["fill"] is None


def test_whole_line_inaudible_uses_neighbouring_lines_as_anchors():
    ds = [dec("a", "agc", "the second week of December. Preferably a morning docket. All right. The motion")] * 2
    p = propose_fill("(inaudible)", 0, ds, prev_text="We would ask for a setting in the second week of December.",
                     next_text="All right.  The motion for continuance is granted.")
    assert p["fill"] == "Preferably a morning docket"


def test_no_anchor_at_all_means_no_guess():
    assert fill_from_decode("anything at all", [], []) == (None, False)


def test_record_proposal_prefers_cause_match_and_following_recess():
    c = [{"kind": "start", "time": 30, "end_time": 35, "score": 1},
         {"kind": "start", "time": 756, "end_time": 760, "score": 6},
         {"kind": "end", "time": 600, "end_time": 602, "score": 1},
         {"kind": "end", "time": 5238, "end_time": 5240, "score": 1}]
    assert _record_proposal(c) == {"op": "record", "start": 756, "end": 5240}


def _seg(t, words):
    W, at = [], t
    for w in words.split():
        W.append([round(at, 2), round(at + 0.3, 2), w])
        at += 0.35
    return {"t": t, "e": round(at, 2), "text": words, "words": W}


def test_case_call_snaps_past_chatter_in_the_same_segment():
    """Standard 1: the record starts at the case call, not at the start of the recognizer segment."""
    seg = _seg(5.8, "Give me one second. Let me find the file. All right. This next matter is number 99017-B,")
    c = refine_candidate({"kind": "start", "time": 5.8, "end_time": seg["e"], "text": seg["text"]}, [seg])
    this = next(w for w in seg["words"] if w[2] == "This")
    prev = seg["words"][seg["words"].index(this) - 1]
    assert c["text_at"].startswith("This next matter")
    assert prev[1] <= c["start_at"] <= this[0]   # after "right." ends, no later than "This" begins


def test_recess_end_stops_before_later_chatter():
    seg = _seg(110.0, "We are in recess. Do you want the next file now?")
    c = refine_candidate({"kind": "end", "time": 110.0, "end_time": seg["e"], "text": seg["text"], "score": 1}, [seg])
    assert c["text_at"] == "We are in recess." and c["end_at"] < seg["e"]
    assert _record_proposal([dict(kind="start", time=5.0, end_time=6.0, score=5, start_at=13.5), c])["end"] == c["end_at"]
