"""Background stage runs (G-15, G-16).

Each pipeline stage runs as its own process (`crp.py <job.json> <stage>`) with the pipeline's own
Python, exactly like the command line.  One heavy stage at a time.  Every run is recorded in
pro_scripts/stages.jsonl (start + finish lines): who, when, command, input hash, exit code.
Progress comes from CRP_PROGRESS_FILE; the log is pro_scripts/logs/<run>.log.
If the engine stops mid-run, the next start marks the run "interrupted"; transcribe resumes from
its own checkpoint when re-run, the shorter stages simply start again.
"""
import hashlib
import json
import os
import queue
import re
import subprocess
import threading
import time
import traceback

from . import audit, awake, compute, faults
from .parts import parts_hash
from .store import JobFiles, append_jsonl, atomic_write_text, now_iso, read_json, read_jsonl, read_text

# "draft" runs inside the engine (drafts.py), every other stage is `crp.py <job> <stage>`
STAGES = ["transcribe", "findcall", "gaps", "draft", "align", "recover", "speakers", "names", "build"]
IN_PROCESS = {"draft"}
ARGS = {"findcall": ["findcall", "--json"]}
REFRESH_AFTER = {"findcall", "gaps", "recover", "speakers", "build", "align", "names"}
# stages that are not `crp.py <job> <stage>`: the engine prepares, a worker script runs with the pipeline's Python,
# the engine finishes (E-7).  Any failure in either engine step fails the stage, loudly.
WORKER_STAGES = {"names": os.path.join(os.path.dirname(os.path.abspath(__file__)), "name_verify_worker.py")}
LABEL = {"transcribe": "Transcription", "findcall": "Find the record", "gaps": "Skipped-speech sweep",
         "draft": "First draft (part files)", "align": "Line-to-audio alignment", "recover": "Inaudible recovery", "speakers": "Speaker check", "names": "Name check at the audio",
         "build": "Build + checks"}


def input_hash(files):
    h = hashlib.sha256()
    h.update(open(files.job_path, "rb").read())
    pd = files.parts_dir()
    h.update(parts_hash(pd).encode() if os.path.isdir(pd) else b"no-parts")
    return h.hexdigest()


def pid_alive(pid):
    """Windows-safe liveness check (os.kill(pid, 0) is NOT safe on Windows)."""
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def runs(files):
    """Fold start/finish lines into one record per run, oldest first."""
    by = {}
    for r in read_jsonl(files.stages):
        by.setdefault(r["run_id"], {}).update(r)
    return sorted(by.values(), key=lambda r: r.get("started_at") or r.get("queued_at") or "")


