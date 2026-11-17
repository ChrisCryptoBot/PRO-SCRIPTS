"""Per-job efficiency measures (E-12): how long the machine took, how long the person took, how long it waited.

Nothing new is timed in the browser and nothing is added to the audit log.  Everything here is worked out from
two records the engine already keeps for every job:

  - pro_scripts/stages.jsonl : each stage run's queued / started / finished time, duration, attempts, exit status;
  - pro_scripts/audit.jsonl  : every human action with its time (item decisions, line edits, record, build, deliver).

The report holds ids, counts and times only: no transcript text, names or notes ever appear in it.

How "human time" is estimated: the audit log has no "item shown" event, so a person's active time is the sum of the
gaps between consecutive human actions, where a gap longer than `idle_cap_s` (default 5 minutes) is a break and is
left out.  Reading time before the first action is therefore not counted; this is an estimate, and the report says
so.  Times in the logs are whole seconds.
"""
import datetime as _dt
import math

from . import audit, items as items_mod, stages as stages_mod
from .store import JobFiles, read_json

# What a person does.  "stage_run", "drafted" and the like are the machine; "built" is a person pressing Build.
HUMAN_ACTIONS = {"accepted", "rejected", "edited", "kept", "relabeled", "split", "merged", "inserted", "deleted",
                 "record_marked", "front_matter_written", "index_written", "reverted", "gate_override", "built",
                 "delivered", "smart_cleanup", "attachment_added", "comment"}
DECISIONS = {"accepted", "rejected", "edited", "kept"}      # an answer to one review item
MACHINE_TO_REVIEW_READY = ("transcribe", "findcall", "gaps", "draft", "align", "recover", "speakers")
DEFAULT_IDLE_CAP_S = 300
MIN_IDLE_GAP_S = 5


def _t(s):
    """ISO time (as written by store.now_iso) to a datetime, or None."""
    if not s:
        return None
    try:
        return _dt.datetime.fromisoformat(str(s))
    except ValueError:
        return None


def _secs(a, b):
    return (b - a).total_seconds()


def percentile(sorted_vals, p):
    """Nearest-rank percentile of an already sorted list (None for an empty list)."""
    if not sorted_vals:
        return None
    k = max(1, math.ceil(p / 100.0 * len(sorted_vals)))
    return sorted_vals[k - 1]


def _busy_intervals(stage_rows):
    """Merged (start, end) spans in which a stage was running."""
    spans = sorted((x["_s"], x["_f"]) for x in stage_rows if x["_s"] and x["_f"] and x["_f"] >= x["_s"])
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def _overlap_s(busy, a, b):
    """Seconds of [a, b] during which the machine was working."""
    tot = 0.0
    for x, y in busy:
        lo, hi = max(a, x), min(b, y)
        if hi > lo:
            tot += _secs(lo, hi)
    return tot


def _median(vals):
    v = sorted(vals)
    if not v:
        return None
    mid = len(v) // 2
    return v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2.0


def _r(x, n=1):
    return None if x is None else round(x, n)


