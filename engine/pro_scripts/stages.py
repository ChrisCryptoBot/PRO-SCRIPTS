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

from . import audit
from .parts import parts_hash
from .store import JobFiles, append_jsonl, now_iso, read_json, read_jsonl

# "draft" runs inside the engine (drafts.py), every other stage is `crp.py <job> <stage>`
STAGES = ["transcribe", "findcall", "gaps", "draft", "align", "recover", "speakers", "build"]
IN_PROCESS = {"draft"}
ARGS = {"findcall": ["findcall", "--json"]}
REFRESH_AFTER = {"findcall", "gaps", "recover", "speakers", "build", "align"}
LABEL = {"transcribe": "Transcription", "findcall": "Find the record", "gaps": "Skipped-speech sweep",
         "draft": "First draft (part files)", "align": "Line-to-audio alignment", "recover": "Inaudible recovery", "speakers": "Speaker check",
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
        by.get(s, {}).get("status") == "done" for s in ("align", "recover", "speakers", "build")
    ):
        by["draft"]["status"] = "done"
        by["draft"]["detail"] = "part files on disk"
    drafted_at = by.get("draft", {}).get("finished_at") if by.get("draft", {}).get("status") == "done" else None
    gaps_at = by.get("gaps", {}).get("finished_at") if by.get("gaps", {}).get("status") == "done" else None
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
        if r["stage"] == "draft" and drafted_at and gaps_at and drafted_at < gaps_at:
            r["stale"] = True
        if drafted_at and r["stage"] in ("align", "recover", "speakers", "build"):
            if stage_ts < drafted_at or (stage_ts == drafted_at and draft_idx > latest_idx.get(r["stage"], -1)):
                r["stale"] = True
        if record_changed_at and r["stage"] in ("gaps", "draft", "align", "recover", "speakers", "build"):
            if stage_ts and stage_ts < record_changed_at:
                r["stale"] = True
        if r["stage"] == "align" and align_meta and cur_parts is not None and align_meta.get("parts_sha256") != cur_parts:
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
    transcribed = os.path.exists(asr)
    body = pj.get("body_minutes") or [0, 9999]
    confirmed = not (body[0] == 0 and body[1] >= 9999)
    pd = files.parts_dir()
    texts = [open(f, encoding="utf-8-sig").read() for f in glob.glob(os.path.join(pd, "part*.txt"))]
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
    (r"PermissionError|Access is denied|being used by another process",
     "Windows would not let this step read or write a file. Close any program that has the file open and try again."),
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


def run_file(files, folder, run_id, ext):
    """Path of a run's log/progress file.  Runs recorded by older builds used the long name; read those too."""
    new = files.p(folder, run_stem(run_id) + ext)
    old = files.p(folder, run_id.replace(":", "_") + ext)
    return old if (not os.path.exists(new) and os.path.exists(old)) else new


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

    def cancel(self, run_id):
        self._cancel.add(run_id)
        if self.current == run_id and self.proc and self.proc.poll() is None:
            self.proc.terminate()

    # ---------------------------------------------------------------- worker
    def _loop(self):
        while True:
            item = self.q.get()
            try:
                self._run(*item)
            except Exception as e:  # never let the worker die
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
        env.update(env_extra)
        cmd = [self.s.pipeline_python, self.s.crp, job_path] + args
        ih = input_hash(files)
        t0 = time.time()
        with open(log, "w", encoding="utf-8") as lf:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env,
                                         cwd=self.s.pipeline_dir, creationflags=flags)
            self.current = run_id
            append_jsonl(files.stages, {"run_id": run_id, "status": "running", "started_at": now_iso(),
                                        "started_ts": t0, "pid": self.proc.pid, "input_sha256": ih,
                                        "log": os.path.relpath(log, files.dir)})
            self.publish({"type": "stage_started", "job_id": job_id, "stage": stage, "run_id": run_id})
            last = None
            while self.proc.poll() is None:
                time.sleep(1.0)
                p = read_json(prog) if os.path.exists(prog) else None
                if p and p != last:
                    last = p
                    self.publish({"type": "stage_progress", "job_id": job_id, "stage": stage, "run_id": run_id,
                                  "progress": p, "eta_s": eta(p, {"started_ts": t0})})
            code = self.proc.returncode
        self.current, self.proc = None, None
        status = "cancelled" if run_id in self._cancel else ("done" if code == 0 else "failed")
        tail = open(log, encoding="utf-8", errors="replace").read().splitlines()[-12:]
        fin = {"run_id": run_id, "status": status, "finished_at": now_iso(), "exit": code,
               "duration_s": round(time.time() - t0, 1), "output_sha256": input_hash(files),
               "parts_sha256": parts_hash(files.parts_dir()) if os.path.isdir(files.parts_dir()) else None}
        if status == "failed":
            fin["error_summary"] = friendly_failure(tail)          # what the app shows
            fin["error_tail"] = [fin["error_summary"]]
            fin["error_log"] = os.path.relpath(log, files.dir)     # the full traceback is in this file
        append_jsonl(files.stages, fin)
        audit.log(files, job_id, "stage_run", reviewer=run_by, input_sha256=ih, stage=stage, run_id=run_id,
                  status=status, exit=code)
        self.publish({"type": "stage_" + ("finished" if status == "done" else status), "job_id": job_id,
                      "stage": stage, "run_id": run_id, "exit": code, "error_tail": fin.get("error_tail")})
        if self.on_finished:
            self.on_finished(job_path, stage, run_id, status)
