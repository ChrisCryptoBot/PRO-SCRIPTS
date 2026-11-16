from pro_scripts.items import propose_fill, fill_from_decode, _record_proposal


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
