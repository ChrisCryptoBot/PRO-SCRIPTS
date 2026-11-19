"""Engine service (FastAPI).  Local-first: binds to 127.0.0.1 only.

    <app venv python> -m pro_scripts.app            (from PRO_SCRIPTS_APP\\engine)

Every write names the person ("who").  Machine output is only ever a proposal; the only routes that
change a transcript are the decision and edit routes, and both go through apply.apply_decision().
"""
import asyncio
import json
import os
import re
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel

from . import __version__, audio, audit, chain, drafts, exports, frontmatter, inbox, indexspec, items as items_mod, jobs, metrics, name_verify, names_prompt, smart_draft, undrafted, workspace
from .apply import Conflict
from .config import APP_DIR, BuilderNotFoundError, PipelineNotFoundError, load_settings
from .pages import render_pages
from .parts import read_parts
from .stages import STAGES, Runner, readiness, run_file, runs, stage_table
from .store import JobFiles, append_jsonl, now_iso, read_json, write_json

S = load_settings()
REG = jobs.Registry(S)


@asynccontextmanager
async def _lifespan(_app):
    BROKER.loop = asyncio.get_running_loop()
    RUNNER.recover_interrupted([j["path"] for j in REG.all().values() if os.path.exists(j["path"])])
    INBOX.start()                      # E-1: does nothing until a person turns the watch folder on
    yield
    INBOX.stop()


app = FastAPI(title="Pro Scripts engine", version=__version__, lifespan=_lifespan)

# The engine holds confidential court material and only ever serves this PC.  A web page can still make a
# browser send requests to 127.0.0.1 under ITS OWN host name (DNS rebinding), so only local names are served.
_ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]", "testserver"] + [
    h.strip() for h in os.environ.get("PRO_SCRIPTS_ALLOWED_HOSTS", "").split(",") if h.strip()]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_ALLOWED_HOSTS)


@app.middleware("http")
async def _no_store(request: Request, call_next):
    """Job state changes constantly (stages, decisions): API answers must never come from a cache.
    Audio and clips are immutable for a given URL and may be cached."""
    resp = await call_next(request)
    path = request.url.path
    if path.startswith("/api/") and not (path.endswith("/audio") or path.endswith("/clip") or "/deliverables/" in path):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# --------------------------------------------------------------------------- events (SSE)
class Broker:
    def __init__(self):
        self.subs = set()
        self.loop = None
        self.lock = threading.Lock()
        self.recent = []

    def publish(self, ev):
        self.recent = (self.recent + [ev])[-200:]
        if not self.loop:
            return
        for q in list(self.subs):
            self.loop.call_soon_threadsafe(q.put_nowait, ev)


BROKER = Broker()
_pending_builds = {}      # run_id -> (version, vdir, who)
_align_queued = set()     # job paths with an align already waiting


def _on_finished(job_path, stage, run_id, status):
    files = JobFiles(job_path)
    job_id = files.pipeline_job()["job_id"]
    if stage == "align":
        _align_queued.discard(job_path)
    if stage == "build" and run_id in _pending_builds:
        v, vdir, who = _pending_builds.pop(run_id)
        if status == "done":
            m = jobs.finalize_build(job_path, v, vdir, who)
            BROKER.publish({"type": "build_ready", "job_id": job_id, "version": v,
                            "pages": m and m["pages"], "blocking": m and m["blocking"]})
    if status in ("failed", "interrupted", "cancelled"):
        st_row = next((r for r in stage_table(files) if r["stage"] == stage), {})
        summary = st_row.get("error_summary") or "The step did not finish."
        chain.note_halt(job_path, stage, run_id, summary)

    if stage == "transcribe" and status == "done":
        rec = read_json(files.record, {})
        if rec.get("auto_pipeline"):
            # Standard 1: the record starts at the Court's case call.  Find it first, draft only from
            # there, and leave the confirmation to a person (jobs.record_decided).
            try:
                RUNNER.enqueue(job_path, "findcall", run_by=rec.get("created_by") or "VeriKat Auto")
            except Exception as e:
                BROKER.publish({"type": "engine_error", "message": "Could not start the record search: %s" % e})
    if stage == "findcall" and status == "done":
        rec = read_json(files.record, {})
        if rec.get("auto_pipeline") and not read_parts(files.parts_dir()):
            try:
                data = items_mod.refresh(job_path)
                rec_item = next((i for i in data["items"] if i["kind"] == "record"), None)
                prop = (rec_item or {}).get("proposal") or {}
                window = None
                if prop.get("start") is not None:
                    window = (prop["start"] / 60.0, (prop["end"] / 60.0) if prop.get("end") else None)
                drafts.make_first_draft(
                    job_path,
                    rec.get("created_by") or "VeriKat Auto",
                    overwrite=True,
                    smart_speakers=True,
                    auto_record=True,
                    window=window,
                )
                items_mod.refresh(job_path)
                BROKER.publish({"type": "stage_finished", "job_id": job_id, "stage": "draft"})
            except Exception as e:
                BROKER.publish({"type": "engine_error", "message": "Auto-draft failed: %s" % e})

    if status == "done":
        # a review list that cannot be rebuilt must not also stop the chain where it stands (that would leave the job
        # saying "X is next" with nothing running); the error is published and the next refresh tries again
        try:
            data = items_mod.refresh(job_path)
            c = items_mod.counts(data)
            BROKER.publish({"type": "items_refreshed", "job_id": job_id, "counts": c})
            if stage == "findcall" and c["record"]:
                BROKER.publish({"type": "needs_input", "job_id": job_id, "what": "Confirm record start and end"})
        except Exception as e:
            logging.getLogger("pro_scripts").exception("review items could not be refreshed after %s", stage)
            BROKER.publish({"type": "engine_error", "message": "The review list could not be updated after %s: %s"
                                                               % (stage, e)})

    rec = read_json(files.record, {})
    if rec.get("auto_pipeline") and status == "done":
        try:
            chain.advance(job_path, RUNNER.enqueue)
        except Exception as e:
            BROKER.publish({"type": "engine_error", "message": "Chain advance failed: %s" % e})


