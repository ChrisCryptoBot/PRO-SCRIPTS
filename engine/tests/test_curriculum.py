"""The course glossary module, on made-up data in a temporary folder.

The real compiled glossary and the course it came from stay on the owner's PC (git-ignored), so these tests never
read it: they point the module at a scratch file and folder.  The terms below are general legal and medical
vocabulary, not copied from any course list.
"""
import json

import pytest

from pro_scripts import curriculum


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(curriculum, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(curriculum, "GLOSSARY_PATH", str(data_dir / "curriculum_glossary.json"))
    src = tmp_path / "lists"
    src.mkdir()
    (src / "Legal_Terms_List.txt").write_text(
        "1. remand / to send a case back to a lower court\n"
        "2. stare decisis / to stand by things decided\n"
        "3. sui generis / of its own kind\n", encoding="utf-8")
    (src / "Symptoms_List.txt").write_text("vertigo: a sensation of spinning\n", encoding="utf-8")
    (src / "Prefixes_List.md").write_text("# heading\nhyper- - above normal\n", encoding="utf-8")
    (src / "notes.docx").write_text("ignored", encoding="utf-8")
    return tmp_path, src


def test_without_a_local_glossary_it_is_empty_and_names_no_course(scratch):
    data = curriculum.load_curriculum()
    assert data["entries"] == [] and data["institution"] == "" and data["program"] == ""


def test_sync_reads_the_lists_and_sorts_them_by_kind(scratch):
    pytest.importorskip("pypdf")
    _, src = scratch
    res = curriculum.sync_from_folder(str(src))
    assert res["ok"] is True and res["total_entries"] == 5
    assert sorted(res["files_scanned"]) == ["Legal_Terms_List.txt", "Prefixes_List.md", "Symptoms_List.txt"]
    legal = {e["term"] for e in curriculum.get_terms_by_category("legal")}
    assert legal == {"remand", "stare decisis", "sui generis"}
    assert [e["term"] for e in curriculum.get_terms_by_category("symptom")] == ["vertigo"]
    assert [e["term"] for e in curriculum.get_terms_by_category("medical_affix")] == ["hyper-"]


def test_sync_keeps_the_course_name_the_local_file_already_has(scratch):
    pytest.importorskip("pypdf")
    tmp, src = scratch
    (tmp / "data").mkdir()
    (tmp / "data" / "curriculum_glossary.json").write_text(json.dumps(
        {"version": 1, "institution": "Sample School", "program": "Sample Program", "entries": []}), encoding="utf-8")
    curriculum.sync_from_folder(str(src))
    data = curriculum.load_curriculum()
    assert data["institution"] == "Sample School" and data["program"] == "Sample Program"
    assert data["entries"][0]["source"] == "Sample School - Sample Program"


def test_terms_are_found_in_case_text(scratch):
    pytest.importorskip("pypdf")
    _, src = scratch
    curriculum.sync_from_folder(str(src))
    found = {m["term"] for m in curriculum.find_matching_terms(
        "The attorney asked the court to remand, citing stare decisis; the patient reported vertigo.")}
    assert found == {"remand", "stare decisis", "vertigo"}


def test_a_missing_folder_is_a_plain_error(scratch):
    pytest.importorskip("pypdf")
    tmp, _ = scratch
    res = curriculum.sync_from_folder(str(tmp / "nope"))
    assert res["ok"] is False and "not found" in res["error"]