def compute(runs, audit_entries, item_list, audio_s, idle_cap_s=DEFAULT_IDLE_CAP_S, timeline=False):
    """The measures, from plain data (so tests can feed made-up logs).

    runs: folded stage runs (stages.runs); audit_entries: audit entries; item_list: review items;
    audio_s: audio length in seconds or None."""
    # ---------------------------------------------------------------- the machine
    stage_rows = []
    for r in runs:
        q, s, f = _t(r.get("queued_at")), _t(r.get("started_at")), _t(r.get("finished_at"))
        stage_rows.append({
            "stage": r.get("stage"), "status": r.get("status"), "exit": r.get("exit"),
            "queued_at": r.get("queued_at"), "started_at": r.get("started_at"), "finished_at": r.get("finished_at"),
            "queue_wait_s": _r(_secs(q, s)) if q and s else None,
            "duration_s": r.get("duration_s"),
            "attempts": int(r.get("attempts") or 1), "retried": bool(r.get("retried")),
            "degraded": bool(r.get("degraded")), "run_by_machine": (r.get("run_by") or "").lower().startswith("verikat"),
            "_q": q, "_s": s, "_f": f,
        })
    dur = lambda rows: sum(float(x["duration_s"] or 0) for x in rows)
    machine_all_s = dur(stage_rows)
    machine_ready_s = dur([x for x in stage_rows if x["stage"] in MACHINE_TO_REVIEW_READY])
    audio_min = (audio_s / 60.0) if audio_s else None

    # ---------------------------------------------------------------- the person
    human = []
    for e in audit_entries:
        if e.get("action") in HUMAN_ACTIONS and _t(e.get("ts")):
            human.append((_t(e["ts"]), e["action"], e.get("item_id")))
    human.sort(key=lambda x: x[0])
    busy = _busy_intervals(stage_rows)
    active_s, breaks = 0.0, 0
    per_item, bulk, long_gaps = [], 0, 0
    tl = []
    prev = None
    for ts, action, item_id in human:
        # time the machine was working between two actions is neither the person's time nor a break
        gap = None if prev is None else max(0.0, _secs(prev, ts) - _overlap_s(busy, prev, ts))
        if gap is not None:
            if gap > idle_cap_s:
                breaks += 1
            else:
                active_s += gap
        if action in DECISIONS and item_id and gap is not None:
            if gap > idle_cap_s:
                long_gaps += 1                  # a break, not a decision time
            elif gap < 1:
                bulk += 1                       # same second as the last action: a batch, not a measurable decision
            else:
                per_item.append(gap)
        if timeline:
            tl.append({"at": ts.isoformat(timespec="seconds"), "action": action,
                       "elapsed_s": None if gap is None else _r(gap)})
        prev = ts
    per_item.sort()
    first, last = (human[0][0], human[-1][0]) if human else (None, None)

    # ---------------------------------------------------------------- waiting
    events = sorted([x["_q"] for x in stage_rows if x["_q"]] + [h[0] for h in human])
    idle, idle_s = [], 0.0
    for x in stage_rows:
        if not x["_f"]:
            continue
        nxt = next((e for e in events if e > x["_f"]), None)
        if nxt is None:
            continue
        g = _secs(x["_f"], nxt)
        if g >= MIN_IDLE_GAP_S:
            idle_s += g
            idle.append({"after_stage": x["stage"], "wait_s": _r(g)})

    # ---------------------------------------------------------------- the flags
    by_kind = {}
    for it in item_list:
        k = it.get("kind") or "other"
        if it.get("subkind"):
            k = "%s/%s" % (k, it["subkind"])
        d = by_kind.setdefault(k, {"raised": 0, "pending": 0, "accepted": 0, "edited": 0, "rejected": 0, "kept": 0})
        d["raised"] += 1
        st = it.get("status")
        if st in d:
            d[st] += 1
    decided = sum(1 for it in item_list if it.get("status") not in (None, "pending"))

    span_min = _r(_secs(first, last) / 60.0) if first else None
    human_min = active_s / 60.0
    out = {
        "audio_minutes": _r(audio_min),
        "machine": {
            "minutes_all_stages": _r(machine_all_s / 60.0),
            "minutes_to_review_ready": _r(machine_ready_s / 60.0),
            "real_time_factor": _r(machine_ready_s / 60.0 / audio_min, 2) if audio_min else None,
            "runs": len(stage_rows), "retried_runs": sum(1 for x in stage_rows if x["retried"]),
            "failed_runs": sum(1 for x in stage_rows if x["status"] == "failed"),
            "stages": [{k: v for k, v in x.items() if not k.startswith("_")} for x in stage_rows],
        },
        "human": {
            "actions": len(human),
            "active_minutes": _r(human_min),
            "minutes_per_audio_hour": _r(human_min / (audio_min / 60.0)) if audio_min else None,
            "breaks_over_cap": breaks, "idle_cap_s": idle_cap_s,
            "first_action_at": first.isoformat(timespec="seconds") if first else None,
            "last_action_at": last.isoformat(timespec="seconds") if last else None,
            "elapsed_minutes_first_to_last": span_min,
        },
        "items": {
            "total": len(item_list), "decided": decided, "pending": len(item_list) - decided,
            "seconds_per_item": {"n": len(per_item), "median": _r(_median(per_item)),
                                 "p90": _r(percentile(per_item, 90)),
                                 "batch_decisions_left_out": bulk, "after_a_break_left_out": long_gaps},
            "by_kind": by_kind,
        },
        "idle": {"minutes": _r(idle_s / 60.0), "waits": idle, "min_wait_s": MIN_IDLE_GAP_S},
        "notes": ["Human time is the sum of gaps between consecutive human actions, with the time a stage was running "
                  "taken out of each gap and breaks over the cap left out; reading time before the first action is "
                  "not counted.",
                  "Times in the logs are whole seconds, so very short steps are approximate."],
    }
    if timeline:
        out["timeline"] = tl
    return out


