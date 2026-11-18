"""End-to-end check of the engine on the fictional synthetic hearing, through the HTTP API.

    1. <any python> tools/make_synthetic_hearing.py <jobs_root>      (fresh job)
    2. start the engine:  <app venv python> -m pro_scripts.app        (from engine/)
    3. <app venv python> tools/e2e_synthetic.py <path to the synthetic job.json>

Walks the whole PROCESS.md path the way a person would in the UI: import, transcribe, confirm the
record, sweep, align, recover, speaker check, decide every review item, fill the front matter,
build, check the delivery gate, deliver.  Prints what happened at each step; exits 1 on failure.
"""
import json
import sys
import time

import httpx

import os
API = os.environ.get("PRO_SCRIPTS_API", "http://127.0.0.1:8770/api")      # point this at an ISOLATED engine, never your own
WHO = "E2E Tester"
c = httpx.Client(timeout=60)


def call(method, path, **kw):
    r = c.request(method, API + path, **kw)
    if r.status_code >= 400:
        raise SystemExit("%s %s -> %d %s" % (method, path, r.status_code, r.text[:400]))
    return r.json()


def wait_stage(job, stage, timeout=1800):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = {s["stage"]: s for s in call("GET", "/jobs/%s/stages" % job)["stages"]}
        s = st[stage]
        q = [x for x in call("GET", "/jobs/%s/stages" % job)["runs"] if x.get("status") in ("queued", "running")]
        if s.get("status") in ("done", "failed", "cancelled", "interrupted") and not q:
            if s["status"] != "done":
                raise SystemExit("%s %s: %s" % (stage, s["status"], s.get("error_tail")))
            return s
        time.sleep(2)
    raise SystemExit("timeout waiting for " + stage)


def run(job, stage, args=()):
    call("POST", "/jobs/%s/stages/%s" % (job, stage), json={"who": WHO, "args": list(args)})
    s = wait_stage(job, stage)
    print("  %-11s done in %ss" % (stage, s.get("duration_s")))