RUNNER = Runner(S, publish=BROKER.publish, on_finished=_on_finished)



def _inbox_start_chain(job_path, who):
    """A recording dropped in the watch folder: start transcription; the rest of the chain follows by itself."""
    model = workspace.get_workspace(S).get("default_whisper_model") or "medium.en"
    return RUNNER.enqueue(job_path, "transcribe", who, ["--model", model])


INBOX = inbox.Inbox(S, REG, _inbox_start_chain, publish=BROKER.publish)


@app.get("/api/events")
async def events(request: Request):
    q = asyncio.Queue()
    BROKER.subs.add(q)

    async def gen():
        try:
            yield "event: hello\ndata: %s\n\n" % json.dumps({"engine": __version__})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield "data: %s\n\n" % json.dumps(ev)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            BROKER.subs.discard(q)
    return StreamingResponse(gen(), media_type="text/event-stream")


# --------------------------------------------------------------------------- helpers
@app.exception_handler(Conflict)
async def _conflict(request, exc: Conflict):
    return JSONResponse(status_code=409, content={"error": str(exc), **exc.detail})


@app.exception_handler(BuilderNotFoundError)
@app.exception_handler(PipelineNotFoundError)
async def _builder_pipeline_error(request: Request, exc: Exception):
    import logging
    logging.getLogger("pro_scripts").error("Missing builder/pipeline component on %s: %s", request.url.path, exc, exc_info=True)
    return JSONResponse(status_code=500, content={"error": str(exc), "detail": str(exc)})


def jp(job_id):
    try:
        return REG.path_of(job_id)
    except KeyError:
        raise HTTPException(404, "no job %s" % job_id)


def need_who(who):
    if not (who or "").strip():
        raise HTTPException(400, "say who is making this change (who)")
    return who.strip()


# --------------------------------------------------------------------------- engine + jobs
@app.get("/api/health")
def health():
    return {"engine": __version__, "location": "this PC", "hosted_models": False,
            "pipeline_python_ok": os.path.exists(S.pipeline_python), "crp_ok": os.path.exists(S.crp),
            "running": _running_info(), "queued": RUNNER.q.qsize(), "compute": _compute_info()}


def _compute_info():
    """E-4: where speech recognition runs, with the plain sentence for the screen.  Never fails the health check."""
    try:
        c = RUNNER.compute()
        return {"device": c["device"], "compute_type": c["compute_type"], "cpu_threads": c["cpu_threads"],
                "note": c["note"]}
    except Exception:
        return {"device": "cpu", "note": "Speech recognition runs on the processor."}


@app.get("/api/local/device-fingerprint")
def local_device_fingerprint():
    """Return a non-PII hardware workstation fingerprint for device registration."""
    import hashlib
    import platform
    import uuid as _uuid

    parts: list[str] = [platform.system(), platform.machine()]
    try:
        if os.name == "nt":
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
            ) as key:
                guid, _ = winreg.QueryValueEx(key, "MachineGuid")
                if guid:
                    parts.append(str(guid))
    except Exception:
        pass
    try:
        mid_path = "/etc/machine-id"
        if os.path.exists(mid_path):
            with open(mid_path, "r", encoding="utf-8") as fh:
                parts.append(fh.read().strip())
    except Exception:
        pass
    parts.append(str(_uuid.getnode()))
    raw = "|".join(p for p in parts if p)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return {"fingerprint": digest, "source": "workstation"}


def _running_info():
    """The run in progress as {run_id, job_id, stage, label}, or None.  Run ids are job:stage:stamp."""
    rid = RUNNER.current
    if not rid:
        return None
    parts = rid.split(":")
    stage = parts[1] if len(parts) >= 3 else ""
    from .stages import LABEL
    return {"run_id": rid, "job_id": parts[0], "stage": stage, "label": LABEL.get(stage, stage)}


@app.get("/api/jobs")
def list_jobs():
    out = []
    for job_id, j in REG.all().items():
        if os.path.exists(j["path"]):
            s = jobs.summary(j["path"], settings=S)
            s.pop("versions", None)
            out.append(s)
    return {"jobs": out}


class CreateJob(BaseModel):
    who: str
    fields: dict


@app.post("/api/jobs")
def create_job(b: CreateJob):
    p = jobs.create_job(S, REG, b.fields, need_who(b.who))
    return jobs.summary(p, settings=S)


class ImportJob(BaseModel):
    who: str
    job_path: str
    record: dict = {}


@app.post("/api/jobs/import")
def import_job(b: ImportJob):
    if not os.path.exists(b.job_path):
        raise HTTPException(404, "no job.json at that path")
    try:
        job_id = jobs.import_job(S, REG, b.job_path, need_who(b.who), b.record)
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        raise HTTPException(400, "that file is not a job.json this app can open")
    return jobs.summary(REG.path_of(job_id), settings=S)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return jobs.summary(jp(job_id), settings=S)


class PatchJob(BaseModel):
    who: str
    patch: dict


@app.patch("/api/jobs/{job_id}")
def patch_job(job_id: str, b: PatchJob):
    p = jp(job_id)
    rec = jobs.update_record_meta(p, b.patch, need_who(b.who))
    if (b.patch or {}).get("auto_pipeline"):
        _chain_advance(p)                                # turning the chain on for a job starts whatever is due
    return rec


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str, who: str = "Reviewer", delete_files: bool = False):
    need_who(who)
    try:
        return jobs.unregister_job(REG, job_id, S, who, delete_files=delete_files)
    except KeyError:
        raise HTTPException(404, "no job %s" % job_id)


