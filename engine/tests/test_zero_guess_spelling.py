"""Zero-guess rule (owner, 2026-11-19): the draft never swaps a heard word for another word on its own.  A spelling
difference it notices goes to a person as a review item (and as an expected-name suggestion); the text stays as heard.
Fictional data only."""
import json
import os

from pro_scripts import items as items_mod
from pro_scripts import names_prompt
from pro_scripts import smart_draft as sd
from pro_scripts.store import JobFiles, read_json


def _resolve(turns, expected=None):
    cands = []
    out = sd.resolve_spelled_words(turns, expected_names=expected, candidates=cands)
    return " ".join(t["text"] for t in out), cands


def test_a_non_exact_fuzzy_match_is_not_silently_overwritten():
    turns = [{"speaker": "A", "text": "Have you gone by any other name?"},
             {"speaker": "B", "text": "Dana Pemberton. P E M B E R T O N."},
             {"speaker": "B", "text": "My mother is Edith Louise pemberten."}]
    text, cands = _resolve(turns)
    assert "pemberten" in text and "Edith Louise Pemberton" not in text      # the heard word is kept
    assert "P-E-M-B-E-R-T-O-N" in text
    c = next(c for c in cands if c["heard"] == "pemberten")
    assert c["kind"] == "word_vs_spelling" and c["near"] == "Pemberton" and c["spelled"] == "P-E-M-B-E-R-T-O-N"


def test_a_spelling_one_letter_off_the_word_beside_it_keeps_its_heard_letters():
    turns = [{"speaker": "A", "text": "Please spell your last name."},
             {"speaker": "B", "text": "Whitlock. W H I T L A C K."}]
    text, cands = _resolve(turns)
    assert "W-H-I-T-L-A-C-K" in text and "W-H-I-T-L-O-C-K" not in text     # not "corrected" to the word beside it
    assert "Whitlock" in text                                               # nor the word to the spelling
    assert len(cands) == 1                                                  # one difference, one candidate
    assert cands[0]["kind"] == "spelling_vs_word" and cands[0]["near"] == "Whitlock"


def test_an_expected_name_one_letter_off_a_spelling_does_not_replace_it():
    turns = [{"speaker": "B", "text": "It is Okonkwo. O K O N K W A."}]
    text, cands = _resolve(turns, expected=["Ada Okonkwo"])
    assert "O-K-O-N-K-W-A" in text and "O-K-O-N-K-W-O" not in text
    assert any(c["near"] == "Okonkwo" for c in cands)


def test_a_spelling_that_matches_the_word_beside_it_raises_nothing():
    turns = [{"speaker": "B", "text": "Dana Whitlock. D A N A, W H I T L O C K."}]
    text, cands = _resolve(turns)
    assert "D-A-N-A, W-H-I-T-L-O-C-K" in text and cands == []


def test_heard_stutters_are_kept_not_deleted():
    assert sd.clean_legal_text("It's. It's. It. Mr. Lane, can you hear me?").startswith("It's. It's. It. Mr. Lane")
    assert sd.clean_legal_text("It's. It's. It.") == "It's. It's. It."
    assert sd.clean_legal_text("Uh. Um. Okay, go ahead.") == "Uh. Um. Okay, go ahead."


def test_format_only_cleanup_is_kept():
    out = sd.clean_legal_text("Yes, ma', am. Would council please proceed in Tarant County.")
    assert out == "Yes, ma'am. Would counsel please proceed in Tarrant County."


