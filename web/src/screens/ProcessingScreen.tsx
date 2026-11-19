import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Check, ChevronDown, ChevronRight, Download, Play, RefreshCw, Sparkles, Square, Terminal, Upload, Volume2 } from 'lucide-react';
import { api, ApiError } from '../api/client';
import type { JobSummary, ReviewItem, RunRow, StageName, StageRow } from '../api/types';
import { Dialog } from '../components/Dialog';
import { StatusLabel } from '../components/StatusLabel';
import { mmss } from '../lib/ufmWrap';

function parseTimecodeSec(raw: string): number | null {
  const s = raw.trim();
  if (!s) return null;
  if (/^\d+(\.\d+)?$/.test(s)) {
    const v = Number(s);
    return Number.isFinite(v) && v >= 0 ? v : null;
  }
  const parts = s.split(':').map((p) => p.trim());
  if (parts.length === 2 || parts.length === 3) {
    if (parts.some((p) => !/^\d+(\.\d+)?$/.test(p))) return null;
    const nums = parts.map(Number);
    if (parts.length === 2) {
      if (nums[1] >= 60) return null;
      return nums[0] * 60 + nums[1];
    }
    if (nums[1] >= 60 || nums[2] >= 60) return null;
    return nums[0] * 3600 + nums[1] * 60 + nums[2];
  }
  return null;
}

interface ProcessingScreenProps {
  jobs: JobSummary[];
  selectedJobId: string | null;
  onSelectJob: (jobId: string) => void;
  onOpenWorkspace: (jobId: string) => void;
  onToast: (msg: string) => void;
  onRefreshJobs: () => void;
  lastEventNonce: number;
}

interface Candidate {
  kind: 'start' | 'end';
  time: number;
  end_time?: number;
  text: string;
  cause_match?: boolean;
  name_match?: boolean;
  score?: number;
  start_at?: number;
  end_at?: number;
  text_at?: string;
}

const HELP: Partial<Record<StageName, string>> = {
  transcribe: 'First pass over the whole recording. Resumable; about half real time on this PC.',
  findcall: 'Lists likely case calls and recesses so you can confirm where the record starts.',
  gaps: 'Re-listens every silence of 5 s or more inside the record for quiet speech the first pass skipped.',
  draft: 'Writes the record as part files, one UNIDENTIFIED SPEAKER turn per recognized segment. You name speakers in the workspace.',
  align: 'Ties every transcript line to its time in the audio, so lines play on click.',
  recover: 'Re-listens around each (inaudible) with 2 models × 2 volume settings; proposes words only where decodes agree.',
  speakers: 'Voice-print check: suggests names for UNIDENTIFIED lines once some lines are labeled.',
  build: 'Texas UFM .docx + PDF with index pages and format checks. Each build is a new version.',
};

const fmtEta = (s: number | null | undefined) => {
  if (s == null) return '';
  if (s < 90) return `${Math.max(1, Math.round(s))} s`;
  const m = Math.round(s / 60);
  return m < 90 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
};