def stage_table(files):
    """Latest run per stage + live progress, in pipeline order."""
    all_runs = runs(files)
    latest = {}
    latest_idx = {}
    for idx, r in enumerate(all_runs):
        latest[r["stage"]] = r
        latest_idx[r["stage"]] = idx
    out = []
    for st in STAGES:
        r = dict(latest.get(st) or {"stage": st, "status": "not_started"})
        r["label"] = LABEL[st]
        if r.get("status") == "running":
            prog = read_json(run_file(files, "progress", r["run_id"], ".json"))
            if prog:
                r["progress"] = prog
                r["eta_s"] = eta(prog, r)
        out.append(r)
    # A stage that ran before the current draft was written worked on text that no longer exists.
    by = {x["stage"]: x for x in out}
    # If downstream stages (align/recover/speakers/build) already completed on an imported or pre-drafted job,
    # part files on disk represent an already-completed Stage 4 draft unless overwritten later.
    if by.get("draft", {}).get("status") == "not_started" and any(
        by.get(s, {}).get("status") == "done" for s in ("align", "recover", "speakers", "names", "build")
    ):
        by["draft"]["status"] = "done"
        by["draft"]["detail"] = "part files on disk"
    drafted_at = by.get("draft", {}).get("finished_at") if by.get("draft", {}).get("status") == "done" else None
    align_meta = read_json(os.path.join(files.work_dir(), "alignment.meta.json"))
    pd = files.parts_dir()
    cur_parts = parts_hash(pd) if os.path.isdir(pd) else None
    latest_manifest = None
    if os.path.isdir(files.deliverables):
        manifests = []
        for name in os.listdir(files.deliverables):
            m = read_json(os.path.join(files.deliverables, name, "manifest.json"))
            if m and isinstance(m.get("version"), int):
                manifests.append(m)
        if manifests:
            latest_manifest = max(manifests, key=lambda m: m["version"])
    record_changed_at = None
    for e in audit.entries(files):
        if e.get("action") == "record_marked" and e.get("before") is not None and e.get("before") != e.get("after"):
            ts = e.get("ts") or ""
            if ts > (record_changed_at or ""):
                record_changed_at = ts
    draft_idx = latest_idx.get("draft", -1)
    for r in out:
        if r.get("status") != "done":
            r["stale"] = False
            continue
        r["stale"] = bool(r.get("stale"))
        stage_ts = r.get("started_at") or r.get("finished_at") or ""
        # A sweep that finishes after the draft does NOT make the draft out of date: what the sweep finds becomes gap
        # review items that a person puts into the draft.  (Marking it stale here sent every automatic job, where the
        # sweep always runs after the draft, back to "make the first draft again".)
        if drafted_at and r["stage"] in ("align", "recover", "speakers", "names", "build"):
            if stage_ts < drafted_at or (stage_ts == drafted_at and draft_idx > latest_idx.get(r["stage"], -1)):
                r["stale"] = True
        if record_changed_at and r["stage"] in ("gaps", "draft", "align", "recover", "speakers", "names", "build"):
            if stage_ts and stage_ts < record_changed_at:
                r["stale"] = True
        if r["stage"] == "align" and align_meta and cur_parts is not None and align_meta.get("parts_sha256") != cur_parts:
            r["stale"] = True
        if r["stage"] == "names" and cur_parts is not None:
            # the name check at the audio is tied to the draft it listened against (the same rule the gate uses)
            nv = (read_json(files.items, {}) or {}).get("name_verify") or {}
            if nv.get("parts_sha256") and nv["parts_sha256"] != cur_parts:
                r["stale"] = True
        if r["stage"] == "build":
            if latest_manifest and cur_parts is not None and latest_manifest.get("parts_sha256") != cur_parts:
                r["stale"] = True
            if r.get("parts_sha256") and cur_parts is not None and r["parts_sha256"] != cur_parts:
                r["stale"] = True
    ready = readiness(files, by)
    nxt = None
    for r in out:
        ok, why = ready.get(r["stage"], (True, ""))
        r["ready"], r["blocked_reason"] = ok, why
        if nxt is None and ok and (r.get("status") not in ("done", "running", "queued") or r["stale"]):
            nxt = r["stage"]
    for r in out:
        r["is_next"] = r["stage"] == nxt
    return out


def readiness(files, by):
    """(can run, why not) per stage, from what exists on disk.  Plain-language reasons for the UI."""
    import glob
    pj = files.pipeline_job()
    audio = pj.get("audio")
    has_audio = bool(audio and os.path.exists(audio))
    asr = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", pj["job_id"], "asr_main.jsonl")
    # a half-finished first pass (the last run failed or stopped) is not a transcript (M-5)
    transcribed = os.path.exists(asr) and not transcribe_failed(files)
    body = pj.get("body_minutes") or [0, 9999]
    confirmed = not (body[0] == 0 and body[1] >= 9999)
    pd = files.parts_dir()
    texts = [read_text(f) for f in glob.glob(os.path.join(pd, "part*.txt"))]
    has_parts = any(t.strip() for t in texts)
    # the voice check learns each voice from lines already labeled; a fresh draft is all U:
    structure = ("X", "B", "N", "P", "S", "SW", "WIT", "EO", "EA", "DEO", "DEA", "MARK", "+", "U", "//")
    labeled = any(ln.split(":", 1)[0].strip() not in structure for t in texts for ln in t.splitlines()
                  if ":" in ln and not ln.startswith("//"))
    aligned = os.path.exists(os.path.join(files.work_dir(), "alignment.json"))
    need = lambda c, why: (True, "") if c else (False, why)
    return {
        "transcribe": need(has_audio, "Attach the recording first."),
        "findcall": need(transcribed, "Run Transcription first."),
        "gaps": need(transcribed and confirmed, "Confirm the record start first." if transcribed else "Run Transcription first."),
        "draft": need(transcribed and confirmed, "Confirm the record start first." if transcribed else "Run Transcription first."),
        "align": need(has_parts and transcribed, "Create the first draft first." if transcribed else "Run Transcription first."),
        "recover": need(aligned, "Run alignment first."),
        "names": need(aligned and has_parts and has_audio, "Run alignment first." if not aligned else
                      "Create the first draft and attach the recording first."),
        "speakers": need(aligned and labeled, "Run alignment first." if not aligned else
                         "Label a few lines for each speaker first (in the workspace); the voice check learns voices from them."),
        "build": need(has_parts, "Create the first draft first."),
    }