# --------------------------------------------------------------------------- the transcript
@app.get("/api/jobs/{job_id}/pages")
def pages(job_id: str):
    """25-line pages exactly as the builder prints them, each line with its source id and audio time."""
    p = jp(job_id)
    files = JobFiles(p)
    r = render_pages(p, S)
    al = {u["id"]: u for u in (read_json(os.path.join(files.work_dir(), "alignment.json")) or [])}
    state = jobs.alignment_state(files)
    data = items_mod.load(files)
    flags = {}
    for it in data["items"]:
        if it["status"] == "pending" and it.get("line_id"):
            flags.setdefault(it["line_id"], []).append(it["id"])
    for pg in r["pages"]:
        for ln in pg["lines"]:
            u = al.get(ln["src"]) if state == "current" else None
            ln["start"], ln["end"], ln["conf"] = (u["start"], u["end"], u["conf"]) if u else (None, None, None)
            ln["items"] = flags.get(ln["src"], [])
    r["alignment"] = state
    r.pop("src_to_pl")
    return r


@app.get("/api/jobs/{job_id}/lines")
def lines(job_id: str):
    p = jp(job_id)
    files = JobFiles(p)
    pl = render_pages(p, S)["src_to_pl"]
    return {"lines": [dict(x, page_line=("p%d:%d" % tuple(pl[x["id"]])) if x["id"] in pl else None)
                      for x in read_parts(files.parts_dir())], "alignment": jobs.alignment_state(files)}


class LineEdit(BaseModel):
    who: str
    line_id: str
    expect: str
    op: str
    text: str | None = None
    code: str | None = None
    at: int | None = None
    next_id: str | None = None
    next_expect: str | None = None
    confirm_protected: bool = False


@app.post("/api/jobs/{job_id}/lines/edit")
def edit_line(job_id: str, b: LineEdit):
    p = jp(job_id)
    kw = {k: v for k, v in b.model_dump().items() if k not in ("who", "line_id", "expect", "op") and v is not None}
    res = jobs.edit_line(p, b.line_id, b.expect, b.op, need_who(b.who), **kw)
    _maybe_realign(p, b.who)
    return res


# --------------------------------------------------------------------------- review items
@app.get("/api/jobs/{job_id}/items")
def get_items(job_id: str):
    p = jp(job_id)
    data = items_mod.load(JobFiles(p))
    pl = render_pages(p, S)["src_to_pl"]
    for it in data["items"]:
        lid = it.get("line_id")
        it["page_line"] = ("p%d:%d" % tuple(pl[lid])) if lid in pl else None
    data["counts"] = items_mod.counts(data)
    return data


@app.post("/api/jobs/{job_id}/items/refresh")
def refresh_items(job_id: str):
    return {"counts": items_mod.counts(items_mod.refresh(jp(job_id)))}


class Decide(BaseModel):
    who: str
    action: str
    edit: str | dict | None = None
    note: str | None = None
    confirm_protected: bool = False


@app.post("/api/jobs/{job_id}/items/{item_id}/decide")
def decide(job_id: str, item_id: str, b: Decide):
    p = jp(job_id)
    res = jobs.decide(p, item_id, b.action, need_who(b.who), b.edit, b.note, b.confirm_protected)
    if res.get("applied"):
        _maybe_realign(p, b.who)
    _chain_advance(p)
    BROKER.publish({"type": "item_decided", "job_id": REG_job_id(p), "item": item_id, "action": b.action})
    return res


@app.get("/api/jobs/{job_id}/chain")
def get_chain(job_id: str):
    p = jp(job_id)
    return chain.status(p)


class ChainResume(BaseModel):
    who: str = ""


@app.post("/api/jobs/{job_id}/chain/resume")
def resume_chain(job_id: str, b: ChainResume):
    p = jp(job_id)
    who = need_who(b.who)
    stg = chain.advance(p, RUNNER.enqueue, who=who, resume=True)
    return {"resumed": bool(stg), "stage": stg, "status": chain.status(p)}


@app.post("/api/jobs/{job_id}/chain/refresh")
def refresh_chain(job_id: str, b: ChainResume):
    """A person brings every out-of-date step up to date (they queue one behind the other)."""
    p = jp(job_id)
    who = need_who(b.who)
    queued = chain.advance(p, RUNNER.enqueue, who=who, refresh=True) or []
    return {"queued": queued if isinstance(queued, list) else [queued], "status": chain.status(p)}


def _chain_advance(p):
    """Start whatever the chain says is due now.  Never raises: a problem is published and the status explains it."""
    try:
        if (read_json(JobFiles(p).record, {}) or {}).get("auto_pipeline"):
            chain.advance(p, RUNNER.enqueue)
    except Exception as e:
        BROKER.publish({"type": "engine_error", "message": "The automatic chain could not start the next step: %s" % e})


class Bulk(BaseModel):
    who: str
    item_ids: list[str]


@app.post("/api/jobs/{job_id}/items/bulk-accept")
def bulk_accept(job_id: str, b: Bulk):
    """Explicit list only (e.g. the strong NAME matches the person reviewed).  Each item is its own
    recorded decision; the first conflict stops the batch and is reported."""
    p = jp(job_id)
    who = need_who(b.who)
    done = []
    for iid in b.item_ids:
        try:
            done.append(jobs.decide(p, iid, "accept", who))
        except Conflict as e:
            return JSONResponse(status_code=409, content={"error": str(e), "item": iid, "done": done})
    if done:
        _maybe_realign(p, who)
    return {"done": done}


def REG_job_id(p):
    return JobFiles(p).pipeline_job()["job_id"]


def _maybe_realign(p, who):
    """After a transcript change, re-tie lines to audio (G-24 says: then re-run align)."""
    files = JobFiles(p)
    if os.path.exists(os.path.join(files.work_dir(), "alignment.json")) and p not in _align_queued:
        _align_queued.add(p)
        RUNNER.enqueue(p, "align", run_by=who)


