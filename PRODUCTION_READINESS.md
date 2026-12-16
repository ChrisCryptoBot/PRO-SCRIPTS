# Verikat Pro: Production Readiness

| | |
|---|---|
| Document version | 1.2 (2026-11-18): Phase 6 (M-5 fault injection, M-7 structure, M-8 gold harness); section 9 statuses per row; 6.5 first synthetic baseline |
| Applies to | Verikat Pro engine, web UI, cloud wallet service, and the audio pipeline behind them |
| Owner | _(name the person accountable for release decisions)_ |
| Status | **NOT RELEASED.** Release gate (section 16) is not yet met. |
| Public repo rule | This file lives in a public repo. No real names, cause numbers, client text or paths containing them. |

How to read it: every item has a status.

- **DONE**: built and checked (the check is named).
- **PARTIAL**: some of it exists; the gap is stated.
- **PLANNED**: designed, not built.
- **NOT STARTED**: nothing yet.
- **OPEN**: a decision someone has to make.

Thresholds marked _(proposed)_ are starting points for the owner to confirm or change before the first release. They are not yet agreed.

---

## 1. What "production ready" means here

Speech recognition is probabilistic, so ready cannot mean "never wrong". It means three things, all true at once:

1. **The machine's misses are measured** against known answers (the gold set, section 6), not assumed.
2. **Every miss is flagged for a person** instead of passing silently.
3. **Nothing reaches a client** until a person has decided every flag and the delivery gate is green.

### Governing principle: fail closed and loud

When something goes wrong the app stops, says so in plain words, and hands the spot to a human. It never delivers a transcript that quietly lacks something. For a court record a visible failure is acceptable; a silent one is not.

### Golden rule

**A stage that did not run, failed, or went out of date must never look like a stage that found nothing.**

### What the system is allowed to do

| Allowed | Not allowed |
|---|---|
| Hear speech, timestamp it, find silences and gaps | Write a word into the transcript that no person accepted |
| Propose a fill, a name, a speaker label, an insert | Guess an inaudible word, or "clean up" wording |
| Block delivery | Deliver on its own |
| Explain a failure in a plain sentence | Show a raw stack trace as the message |

---

## 2. Current state (2026-11-17)

### Verified

| Area | Evidence |
|---|---|
| Texas UFM court hearings, end to end | A synthetic hearing builds, passes every format check and exports. The real reference hearing builds to 63 pages, 0 problems, text identical to the delivered copy (`tools/verify_reference.py`, `PASS: true`). |
| Export matches build | DOCX, PDF, TXT and RTF exports serve the current built transcript for a Texas UFM court hearing (`test_export_matches_build.py`). |
| Record start | Confirmed only by a person's decision (`record_marked` audit entry). The Transcribe shortcut proposes, never confirms. |
| Rough-draft ingest | `.docx`, `.txt`, `.rtf`, `.srt` parse; speakers and the handbook rules (numbers, times, spelled names, merged turns) apply. |
| Heard-but-not-drafted check | `undrafted.py` raises a review item for speech the first pass heard that the draft lacks. Tuned on the reference hearing (36 items down to 13). |
| Plain failure messages | A failed step stores one plain sentence; the full traceback is kept in the step log. Shown in the Workspace stage list. |
| Cloud wallet | Scripted lifecycle (sign-up, top-up, reserve, settle, replay, abuse cases): no double charge. Simulated providers only. |
| Local hardening | Only local host names served; audio uploads limited to audio types; bad uploads return a clear 400. |
| Windows long paths | Run log names capped; a run that cannot start is closed as failed, never left "queued". Interrupted runs are closed at startup. |
| Tests | Engine 209, cloud 5, web 50, plus `tsc -b` and `vite build`: all pass. (Updated Phase 5 review.) |

### Known caveats

| Caveat | Detail |
|---|---|
| Voice identification is not zero-hint | It needs spoken cues, glossary names, or seed lines for voice prints. Unintroduced crosstalk needs a human. |
| Other jurisdictions | Federal, California, deposition, EUO and recorded-media output are produced by the quick-draft renderer. Rules are implemented in `rules_engine.py` but **not regression-verified** against real reference deliveries. Only Texas UFM court hearings are verified. |
| Unsupported inputs | Scanned image PDFs and proprietary CAT binaries (`.ecl`, `.sgtrn`) are not ingested. |
| Cloud Fast-Lane | Simulated or off. Audio upload and hosted transcription do not exist. |
| Real-room audio | The synthetic hearing uses computer-generated voices. It proves the plumbing, not real courtroom performance. |
| Processing screen | `ProcessingScreen.tsx` exists but is not mounted in `App.tsx`. |

---

## 3. Supported scope

State this table in the app and to clients. Anything not "Verified" is a preview.

| Hearing type | Jurisdiction | Status |
|---|---|---|
| Court hearing (audio) | Texas UFM | **Verified** (reference hearing + synthetic) |
| Court hearing (rough draft ingest) | Texas UFM | **Verified** |
| Court hearing | Federal | Preview only: not verified against a real delivery |
| Court hearing | California | Preview only |
| Deposition | Any | Preview only |
| EUO | Any | Preview only |
| Recorded media | Any | Preview only |
| Scanned PDF, CAT binary files | Any | Unsupported |
| Multi-defendant docket (several cases in one file) | Texas UFM | **NOT STARTED**: verify before claiming support |
| Live / real-time | Any | Out of scope |

Rule: a row moves to Verified only after (a) a real reference delivery for that type is rebuilt and matches, and (b) its gold-set run (section 6) passes.

---

## 4. Resilience architecture

### 4.1 The gate has four states, not two

Every checklist item (and every stage behind it) shows exactly one of:

| State | Meaning | Blocks delivery? |
|---|---|---|
| **PASSED** (green) | Ran, and found nothing | No |
| **FLAGGED** (yellow) | Ran, found items; shows how many are undecided | Yes, until each is decided |
| **FAILED / NOT RUN** (red) | Crashed, timed out, was skipped, or never started | **Yes** |
| **STALE** (amber) | Ran once, but the draft changed afterwards | **Yes**, until re-run |

Status: **DONE (verified 2026-11-17).** The delivery gate strictly enforces eight standards (record start, inaudibles, skipped speech, heard-but-not-drafted, speaker labels, names, format problems, built from current version). Every standard resolves strictly to one of the 4 states (PASSED, FLAGGED, FAILED/NOT RUN, STALE). A failed, interrupted, or missing stage output never reads as zero findings. Server-side delivery refusal (`jobs.deliver`) blocks on any uncleared item. Override policy implemented behind `Settings.allow_gate_overrides` with typed reasons (min 10 chars), audit logging, manifest records, voiding on draft change (`parts_sha256`), and strict prohibition on record start / build checks. See M-1.

**Override policy (DONE):** implemented behind `Settings.allow_gate_overrides` (default `false`). FLAGGED and STALE review rows may be overridden with a typed reason (>= 10 chars); record start and build rows can never be overridden. Overrides void immediately when the draft changes.

### 4.2 Fallback per stage

