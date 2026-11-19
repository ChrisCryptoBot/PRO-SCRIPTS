# Pro Scripts

Court and deposition audio → finished, certificate-ready Texas UFM transcripts. A local-first app: a Python engine on this PC wraps the proven command-line pipeline (`crp.py`) and the UFM builder; a browser front end (Phase 2) sits on top. Plan, decisions and gap triage: [PLAN.md](PLAN.md).

**This repository is public.** It contains only code and fictional data. No client audio, transcripts, names, cause numbers or paths that contain them may ever be committed. Machine-specific paths live in `local.settings.json`, which git ignores (copy `local.settings.example.json`).

## Layout

| Path | What |
|---|---|
| `engine/pro_scripts/` | Engine service. `app.py` (HTTP API, 127.0.0.1 only), `jobs.py` (jobs, decisions, builds, delivery gate), `apply.py` (applies one human decision to the part files), `items.py` (review items), `stages.py` (background stage runs), `pages.py` (printed pages via the builder's own `render()`), `frontmatter.py`, `indexspec.py`, `audit.py`, `store.py`, `cli.py` |
| `engine/tests/` | Unit tests, fictional fixtures only |
| `tools/verify_reference.py` | Pipeline regression check against a real reference job, **without writing to it**; prints counts and a hash only |
| `tools/make_synthetic_hearing.py` | Makes a fictional 2-minute hearing with Windows text-to-speech |
| `tools/e2e_synthetic.py` | Drives that hearing through the whole API, import → deliver |
| `tools/gold_eval.py` | Gold-set harness (accuracy, M-8): runs the chain on each gold hearing in an isolated engine, scores the machine draft against the verified transcript, logs the run, exits 1 when a release-target measure got worse. The gold folder is a path argument and stays outside the repo |

## Running (Windows)

Two Python environments, on purpose: the pipeline's (`%USERPROFILE%\.court-pipeline\venv`, speech models; the app never installs into it) and the app's (`%USERPROFILE%\.court-pipeline\app-venv`: FastAPI, pytest, python-docx, numpy).

```bash
cd engine
~/.court-pipeline/app-venv/Scripts/python.exe -m pro_scripts.app          # engine on http://127.0.0.1:8770
~/.court-pipeline/app-venv/Scripts/python.exe -m pro_scripts.cli jobs      # every job, one line each
~/.court-pipeline/app-venv/Scripts/python.exe -m pro_scripts.cli status <job_id> --watch
~/.court-pipeline/app-venv/Scripts/python.exe -m pytest                    # unit tests
```

Pipeline regression check (run before and after any change to the pipeline or builder; must print `"PASS": true`):

```bash
~/.court-pipeline/venv/Scripts/python.exe tools/verify_reference.py
```

Accuracy regression check (run after any change to the pipeline, a model, a threshold or a filter; exit 0 = nothing gated got worse):

```bash
~/.court-pipeline/venv/Scripts/python.exe tools/make_synthetic_hearing.py --gold ~/.court-pipeline/gold/synthetic   # once
~/.court-pipeline/app-venv/Scripts/python.exe tools/gold_eval.py ~/.court-pipeline/gold/synthetic
```

## Starting everything (Windows)

| What | Command | Port |
|---|---|---|
| Engine (jobs, transcripts, builds) and, if `web\dist` exists, the built UI | `powershell -ExecutionPolicy Bypass -File .\start_pro_scripts.ps1` | 8770 |
| Cloud wallet / sign-in service (simulated providers unless keys are set) | `powershell -ExecutionPolicy Bypass -File .\start_cloud.ps1` | 8780 |
| UI with hot reload (development) | `cd web; npm run dev` | 5173 |

Restart the engine and the cloud service after changing their code; they do not reload on their own, so a stale process keeps running the old behavior.

Tests (all fictional data): `engine` -> `pytest`, `cloud_api/tests` -> `pytest`, `web` -> `npx vitest run` and `npx tsc -b`.

**Cloud Fast-Lane is not real hosted transcription yet.** The app never uploads audio to the cloud, so in `development` the service runs in `CLOUD_TRANSCRIPTION=simulated` (test credits; the recording is still transcribed on this PC) and in any other environment it defaults to `off`, which refuses to reserve credits. `CLOUD_TRANSCRIPTION=live` is rejected until audio upload exists.

## Rules the code enforces

- Nothing the machine proposes changes a transcript until a named person decides it (`apply.py`).
- Every change is logged to the job's append-only `pro_scripts/audit.jsonl`: who, when, before, after, evidence, input hash, tool version.
- A decision carries the line text the person saw; if the line changed since, nothing is written.
- Protected disfluencies (uh-huh, uh-uh, mm-hmm, …) can't be changed by a machine proposal; a person must confirm.
- Proposed words for an "(inaudible)" require at least two agreeing decodes.
- The record start is confirmed only by a person's decision (an audit entry). The Transcribe shortcut proposes the Court's case call and drafts from it, but never confirms it.
- Delivery is locked until all seven standards are met (record start confirmed, inaudibles re-listened, skipped speech reviewed, speakers voice-checked, names verified, zero blocking problems, built from the current version).