class Record(BaseModel):
    who: str
    start: float
    end: float | None = None


@app.post("/api/jobs/{job_id}/record")
def set_record(job_id: str, b: Record):
    p = jp(job_id)
    res = jobs.set_record(p, b.start, b.end, need_who(b.who))
    _chain_advance(p)                                    # confirming the record is what the rest of the chain waits for
    return res


# --------------------------------------------------------------------------- stages
class RunStage(BaseModel):
    who: str
    args: list[str] = []


@app.get("/api/jobs/{job_id}/metrics")
def job_metrics(job_id: str, idle_cap_s: int = 300, timeline: bool = False):
    """E-12: machine time, human time, waiting and flag counts for one job.  Ids, counts and times only."""
    from . import metrics
    return metrics.job_metrics(jp(job_id), idle_cap_s=idle_cap_s, timeline=timeline)


@app.get("/api/jobs/{job_id}/stages")
def get_stages(job_id: str):
    files = JobFiles(jp(job_id))
    return {"stages": stage_table(files), "runs": runs(files)}


@app.post("/api/jobs/{job_id}/stages/{stage}")
def run_stage(job_id: str, stage: str, b: RunStage):
    if stage not in STAGES or stage == "build":
        raise HTTPException(400, "unknown stage (use /build for builds)")
    p = jp(job_id)
    files = JobFiles(p)
    who = need_who(b.who)
    allowed = {"transcribe": {"--from", "--to", "--model", "--no-vad"}, "gaps": {"--min"},
               "recover": {"--ranges"}, "speakers": set(), "draft": {"--overwrite"}}.get(stage, set())
    for a in b.args:
        if a.startswith("--") and a not in allowed:
            raise HTTPException(400, "option %s is not allowed for %s" % (a, stage))
        if stage == "speakers" and a == "--apply":
            raise HTTPException(400, "relabels are applied as individual decisions, not --apply")
    ok, why = readiness(files, {}).get(stage, (True, ""))
    if not ok:
        raise Conflict(why, stage=stage)
    if stage == "draft":
        run_id = "%s:draft:%s" % (files.pipeline_job()["job_id"], time.strftime("%Y%m%d%H%M%S"))
        append_jsonl(files.stages, {"run_id": run_id, "job_id": files.pipeline_job()["job_id"], "stage": "draft",
                                    "status": "running", "started_at": now_iso(), "run_by": who,
                                    "command": ["engine", "first draft"]})
        try:
            # the same speaker naming as the automatic draft; a redraft also keeps speakers already named (by time)
            res = drafts.make_first_draft(p, who, overwrite="--overwrite" in b.args, smart_speakers=True)
        except drafts.DraftError as e:
            append_jsonl(files.stages, {"run_id": run_id, "status": "failed", "finished_at": now_iso(),
                                        "error_tail": [str(e)]})
            raise Conflict(str(e), stage="draft", needs_confirm="already have text" in str(e))
        append_jsonl(files.stages, {"run_id": run_id, "status": "done", "finished_at": now_iso(), "exit": 0,
                                    "parts_sha256": res.get("parts_sha256"),
                                    "detail": "%d turns drafted" % res["turns"]})
        items_mod.refresh(p)
        BROKER.publish({"type": "stage_finished", "job_id": files.pipeline_job()["job_id"], "stage": "draft",
                        "run_id": run_id})
        return {"run_id": run_id, **res}
    args = list(b.args)
    if stage == "transcribe" and "--model" not in args:
        args += ["--model", workspace.get_workspace(S).get("default_whisper_model") or "medium.en"]
    return {"run_id": RUNNER.enqueue(p, stage, who, args)}


@app.post("/api/runs/{run_id}/cancel")
def cancel(run_id: str):
    RUNNER.cancel(run_id)
    return {"cancelled": run_id}


@app.get("/api/jobs/{job_id}/runs/{run_id}/log")
def run_log(job_id: str, run_id: str, tail: int = 200):
    files = JobFiles(jp(job_id))
    p = run_file(files, "logs", run_id, ".log")
    if not os.path.exists(p):
        raise HTTPException(404, "no log")
    return {"lines": open(p, encoding="utf-8", errors="replace").read().splitlines()[-tail:]}


class Build(BaseModel):
    who: str
    pdf: bool = True


@app.post("/api/jobs/{job_id}/build")
def build(job_id: str, b: Build):
    p = jp(job_id)
    files = JobFiles(p)
    who = need_who(b.who)
    v, vdir = jobs.next_version_dir(files)
    os.makedirs(vdir, exist_ok=True)
    name = os.path.basename(files.pipeline_job()["out_docx"]) or "transcript.docx"
    run_id = RUNNER.enqueue(p, "build", who, [] if b.pdf else ["--no-pdf"], env={"CRP_OUT_DOCX": os.path.join(vdir, name)})
    _pending_builds[run_id] = (v, vdir, who)
    return {"run_id": run_id, "version": v}


class Deliver(BaseModel):
    who: str
    version: int
    to: str | None = None


@app.post("/api/jobs/{job_id}/deliver")
def deliver(job_id: str, b: Deliver):
    return jobs.deliver(S, jp(job_id), b.version, need_who(b.who), b.to)


@app.get("/api/jobs/{job_id}/gate")
def gate(job_id: str):
    return jobs.gate(jp(job_id), settings=S)


class GateOverride(BaseModel):
    who: str
    row: str
    reason: str


@app.post("/api/jobs/{job_id}/gate/override")
def override_gate(job_id: str, b: GateOverride):
    return jobs.override_gate(S, jp(job_id), b.row, b.reason, need_who(b.who))


@app.get("/api/jobs/{job_id}/audit")
def get_audit(job_id: str):
    return {"entries": audit.entries(JobFiles(jp(job_id)))}