def wait_chain(job, timeout=3600):
    """E-3: let the unattended chain work; return its state once it stops for a person.  A halt fails the run."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = call("GET", "/jobs/%s/chain" % job)
        q = [x for x in call("GET", "/jobs/%s/stages" % job)["runs"] if x.get("status") in ("queued", "running")]
        if st["state"] == "halted":
            raise SystemExit("chain halted: %s" % st["message"])
        if st["state"] not in ("running", "idle") and not q:
            return st
        time.sleep(3)
    raise SystemExit("timeout waiting for the chain")


def main(job_json):
    h = call("GET", "/health")
    print("engine", h["engine"], "| pipeline ok:", h["pipeline_python_ok"] and h["crp_ok"])
    job = call("POST", "/jobs/import", json={"who": WHO, "job_path": job_json,
                                             "record": {"title": "Stone - Motion to Continue", "client": "Sample Reporter"}})["job_id"]
    print("imported", job)
    # E-3 / E-7: this run lets the chain do the work, and gives it the case's expected names (fictional)
    call("PATCH", "/jobs/%s" % job, json={"who": WHO, "patch": {"auto_pipeline": True}})
    call("PUT", "/jobs/%s/expected-names" % job, json={"who": WHO, "items": [
        {"name": "Marisol Reyes", "pinned": True}, {"name": "Thomas Grant"}, {"name": "Avery Stone"},
        {"name": "Hollis"}]})

    run(job, "transcribe")                       # the chain finds the record and aligns by itself after this
    st = wait_chain(job)
    print("chain stopped for a person:", st["state"], "-", st["message"])
    items = call("GET", "/jobs/%s/items" % job)
    rec = [i for i in items["items"] if i["kind"] == "record"][0]
    print("record proposal:", rec["proposal"], "| needs input:", items["counts"]["record"])
    call("POST", "/jobs/%s/items/%s/decide" % (job, rec["id"]), json={"who": WHO, "action": "accept"})
    print("record confirmed ->", call("GET", "/jobs/%s" % job)["body_minutes"])

    st = wait_chain(job)                          # sweep, recovery, speaker check, name check at the audio
    print("chain stopped for a person:", st["state"], "-", st["message"])
    for x in call("GET", "/jobs/%s/stages" % job)["stages"]:
        if x.get("status") == "done":
            print("  %-11s done in %ss (by %s)" % (x["stage"], x.get("duration_s"), x.get("run_by")))
    nv = call("GET", "/jobs/%s/expected-names" % job).get("audio_check") or {}
    print("name check at the audio:", {k: nv.get(k) for k in ("occurrences", "verified", "proposed", "doubted", "unconfirmed")})
    items = call("GET", "/jobs/%s/items" % job)
    print("open items:", items["counts"])
    for it in items["items"]:
        if it["status"] != "pending":
            continue
        ev = it.get("evidence") or {}
        desc = {"inaudible": lambda: "agree %s/%s -> %r" % (ev["agreement"]["agree"], ev["agreement"]["of"], ev["agreement"]["fill"]),
                "gap": lambda: "found %r" % it.get("found"),
                "speaker": lambda: "%s %s -> %s %s" % (it["subkind"], it["current"], it["suggested"], ev.get("scores"))}
        print("  %s %-8s %-6s %s" % (it["id"], it["kind"], it.get("page_line"), desc.get(it["kind"], lambda: "")()))

    # decide everything the way a scopist would on this fictional job
    for it in call("GET", "/jobs/%s/items" % job)["items"]:
        if it["status"] != "pending":
            continue
        if it["kind"] == "inaudible" and it["proposal"]:
            act = {"action": "accept"}
        elif it["kind"] == "speaker" and it["subkind"] == "NAME":
            act = {"action": "accept"}
        elif it["kind"] == "speaker":
            act = {"action": "reject", "note": "listened: label is right"}
        elif it["kind"] == "gap" and it.get("proposal"):
            act = {"action": "edit", "edit": {"code": "M", "text": "Sorry, one moment, Judge.  Let me pull up the calendar."}}
        else:
            act = {"action": "keep", "note": "listened: nothing to add"}
        r = call("POST", "/jobs/%s/items/%s/decide" % (job, it["id"]), json=dict(act, who=WHO))
        print("  decided %s: %s (applied=%s)" % (it["id"], act["action"], r["applied"]))
        wait_stage(job, "align")   # each applied change re-aligns in the background

    # consecutive turns by the same speaker are stacked labels; merge them as an editor would
    merged = True
    while merged:
        merged = False
        lines = call("GET", "/jobs/%s/lines" % job)["lines"]
        for a, b in zip(lines, lines[1:]):
            if a["code"] == b["code"] and a["code"] not in ("Q", "A", "MARK", "U") and b["line"] == a["line"] + 1 \
                    and a["file"] == b["file"]:
                call("POST", "/jobs/%s/lines/edit" % job, json={"who": WHO, "op": "merge", "line_id": a["id"],
                                                                "expect": a["raw"], "next_id": b["id"], "next_expect": b["raw"]})
                print("  merged stacked turns", a["id"], b["id"])
                wait_stage(job, "align")
                merged = True
                break

    fm = {"cause": "99017-B", "volume": 1, "court_number": 999, "county": "Sample", "city": "Sampleton", "zip": "75000",
          "defendant": "Avery Stone", "hearing_title": "Motion for Continuance", "hearing_date": "2026-01-05",
          "judge": "Judge Hollis", "state": {"attorneys": [{"name": "Ms. Marisol Reyes", "sbot": "00000000"}],
                                             "title": "Assistant District Attorney", "office": "Sample County DA",
                                             "address": "1 Courthouse Sq", "city_state_zip": "Sampleton, Texas 75000",
                                             "phone": "(555) 555-0100"},
          "defense": {"name": "Mr. Thomas Grant", "sbot": "11111111", "address": "2 Main St", "suite": "Suite 1",
                      "city_state_zip": "Sampleton, Texas 75000", "phone": "(555) 555-0101"},
          "cert": {"date": "2026-01-06", "amount": 16, "paid_by": "Sample County"}}
    call("PUT", "/jobs/%s/front-matter" % job, json={"who": WHO, "fields": fm,
                                                     "profile": {"full_name": "Pat Example", "csr": "0000", "expires": "1/31/2030"}})
    print("front matter written")

    # the delivery gate also wants the name check to have run against the case's expected names
    sc = call("POST", "/jobs/%s/assist/glossary-scan" % job, json={"who": WHO, "extra_terms": [
        "Reyes", "Grant", "Hollis", "Stone"]})
    print("name check:", sc)
    # the person's edits made some checks out of date; bring them up to date (one click in the app)
    r = call("POST", "/jobs/%s/chain/refresh" % job, json={"who": WHO})
    print("brought up to date:", r["queued"])
    st = wait_chain(job)
    print("chain:", st["state"], "-", st["message"])
    for it in call("GET", "/jobs/%s/items" % job)["items"]:
        if it["kind"] == "name" and it["status"] == "pending":
            call("POST", "/jobs/%s/items/%s/decide" % (job, it["id"]),
                 json={"who": WHO, "action": "keep", "note": "listened: spelling is right"})
            print("  decided %s: keep" % it["id"])

    b = call("POST", "/jobs/%s/build" % job, json={"who": WHO, "pdf": True})
    wait_stage(job, "build")
    time.sleep(1)
    s = call("GET", "/jobs/%s" % job)
    v = s["versions"][-1]
    print("built v%d: %s pages, %s blocking, %s advisory, pdf ok %s" % (v["version"], v["pages"], v["blocking"],
                                                                     v["advisory"], v["pdf_pages_ok"]))
    g = call("GET", "/jobs/%s/gate" % job)
    for row in g["rows"]:
        print("  [%s] %s  (%s)" % ("x" if row["ok"] else " ", row["label"], row["detail"]))
    if not g["ready"]:
        raise SystemExit("gate not met")
    d = call("POST", "/jobs/%s/deliver" % job, json={"who": WHO, "version": v["version"]})
    print("delivered:", d)
    log = call("GET", "/jobs/%s/audit" % job)["entries"]
    print("audit entries:", len(log), "| actions:", sorted({e["action"] for e in log}))
    pages = call("GET", "/jobs/%s/pages" % job)
    print("page view: %d body pages, alignment %s, timed lines %d" % (
        len(pages["pages"]), pages["alignment"], sum(1 for p in pages["pages"] for l in p["lines"] if l["start"] is not None)))
    m = call("GET", "/jobs/%s/metrics" % job)
    out = os.environ.get("PRO_SCRIPTS_METRICS_OUT")
    if out:
        json.dump(m, open(out, "w"), indent=1)
    print("metrics: real-time factor %s | human min/audio hour %s | items %s decided | median %ss/item | idle %s min" % (
        m["machine"]["real_time_factor"], m["human"]["minutes_per_audio_hour"], m["items"]["decided"],
        m["items"]["seconds_per_item"]["median"], m["idle"]["minutes"]))
    print("E2E PASS")


if __name__ == "__main__":
    main(sys.argv[1])
