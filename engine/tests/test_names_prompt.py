"""E-2: the expected-names prompt.  An INVENTED cast only: no real person, case or cause number appears here."""
import json
import os

import pytest

from pro_scripts import audit, names_prompt as np_
from pro_scripts.store import JobFiles, read_json, write_json

PAPER = """
NOTICE OF HEARING
Cause No. 77123-Q    in the 361st Judicial District Court
THE STATE OF TEXAS vs. Theron Vask, Defendant
The Honorable Corwin Hale, Presiding Judge
Ilse Quarterman, Assistant District Attorney, for the State
Counsel for Defendant: Odalys Brandt
Witness: Wilhelmina Dray
MR. HOLLOWAY and MS. PENROD will appear by video.
"""


def _paper(sample_job, text=PAPER, name="notice.txt"):
    d = os.path.join(os.path.dirname(sample_job), "attachments")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, name), "w", encoding="utf-8").write(text)


def _names(ranked):
    return [e["name"] for e in ranked]


def _bare(sample_job):
    """The sample job with its own names cleared, so the invented cast is the only input."""
    files = JobFiles(sample_job)
    rec = read_json(files.record, {}) or {}
    rec.update(expected_names=[], judge="", title="", cause="")
    write_json(files.record, rec)
    pj = files.pipeline_job()
    pj["case"] = ""
    write_json(files.job_path, pj)
    return files


# --------------------------------------------------------------------------- reading papers
def test_extract_from_papers_finds_roles_cause_and_court():
    r = np_.extract_from_papers(PAPER)
    by = {n["name"]: n["role"] for n in r["names"]}
    assert by["Corwin Hale"] == "judge"
    assert by["Theron Vask"] == "party"
    assert by["Ilse Quarterman"] == "attorney"
    assert by["Odalys Brandt"] == "attorney"
    assert by["Wilhelmina Dray"] == "witness"
    assert "Holloway" in by and "Penrod" in by               # "MR." and "MS." surnames, allowed as single words
    assert r["cause"] == "77123-Q" and r["court"] == "361st Judicial District Court"
    assert not any(n in by for n in ("State", "Texas", "Defendant", "Notice"))


def test_extract_ignores_empty_and_boilerplate():
    r = np_.extract_from_papers("The Court will hear the Motion on Monday. Notice is given.")
    assert r["names"] == [] and r["cause"] is None


