"""The printed page, exactly as the builder will print it (G-07).

Uses the production builder's own render(), so what the workspace shows cannot drift from the
delivered .docx.  Each printed line carries the source line id ("part01.txt:12") it came from.
"""
import glob
import json
import os

from .config import import_builder, load_settings
from .rules_engine import build_front_and_ending_pages, render_body_lines
from .store import JobFiles, read_json


def template_map(job):
    return json.load(open(job["template"].replace(".docx", ".map.json")))


def load_builder_job(job_path, settings=None):
    bv = import_builder(settings or load_settings())
    return bv, bv.load_job(job_path)


class TranscriptError(ValueError):
    """The builder refused the part files (it signals that with SystemExit, which must never escape into the engine)."""


def render_pages(job_path, settings=None):
    """The builder's own refusal (an unknown speaker code, a bad mark) becomes a TranscriptError with its message.  A
    SystemExit escaping into a request or the stage worker thread would end it instead of reporting the problem."""
    try:
        return _render_pages(job_path, settings)
    except SystemExit as e:
        raise TranscriptError(str(e.code if e.code is not None else e)) from None


def _render_pages(job_path, settings=None):
    """-> {"pages": [{"page": 5, "lines": [{"n": 1, "text": "...", "src": "part01.txt:2" | None}]}],
           "first_body_page", "last_body_page", "total_pages", "src_to_pl": {src: [page, line]}}"""
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {})
    if pj.get("jurisdiction") or pj.get("proceeding_type") or rec.get("jurisdiction") or rec.get("proceeding_type"):
        rendered = render_body_lines(job_path)
        jr = rendered["jurisdiction"]
        pr = rendered["proceeding_type"]
        W = int(jr["width"])
        LPP = int(jr["lines_per_page"])
        fm = read_json(files.p("front_matter.json"), {"fields": {}, "profile": None})
        wrapper = build_front_and_ending_pages(
            fm.get("fields") or {},
            fm.get("profile") or pj.get("reporter"),
            jr["id"],
            pr["id"],
        )
        front_count = len(wrapper["front_pages"])
        end_count = len(wrapper["ending_pages"])
        first_body = front_count + 1
        out = rendered["lines"]
        if not out:
            return {
                "pages": [],
                "first_body_page": first_body,
                "last_body_page": front_count,
                "total_pages": 0,
                "src_to_pl": {},
                "width": W,
                "lines_per_page": LPP,
                "jurisdiction": jr,
                "proceeding_type": pr,
                "margin_timestamps": rendered["margin_timestamps"],
                "empty_transcript": True,
            }
        owner = list(rendered["owner"])
        rem = (-len(out)) % LPP
        padded = list(out) + [""] * rem
        owner += [None] * rem
        pages = []
        for i, text in enumerate(padded):
            pg = first_body + (i // LPP)
            ln = (i % LPP) + 1
            if ln == 1:
                pages.append({"page": pg, "lines": []})
            pages[-1]["lines"].append({"n": ln, "text": text, "src": owner[i]})
        src_to_pl = {
            src: [first_body + (idx // LPP), (idx % LPP) + 1]
            for src, idx in rendered["srcmap"].items()
        }
        last_body = pages[-1]["page"] if pages else front_count
        return {
            "pages": pages,
            "first_body_page": first_body,
            "last_body_page": last_body,
            "total_pages": last_body + end_count,
            "src_to_pl": src_to_pl,
            "width": W,
            "lines_per_page": LPP,
            "jurisdiction": jr,
            "proceeding_type": pr,
            "margin_timestamps": rendered["margin_timestamps"],
        }

    bv, job = load_builder_job(job_path, settings)
    tm = template_map(job)
    W, LPP, KEEP = tm["width"], tm["lines_per_page"], tm["keep"]
    if not glob.glob(os.path.join(job["parts_dir"], "part*.txt")):
        return {
            "pages": [],
            "first_body_page": KEEP // LPP + 1,
            "last_body_page": KEEP // LPP,
            "total_pages": 0,
            "src_to_pl": {},
            "width": W,
            "lines_per_page": LPP,
            "empty_transcript": True,
        }
    out, marks, srcmap = bv.render(job, W)
    # every output line belongs to the most recent source line that started at or before it
    starts = sorted((i, src) for src, i in srcmap.items())
    owner = [None] * len(out)
    for k, (i, src) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(out)
        for j in range(i, end):
            owner[j] = src
    padded = list(out) + [""] * ((-(KEEP + len(out))) % LPP)
    owner += [None] * (len(padded) - len(owner))
    pages = []
    for i, text in enumerate(padded):
        pg, ln = (KEEP + i) // LPP + 1, (KEEP + i) % LPP + 1
        if ln == 1:
            pages.append({"page": pg, "lines": []})
        pages[-1]["lines"].append({"n": ln, "text": text, "src": owner[i]})
    src_to_pl = {src: [(KEEP + i) // LPP + 1, (KEEP + i) % LPP + 1] for src, i in srcmap.items()}
    last_body = pages[-1]["page"] if pages else KEEP // LPP
    return {"pages": pages, "first_body_page": KEEP // LPP + 1, "last_body_page": last_body,
            "total_pages": last_body + 2, "src_to_pl": src_to_pl, "width": W, "lines_per_page": LPP}


def page_text(rendered, page):
    for p in rendered["pages"]:
        if p["page"] == page:
            return [ln["text"] for ln in p["lines"]]
    raise KeyError(page)


def parse_sample_pages(path):
    """Read design_reference/sample_ufm_page.txt ('NN|text' rows under '=== page N ===')."""
    import re
    pages, cur = {}, None
    for raw in open(path, encoding="utf-8").read().split("\n"):
        m = re.match(r"=+ page (\d+) =+", raw)
        if m:
            cur = int(m.group(1))
            pages[cur] = []
            continue
        m = re.match(r"^\s*(\d+)\|(.*)$", raw)
        if m and cur:
            pages[cur].append(m.group(2).rstrip("\r"))
    return pages


def job_paths(job_path):
    jd = os.path.dirname(os.path.abspath(job_path))
    return {"dir": jd, "parts": os.path.join(jd, "parts"), "work": os.path.join(jd, "work"),
            "review": os.path.join(jd, "review")}
