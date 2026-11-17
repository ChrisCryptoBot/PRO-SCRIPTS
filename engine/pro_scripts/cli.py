"""See progress without the UI.  Reads the job files directly; the engine need not be running.

    ps jobs                       every registered job, one line each
    ps status <job_id> [--watch]  stages with progress and ETA, open review items, delivery gate
    ps import <job.json> --who NAME
(run as:  <app venv python> -m pro_scripts.cli ...   from PRO_SCRIPTS_APP\\engine)
"""
import argparse
import json
import sys
import time

from . import jobs
from .config import load_settings


def fmt_s(s):
    if s is None:
        return "-"
    s = int(s)
    return "%dh %02dm" % (s // 3600, s % 3600 // 60) if s >= 3600 else "%dm %02ds" % (s // 60, s % 60)


def bar(done, total, n=20):
    f = int(n * done / total) if total else 0
    return "[" + "#" * f + "." * (n - f) + "]"


def show(job_path, settings):
    s = jobs.summary(job_path, settings)
    r = s["details"]
    print("%s  |  %s" % (s["job_id"], r.get("title") or s.get("case") or ""))
    b = s["body_minutes"]
    print("record: %s" % ("%.2f-%s min (confirmed)" % (b[0], b[1]) if s["record_confirmed"] else "NOT CONFIRMED (needs input)"))
    print("alignment: %s   pages: %s" % (s["alignment"], s["pages"] or "-"))
    print()
    for st in s["stages"]:
        line = "  %-24s %-12s" % (st["label"], st.get("status", "not_started"))
        p = st.get("progress")
        if p:
            line += " %s %s/%s %s  ETA %s" % (bar(p["done"], p["total"]), p["done"], p["total"], p["unit"], fmt_s(st.get("eta_s")))
        elif st.get("finished_at"):
            line += " %s  by %s  (%ss)" % (st["finished_at"], st.get("run_by"), st.get("duration_s"))
        print(line)
    c = s["open_items"]
    print("\nopen review items: inaudible %(inaudible)d · gaps %(gaps)d · speakers %(speakers)d · names %(names)d"
          " · record %(record)d · blocking checks %(checks_blocking)d" % c)
    g = s["gate"]
    print("\ndelivery gate: %d of %d" % (g["met"], g["of"]))
    for row in g["rows"]:
        print("  [%s] %-48s %s" % ("x" if row["ok"] else " ", row["label"], row["detail"]))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ps")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("jobs")
    a = sub.add_parser("status")
    a.add_argument("job_id")
    a.add_argument("--watch", action="store_true")
    m = sub.add_parser("metrics", help="how long the machine, the person and the waiting took (no transcript text)")
    m.add_argument("job_id")
    m.add_argument("--json", action="store_true")
    m.add_argument("--timeline", action="store_true", help="include every human action with the time since the last one")
    m.add_argument("--idle-cap", type=int, default=300, help="a gap longer than this many seconds is a break (default 300)")
    i = sub.add_parser("import")
    i.add_argument("job_json")
    i.add_argument("--who", required=True)
    o = ap.parse_args(argv)
    S = load_settings()
    reg = jobs.Registry(S)
    if o.cmd == "jobs":
        for job_id, j in reg.all().items():
            try:
                s = jobs.summary(j["path"], S)
            except Exception as e:  # a moved or broken job should not hide the others
                print("%-45s  (cannot read: %s)" % (job_id, e))
                continue
            running = [x for x in s["stages"] if x.get("status") == "running"]
            c = s["open_items"]
            print("%-45s %-22s open %-3d gate %d/%d" % (job_id, running[0]["label"] if running else "-",
                  c["inaudible"] + c["gaps"] + c["speakers"] + c["names"] + c["record"], s["gate"]["met"], s["gate"]["of"]))
    elif o.cmd == "status":
        while True:
            if o.watch:
                sys.stdout.write("\x1b[2J\x1b[H")
            show(reg.path_of(o.job_id), S)
            if not o.watch:
                break
            time.sleep(2)
    elif o.cmd == "metrics":
        from . import metrics
        m = metrics.job_metrics(reg.path_of(o.job_id), idle_cap_s=o.idle_cap, timeline=o.timeline)
        print(json.dumps(m, indent=1) if o.json else metrics.format_report(m))
    elif o.cmd == "import":
        print(jobs.import_job(S, reg, o.job_json, o.who))


if __name__ == "__main__":
    main()