def eta(prog, run):
    done, total = prog.get("done") or 0, prog.get("total") or 0
    if not total or done <= 0:
        return None
    if prog.get("unit") == "seconds" and prog.get("window_s"):
        return round((total - done) / 240.0 * prog["window_s"])
    started = run.get("started_ts") or prog["ts"]
    rate = (prog["ts"] - started) / max(1e-6, done)
    return round(rate * (total - done))


def run_stem(run_id):
    """Short, per-job-unique file name stem for a run's log and progress files: 'transcribe_20261117112022'.
    The run id starts with the whole job id, and the job folder name already repeats the title, so a name built
    from the full id passes Windows' 260-character path limit for jobs titled after long audio file names
    (the open() then fails and the run never starts).  The files live in that job's own folder, so the stage and
    timestamp are unique there."""
    parts = run_id.rsplit(":", 2)
    return "_".join(parts[-2:]) if len(parts) == 3 else run_id.replace(":", "_")


_FAILURES = [
    (r"InvalidDataError|Invalid data found when processing|moov atom not found|could not find codec",
     "The recording could not be read as audio. Check that the file plays on this PC, or export it again as WAV or MP3."),
    (r"MemoryError|out of memory|Not enough memory|std::bad_alloc",
     "This step ran out of memory. Close other programs and run it again."),
    (r"Errno 28|No space left on device|not enough space on the disk|ENOSPC|disk is full",
     "The disk is full. Free up space on this PC and run the step again."),
    (r"PermissionError|Access is denied|being used by another process",
     "Windows would not let this step read or write a file. Close any program that has the file open "
     "(OneDrive syncing can do this) and try again."),
    (r"FileNotFoundError|No such file or directory",
     "A file this step needs could not be found. Check that the recording is still in the job folder."),
    (r"ModuleNotFoundError|ImportError|DLL load failed",
     "A component this step needs is not installed on this PC."),
    (r"huggingface|Hugging Face|Max retries exceeded|getaddrinfo|LocalEntryNotFoundError|ConnectionError",
     "The speech model could not be loaded (it may need a one-time download). Check the internet connection and try again."),
    (r"UnicodeDecodeError|UnicodeEncodeError",
     "A file contains characters this step could not read."),
]


def friendly_failure(tail):
    """One plain sentence for a person.  The full traceback is never shown in the app; it stays in the step's log."""
    text = "\n".join(tail or [])
    for pattern, message in _FAILURES:
        if re.search(pattern, text, re.I):
            return message
    return "This step stopped unexpectedly. Run it again; if it fails again, open Technical details and send them along."


STALLED_MSG = ("This step stopped making progress for %d minutes, so it was stopped. Run it again; if it stops again, "
               "open Technical details and send them along.")
BAD_OUTPUT_MSG = ("This step finished but did not leave a readable result, so nothing from it was used. Run it again; "
                  "if it happens again, open Technical details and send them along.")


# --------------------------------------------------------------------------- results a finished run must leave (M-5)
def stage_outputs(files, stage):
    """[(path, key or keys its readers need, or None for a list)] that a successful run of `stage` writes every time."""
    r, w = files.review_dir(), files.work_dir()
    return {"findcall": [(os.path.join(r, "findcall.json"), "candidates")],
            "gaps": [(os.path.join(r, "gaps_out.json"), "gaps")],
            "recover": [(os.path.join(r, "recover_out.json"), "clips")],
            "align": [(os.path.join(w, "alignment.json"), None),
                      (os.path.join(w, "alignment.meta.json"), "parts_sha256")],
            "speakers": [(os.path.join(r, "speaker_audit.json"), ("items", "thresholds", "prints", "self_test"))],
            # the builder writes checks.json last, naming the .docx it made (that file is checked too)
            "build": [(os.path.join(w, "checks.json"), ("docx", "total_pages", "blocking"))],
            }.get(stage, [])


