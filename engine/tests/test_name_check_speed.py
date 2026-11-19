"""E-4 name-check speedups: the quiet-pass early exit and tight windows from the first pass's word times."""
import os
import sys

from pro_scripts import name_verify as nv

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pro_scripts"))
import name_verify_worker as worker  # noqa: E402  (importable without the pipeline: its imports are inside main)


def occ(found, preferred, kind="preferred"):
    return {"found": found, "preferred": preferred, "kind": kind}


# --------------------------------------------------------------------------- early exit
def test_every_name_heard_as_written_by_both_normal_decodes_skips_the_quiet_pass():
    texts = ["Good morning, Marisol Reyes for the State.", "good morning marisol reyes for the state"]
    assert not worker.needs_quiet_pass([occ("Marisol Reyes", "Marisol Reyes")], texts)
    assert not worker.needs_quiet_pass([occ("Reyes", "Marisol Reyes", "surname")], texts)


def test_one_name_heard_by_only_one_decode_keeps_the_quiet_pass_for_the_clip():
    texts = ["Marisol Reyes and Thomas Grant.", "Marisol Reyes and Tom Grand."]
    both = [occ("Marisol Reyes", "Marisol Reyes"), occ("Thomas Grant", "Thomas Grant")]
    assert worker.needs_quiet_pass(both, texts)                    # Grant: 1 of 2 -> listen at 8x too
    assert not worker.needs_quiet_pass(both[:1], texts)


def test_a_spelling_mismatch_always_gets_the_quiet_pass_even_if_heard():
    texts = ["Ms. Reese is here.", "Ms. Reese is here."]
    assert worker.needs_quiet_pass([occ("Reese", "Marisol Reyes", "variant")], texts)
    assert worker.needs_quiet_pass([occ("Marisol Rays", "Marisol Reyes")], ["Marisol Rays"] * 2)


def test_a_clip_with_no_occurrences_is_not_skipped_by_accident():
    assert worker.needs_quiet_pass([], ["anything"] * 2)


def test_skipping_the_quiet_pass_cannot_change_a_verified_outcome():
    texts = ["Marisol Reyes for the State.", "Marisol Reyes for the State."]
    two = nv.judge("Marisol Reyes", "Marisol Reyes", texts)
    four = nv.judge("Marisol Reyes", "Marisol Reyes", texts + ["Marisol Reyes", "Mar sol Ray"])
    assert two["outcome"] == four["outcome"] == "verified"


# --------------------------------------------------------------------------- windows
WORDS = [(100.0, 100.4, "Good"), (100.4, 100.9, "morning,"), (101.0, 101.5, "Marisol"), (101.5, 102.0, "Reyes"),
         (102.1, 102.4, "for"), (102.4, 102.6, "the"), (102.6, 103.2, "State.")]


def test_a_mention_found_in_the_first_pass_gets_a_window_of_2_5_s_each_side():
    assert nv.word_window(WORDS, 99.0, 104.0, "Marisol Reyes", "Marisol Reyes") == (98.5, 104.5)


def test_a_misheard_name_is_found_by_its_closest_word():
    words = WORDS[:3] + [(101.5, 102.0, "Reyez")] + WORDS[4:]
    assert nv.word_window(words, 99.0, 104.0, "Reyes", "Marisol Reyes") == (99.0, 104.5)


def test_no_matching_word_means_no_tight_window():
    assert nv.word_window(WORDS, 99.0, 104.0, "Whitcomb", "Dale Whitcomb") is None
    assert nv.word_window([], 99.0, 104.0, "Reyes", "Marisol Reyes") is None


def _parts_and_alignment(start, end, text):
    parts = [{"id": "part01.txt:5", "code": "M", "text": text, "raw": "M: " + text}]
    return parts, {"part01.txt:5": {"start": start, "end": end}}


def test_occurrences_use_word_times_and_fall_back_to_a_capped_estimate():
    entries = [{"id": "n1", "name": "Marisol Reyes", "variants": []}]
    parts, al = _parts_and_alignment(99.0, 140.0, "Good morning, Marisol Reyes for the State. " + "and more " * 40)
    o_words, _ = nv.find_occurrences(parts, entries, al, [0, 9999], words=WORDS)
    assert o_words[0]["window"] == "words" and (o_words[0]["t0"], o_words[0]["t1"]) == (98.5, 104.5)
    o_est, _ = nv.find_occurrences(parts, entries, al, [0, 9999], words=[])
    assert o_est[0]["window"] == "estimate" and o_est[0]["t1"] - o_est[0]["t0"] == nv.MAX_WINDOW_S <= 8.0
    short, al2 = _parts_and_alignment(99.0, 104.0, "Marisol Reyes for the State.")
    o_line, _ = nv.find_occurrences(short, entries, al2, [0, 9999], words=[])
    assert o_line[0]["window"] == "line" and (o_line[0]["t0"], o_line[0]["t1"]) == (98.0, 105.0)


def test_merged_clips_stay_short():
    occs = [{"t0": 10.0 + 4 * k, "t1": 15.0 + 4 * k} for k in range(10)]   # overlapping windows over ~45 s
    clips = nv.build_clips(occs)
    assert len(clips) > 1 and all(c["t1"] - c["t0"] <= nv.MAX_MERGED_S for c in clips)
    assert nv.MAX_MERGED_S <= 25.0


def test_each_occurrence_keeps_the_pre_e4_window_and_clips_carry_it_capped():
    entries = [{"id": "n1", "name": "Marisol Reyes", "variants": []}]
    parts, al = _parts_and_alignment(99.0, 140.0, "Good morning, Marisol Reyes for the State. " + "and more " * 40)
    o, _ = nv.find_occurrences(parts, entries, al, [0, 9999], words=WORDS)
    assert o[0]["wide"][1] - o[0]["wide"][0] == nv.WIDE_WINDOW_S            # the old 16-second window
    clips = nv.build_clips(o)
    assert clips[0]["wide_t0"] <= clips[0]["t0"] and clips[0]["wide_t1"] >= clips[0]["t1"]
    many = [{"t0": 10.0 + 4 * k, "t1": 15.0 + 4 * k, "wide": [5.0 + 4 * k, 25.0 + 4 * k]} for k in range(30)]
    assert all(c["wide_t1"] - c["wide_t0"] <= nv.WIDE_MERGED_S for c in nv.build_clips(many))
