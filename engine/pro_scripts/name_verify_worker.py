"""The audio half of the name check (E-7).  Runs with the PIPELINE's Python, where the speech models live.

    <pipeline python> name_verify_worker.py <job.json>

Reads  <job folder>/pro_scripts/names_ranges.json  (the clips the engine chose), re-listens to each clip with the
pipeline's own multi-decode (asr.relisten_detail: two models x two gain settings = four decodes), and writes
<job folder>/pro_scripts/names_out.json.  It imports only the pipeline, never the engine, and changes nothing in the
shared pipeline.  Environment: CRP_PIPELINE_DIR (the pipeline folder; defaults to the current folder) and
CRP_PROGRESS_FILE (progress, as the pipeline's own stages write it).
"""
import json
import os
import sys

sys.path.insert(0, os.environ.get("CRP_PIPELINE_DIR") or os.getcwd())
from asr import relisten_detail          # noqa: E402
from common import audio, load_job, progress   # noqa: E402


def main(job_json):
    ps = os.path.join(os.path.dirname(os.path.abspath(job_json)), "pro_scripts")
    with open(os.path.join(ps, "names_ranges.json"), encoding="utf-8") as f:
        clips = json.load(f)["clips"]
    job = load_job(job_json)
    a = audio(job)
    out = []
    progress("names", 0, len(clips), "clips")
    for i, c in enumerate(clips):
        dec = relisten_detail(a, c["t0"], c["t1"])
        out.append({"i": i, "t0": c["t0"], "t1": c["t1"],
                    "decodes": [{"model": d["model"], "gain": d["gain"],
                                 "text": " ".join(s["text"] for s in d["segments"]).strip()} for d in dec]})
        print("clip %d of %d" % (i + 1, len(clips)), flush=True)
        progress("names", i + 1, len(clips), "clips")
    dst = os.path.join(ps, "names_out.json")
    tmp = dst + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"clips": out}, f, ensure_ascii=False)
    os.replace(tmp, dst)
    print("DONE names ->", dst, flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
