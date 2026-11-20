"""M-8: the gold-set measures on small hand-made (fictional) examples, each worked out by hand in the comment."""
from pro_scripts import gold


def L(id_, code, text, start=None, end=None):
    return {"id": id_, "code": code, "text": text, "start": start, "end": end}


# --------------------------------------------------------------------------- words and alignment
def test_tokens_drop_punctuation_and_keep_inaudible_and_a_spelling_as_one_word():
    assert gold.tokens("Ms. Reyes, R-E-Y-E-S (inaudible) at nine o'clock, a well-known case.") == [
        "ms", "reyes", "spelled:reyes", gold.INAUD, "at", "nine", "o'clock", "a", "well", "known", "case"]
    assert gold.tokens("(Inaudible.)") == [gold.INAUD]


def test_a_spelling_written_the_wrong_way_is_one_error_not_missing_speech():
    # handbook form W-H-I-T-C-O-M-B; the draft joined it into WHITCOMB -> 1 substitution, no omission
    s = gold.score("M: Officer Dale Whitcomb, W-H-I-T-C-O-M-B.", [L("p:1", "M", "Officer Dale Whitcomb, WHITCOMB.")])
    assert (s["substitutions"], s["deletions"], s["insertions"]) == (1, 0, 0) and s["omissions"] == 0
    s = gold.score("M: Reyes, R-E-Y-E-S.", [L("p:1", "M", "Reyes, R-E-Y-E-S.")])
    assert s["wer"] == 0.0


def test_word_error_rate_counts_substitutions_deletions_insertions_over_reference_words():
    # ref: the motion is granted | hyp: the motion granted today  ->  1 deletion (is) + 1 insertion (today) = 2 / 4
    s = gold.score("C: The motion is granted.", [L("p:1", "C", "The motion granted today.")])
    assert (s["substitutions"], s["deletions"], s["insertions"]) == (0, 1, 1)
    assert s["wer"] == 0.5


def test_alignment_is_exact_inside_a_differing_stretch():
    ops = gold.align(["a", "b", "c", "d"], ["a", "x", "c", "d"])
    assert ops == [("eq", 0, 0), ("sub", 1, 1), ("eq", 2, 2), ("eq", 3, 3)]


def test_structure_lines_are_not_speech():
    s = gold.score("MARK: adjourn\nC: Thank you.", [L("p:1", "C", "Thank you."), L("p:2", "MARK", "adjourn")])
    assert s["wer"] == 0.0 and s["ref_words"] == 2


# --------------------------------------------------------------------------- missed speech and the flags that catch it
REF = """C: Good morning everyone.
M: Sorry one moment Judge let me pull up the calendar.
C: All right we are in recess."""
DRAFT = [L("p:1", "C", "Good morning everyone.", 0, 2), L("p:2", "C", "All right, we are in recess.", 10, 12)]
SMAP = {"C": "C", "M": "M"}


def test_missed_speech_and_a_caught_omission():
    # 19 reference words; the 10-word aside is missing -> missed 10/19; one omission (between 2 s and 10 s),
    # and a gap item at 4-8 s next to line p:1 points at it -> flagged, precision 1/1
    gap = {"id": "GAP-001", "kind": "gap", "line_id": "p:1", "clip": [4, 8]}
    s = gold.score(REF, DRAFT, [gap], smap=SMAP)
    assert s["ref_words"] == 19 and s["missed_words"] == 10 and s["missed_speech"] == round(10 / 19, 4)
    assert (s["omissions"], s["omissions_flagged"], s["undetected_omissions"]) == (1, 1, 0)
    assert s["omission_flag_recall"] == 1.0 and s["flag_precision"] == 1.0
    assert s["omission_list"][0]["text"].startswith("sorry one moment")


