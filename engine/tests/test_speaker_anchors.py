"""Speaker anchors on an undiarized court-hearing draft: label only what the words make certain (fictional turns)."""
from pro_scripts import smart_draft as sd

CASE = "State v. Avery Stone, Cause No. 99017-B"
NAMES = ["Marisol Reyes", "Thomas Grant", "Avery Stone", "Dale Whitcomb"]


def label(texts, proceeding="court_hearing", roster=None, names=NAMES):
    turns = [{"speaker": "U", "text": t} for t in texts]
    lines, labels, speaker_names, _ = sd.infer_speakers_and_labels(
        turns, expected_names=names, proceeding_type=proceeding, roster_labels=roster or {}, case_title=CASE)
    body = [ln for ln in lines if not ln.startswith(("//", "N:", "MARK:"))]
    return [ln.split(":", 1)[0] for ln in body], labels, speaker_names


def test_case_call_rulings_and_recess_are_the_court():
    codes, _, names = label(["This next matter is Number 99017-B, State of Texas versus Avery Stone.",
                             "The motion for continuance is granted.",
                             "The case is reset to December the eighth.",
                             "We are in recess."])
    assert codes == ["C", "C", "C", "C"] and names["C"] == "Judge"


def test_on_and_off_the_record_is_the_court_in_a_hearing_but_the_reporter_in_a_deposition():
    assert label(["We're back on the record."])[0] == ["C"]
    assert label(["We're on the record."], proceeding="oral_deposition")[0] == ["R"]


def test_a_reporters_self_introduction_is_not_labeled_in_a_court_hearing():
    assert label(["My name is Pat Example, Texas CSR 0000."])[0] == ["U"]


def test_a_turn_that_addresses_the_bench_is_never_the_court():
    codes, _, _ = label(["Your Honor, the State asks that the case be reset to January.",
                         "Judge, we are in recess until when?"])
    assert "C" not in codes


def test_a_self_introduction_names_that_attorney_and_reuses_one_code():
    codes, labels, names = label(["Good morning, Your Honor. Marisol Reyes for the State.",
                                  "Thomas Grant for the defense.",
                                  "Marisol Reyes for the State, again, Judge."])
    assert codes[0] == codes[2] != codes[1] and "U" not in codes and "C" not in codes
    assert labels[codes[0]] == "MS. REYES:" or names[codes[0]] == "Marisol Reyes"


def test_the_courts_handoff_to_one_named_counsel_labels_the_answer():
    codes, labels, _ = label(["Ms. Reyes, what is the State's position?",
                              "Your Honor, the State is opposed.",
                              "Thank you. Mr. Grant?",
                              "Yes, Judge, the defense needs two weeks."])
    assert codes[0] == "C" and codes[2] == "C"
    assert codes[1] not in ("U", "C") and codes[3] not in ("U", "C") and codes[1] != codes[3]   # two attorneys, never merged
    assert labels[codes[1]].startswith("MS.") and labels[codes[3]].startswith("MR.")


def test_two_counsel_addressed_at_once_is_not_a_handoff():
    codes, _, _ = label(["Ms. Reyes and Mr. Grant, can you both hear me?", "Yes, Your Honor."])
    assert codes == ["C", "U"]


def test_addressing_a_witness_or_the_defendant_is_not_the_court():
    # the defendant (from the case title) and anyone called as a witness are not counsel
    codes, _, _ = label(["The State calls Dale Whitcomb.", "Mr. Whitcomb, where do you work?",
                         "Mr. Stone, do you understand the plea?"])
    assert codes[1] == "U" and codes[2] == "U"


def test_questions_after_an_introduction_are_not_given_to_that_attorney_in_court():
    codes, _, _ = label(["Marisol Reyes for the State.", "Did you see the vehicle before the crash?"])
    assert codes[1] == "U"                               # the old "active examiner" guess merged attorneys


def test_the_roster_code_is_reused_for_a_known_attorney():
    codes, labels, _ = label(["Ms. Reyes, go ahead.", "Thank you, Your Honor."], roster={"M": "MS. REYES:"})
    assert codes == ["C", "M"] and labels["M"] == "MS. REYES:"
