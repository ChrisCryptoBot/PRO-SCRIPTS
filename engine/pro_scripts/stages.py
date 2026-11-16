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
import subprocess
import threading
import time

from . import audit
from .parts import parts_hash
from .store import JobFiles, append_jsonl, now_iso, read_json, read_jsonl

STAGES = ["transcribe", "findcall", "gaps", "align", "recover", "speakers", "build"]
ARGS = {"findcall": ["findcall", "--json"]}
REFRESH_AFTER = {"findcall", "gaps", "recover", "speakers", "build", "align"}
LABEL = {"transcribe": "Transcription", "findcall": "Find the record", "gaps": "Skipped-speech sweep",
         "align": "Line-to-audio alignment", "recover": "Inaudible recovery", "speakers": "Speaker check",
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
    latest = {}
    for r in runs(files):
        latest[r["stage"]] = r
    out = []
    for st in STAGES:
        r = dict(latest.get(st) or {"stage": st, "status": "not_started"})
        r["label"] = LABEL[st]
        if r.get("status") == "running":
            prog = read_json(files.p("progress", r["run_id"].replace(":", "_") + ".json"))
            if prog:
                r["progress"] = prog
                r["eta_s"] = eta(prog, r)
        out.append(r)
    return out


def eta(prog, run):
    done, total = prog.get("done") or 0, prog.get("total") or 0
    if not total or done <= 0:
        return None
    if prog.get("unit") == "seconds" and prog.get("window_s"):
        return round((total - done) / 240.0 * prog["window_s"])
    started = run.get("started_ts") or prog["ts"]
    rate = (prog["ts"] - started) / max(1e-6, done)
    return round(rate * (total - done))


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
        if stage not in STAGES:
            raise ValueError("unknown stage %r" % stage)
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

    def _run(self, job_path, stage, run_id, run_by, args, env_extra):
        files = JobFiles(job_path)
        job_id = files.pipeline_job()["job_id"]
        if run_id in self._cancel:
            append_jsonl(files.stages, {"run_id": run_id, "status": "cancelled", "finished_at": now_iso()})
            return
        safe = run_id.replace(":", "_")
        prog = files.p("progress", safe + ".json")
        log = files.p("logs", safe + ".log")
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
               "duration_s": round(time.time() - t0, 1), "output_sha256": input_hash(files)}
        if status == "failed":
            fin["error_tail"] = tail
        append_jsonl(files.stages, fin)
        audit.log(files, job_id, "stage_run", reviewer=run_by, input_sha256=ih, stage=stage, run_id=run_id,
                  status=status, exit=code)
        self.publish({"type": "stage_" + ("finished" if status == "done" else status), "job_id": job_id,
                      "stage": stage, "run_id": run_id, "exit": code, "error_tail": fin.get("error_tail")})
        if self.on_finished:
            self.on_finished(job_path, stage, run_id, status)