# --------------------------------------------------------------------------- index + front matter
class IndexSpec(BaseModel):
    who: str
    spec: dict


@app.get("/api/jobs/{job_id}/index")
def get_index(job_id: str):
    p = jp(job_id)
    files = JobFiles(p)
    spec = read_json(os.path.join(files.dir, "index_spec.json"))
    info = read_json(os.path.join(files.work_dir(), "buildinfo.json"))
    return {"spec": spec, "validation": indexspec.validate(p, spec) if spec else None,
            "anchors": indexspec.anchors(files.parts_dir()),
            "pages_found": {"witnesses": (info or {}).get("idx"), "marks": (info or {}).get("marks"),
                            "exhibits": (info or {}).get("exh"), "def_exhibits": (info or {}).get("dexh")}}


@app.put("/api/jobs/{job_id}/index")
def put_index(job_id: str, b: IndexSpec):
    r = indexspec.save(jp(job_id), b.spec, need_who(b.who))
    if r["problems"]:
        return JSONResponse(status_code=422, content=r)
    return r


class FrontMatter(BaseModel):
    who: str
    fields: dict
    profile: dict | None = None


@app.get("/api/jobs/{job_id}/front-matter")
def get_front(job_id: str, who: str | None = None):
    p = jp(job_id)
    d = frontmatter.load(p)
    if not d.get("profile"):
        prof = workspace.get_profile(S, who=who)
        if prof.get("full_name"):
            d["profile"] = prof
    return d


@app.post("/api/front-matter/preview")
def preview_front(b: FrontMatter):
    return frontmatter.build_lines(b.fields, b.profile)


@app.put("/api/jobs/{job_id}/front-matter")
def put_front(job_id: str, b: FrontMatter):
    r = frontmatter.save(jp(job_id), b.fields, b.profile, need_who(b.who))
    if r["problems"]:
        return JSONResponse(status_code=422, content=r)
    return r


# --------------------------------------------------------------------------- audio
@app.get("/api/jobs/{job_id}/audio")
def full_audio(job_id: str):
    a = JobFiles(jp(job_id)).pipeline_job().get("audio")
    if not a or not os.path.exists(a):
        raise HTTPException(404, "audio file not found")
    return FileResponse(a)   # supports Range requests, so the player can seek


AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".mp4", ".ogg", ".flac", ".webm", ".aac", ".opus", ".wma", ".mpeg", ".mpga", ".mov"}


@app.post("/api/jobs/{job_id}/audio")
async def upload_audio(job_id: str, request: Request, filename: str = "hearing.wav", who: str = "Reviewer",
                       replace: bool = False):
    need_who(who)
    p = jp(job_id)
    files = JobFiles(p)
    pj = files.pipeline_job()
    adir = os.path.join(files.dir, "audio")
    os.makedirs(adir, exist_ok=True)
    safe_name = audio.safe_audio_filename(filename)
    if os.path.splitext(safe_name)[1].lower() not in AUDIO_EXTENSIONS:
        raise HTTPException(400, "unsupported recording type %r (use %s)" % (
            os.path.splitext(safe_name)[1] or "no extension", ", ".join(sorted(AUDIO_EXTENSIONS))))
    cur = pj.get("audio")
    if cur and os.path.exists(cur) and not replace:
        # M-7: one job holds one recording; a second file is never joined or swapped in without a person saying so
        raise Conflict("This job already has a recording (%s). If the new file is another part of the same hearing, "
                       "join the parts in order into one file first, or make a separate job for it; to swap the "
                       "recording, choose Replace." % os.path.basename(cur))
    dst = os.path.join(adir, safe_name)
    total = 0
    with open(dst, "wb") as f:
        async for chunk in request.stream():
            if chunk:
                f.write(chunk)
                total += len(chunk)
    if total == 0:
        if os.path.exists(dst):
            os.remove(dst)
        raise HTTPException(400, "uploaded audio body is empty")
    before = pj.get("audio")
    pj["audio"] = dst
    write_json(files.job_path, pj)
    audit.log(files, pj["job_id"], "imported", reviewer=who, before=before, after={"audio": dst, "bytes": total})
    return {"audio": dst, "bytes": total, "duration_s": audio.duration_s(pj)}


@app.get("/api/jobs/{job_id}/waveform")
def waveform(job_id: str, bins: int = 96):
    pj = JobFiles(jp(job_id)).pipeline_job()
    return audio.waveform_peaks(pj, bins=bins)


@app.get("/api/jobs/{job_id}/clip")
def clip(job_id: str, t0: float, t1: float, gain: str = "none"):
    try:
        data = audio.clip_wav(JobFiles(jp(job_id)).pipeline_job(), t0, t1, gain)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(400, str(e))
    return Response(data, media_type="audio/wav")