| Stage | Failure mode | Required fallback | Status |
|---|---|---|---|
| Transcribe | Out of memory, corrupt file, model missing | Retry once with a smaller model and shorter windows; if it still fails, stop with a plain sentence. Never produce a partial transcript marked complete. | PARTIAL (M-3, 2026-11-17): retries once with the next smaller model after an out-of-memory or model-load error and keeps finished windows; "shorter windows" NOT built (window length is fixed inside the shared pipeline, `asr.py`, and was left alone). |
| Find case call | No confident match | Ask a person to set the start; keep the record unconfirmed; gate stays blocked | DONE |
| Skipped-speech sweep | Sweep fails or is skipped | Item shows FAILED / NOT RUN, never "0 pending"; delivery blocked | DONE (see M-1) |
| Heard-but-not-drafted | Check cannot run (no first-pass cache) | Shows NOT RUN, not "nothing found"; runs via `items.refresh()`, explicit state tracking | DONE (see M-1) |
| Inaudible recovery | Decodes disagree | Keep `(inaudible)`, surface the clip | DONE |
| Speaker check | Too little speech to enroll a voice | Mark "not voice-checked" (fails gate if prints missing or self-test <= 90%) | DONE (see M-1) |
| Optional LLM / hosted ASR | Timeout, rate limit, bad JSON | Skip and continue (off the critical path); retry with backoff; validate and discard malformed output | N/A (neither is in the app) |
| Build and PDF | LibreOffice hangs, page count off | Retry on a temp copy; if still failing, deliver DOCX only with a loud warning | DONE (M-3, 2026-11-17): one retry, then Word-only with a loud warning on the version, the checklist and the delivery record. Proved with a fake pipeline; a real LibreOffice hang has not been staged. |
| Export | Draft not cleared by the gate | Output carries a visible "DRAFT: NOT CERTIFIED" marker (TXT, RTF, DOCX, PDF) | DONE (see M-2) |
| Engine restart mid-run | Process killed | Stuck runs closed as failed at startup | DONE |

---

## 5. Standard operating procedure (human-in-the-loop)

The procedure the app supports and a reporter follows.

1. **Intake.** Identify the case; set up the job; load every expected name into the recognizer prompt.
2. **First pass.** Transcribe with word timestamps.
3. **Find the record.** The transcript starts at the Court's case call. A person confirms it at the audio.
4. **Skipped-speech sweep.** Re-listen to every silence of 5 seconds or more with no voice filter.
5. **Heard-but-not-drafted check.** Review every item it raises.
6. **Draft word for word.** One turn per line; crosstalk included; `(inaudible)` only where nothing is recoverable.
7. **Inaudible recovery.** Re-listen to a short clip with two models at two volumes. A word goes in only if two decodes agree and it fits the context, and a person accepts it.
8. **Name verification.** Decode each new or confusable name three or four times at the exact spot; change only when they agree. Never carry a name from a template or another case.
9. **Speaker check.** Enroll voice prints from long lines; the self-test must exceed 90% before labels are trusted; a person checks Q/A swaps and short turns.
10. **Build and format checks.** Texas UFM (Courier 12, 25 lines per page, 55 characters), index, certificate pages, PDF page count.
11. **Human proofread.** Cover, appearances and certificate included.
12. **Delivery and review notes.** What was left out, names to confirm, judgment calls, remaining inaudible count.

---

## 6. Accuracy measurement: the gold set

This is the largest gap. Nothing in the release gate (section 16) can pass without it.

### 6.1 Build the set

| Item | Requirement | Status |
|---|---|---|
| Size | 10 to 20 hearings, each with a person-verified transcript | STARTED (2026-11-18): 3 real hearings prepared outside the repo (`%USERPROFILE%\.court-pipeline\gold
eal`, folders real01-real03), each from a delivered transcript, each with a checklist of (inaudible) and name spots for the owner to check by ear; **0 verified yet** (the harness skips a hearing until its gold.json says `verified: true`) |
| Coverage | Real-room audio; heavy crosstalk; soft-spoken judge; accents; phone-in speaker; 3+ hour file; multi-defendant docket; a hearing with a mid-hearing recess | NOT STARTED |
| Storage | **Local only, never in the public repo.** Real audio and verified transcripts stay on the owner's machine under a path outside the repo. Synthetic hearings (fictional) may live in the repo. | DONE for the tool: `tools/gold_eval.py` takes the gold folder as a path; the synthetic set is generated (not committed) into `%USERPROFILE%\.court-pipeline\gold\synthetic`; the results log and run snapshots are written next to the gold folder |
| Ground truth | Produced and signed off by a licensed reporter; recorded with the date and the person | OPEN |
| Starting corpus | The reference hearings already delivered, plus synthetic fictional ones | PARTIAL: 3 synthetic hearings (crosstalk, whispered aside, spelled names) run through `tools/gold_eval.py`; the delivered reference hearing is wired into `verify_reference.py` (format) but not yet into the gold set (needs its verified transcript in the gold layout, kept outside the repo) |

### 6.2 What is measured, per hearing

| Metric | Definition |
|---|---|
| Word error rate | Substitutions + deletions + insertions over reference words, on the machine draft before human edits |
| Missed speech | Share of reference words with no counterpart in the draft |
| Inaudible false positive | `(inaudible)` where the reference has a clear word |
| Inaudible false negative | A word written where the reference is truly inaudible |
| Inaudible recovery rate | Share of inaudibles filled correctly after recovery |
| Name accuracy | Share of proper-name occurrences spelled correctly |
| Speaker-label accuracy | Share of turns with the correct speaker |
| Flag precision | Share of raised review items that were real problems (guards against alert fatigue) |
| Flag recall | Share of real problems that were raised |
| Review time | Minutes of human time per audio hour |

### 6.3 Thresholds _(proposed; the owner sets the final numbers before release)_

| Metric | Release target |
|---|---|
| Missed speech, after the sweep and heard-but-not-drafted check, **after flagged items are decided** | 0 undetected omissions in the verified hearings |
| Flag recall for omitted speech | 95% or better |
| Flag precision | 50% or better (below that, reviewers will stop reading the flags) |
| Inaudible false negatives (a wrong word written) | 0 accepted without a person |
| Speaker-label accuracy after check | 98% or better on identified speakers |
| Name accuracy after verification | 100% (a person confirms every name) |
| Review time per audio hour | Below the owner's manual baseline (measure it in the pilot) |

### 6.4 Regression rule

Run the gold set after every change to the pipeline, a model, a threshold, or a filter. A run that makes any release-target metric worse fails the change. Record each run (date, commit, model versions, scores) in a results log.

### 6.5 The harness, and the first (synthetic) baseline, 2026-11-18

