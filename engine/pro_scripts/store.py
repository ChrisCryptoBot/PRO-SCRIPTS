"""File store.  The files are the record; anything else (SQLite index) is rebuilt from them.

Per job (inside the job folder, next to job.json):
    pro_scripts/job.record.json     app-level job fields (title, client, deadline, rush, assignee, rate...)
    pro_scripts/review_items.json   every review item and its decision state
    pro_scripts/stages.jsonl        one line per stage run (who, when, command, input hash, exit)
    pro_scripts/audit.jsonl         append-only: every proposal and every decision
    pro_scripts/snapshots/          part-file copies taken before each write
    pro_scripts/deliverables/vN/    versioned builds
Workspace (data_root): workspace.json, members.json, clients.json, jobs.json (registry), invoices/
"""
import datetime as _dt
import json
import os
import tempfile
import threading
import time

_lock = threading.RLock()


def _retry_in_use(fn, tries=40, wait=0.05):
    """Windows refuses to open a file for the instant another thread is replacing it (and OneDrive or an antivirus
    can hold one briefly).  Try again for up to ~2 s before giving up loudly."""
    for i in range(tries):
        try:
            return fn()
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait)


def now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def atomic_write_text(path, text):
    """Write to a temp file in the same folder, then rename: a crash never leaves half a file."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _retry_in_use(lambda: os.replace(tmp, path))
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def write_json(path, obj):
    atomic_write_text(path, json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def read_text(path, encoding="utf-8-sig"):
    """Whole file as text, retrying the moment Windows refuses it because another thread is replacing it."""
    def _read():
        with open(path, encoding=encoding) as f:
            return f.read()
    return _retry_in_use(_read)


def read_json(path, default=None):
    if not os.path.exists(path):
        return default

    def _read():
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    try:
        return _retry_in_use(_read)
    except FileNotFoundError:
        return default                   # moved or replaced between the check and the open: as if it were not there


def append_jsonl(path, obj):
    with _lock:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    for ln in open(path, encoding="utf-8"):
        ln = ln.strip()
        if ln:
            out.append(json.loads(ln))
    return out


class JobFiles:
    """Paths for one job.  `job_path` is the job.json the pipeline uses."""

    def __init__(self, job_path):
        self.job_path = os.path.abspath(job_path)
        self.dir = os.path.dirname(self.job_path)
        self.ps = os.path.join(self.dir, "pro_scripts")

    def p(self, *parts):
        return os.path.join(self.ps, *parts)

    @property
    def record(self):
        return self.p("job.record.json")

    @property
    def items(self):
        return self.p("review_items.json")

    @property
    def spelling_candidates(self):
        return self.p("spelling_candidates.json")

    @property
    def stages(self):
        return self.p("stages.jsonl")

    @property
    def audit(self):
        return self.p("audit.jsonl")

    @property
    def snapshots(self):
        return self.p("snapshots")

    @property
    def deliverables(self):
        return self.p("deliverables")

    def pipeline_job(self):
        return read_json(self.job_path)

    def parts_dir(self):
        return self.pipeline_job().get("parts_dir") or os.path.join(self.dir, "parts")

    def work_dir(self):
        return self.pipeline_job().get("work_dir") or os.path.join(self.dir, "work")

    def review_dir(self):
        return self.pipeline_job().get("review_dir") or os.path.join(self.dir, "review")
