"""The unattended chain (E-3): after transcription the job moves itself along and stops only where a person must decide.

What a person decides:  (1) where the record starts, then (2) the review items.  Everything else is the machine's.

  transcribe -> find the record -> first draft -> align -> speaker check          (before the person confirms)
  after the person confirms the record:  skipped-speech sweep -> inaudible recovery -> name check at the audio
  (the heard-but-not-drafted check runs by itself whenever a stage finishes and the record is confirmed.)

Design rules (fail closed, never limbo):
  - `status()` is DERIVED from the stage and audit logs every time it is asked; nothing is stored that could get out
    of step, so a crash or a restart can never leave a job in a state the screen cannot explain;
  - `advance()` starts the next step if and only if the status says one is due; it is safe to call from anywhere, any
    number of times;
  - a stage that failed, was interrupted or was cancelled HALTS the chain: nothing after it runs on bad data, the
    status says so in one plain sentence, and only a person's Resume (or running the stage by hand) goes on;
  - the chain runs each step that has never finished; it does NOT re-run a step on its own just because it went out
    of date (a person's edits make the checks stale many times during review; re-running minutes of audio work after
    every edit would never end).  Out-of-date steps are listed and brought up to date with one click (`refresh`),
    and the delivery checklist will not pass while they are stale;
  - a job the machine cannot go further with (labels needed for the speaker check, a draft out of step with the record)
    says exactly what is needed.
"""
from . import audit, jobs
from .stages import STAGES, runs, stage_table
from .store import JobFiles, read_json

AUTO = "VeriKat Auto"
BEFORE_RECORD = ("align", "speakers")
AFTER_RECORD = ("gaps", "recover", "names")
ORDER = BEFORE_RECORD + AFTER_RECORD
WATCHED = ("transcribe", "findcall") + ORDER
_HUMAN = {"accepted", "rejected", "edited", "kept", "relabeled", "split", "merged", "inserted", "deleted",
          "record_marked", "front_matter_written", "reverted", "gate_override", "built", "delivered"}


def _last_human_action(files):
    """The most recent thing a person did on this job (the audit log is append-only, so the last match is the latest)."""
    for e in reversed(audit.entries(files)):
        if e.get("action") in _HUMAN:
            return e.get("action")
    return None


def _last_human_ts(files):
    ts = [e.get("ts") or "" for e in audit.entries(files) if e.get("action") in _HUMAN]
    return max(ts) if ts else ""


def _label(st, name):
    return next((r.get("label") for r in st if r["stage"] == name), name)


def status(job_path):
    """-> {state, stage, message, action, next}.  States: off, running, halted, waiting_record, attention, review,
    complete, idle.  `next` is the stage `advance` would start now (or None)."""
    files = JobFiles(job_path)
    rec = read_json(files.record, {}) or {}
    off = {"state": "off", "stage": None, "message": "", "action": None, "next": None}
    if not rec.get("auto_pipeline"):
        return off
    st = stage_table(files)
    by = {r["stage"]: r for r in st}

    for r in st:                                                       # something is already moving
        if r.get("status") in ("running", "queued"):
            word = "is running" if r["status"] == "running" else "is queued"
            return {"state": "running", "stage": r["stage"], "message": "%s %s." % (r["label"], word),
                    "action": None, "next": None}

    for name in WATCHED:                                              # a failure stops everything after it
        r = by.get(name, {})
        if r.get("status") in ("failed", "interrupted", "cancelled"):
            why = r.get("error_summary") or ("It was stopped before it finished." if r["status"] != "failed"
                                              else "It did not finish.")
            return {"state": "halted", "stage": name, "action": "resume", "next": None,
                    "message": "%s stopped, so the steps after it were not run. %s" % (r["label"], why)}

    if by.get("transcribe", {}).get("status") != "done":
        return {"state": "idle", "stage": None, "message": "Waiting for the recording to be transcribed.",
                "action": None, "next": None}
    if by.get("findcall", {}).get("status") != "done":
        return {"state": "idle", "stage": None, "message": "Looking for where the record starts.", "action": None,
                "next": None}

    decided = jobs.record_decided(files)
    draft = by.get("draft", {})
    if draft.get("status") == "done" and draft.get("stale"):
        return {"state": "attention", "stage": "draft", "action": "redraft", "next": None,
                "message": "The record start changed after the first draft was made. Make the first draft again from "
                           "the Workspace; the machine will not overwrite a draft you may have edited."}

    # A step made out of date by the record confirmation itself (nothing else has been done since) is the machine's
    # to re-run; a step made out of date by the person's own review edits waits for their one click.
    just_confirmed = decided and _last_human_action(files) == "record_marked"
    nxt, blocked, stale = None, None, []
    for name in ORDER:
        r = by[name]
        if name in AFTER_RECORD and not decided:
            continue
        if r.get("status") == "done":
            if r.get("stale") and just_confirmed and r.get("ready"):
                if nxt is None:
                    nxt = name
            elif r.get("stale"):
                stale.append(name)                       # listed, not re-run by itself
            continue
        if not r.get("ready"):
            blocked = blocked or (name, r.get("blocked_reason") or "It cannot start yet.")
            continue
        if nxt is None:
            nxt = name
    labels = [_label(st, n) for n in stale]
    if nxt:
        return {"state": "running", "stage": nxt, "action": None, "next": nxt, "stale": labels,
                "message": "%s is next." % _label(st, nxt)}
    # what a person must do, most important first: the record start comes before anything else
    if not decided:
        return {"state": "waiting_record", "stage": "findcall", "action": "confirm_record", "next": None,
                "stale": labels, "message": "Confirm where the record starts. The rest runs by itself after that."}
    if blocked:
        return {"state": "attention", "stage": blocked[0], "action": "needs_you", "next": None, "stale": labels,
                "message": "%s is waiting: %s" % (_label(st, blocked[0]), blocked[1])}
    if stale:
        return {"state": "attention", "stage": stale[0], "action": "refresh", "next": None, "stale": labels,
                "stale_stages": stale,
                "message": "Out of date after changes: %s. Bring them up to date before delivery." % ", ".join(labels)}
    return {"state": "review", "stage": None, "action": "review", "next": None, "stale": [],
            "message": "The machine's steps are finished. Work through the review items."}


def advance(job_path, enqueue, who=AUTO, resume=False, refresh=False):
    """Start the next step if one is due.  `enqueue(job_path, stage, who)` queues a stage.  Returns what it did:
    the stage name (or, for `refresh`, the list of stages queued), or None.
    `resume`: a person restarts the step that halted the chain.  `refresh`: a person brings every out-of-date step
    up to date; they queue one behind the other in the chain's order."""
    s = status(job_path)
    if s["state"] == "halted" and resume:
        enqueue(job_path, s["stage"], who)
        return s["stage"]
    if refresh and s.get("stale_stages"):
        for name in s["stale_stages"]:
            enqueue(job_path, name, who)
        return list(s["stale_stages"])
    if s.get("next"):
        enqueue(job_path, s["next"], who)
        return s["next"]
    return None


def note_halt(job_path, stage, run_id, summary):
    """Write the halt to the job's audit log (once per failed run) so it can be seen and counted."""
    files = JobFiles(job_path)
    job_id = files.pipeline_job()["job_id"]
    if any(e.get("action") == "chain_halted" and e.get("run_id") == run_id for e in audit.entries(files)):
        return
    audit.log(files, job_id, "chain_halted", reviewer=AUTO, stage=stage, run_id=run_id,
              note="The automatic chain stopped here: %s" % (summary or "the step did not finish."))
