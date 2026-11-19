"""The audio half of the name check (E-7).  Runs with the PIPELINE's Python, where the speech models live.

    <pipeline python> name_verify_worker.py <job.json>

Reads  <job folder>/pro_scripts/names_ranges.json  (the clips and the name occurrences in them, chosen by the
engine), re-listens to each clip with the pipeline's own multi-decode (asr.relisten_detail), and writes
<job folder>/pro_scripts/names_out.json.  It imports only the pipeline, never the engine, and changes nothing in the
shared pipeline.  Environment: CRP_PIPELINE_DIR (the pipeline folder; defaults to the current folder) and
CRP_PROGRESS_FILE (progress, as the pipeline's own stages write it).

E-4 early exit: each clip is decoded first at normal gain ("agc") with both models on a tight window.  When every
name in it is heard as written by at least `min_agree` of those decodes (and none is a spelling the reporter expects
differently), that settles it: "verified" needs `min_agree` agreeing decodes, and more could only add to the count.
Otherwise the clip is re-listened exactly as before E-4 (all four decodes, normal and 8x gain, over the earlier wider
window) and only those four are judged, so every doubt and proposal rests on the same evidence as before.
"""
import json
import os
import re
import sys


def _tokens(text):
    return re.findall(r"[a-z0-9']+", (text or "").lower().replace("’", "'"))


def _contains(hay, needle):
    n = len(needle)
    return n > 0 and any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


def needs_quiet_pass(occurrences, texts, min_agree=2):
    """True unless EVERY occurrence in the clip is already verified by `texts` (the normal-gain decodes) and none is
    a spelling mismatch (the draft's form differs from the expected name).  Same rule as the engine's judge()."""
    if not occurrences:
        return True
    toks = [_tokens(t) for t in texts]
    for o in occurrences:
        found, preferred = _tokens(o.get("found")), _tokens(o.get("preferred"))
        if o.get("kind") != "surname" and found != preferred:
            return True                                   # a spelling the reporter expects differently: listen hard
        if o.get("kind") == "surname" and found != preferred[-len(found):]:
            return True
        if sum(1 for d in toks if _contains(d, found)) < min_agree:
            return True                                   # not yet heard as written: the quiet pass may settle it
    return False


def _rows(dec):
    return [{"model": d["model"], "gain": d["gain"], "text": " ".join(s["text"] for s in d["segments"]).strip()}
            for d in dec]


def main(job_json):
    sys.path.insert(0, os.environ.get("CRP_PIPELINE_DIR") or os.getcwd())
    from asr import relisten_detail          # noqa: E402
    from common import audio, load_job, progress   # noqa: E402
    ps = os.path.join(os.path.dirname(os.path.abspath(job_json)), "pro_scripts")
    with open(os.path.join(ps, "names_ranges.json"), encoding="utf-8") as f:
        ranges = json.load(f)
    clips, occs = ranges["clips"], ranges.get("occurrences") or []
    min_agree = int(ranges.get("min_agree") or 2)
    job = load_job(job_json)
    a = audio(job)
    out, skipped_quiet = [], 0
    progress("names", 0, len(clips), "clips")
    for i, c in enumerate(clips):
        first = relisten_detail(a, c["t0"], c["t1"], modes=("agc",))
        here = [o for o in occs if o.get("clip") == i]
        rows = _rows(first)
        if needs_quiet_pass(here, [r["text"] for r in rows], min_agree):
            # not settled: listen exactly as before E-4 (four decodes over the wider window) and judge only those
            w0, w1 = c.get("wide_t0", c["t0"]), c.get("wide_t1", c["t1"])
            rows = _rows(relisten_detail(a, w0, w1))
            quiet = True
        else:
            skipped_quiet += 1
            quiet = False
        out.append({"i": i, "t0": c["t0"], "t1": c["t1"], "quiet_pass": quiet, "decodes": rows})
        print("clip %d of %d%s" % (i + 1, len(clips), "" if quiet else " (verified at normal gain)"), flush=True)
        progress("names", i + 1, len(clips), "clips")
    dst = os.path.join(ps, "names_out.json")
    tmp = dst + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"clips": out, "quiet_pass_skipped": skipped_quiet}, f, ensure_ascii=False)
    os.replace(tmp, dst)
    print("DONE names ->", dst, "| quiet pass skipped on %d of %d clips" % (skipped_quiet, len(clips)), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