export const ProcessingScreen: React.FC<ProcessingScreenProps> = ({
  jobs,
  selectedJobId,
  onSelectJob,
  onOpenWorkspace,
  onToast,
  onRefreshJobs,
  lastEventNonce,
}) => {
  const activeId = selectedJobId || jobs[0]?.job_id || null;
  const activeJob = jobs.find((j) => j.job_id === activeId) ?? null;

  const [stages, setStages] = useState<StageRow[]>([]);
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [recordItem, setRecordItem] = useState<ReviewItem | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  // Technical details of failed steps (the step's log), loaded only when someone opens them
  const [failureLogs, setFailureLogs] = useState<Record<string, string>>({});
  const [logLines, setLogLines] = useState<string[]>([]);
  const [logExpanded, setLogExpanded] = useState<boolean>(true);
  const [startMmss, setStartMmss] = useState('');
  const [endMmss, setEndMmss] = useState('');
  const [confirmStage, setConfirmStage] = useState<{ st: StageRow; overwrite?: boolean } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const load = useCallback(async () => {
    if (!activeId) return;
    try {
      setErr(null);
      const [res, items] = await Promise.all([api.getStages(activeId), api.getItems(activeId)]);
      setStages(res.stages);
      setRuns(res.runs);
      const rec = items.items.filter((i) => i.kind === 'record').slice(-1)[0] ?? null;
      setRecordItem(rec);
      setSelectedRunId((cur) => {
        if (cur && res.runs.some((r) => r.run_id === cur)) return cur;
        return res.runs[res.runs.length - 1]?.run_id ?? null;
      });
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    }
  }, [activeId]);

  useEffect(() => {
    load();
  }, [load, lastEventNonce]);

  // live progress while something runs (SSE covers start/finish; this keeps the bar moving)
  const anyRunning = stages.some((s) => s.status === 'running' || s.status === 'queued');
  useEffect(() => {
    if (!anyRunning) return;
    const t = window.setInterval(load, 2000);
    return () => window.clearInterval(t);
  }, [anyRunning, load]);

  useEffect(() => {
    if (!activeJob) return;
    setStartMmss(activeJob.record.start != null ? mmss(activeJob.record.start * 60) : '');
    setEndMmss(activeJob.record.end != null ? mmss(activeJob.record.end * 60) : '');
  }, [activeJob?.job_id, activeJob?.record.start, activeJob?.record.end]);

  useEffect(() => {
    if (!activeId || !selectedRunId) {
      setLogLines([]);
      return;
    }
    let live = true;
    const fetchLog = () =>
      api
        .getRunLog(activeId, selectedRunId, 160)
        .then((r) => live && setLogLines(r.lines))
        .catch(() => live && setLogLines([]));
    fetchLog();
    // follow the log only while the selected run is still going
    const selRunning = runs.some((r) => r.run_id === selectedRunId && (r.status === 'running' || r.status === 'queued'));
    const t = selRunning ? window.setInterval(fetchLog, 2500) : undefined;
    return () => {
      live = false;
      if (t) window.clearInterval(t);
    };
  }, [activeId, selectedRunId, lastEventNonce, runs]);

  const candidates = useMemo(() => {
    const ev = (recordItem?.evidence ?? {}) as { starts?: Candidate[]; ends?: Candidate[] };
    return { starts: (ev.starts ?? []).slice(0, 3), ends: (ev.ends ?? []).slice(0, 3) };
  }, [recordItem]);
  const proposal = (recordItem?.proposal ?? null) as { start?: number; end?: number | null } | null;

  const nextStage = stages.find((s) => s.is_next) ?? null;

  const playAt = (t0: number, t1: number) => {
    if (!activeId) return;
    const a = audioRef.current ?? new Audio();
    audioRef.current = a;
    a.src = api.clipUrl(activeId, Math.max(0, t0 - 1), t1 + 1, 'agc');
    a.play().catch(() => onToast('This browser blocked playback. Click Listen again.'));
  };

  const after = async (msg: string) => {
    onToast(msg);
    await load();
    onRefreshJobs();
  };

  const runStage = async (st: StageRow, opts: { confirmed?: boolean; overwrite?: boolean } = {}) => {
    if (!activeId) return;
    if (st.status === 'done' && !st.stale && !opts.confirmed) {
      setConfirmStage({ st, overwrite: st.stage === 'draft' });
      return;
    }
    setBusy(st.stage);
    setErr(null);
    try {
      if (st.stage === 'build') {
        await api.buildVersion(activeId, true);
        await after('Build queued: .docx, index pages, checks, then PDF.');
      } else if (st.stage === 'draft') {
        const res = (await api.runStage(activeId, 'draft', opts.overwrite ? ['--overwrite'] : [])) as {
          turns?: number;
        };
        setConfirmStage(null);
        await after(`First draft written: ${res.turns ?? 0} turns. Next: Line-to-audio alignment.`);
      } else {
        await api.runStage(activeId, st.stage as Exclude<StageName, 'build'>, []);
        setConfirmStage(null);
        await after(`${st.label} queued.`);
      }
    } catch (e) {
      const detail = e instanceof ApiError ? (e.detail as Record<string, unknown> | null) : null;
      if (st.stage === 'draft' && detail && detail.needs_confirm) {
        setConfirmStage({ st, overwrite: true });
      } else {
        setErr(e instanceof ApiError ? e.message : String(e));
      }
    } finally {
      setBusy(null);
    }
  };

  const useDetected = async () => {
    if (!activeId || !recordItem) return;
    setBusy('record');
    try {
      await api.decideItem(activeId, recordItem.id, { action: 'accept' });
      await after('Record window confirmed from the detected case call and recess.');
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const confirmManual = async () => {
    if (!activeId) return;
    const s = parseTimecodeSec(startMmss);
    if (startMmss.trim() === '' || s == null) {
      setErr('Enter the record start as MM:SS (for example 0:12).');
      return;
    }
    const e = endMmss.trim() === '' ? null : parseTimecodeSec(endMmss);
    if (endMmss.trim() !== '' && e == null) {
      setErr('Enter the record end as MM:SS (for example 1:51) or leave blank.');
      return;
    }
    if (e != null && e <= s) {
      setErr('The record end must come after the start.');
      return;
    }
    setBusy('record');
    try {
      await api.setRecord(activeId, s, e);
      await after(`Record window confirmed: ${mmss(s)} – ${e != null ? mmss(e) : 'end of file'}.`);
    } catch (er) {
      setErr(er instanceof ApiError ? er.message : String(er));
    } finally {
      setBusy(null);
    }
  };

  if (!activeId || !activeJob) {
    return (
      <div className="ps-empty">
        <b>No jobs yet</b>
        <span>Create a job with New job, or import an existing job folder from Jobs.</span>
      </div>
    );
  }

  const confirmed = activeJob.record_confirmed;
  const transcribed = stages.find((s) => s.stage === 'transcribe')?.status === 'done';
  const findcallDone = stages.find((s) => s.stage === 'findcall')?.status === 'done';
  const spk = stages.find((s) => s.stage === 'speakers');
  const alignedNow = stages.some((s) => s.stage === 'align' && s.status === 'done' && !s.stale);
  const needsSpeakers = Boolean(alignedNow && spk && !spk.ready && (spk.blocked_reason ?? '').startsWith('Label'));

  const selectedRunObj = runs.find((r) => r.run_id === selectedRunId) ?? null;

  return (
    <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 16, maxWidth: 1320 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', flex: '1 1 420px', minWidth: 0 }}>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 800,
              letterSpacing: '0.08em',
              color: 'var(--color-muted)',
              fontFamily: "'Courier New', Courier, monospace",
            }}
          >
            HEARING
          </span>
          <select
            className="input"
            style={{ width: 'min(580px, 100%)', fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
            value={activeId}
            aria-label="Hearing"
            onChange={(e) => {
              setSelectedRunId(null);
              onSelectJob(e.target.value);
            }}
          >
            {jobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {j.case}{j.cause && !j.case.includes(j.cause) ? ` · Cause ${j.cause}` : ''} · {j.title || j.hearing_date}
              </option>
            ))}
          </select>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          {(activeJob.has_transcript || activeJob.workflow_status !== 'draft') && (
            <div className="ps-export-group">
              <a className="ps-export-link" href={api.exportUrl(activeId, 'docx')} download>
                <Download size={12} /> DOCX
              </a>
              <a className="ps-export-link" href={api.exportUrl(activeId, 'rtf')} download>
                <Download size={12} /> RTF
              </a>
              <a className="ps-export-link" href={api.exportUrl(activeId, 'txt')} download>
                <Download size={12} /> TXT
              </a>
            </div>
          )}
          <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>
            {activeJob.cause ? `Cause ${activeJob.cause}` : ''}
            {activeJob.hearing_date ? `${activeJob.cause ? ' · ' : ''}${activeJob.hearing_date}` : ''}
            {activeJob.judge ? ` · ${activeJob.judge}` : ''}
          </div>
        </div>
      </div>

      {err && (
        <div className="ps-alert is-accent" role="alert">
          {err}
        </div>
      )}

      {/* Dominant Next Step Hero Card */}
      <div
        className="ps-section"
        style={{
          background: '#ffffff',
          border: '1.5px solid var(--color-text)',
          padding: '16px 18px',
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
          <div className="ps-kicker" style={{ color: !activeJob.audio_exists || !confirmed || nextStage ? 'var(--status-red-fg)' : 'var(--status-green-fg)' }}>
            Next step
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {nextStage?.stale && <span className="ps-pill ps-pill-warning">Needs re-run</span>}
            {activeJob.has_transcript && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={busy !== null}
                onClick={async () => {
                  setBusy('smart');
                  setErr(null);
                  try {
                    const res = await api.smartCleanup(activeId);
                    await after(`Auto-named ${Object.keys(res.speaker_names || {}).length} speakers & resolved spelled-out terms.`);
                  } catch (e) {
                    setErr(e instanceof ApiError ? e.message : String(e));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <Sparkles size={13} /> {busy === 'smart' ? 'Naming…' : 'Auto-Name Speakers & Fix Spellings'}
              </button>
            )}
            {activeJob.audio_exists && !anyRunning && (
              <button
                type="button"
                className="btn btn-ink btn-sm"
                disabled={busy !== null}
                title="Transcribe, auto-detect bounds, name real speakers & align without stopping per stage"
                onClick={async () => {
                  setBusy('auto');
                  setErr(null);
                  try {
                    const res = await api.autoTranscribe(activeId, 'none');
                    await after(
                      res.status === 'processing'
                        ? 'Auto-pipeline queued: will transcribe, auto-name speakers & align automatically.'
                        : 'Auto-pipeline completed: speakers named & transcript ready.'
                    );
                  } catch (e) {
                    setErr(e instanceof ApiError ? e.message : String(e));
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                <Play size={12} /> {busy === 'auto' ? 'Starting…' : 'Run Full Auto-Pipeline (1-Click)'}
              </button>
            )}
          </div>
        </div>
        {!activeJob.audio_exists ? (
          <NextRow title="Attach the recording" body="Upload the hearing audio below. It stays on this PC." />
        ) : transcribed && !confirmed && (findcallDone || anyRunning) ? (
          <NextRow
            title="Confirm where the record starts"
            body="The record begins at the Court's case call. Pick the detected window below or enter MM:SS timecodes."
          />
        ) : needsSpeakers ? (
          <NextRow
            title="Name the speakers"
            body="Every turn in the draft starts as UNIDENTIFIED SPEAKER. In the workspace, click a few longer lines for each person and pick who said them; then the voice check can suggest the rest."
          >
            <button type="button" className="btn btn-primary" onClick={() => onOpenWorkspace(activeId)}>
              Open workspace →
            </button>
          </NextRow>
        ) : nextStage ? (
          <NextRow title={nextStage.label} body={HELP[nextStage.stage] ?? ''}>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy !== null || anyRunning}
              onClick={() => runStage(nextStage)}
            >
              <Play size={14} /> Run {nextStage.label.toLowerCase()}
            </button>
          </NextRow>
        ) : anyRunning ? (
          <NextRow title="Working…" body="A stage is running. You can leave this screen; it keeps going." />
        ) : (
          <NextRow title="Processing is complete" body="Open the workspace to work the review queues, then build and deliver.">
            <button type="button" className="btn btn-primary" onClick={() => onOpenWorkspace(activeId)}>
              Open workspace →
            </button>
          </NextRow>
        )}
      </div>

      <div className="ps-split-2" style={{ alignItems: 'start' }}>
        {/* Recording */}
        <div className="ps-card-section">
          <div className="ps-kicker">Recording</div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <div style={{ fontSize: 13, minWidth: 0, flex: 1 }}>
              {activeJob.audio_exists ? (
                <>
                  <b className="ellip" style={{ display: 'block' }}>{(activeJob.audio || '').split(/[\\/]/).pop()}</b>
                  <span style={{ color: 'var(--color-muted)' }}>
                    {activeJob.duration_s ? `${mmss(activeJob.duration_s)} · ` : ''}stored on this PC
                  </span>
                </>
              ) : (
                <span>No recording attached yet.</span>
              )}
            </div>
            <label className="btn btn-secondary btn-sm" style={{ cursor: 'pointer' }}>
              <Upload size={14} /> {activeJob.audio_exists ? 'Replace' : 'Upload recording'}
              <input
                type="file"
                accept=".wav,.mp3,.m4a,.mp4,.ogg,.flac,.webm"
                style={{ display: 'none' }}
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = '';
                  if (!file) return;
                  setBusy('upload');
                  try {
                    setErr(null);
                    // "Replace" is a person's explicit swap; the engine refuses a second recording otherwise (M-7)
                    await api.uploadAudio(activeId, file, undefined, Boolean(activeJob.audio_exists));
                    await after(`Uploaded ${file.name}.`);
                  } catch (er) {
                    setErr(er instanceof ApiError ? er.message : String(er));
                  } finally {
                    setBusy(null);
                  }
                }}
              />
            </label>
          </div>
          {busy === 'upload' && <div style={{ fontSize: 12, marginTop: 4, color: 'var(--color-muted)' }}>Uploading…</div>}
        </div>

        {/* Record window */}
        <div className="ps-card-section">
          <div className="ps-section-head">
            <div className="ps-kicker">Record window</div>
            <StatusLabel
              tone={confirmed ? 'success' : 'warning'}
              label={confirmed ? 'Confirmed' : 'Needs confirmation'}
            />
          </div>
          <div style={{ fontSize: 13.5, fontFamily: 'var(--font-mono)', fontWeight: 700, marginBottom: 4 }}>
            {confirmed
              ? `${mmss((activeJob.record.start ?? 0) * 60)} – ${
                  activeJob.record.end != null ? mmss(activeJob.record.end * 60) : 'end of file'
                }`
              : 'Nothing before the case call goes into the record.'}
          </div>

          {(candidates.starts.length > 0 || candidates.ends.length > 0) && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 10 }}>
              {[...candidates.starts.slice(0, 1).map((c) => ({ ...c, lab: 'Case call' })), ...candidates.ends.slice(0, 1).map((c) => ({ ...c, lab: 'Recess' }))].map((c) => (
                <div key={`${c.kind}-${c.time}`} style={{ display: 'grid', gridTemplateColumns: '70px minmax(0,1fr) auto', gap: 8, alignItems: 'center', fontSize: 12.5 }}>
                  <b style={{ fontFamily: 'var(--font-mono)' }}>
                    {mmss(c.kind === 'end' ? c.end_at ?? c.end_time ?? c.time : c.start_at ?? c.time)}
                  </b>
                  <span className="ellip" title={c.text_at ?? c.text}>
                    <span style={{ opacity: 0.65 }}>{c.lab}: </span>“{c.text_at ?? c.text}”
                  </span>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    style={{ padding: '3px 8px', fontSize: 12 }}
                    onClick={() =>
                      c.kind === 'end'
                        ? playAt(Math.max(0, (c.end_at ?? c.end_time ?? c.time) - 5), c.end_at ?? c.end_time ?? c.time)
                        : playAt(c.start_at ?? c.time, (c.start_at ?? c.time) + 6)
                    }
                  >
                    <Volume2 size={12} /> Listen
                  </button>
                </div>
              ))}
              {recordItem?.status === 'pending' && proposal?.start != null && (
                <button type="button" className="btn btn-primary" style={{ alignSelf: 'flex-start' }} disabled={busy !== null} onClick={useDetected}>
                  Use detected window ({mmss(proposal.start)} – {proposal.end != null ? mmss(proposal.end) : 'end'})
                </button>
              )}
            </div>
          )}

          <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap' }}>
            <div className="field">
              <label htmlFor="ps-rec-start">Start (MM:SS)</label>
              <input
                id="ps-rec-start"
                className="input tnum"
                style={{ width: 110, fontFamily: 'var(--font-mono)' }}
                type="text"
                value={startMmss}
                onChange={(e) => setStartMmss(e.target.value)}
                placeholder="0:12"
              />
            </div>
            <div className="field">
              <label htmlFor="ps-rec-end">End (MM:SS, optional)</label>
              <input
                id="ps-rec-end"
                className="input tnum"
                style={{ width: 130, fontFamily: 'var(--font-mono)' }}
                type="text"
                value={endMmss}
                onChange={(e) => setEndMmss(e.target.value)}
                placeholder="end of file"
              />
            </div>
            <button type="button" className="btn btn-secondary" disabled={busy !== null} onClick={confirmManual}>
              {confirmed ? 'Update window' : 'Confirm window'}
            </button>
          </div>
        </div>
      </div>

      <div className="ps-split-2" style={{ alignItems: 'start' }}>
        <div className="ps-card-section" style={{ padding: 0, gap: 0 }}>
          <div style={{ padding: '14px 16px 10px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div className="ps-kicker">Stages · one runs at a time, in this order</div>
            <span style={{ fontSize: 11, color: 'var(--color-muted)' }} className="tnum">
              {stages.filter((s) => s.status === 'done' && !s.stale).length} / {stages.length} complete
            </span>
          </div>
          <div>
            {stages.map((st, i) => {
              const running = st.status === 'running' || st.status === 'queued';
              const pct = st.progress?.total && st.progress.done != null ? Math.round((st.progress.done / st.progress.total) * 100) : null;
              const failed = st.status === 'failed' || st.status === 'interrupted';
              const isDoneClean = st.status === 'done' && !st.stale;

              let circleBg = 'var(--status-gray-bg)';
              let circleColor = 'var(--status-gray-fg)';
              let circleBorder = 'var(--status-gray-border)';
              if (isDoneClean) {
                circleBg = 'var(--status-green-bg)';
                circleColor = 'var(--status-green-fg)';
                circleBorder = 'var(--status-green-border)';
              } else if (st.stale) {
                circleBg = 'var(--status-amber-bg)';
                circleColor = 'var(--status-amber-fg)';
                circleBorder = 'var(--status-amber-border)';
              } else if (failed) {
                circleBg = 'var(--status-red-bg)';
                circleColor = 'var(--status-red-fg)';
                circleBorder = 'var(--status-red-border)';
              } else if (running || st.is_next) {
                circleBg = 'var(--status-blue-bg)';
                circleColor = 'var(--status-blue-fg)';
                circleBorder = 'var(--status-blue-border)';
              }

              return (
                <div
                  key={st.stage}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '28px minmax(0,1fr) auto',
                    gap: 10,
                    alignItems: 'center',
                    padding: '11px 16px',
                    borderTop: '1px solid var(--color-divider)',
                    boxShadow: st.is_next ? 'inset 0 0 0 1.5px var(--color-text)' : undefined,
                    background: st.is_next ? '#ffffff' : isDoneClean ? 'var(--color-neutral-100)' : '#ffffff',
                  }}
                >
                  {/* Circular numbered / status indicator (never looks like a clickable checkbox) */}
                  <span
                    aria-hidden="true"
                    style={{
                      width: 24,
                      height: 24,
                      borderRadius: 2,
                      display: 'grid',
                      placeItems: 'center',
                      fontSize: 11,
                      fontWeight: 800,
                      background: circleBg,
                      color: circleColor,
                      border: `1.5px solid ${circleBorder}`,
                      animation: running ? 'psPulse 1.2s infinite' : undefined,
                    }}
                  >
                    {isDoneClean ? (
                      <Check size={13} strokeWidth={2.8} />
                    ) : st.stale || failed ? (
                      <AlertTriangle size={12} strokeWidth={2.5} />
                    ) : (
                      i + 1
                    )}
                  </span>

                  <div style={{ minWidth: 0 }}>
                    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                      <b
                        style={{
                          fontSize: 13.5,
                          color: isDoneClean && !st.is_next ? 'var(--color-neutral-700)' : 'var(--color-text)',
                        }}
                      >
                        {i + 1}. {st.label}
                      </b>
                      {running ? (
                        <span className="ps-pill ps-pill-info">
                          Running{pct != null ? ` · ${pct}%` : ''}
                        </span>
                      ) : st.stale ? (
                        <span className="ps-pill ps-pill-warning">Needs re-run</span>
                      ) : failed ? (
                        <span className="ps-pill ps-pill-danger">Failed</span>
                      ) : st.is_next ? (
                        <span className="ps-pill ps-pill-danger">Next step</span>
                      ) : isDoneClean ? (
                        <span className="ps-pill ps-pill-success">Done</span>
                      ) : (
                        <span className="ps-pill ps-pill-neutral">Not run</span>
                      )}
                      <span style={{ fontSize: 11.5, color: 'var(--color-muted)' }} className="tnum">
                        {running && st.eta_s != null
                          ? `about ${fmtEta(st.eta_s)} left`
                          : isDoneClean
                            ? `${st.finished_at ? st.finished_at.slice(11, 16) : ''}${st.finished_at && st.detail ? ' · ' : ''}${st.detail ?? ''}`
                            : st.stale
                              ? 'Upstream stage changed since this ran'
                              : ''}
                      </span>
                    </div>
                    {running && pct != null && (
                      <div style={{ height: 4, background: 'var(--color-neutral-300)', marginTop: 4 }}>
                        <div style={{ height: 4, width: `${pct}%`, background: 'var(--status-blue-dot)' }} />
                      </div>
                    )}
                    {!st.ready && st.status !== 'done' && st.blocked_reason && (
                      <div style={{ fontSize: 11.5, color: 'var(--color-muted)', marginTop: 2 }}>{st.blocked_reason}</div>
                    )}
                    {st.attention && (
                      <div data-testid="stage-attention" style={{ fontSize: 11.5, color: 'var(--status-amber-fg, #92400E)', marginTop: 2 }}>
                        {st.attention}
                      </div>
                    )}
                    {failed && (st.error_summary || (st.error_tail && st.error_tail.length > 0)) && (
                      <div style={{ fontSize: 11.5, color: 'var(--status-red-fg)', marginTop: 2 }}>
                        {st.error_summary ?? st.error_tail![st.error_tail!.length - 1]}
                      </div>
                    )}
                    {failed && st.run_id && activeJob && (
                      <details
                        style={{ marginTop: 2 }}
                        onToggle={(e) => {
                          const runId = st.run_id!;
                          if (!(e.currentTarget as HTMLDetailsElement).open || failureLogs[runId] !== undefined) return;
                          api
                            .getRunLog(activeJob.job_id, runId, 60)
                            .then((r) => setFailureLogs((m) => ({ ...m, [runId]: r.lines.join('\n') })))
                            .catch(() => setFailureLogs((m) => ({ ...m, [runId]: '(the log could not be read)' })));
                        }}
                      >
                        <summary style={{ fontSize: 11.5, cursor: 'pointer', color: 'var(--color-muted)' }}>Technical details</summary>
                        <pre style={{ fontSize: 11, whiteSpace: 'pre-wrap', maxHeight: 180, overflow: 'auto', margin: '4px 0 0' }}>
                          {failureLogs[st.run_id] ?? 'Loading…'}
                        </pre>
                      </details>
                    )}
                  </div>
                  <div className="nowrap">
                    {running && st.run_id ? (
                      <button type="button" className="btn btn-secondary" style={{ padding: '4px 8px', fontSize: 12 }} onClick={() => api.cancelRun(st.run_id!).then(load)}>
                        <Square size={12} /> Stop
                      </button>
                    ) : (
                      <button
                        type="button"
                        className={`btn ${st.is_next ? 'btn-primary' : 'btn-secondary'} btn-sm`}
                        disabled={!st.ready || busy !== null || anyRunning}
                        title={!st.ready ? st.blocked_reason : HELP[st.stage]}
                        onClick={() => runStage(st)}
                      >
                        {st.status === 'done' ? <RefreshCw size={12} /> : <Play size={12} />}
                        {st.status === 'done' && !st.stale ? 'Re-run' : 'Run'}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Collapsible Advanced Log Panel */}
        <div className="ps-card-section">
          <div className="ps-section-head">
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <div className="ps-kicker" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <Terminal size={13} /> Advanced Log
              </div>
              {selectedRunObj && (
                <StatusLabel
                  tone={selectedRunObj.status === 'done' ? 'success' : selectedRunObj.status === 'failed' ? 'danger' : 'info'}
                  label={`${selectedRunObj.stage} · ${selectedRunObj.status}`}
                />
              )}
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              {runs.length > 0 && (
                <select className="input" style={{ width: 'min(220px, 100%)', minHeight: 30, fontSize: 12 }} value={selectedRunId ?? ''} onChange={(e) => setSelectedRunId(e.target.value)} aria-label="Run">
                  {[...runs].reverse().map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.stage} · {r.status} · {(r.started_at || r.queued_at || '').slice(11, 19)}
                    </option>
                  ))}
                </select>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setLogExpanded((v) => !v)}
                aria-expanded={logExpanded}
              >
                {logExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                {logExpanded ? 'Collapse' : 'Expand'}
              </button>
            </div>
          </div>
          {logExpanded ? (
            <pre className="ps-log">{logLines.length ? logLines.join('\n') : 'No log for this run yet.'}</pre>
          ) : (
            <div style={{ fontSize: 12, color: 'var(--color-muted)', padding: '4px 0' }}>
              Log collapsed ({logLines.length} lines buffered). Click <b>Expand</b> to inspect build or pipeline output.
            </div>
          )}
        </div>
      </div>

      <Dialog
        open={Boolean(confirmStage)}
        onClose={() => setConfirmStage(null)}
        title={confirmStage?.overwrite ? 'Replace the existing draft?' : `Run ${confirmStage?.st.label ?? ''} again?`}
        footer={
          <>
            <button type="button" className="btn btn-secondary" onClick={() => setConfirmStage(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy !== null}
              onClick={() => confirmStage && runStage(confirmStage.st, { confirmed: true, overwrite: confirmStage.overwrite })}
            >
              {confirmStage?.overwrite ? 'Replace draft' : 'Run again'}
            </button>
          </>
        }
      >
        <p style={{ margin: 0 }}>
          {confirmStage?.overwrite
            ? 'The part files already have text, possibly with your edits. Replacing them starts over from the first-pass recognizer. The current files are kept as a snapshot in the job folder.'
            : confirmStage?.st.stage === 'draft'
              ? 'A draft already exists.'
              : 'Decisions you already made stay. New proposals appear as new review items; nothing in the transcript changes until someone decides.'}
        </p>
      </Dialog>
    </div>
  );
};

const NextRow: React.FC<{ title: string; body: string; children?: React.ReactNode }> = ({ title, body, children }) => (
  <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
    <div style={{ flex: 1, minWidth: 240 }}>
      <div style={{ fontWeight: 800, fontSize: 18 }}>{title}</div>
      <div style={{ fontSize: 13, opacity: 0.8 }}>{body}</div>
    </div>
    {children}
  </div>
);