@app.post("/api/jobs/{job_id}/attachments")
async def upload_attachment(
    job_id: str,
    request: Request,
    filename: str = "attachment.txt",
    who: str = "Reviewer",
    force_transcript: bool = False,
):
    who_clean = need_who(who)
    p = jp(job_id)
    files = JobFiles(p)
    att_dir = os.path.join(files.dir, "attachments")
    os.makedirs(att_dir, exist_ok=True)
    safe_base = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(filename or "attachment.txt")).strip("._") or "attachment.txt"
    dst = os.path.join(att_dir, safe_base)
    body = await request.body()
    if not body:
        raise HTTPException(400, "uploaded attachment body is empty")
    with open(dst, "wb") as f:
        f.write(body)

    rec = read_json(files.record, dict(jobs.RECORD_DEFAULTS))
    atts = list(rec.get("attachments") or [])
    atts.append({"filename": safe_base, "bytes": len(body), "uploaded_at": now_iso()})
    rec["attachments"] = atts

    ingested = False
    extracted_names: list[str] = []
    upgrade_info = None
    ext = os.path.splitext(safe_base)[1].lower()
    if ext in (".txt", ".csv", ".md", ".text", ".docx", ".rtf", ".srt"):
        try:
            txt = smart_draft.extract_text_from_upload(safe_base, body)
        except Exception:
            raise HTTPException(400, "%s could not be read as a %s document. Check that the file opens normally, "
                                     "or save it as plain text and try again." % (safe_base, ext.lstrip(".").upper()))
        if force_transcript or smart_draft.looks_like_transcript(txt):
            upgrade_info = smart_draft.upgrade_job_transcript(p, who_clean, raw_text=txt)
            ingested = True
            rec = read_json(files.record, rec)
            rec["attachments"] = atts
        else:
            extracted_names = [n["name"] for n in names_prompt.extract_from_papers(txt)["names"]]

    write_json(files.record, rec)
    if extracted_names:
        # the paper is one source of the recognizer's expected names; the reporter can edit the result
        case, directory = workspace.names_context(S, REG, p)
        names_prompt.rebuild(p, who_clean, "case paper added: %s" % safe_base, case=case, directory=directory)
    audit.log(
        files,
        files.pipeline_job()["job_id"],
        "attachment_added",
        reviewer=who_clean,
        after={"filename": safe_base, "bytes": len(body), "ingested_transcript": ingested, "extracted_names": extracted_names},
    )
    BROKER.publish({"type": "items_refreshed", "job_id": files.pipeline_job()["job_id"]})
    return {
        "filename": safe_base,
        "bytes": len(body),
        "ingested_transcript": ingested,
        "extracted_names": extracted_names,
        "upgrade": upgrade_info,
    }


# --------------------------------------------------------------------------- watch folder (E-1)
@app.get("/api/inbox")
def get_inbox():
    return INBOX.status()


class InboxBody(BaseModel):
    who: str
    folder: str = ""
    enabled: bool = False
    move_processed: bool = False


@app.put("/api/inbox")
def put_inbox(b: InboxBody):
    need_who(b.who)
    folder = os.path.normpath(b.folder.strip().strip('"')) if b.folder.strip() else ""
    if b.enabled and not folder:
        raise HTTPException(400, "Choose the folder to watch before turning the watch folder on.")
    if folder and not os.path.isdir(folder):
        raise HTTPException(400, "That folder could not be found on this PC. Check the path and try again.")
    for own in (S.jobs_root, S.data_root, S.delivery_dir):
        if folder and (os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.abspath(own))
                       or os.path.normcase(os.path.abspath(folder)).startswith(os.path.normcase(os.path.abspath(own)) + os.sep)):
            raise HTTPException(400, "The watch folder cannot be one of this app's own folders (jobs, workspace or "
                                     "delivered). Choose a separate inbox folder.")
    workspace.update_workspace(S, {"watch_folder": folder, "watch_enabled": bool(b.enabled and folder),
                                   "watch_move_processed": bool(b.move_processed)})
    return INBOX.status()


@app.post("/api/inbox/scan")
def scan_inbox():
    """Look now instead of waiting for the next automatic pass."""
    with INBOX._lock:
        INBOX.scan_once()
    return INBOX.status()


# --------------------------------------------------------------------------- expected names (E-2)
def _names_payload(p, ranked=None):
    from . import stages as stages_mod
    files = JobFiles(p)
    last = next((r for r in reversed(stages_mod.runs(files)) if r.get("stage") == "transcribe"
                 and r.get("asr_prompt_sha256") is not None), None)
    texts = []
    try:
        texts = [str(x.get("text") or "") for x in drafts._asr_segments(files.pipeline_job())]
    except Exception:
        texts = []
    out = names_prompt.payload(p, ranked=ranked, last_sent_sha=(last or {}).get("asr_prompt_sha256"), texts=texts)
    out["transcribed_with_a_prompt"] = bool(last)
    out["audio_check"] = items_mod.load(files).get("name_verify")       # E-7: what the name check at the audio found
    return out


@app.get("/api/jobs/{job_id}/expected-names")
def get_expected_names(job_id: str):
    p = jp(job_id)
    if not os.path.exists(JobFiles(p).p(names_prompt.STORE)):
        case, directory = workspace.names_context(S, REG, p)
        names_prompt.rebuild(p, "VeriKat Auto", "built automatically", case=case, directory=directory)
    return _names_payload(p)


class NameItem(BaseModel):
    id: str | None = None
    name: str
    variants: list[str] = []
    pinned: bool = False
    role: str | None = None


class NamesBody(BaseModel):
    who: str
    items: list[NameItem]
    confirmed: bool = True


@app.put("/api/jobs/{job_id}/expected-names")
def put_expected_names(job_id: str, b: NamesBody):
    p = jp(job_id)
    who = need_who(b.who)
    ranked = names_prompt.save_edits(p, [i.model_dump() for i in b.items], who, confirmed=b.confirmed)
    return _names_payload(p, ranked=ranked)


class NamesRefresh(BaseModel):
    who: str
    rerank: bool = False


@app.post("/api/jobs/{job_id}/expected-names/refresh")
def refresh_expected_names(job_id: str, b: NamesRefresh):
    """Look again at the job, its papers, the case glossary and the court directory.  Only adds; never reorders or
    removes what the reporter decided, unless they ask to rank again."""
    p = jp(job_id)
    who = need_who(b.who)
    case, directory = workspace.names_context(S, REG, p)
    ranked = names_prompt.rebuild(p, who, "re-ranked by the reporter's request" if b.rerank else "refreshed",
                                  case=case, directory=directory, rerank=b.rerank)
    return _names_payload(p, ranked=ranked)


@app.get("/api/court-directory")
def get_court_directory():
    return {"entries": workspace.get_court_directory(S)}