def test_an_omission_nobody_flagged_is_undetected_and_a_flag_on_a_good_line_is_noise():
    noise = {"id": "SPK-001", "kind": "speaker", "line_id": "p:2", "clip": [10, 12], "proposal": {"code": "C"}}
    s = gold.score(REF, DRAFT, [noise], smap=SMAP)
    assert s["undetected_omissions"] == 1 and s["omission_flag_recall"] == 0.0
    assert s["flags"] == 1 and s["flags_real"] == 0 and s["flag_precision"] == 0.0


def test_a_sweep_flag_that_only_overlaps_a_misheard_line_is_noise():
    # nothing is missing; line p:2 has a misheard word, and a gap flag happens to overlap it in time
    lines = [L("p:1", "C", "Good morning everyone.", 0, 2), L("p:2", "C", "All right we are in recipes.", 10, 12)]
    gap = {"id": "GAP-001", "kind": "gap", "line_id": "p:1", "clip": [9, 13]}
    ref = "C: Good morning everyone.\nC: All right we are in recess."
    s = gold.score(ref, lines, [gap], smap=SMAP)
    assert s["problems"] == 1 and s["flags_real"] == 0 and s["flag_precision"] == 0.0


def test_a_speaker_flag_on_a_mislabeled_line_is_real():
    lines = [L("p:1", "C", "Good morning, Judge.", 0, 2)]
    spk = {"id": "SPK-001", "kind": "speaker", "line_id": "p:1", "proposal": {"op": "relabel", "code": "M"}}
    s = gold.score("M: Good morning, Judge.", lines, [spk], smap=SMAP)
    assert s["flags_real"] == 1 and s["flag_recall"] == 1.0


def test_short_drops_are_word_errors_not_omissions():
    s = gold.score("C: We are in recess now.", [L("p:1", "C", "We are in recess.")], smap=SMAP)
    assert s["missed_words"] == 1 and s["omissions"] == 0


# --------------------------------------------------------------------------- inaudibles
def test_an_inaudible_over_clear_words_is_a_false_positive_and_a_correct_fill_is_recovered():
    # "(inaudible)" stands for "preferably a morning"; the recovery proposed exactly those words
    item = {"id": "INA-001", "kind": "inaudible", "line_id": "p:1",
            "proposal": {"op": "fill", "fill": "Preferably a morning", "occurrence": 0}}
    s = gold.score("M: Preferably a morning docket.", [L("p:1", "M", "(inaudible) docket.")], [item], smap=SMAP)
    assert s["inaudible_false_positives"] == 1 and s["inaudible_false_negatives"] == 0
    assert s["inaudible_proposed"] == 1 and s["inaudible_recovered"] == 1 and s["inaudible_recovery_rate"] == 1.0


def test_a_wrong_fill_is_not_recovered():
    item = {"id": "INA-001", "kind": "inaudible", "line_id": "p:1",
            "proposal": {"op": "fill", "fill": "Probably the morning", "occurrence": 0}}
    s = gold.score("M: Preferably a morning docket.", [L("p:1", "M", "(inaudible) docket.")], [item], smap=SMAP)
    assert s["inaudible_recovered"] == 0 and s["inaudible_recovery_rate"] == 0.0


def test_a_word_written_where_the_audio_is_truly_inaudible_is_a_false_negative():
    s = gold.score("M: (inaudible) docket.", [L("p:1", "M", "Morning docket.")], smap=SMAP)
    assert s["inaudible_false_negatives"] == 1 and s["ref_inaudibles"] == 1


def test_a_word_written_over_inaudible_audio_passes_only_when_a_person_is_sent_to_it():
    flag = {"id": "INA-001", "kind": "inaudible", "line_id": "p:1"}
    s = gold.score("M: (inaudible) docket.", [L("p:1", "M", "Morning docket.", 1.0, 3.0)], [flag], smap=SMAP)
    assert s["inaudible_written_over"] == 1 and s["inaudible_false_negatives"] == 0     # flagged: a person decides
    other = {"id": "GAP-001", "kind": "gap", "line_id": "p:9", "clip": [40, 45]}
    s = gold.score("M: (inaudible) docket.", [L("p:1", "M", "Morning docket.", 1.0, 3.0)], [other], smap=SMAP)
    assert s["inaudible_false_negatives"] == 1                                         # a flag elsewhere does not count


