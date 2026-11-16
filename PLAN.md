# Pro Scripts app: build plan (Phase 0)

*Written 2026-11-16. Sources read: `DESIGN\HANDOFF_BRIEF.md`, `PROCESS.md`, `PRO_SCRIPTS_PRODUCT_BRIEF.md`, `SCOPING_ASSISTANT_SPEC.md`, the design system readme, all three `.dc.html` pages (opened and clicked through in the browser, all five roles), the Implementation Map gap register, `pipeline\*.py`, and the UFM builder. Nothing is scaffolded yet; this waits on the three decisions at the end.*

---

## 1. What I verified before planning

| Check | Result |
|---|---|
| Reference job rebuild (redirected, see below) | **63 pages, 0 check problems, PDF page count verified, text byte-identical to the delivered .docx.** This is the baseline every pipeline/builder change is tested against. |
| `build` writes straight into `ASSIGNMENTS\` | **Yes.** The reference job's `out_docx` points at the delivered file, so a plain `crp.py build` would overwrite it. I built a redirected check instead: `%USERPROFILE%\.court-pipeline\verify\verify_reference.py` copies `job.json` + `index_spec.json` to `verify\ref\`, redirects output there, reads the real part files in place, and prints only counts and a hash. Nothing in `ASSIGNMENTS\` or the job folder is written. |
| The builder can give page text without making a .docx | **Yes.** `render()` returns every output line plus a source-line → output-line map. Body = 1,423 lines; with the 4 front pages and certificate/disclosure that is the same 63 pages. The workspace page view will use this, so the screen and the deliverable cannot drift. |
| Line ids are stable | **No.** Ids are `partNN.txt:<line number>`. The reference job's `alignment.json` already has 589 lines while the part files now have 588, and the ids no longer match: inserting or deleting one line shifts every id after it. The app has to handle this (see 4.3). |
| Alignment times rise with page order (G-04) | Fixed in the sample. In real data, 5 of 589 lines start earlier than the line before (interpolated lines). The follow-along highlight must tolerate this rather than assume it. |
| Sample fixes G-04 / G-06 / G-08 | Verified: times rise in `sample_job_bundle.json`; every decided item has `decided_by`/`decided_at`; `sent()` no longer double-spaces after "Mr." or "No. 1". |
| `ps-data.js` | **Regenerated** from `sample_job_bundle.json` and `sample_ufm_page.txt` (the original is kept as `DESIGN\ps-data.export.js`; the zip is untouched). It is not a one-line wrapper: it also carries the page excerpt, the review-notes text, design-only extras (`X`) and helpers, which I kept. The prototype still loads. |
| Civil deposition profiles (Quest, Elite) | Their settings exist (`templates\quest_civil.json`, `becker_elite_civil.json`), but they are produced by a **different, text-in formatter** (`FORMATTERS\format_transcript.py`), not by the audio builder. Audio → deposition is not wired today. |
| Toolchain | Node 22 / npm 10 present. The pipeline venv (Python 3.10) has no FastAPI/pytest. No Rust (needed only if we pick Tauri later). LibreOffice present. |
| `DESIGN\DESIGN_PRINCIPLES.md` | This is the **TrueLane** principles page (drivers, loads, tab bar) from another project. I will not treat it as a Pro Scripts spec; the Modernist readme and the IA page are the design rules. |

---

## 2. Architecture

**Recommended (pending your distribution decision): a local-first web app.** A Python engine service on this PC wraps the existing pipeline; a TypeScript front end runs in the browser at `localhost`. It can be packaged as a desktop app later without rewriting.

```
 Browser (React + TypeScript, Modernist tokens from _ds\styles.css)
    │  HTTP + Server-Sent Events (progress, "needs input", stage finished)
 Engine service (Python, FastAPI)            ← new code, PRO_SCRIPTS_APP\engine\
    ├─ job store (files, see 2.2) + audit log
    ├─ decision applier (G-24): edits part files, logs, re-aligns
    ├─ worker queue: runs crp.py stages as separate processes
    ├─ page/line service: builder render() → 25-line pages with line ids
    └─ audio: serves the job's audio with seeking; cuts short clips
 Existing pipeline (unchanged CLI)           ← AI INGESTION SOFTWARE\pipeline\, UFM_HEARING_BUILDER\
    crp.py transcribe · findcall · gaps · align · recover · speakers · build