class DirectoryBody(BaseModel):
    entries: list[dict]


@app.put("/api/court-directory")
def put_court_directory(b: DirectoryBody):
    return {"entries": workspace.set_court_directory(S, b.entries)}


class AutoTranscribeBody(BaseModel):
    who: str
    layout: str = "none"


@app.post("/api/jobs/{job_id}/auto-transcribe")
def auto_transcribe(job_id: str, b: AutoTranscribeBody):
    who_clean = need_who(b.who)
    p = jp(job_id)
    files = JobFiles(p)
    pj = files.pipeline_job()
    rec = read_json(files.record, dict(jobs.RECORD_DEFAULTS))
    rec["auto_pipeline"] = True
    rec["format_profile"] = b.layout or "none"
    write_json(files.record, rec)

    if read_parts(files.parts_dir()):
        res = smart_draft.upgrade_job_transcript(p, who_clean)
        return {"status": "ready_for_editing", "mode": "instant", **res}

    asr_path = os.path.join(os.path.expanduser("~"), ".court-pipeline", "cache", pj["job_id"], "asr_main.jsonl")
    if os.path.exists(asr_path):
        can_run = bool(pj.get("audio") and os.path.exists(pj["audio"]) and os.path.exists(S.crp) and os.path.exists(S.pipeline_python))
        if can_run:
            # find the Court's case call first; the findcall hook drafts from there (standard 1)
            rid = RUNNER.enqueue(p, "findcall", who_clean)
            return {"status": "processing", "mode": "queued", "run_id": rid}
        res = drafts.make_first_draft(p, who_clean, overwrite=True, smart_speakers=True, auto_record=True)
        return {"status": "ready_for_editing", "mode": "drafted", **res}

    audio_path = pj.get("audio")
    if audio_path and os.path.exists(audio_path):
        model = workspace.get_workspace(S).get("default_whisper_model") or "medium.en"
        rid = RUNNER.enqueue(p, "transcribe", who_clean, ["--model", model])
        return {"status": "processing", "mode": "queued", "run_id": rid}

    raise Conflict("Attach a recording or transcript file before running Transcribe.")


class SmartCleanupBody(BaseModel):
    who: str


@app.post("/api/jobs/{job_id}/smart-cleanup")
def smart_cleanup(job_id: str, b: SmartCleanupBody):
    p = jp(job_id)
    res = smart_draft.upgrade_job_transcript(p, need_who(b.who))
    BROKER.publish({"type": "items_refreshed", "job_id": JobFiles(p).pipeline_job()["job_id"]})
    return res


class BatchRenameBody(BaseModel):
    who: str
    mapping: dict[str, str]


@app.post("/api/jobs/{job_id}/speakers/batch-rename")
def batch_rename_speakers_route(job_id: str, b: BatchRenameBody):
    p = jp(job_id)
    res = jobs.batch_rename_speakers(p, b.mapping, need_who(b.who))
    BROKER.publish({"type": "items_refreshed", "job_id": JobFiles(p).pipeline_job()["job_id"]})
    return res


