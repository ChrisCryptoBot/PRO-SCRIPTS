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

## Rules the code enforces

- Nothing the machine proposes changes a transcript until a named person decides it (`apply.py`).
- Every change is logged to the job's append-only `pro_scripts/audit.jsonl`: who, when, before, after, evidence, input hash, tool version.
- A decision carries the line text the person saw; if the line changed since, nothing is written.
- Protected disfluencies (uh-huh, uh-uh, mm-hmm, …) can't be changed by a machine proposal; a person must confirm.
- Proposed words for an "(inaudible)" require at least two agreeing decodes.
- Delivery is locked until all seven standards are met (record start confirmed, inaudibles re-listened, skipped speech reviewed, speakers voice-checked, names verified, zero blocking problems, built from the current version).
