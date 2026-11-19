"""E-4: which processor the recognizer runs on.  Fake "pipeline Pythons" answer the CUDA question; no GPU needed."""
import dataclasses
import json
import os
import subprocess
import sys
import time

import pytest

from pro_scripts import compute, stages
from pro_scripts.config import load_settings
from pro_scripts.store import JobFiles


def _fake_python(tmp_path, body, name="py"):
    """A .cmd/.sh 'python' that runs a tiny script instead of the real probe."""
    script = tmp_path / (name + ".py")
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        p = tmp_path / (name + ".cmd")
        p.write_text('@"%s" "%s" %%*\n' % (sys.executable, script), encoding="utf-8")
    else:
        p = tmp_path / name
        p.write_text('#!/bin/sh\n"%s" "%s" "$@"\n' % (sys.executable, script), encoding="utf-8")
        p.chmod(0o755)
    return str(p)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    compute.reset()
    monkeypatch.delenv("PRO_SCRIPTS_COMPUTE_DEVICE", raising=False)
    monkeypatch.delenv("PRO_SCRIPTS_CPU_THREADS", raising=False)
    yield
    compute.reset()


def test_no_cuda_device_means_the_processor_with_int8_as_before(tmp_path):
    py = _fake_python(tmp_path, "print(0)\nprint('')\n")
    c = compute.choose(py)
    assert (c["device"], c["compute_type"], c["cpu_threads"]) == ("cpu", "int8", 4)
    assert c["note"] == compute.CPU_NOTE and "NVIDIA" in c["note"]


def test_a_cuda_device_is_used_with_float16(tmp_path):
    py = _fake_python(tmp_path, "print(1)\nprint('float16,int8,int8_float16')\n")
    c = compute.choose(py)
    assert (c["device"], c["compute_type"]) == ("cuda", "float16")
    assert compute.env_for(c) == {"CRP_DEVICE": "cuda", "CRP_COMPUTE_TYPE": "float16", "CRP_CPU_THREADS": "4"}


def test_a_probe_that_fails_is_the_processor_never_an_error(tmp_path):
    py = _fake_python(tmp_path, "import sys\nsys.stderr.write('ModuleNotFoundError: ctranslate2')\nsys.exit(1)\n")
    c = compute.choose(py)
    assert c["device"] == "cpu" and c["probe"]["error"]


def test_the_setting_and_the_override_win_and_threads_are_capped(tmp_path, monkeypatch):
    py = _fake_python(tmp_path, "print(1)\nprint('float16')\n")
    assert compute.choose(py, preference="cpu")["device"] == "cpu"
    monkeypatch.setenv("PRO_SCRIPTS_COMPUTE_DEVICE", "cpu")
    monkeypatch.setenv("PRO_SCRIPTS_CPU_THREADS", "999")
    c = compute.choose(py)
    assert c["device"] == "cpu" and c["cpu_threads"] == (os.cpu_count() or 999)


def test_a_graphics_card_failure_is_retried_once_on_the_processor():
    tail = "RuntimeError: CUDA failed with error out of memory"
    plan = stages.plan_retry("recover", ["recover"], tail, "job", 1, device="cuda")
    assert plan["env"] == {"CRP_DEVICE": "cpu", "CRP_COMPUTE_TYPE": "int8"} and plan["reason"] == "gpu_failed"
    assert stages.plan_retry("recover", ["recover"], tail, "job", 2, device="cuda") is None
    cpu = stages.plan_retry("recover", ["recover"], tail, "job", 1, device="cpu")
    assert cpu is None or cpu.get("reason") != "gpu_failed"


FAKE_CRP = r'''
import json, os, sys
with open(os.environ["FAKE_ENV_OUT"], "a") as f:
    f.write(json.dumps({k: os.environ.get(k) for k in ("CRP_DEVICE", "CRP_COMPUTE_TYPE", "CRP_CPU_THREADS")}) + "\n")
d = os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "review")
os.makedirs(d, exist_ok=True)
json.dump({"min_gap": 5, "body": [0, 1], "gaps": []}, open(os.path.join(d, "gaps_out.json"), "w"))
print("DONE")
'''


