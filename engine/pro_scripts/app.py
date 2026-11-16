"""Engine service (FastAPI).  Local-first: binds to 127.0.0.1 only.

    <app venv python> -m pro_scripts.app            (from PRO_SCRIPTS_APP\\engine)

Every write names the person ("who").  Machine output is only ever a proposal; the only routes that
change a transcript are the decision and edit routes, and both go through apply.apply_decision().
"""
import asyncio
import json
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from . import __version__, audio, audit, frontmatter, indexspec, items as items_mod, jobs
from .apply import Conflict
from .config import load_settings
from .pages import render_pages
from .parts import read_parts
from .stages import STAGES, Runner, runs, stage_table
from .store import JobFiles, read_json

S = load_settings()
REG = jobs.Registry(S)


@asynccontextmanager
async def _lifespan(_app):
    BROKER.loop = asyncio.get_running_loop()
    RUNNER.recover_interrupted([j["path"] for j in REG.all().values() if os.path.exists(j["path"])])
    yield


app = FastAPI(title="Pro Scripts engine", version=__version__, lifespan=_lifespan)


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
    if status == "done" and stage in ("findcall", "gaps", "recover", "speakers", "build", "align"):
        data = items_mod.refresh(job_path)
        c = items_mod.counts(data)
        BROKER.publish({"type": "items_refreshed", "job_id": job_id, "counts": c})
        if stage == "findcall" and c["record"]:
            BROKER.publish({"type": "needs_input", "job_id": job_id, "what": "Confirm record start and end"})


RUNNER = Runner(S, publish=BROKER.publish, on_finished=_on_finished)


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
            "running": RUNNER.current, "queued": RUNNER.q.qsize()}


@app.get("/api/jobs")
def list_jobs():
    out = []
    for job_id, j in REG.all().items():
        if os.path.exists(j["path"]):
            s = jobs.summary(j["path"])
            s.pop("versions", None)
            out.append(s)
    return {"jobs": out}


class CreateJob(BaseModel):
    who: str
    fields: dict


@app.post("/api/jobs")
def create_job(b: CreateJob):
    p = jobs.create_job(S, REG, b.fields, need_who(b.who))
    return jobs.summary(p)


class ImportJob(BaseModel):
    who: str
    job_path: str
    record: dict = {}


@app.post("/api/jobs/import")
def import_job(b: ImportJob):
    if not os.path.exists(b.job_path):
        raise HTTPException(404, "no job.json at that path")
    job_id = jobs.import_job(S, REG, b.job_path, need_who(b.who), b.record)
    return jobs.summary(REG.path_of(job_id))


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return jobs.summary(jp(job_id))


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
    BROKER.publish({"type": "item_decided", "job_id": REG_job_id(p), "item": item_id, "action": b.action})
    return res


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
    return jobs.set_record(jp(job_id), b.start, b.end, need_who(b.who))


# --------------------------------------------------------------------------- stages
class RunStage(BaseModel):
    who: str
    args: list[str] = []


@app.get("/api/jobs/{job_id}/stages")
def get_stages(job_id: str):
    files = JobFiles(jp(job_id))
    return {"stages": stage_table(files), "runs": runs(files)}


@app.post("/api/jobs/{job_id}/stages/{stage}")
def run_stage(job_id: str, stage: str, b: RunStage):
    if stage not in STAGES or stage == "build":
        raise HTTPException(400, "unknown stage (use /build for builds)")
    allowed = {"transcribe": {"--from", "--to", "--model", "--no-vad"}, "gaps": {"--min"},
               "recover": {"--ranges"}, "speakers": set()}.get(stage, set())
    for a in b.args:
        if a.startswith("--") and a not in allowed:
            raise HTTPException(400, "option %s is not allowed for %s" % (a, stage))
        if stage == "speakers" and a == "--apply":
            raise HTTPException(400, "relabels are applied as individual decisions, not --apply")
    return {"run_id": RUNNER.enqueue(jp(job_id), stage, need_who(b.who), b.args)}


@app.post("/api/runs/{run_id}/cancel")
def cancel(run_id: str):
    RUNNER.cancel(run_id)
    return {"cancelled": run_id}


@app.get("/api/jobs/{job_id}/runs/{run_id}/log")
def run_log(job_id: str, run_id: str, tail: int = 200):
    files = JobFiles(jp(job_id))
    p = files.p("logs", run_id.replace(":", "_") + ".log")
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
    return jobs.gate(jp(job_id))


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
def get_front(job_id: str):
    return frontmatter.load(jp(job_id))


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


@app.get("/api/jobs/{job_id}/clip")
def clip(job_id: str, t0: float, t1: float, gain: str = "none"):
    try:
        data = audio.clip_wav(JobFiles(jp(job_id)).pipeline_job(), t0, t1, gain)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(400, str(e))
    return Response(data, media_type="audio/wav")


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PRO_SCRIPTS_PORT", "8770")), log_level="info")


if __name__ == "__main__":
    main()