def check_outputs(files, stage, t0):
    """None when the run left every result it must, written by THIS run and readable; else a reason for the log.
    A stage that exits 0 but leaves an old file, a half-written file or garbage must never read as 'found nothing'."""
    if stage == "transcribe":
        p = _asr_cache(files.pipeline_job()["job_id"])
        if not os.path.exists(p):
            return "no recognizer output at %s" % p
        try:
            for ln in open(p, encoding="utf-8"):
                if ln.strip():
                    json.loads(ln)
        except (ValueError, OSError) as e:
            return "recognizer output unreadable: %s" % e
        return None
    for path, key in stage_outputs(files, stage):
        if not os.path.exists(path):
            return "missing result file %s" % os.path.basename(path)
        if os.path.getmtime(path) < t0 - 2:
            return "result file %s was not written by this run (it is left from an earlier one)" % os.path.basename(path)
        try:
            data = read_json(path)
        except (ValueError, OSError) as e:
            return "result file %s is not readable: %s" % (os.path.basename(path), e)
        if key is None and not isinstance(data, list):
            return "result file %s has the wrong shape" % os.path.basename(path)
        keys = (key,) if isinstance(key, str) else (key or ())
        missing = [k for k in keys if not isinstance(data, dict) or k not in data]
        if missing:
            return "result file %s is missing %s" % (os.path.basename(path), ", ".join(missing))
        if stage == "build":
            docx = data.get("docx")
            if not docx or not os.path.exists(docx):
                return "the build named a Word file that does not exist"
            if os.path.getmtime(docx) < t0 - 2:
                return "the Word file was not written by this build (it is left from an earlier one)"
    return None


def transcribe_failed(files):
    """True when the newest transcription run did not finish.  Its first-pass file is kept (the next run resumes
    from the checkpoint) but nothing may be drafted or searched from it until a run finishes."""
    last = None
    for r in runs(files):
        if r.get("stage") == "transcribe":
            last = r
    return bool(last) and last.get("status") in ("failed", "interrupted", "cancelled")


def quarantine_outputs(files, stage, t0):
    """A failed or stopped run may have left half-written results; move the ones it wrote aside (name.incomplete) so
    nothing downstream reads them as finished.  Older results are left as they were.  -> list of moved file names."""
    moved = []
    for path, _ in stage_outputs(files, stage):
        try:
            if os.path.exists(path) and os.path.getmtime(path) >= t0 - 1:
                os.replace(path, path + ".incomplete")
                moved.append(os.path.basename(path))
        except OSError:
            pass
    return moved


# --------------------------------------------------------------------------- retry and degrade (M-3)
# A transcribe run that dies of out-of-memory or a model-load error is tried ONCE more with the next model size
# down.  The pipeline resumes from its own checkpoint, so finished windows are kept.  A build whose PDF step
# fails is tried once more, then built as a Word file only, and that fact travels with the version.
_MODEL_FAMILIES = ("large", "medium", "small", "base", "tiny")
_SMALLER = {"large": "medium.en", "medium": "small.en", "small": "base.en"}
_MEMORY = r"MemoryError|out of memory|Not enough memory|std::bad_alloc"
_MODEL_LOAD = r"huggingface|Hugging Face|LocalEntryNotFoundError|Unable to open file|Error loading|could not load.*model"
_PDF_FAILURE = r"soffice|LibreOffice|TimeoutExpired|timed out|convert-to|pdf"
_CUDA = r"CUDA|cuBLAS|cuDNN|CUBLAS_STATUS|cudaError"
_LOCKED = r"WinError 32|being used by another process|WinError 33|locked a portion of the file"
LOCK_RETRY_S = 10.0      # how long to wait before the one retry after a locked file (tests make it short)


def smaller_model(name):
    """The next model size down, or None when there is nothing smaller to try."""
    name = (name or "medium.en").strip()
    for fam in _MODEL_FAMILIES:
        if fam in name.lower():
            return _SMALLER.get(fam)
    return "small.en"


def _arg_value(args, flag, default=None):
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else default


def _with_arg(args, flag, value):
    args = list(args)
    if flag in args and args.index(flag) + 1 < len(args):
        args[args.index(flag) + 1] = value
    else:
        args += [flag, value]
    return args


def _asr_cache(job_id, tag="main"):
    home = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", job_id)
    return os.path.join(home, "asr_%s.jsonl" % tag)