# --------------------------------------------------------------------------- names and speakers
def test_name_accuracy_before_and_after_the_machines_spelling_proposals():
    lines = [L("p:1", "U", "Marisol Rays for the State.")]
    item = {"id": "NAM-001", "kind": "name", "line_id": "p:1",
            "proposal": {"op": "edit", "preferred": "Reyes", "text": "Marisol Reyes for the State."}}
    s = gold.score_hearing("M: Marisol Reyes for the State.", lines, [item], ["Ms. Marisol Reyes"], SMAP)
    assert s["name_words"] == 2 and s["name_words_correct"] == 1 and s["name_accuracy"] == 0.5
    assert s["name_accuracy_checked"] == 1.0


def test_speaker_map_matches_by_surname_and_never_guesses():
    m = gold.speaker_map({"C": "Judge", "RE": "Marisol Reyes", "X1": "Speaker 1"}, {}, {"C": "Judge", "M": "Reyes"})
    assert m == {"C": "C", "RE": "M", "X1": None}


def test_speaker_accuracy_before_and_after_the_voice_checks_relabels():
    ref = "C: Good morning.\nM: Good morning, Judge, Marisol Reyes for the State."
    lines = [L("p:1", "C", "Good morning."), L("p:2", "U", "Good morning Judge, Marisol Reyes for the State.")]
    item = {"id": "SPK-001", "kind": "speaker", "line_id": "p:2", "proposal": {"op": "relabel", "code": "RE"}}
    s = gold.score_hearing(ref, lines, [item], [], {"C": "C", "RE": "M"})
    assert s["turns_scored"] == 2 and s["turns_correct"] == 1 and s["speaker_accuracy"] == 0.5
    assert s["speaker_accuracy_identified"] == 1.0            # the one turn the machine named, it named right
    assert s["speaker_accuracy_checked"] == 1.0


# --------------------------------------------------------------------------- the whole set and the regression rule
def test_aggregate_sums_counts_then_recomputes_rates():
    a = {"ref_words": 10, "substitutions": 1, "deletions": 0, "insertions": 0, "omissions": 1, "omissions_flagged": 1,
         "flags": 2, "flags_real": 1, "real_time_factor": 2.0}
    b = {"ref_words": 30, "substitutions": 2, "deletions": 1, "insertions": 0, "omissions": 1, "omissions_flagged": 0,
         "undetected_omissions": 1, "flags": 2, "flags_real": 2, "real_time_factor": 4.0}
    t = gold.aggregate([a, b])
    assert t["wer"] == round(4 / 40, 4) and t["flag_precision"] == 0.75 and t["omission_flag_recall"] == 0.5
    assert t["undetected_omissions"] == 1 and t["real_time_factor"] == 3.0 and t["hearings"] == 2


def test_a_worse_gated_measure_is_a_regression_and_a_better_one_is_not():
    before = {"wer": 0.10, "flag_precision": 0.6, "undetected_omissions": 0, "name_accuracy_checked": None}
    after = {"wer": 0.12, "flag_precision": 0.7, "undetected_omissions": 0, "name_accuracy_checked": 1.0}
    r = gold.regressions(before, after)
    assert [x["metric"] for x in r] == ["wer"]
    assert gold.regressions(after, after) == []
    assert [x["metric"] for x in gold.regressions({"undetected_omissions": 0}, {"undetected_omissions": 1})] == [
        "undetected_omissions"]


def test_a_speaker_relabel_on_the_line_does_not_excuse_a_word_written_over_inaudible_audio():
    spk = {"id": "SPK-001", "kind": "speaker", "line_id": "p:1", "proposal": {"code": "M"}}
    s = gold.score("M: (inaudible) docket.", [L("p:1", "M", "Morning docket.", 1.0, 3.0)], [spk], smap=SMAP)
    assert s["inaudible_false_negatives"] == 1
