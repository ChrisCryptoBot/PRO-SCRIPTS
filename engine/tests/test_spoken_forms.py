"""Handbook rules the rough-draft path must apply: identifiers and clock times in figures, spelled names in groups,
no stacked turns by one speaker.  Fictional data only."""
import re

from pro_scripts import smart_draft as sd


def test_zip_code_read_as_words_becomes_digits():
    assert sd.spoken_identifiers_to_digits("My ZIP code is seventy-five thousand ninety-eight.") == "My ZIP code is 75098."
    assert sd.spoken_identifiers_to_digits("zip seven five zero nine eight") == "zip 75098"
    assert sd.spoken_identifiers_to_digits("The ZIP is seventy-five thousand and ninety eight today") == "The ZIP is 75098 today"
    assert sd.spoken_identifiers_to_digits("zip code nine thousand six hundred twelve") == "zip code 09612"      # padded to 5


def test_csr_or_license_number_read_as_words_becomes_digits_without_padding():
    assert sd.spoken_identifiers_to_digits("CSR number four thousand eight hundred twenty-one") == "CSR number 4821"
    assert sd.spoken_identifiers_to_digits("license number one two three four") == "license number 1234"


def test_ordinary_numbers_in_testimony_are_left_alone():
    s = "I worked there for seventy-five thousand ninety-eight dollars, about three years."
    assert sd.spoken_identifiers_to_digits(s) == s                  # no ZIP/CSR/license context -> never touched
    assert sd.spoken_identifiers_to_digits("zip code unknown") == "zip code unknown"


def test_clock_times_read_as_words_become_figures():
    assert sd.spoken_clock_times("It was ten:zero one am.") == "It was 10:01 a.m."
    assert sd.spoken_clock_times("at nine:forty-five pm and again at 2:30 p.m.") == "at 9:45 p.m. and again at 2:30 p.m."
    assert sd.spoken_clock_times("eleven:zero zero am") == "11:00 a.m."
    assert sd.spoken_clock_times("The ratio was three:one.") == "The ratio was three:one."                   # not a clock time


def test_clean_legal_text_applies_both():
    out = sd.clean_legal_text("I clocked in at ten:zero one am. My zip code is seventy-five thousand ninety-eight.")
    assert "10:01 a.m." in out and "75098" in out and "thousand" not in out


def test_spelled_first_and_last_name_stay_separate():
    turns = [{"speaker": "A", "text": "Please spell your name."},
             {"speaker": "B", "text": "Dana Whitlock. D A N A, W H I T L O C K."}]
    out = sd.resolve_spelled_words(turns)
    assert "D-A-N-A, W-H-I-T-L-O-C-K" in out[1]["text"]          # not D-A-N-A-W-H-I-T-L-O-C-K


def test_one_speaker_is_never_stacked():
    turns = [{"speaker": "A", "text": "How long have you worked there?"},
             {"speaker": "B", "text": "About three years."},
             {"speaker": "B", "text": "Give or take a month."},
             {"speaker": "A", "text": "And before that?"},
             {"speaker": "U", "text": "Okay."}, {"speaker": "U", "text": "Right."}]
    out = sd.merge_stacked_turns(turns)
    assert [t["speaker"] for t in out] == ["A", "B", "A", "U", "U"]            # B merged; unidentified U left alone
    assert out[1]["text"] == "About three years. Give or take a month."


def test_rough_draft_end_to_end_applies_the_handbook_rules():
    raw = """Speaker A:  Please state your full name.
Speaker B:  Dana Whitlock. D A N A, W H I T L O C K.
Speaker A:  Where do you live?
Speaker B:  Wylie, Texas. My ZIP code is seventy-five thousand ninety-eight.
Speaker B:  I moved there three years ago.
Speaker A:  And what time did you clock in?
Speaker B:  It was ten:zero one am.
"""
    turns = sd.parse_raw_transcript(raw)
    lines, labels, names, meta = sd.infer_speakers_and_labels(turns, hearing_date=None)
    text = "\n".join(lines)
    assert "D-A-N-A, W-H-I-T-L-O-C-K" in text and "75098" in text and "10:01 a.m." in text
    assert "thousand" not in text
    zip_line = next(l for l in lines if "75098" in l)
    assert "I moved there three years ago." in zip_line                              # the stacked pair is one turn
    spoken = [l for l in lines if re.match(r"^[A-Za-z0-9]+: ", l) and not l.startswith(("N:", "MARK:"))]
    labels_in_order = [l.split(":")[0] for l in spoken]
    assert all(a != b for a, b in zip(labels_in_order, labels_in_order[1:]))         # no speaker twice in a row