# --------------------------------------------------------------------------- ranking, cut line, prompt
def test_ranking_puts_the_case_before_the_directory_and_hard_spellings_first(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    ranked = np_.rebuild(sample_job, directory=[{"name": "Pim Aldous", "role": "clerk"},
                                                 {"name": "Bexley Tran", "role": "clerk"}])
    names = _names(ranked)
    assert names.index("Corwin Hale") < names.index("Pim Aldous")
    assert names.index("Theron Vask") < names.index("Bexley Tran")
    assert all("reason" in e and e["rank"] == i + 1 for i, e in enumerate(ranked))
    hard = next(e for e in ranked if e["name"] == "Wilhelmina Dray")
    assert "papers" in hard["reason"]


def test_prompt_is_one_string_with_the_most_important_names_last_and_is_saved_on_the_job(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    ranked = np_.rebuild(sample_job)
    pj = files.pipeline_job()
    state = np_.load(files)
    assert pj["asr_prompt"] == state["prompt"]["text"] and pj["asr_prompt"].startswith("Court hearing. ")
    assert pj["asr_prompt"].endswith(".")
    top = ranked[0]["name"]
    assert pj["asr_prompt"].rstrip(".").endswith(top) or ", Number" in pj["asr_prompt"]
    # every live name is in the record's list (for the name check), whether or not it made the prompt
    assert set(read_json(files.record)["expected_names"]) == set(_names(ranked))


def test_cut_line_stops_at_the_budget_and_pinned_names_always_survive(sample_job):
    files = _bare(sample_job)
    cast = ["Quillon Marberry%d" % i for i in range(60)]                 # invented, long, unusual: expensive
    state = np_.load(files)
    np_.merge_candidates(state, [{"name": n, "source": "directory", "role": ""} for n in cast])
    state["entries"][-1]["pinned"] = True                                  # the LAST one would be cut first
    pinned_name = state["entries"][-1]["name"]
    np_._commit(files, state, "Riley Scopist", "test")
    p = np_.payload(sample_job)
    assert p["prompt"]["cut_index"] is not None and p["prompt"]["included"] < 60
    assert p["prompt"]["tokens"] <= np_.TOKEN_LIMIT
    below = [e for e in p["entries"] if e["below_line"]]
    assert below and not any(e["pinned"] for e in below)
    first = p["entries"][0]
    assert first["pinned"] and first["name"] == pinned_name and not first["below_line"]
    assert pinned_name in p["prompt"]["text"]
    assert p["prompt"]["over_budget"] is False and p["warning"] is None


def test_pinned_names_over_the_budget_are_all_kept_and_the_reporter_is_warned(sample_job):
    files = _bare(sample_job)
    state = np_.load(files)
    np_.merge_candidates(state, [{"name": "Quillon Marberry%d" % i, "source": "reporter"} for i in range(70)])
    for e in state["entries"]:
        e["pinned"] = True
    np_._commit(files, state, "Riley Scopist", "test")
    p = np_.payload(sample_job)
    assert p["prompt"]["included"] == 70 and p["prompt"]["over_budget"] is True
    assert "pinned names alone" in p["warning"]


def test_token_estimate_is_conservative():
    assert np_.estimate_tokens("Whitfield") >= 3
    assert np_.estimate_tokens("Court hearing, Brandt.") >= 6


# --------------------------------------------------------------------------- the reporter always wins
def test_reporter_edits_persist_and_beat_automation(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    ranked = np_.rebuild(sample_job)
    ids = {e["name"]: e["id"] for e in ranked}
    # the reporter: drops Holloway, pins Hale, respells Brandt and gives a spoken variant, adds a name, reorders
    items = [
        {"id": ids["Corwin Hale"], "name": "Corwin Hale", "pinned": True},
        {"name": "Zephyrine Okoro", "variants": ["Zefferin O'Core"]},                         # added by hand
        {"id": ids["Odalys Brandt"], "name": "Odalys Brandt-Lee", "variants": ["Odalis Brant"]},
        {"id": ids["Theron Vask"], "name": "Theron Vask"},
    ]
    after = np_.save_edits(sample_job, items, "Riley Scopist")
    assert _names(after) == ["Corwin Hale", "Zephyrine Okoro", "Odalys Brandt-Lee", "Theron Vask"]   # pinned first, then their order
    # a later automatic refresh from the SAME papers changes nothing they decided
    again = np_.rebuild(sample_job, reason="papers uploaded")
    assert _names(again)[:4] == ["Corwin Hale", "Zephyrine Okoro", "Odalys Brandt-Lee", "Theron Vask"]
    assert "Holloway" not in _names(again) and "Wilhelmina Dray" not in _names(again)        # removed stays removed
    state = np_.load(files)
    assert state["confirmed"] is True and state["confirmed_by"] == "Riley Scopist"
    e = next(x for x in again if x["name"] == "Odalys Brandt-Lee")
    assert e["variants"] == ["Odalis Brant"] and e["origin"] == "reporter"
    assert any(x["name"] == "Zephyrine Okoro" and "added by you" in x["reason"] for x in again)


def test_new_automatic_names_are_only_added_at_the_end_after_a_reporter_edit(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    ranked = np_.rebuild(sample_job)
    np_.save_edits(sample_job, [{"id": e["id"], "name": e["name"]} for e in ranked], "Riley Scopist")
    _paper(sample_job, "Witness: Lorcan Fenwick", "second.txt")
    after = np_.rebuild(sample_job)
    assert _names(after)[-1] == "Lorcan Fenwick"


def test_typing_a_removed_name_on_the_job_brings_it_back(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    ranked = np_.rebuild(sample_job)
    keep = [{"id": e["id"], "name": e["name"]} for e in ranked if e["name"] != "Wilhelmina Dray"]
    np_.save_edits(sample_job, keep, "Riley Scopist")
    assert "Wilhelmina Dray" not in _names(np_.rebuild(sample_job))
    assert "Wilhelmina Dray" in _names(np_.set_job_names(sample_job, ["Wilhelmina Dray"], "Riley Scopist"))


def test_a_bare_surname_joins_the_full_name_instead_of_becoming_a_second_entry(sample_job):
    files = _bare(sample_job)
    _paper(sample_job, "Counsel for Defendant: Odalys Brandt\nMR. BRANDT rose.")
    ranked = np_.rebuild(sample_job)
    assert _names(ranked).count("Odalys Brandt") == 1 and "Brandt" not in _names(ranked)
    assert "Brandt" in next(e for e in ranked if e["name"] == "Odalys Brandt")["variants"]


def test_every_change_is_in_the_audit_log_with_the_exact_prompt(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    np_.rebuild(sample_job)
    np_.save_edits(sample_job, [{"name": "Theron Vask", "pinned": True}], "Riley Scopist")
    logged = [e for e in audit.entries(files) if e["action"] == "names_prompt"]
    assert len(logged) >= 2
    last = logged[-1]
    assert last["after"] == files.pipeline_job()["asr_prompt"] and last["reviewer"] == "Riley Scopist"
    assert last["tokens"] <= np_.TOKEN_LIMIT and last["names_sent"] == 1


# --------------------------------------------------------------------------- sources, hook, suggestions
def test_sources_are_case_glossary_and_court_directory(sample_job):
    files = _bare(sample_job)
    case = {"glossary": [{"term": "Vask", "preferred": "Theron Vask"}, {"term": "Ostrava Bridge", "preferred": ""}]}
    dirc = [{"name": "Hollis Wren", "role": "judge", "court": "361st"}, {"name": "Marlo Cade", "court": "999th"},
            {"name": "Everywhere Ames", "always": True}]
    rec = read_json(files.record) or {}
    rec["court"] = "361st Judicial District Court"
    write_json(files.record, rec)
    names = _names(np_.rebuild(sample_job, case=case, directory=dirc))
    assert "Theron Vask" in names and "Ostrava Bridge" in names
    assert "Hollis Wren" in names and "Everywhere Ames" in names and "Marlo Cade" not in names


def test_first_pass_double_spellings_are_suggestions_never_added(sample_job):
    files = _bare(sample_job)
    texts = ["Then Ms. Whitfield asked. And Ms. Whitfeld replied. Thank you, Whitfield.", "Mr. Garrity said no."]
    ranked = np_.rebuild(sample_job)
    p = np_.payload(sample_job, ranked=ranked, texts=texts)
    assert any(set(g["spellings"]) == {"Whitfield", "Whitfeld"} for g in p["suggestions"])
    assert "Whitfield" not in _names(p["entries"]) and "Whitfeld" not in _names(p["entries"])


def test_prompt_off_hook_for_the_gold_set_and_back_again(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    np_.rebuild(sample_job)
    on_text = files.pipeline_job()["asr_prompt"]
    assert on_text
    np_.set_prompt_enabled(sample_job, False)
    assert files.pipeline_job()["asr_prompt"] == ""
    assert np_.payload(sample_job)["prompt"]["prompt_off"] is True
    np_.set_prompt_enabled(sample_job, True)
    assert files.pipeline_job()["asr_prompt"] == on_text                       # the same names, the exact same prompt


def test_a_job_from_before_this_feature_keeps_its_names(sample_job):
    files = JobFiles(sample_job)
    rec = read_json(files.record, {}) or {}
    rec["expected_names"] = ["Kestrel Moon", "Dunmore Pike"]
    write_json(files.record, rec)
    names = _names(np_.rebuild(sample_job))
    assert "Kestrel Moon" in names and "Dunmore Pike" in names
    assert np_.load(files)["job_names"] == ["Kestrel Moon", "Dunmore Pike"]


def test_changed_since_transcription_flag(sample_job):
    files = _bare(sample_job)
    _paper(sample_job)
    ranked = np_.rebuild(sample_job)
    sha = np_.payload(sample_job)["prompt"]["sent_sha256"]
    assert np_.payload(sample_job, last_sent_sha=sha)["changed_since_transcription"] is False
    np_.save_edits(sample_job, [{"name": "Theron Vask"}], "Riley Scopist")
    assert np_.payload(sample_job, last_sent_sha=sha)["changed_since_transcription"] is True
    assert np_.payload(sample_job)["changed_since_transcription"] is False      # never transcribed: nothing to compare
