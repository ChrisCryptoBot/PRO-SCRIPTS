"""Pipeline regression check against the reference job, without touching it.

    <pipeline venv python> tools/verify_reference.py [--no-pdf]

Reads the reference job path and expected results from local.settings.json (untracked).
Copies job.json + index_spec.json into %USERPROFILE%\\.court-pipeline\\verify\\ref\\, redirects
out_docx / work_dir / review_dir there, reads the real part files in place, runs
finish_volume.finish(), and compares.  Prints only counts and hashes, never transcript text.
Nothing is written to the job folder or to the delivery folder named in job.json.
Exit code 0 = matches expectations.
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys

APP = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(APP, "engine"))
from pro_scripts.config import load_settings  # noqa: E402

S = load_settings()
if not S.reference_job or not os.path.exists(S.reference_job):
    sys.exit("no reference_job in local.settings.json")
sys.path.insert(0, S.builder_dir)
import docx  # noqa: E402
from finish_volume import finish  # noqa: E402

OUT = os.path.join(os.path.expanduser("~"), ".court-pipeline", "verify", "ref")


def text_hash(p):
    t = "\n".join(x.text for x in docx.Document(p).paragraphs)
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def main():
    os.makedirs(OUT, exist_ok=True)
    ref_dir = os.path.dirname(S.reference_job)
    job = json.load(open(S.reference_job, encoding="utf-8-sig"))
    delivered = job["out_docx"]
    job.update(out_docx=os.path.join(OUT, "reference_build.docx"), parts_dir=os.path.join(ref_dir, "parts"),
               work_dir=os.path.join(OUT, "work"), review_dir=os.path.join(OUT, "review"))
    json.dump(job, open(os.path.join(OUT, "job.json"), "w", encoding="utf-8"), indent=1)
    shutil.copy(os.path.join(ref_dir, "index_spec.json"), OUT)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        probs = finish(os.path.join(OUT, "job.json"), pdf="--no-pdf" not in sys.argv)
    info = json.load(open(os.path.join(OUT, "work", "buildinfo.json")))
    pdf = [ln for ln in buf.getvalue().splitlines() if ln.startswith("PDF:")]
    h = text_hash(job["out_docx"])
    exp = S.reference_expect
    res = {"pages": info["total_pages"], "check_problems": len(probs), "text_sha256": h,
           "matches_delivered_docx": os.path.exists(delivered) and h == text_hash(delivered),
           "pdf_pages_ok": ("MISMATCH" not in pdf[0]) if pdf else None}
    ok = (res["pages"] == exp.get("pages") and res["check_problems"] == exp.get("check_problems")
          and h == exp.get("text_sha256") and res["pdf_pages_ok"] is not False)
    res["PASS"] = bool(ok)
    print(json.dumps(res, indent=1))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
