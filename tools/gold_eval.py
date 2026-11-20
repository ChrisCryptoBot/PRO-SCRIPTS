"""Gold-set harness (M-8): run the unattended chain on every gold hearing, score the machine's draft against the
person-verified transcript, log the run, and fail when a release-target measure got worse (PRODUCTION_READINESS.md
sections 6.2 to 6.4).

    <app venv python> tools/gold_eval.py <gold_dir> [--model medium.en] [--log FILE] [--no-log] [--keep]
    <app venv python> tools/gold_eval.py <gold_dir> --rescore <run folder>      (score saved snapshots again, fast)

<gold_dir> holds one folder per hearing.  It is a path argument on purpose: real hearings and their verified
transcripts stay on this PC, OUTSIDE the repository.  Only fictional hearings may be kept in the repo
(make them with  tools/make_synthetic_hearing.py --gold <dir>).  Each hearing folder:

    gold.json       {"case": "State v. First Last, Cause No. 123-A", "cause": "123-A", "hearing_type": "...",
                     "hearing_date": "YYYY-MM-DD", "audio": "hearing.wav", "reference": "reference.txt",
                     "expected_names": [...], "speakers": {"C": "Judge", "M": "Marisol Reyes", ...},
                     "record": [start_s, end_s] (the verified record window; optional),
                     "verified_by": "...", "verified_on": "YYYY-MM-DD"}
    reference.txt   the verified transcript, one turn per line "CODE: text"; "(inaudible)" where truly inaudible
    hearing.wav     the recording (any type the app takes)

What it does, per hearing, in an ISOLATED engine it starts itself (its own port and scratch folders; the real
court-reporting folder for the pipeline and builder; it never touches your running engine or your jobs):
  1. makes a job the way the watch folder does (expected names, automatic chain on) and starts transcription with
     --model;  2. lets the chain run to the record decision;  3. confirms the record as a person would: the machine's
  proposal when it is within 3 s (start) / 5 s (end) of the verified window, otherwise the verified window (the draft
  is then made again for it);  4. lets the chain finish (sweep, recovery, name check at the audio);  5. snapshots the
  machine draft BEFORE any review decision, the review items, the stage log and the job's metrics, and scores it.

The run is appended to the results log (default <gold_dir>/gold_results.jsonl) with the date, the commit, model and
pipeline versions and every score, and compared with the last run that passed on the same set.  Exit codes:
0 = no gated measure got worse (or this is the first run: it becomes the baseline);  1 = a gated measure got worse
(the change fails, section 6.4);  2 = a hearing could not be run or scored (fix that first; nothing is compared).
Review time per audio hour needs a person and is not measured here.
"""
import argparse
import atexit
import datetime as dt
import glob
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ENGINE = os.path.join(APP, "engine")
sys.path.insert(0, ENGINE)

from pro_scripts import gold  # noqa: E402

WHO = "Gold Harness"


# --------------------------------------------------------------------------- the set
def hearings(gold_dir):
    out = []
    for d in sorted(glob.glob(os.path.join(gold_dir, "*", "gold.json"))):
        hd = os.path.dirname(d)
        g = json.load(open(d, encoding="utf-8-sig"))
        g["_dir"], g["_name"] = hd, os.path.basename(hd)
        g["_reference"] = open(os.path.join(hd, g.get("reference") or "reference.txt"), encoding="utf-8-sig").read()
        out.append(g)
    return out