def trim_unfinished_window(job_id, tag="main"):
    """A crash in the middle of a window can leave some of its lines in the cache although the checkpoint has not
    moved past it; resuming would then write that window twice.  Drop every line at or after the checkpoint.
    Returns the checkpoint in minutes (None when there is none)."""
    p = _asr_cache(job_id, tag)
    try:
        done_s = float(open(p + ".done").read())
    except (OSError, ValueError):
        return None
    try:
        keep = []
        for ln in open(p, encoding="utf-8").read().splitlines():
            try:
                if float(json.loads(ln).get("c", 0)) * 60 < done_s - 1e-6:
                    keep.append(ln)
            except ValueError:
                continue                                   # a half-written last line
        atomic_write_text(p, "".join(k + "\n" for k in keep))
    except OSError:
        pass
    return round(done_s / 60.0, 1)


def plan_retry(stage, args, tail_text, job_id, attempt, device=None):
    """What to do after a failed attempt: None (give up) or {"args", "reason", "kind", "note", "env"?, ...}."""
    if device == "cuda" and attempt == 1 and re.search(_CUDA, tail_text, re.I):
        # the graphics card failed part-way (out of its memory, driver error): the same step on the processor
        return {"args": list(args), "reason": "gpu_failed", "kind": "retried",
                "env": {"CRP_DEVICE": "cpu", "CRP_COMPUTE_TYPE": "int8"},
                "note": "The graphics card could not finish this step, so it was run again on the processor."}
    if stage == "transcribe" and attempt == 1:
        reason = "out_of_memory" if re.search(_MEMORY, tail_text, re.I) else (
            "model_load" if re.search(_MODEL_LOAD, tail_text, re.I) else None)
        if not reason:
            return None
        old = _arg_value(args, "--model", "medium.en")
        new = smaller_model(old)
        if not new:
            return None
        resumed = trim_unfinished_window(job_id)
        why = "ran out of memory" if reason == "out_of_memory" else "could not load the speech model"
        note = "Transcription %s, so it was run again with a smaller model (%s instead of %s)%s." % (
            why, new, old, (", keeping the first %s minutes already done" % resumed) if resumed else "")
        return {"args": _with_arg(args, "--model", new), "reason": reason, "kind": "retried", "model_from": old,
                "model_to": new, "resumed_at_min": resumed, "note": note}
    if stage == "build" and "--no-pdf" not in args and re.search(_PDF_FAILURE, tail_text, re.I):
        if attempt == 1:
            return {"args": list(args), "reason": "pdf_failed", "kind": "retried",
                    "note": "The PDF step failed, so the build was run again once."}
        if attempt == 2:
            return {"args": list(args) + ["--no-pdf"], "reason": "pdf_failed", "kind": "degraded",
                    "note": "The PDF could not be made, so only the Word file (.docx) was produced. "
                            "No PDF exists for this version; do not send one."}
    if attempt == 1 and re.search(_LOCKED, tail_text, re.I):
        # OneDrive (or an open Word window) often holds a file for a few seconds; wait, then try once more
        return {"args": list(args), "reason": "file_locked", "kind": "retried", "wait_s": LOCK_RETRY_S,
                "note": "A file was held by another program (often OneDrive syncing), so the step was tried again "
                        "after a short wait."}
    return None


def _name_check_pre(job_path, settings):
    from . import name_verify
    return name_verify.prepare(job_path, settings)


def _name_check_post(job_path):
    from . import name_verify
    return name_verify.finish(job_path)


_PRE = {"names": _name_check_pre}
_POST = {"names": _name_check_post}


def _log_tail_text(log, n=60):
    try:
        return "\n".join(open(log, encoding="utf-8", errors="replace").read().splitlines()[-n:])
    except OSError:
        return ""


def run_file(files, folder, run_id, ext):
    """Path of a run's log/progress file.  Runs recorded by older builds used the long name; read those too."""
    new = files.p(folder, run_stem(run_id) + ext)
    old = files.p(folder, run_id.replace(":", "_") + ext)
    return old if (not os.path.exists(new) and os.path.exists(old)) else new