`tools/gold_eval.py <gold folder>` (M-8). For each hearing it makes a job the way the watch folder does, in an engine it starts itself on its own port and scratch folders (your engine and jobs are never touched), lets the chain run, confirms the record as a person would (the machine's proposal when within 3 s / 5 s of the verified window), lets the chain finish, and snapshots the machine draft **before any review decision**. Scoring is `engine/pro_scripts/gold.py`:

- words: lower case, punctuation dropped, "(inaudible)" one word, a spelling in the handbook form ("R-E-Y-E-S") one word; exact edit-distance alignment between anchors;
- missed speech: reference words with no counterpart; an *omission* is a run of 3+ missed words; it counts as *flagged* only if a gap-type item (sweep, heard-but-not-drafted) is anchored next to it or overlaps it in time;
- a flag is *real* only when it points at its own kind of problem: gap → missing speech; speaker → a wrong speaker on its line; inaudible or name → wrong words on its line;
- speaker accuracy: each reference turn takes the majority speaker of the draft words matched to it; machine codes are matched to the reference's by surname, UNIDENTIFIED counts as wrong; "checked" applies every relabel the voice check proposed, name accuracy "checked" every spelling the name check proposed;
- gated (exit 1 when worse than the last **passing** run on the same set): undetected omissions, omission flag recall, flag precision, inaudible false negatives, speaker accuracy after the check, name accuracy after the check, and word error rate. A failed run is logged but never becomes the bar.

**First baseline: synthetic set only (3 fictional hearings, 2.5 minutes of audio, medium.en, commit 8e7d8c8 plus this phase's uncommitted work).** These are NOT accuracy claims about real hearings; the set is text-to-speech audio and its references are the scripts.

| Measure | Result | Reading |
|---|---|---|
| Word error rate | 0.056 | Mostly formatting: "$500" vs "five hundred dollar", "vs." vs "versus", "99022 -B" |
| Missed speech | 0.021 | No omission of 3+ words |
| Undetected omissions | 0 | (none to detect) |
| Flag precision / recall | 0.0 / 0.0 | 1 flag raised in 3 hearings ("skipped audio span" with nothing found); 0 of 35 real problems (word, line and speaker errors) flagged |
| Name accuracy (draft / checked) | 1.0 / 1.0 | 18 name words |
| Speaker accuracy (all turns / named turns) | 0.22 / 0.83 | The first draft leaves most turns UNIDENTIFIED; the voice check proposed no relabels |
| Record start found | 3 of 3 | Within 0.21 s of the verified start |
| Real-time factor | 1.8 | Machine minutes per audio minute (mostly model loading on 1-minute files) |

What it showed (each is a lead for E-items, not yet acted on):
1. **Crosstalk is not flagged.** In `crosstalk` the Judge and Ms. Reyes overlap; the draft merged both into one garbled turn under one speaker ("I Judge, if may, report the was sent...") and **no review item was raised**. Section 9 B ("two people at once") is therefore not met.
2. **Speaker labels are the weakest link.** 78% of turns are UNIDENTIFIED or wrong after the machine's steps; the voice check had too few labeled lines to learn the voices. Target 6.3 is 98% "after check".
3. **The whispered aside was not missed** (text-to-speech "x-soft" is still clear); a quieter fixture is needed to test the sweep.
4. **A spelled name came out joined** ("WHITCOMB" for W-H-I-T-C-O-M-B) in `spelled`, while "R-E-Y-E-S" came out right.

Regression proof: the same run with one hearing deliberately made worse (one name misspelled, one speaker label removed, one 17-word turn deleted) exits 1 naming the four gated measures that got worse, and with `--no-log` leaves the log unchanged; `engine/tests/test_gold_harness.py` proves the same without models.

Real-model check (same set, `--model tiny.en`, a smaller and weaker recognizer): **exit 1**, failing on word error rate (0.0563 -> 0.0634) and undetected omissions (0 -> 1: a 3+ word stretch of the crosstalk hearing missing, no flag). It is logged as not passed and did not become the bar. Not every measure got worse: this draft split turns differently, so the voice check found enough labeled speech to propose relabels (speaker accuracy after the check 0.22 -> 0.52), and its flags were all real (precision 0.0 -> 1.0, 11 flags). With only 3 short hearings, one changed turn moves these numbers a lot; they show the rule working, not how good either model is.

**Review fixes, 2026-11-18 (after the run above).** A review of the Phase 6 diff led to these changes (each tested; QA log "Phase 6 review fixes"):
- **Possible crosstalk is now flagged.** Checked first against the data: a single-channel recognizer never gives overlapping word times (0 overlapping words on the crosstalk clip, at word level), so an "overlapping timestamps" rule would never fire. What it does is crowd the second voice's words into almost no time (six words all stamped at 38.72 s). A run of 3+ words each 0.03 s or shorter inside the record becomes a review item "Possible crosstalk: listen" (kind gap, subkind overlap, nothing proposed), counted in the heard-but-not-drafted row (a hard block). About 4 an hour on the one real 1.25-hour first pass on this PC (not yet checked by ear).
- Gold harness: the record search is gated (`records_missed`; a change that stops the machine finding the record start fails even though the harness then confirms the verified window); two name proposals on one line both apply; per-measure tolerances (0 for undetected omissions, missed record starts, inaudible false negatives, names and omission recall; 0.02 flag precision; 0.01 speaker accuracy; 0.005 word error rate), `--strict` for none.
- Re-run on the synthetic set (medium.en): **PASS**. The crosstalk hearing now raises 1 flag, on the garbled line, and it counts as real: flag precision 0.0 -> 0.5, flag recall 0.0 -> 0.11. Everything else unchanged (word error rate 0.056, speaker accuracy 0.22, names 1.0, 3 of 3 record starts found).

**Record search, speaker anchors, zero-guess drafting, 2026-11-19 (commit a35ab5b; QA log).** The record search now finds a call made with only the cause number and a name; the draft labels only the speaker turns it can be sure of; the draft no longer rewrites heard words from context. Scoring rule added (owner's): a word written over a verified `(inaudible)` is reported (`inaudible_written_over`) and fails the gate (`inaudible_false_negatives`) only when no word-level flag (inaudible, gap or name item) sent a person to that line. Synthetic gate on this code: **PASS**, every gated measure unchanged, speaker accuracy 0.22 -> 0.43 (all named turns right). The harness now ends its isolated engine and every stage it started when it stops, also after a hard kill (`stages.kill_tree` plus a Windows job object).
On the two real hearings (references still unverified, numbers provisional, not logged): real02's case call, which was read as just the number and a name, is now proposed within 2.25 s and accepting it no longer stalls the chain. On both hearings the draft anchored only the Court, so the speaker check learned one voice and, by the new single-voice-print guard, proposed nothing (speaker accuracy 0.13 and 0.0). An earlier run of real03 had one extra counsel turn, the Court handing the floor to named counsel, and reached 0.44: whether the voice check can run at all depends on a single turn split. That is the next speaker finding (QA log).

---

## 7. Hearing the audio

| Check | Status |
|---|---|
| Skipped-speech sweep runs on every job | DONE (stage exists); gate treatment: see M-1 |
| Heard-but-not-drafted check runs once the record window is confirmed | DONE |
| Recognizer failure modes handled: repetition loops, invented text over silence, spoken numbers and times | PARTIAL: loop and number cases covered in the new check; invented-over-silence needs a fixture |
| Enhancement or a larger model tested before adoption | NOT STARTED: evaluate (a) a large model re-decode on inaudible clips and (b) denoising, each against the gold set; adopt only on measured gain |
| Overlapping-speech handling | NOT STARTED: separation or dual-decode evaluated against the gold set |
| Audio input variants | NOT STARTED: silent start, truncated recording, mono/stereo, sample-rate mismatch, clipping, hum, very long files |

---

## 7A. Efficiency standard: speed and accuracy together

### Definition

**Efficiency is speed and accuracy together.** A transcript that arrives fast but needs heavy correction is not efficient. A transcript that is accurate but takes too long to produce is not efficient either. Neither is bought at the other's expense: **a speed gain is accepted only if the gold-set accuracy does not drop, and an accuracy gain is accepted only if its time cost is measured and justified.** Both are recorded in the gold-set results log (6.4).

The headline measure is **time to a verified-correct transcript, per audio hour** (machine time plus human time), at the accuracy targets in 6.3.

### What "100% efficiency" means here

It is a standard for the **process**. The machine will not be 100% accurate on every word, and the system never claims that. A person always makes the final word-level decision. The bar is:

1. **100% of work a machine can do reliably is automated**, with no step left for a person to remember to start.
2. **100% of flags reach a person**, and none is lost, skipped or buried.
3. **0 human minutes spent on work the machine could have done**, or on false flags.
4. **The accuracy targets (6.3) are met at the same time**, not traded away for speed.
5. **Every automated input stays editable.** Automation proposes; the reporter can always see it, change it and override it.

### Efficiency measures

These must be recorded per job before anything is optimized (E-12). Baselines are to be measured on the reference hearing first.

| Measure | Definition | Target |
|---|---|---|
| Real-time factor | Machine minutes to review-ready, per audio minute | Cloud GPU fast path (default, owner's decision 2026-11-19): 0.08 or better (~2-5 min per audio hour on serverless CUDA with parallel chunks). Local NVIDIA GPU: 0.2 or better. Local CPU-only strict mode (sealed/offline hearings): ~0.8-1.1 today on 4-thread laptop CPU |
| Human minutes per audio hour | Reviewer time, from first open to delivery | _(proposed)_ below the owner's manual baseline, measured in the pilot |
| Flag precision | Share of raised items that were real problems | 50% or better _(6.3)_ |
| Seconds per review item | Time from item shown to decision | _(proposed)_ under 15 for high-agreement items |
| Rework rate | Edits made after delivery, per page | Falls over time |
| First-pass delivery rate | Share of jobs delivered without a re-run | Rises over time |
| Idle time | Minutes a job waits for a person to start the next step | Near 0 for automatic stages |
| Cost of doubt | Extra machine time spent re-decoding uncertain spots | Reported, not hidden |

### Baseline measured 2026-11-17 (E-12): synthetic job only, NOT the reference hearing

How: `tools/e2e_synthetic.py` walks the whole path on the fictional 2-minute synthetic hearing (isolated engine on its own port, scratch folders), then `python -m pro_scripts.cli metrics <job_id>` (or `GET /api/jobs/<id>/metrics`) reads it back. Two complete runs, both PASS through delivery.

| Measure | Result (synthetic, CPU, `medium.en`) | How to read it |
|---|---|---|
| Audio length | 2.0 min | |
| Machine minutes to review-ready | about 4.0 in both runs | Stage times moved between runs (transcribe 18 s then 106 s) but the total did not: the first model load of each stage dominates on a short file |
| Real-time factor | about 1.9 to 2.0 | **Not comparable to the 0.5 quoted for the reference hearing.** On 2 minutes of audio the fixed cost of loading models in every stage swamps the per-minute cost. Use it only to compare the same file before and after a change |
| Human minutes per audio hour | 6.6 | **Meaningless here:** the script made 12 decisions in about 12 seconds. The measure works; the number needs a person |
| Seconds per review item | median 1 s, 90th percentile 4 s (n = 3) | Same: scripted, not a reviewer |
| Idle minutes | 0.0 | The script starts the next step at once |
| Retried or failed runs | 0 | |

**Reference hearing: not measured.** It needs a person, about an hour of CPU, and a redirected copy: copy `job.json` and the audio into a scratch folder, point `out_docx`, `work_dir` and `review_dir` there the way `tools/verify_reference.py` does, import the copy into an isolated engine (own port and settings file, scratch `jobs_root`, `data_root`, `delivery_dir`), run the chain and review it as normal, then run the metrics command. Never run the build on the original job (it overwrites a delivered file).

What the report does and does not measure (E-12): stage queue time, start, end, duration, attempts and exit status come from the stage log; human actions and the time between them come from the audit log, with time the machine was running taken out of each gap and gaps over 5 minutes counted as breaks. There is no "item shown" event, so reading time before a person's first action is not counted: human minutes are an estimate, and a floor. The report holds ids, counts and times only (tested: no transcript text, names or notes come out).

### Where the current system is below this standard

Each gap becomes an E-item in section 15.

| Area | Today | Gold standard |
|---|---|---|
| **Intake** | A person creates a job and uploads audio in the UI. There is no watch folder. | Drop a file in an inbox folder; a job is created and the chain starts, with the case details read from the file name and folder where possible. |
| **Recognizer prompt (expected names)** | Built in several places from the names entered for the case, using a fixed "Court hearing. ..." template. Editing it in the UI is unconfirmed. Nothing reads names from case documents. | Automated **and editable** (see below). This is a selling point: a reporter can see why each name is there and correct it. |
| **Chain** | Runs transcribe, find call, draft, align, speakers. The skipped-speech sweep and inaudible recovery are separate stages a person must start. | The whole chain runs unattended, stopping only where a person must decide. |
| **Speed** | CPU only, `int8`, 4 threads. About 0.5x real time. A 4-hour file takes about 8 hours. | GPU auto-detected and used when present; parallel windows; compute spent only where doubt is (cascade); review can start before processing ends. |
| **Names** | Flagged for a person. | Multi-decode agreement runs automatically at every occurrence of a known name; the person accepts or rejects with the clips beside it. |
| **Draft quality** | Rules-based first draft. | Measured against hand-built transcripts on the gold set; the gap closed with data. |
| **Review work** | Items are listed; bulk-accept exists. | Queue sorted by impact; one-key decisions; clip auto-plays; seconds per item measured. |
| **Waiting** | A job can wait for someone to start a step; a long run can be interrupted by sleep. | No idle waiting on automatic stages; the person is notified only when a decision is needed. |
| **Measurement** | Stage durations are stored; human time and per-step cost are not. | Every stage and every human action is timed in the audit log. |

### Processor benchmark on real audio, 2026-11-19 (E-4; no GPU on this PC)
Two real hearings (real02: 9.0 minutes of audio; real03: 12.1 minutes), each run through the whole chain in the isolated engine, on the processor with 4 threads (today's setting) and with 8. Machine seconds per stage:

| Stage | real02, 4 threads | real02, 8 threads | real03, 4 threads | real03, 8 threads |
|---|---|---|---|---|
| Transcription | 418 | 401 | 407 | 535 |
| Skipped-speech sweep | 164 | 119 | 160 | 184 |
| Name check at the audio | 629 | 568 | 408 | 427 |
| Everything else | 8 | 4 | 4 | 4 |
| **Whole chain (wall clock)** | **1234** | **1107** | **994** | **1165** |
| Real-time factor | 1.10 | 0.98 | 0.79 | 1.00 |

Reading: 8 threads was 10% faster on one hearing and 17% slower on the other, so it is NOT adopted (the default stays 4; this laptop has 8 logical threads on fewer real cores). The name check at the audio is 40-50% of all machine time, more than transcription itself: that is the first speed target (batch its re-decodes, or fewer decodes per mention), measured against the gold set. A GPU cannot be measured here.

### E-4 part 2: name check speed-up, redraft speakers, prevent sleep

**Name check at the audio (was 40-50% of machine time).** Two changes, accuracy-preserving by construction:
- Each mention is re-listened on a tight window: +-2.5 s around its words in the first-pass transcript (found as written, as expected, or as the closest-sounding word); a line it cannot be found in falls back to the position estimate, now capped at 7 s; merged clips are capped at 20 s (was 16 s windows, 60 s clips).
- Early exit: a clip is first decoded at normal gain by both models. When every name in it is heard as written by at least 2 of those decodes and none is a spelling the reporter expects differently, that settles it ("verified" needs 2 agreeing decodes; more decodes could only add). Any other clip is re-listened exactly as before (all four decodes over the earlier, wider window) and only those four are judged.
- A first version used the tight window for the full pass too; on one real hearing that lost a real flag (the draft had the wrong word where a name was expected; the old four decodes agreed on what was really said, the tight window gave too little context). The final version above keeps every doubt and proposal on the old evidence; it was re-measured.

| | real02, before | real02, after | real03, before | real03, after |
|---|---|---|---|---|
| Name check (s) | 629 | 426 | 408 | 368 |
| Clips settled at normal gain | - | 11 of 14 | - | 5 of 9 |
| Name outcomes | 13 verified, 1 doubt | 13 verified, 1 doubt (same item) | 7 verified, 4 unconfirmed, 0 items | same |
| Whole chain (s) | 1234 | 843 | 994 | 954 |

The real02 "before" run was at night and its transcription and sweep were also slower (418 vs 285 s, 164 vs 113 s) with no code change there, so its whole-chain number overstates the gain; real03 (transcription 407 vs 417 s) is the cleaner comparison. Synthetic set: name check 152/134/187 s -> about 80/37/100 s, every mention still verified, regression gate PASS with every gated measure unchanged.

**Redraft keeps speakers.** The Workspace "draft again" now runs the same speaker naming as the automatic draft, and a redraft for a changed record window carries each speaker label already set onto the new turn it overlaps in time (only when the old alignment belongs to the current draft; never a guess from mismatched times). The roster the reporter built is kept for every code still in use. On real02/real03 the speaker score stays 0: nobody introduces themselves in their first passes, so the automatic naming names no one even on a first draft; carrying labels helps once a person or the voice check has named speakers.

**Prevent sleep (M-6, part).** While a stage runs, the engine's worker thread asks Windows to stay awake (SetThreadExecutionState with ES_CONTINUOUS | ES_SYSTEM_REQUIRED), always withdrawn afterwards, also on failure; the gold harness does the same for its whole run. The display can still turn off; a closed lid or choosing Sleep still sleeps.

**Device logging.** The device each attempt really used is recorded on the run, so a retry on the processor after a graphics-card failure no longer shows the card.

### The automated, editable recognizer prompt (design)

Whisper accepts only a short prompt (roughly the last 200 tokens count), so the list must be **ranked**, not just collected.

1. **Sources, each shown with its origin:**
   - the case and party names entered on the job;
   - uploaded case papers (notice of hearing, docket sheet, charging document, motion, prior transcripts of the same case), read for names, cause number and court;
   - the per-case glossary (carried across later hearings of the same case);
   - a reusable directory of judges, court staff, reporters and regular attorneys for the court;
   - names the recognizer wrote two different ways in the first pass (offered as suggestions to add).
2. **Ranking:** most likely and most confusable names first, so truncation never drops the important ones. Show the cut line.
3. **Editable:** an "Expected names" panel where the reporter can add, remove, reorder, pin, and give a preferred spelling and spoken variants. Pinned entries are never dropped. The reporter's edits always win.
4. **Auto-built, never hidden:** the panel is filled automatically at intake; nothing is final until the reporter has had a chance to edit it.
5. **Recorded:** the exact prompt used is stored with the job and in the review notes, so a result can be reproduced.
6. **Measured:** the gold set compares prompt-on against prompt-off and reports name accuracy for each, so the feature is shown to help.

### Speed levers (each measured against the gold set before adoption)

- **Cloud GPU fast path (default, owner's decision 2026-11-19):** run this same verification pipeline (first pass, no-VAD sweep, multi-decode name check, inaudible recovery, voice prints) on an ephemeral, zero-retention serverless CUDA GPU worker (e.g., Modal/RunPod) behind `cloud_api` with parallel chunks, targeting ~2-4 min per audio hour on any laptop. Keep **Local Strict Mode** as the on-device toggle for sealed/juvenile/offline hearings and PCs with a local NVIDIA GPU.
- Auto-detect a GPU and use it (largest single gain); fall back to CPU with a plain message.
- Decode windows in parallel across cores or devices.
- Cascade: a fast model first; a larger model only on the stretches the fast one was unsure about. Compute goes where doubt is.
- Batch the inaudible re-decodes.
- Progressive availability: early pages open for review while later stages run.
- Preflight and auto-configure by hardware (also M-6).
- Cache what is reusable (audio decode, first-pass results) so a re-run never repeats work.

---

## 8. Inaudibles, names and speakers

### Inaudibles
- [ ] Every `(inaudible)` is re-listened before delivery; the gate stays blocked until each is decided. (DONE in the gate)
- [ ] A filled word needs agreement between two decodes **and** a person's accept. (DONE)
- [ ] Spot-check: at least 20% of filled words per hearing by hand; 100% of any that change meaning (numbers, negations, names, dates).

### Names
- [ ] Verify every proper name at the audio; never from a template. (SOP step 8)
- [ ] Keep a per-case glossary; flag a name that appears two ways in one draft.
- [ ] Keep a confusable-names list per case.
- [ ] Verify spellings against the cause number, charging documents and exhibits.

### Speakers
- [ ] Voice-print self-test above 90% before labels are trusted.
- [ ] A person reviews Q/A swaps, turns under half a second, and judge and attorney labels on every examination.
- [ ] A speaker with too little speech is marked "not voice-checked", never silently passed. (PARTIAL; 2026-11-19: with only one voice print the check proposes no relabels and the row says "not voice-checked")

---

## 9. Edge-case and fault-injection matrix

Goal: each row has a fixture (a fictional input that triggers it) and an automated test that checks three things: the message is plain, the gate stays blocked, and nothing downstream ran on bad data. A fault-injection test mode makes the failure on demand.

**Fault-injection test mode (M-5, 2026-11-18):** `engine/pro_scripts/faults.py`. Honored only when the engine runs with `PRO_SCRIPTS_FAULT_MODE=1` (tests and development; never set in normal use). `PRO_SCRIPTS_FAULTS="transcribe=oom,findcall=malformed_output*1"` swaps the named stage's command for a stand-in that fails the way the real failure does: `corrupt_audio`, `killed`, `malformed_output`, `missing_output`, `timeout` (hang), `oom`, `disk_full` (half-written result), `file_locked`; `*n` fires on the first n attempts only. The suite `engine/tests/test_fault_injection.py` drives the real app hooks, runner, chain and gate on a fictional job with a fake pipeline that writes the real result files, and asserts the three things above for every fault. Rows marked NOT BUILT have no fixture yet.

### A. Audio
| Case | Expected behavior | Status |
|---|---|---|
| Silent start | Case call still found; record unconfirmed until a person confirms | NOT BUILT (needs real audio through the real recognizer; the "no case call" path below covers a recording where nothing is found) |
| Recording stops mid-hearing | Flag a truncated recording; no certificate language implying completeness | NOT BUILT |
| Multiple files for one hearing | Joined in order with seams recorded, or refused with a clear message | DONE (refused, M-7): the New Job box refuses several dropped files instead of keeping the first; a second upload to a job that has a recording is refused unless the person chooses Replace; the watch folder holds files named as numbered parts ("Part 2", "2 of 3", and a lone "Part 1") with a plain note instead of making one job per part. Joining is NOT built |
| Very long file (4h+) | Memory-safe; progress shown; estimated time shown up front | NOT BUILT (M-6, E-11) |
| Mono / stereo / sample-rate mismatch | Normalized; no crash | NOT BUILT |
| Clipping, heavy hum | Decoded or flagged, never silently dropped | NOT BUILT |
| Phone-in speaker | Low-quality voice flagged; speaker check marked weak | NOT BUILT |
| Corrupt file | Plain sentence; log holds the traceback | DONE (fault `corrupt_audio`: halts the chain, gate blocked) |
| Very short or silent clip | Handled or refused with a plain message | DONE (M-7): nothing recognized, the record item says no case call was found, the draft says no speech was recognized, delivery blocked |

### B. Speech
| Case | Expected behavior | Status |
|---|---|---|
| Two people at once | Kept word for word where decodable; otherwise an inaudible item | PARTIAL (2026-11-18): flagged for a person ("Possible crosstalk: listen") when the recognizer crowds 3+ words into almost no time; caught on the synthetic `crosstalk` hearing. Not yet checked by ear on real hearings; nothing is transcribed for the second voice |
| Whisper or aside | Raised by the sweep or the heard-but-not-drafted check | MEASURED: synthetic gold hearing `aside` |
| Foreign-language phrase | Flagged for a person; never translated silently | NOT BUILT |
| Spelled-out name | Joined into the hyphenated form, letters exactly as heard (never "corrected" to a nearby word) | DONE; also MEASURED: synthetic gold hearing `spelled` |
| Numbers, dates, times read aloud | Written per handbook | DONE |
| Recess mid-hearing | Handled per format rules | NOT BUILT |
| Repetition loop, invented text over silence | Not written into the draft; raised for review | NOT BUILT |

### C. Structure
| Case | Expected behavior | Status |
|---|---|---|
| Same case called twice | Both calls found; person chooses | DONE (M-7): no proposal; the item lists each call with its time, one click puts it in Start; accepting without choosing is refused with the reason |
| Second case in the same file | Record window limited to the confirmed case | DONE (M-7): the proposed end stops before the other case's call (or at this case's recess before it), and the item says so; a case called before this one is noted |
| Never reaches a case call | Record stays unconfirmed; delivery blocked | DONE (M-7) |
| Case called with only the cause number and a name (no "next matter", no "versus") | Proposed as the call, a person confirms | DONE (2026-11-19): a weak start candidate from the pipeline's record search; exactly one place with the cause number and the defendant's name together is the call; a lone "Okay." just before it starts the record. Measured on one real hearing (see 6.5) |
| Very short clip | Handled or refused with a plain message | DONE (see A) |
| Two case calls, neither matching the job | Person chooses | DONE (M-7) |

### D. Names
| Case | Expected behavior | Status |
|---|---|---|
| Name said two ways; nickname vs. legal name | Flagged for a person | PARTIAL (2026-11-19): a heard word close to a name spelled out in the hearing, and a spelling one letter off the word beside it, become name review items and expected-name suggestions; the text is never changed. Nicknames vs. legal names: NOT BUILT |
| Similar surnames | Confusable-names list; verified at the audio | PARTIAL (E-7 checks every expected-name mention at the audio; no confusable-names list) |

### E. System and operations
| Case | Expected behavior | Status |
|---|---|---|
| Engine restart mid-run | Stuck runs closed as failed | DONE |
| Process killed (no traceback) | Plain sentence; chain halted | DONE (fault `killed`) |
| Step hangs with no output | Stopped and reported, never waits forever | DONE (M-5): a run whose log and progress do not change for 60 minutes (`STALL_S`) is stopped and fails with a plain sentence (fault `timeout`) |
| Step exits normally but its result is missing, old, half-written or garbage | Never read as "found nothing" | DONE (M-5): every successful run's result files must exist, be written by that run, parse, and have the fields readers need; otherwise the run fails plainly. Files a failed run left are moved aside as `*.incomplete` (faults `malformed_output`, `missing_output`, `disk_full`) |
| Out of memory | Retry smaller model, then plain error | DONE (M-3; fault `oom`) |
| Full disk | Run fails with a plain sentence; no partial files left looking complete | DONE (fault `disk_full`) |
| Windows long path | Capped names; run fails closed | DONE |
| OneDrive file lock | Retry, then a plain error | DONE (M-5): a stage that hits a locked file is tried once more after 10 s, then fails plainly (fault `file_locked`); the engine's own reads and atomic replaces retry for up to 2 s when Windows briefly refuses a file being replaced |
| Builder refuses the part files | Plain error, never a crash | DONE (M-5): the builder's `SystemExit` becomes an ordinary error; the stage worker survives it |
| Two runs on the same job | Second refused or queued | DONE (queued, never at the same time; test) |
| Browser closed mid-build | Build continues; result visible on return | NOT TESTED (builds run in the engine, not the browser) |
| Hard crash during review | Edits and decisions not lost | DONE (M-4) |
| Machine sleeps during a long run | Prevented while a run is active | NOT BUILT (M-6) |

---

## 10. Format, build and delivery

- [ ] `tools/verify_reference.py` run after every change; must print `PASS: true` (63 pages, 0 problems, text identical). **DONE** as a tool; run it every time.
- [ ] Delivered file passes every format check: 25 lines per page, 55 characters, index, certificate pages, no leftover placeholders. (DONE in build checks)
- [ ] Rebuild after any edit; exports match the current build. (DONE)
- [ ] A person proofreads the cover, appearances and certificate. The real reporter name and CSR number belong in the reporter profile and the deliverable only, never in the repo.
- [x] Every export from a job that has not cleared the gate carries a visible "DRAFT: NOT CERTIFIED" marker. **DONE** (M-2).
- [x] The "Mark as Delivered" action stays disabled while any item is red, amber or yellow-undecided. **DONE** (M-1).
- [ ] Temp files are removed after delivery. (NOT STARTED)

---

## 11. Safety, privacy, operations

### 11.1 Confidentiality and data handling
- [ ] No real client data in the app, tests, fixtures, screenshots or commit history of the public repo. (Policy; scan before every push: **NOT STARTED** as automation.)
- [ ] Written retention rule: how long audio, drafts and deliverables are kept, and how they are deleted. **OPEN**
- [ ] Logs and audit entries: confirm what client text they contain; keep client text out of error reports. **NOT STARTED**
- [ ] Access: the engine serves local hosts only (DONE). If it is ever exposed beyond one PC, add authentication first. **OPEN**
- [ ] Secrets: keys in environment variables only; the cloud service refuses to start outside development with default signing secrets. (DONE)
- [ ] Cloud GPU fast path audio handling (**DECIDED 2026-11-19; implementation pending**): run our own ephemeral, zero-retention CUDA container behind `cloud_api` (encrypted in transit, audio and temp files wiped immediately upon job completion, zero third-party AI training or storage); disclose in client/court terms (section 12) and log every cloud run. **Local Strict Mode** stays built-in for sealed/restricted hearings where audio must never leave the PC.

### 11.2 Backup and recovery
- [ ] Job folders are backed up outside OneDrive sync (OneDrive is not a backup). **NOT STARTED**
- [ ] A restore is **tested**: delete a copy, restore it, rebuild, run `verify_reference.py`. **NOT STARTED**
- [ ] Audit log integrity: entries are append-only; deliveries record the transcript hash and the audio hash they were built from. **PARTIAL** (audit log exists; hash binding not confirmed)

### 11.3 Reproducibility
- [ ] Model names and versions, pipeline version and commit are stamped on every deliverable's review notes and the audit log. **NOT STARTED**
- [ ] Dependencies pinned; a model upgrade is a change that re-runs the gold set. **NOT STARTED**
- [ ] Every pipeline or builder change is logged in `pipeline/CHANGELOG.md` and is backward compatible. **Policy**

### 11.4 Performance and capacity
- [ ] Documented speed: about 0.5x real time on the reference PC, so a 4-hour file takes about 8 hours.
- [ ] Preflight before a run: free disk, free RAM, audio length, estimated time shown to the person; refuse to start if they cannot be met. **NOT STARTED**
- [ ] Auto-select a smaller model when RAM is short, and say so. **NOT STARTED**
- [ ] One heavy run at a time; a clear queue. (DONE: runner queue)
- [ ] Turnaround expectations stated to clients per audio hour. **OPEN**

### 11.5 Observability and support
- [ ] Per-job run metrics (stage durations, retries, failures). **PARTIAL**: durations and statuses are stored.
- [ ] A one-click diagnostics bundle (versions, logs, stage table) with client text removed. **NOT STARTED**
- [ ] Plain-language messages for every known failure. **PARTIAL** (table in `stages.py` covers the common ones; extend as new ones are found)

### 11.6 Install and upgrade
- [ ] Setup run on a clean Windows PC, including a deep folder path and a OneDrive-synced folder. **NOT STARTED**
- [ ] Documented upgrade steps and a rollback. The engine and cloud service do not reload on code changes; restart after upgrading. **PARTIAL** (README notes the restart)
- [ ] Do not install into the pipeline venv; the app venv is separate. **Policy**

---

## 12. Legal, professional and commercial

| Item | Status |
|---|---|
| Who certifies. A licensed reporter reviews and signs; the software never certifies on its own | **OPEN**: confirm with the reporter and the jurisdiction's rules |
| Disclosure of AI assistance to clients and, where required, to the court | **OPEN** |
| Client terms: scope, turnaround, accuracy language, liability, data handling | **OPEN** |
| Insurance or professional-liability implications of AI-assisted transcripts | **OPEN** |
| Real payment processing, refunds, sales tax (the wallet is simulated) | NOT STARTED |
| Pricing basis: per page, metering all pages | Decided |

---

## 13. Human review quality

- [ ] A second pair of eyes for deliveries: either a second reader or a recorded sampling check (for example, one hearing in five). **OPEN**
- [ ] Sign-off record on every delivery: who proofread, who decided the flags, date. (Audit log records decisions; add an explicit sign-off.) **PARTIAL**
- [ ] Alert-fatigue watch: if flag precision falls below the target, tune the check before shipping; too many false flags teach reviewers to click Accept.
- [ ] Reviewer training note: what each item type means and what a good decision looks like. **NOT STARTED**

---

## 14. Pilot (shadow mode)

Before relying on the system, run it beside the normal manual process.

| Step | Requirement |
|---|---|
| Scope | 3 to 5 live jobs, Texas UFM court hearings only |
| Method | Produce each transcript both ways; compare time and errors against the manual version |
| Record | Minutes per audio hour, flags raised, flags that mattered, errors found after delivery, anything the app missed |
| Exit | Meets the section 6.3 targets, and no error reached a client that the gate should have caught |

Status: **NOT STARTED.**

---

## 15. Gaps to build, in order (M = must fix before release)

| ID | Item | Why it matters | Status |
|---|---|---|---|
| **M-1** | Four-state gate (Passed / Flagged / Failed-Not run / Stale) applied to every checklist item; a failed or skipped stage can never read as zero findings; "Mark as Delivered" blocked on red and amber | The golden rule; the one that could let a bad transcript through | DONE (verified 2026-11-17) |
| **M-2** | "DRAFT: NOT CERTIFIED" marker on every export until the gate is green | Exports from uncleared jobs currently look final | DONE (verified 2026-11-17) |
| **M-3** | Retry-then-degrade: transcribe (smaller model, shorter windows), build (temp-copy retry, DOCX-only fallback) | Out-of-memory and LibreOffice hangs are the likeliest real failures | PARTIAL (2026-11-17): build side DONE; transcribe retries with a smaller model but not shorter windows (needs a pipeline change; see section 9) |
| **M-4** | Keep unsaved typing safe every few seconds; crash recovery | A hard crash must not lose a reviewer's work | DONE (2026-11-17), as designed below: saved edits were already crash-safe; typed-but-unsaved text is now kept on this PC and offered back |
| **M-5** | Fault-injection test mode plus the first dozen edge-case fixtures (section 9) | Makes "battle tested" repeatable | DONE (2026-11-18): `pro_scripts/faults.py` (test mode, off unless `PRO_SCRIPTS_FAULT_MODE=1`; 8 fault kinds) and `tests/test_fault_injection.py` (19 tests through the real app, runner, chain and gate: plain message, gate blocked, nothing downstream). Faults it exposed, all fixed: no check that a finished step left a usable result; no stall watchdog; full disk and locked files had no plain message or retry; a failed review-list refresh left the chain saying "next" forever; Windows read/replace races; the builder's `SystemExit` could kill the stage worker thread; the sweep finishing after the draft sent automatic jobs back to "make the draft again" (a Phase 5 bug). Section 9 lists, row by row, what has a fixture and what does NOT |
| **M-6** | Prevent sleep during a run; preflight disk/RAM/time; auto-select model by RAM; delete temp files after delivery | Long runs and low-memory machines | PARTIAL (2026-11-19): prevent sleep DONE (`pro_scripts/awake.py`: held while a stage runs and during a gold-harness run, always released; tested with the Windows call replaced). Preflight, model by RAM, temp cleanup: NOT STARTED. **Found 2026-11-19:** the keep-awake request does not stop Modern Standby after a power-source change (a gold run slept 11 hours), and the stall watchdog then counts the sleep as "no progress" and stops the run; both open |
| **M-7** | Structural edge cases: multiple case calls, multiple files per hearing, multi-defendant dockets | Real dockets have them | PARTIAL (2026-11-18): `items.record_structure` + `tests/test_record_structure.py` (17 tests). Same case called twice, or two calls matching nothing: no proposal, the person chooses from the listed calls (Workspace shows the note and one-click choices). Another case called after this one: the proposed end stops before it, with a note. No case call: nothing proposed, delivery blocked. Several recordings: refused, never silently joined or dropped (New Job box, upload without Replace, watch-folder numbered parts held). **Not done:** joining parts in order with recorded seams; a record made of two separate windows (a case called, passed, and called again where both stretches belong in the transcript); multi-defendant dockets (one call naming several defendants) are not treated specially |
| **M-8** | Gold-set harness with the metrics in 6.2 and the results log | Nothing else can be called measured without it | DONE as a harness (2026-11-18; 2026-11-19: the harness ends its isolated engine's whole process tree on any exit, and the owner's inaudible scoring rule is in): `tools/gold_eval.py` (isolated engine, runs the chain, scores, logs, exit 1 on a worse gated measure, `--rescore` for saved runs), scoring in `pro_scripts/gold.py` (17 hand-made-example tests), log and rule tested in `tests/test_gold_harness.py`; 3 synthetic hearings (`make_synthetic_hearing.py --gold`). The gold SET is still synthetic only: no real person-verified hearing is in it yet (section 6.1). Review time needs a person and is not measured |
| **M-9** | Version stamping, dependency pinning, and the hash binding of audio, transcript and model versions to each delivery | Reproducibility and an evidence trail | NOT STARTED |
| **M-10** | Backup outside OneDrive plus a tested restore | A single sync problem should not lose a job | NOT STARTED |
| **M-11** | Supported-scope table shown in the app; non-verified types labeled "preview" | Honest claims | NOT STARTED |
| **M-12** | Override policy decided and implemented | Needed before the gate can be trusted | DONE (owner's decision 2026-11-18): overrides stay OFF by default (`allow_gate_overrides`). **Never overridable**, whatever the setting: record start, every (inaudible), skipped speech, heard-but-not-drafted speech and possible crosstalk, blocking format problems, a build not made from the current draft, and any check that did not run or failed. **Advisory** (typed reason of 10+ characters, only when switched on): the speaker check when flagged, including a clean run whose voice prints could not be built (a reporter who knows the voices attests to them); the name check only when STALE (open name findings are decided one by one; 6.3 says a person confirms every name); a PDF whose page count is off while the Word file is clean. A Word-only build stays a non-blocking warning. Every override used is printed into the delivered REVIEW_NOTES and kept on the delivery record and audit log; overrides are void when the draft or the row's findings change |
| **M-13** | Legal and certification decisions (section 12) | Required before client use | OPEN |
| **S-1** | Evaluate larger-model re-decode and denoising against the gold set | Targets the real problem (inaudibles, missed speech) | NOT STARTED |
| **S-2** | Evaluate overlapping-speech separation and a diarization model | Crosstalk, speaker accuracy | NOT STARTED |
| **S-3** | Optional "suggest, never apply" assistant for names (small LLM), off by default | Convenience; only after the gold set | NOT STARTED |
| **S-4** | Learn from corrections: log accepts and rejects, use them to tune thresholds and per-case vocabulary | Improves over time at no model cost | NOT STARTED |
| **S-5** | Diagnostics bundle, mount or remove `ProcessingScreen.tsx`, reviewer training note | Support and clarity | NOT STARTED |

### Efficiency items (section 7A)

"Must" items are required before the product can claim to be efficient (speed and accuracy together); they also block release.

| ID | Item | Priority | Status |
|---|---|---|---|
| **E-1** | Watch-folder inbox: drop a file, a job is created, the chain starts; case details read from file and folder names where possible; duplicates and half-copied files handled | Must | DONE (2026-11-17): `pro_scripts/inbox.py`; off until a person sets a folder in Settings; waits until a file stops changing; same recording never makes two jobs (content hash); non-audio skipped with a note; unreadable audio fails closed; the inbox is never written to unless "move processed files" is turned on; every event in `inbox_log.jsonl`; Jobs-screen indicator. Verified live with real WAV files; MP3, M4A and the other types are checked by file header only and were not tried with real files. Starting the REST of the chain unattended is E-3 |
| **E-2** | Automated, **editable** recognizer prompt: built automatically from the job, case papers, per-case glossary and a court directory; ranked, with a visible cut line; editable "Expected names" panel with sources, pins, spellings and variants; exact prompt stored with the job; measured prompt-on vs prompt-off | Must | PARTIAL (2026-11-17): `pro_scripts/names_prompt.py` is now the one place the prompt is built (the 4 old places call it); sources: job, case papers, case glossary, court directory; ranked; cut line; editable Expected names panel (add, remove, reorder, pin, respell, variants; the reporter's edits win and survive refreshes); exact prompt stored on the job and in the audit log; first-pass double spellings offered as suggestions only; engine hook to turn the prompt off and on for the gold set. **Not done:** the prompt is not written into the review notes (the build makes that file and would overwrite it); token counts are a cautious estimate (no tokenizer in the app environment); the court directory has an API but no screen to edit it; spoken variants are used by the name check at the audio (E-7), not by the text-only glossary scan |
| **E-3** | Whole chain unattended: sweep, inaudible recovery, heard-but-not-drafted and name verification run automatically; the system stops only where a person must decide | Must | DONE (2026-11-18): `pro_scripts/chain.py`. Before the record is confirmed the job transcribes, finds the record, drafts, aligns and runs the speaker check by itself; the person's record confirmation (by item or directly on the waveform) starts the skipped-speech sweep, inaudible recovery and the name check at the audio; the heard-but-not-drafted check runs whenever a stage finishes. The status is derived from the logs every time (no stored state to fall out of step after a crash). A failed, interrupted or cancelled step halts everything after it, is audit-logged (`chain_halted`), and shows in the Workspace and in an Action required list on the Jobs screen, with Resume. Steps made stale by the confirmation itself re-run automatically; steps made stale by the person's review edits are listed and brought up to date with one click ("Bring checks up to date"), never re-run in a loop. A job not started automatically (an import) can be switched on from the Workspace. Verified: `tools/e2e_synthetic.py` now lets the chain do the work and passes through delivery. **Not checked in a browser:** the new banner buttons and the Jobs-screen list (type-checked, built and unit-tested only). All stages still share one queue, so a long name check holds other jobs' steps |
| **E-4** | Speed: GPU auto-detect and use, parallel windows, batched re-decodes, caching; plain message on CPU fallback | Must | PARTIAL (2026-11-18): GPU auto-detect DONE (`pro_scripts/compute.py`): the recognizer (faster-whisper / CTranslate2) can only use an NVIDIA card through CUDA (it has no DirectML or Apple MPS path), so "auto" = CUDA float16 when the pipeline's Python sees a CUDA device, else the processor with int8 (as before), with a plain sentence on `/api/health`; Settings keys `compute_device` (auto/cpu/cuda) and `cpu_threads` (default 4); every stage gets `CRP_DEVICE`/`CRP_COMPUTE_TYPE`/`CRP_CPU_THREADS` and records them on the run; a CUDA failure mid-step is retried once on the processor; the shared pipeline reads them in `common.model_options()` (unchanged with none set; logged in its CHANGELOG) and falls back to the processor if a model cannot load on the card. **Not measured on a GPU: this PC has Intel Iris Xe graphics only.** Model loading: measured 7.5-9 s per load, about 55 s per job (medium.en loads in 5 stages, distil-large-v3 in 2); NOT changed (each stage is its own process; sharing one loaded model needs a long-lived model process, a design change for the owner to approve). Name check sped up (tight windows from the first pass's word times, early exit when every name in a clip is heard as written at normal gain; unsettled clips get exactly the old four-decode pass): 629->426 s and 408->368 s on two real hearings, name outcomes identical, synthetic gate PASS. Parallel windows, batched re-decodes, caching: NOT STARTED. **Owner's priority shift (2026-11-19):** stop chasing marginal laptop-CPU speedups; the primary next E-4 milestone is wiring a zero-retention serverless CUDA GPU worker behind `cloud_api` (`cloud_transcription: "simulated"` -> `"live"`) running the full verification chain with parallel chunking, validated against the gold set (7A). Local Strict Mode stays intact for sealed/offline cases and local NVIDIA PCs. See 7A |
| **E-5** | Cascade: fast first pass; larger model re-decode only on low-confidence spots; extra compute reported as "cost of doubt" | Should | NOT STARTED. Groundwork 2026-11-19: the first pass keeps each word's probability, and `tools/word_confidence.py` measures it against the gold set. On 2554 words (mostly unverified references) a low probability is a weak signal: 51% precision at p < 0.40 for 16% recall; names and numbers 55-65% at p < 0.7-0.8 on small counts. Nothing is flagged from it yet (QA log) |
| **E-6** | Review speed: queue sorted by impact and confidence; one-key accept/reject; clip auto-plays; jump to next unresolved; seconds per item measured | Should | PARTIAL: queues and bulk-accept exist |
| **E-7** | Automatic multi-decode name verification at every known-name occurrence, presented as accept/reject with clips | Must | PARTIAL (2026-11-18): `pro_scripts/name_verify.py` + `name_verify_worker.py` (runs with the pipeline's Python and reuses its multi-decode; the shared pipeline is unchanged). Every occurrence of an expected name, its spoken variants, and a titled surname ("Ms. Reyes") inside the confirmed record is re-listened four times (2 models x 2 gains). Heard as written: counted, no item. Draft spelling not heard but the expected spelling heard by 2+ decodes: an item WITH the change, for a person to accept. Decodes agreeing on a different spelling: an item without a change, to listen to. Nothing clear either way: counted only (raising those would bury real flags, 7A). Nothing is ever written to the transcript without a person. Text-only glossary items get the same audio evidence and lose their proposal if the audio does not agree. The delivery checklist requires this check (run, not failed, current) on automatic jobs with a recording. Verified on the synthetic hearing: 4 of 4 name mentions heard as written. **Not done:** the plan's live test with a name deliberately misspelled in the draft (the change and doubt paths are unit-tested only); cost on a long hearing not measured (140 s for 4 mentions in 2 minutes of audio, mostly model loading) |
| **E-8** | Draft quality measured against hand-built transcripts; the gap closed with data; rework (edit distance, draft to final) tracked per job | Should | NOT STARTED |
| **E-9** | Progressive availability: review early pages while later stages run | Should | NOT STARTED |
| **E-10** | No idle waiting: the person is notified only when a decision is needed; live per-stage `%` progress in the Jobs table (`STATUS` column, wired from existing `stage_progress` SSE events); queue priorities for rush jobs; time estimates shown up front | Should | NOT STARTED |
| **E-11** | Capacity: queue limits and per-job resource preflight tied to M-6 | Should | NOT STARTED |
| **E-12** | Instrumentation: every stage and every human action timed in the audit log; baseline measured on the reference hearing **before** any optimization | Must (do first) | PARTIAL (2026-11-17): instrumentation DONE (`pro_scripts/metrics.py`, `cli metrics`, `GET /api/jobs/{id}/metrics`, 13 tests); synthetic baseline recorded in 7A; baseline on the reference hearing NOT yet measured |

Order for E items: **E-12 first** (you cannot improve what you do not measure), then E-2 and E-1 (intake and the editable prompt), then E-3 and E-7 (the unattended chain and name checks), then E-4 (speed), then the rest. Every E item is accepted only under the speed-and-accuracy rule in 7A.

M items block release. S items improve it.

---

## 16. Release gate

Do not release (or accept paid client work) until **every** line below is true.

- [ ] M-1 through M-13 are done, or each remaining one has a written, owner-signed reason it does not apply.
- [ ] The gold set exists (section 6.1) and the latest run meets every 6.3 target.
- [ ] The fault-injection suite passes (section 9), with a fixture for every row.
- [ ] A pilot of 3 to 5 live jobs met its exit criteria (section 14).
- [ ] A person has proofread a full real hearing built by the app, including the certificate pages.
- [ ] `pytest` (engine and `cloud_api/tests`), `vitest`, `tsc -b`, `npm run build` and `tools/verify_reference.py` all pass on the release commit.
- [ ] A clean-machine install and a restore from backup were both tested.
- [ ] The "Must" efficiency items (E-1, E-2, E-3, E-4, E-7, E-12) are done, the efficiency measures in 7A are recorded, and the targets are met without any drop in the 6.3 accuracy targets.
- [ ] The supported-scope table is current and shown in the app.
- [ ] Open items in section 12 are answered.
- [ ] No real client name, cause number, or client text exists in the repo or its history.

### Sign-off

| Role | Name | Date | Signature |
|---|---|---|---|
| Release owner | | | |
| Reporter who proofread the pilot | | | |
| Reviewer of the test results | | | |

---

## 17. Maintenance

- Re-run the gold set after any change to a model, threshold, filter, or the pipeline, and record both the accuracy scores and the efficiency measures (7A). A change that improves one and worsens the other is not accepted until the trade is justified in writing.
- Re-run the fault-injection suite after any change to stages, the runner or the gate.
- Review this file at every release and after any incident. Update the statuses, the date and the version.
- Any delivered transcript later found wrong triggers a short written review: what the gate should have caught, what check is added.