@app.get("/api/jobs/{job_id}/export/{fmt}")
def export_transcript(job_id: str, fmt: str):
    p = jp(job_id)
    f = (fmt or "").lower()
    try:
        if f == "txt":
            data, fname = exports.export_txt(p, settings=S)
            media = "text/plain; charset=utf-8"
        elif f == "rtf":
            data, fname = exports.export_rtf(p, settings=S)
            media = "application/rtf"
        elif f == "docx":
            data, fname = exports.export_docx(p, settings=S)
            media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        elif f == "pdf":
            data, fname = exports.export_pdf(p, settings=S)
            media = "application/pdf"
        else:
            raise HTTPException(400, "unsupported export format %r (choose txt, rtf, docx, or pdf)" % fmt)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return Response(
        data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# --------------------------------------------------------------------------- workspace, cases, members, invoices, portal, assist
@app.get("/api/workspace")
def get_ws():
    return workspace.get_workspace(S)


@app.put("/api/workspace")
def put_ws(b: dict):
    return workspace.update_workspace(S, b)


@app.get("/api/profile")
def get_prof(who: str | None = None):
    return workspace.get_profile(S, who=who)


@app.put("/api/profile")
def put_prof(b: dict):
    return workspace.update_profile(S, b, who=b.get("who"))


@app.get("/api/members")
def list_members():
    return {"members": workspace.list_members(S)}


class MemberBody(BaseModel):
    who: str
    name: str | None = None
    email: str | None = None
    role: str | None = None
    active: bool | None = None
    csr: str | None = None
    expires: str | None = None
    short_name: str | None = None
    title: str | None = None
    pin: str | None = None
    license_key: str | None = None


@app.post("/api/members")
def add_member(b: MemberBody):
    need_who(b.who)
    try:
        return workspace.upsert_member(S, b.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.patch("/api/members/{member_id}")
def patch_member(member_id: str, b: MemberBody):
    need_who(b.who)
    try:
        return workspace.upsert_member(S, b.model_dump(), member_id=member_id)
    except KeyError:
        raise HTTPException(404, "no member %s" % member_id)


@app.delete("/api/members/{member_id}")
def remove_member(member_id: str):
    try:
        return workspace.delete_member(S, member_id)
    except KeyError:
        raise HTTPException(404, "no member %s" % member_id)


@app.get("/api/cases")
def list_cases():
    return {"cases": workspace.list_cases(S, REG)}


class CaseBody(BaseModel):
    who: str
    id: str | None = None
    title: str | None = None
    cause: str | None = None
    court: str | None = None
    judge: str | None = None
    notes: str | None = None
    glossary: list[dict] | None = None
    speakers: list[dict] | None = None


@app.post("/api/cases")
def save_case(b: CaseBody):
    need_who(b.who)
    return workspace.upsert_case(S, b.model_dump(exclude={"who"}))


@app.patch("/api/cases/{case_id}")
def update_case(case_id: str, b: CaseBody):
    need_who(b.who)
    return workspace.upsert_case(S, b.model_dump(exclude={"who"}), case_id=case_id)


@app.delete("/api/cases/{case_id}")
def remove_case(case_id: str):
    try:
        return workspace.delete_case(S, case_id)
    except KeyError:
        raise HTTPException(404, "no case %s" % case_id)


class WhoOnly(BaseModel):
    who: str


@app.post("/api/cases/{case_id}/apply-to-job/{job_id}")
def sync_case_to_job(case_id: str, job_id: str, b: WhoOnly):
    try:
        return workspace.apply_case_to_job(S, REG, case_id, jp(job_id), need_who(b.who))
    except KeyError:
        raise HTTPException(404, "no case %s" % case_id)


class GlossaryScanBody(BaseModel):
    who: str
    extra_terms: list[str] = []


@app.post("/api/jobs/{job_id}/assist/glossary-scan")
def assist_glossary_scan(job_id: str, b: GlossaryScanBody):
    need_who(b.who)
    res = workspace.scan_glossary_consistency(jp(job_id), S, REG, b.extra_terms)
    BROKER.publish({"type": "items_refreshed", "job_id": job_id})
    return res


@app.post("/api/jobs/{job_id}/index/suggest")
def assist_index_suggest(job_id: str):
    spec = workspace.suggest_index_spec(jp(job_id))
    return {"spec": spec, "validation": indexspec.validate(jp(job_id), spec)}


@app.get("/api/jobs/{job_id}/speakers/roster")
def get_speaker_roster(job_id: str):
    pj = JobFiles(jp(job_id)).pipeline_job()
    return {"labels": pj.get("labels", {}), "names": (pj.get("speakers") or {}).get("names", {})}


class SpeakerRosterBody(BaseModel):
    who: str
    labels: dict | None = None
    names: dict | None = None


@app.put("/api/jobs/{job_id}/speakers/roster")
def put_speaker_roster(job_id: str, b: SpeakerRosterBody):
    return jobs.update_speaker_roster(jp(job_id), b.labels, b.names, need_who(b.who))


@app.get("/api/jobs/{job_id}/comments")
def get_comments(job_id: str):
    return {"comments": jobs.list_comments(JobFiles(jp(job_id)))}


class CommentBody(BaseModel):
    who: str
    text: str
    page_line: str | None = None
    role: str | None = None


@app.post("/api/jobs/{job_id}/comments")
def post_comment(job_id: str, b: CommentBody):
    return jobs.add_comment(jp(job_id), b.text, b.page_line, b.role, need_who(b.who))


@app.get("/api/jobs/{job_id}/deliverables/{version}/{filename}")
def download_deliverable(job_id: str, version: int, filename: str):
    p = jp(job_id)
    files = JobFiles(p)
    safe_base = os.path.basename(filename)
    vdir = os.path.abspath(os.path.join(files.deliverables, "v%d" % version))
    target = os.path.abspath(os.path.join(vdir, safe_base))
    found = False
    if os.path.commonpath([vdir, target]) == vdir and os.path.isfile(target):
        found = True
    else:
        manifest = next((v for v in jobs.versions(files) if v.get("version") == version), None)
        if manifest:
            for k in ("docx", "pdf"):
                rel = manifest.get(k)
                if rel and os.path.basename(rel) == safe_base:
                    cand = os.path.abspath(os.path.join(files.dir, rel))
                    if os.path.commonpath([files.dir, cand]) == files.dir and os.path.isfile(cand):
                        target = cand
                        found = True
                        break
    if not found:
        raise HTTPException(404, "deliverable file not found")

    if exports.deliverable_is_final(p, version, settings=S):
        return FileResponse(target, filename=safe_base)
    raw = open(target, "rb").read()
    marked_data, marked_name = exports.mark_deliverable(raw, safe_base)
    media = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document"
             if safe_base.lower().endswith(".docx")
             else "application/pdf" if safe_base.lower().endswith(".pdf")
             else "application/octet-stream")
    return Response(
        marked_data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{marked_name}"'},
    )


@app.get("/api/jobs/{job_id}/portal")
def job_portal(job_id: str):
    p = jp(job_id)
    files = JobFiles(p)
    s = jobs.summary(p, settings=S)
    notes_path = os.path.join(files.ps, "review_notes.txt")
    notes = open(notes_path, encoding="utf-8", errors="replace").read() if os.path.exists(notes_path) else ""
    return {
        "job": s,
        "comments": jobs.list_comments(files),
        "review_notes": notes,
        "ai_mode": workspace.get_workspace(S).get("ai_assist"),
    }


# --------------------------------------------------------------------------- course glossary (local only)
@app.get("/api/curriculum/terms")
def get_curriculum_terms(category: str | None = None):
    from . import curriculum
    if category:
        entries = curriculum.get_terms_by_category(category)
    else:
        entries = curriculum.get_all_terms()
    data = curriculum.load_curriculum()
    return {
        "institution": data.get("institution", ""),          # from the local, git-ignored file
        "program": data.get("program", ""),
        "total": len(entries),
        "entries": entries,
    }


@app.post("/api/curriculum/sync")
def sync_curriculum(folder: str | None = None):
    from . import curriculum
    return curriculum.sync_from_folder(folder)


# Optional built SPA hosting for single-process local distribution
_DIST_DIR = os.path.join(APP_DIR, "web", "dist")
if os.environ.get("PRO_SCRIPTS_SERVE_WEB", "1") != "0" and os.path.isdir(_DIST_DIR):
    app.mount("/", StaticFiles(directory=_DIST_DIR, html=True), name="web")


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PRO_SCRIPTS_PORT", "8770")), log_level="info")


if __name__ == "__main__":
    main()
