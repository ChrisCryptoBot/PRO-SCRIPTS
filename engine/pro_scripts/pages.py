"""The printed page, exactly as the builder will print it (G-07).

Uses the production builder's own render(), so what the workspace shows cannot drift from the
delivered .docx.  Each printed line carries the source line id ("part01.txt:12") it came from.
"""
import json
import os

from .config import import_builder, load_settings


def template_map(job):
    return json.load(open(job["template"].replace(".docx", ".map.json")))


def load_builder_job(job_path, settings=None):
    bv = import_builder(settings or load_settings())
    return bv, bv.load_job(job_path)


def render_pages(job_path, settings=None):
    """-> {"pages": [{"page": 5, "lines": [{"n": 1, "text": "...", "src": "part01.txt:2" | None}]}],
           "first_body_page", "last_body_page", "total_pages", "src_to_pl": {src: [page, line]}}"""
    bv, job = load_builder_job(job_path, settings)
    tm = template_map(job)
    W, LPP, KEEP = tm["width"], tm["lines_per_page"], tm["keep"]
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