def set_id(hs):
    h = hashlib.sha256()
    for g in hs:
        h.update(g["_name"].encode() + b"\0" + g["_reference"].encode("utf-8") + b"\0")
        a = os.path.join(g["_dir"], g.get("audio") or "hearing.wav")
        h.update(str(os.path.getsize(a) if os.path.exists(a) else -1).encode())
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------- versions
def _git(*args):
    try:
        return subprocess.run(["git", "-C", APP] + list(args), capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def versions(settings, model):
    v = {"commit": _git("rev-parse", "--short", "HEAD") or None,
         "dirty": bool(_git("status", "--porcelain", "--untracked-files=no")), "transcribe_model": model}
    h = hashlib.sha256()
    for p in sorted(glob.glob(os.path.join(settings.pipeline_dir, "*.py"))):
        h.update(open(p, "rb").read())
    v["pipeline_sha"] = h.hexdigest()[:12]
    try:
        out = subprocess.run([settings.pipeline_python, "-c",
                              "import faster_whisper, ctranslate2; print(faster_whisper.__version__, "
                              "ctranslate2.__version__)"], capture_output=True, text=True, timeout=120).stdout.split()
        v["faster_whisper"], v["ctranslate2"] = (out + [None, None])[:2]
    except (OSError, subprocess.SubprocessError):
        v["faster_whisper"] = v["ctranslate2"] = None
    return v


# --------------------------------------------------------------------------- an isolated engine
def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _kill_with_parent(proc):
    """Windows: put the isolated engine in a job object that ends it, and every stage it starts, when this harness
    process ends for ANY reason (a hard kill skips `finally` and `atexit`; without this the engine kept running and
    kept starting pipeline stages).  Returns the job handle (keep it referenced), or None where it cannot be done."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount",
                                                      "OtherOperationCount", "ReadTransferCount",
                                                      "WriteTransferCount", "OtherTransferCount")]

        class _Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", _Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000           # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(wintypes.HANDLE(job))
            return None
        h = k32.OpenProcess(0x0001 | 0x0100, False, proc.pid)   # PROCESS_TERMINATE | PROCESS_SET_QUOTA
        ok = bool(h) and bool(k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(h)))
        if h:
            k32.CloseHandle(wintypes.HANDLE(h))
        if not ok:
            k32.CloseHandle(wintypes.HANDLE(job))
            return None
        return job                                               # the OS closes it when this process ends
    except Exception:
        return None


class Engine:
    def __init__(self, settings, work, port=None, device=None, cpu_threads=None):
        import httpx
        self.port = port or _free_port()
        self.api = "http://127.0.0.1:%d/api" % self.port
        cfg = {"court_reporting_root": settings.court_reporting_root, "pipeline_python": settings.pipeline_python,
               "jobs_root": os.path.join(work, "jobs"), "data_root": os.path.join(work, "data"),
               "delivery_dir": os.path.join(work, "out"), "index_db": os.path.join(work, "index.sqlite")}
        sp = os.path.join(work, "settings.json")
        json.dump(cfg, open(sp, "w", encoding="utf-8"), indent=1)
        env = dict(os.environ, PRO_SCRIPTS_SETTINGS=sp, PRO_SCRIPTS_PORT=str(self.port), PRO_SCRIPTS_SERVE_WEB="0",
                   PYTHONUNBUFFERED="1")
        env.pop("PRO_SCRIPTS_FAULT_MODE", None)
        if device:                                        # E-4 benchmarks: force the processor or the card
            env["PRO_SCRIPTS_COMPUTE_DEVICE"] = device
        if cpu_threads:
            env["PRO_SCRIPTS_CPU_THREADS"] = str(cpu_threads)
        self.log = open(os.path.join(work, "engine.log"), "w", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, "-m", "pro_scripts.app"], cwd=ENGINE, env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        self._stopped = False
        self._job = _kill_with_parent(self.proc)             # a hard kill of this harness still ends the engine
        atexit.register(self.stop)                           # a normal exit or an uncaught error ends it too
        self.c = httpx.Client(timeout=120)
        for _ in range(120):
            if self.proc.poll() is not None:
                raise RuntimeError("the isolated engine stopped while starting; see %s" % self.log.name)
            try:
                if self.c.get(self.api + "/health").status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.5)
        raise RuntimeError("the isolated engine did not start")

    def call(self, method, path, **kw):
        r = self.c.request(method, self.api + path, **kw)
        if r.status_code >= 400:
            raise RuntimeError("%s %s -> %d %s" % (method, path, r.status_code, r.text[:300]))
        return r.json()

    def stop(self):
        """End the isolated engine AND every stage it started (terminate() alone ends only the engine on Windows,
        and a running chain then keeps going).  Our own child's tree only; safe to call more than once."""
        if getattr(self, "_stopped", False):
            return
        self._stopped = True
        from pro_scripts import stages
        try:
            stages.kill_tree(self.proc)
            self.proc.wait(timeout=30)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            self.log.close()
        except Exception:
            pass


def wait_chain(e, job, timeout):
    t0, calm, last = time.time(), 0, None
    while time.time() - t0 < timeout:
        st = e.call("GET", "/jobs/%s/chain" % job)
        runs = e.call("GET", "/jobs/%s/stages" % job)["runs"]
        if st["state"] == "halted":
            raise RuntimeError("the chain halted: %s" % st["message"])
        busy = any(r.get("status") in ("queued", "running") for r in runs)
        sig = (st["state"], st.get("stage"), len(runs))
        if not busy and st["state"] not in ("running", "idle") and sig == last:
            calm += 1
            if calm >= 3:
                return st
        else:
            calm = 0
        last = sig
        time.sleep(2)
    raise RuntimeError("timed out waiting for the chain")


# --------------------------------------------------------------------------- one hearing
def run_hearing(e, g, stamp, model, timeout, prompt_off=False):
    name = g["_name"]
    audio = os.path.join(g["_dir"], g.get("audio") or "hearing.wav")
    fields = {"title": g.get("title") or name, "case_surname": "gold%s %s" % (stamp, name), "case_title": g["case"],
              "cause": g.get("cause") or "", "hearing_type": g.get("hearing_type") or "HEARING",
              "hearing_date": g.get("hearing_date") or "", "audio_path": audio,
              "expected_names": g.get("expected_names") or [], "auto_pipeline": True, "format_profile": "none"}
    summ = e.call("POST", "/jobs", json={"who": WHO, "fields": fields})
    job, job_path = summ["job_id"], summ["job_path"]
    if prompt_off:
        # E-2 measurement (task 3): the same names, but the recognizer is given no prompt; the engine reads the
        # prompt from the job's files when transcription starts, and nothing is running on this job yet
        from pro_scripts import names_prompt
        names_prompt.set_prompt_enabled(job_path, False, who=WHO)
    t0 = time.time()
    e.call("POST", "/jobs/%s/stages/transcribe" % job, json={"who": WHO, "args": ["--model", model]})
    st = wait_chain(e, job, timeout)
    rec = next((i for i in e.call("GET", "/jobs/%s/items" % job)["items"] if i["kind"] == "record"), None)
    prop = (rec or {}).get("proposal") or {}
    want = g.get("record")
    if g.get("no_case_call"):
        # a slice cut from inside a hearing has no case call: the person confirms the whole clip (or the given
        # window); the record search is not scored for it
        if not want:                                       # the whole clip; an open end would read as unconfirmed
            cut = g.get("cut") or {}
            end = (cut.get("to_s") - cut.get("from_s")) if cut.get("to_s") is not None else None
            if end is None:
                end = e.call("GET", "/jobs/%s" % job).get("duration_s")
            if not end:
                raise RuntimeError("the clip's length is unknown, so its record window cannot be confirmed")
            want = [0.0, round(float(end), 2)]
        prop = {}
    record = {"scored": not g.get("no_case_call"), "proposed": prop.get("start") is not None, "proposal": [prop.get("start"), prop.get("end")],
              "verified": want, "problem": ((rec or {}).get("evidence") or {}).get("problem"), "redrafted": False}
    if want and prop.get("start") is not None:
        record["start_error_s"] = round(abs(prop["start"] - want[0]), 2)
        if prop.get("end") is not None and want[1] is not None:
            record["end_error_s"] = round(abs(prop["end"] - want[1]), 2)
    close = (not g.get("no_case_call")) and prop.get("start") is not None and (not want or (
        record.get("start_error_s", 0) <= 3.0 and record.get("end_error_s", 0) <= 5.0))
    if close:
        e.call("POST", "/jobs/%s/items/%s/decide" % (job, rec["id"]), json={"who": WHO, "action": "accept"})
    elif want:
        e.call("POST", "/jobs/%s/record" % job, json={"who": WHO, "start": want[0], "end": want[1]})
        st = e.call("GET", "/jobs/%s/chain" % job)
        if st.get("action") == "redraft":                    # what a person does in the Workspace: draft again
            e.call("POST", "/jobs/%s/stages/draft" % job, json={"who": WHO, "args": ["--overwrite"]})
            e.call("POST", "/jobs/%s/auto-transcribe" % job, json={"who": WHO})
            record["redrafted"] = True
            e.call("POST", "/jobs/%s/chain/refresh" % job, json={"who": WHO})
    else:
        raise RuntimeError("no record start was proposed and gold.json gives none to confirm")
    st = wait_chain(e, job, timeout)
    machine_s = round(time.time() - t0, 1)
    lines = e.call("GET", "/jobs/%s/lines" % job)["lines"]
    pages = e.call("GET", "/jobs/%s/pages" % job)
    times = {}
    for pg in pages["pages"]:
        for ln in pg["lines"]:
            if ln.get("src") and ln.get("start") is not None:
                a, b = times.get(ln["src"], (ln["start"], ln["end"]))
                times[ln["src"]] = (min(a, ln["start"]), max(b, ln["end"]))
    pj = json.load(open(job_path, encoding="utf-8-sig"))
    snap = {"hearing": name, "job_id": job, "chain": st, "record": record, "machine_wall_s": machine_s,
            "prompt_off": bool(prompt_off),
            "lines": [{"id": x["id"], "code": x["code"], "text": x["text"],
                       "start": times.get(x["id"], (None, None))[0], "end": times.get(x["id"], (None, None))[1]}
                      for x in lines],
            "alignment": pages.get("alignment"),
            "items": (itm := e.call("GET", "/jobs/%s/items" % job))["items"],
            "speaker_meta": itm.get("speaker_meta"),            # which voices the speaker check learned, self-test
            "speakers": {"names": (pj.get("speakers") or {}).get("names") or {}, "labels": pj.get("labels") or {}},
            "runs": [{k: r.get(k) for k in ("stage", "status", "duration_s", "command", "run_by", "attention",
                                            "compute", "asr_prompt_sha256")}
                     for r in e.call("GET", "/jobs/%s/stages" % job)["runs"]],
            "metrics": e.call("GET", "/jobs/%s/metrics" % job),
            "name_check": (e.call("GET", "/jobs/%s/expected-names" % job) or {}).get("audio_check"),
            "gold": {k: v for k, v in g.items() if not k.startswith("_")}, "reference": g["_reference"]}
    return snap


def score_snapshot(snap):
    g = snap["gold"]
    smap = gold.speaker_map(snap["speakers"]["names"], snap["speakers"]["labels"], g.get("speakers") or {})
    s = gold.score_hearing(snap["reference"], snap["lines"], snap["items"], g.get("expected_names") or [], smap)
    s["hearing"] = snap["hearing"]
    s["speaker_map"] = smap
    s["record"] = rec = snap["record"]
    if rec.get("scored") is False:                         # a slice with no case call: nothing to find
        s["records_missed"] = None
        return _finish_score(s, snap)
    # the record start counts as found only when the machine proposed it within 3 s (end within 5 s) of the verified
    # window; the harness confirms the verified window either way, so this is what catches a broken record search
    found = rec.get("proposed") and (not rec.get("verified") or (
        (rec.get("start_error_s") or 0) <= 3.0 and (rec.get("end_error_s") or 0) <= 5.0))
    s["records_missed"] = 0 if found else 1
    return _finish_score(s, snap)


def _finish_score(s, snap):
    s["chain_state"] = (snap.get("chain") or {}).get("state")
    s["alignment"] = snap.get("alignment")
    mach = (snap.get("metrics") or {}).get("machine") or {}
    s["real_time_factor"] = mach.get("real_time_factor")
    s["audio_minutes"] = (snap.get("metrics") or {}).get("audio_minutes")
    s["review_minutes_per_audio_hour"] = None                  # needs a person (pilot), not measured here
    return s


def _compute_used(snaps):
    """Where the recognizer actually ran, from the transcription run of each snapshot."""
    seen = {}
    for sn in snaps:
        for r in sn.get("runs") or []:
            if r.get("stage") == "transcribe" and r.get("compute"):
                seen[json.dumps(r["compute"], sort_keys=True)] = r["compute"]
    return list(seen.values())


# --------------------------------------------------------------------------- the log and the rule
def last_passing(log, sid):
    best = None
    if os.path.exists(log):
        for ln in open(log, encoding="utf-8"):
            if ln.strip():
                row = json.loads(ln)
                if row.get("set") == sid and row.get("passed"):
                    best = row
    return best


def report(row, regs, base):
    a = row["aggregate"]
    print("\nGOLD SET %s  (%d hearings)  commit %s%s  model %s" % (
        row["set"], a["hearings"], row["versions"].get("commit"), " (uncommitted changes)" if row["versions"].get(
            "dirty") else "", row["versions"].get("transcribe_model")))
    print("  %-34s %10s %10s" % ("measure", "this run", "baseline"))
    keys = ["wer", "missed_speech", "records_missed", "undetected_omissions", "omission_flag_recall", "flag_precision", "flag_recall",
            "inaudible_false_positives", "inaudible_written_over", "inaudible_false_negatives", "inaudible_recovery_rate", "name_accuracy",
            "name_accuracy_checked", "speaker_accuracy", "speaker_accuracy_checked", "speaker_accuracy_identified",
            "real_time_factor"]
    gated = {k for k, _b, _t in gold.GATED}
    for k in keys:
        b = (base or {}).get("aggregate", {}).get(k) if base else None
        print("  %-34s %10s %10s%s" % (k + (" *" if k in gated else ""), a.get(k), "-" if base is None else b,
                                       "   WORSE" if any(r["metric"] == k for r in regs) else ""))
    for h in row["hearings"]:
        print("  - %-10s wer %s | missed %s | omissions %s (flagged %s) | flags %s (real %s) | names %s->%s | "
              "speakers %s->%s | record %s" % (
                  h["hearing"], h["wer"], h["missed_speech"], h["omissions"], h["omissions_flagged"], h["flags"],
                  h["flags_real"], h["name_accuracy"], h["name_accuracy_checked"], h["speaker_accuracy"],
                  h["speaker_accuracy_checked"],
                  "not scored (slice, no case call)" if h["record"].get("scored") is False else
                  "proposed" if h["record"]["proposed"] else "NOT proposed (%s)" % h["record"].get("problem")))
    print("  (* = gated: section 6.3 release targets plus word error rate and record finding; tolerances %s)" % (
        "off (--strict)" if row.get("strict") else ", ".join("%s %s" % (k, t) for k, _b, t in gold.GATED if t)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("gold_dir")
    ap.add_argument("--model", default="medium.en")
    ap.add_argument("--log")
    ap.add_argument("--no-log", action="store_true")
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder and the recognizer caches")
    ap.add_argument("--rescore", help="score the snapshots in this run folder again instead of running the chain")
    ap.add_argument("--timeout", type=float, default=7200, help="seconds per hearing")
    ap.add_argument("--port", type=int)
    ap.add_argument("--strict", action="store_true", help="no tolerance: any worse gated measure fails")
    ap.add_argument("--device", choices=("auto", "cpu", "cuda"), help="where the recognizer runs (default: auto)")
    ap.add_argument("--only", help="comma-separated hearing folder names to run (default: all)")
    ap.add_argument("--cpu-threads", type=int, help="recognizer threads on the processor (default 4)")
    ap.add_argument("--prompt-off", action="store_true",
                    help="transcribe with no recognizer prompt (same names) to measure the prompt; never logged")
    ap.add_argument("--include-unverified", action="store_true",
                    help="also run hearings whose gold.json says verified: false (for trying things out only)")
    o = ap.parse_args(argv)
    if o.prompt_off and not o.no_log:
        print("--prompt-off: not logged (a prompt-off run must never become the baseline)")
        o.no_log = True
    from pro_scripts.config import load_settings
    settings = load_settings()
    hs = hearings(o.gold_dir)
    if o.only:
        hs = [g for g in hs if g["_name"] in o.only.split(",")]
    unverified = [g["_name"] for g in hs if g.get("verified") is False]
    if unverified and not o.include_unverified:
        # a reference a person has not finished checking would teach the wrong answer (an unchecked "(inaudible)"
        # punishes the machine for hearing the words); it stays out until gold.json says "verified": true
        print("skipping (not yet verified by a person): %s" % ", ".join(unverified))
        hs = [g for g in hs if g.get("verified") is not False]
    if not hs:
        print("no hearings (folders with gold.json) in %s" % o.gold_dir)
        return 2
    sid = set_id(hs)
    log = o.log or os.path.join(o.gold_dir, "gold_results.jsonl")
    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
    snaps, problems = [], []
    if o.rescore:
        for p in sorted(glob.glob(os.path.join(o.rescore, "*.json"))):
            snaps.append(json.load(open(p, encoding="utf-8")))
        model = (snaps[0]["runs"][0]["command"] if snaps else ["?"])
        model = model[model.index("--model") + 1] if "--model" in model else o.model
        run_dir = o.rescore
    else:
        model = o.model
        work = tempfile.mkdtemp(prefix="ps_gold_")
        run_dir = os.path.join(os.path.dirname(os.path.abspath(log)), "gold_runs", stamp)
        os.makedirs(run_dir, exist_ok=True)
        print("isolated engine in %s; snapshots in %s" % (work, run_dir))
        e = Engine(settings, work, o.port, o.device, o.cpu_threads)
        from pro_scripts import awake
        guard = awake.keep_awake()                       # M-6: a sleeping PC would stall every hearing
        guard.__enter__()
        try:
            for g in hs:
                t0 = time.time()
                print("[%s] running ..." % g["_name"], flush=True)
                try:
                    snap = run_hearing(e, g, stamp, model, o.timeout, prompt_off=o.prompt_off)
                except Exception as ex:
                    problems.append("%s: %s" % (g["_name"], ex))
                    print("[%s] FAILED: %s" % (g["_name"], ex), flush=True)
                    continue
                json.dump(snap, open(os.path.join(run_dir, g["_name"] + ".json"), "w", encoding="utf-8"), indent=1)
                snaps.append(snap)
                print("[%s] done in %.0f s (chain: %s)" % (g["_name"], time.time() - t0, snap["chain"]["state"]),
                      flush=True)
        finally:
            guard.__exit__(None, None, None)
            e.stop()
            if not o.keep:
                cache = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache")
                for d in glob.glob(os.path.join(cache, "gold%s_*" % stamp)):   # only this run's own jobs
                    shutil.rmtree(d, ignore_errors=True)
                shutil.rmtree(work, ignore_errors=True)
    try:
        per = [score_snapshot(s) for s in snaps]
    except Exception as ex:
        problems.append("scoring failed: %r" % ex)
        per = []
    if problems or len(per) != len(hs):
        print("\nNOT SCORED: %s" % ("; ".join(problems) or "some hearings have no snapshot"))
        return 2
    agg = gold.aggregate(per)
    base = last_passing(log, sid)
    regs = gold.regressions(base["aggregate"], agg, strict=o.strict) if base else []
    row = {"run_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "set": sid,
           "gold_dir_name": os.path.basename(os.path.abspath(o.gold_dir)), "versions": dict(
               versions(settings, model), compute=_compute_used(snaps),
               prompt_off=any(sn.get("prompt_off") for sn in snaps)),
           "rescored_from": os.path.basename(os.path.abspath(o.rescore)) if o.rescore else None,
           "run_dir": run_dir, "aggregate": agg, "hearings": per, "baseline_run_at": base and base["run_at"],
           "regressions": regs, "passed": not regs, "strict": bool(o.strict)}
    report(row, regs, base)
    if not o.no_log:
        os.makedirs(os.path.dirname(os.path.abspath(log)), exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        print("logged to %s" % log)
    if regs:
        print("\nFAIL: %s got worse than the last passing run (%s)." % (
            ", ".join("%s %s -> %s" % (r["metric"], r["before"], r["after"]) for r in regs), base["run_at"]))
        return 1
    print("\nPASS" + ("" if base else " (first run on this set: it is the baseline)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