```

### 2.1 Why the heavy stages run as separate processes
- The CLI keeps working exactly as it does today for the other conversation, and the app runs **the same code path**, so app output = CLI output.
- A crash or a 6-hour transcription can't take down the app; cancel = stop the process; resume uses the checkpoint `transcribe` already writes (`asr_main.jsonl.done`).
- The app gets its **own Python environment** (`%USERPROFILE%\.court-pipeline\app-venv\`: FastAPI, pytest, python-docx). The shared pipeline venv is never modified. Only one heavy stage runs at a time (CPU-bound).

### 2.2 Job store: files are the record, SQLite is only an index
- **Per job:** the job folder stays where `PROCESS.md` puts it (`_CASE_DATA_FROM_TOOL\<Case>\<date>_<type>\`). The app adds a `pro_scripts\` subfolder: `job.record.json` (title, client, deadline, rush, assignee, rate, record markers...), `review_items.json`, `stages.jsonl`, `audit.jsonl` (append-only), `deliverables\v1\…`, `snapshots\`. Everything that matters backs up with the job folder on OneDrive.
- **Workspace-wide** (members, invitations, clients, invoices, rates, reporter profile, settings): small JSON files in `COURT REPORTING\_PRO_SCRIPTS_DATA\`, also on OneDrive.
- **SQLite** lives in local app data (not OneDrive) and is rebuilt from the files at start-up. It only speeds up the dashboard and lists.
- *Why not SQLite as the record:* a live database file on a synced OneDrive folder risks corruption, and a per-job file set travels and backs up with the job. Writes are atomic (write temp, then rename in the same folder).
- New jobs created by the app go in the same `_CASE_DATA_FROM_TOOL` layout. Existing jobs can be **imported** explicitly; the app never adopts a job on its own (the other conversation is editing live ones).

### 2.3 Deliverables are versioned, delivery is a separate step
`build` from the app writes to `pro_scripts\deliverables\v<N>\` (docx, pdf, txt, review notes, sha256, who/when). **Deliver** copies a chosen version to the delivery folder. The delivery folder is a setting; during development it is a test folder, **never `ASSIGNMENTS\`**.

### 2.4 Front end
React + TypeScript + Vite. Uses `_ds\styles.css` tokens and classes as-is (Archivo, one red, zero radius, 2px rules); Courier Prime for the record; Lucide icons. The page view is drawn from engine-rendered lines, never re-wrapped in the browser as the source of truth. A browser-side re-wrap is used only for instant preview while typing, and a test proves it matches the Python builder.

---

## 3. Gap triage (verified against the code)

| Gap | Status after my check | Plan |
|---|---|---|
| **G-04** times follow page order | Done in sample. Real alignment has a few out-of-order interpolated lines. | Player clamps; follow-along tolerates. |
| **G-06** decided_by/at | Done (verified). | — |
| **G-08** "Mr.  " spacing | Done (verified in code and regenerated pages). Leftover: the sample's exhibit index label is `--` while the page prints "Exhibit No. 1". | Fix in the app's fictional fixtures (label `1`). |
| **G-24** apply a decision | Confirmed missing; harder than it looks because line ids shift (see 4.3). | Phase 1, first. Lives in the app, not the pipeline. |
| **G-14** audit log | Confirmed missing (`speakers --apply` only makes a backup folder). | Phase 1, with G-24. |
| **G-16** progress / ETA / events | `transcribe` already has a resumable checkpoint. Others print "clip 3 of 40" as text only. | Additive: when the env var `CRP_PROGRESS_FILE` is set, stages also write `{done,total,unit}` there; unset = today's behavior. SSE stream in the engine. |
| **G-03** findcall as JSON | Confirmed text only; no score or cause-number match exists. | Additive `findcall --json`; score + cause match computed from `job.json`. |
| **G-05** speaker thresholds | They are constants (`STRONG`, `MAYBE`) in `speakers.py`. | Additive: `speakers` also writes `speaker_audit.json` (items, top-3 scores, thresholds, self-test). Text report unchanged. |
| **G-22** index write-back | Smaller than listed: `make_index.py` already runs alone and `buildinfo.json` already holds sworn/DX/CX pages per witness. Missing: a writer/validator for `index_spec.json`; `make_index` crashes if the index overflows one page. | App writes the spec; overflow becomes a check problem, not a crash. |
| **G-23** structured front matter | Field map exists (README). Missing: fields → 55-char, centered/aligned template lines; fixed slots (two State attorneys, one defense block, free lines 43–49). | App-side formatter + preview; checks for overflow. |
| **G-07** per-page text + line ids | Feasible now via `render()` (verified). | Phase 1 page service. |
| **G-15** stage who/when/version | Missing. | `stages.jsonl`: command, started/finished, run_by, input hash (part files + job.json), exit code. |
| **G-13 / G-25** versions, delivery, invoices | Missing; build overwrites in place. | 2.3 above; invoices from final page count. |
| **G-26** Quest/Elite profiles | **Bigger than "data":** different formatter, no audio path. | v1 ships **Texas UFM hearing only**; profiles shown as "coming". Deposition path = adapter (part files → `format_transcript.py`) in a later phase. |
| **G-28** reporter audio clip | Depends on distribution. | Clip-only, time-limited link, every serve logged. |
| G-01, G-02, G-09–G-12, G-17, G-20, G-21 | Confirmed data-model gaps. | Real records in the store (2.2); fixtures from fictional data. |
| G-27 CSV / bulk | Missing. | Phase 2 with the jobs list. |
| **G-18 / G-19** | Your decisions. | Asked below. |

**New gaps found (not in the register):**
- **G-29** `build` overwrites the delivered file in place → versioned builds (2.3).
- **G-30** line ids shift on edits and `alignment.json` goes stale silently → staleness detection + id remap (4.3).
- **G-31** the app must not install packages into the shared pipeline venv → separate app venv (2.1).
- **G-32** the index cannot overflow one page → turn the assert into a check.
- **G-33** the delivery gate in the design (7 standards) is app logic, not a builder check → computed from review-item state + builder checks + "built from current version" hash.

---

## 4. Build order

### Phase 1: engine service (after your answers)
1. App folder skeleton, app venv, test runner; move the reference check into `tools\` (it contains no case data, only a path).
2. **Additive pipeline outputs** (one change at a time, each: reference check before/after, `CHANGELOG.md` entry): `findcall --json`, `gaps_out.json` / `recover_out.json` / `speaker_audit.json` beside the text files, `CRP_PROGRESS_FILE`, structured build checks (new function next to `check()`, which stays as is).
3. Job store + review-item model + parsers that turn those outputs into items (inaudible, gap, speaker, name, check).
4. **Decision applier (G-24) + audit log (G-14)** — see 4.3.
5. Worker queue, stage records (G-15), progress/ETA + SSE (G-16), resume after restart.
6. Page/line service (G-07), alignment staleness, index spec (G-22), front matter (G-23).
7. A small CLI so you can watch without the UI: `ps status <job>`, `ps jobs`.

### Phase 2: front end
Workspace first, proven on the reference job locally (audio-synced 25-line page, queues, evidence, accept/reject/edit). Then in Implementation Map order: dashboard, jobs, new job, case, processing, index/front matter/checks/audit, proofread, deliver, reporter portal, invoices, team/settings. Every control wired to a real action; anything without one is listed as a gap, never faked.

### Phase 3: harden
New short job end to end, all empty/error/needs-input states, keyboard + foot-pedal hotkeys, notifications, then packaging per the distribution decision.

### 4.3 How decisions are applied (the core of G-24)
- Every decision targets a line by id **and** its expected current text. Before writing, the applier re-reads the part file; if the text differs (someone edited it, e.g. the other conversation), it refuses and tells you, rather than overwrite.
- Before each write: snapshot of the touched part file. After: one audit line per change (ts, job, who, item id, action, before, after, evidence ref, input hash, tool version).
- Insert/split/merge return an **old-id → new-id map**; open items and comments are re-pointed in the same step. Alignment is marked stale and `align` re-runs in the background (it is fast on cached ASR).
- Guardrails as tests: no decisions ⇒ part files byte-identical; protected disfluencies (uh-huh, uh-uh, mm-hmm, …) can't be changed by any proposal; same inputs + same decisions ⇒ same output hash; nothing is applied without a recorded human decision (bulk "accept strong matches" is a list of individual recorded decisions).

---

## 5. How I will test

| Layer | Test | Data |
|---|---|---|
| Builder parity | Fictional part files rebuilt from the sample bundle must render **character for character** to `sample_ufm_page.txt` pages 5–7. | Fictional |
| Engine units | Store, parsers, applier, guardrails above, id remap, index/front-matter formatting, invoice math. | Fictional |
| Pipeline regression | `verify_reference.py`: 63 pages, 0 problems, text hash = delivered docx. Run before/after every pipeline/builder change. **Local only**: no output, hash or text from it goes into the app folder or git. | Real, read-only |
| Audio end to end | A short synthetic hearing made with Windows text-to-speech in 2–3 voices from a fictional script → transcribe → findcall → gaps → align → recover → speakers → build. | Fictional |
| Front end | Component tests for the browser re-wrap vs the builder; each screen run in the built-in browser against the engine and compared with the prototype before I call it done. Screenshots only of fictional data. | Fictional |

Confidentiality: the app folder, tests, fixtures and any git history contain only fictional data. The reference job is only ever read in place.

---

## 5b. Phase 1 status (engine service, 2026-11-16)

| Gap | Done in | How it was verified |
|---|---|---|
| G-24 apply a decision | `apply.py`, `jobs.decide()` | unit tests: stale-line refusal, id remap on insert/split/merge/delete, split+merge prints identical pages, replay gives identical bytes; end-to-end on the synthetic hearing |
| G-14 audit log | `audit.py`, every write path | unit + API tests; E2E audit lists every action |
| G-16 progress / ETA / events | pipeline `CRP_PROGRESS_FILE`; `stages.py`; `/api/events` (SSE) | unit tests (ETA, restart closes out interrupted runs); E2E waits on live stage status |
| G-15 stage who/when/version | `stages.jsonl` (command, run_by, input hash, exit, duration, log) | E2E |
| G-03 findcall JSON | pipeline `findcall --json` + record review item | E2E: start 12.4 s (cause + name match), end 111.1 s |
| G-05 speaker thresholds | pipeline `speaker_audit.json` | E2E: NAME 0.84 (relabelled), false CHECK rejected |
| G-07 per-page text + line ids | `pages.py` via the builder's own `render()` | character-for-character against the design sample; API test |
| G-22 index write-back | `indexspec.py` (validates keys/marks, overflow is a problem not a crash) | unit tests |
| G-23 structured front matter | `frontmatter.py` (+ reporter identity lines) | unit tests against the template's line shapes; E2E |
| G-13 versions · G-29 build overwrote the deliverable | builds go to `pro_scripts/deliverables/vN/` (`CRP_OUT_DOCX`) with a manifest | E2E |
| G-30 shifting line ids | id remap + re-locating report lines by text on refresh | regression test after a real E2E bug |
| G-33 delivery gate | `jobs.gate()`; deliver refuses unless 7/7 | E2E (it correctly blocked a build with stacked labels) |
| G-25 delivery (copy part) | `jobs.deliver()` to the delivery folder (dev: `_PRO_SCRIPTS_DEV\delivered`) | E2E. Email and invoices: Phase 2. |
| G-28 clips | `/clip` cuts from the decoded cache (≤ 120 s) | used by the UI in Phase 2 |

Pipeline changes are additive and logged in `pipeline\CHANGELOG.md` (2026-11-16): old vs new code on the synthetic hearing gave byte-identical reports, alignment, builds and output; the reference job still passes (63 pages, 0 problems, identical text). Not yet built: members/roles, clients, invoices, cases and name-glossary records (data-model gaps, Phase 2 with their screens).

## 6. Decisions (answered 2026-11-16)
1. **Distribution (G-19): local-first web app.** Python engine on this PC + browser UI at `localhost`; package as a desktop app later. Consequence: the reporter portal is built as a screen but is not reachable from the internet in v1; reporters receive deliverables and confirmation items by email (or a delivery folder) until a small hosted portal is added in a later phase. The engine-location / hosted-opt-in plug points stay in the UI, defaulting to "this PC, local only".
2. **Pricing (G-18): per page now, meter everything.** v1 issues per-page invoices ($2/page, Net 30 default, rate per client). Every job also records audio hours, pages and seats used; per-hour, per-seat and credit balances are data-model-ready but switched off.
3. **Human-finishing add-on: in for v1.** A "Human finishing by Pro Scripts" flag on New job and on the reporter upload, its own price line on the estimate and invoice, and the assignee "Pro Scripts team".
4. **Version control: git inside `PRO_SCRIPTS_APP\` only**, remote `github.com/ChrisCryptoBot/PRO-SCRIPTS`. **That repository is public**, so the rule is stricter than "no client files": no real names, cause numbers or paths that contain them may appear anywhere in the repo (code, comments, tests, commit messages). The reference-job path therefore lives in an untracked local settings file, not in code. Nothing is pushed until you confirm.