def kill_tree(proc):
    """Stop a stage and everything it started (ffmpeg, LibreOffice).  On Windows terminate() ends only the top
    process and would leave a hung child running, so the whole tree is ended with taskkill."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    if proc.poll() is None:
        proc.kill()


def env_compute(env):
    return {"device": env.get("CRP_DEVICE"), "compute_type": env.get("CRP_COMPUTE_TYPE"),
            "cpu_threads": env.get("CRP_CPU_THREADS")}


POLL_S = 1.0      # how often a running stage is checked (tests make it short)
STALL_S = 3600.0  # a run whose log and progress have not changed for this long is stopped as stalled (M-5)


class Runner:
    """One worker thread; jobs queue up behind it.  publish(event) is called for every change."""

    def __init__(self, settings, publish=lambda e: None, on_finished=None):
        self.s = settings
        self.publish = publish
        self.on_finished = on_finished
        self.q = queue.Queue()
        self.current = None
        self.proc = None
        self._cancel = set()
        self._stalled = set()
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    # ---------------------------------------------------------------- public
    def recover_interrupted(self, job_paths):
        """Call at start-up: any run left 'running' by a previous engine is closed out."""
        for jp in job_paths:
            files = JobFiles(jp)
            for r in runs(files):
                if r.get("status") in ("running", "queued"):
                    alive = pid_alive(r.get("pid"))
                    append_jsonl(files.stages, {"run_id": r["run_id"], "status": "interrupted",
                                                "finished_at": now_iso(), "note":
                                                "engine stopped during this run" + (" (process still running)" if alive else "")})

    def enqueue(self, job_path, stage, run_by, extra_args=None, env=None):
        if stage in IN_PROCESS:
            raise ValueError("%s runs inside the engine, not as a pipeline command" % stage)
        if stage not in STAGES:
            raise ValueError("unknown stage %r" % stage)
        from .config import check_pipeline
        check_pipeline(self.s)
        files = JobFiles(job_path)
        job_id = files.pipeline_job()["job_id"]
        run_id = "%s:%s:%s" % (job_id, stage, time.strftime("%Y%m%d%H%M%S"))
        n = 1
        while any(r["run_id"] == run_id for r in runs(files)):
            n += 1
            run_id = "%s:%s:%s-%d" % (job_id, stage, time.strftime("%Y%m%d%H%M%S"), n)
        args = ARGS.get(stage, [stage]) + list(extra_args or [])
        rec = {"run_id": run_id, "job_id": job_id, "stage": stage, "status": "queued", "queued_at": now_iso(),
               "run_by": run_by, "command": ["crp.py", "<job.json>"] + args}
        append_jsonl(files.stages, rec)
        self.publish({"type": "stage_queued", "job_id": job_id, "stage": stage, "run_id": run_id})
        self.q.put((job_path, stage, run_id, run_by, args, env or {}))
        return run_id

    def compute(self):
        """The recognizer's device for the next run (settings, then detection; detection is cached)."""
        pref, threads = "auto", None
        try:
            from .workspace import get_workspace
            w = get_workspace(self.s)
            pref, threads = w.get("compute_device") or "auto", w.get("cpu_threads")
        except Exception:
            pass
        return compute.choose(self.s.pipeline_python, pref, threads)

    def cancel(self, run_id):
        self._cancel.add(run_id)
        if self.current == run_id and self.proc and self.proc.poll() is None:
            kill_tree(self.proc)

    # ---------------------------------------------------------------- worker
    def _loop(self):
        while True:
            item = self.q.get()
            try:
                with awake.keep_awake():                  # M-6: no standby while a stage runs
                    self._run(*item)
            except (Exception, SystemExit) as e:  # never let the worker die (a SystemExit would end the thread)
                self.publish({"type": "engine_error", "message": repr(e)})
                # a run that failed before it started must not stay "queued" forever
                try:
                    files = JobFiles(item[0])
                    open_run = next((r for r in runs(files) if r["run_id"] == item[2]), None)
                    if open_run and open_run.get("status") in ("queued", "running"):
                        detail = traceback.format_exc()
                        summary = friendly_failure(detail.splitlines())
                        log = files.p("logs", run_stem(item[2]) + ".log")
                        try:
                            os.makedirs(os.path.dirname(log), exist_ok=True)
                            with open(log, "a", encoding="utf-8") as lf:
                                lf.write("could not start this step:\n" + detail)
                        except OSError:
                            log = None
                        rec = {"run_id": item[2], "status": "failed", "finished_at": now_iso(), "exit": None,
                               "error_summary": summary, "error_tail": [summary]}
                        if log:
                            rec["error_log"] = os.path.relpath(log, files.dir)
                        append_jsonl(files.stages, rec)
                        self.publish({"type": "stage_failed", "job_id": files.pipeline_job()["job_id"], "stage": item[1],
                                      "run_id": item[2], "exit": None, "error_tail": [summary]})
                except Exception:
                    pass

    def _exec(self, cmd, env, log, files, job_id, stage, run_id, prog, t0, ih, attempt, plan):
        """One attempt of a stage as its own process.  Later attempts append to the same log."""
        with open(log, "w" if attempt == 1 else "a", encoding="utf-8") as lf:
            if attempt > 1:
                lf.write("\n--- attempt %d: %s ---\n" % (attempt, plan["note"] if plan else ""))
                lf.flush()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env,
                                         cwd=self.s.pipeline_dir, creationflags=flags)
            self.current = run_id
            # the device this attempt really uses (a retry after a graphics-card failure runs on the processor)
            rec = {"run_id": run_id, "status": "running", "pid": self.proc.pid, "compute": env_compute(env)}
            if attempt == 1:
                rec.update({"started_at": now_iso(), "started_ts": t0, "input_sha256": ih,
                            "log": os.path.relpath(log, files.dir), "compute": env_compute(env)})
                if stage == "transcribe":        # E-2: remember exactly which prompt this pass was given
                    sent = files.pipeline_job().get("asr_prompt") or ""
                    rec["asr_prompt_sha256"] = hashlib.sha256(sent.encode("utf-8")).hexdigest()
            append_jsonl(files.stages, rec)
            self.publish({"type": "stage_started", "job_id": job_id, "stage": stage, "run_id": run_id})
            last = None
            seen, changed_at = None, time.time()
            while self.proc.poll() is None:
                time.sleep(POLL_S)
                try:
                    p = read_json(prog) if os.path.exists(prog) else None
                except (ValueError, OSError):
                    p = None                                   # caught mid-write; read it next time
                if p and p != last:
                    last = p
                    self.publish({"type": "stage_progress", "job_id": job_id, "stage": stage, "run_id": run_id,
                                  "progress": p, "eta_s": eta(p, {"started_ts": t0})})
                try:
                    sig = (os.path.getsize(log), json.dumps(p, sort_keys=True) if p else None)
                except OSError:
                    sig = seen
                if sig != seen:
                    seen, changed_at = sig, time.time()
                elif time.time() - changed_at > STALL_S and run_id not in self._stalled:
                    self._stalled.add(run_id)                  # nothing written for too long: a hang, not slow work
                    lf.write("\n--- stopped: no output or progress for %d s ---\n" % STALL_S)
                    lf.flush()
                    kill_tree(self.proc)                       # the whole tree: a hung child must not live on
            code = self.proc.returncode
        tail = open(log, encoding="utf-8", errors="replace").read().splitlines()[-12:]
        return code, tail

    def _run(self, job_path, stage, run_id, run_by, args, env_extra):
        files = JobFiles(job_path)
        job_id = files.pipeline_job()["job_id"]
        if run_id in self._cancel:
            append_jsonl(files.stages, {"run_id": run_id, "status": "cancelled", "finished_at": now_iso()})
            return
        prog = files.p("progress", run_stem(run_id) + ".json")
        log = files.p("logs", run_stem(run_id) + ".log")
        os.makedirs(os.path.dirname(prog), exist_ok=True)
        os.makedirs(os.path.dirname(log), exist_ok=True)
        env = dict(os.environ, CRP_PROGRESS_FILE=prog, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        env.update(compute.env_for(self.compute()))      # E-4: graphics card when the recognizer can use one
        env.update(env_extra)
        ih = input_hash(files)
        t0 = time.time()
        attempt, plan, retries = 1, None, []
        skipped_pre = False
        while True:
            if stage in WORKER_STAGES:
                cmd = [self.s.pipeline_python, WORKER_STAGES[stage], job_path]
                env["CRP_PIPELINE_DIR"] = self.s.pipeline_dir
            else:
                cmd = [self.s.pipeline_python, self.s.crp, job_path] + args
            fault = faults.take(stage)                        # test mode only (M-5); None in normal use
            if fault:
                outs = stage_outputs(files, stage)
                target = _asr_cache(job_id) if stage == "transcribe" else (outs[0][0] if outs else None)
                cmd = faults.command(self.s.pipeline_python, fault, target)
            if attempt == 1 and stage in _PRE:
                try:
                    pre = _PRE[stage](job_path, self.s)
                except Exception as ex:
                    log_text = "could not prepare this step:\n" + traceback.format_exc()
                    open(log, "w", encoding="utf-8").write(log_text)
                    code, tail = 1, [str(ex)]
                    break
                if pre.get("skip"):                           # nothing to do: a finished step, with the reason
                    open(log, "w", encoding="utf-8").write(pre.get("note", "") + "\n")
                    append_jsonl(files.stages, {"run_id": run_id, "status": "running", "started_at": now_iso(),
                                                "started_ts": t0, "input_sha256": ih,
                                                "log": os.path.relpath(log, files.dir), "note": pre.get("note")})
                    code, tail = 0, []
                    skipped_pre = True
                    break
            code, tail = self._exec(cmd, env, log, files, job_id, stage, run_id, prog, t0, ih, attempt, plan)
            if code == 0 or run_id in self._cancel or run_id in self._stalled:
                break
            plan = plan_retry(stage, args, "\n".join(tail) + "\n" + _log_tail_text(log), job_id, attempt,
                              device=env.get("CRP_DEVICE"))
            if not plan:
                break
            retries.append(plan)
            args, attempt = plan["args"], attempt + 1
            env.update(plan.get("env") or {})
            if plan.get("wait_s"):                            # wait, but a cancel during the wait still wins
                end = time.time() + plan["wait_s"]
                while time.time() < end and run_id not in self._cancel:
                    time.sleep(min(0.2, plan["wait_s"]))
                if run_id in self._cancel:
                    break
            append_jsonl(files.stages, {"run_id": run_id, "retried": True, "attempts": attempt,
                                        "retry": {k: v for k, v in plan.items() if k != "args"}})
            audit.log(files, job_id, "stage_retry", reviewer=run_by, stage=stage, run_id=run_id, attempt=attempt,
                      reason=plan["reason"], note=plan["note"])
            self.publish({"type": "stage_retry", "job_id": job_id, "stage": stage, "run_id": run_id,
                          "note": plan["note"]})
        if code == 0 and stage in _POST and not skipped_pre and run_id not in self._cancel:
            try:
                _POST[stage](job_path)
            except Exception as ex:                          # an engine step that cannot finish is a failed step
                with open(log, "a", encoding="utf-8") as lf:
                    lf.write("\ncould not finish this step:\n" + traceback.format_exc())
                code, tail = 1, [str(ex)]
        bad_output = None
        if code == 0 and not skipped_pre and run_id not in self._cancel:
            bad_output = check_outputs(files, stage, t0)
            if bad_output:
                with open(log, "a", encoding="utf-8") as lf:
                    lf.write("\nthe step exited normally but its result cannot be used: %s\n" % bad_output)
                code = 1
        self.current, self.proc = None, None
        status = "cancelled" if run_id in self._cancel else ("done" if code == 0 else "failed")
        moved = quarantine_outputs(files, stage, t0) if status != "done" else []
        if moved:
            with open(log, "a", encoding="utf-8") as lf:
                lf.write("\nresult files this run left were set aside as incomplete: %s\n" % ", ".join(moved))
        fin = {"run_id": run_id, "status": status, "finished_at": now_iso(), "exit": code, "compute": env_compute(env),
               "duration_s": round(time.time() - t0, 1), "output_sha256": input_hash(files),
               "parts_sha256": parts_hash(files.parts_dir()) if os.path.isdir(files.parts_dir()) else None}
        if retries:
            last = retries[-1]
            fin["attention"] = last["note"] + (" It failed again." if status == "failed" else "")
            if status == "done" and last["kind"] == "degraded":
                fin["degraded"] = {"what": "pdf", "note": last["note"]}
        if status == "failed":
            if run_id in self._stalled:
                fin["error_summary"] = STALLED_MSG % max(1, round(STALL_S / 60))
            elif bad_output:
                fin["error_summary"] = BAD_OUTPUT_MSG
            else:
                fin["error_summary"] = friendly_failure(tail)      # what the app shows
            if moved:
                fin["set_aside"] = moved
            if retries and not bad_output and run_id not in self._stalled:
                fin["error_summary"] += " It was already tried again (%s) and failed the same way." % (
                    "with a smaller model" if retries[-1].get("reason") in ("out_of_memory", "model_load")
                    else "once more")
            fin["error_tail"] = [fin["error_summary"]]
            fin["error_log"] = os.path.relpath(log, files.dir)     # the full traceback is in this file
        append_jsonl(files.stages, fin)
        audit.log(files, job_id, "stage_run", reviewer=run_by, input_sha256=ih, stage=stage, run_id=run_id,
                  status=status, exit=code)
        self.publish({"type": "stage_" + ("finished" if status == "done" else status), "job_id": job_id,
                      "stage": stage, "run_id": run_id, "exit": code, "error_tail": fin.get("error_tail")})
        if self.on_finished:
            self.on_finished(job_path, stage, run_id, status)
