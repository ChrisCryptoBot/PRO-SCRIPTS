import json
import os

from pro_scripts import frontmatter, indexspec
from pro_scripts.store import JobFiles

FIELDS = {"cause": "00000-A", "volume": 1, "court_number": 188, "county": "Sample", "city": "Sampleton",
          "zip": "75000", "defendant": "First Last", "hearing_title": "Bond Hearing", "hearing_date": "2025-07-10",
          "judge": "Judge Name",
          "state": {"attorneys": [{"name": "Ms. Prosecutor", "sbot": "11111111"}], "title": "Assistant Attorney General",
                    "office": "Office of the Attorney General", "address": "1 Main St", "city_state_zip": "Sampleton, Texas 75000",
                    "phone": "(555) 555-0100"},
          "defense": {"name": "Mr. Defense", "sbot": "", "address": "2 Main St", "suite": "", "city_state_zip": "Sampleton, Texas 75000",
                      "phone": ""},
          "cert": {"date": "2025-07-10", "amount": 126, "paid_by": "Sample County Treasurer's Office"}}


def test_lines_match_the_template_layout():
    out = frontmatter.build_lines(FIELDS)
    f, c = out["front"], out["cert"]
    assert out["problems"] == []
    assert f["1"] == "                  CAUSE NO. 00000-A"
    assert f["2"] == "                      VOLUME 1"
    assert f["6"] == "VS.                        *  188TH JUDICIAL DISTRICT"
    assert f["9"] == "FIRST LAST                 *  SAMPLE COUNTY, TEXAS"
    assert f["17"] == "     On the 10th day of July 2025, the"
    assert f["20"] == "Honorable Judge Name, Presiding, held in the"
    assert f["21"] == "188th Judicial District Court in Sampleton, Sample"
    assert f["31"] == "SBOT: 11111111" and f["38"] == "SBOT: [________]"
    assert c["115"] == "     WITNESS MY OFFICIAL HAND this 10th day of"
    assert c["116"] == "July, 2025.  The transcript in the amount of $ 126.00"
    assert c["123"] == c["140"] == "               188th Judicial District Court"
    assert all(len(v) <= 55 for v in list(f.values()) + list(c.values()))


def test_too_long_values_are_refused_not_squeezed(sample_job):
    bad = dict(FIELDS, judge="Honorable Judge With An Extremely Long Name Indeed")
    r = frontmatter.save(sample_job, bad, None, "Riley Scopist")
    assert r["problems"] and "Judge" in r["problems"][0]["field"]
    assert "20" not in JobFiles(sample_job).pipeline_job()["front"]   # nothing written


def test_reporter_profile_fills_identity_lines():
    p = {"full_name": "Pat Example", "short_name": "Pat E.", "csr": "0000", "expires": "1/31/2030"}
    c = frontmatter.build_lines({}, p)["cert"]
    assert c["101"] == "     I, Pat Example, Certified Shorthand"
    assert c["120"] == c["137"] == "               Pat E., Texas CSR 0000"


def test_save_writes_job_json_and_audit(sample_job):
    r = frontmatter.save(sample_job, FIELDS, None, "Riley Scopist")
    assert r["problems"] == []
    pj = JobFiles(sample_job).pipeline_job()
    assert pj["front"]["9"].startswith("FIRST LAST")
    log = [json.loads(x) for x in open(JobFiles(sample_job).audit, encoding="utf-8")]
    assert log[-1]["action"] == "front_matter_written" and log[-1]["reviewer"] == "Riley Scopist"


def test_index_validation_catches_missing_marks_and_witnesses(sample_job):
    spec = json.load(open(os.path.join(os.path.dirname(sample_job), "index_spec.json")))
    assert indexspec.validate(sample_job, spec)["problems"] == []
    spec["items"].append(["Bond Ruling", "ruling"])
    spec["witnesses"].append({"key": "NOBODY", "first": "No"})
    probs = indexspec.validate(sample_job, spec)["problems"]
    assert any("ruling" in p for p in probs) and any("NOBODY" in p for p in probs)
    assert indexspec.save(sample_job, spec, "Riley Scopist")["problems"]  # refused


def test_index_overflow_is_a_problem_not_a_crash(sample_job):
    spec = {"vol": "1", "date": "x", "items": [], "witnesses": [{"key": "KEVIN", "first": "K", "last": "D"}] * 8}
    v = indexspec.validate(sample_job, spec)
    assert any("25" in p for p in v["problems"])