def _job_with_lines(sample_job, lines, cands):
    files = JobFiles(sample_job)
    pdir = files.parts_dir()
    for f in os.listdir(pdir):
        if f.startswith("part"):
            os.remove(os.path.join(pdir, f))
    with open(os.path.join(pdir, "part01.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.makedirs(files.ps, exist_ok=True)
    with open(files.spelling_candidates, "w", encoding="utf-8") as f:
        json.dump({"candidates": cands}, f)
    return files


CANDS = [{"kind": "word_vs_spelling", "heard": "pemberten", "near": "Pemberton", "spelled": "P-E-M-B-E-R-T-O-N",
          "reason": "spelled elsewhere as P-E-M-B-E-R-T-O-N"},
         {"kind": "spelling_vs_word", "heard": "W-H-I-T-L-A-C-K", "near": "Whitlock", "spelled": "W-H-I-T-L-A-C-K",
          "reason": "spelled W-H-I-T-L-A-C-K next to Whitlock (one letter different)"}]


def test_candidates_become_review_items_for_a_person_and_nothing_is_applied(sample_job):
    lines = ["Q:  Spell it, please.", "A:  Whitlock.  W-H-I-T-L-A-C-K.", "A:  My mother is Edith pemberten."]
    files = _job_with_lines(sample_job, lines, CANDS)
    data = items_mod.refresh(sample_job)
    spl = [it for it in data["items"] if it.get("origin") == "spelling"]
    assert len(spl) == 2 and all(it["kind"] == "name" and it["status"] == "pending" for it in spl)
    word = next(it for it in spl if it["evidence"]["found"] == "pemberten")
    assert word["proposal"]["op"] == "edit" and "Edith Pemberton" in word["proposal"]["text"]
    letters = next(it for it in spl if it["evidence"]["found"] == "W-H-I-T-L-A-C-K")
    assert letters["proposal"] is None                                    # either could be right: a person listens
    text = open(os.path.join(files.parts_dir(), "part01.txt"), encoding="utf-8").read()
    assert "pemberten" in text and "W-H-I-T-L-A-C-K" in text              # the transcript is untouched


def test_a_spelling_item_goes_away_once_a_person_fixed_the_line(sample_job):
    lines = ["A:  My mother is Edith pemberten."]
    files = _job_with_lines(sample_job, lines, CANDS[:1])
    items_mod.refresh(sample_job)
    with open(os.path.join(files.parts_dir(), "part01.txt"), "w", encoding="utf-8") as f:
        f.write("A:  My mother is Edith Pemberton.\n")
    data = items_mod.refresh(sample_job)
    spl = [it for it in data["items"] if it.get("origin") == "spelling"]
    assert spl and all(it["status"] == "superseded" for it in spl)


def test_spelled_names_are_offered_as_expected_name_suggestions_never_added(sample_job):
    files = _job_with_lines(sample_job, ["A:  My mother is Edith pemberten."], CANDS)
    texts = ["Dana Pemberton. P E M B E R T O N.", "My mother is Edith pemberten."]
    p = names_prompt.payload(sample_job, texts=texts)
    spelled = [g for g in p["suggestions"] if g.get("source") == "spelled"]
    assert {"spellings": ["Pemberton", "Pemberten"], "counts": [1, 1], "source": "spelled"} in spelled
    assert any(g["spellings"] == ["Whitlack", "Whitlock"] for g in spelled)
    assert "Pemberton" not in [e["name"] for e in p["entries"]]            # nothing is added for the person


def test_the_draft_writes_its_spelling_candidates_with_the_job(sample_job):
    raw = ("Speaker A:  Have you gone by any other names?\n"
           "Speaker B:  Dana Pemberton.  P E M B E R T O N.\n"
           "Speaker B:  My mother is Edith Louise pemberten.\n")
    sd.upgrade_job_transcript(sample_job, "Riley Scopist", raw_text=raw)
    files = JobFiles(sample_job)
    data = read_json(files.spelling_candidates)
    assert any(c["heard"] == "pemberten" for c in data["candidates"])
    text = open(os.path.join(files.parts_dir(), "part01.txt"), encoding="utf-8").read()
    assert "pemberten" in text
    items = items_mod.load(files)["items"]
    assert any(it.get("origin") == "spelling" and it["evidence"]["found"] == "pemberten" for it in items)


def test_deciding_one_line_never_hides_the_same_difference_on_another_line(sample_job):
    """Keys are per line: the reporter fixes the first "pemberten" and accepts its item; the second line's item must
    stay open (a running count would shift it onto the decided key and it would disappear)."""
    lines = ["A:  My mother is Edith pemberten.", "Q:  And your aunt?", "A:  Also a pemberten."]
    files = _job_with_lines(sample_job, lines, CANDS[:1])
    data = items_mod.refresh(sample_job)
    first = next(it for it in data["items"] if it.get("origin") == "spelling" and it["line_id"] == "part01.txt:1")
    items_mod.mark_decided(files, first["id"], "accepted", "Riley Scopist", {"op": "edit"})
    with open(os.path.join(files.parts_dir(), "part01.txt"), "w", encoding="utf-8") as f:
        f.write("A:  My mother is Edith Pemberton.\nQ:  And your aunt?\nA:  Also a pemberten.\n")
    data = items_mod.refresh(sample_job)
    spl = [it for it in data["items"] if it.get("origin") == "spelling"]
    second = [it for it in spl if it["line_id"] == "part01.txt:3"]
    assert len(second) == 1 and second[0]["status"] == "pending"
    assert next(it for it in spl if it["id"] == first["id"])["status"] == "accepted"


def test_a_number_and_a_year_become_a_date_only_when_a_date_of_birth_is_being_given():
    assert sd.clean_legal_text("1031, 1970.", prev_text="What is your date of birth?") == "10/31/1970."
    assert sd.clean_legal_text("I was born 1031, 1970.") == "I was born 10/31/1970."
    assert sd.clean_legal_text("We paid 1215, 2019 was the year.") == "We paid 1215, 2019 was the year."
    assert sd.clean_legal_text("Unit 1031, 1970 Main Street.", prev_text="Where do you live?") == \
        "Unit 1031, 1970 Main Street."