def job_metrics(job_path, idle_cap_s=DEFAULT_IDLE_CAP_S, timeline=False):
    files = JobFiles(job_path)
    pj = files.pipeline_job()
    rec = read_json(files.record, {}) or {}
    audio_s = None
    try:
        from . import audio as audio_mod
        audio_s = audio_mod.duration_s(pj)
    except Exception:
        audio_s = None
    audio_s = audio_s or rec.get("duration_s")
    out = compute(stages_mod.runs(files), audit.entries(files), items_mod.load(files)["items"], audio_s,
                  idle_cap_s=idle_cap_s, timeline=timeline)
    out["job_id"] = pj["job_id"]
    return out


def format_report(m):
    """The report as plain lines for a terminal."""
    def v(x, unit=""):
        return "n/a" if x is None else "%s%s" % (x, unit)
    mc, hu, it, idl = m["machine"], m["human"], m["items"], m["idle"]
    sp = it["seconds_per_item"]
    L = ["job %s   audio %s min" % (m.get("job_id", "?"), v(m["audio_minutes"])), ""]
    L.append("MACHINE")
    L.append("  real-time factor (machine min per audio min, to review-ready): %s" % v(mc["real_time_factor"]))
    L.append("  machine minutes: %s to review-ready, %s all stages   runs %d, retried %d, failed %d" % (
        v(mc["minutes_to_review_ready"]), v(mc["minutes_all_stages"]), mc["runs"], mc["retried_runs"], mc["failed_runs"]))
    for s in mc["stages"]:
        L.append("    %-11s %-9s queued %5ss  ran %6ss  attempts %d%s" % (
            s["stage"], s["status"], v(s["queue_wait_s"]), v(s["duration_s"]), s["attempts"],
            "  (retried)" if s["retried"] else ""))
    L += ["", "PERSON (estimate)",
          "  human minutes per audio hour: %s   (active %s min over %d actions; %d breaks over %ds left out)" % (
              v(hu["minutes_per_audio_hour"]), v(hu["active_minutes"]), hu["actions"], hu["breaks_over_cap"], hu["idle_cap_s"]),
          "  review items: %d raised, %d decided, %d pending" % (it["total"], it["decided"], it["pending"]),
          "  seconds per item: median %s, 90th percentile %s   (n=%d; %d batch and %d after-a-break decisions left out)" % (
              v(sp["median"]), v(sp["p90"]), sp["n"], sp["batch_decisions_left_out"], sp["after_a_break_left_out"]),
          "  flags by type:"]
    for k, d in sorted(it["by_kind"].items()):
        L.append("    %-18s raised %-3d accepted %-3d edited %-3d rejected %-3d kept %-3d pending %d" % (
            k, d["raised"], d["accepted"], d["edited"], d["rejected"], d["kept"], d["pending"]))
    L += ["", "WAITING", "  idle minutes (a finished stage waiting for the next step): %s" % v(idl["minutes"])]
    for w in idl["waits"]:
        L.append("    after %-11s %6ss" % (w["after_stage"], w["wait_s"]))
    L += [""] + ["note: " + n for n in m["notes"]]
    return "\n".join(L)