def test_every_step_is_told_where_to_run_and_the_run_records_it(tmp_path, sample_job, monkeypatch):
    root = tmp_path / "root"
    pipe = root / "AI INGESTION SOFTWARE" / "pipeline"
    pipe.mkdir(parents=True)
    (pipe / "crp.py").write_text(FAKE_CRP, encoding="utf-8")
    out = tmp_path / "env.jsonl"
    monkeypatch.setattr(stages, "POLL_S", 0.02)
    s = dataclasses.replace(load_settings(), court_reporting_root=str(root), pipeline_python=sys.executable,
                            data_root=str(tmp_path / "ws"))
    runner = stages.Runner(s)
    rid = runner.enqueue(sample_job, "gaps", "Riley Scopist", env={"FAKE_ENV_OUT": str(out)})
    files = JobFiles(sample_job)
    for _ in range(400):
        r = next(x for x in stages.runs(files) if x["run_id"] == rid)
        if r.get("status") in ("done", "failed"):
            break
        time.sleep(0.02)
    assert r["status"] == "done", r
    seen = json.loads(out.read_text().splitlines()[0])
    # the app's Python has no recognizer, so detection says "processor", exactly the settings used before E-4
    assert seen == {"CRP_DEVICE": "cpu", "CRP_COMPUTE_TYPE": "int8", "CRP_CPU_THREADS": "4"}
    assert r["compute"] == {"device": "cpu", "compute_type": "int8", "cpu_threads": "4"}


PIPE_PY = os.path.join(os.path.expanduser("~"), ".court-pipeline", "venv", "Scripts", "python.exe")


@pytest.mark.skipif(not os.path.exists(PIPE_PY), reason="the pipeline's Python is not on this PC")
def test_the_pipeline_keeps_its_old_settings_when_nobody_sets_any():
    s = load_settings()
    env = {k: v for k, v in os.environ.items() if not k.startswith("CRP_")}
    code = "import common; print(common.model_options())"
    r = subprocess.run([PIPE_PY, "-c", code], cwd=s.pipeline_dir, env=env, capture_output=True, text=True, timeout=120)
    assert r.stdout.strip() == "('cpu', 'int8', 4)"
    env.update(CRP_DEVICE="cuda", CRP_CPU_THREADS="8")
    r = subprocess.run([PIPE_PY, "-c", code], cwd=s.pipeline_dir, env=env, capture_output=True, text=True, timeout=120)
    assert r.stdout.strip() == "('cuda', 'float16', 8)"


def test_a_retry_after_a_graphics_card_failure_records_the_processor(tmp_path, sample_job, monkeypatch):
    """The run record shows the device each attempt really used, not only the first."""
    root = tmp_path / "root"
    pipe = root / "AI INGESTION SOFTWARE" / "pipeline"
    pipe.mkdir(parents=True)
    (pipe / "crp.py").write_text(
        "import os, sys, json\n"
        "if os.environ.get('CRP_DEVICE') == 'cuda':\n"
        "    print('RuntimeError: CUDA failed with error out of memory', file=sys.stderr); sys.exit(1)\n"
        "d = os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), 'review'); os.makedirs(d, exist_ok=True)\n"
        "json.dump({'min_gap': 5, 'body': [0, 1], 'gaps': []}, open(os.path.join(d, 'gaps_out.json'), 'w'))\n",
        encoding="utf-8")
    monkeypatch.setattr(stages, "POLL_S", 0.02)
    monkeypatch.setattr(compute, "choose", lambda *a, **k: {"device": "cuda", "compute_type": "float16",
                                                             "cpu_threads": 4, "note": "", "probe": None})
    s = dataclasses.replace(load_settings(), court_reporting_root=str(root), pipeline_python=sys.executable,
                            data_root=str(tmp_path / "ws"))
    runner = stages.Runner(s)
    rid = runner.enqueue(sample_job, "gaps", "Riley Scopist")
    files = JobFiles(sample_job)
    for _ in range(400):
        r = next(x for x in stages.runs(files) if x["run_id"] == rid)
        if r.get("status") in ("done", "failed"):
            break
        time.sleep(0.02)
    assert r["status"] == "done" and r["retry"]["reason"] == "gpu_failed"
    assert r["compute"]["device"] == "cpu" and r["compute"]["compute_type"] == "int8"


def test_the_pc_is_kept_awake_while_a_stage_runs_and_released_after_even_on_failure(sample_job, settings, monkeypatch):
    from pro_scripts import awake
    calls = []
    monkeypatch.setattr(awake, "_set", lambda flags: calls.append(flags))
    runner = stages.Runner(settings)
    seen = []

    def fake_run(*a):
        seen.append(list(calls))
        if a[2] == "boom":
            raise RuntimeError("the stage blew up")
    monkeypatch.setattr(runner, "_run", fake_run)
    runner.q.put((sample_job, "align", "ok", "R", [], {}))
    runner.q.put((sample_job, "align", "boom", "R", [], {}))
    for _ in range(200):
        if len(calls) >= 4:
            break
        time.sleep(0.01)
    on, off = awake.ES_CONTINUOUS | awake.ES_SYSTEM_REQUIRED, awake.ES_CONTINUOUS
    assert seen[0] == [on]                                   # held while the first stage ran
    assert calls == [on, off, on, off]                       # and always given back, also after the failure
