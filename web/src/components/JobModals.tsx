import React, { useEffect, useRef, useState } from 'react';
import { FileText, Mic, Trash2, Upload } from 'lucide-react';
import { Dialog } from './Dialog';
import { api, ApiError, cloudApi, getCloudToken, getReviewer } from '../api/client';
import type {
  CaseRecord,
  CloudWalletBalance,
  FormatJurisdictionId,
  JobSummary,
  ProceedingTypeId,
  ProcessingEngineMode,
} from '../api/types';
import {
  FORMAT_JURISDICTIONS,
  PROCEEDING_TYPES,
  getDefaultFormattingJurisdiction,
  getFormatJurisdictionMeta,
  getProceedingTypeMeta,
} from '../lib/proceedingRules';
import {
  calculateJobCost,
  getAccountWallet,
  syncHostedWalletToDisplay,
} from '../lib/paymentUtils';

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(2)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function formatHms(sec: number | null): string {
  if (sec == null || !Number.isFinite(sec) || sec <= 0) return '00:00:00';
  const total = Math.round(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function baseTitleFromFilename(name: string): string {
  return name
    .replace(/\.[^.]+$/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

interface ImportJobModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (job: JobSummary) => void;
}

export const ImportJobModal: React.FC<ImportJobModalProps> = ({
  open,
  onClose,
  onCreated,
}) => {
  const [jobPath, setJobPath] = useState('');
  const [recStart, setRecStart] = useState('');
  const [recEnd, setRecEnd] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = jobPath.trim();
    if (!trimmed) {
      setErr('Enter the full local path to job.json.');
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const record: { start?: number | null; end?: number | null } = {};
      if (recStart.trim() !== '') record.start = Number(recStart);
      if (recEnd.trim() !== '') record.end = Number(recEnd);
      const created = await api.importJob(trimmed, record);
      setJobPath('');
      setRecStart('');
      setRecEnd('');
      onCreated(created);
      onClose();
    } catch (error) {
      setErr(error instanceof ApiError ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Import existing pipeline job.json"
      footer={
        <>
          <button type="button" className="btn btn-secondary" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="submit"
            form="ps-import-job-form"
            className="btn btn-primary"
            disabled={busy}
          >
            {busy ? 'Importing…' : 'Import job'}
          </button>
        </>
      }
    >
      <form id="ps-import-job-form" onSubmit={submit} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <p style={{ margin: 0, fontSize: 13 }}>
          Registers an existing court-reporting pipeline directory in the VeriKat Pro workspace
          without copying audio or transcript files.
        </p>
        <div className="field">
          <label htmlFor="ps-import-path">Path to job.json</label>
          <input
            id="ps-import-path"
            className="input"
            value={jobPath}
            onChange={(e) => setJobPath(e.target.value)}
            placeholder="C:\...\Case\2026-01-05_HEARING\job.json"
          />
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
          <div className="field">
            <label htmlFor="ps-import-start">Record start (min or sec, optional)</label>
            <input
              id="ps-import-start"
              className="input"
              type="number"
              step="0.01"
              value={recStart}
              onChange={(e) => setRecStart(e.target.value)}
              placeholder="Leave blank to detect"
            />
          </div>
          <div className="field">
            <label htmlFor="ps-import-end">Record end (min or sec, optional)</label>
            <input
              id="ps-import-end"
              className="input"
              type="number"
              step="0.01"
              value={recEnd}
              onChange={(e) => setRecEnd(e.target.value)}
              placeholder="Leave blank to detect"
            />
          </div>
        </div>
        {err && <div className="ps-gap-notice" style={{ borderStyle: 'solid' }}>{err}</div>}
      </form>
    </Dialog>
  );
};

interface NewJobModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (job: JobSummary, mode?: 'draft' | 'transcribe' | 'rough_draft') => void;
  onOpenBilling?: (suggestedAmount?: number) => void;
  onBalanceChanged?: () => void;
}

export const NewJobModal: React.FC<NewJobModalProps> = ({
  open,
  onClose,
  onCreated,
  onOpenBilling,
  onBalanceChanged,
}) => {
  const [modalTab, setModalTab] = useState<'transcribe' | 'rough_draft'>('transcribe');
  const [title, setTitle] = useState('');
  const [rush, setRush] = useState(false);
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [audioDurationS, setAudioDurationS] = useState<number | null>(null);
  const [audioDragOver, setAudioDragOver] = useState(false);

  const [draftFile, setDraftFile] = useState<File | null>(null);
  const [draftDragOver, setDraftDragOver] = useState(false);

  const [attachments, setAttachments] = useState<File[]>([]);
  const [attDragOver, setAttDragOver] = useState(false);

  const [jurisdiction, setJurisdiction] = useState<FormatJurisdictionId>(() =>
    getDefaultFormattingJurisdiction()
  );
  const [proceedingType, setProceedingType] = useState<ProceedingTypeId>('court_hearing');
  const [layout, setLayout] = useState<'none' | 'texas_ufm_hearing'>(() =>
    getDefaultFormattingJurisdiction() === 'texas_ufm' ? 'texas_ufm_hearing' : 'none'
  );
  const [caseId, setCaseId] = useState('');
  const [notes, setNotes] = useState('');
  const [tags, setTags] = useState('');
  const [deadline, setDeadline] = useState('');
  const [engineMode, setEngineMode] = useState<ProcessingEngineMode>('local');
  const [hostedBal, setHostedBal] = useState<CloudWalletBalance | null>(null);
  // What the cloud server says it really does: off = unavailable, simulated = test credits only (still runs on this PC)
  const [cloudTx, setCloudTx] = useState<'off' | 'simulated' | 'live' | null>(null);

  const [cases, setCases] = useState<CaseRecord[]>([]);
  const [busyMode, setBusyMode] = useState<'draft' | 'transcribe' | 'rough_draft' | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const audioInputRef = useRef<HTMLInputElement | null>(null);
  const draftInputRef = useRef<HTMLInputElement | null>(null);
  const attInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    cloudApi
      .health()
      .then((h) => { if (alive) setCloudTx(h.cloud_transcription ?? 'off'); })
      .catch(() => { if (alive) setCloudTx('off'); });
    return () => { alive = false; };
  }, [open]);

  useEffect(() => {
    // never leave a job set to a mode the server will not honor
    if (cloudTx === 'off' && engineMode === 'cloud') setEngineMode('local');
  }, [cloudTx, engineMode]);

  useEffect(() => {
    if (!open) return;
    setErr(null);
    const defJur = getDefaultFormattingJurisdiction();
    setJurisdiction(defJur);
    setLayout(defJur === 'texas_ufm' ? 'texas_ufm_hearing' : 'none');
    api
      .listCases()
      .then((r) => setCases(r.cases ?? []))
      .catch(() => setCases([]));
    if (getCloudToken()) {
      cloudApi
        .getBalance(getReviewer())
        .then((b) => {
          setHostedBal(b);
          syncHostedWalletToDisplay(getReviewer(), b);
        })
        .catch(() => setHostedBal(null));
    } else {
      setHostedBal(null);
    }
  }, [open]);

  const handleSelectAudio = (file: File | null) => {
    setAudioFile(file);
    setAudioDurationS(null);
    setErr(null);
    if (!file) return;
    if (!title.trim()) {
      setTitle(baseTitleFromFilename(file.name));
    }
    const url = URL.createObjectURL(file);
    const probe = document.createElement('audio');
    probe.preload = 'metadata';
    probe.onloadedmetadata = () => {
      if (Number.isFinite(probe.duration) && probe.duration > 0) {
        setAudioDurationS(probe.duration);
      }
      URL.revokeObjectURL(url);
    };
    probe.onerror = () => {
      URL.revokeObjectURL(url);
    };
    probe.src = url;
  };

  const handleAddAttachments = (files: FileList | File[]) => {
    const incoming = Array.from(files);
    if (!incoming.length) return;
    setAttachments((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`));
      const next = [...prev];
      for (const f of incoming) {
        if (!seen.has(`${f.name}:${f.size}`)) next.push(f);
      }
      return next;
    });
    if (!title.trim()) {
      setTitle(baseTitleFromFilename(incoming[0].name));
    }
    setErr(null);
  };

  const handleSelectDraft = (file: File | null) => {
    setDraftFile(file);
    setErr(null);
    if (!file) return;
    if (!title.trim()) {
      setTitle(baseTitleFromFilename(file.name));
    }
  };

  const resetForm = () => {
    setModalTab('transcribe');
    setTitle('');
    setRush(false);
    setEngineMode('local');
    setAudioFile(null);
    setAudioDurationS(null);
    setDraftFile(null);
    setAttachments([]);
    const defJur = getDefaultFormattingJurisdiction();
    setJurisdiction(defJur);
    setProceedingType('court_hearing');
    setLayout(defJur === 'texas_ufm' ? 'texas_ufm_hearing' : 'none');
    setCaseId('');
    setNotes('');
    setTags('');
    setDeadline('');
    setErr(null);
  };

  const activeReviewer = getReviewer();
  const currentWallet = getAccountWallet(activeReviewer);
  const availableUsd = hostedBal ? hostedBal.available_cents / 100 : currentWallet.balance;
  const usesCloudCredits =
    engineMode === 'cloud' && (modeWillNeedAudio(modalTab, Boolean(audioFile)));
  const estimatedCost =
    engineMode === 'local' || (modalTab === 'rough_draft' && !audioFile)
      ? 0
      : calculateJobCost(audioDurationS, attachments.length, rush);
  const insufficientBalance = usesCloudCredits && estimatedCost > 0 && availableUsd + 1e-6 < estimatedCost;
  const shortfall = insufficientBalance
    ? Math.max(0.01, Math.round((estimatedCost - availableUsd) * 100) / 100)
    : 0;

  function modeWillNeedAudio(tab: 'transcribe' | 'rough_draft', hasAudio: boolean): boolean {
    return tab === 'transcribe' || hasAudio;
  }

  const submitJob = async (mode: 'draft' | 'transcribe' | 'rough_draft') => {
    const cleanTitle = title.trim();
    if (mode === 'rough_draft') {
      if (!draftFile && attachments.length === 0) {
        setErr('Drop or choose a rough draft transcript file (.docx, .txt, .rtf, or .srt).');
        return;
      }
    } else {
      if (!cleanTitle && !audioFile && attachments.length === 0) {
        setErr('Provide a job title, audio file, or transcript/attachment file.');
        return;
      }
      if (mode === 'transcribe' && !audioFile && attachments.length === 0) {
        setErr('Attach an audio recording or raw transcript file to run Transcribe, or click Save Draft.');
        return;
      }
    }

    const effectiveTitle =
      cleanTitle ||
      (draftFile ? baseTitleFromFilename(draftFile.name) : '') ||
      (audioFile ? baseTitleFromFilename(audioFile.name) : '') ||
      (attachments[0] ? baseTitleFromFilename(attachments[0].name) : '') ||
      'Unnamed';

    const needsCloudHold =
      engineMode === 'cloud' && (mode === 'transcribe' || (mode === 'rough_draft' && Boolean(audioFile)));

    if (needsCloudHold) {
      if (!getCloudToken()) {
        setErr('Cloud Fast-Lane requires signing into your hosted account while online. Switch to On-Device Engine ($0.00) to work offline.');
        return;
      }
      if (insufficientBalance) {
        setErr(
          `Insufficient available cloud balance ($${availableUsd.toFixed(2)} available, $${estimatedCost.toFixed(2)} required). Add funds or switch to On-Device PC Engine ($0.00).`
        );
        return;
      }
    }

    const selectedCase = cases.find((c) => c.id === caseId);
    const tagList = tags
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);

    const textOnly = mode === 'rough_draft' && !audioFile;

    setBusyMode(mode);
    setErr(null);
    let reservedToken: string | null = null;
    try {
      if (needsCloudHold) {
        const estSec = Math.max(60, Math.round(audioDurationS ?? 60));
        const res = await cloudApi.reserveCloudJob(
          { estimated_duration_s: estSec, rush },
          `res-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
        );
        reservedToken = res.job_token;
        setHostedBal(res.wallet);
        syncHostedWalletToDisplay(activeReviewer, res.wallet);

        await cloudApi.submitCloudJob({
          job_token: reservedToken,
          measured_duration_s: estSec,
          rush,
        });
      }

      const created = await api.createJob({
        title: effectiveTitle,
        case_surname: selectedCase?.title || effectiveTitle,
        case_title: selectedCase?.title || effectiveTitle,
        case_id: selectedCase?.id || null,
        cause: selectedCase?.cause || '',
        judge: selectedCase?.judge || '',
        hearing_type: effectiveTitle,
        rush,
        format_profile: jurisdiction === 'texas_ufm' ? 'texas_ufm_hearing' : layout,
        jurisdiction,
        proceeding_type: proceedingType,
        text_only: textOnly,
        notes: notes.trim(),
        expected_names: notes.trim(),
        tags: tagList,
        deadline: deadline.trim() || null,
        duration_s: audioFile ? (audioDurationS ?? null) : null,
      });

      if (audioFile) {
        await api.uploadAudio(created.job_id, audioFile);
      }

      if (draftFile) {
        await api.uploadAttachment(created.job_id, draftFile, true);
      }

      for (const att of attachments) {
        await api.uploadAttachment(created.job_id, att, mode === 'rough_draft');
      }

      if (mode === 'transcribe') {
        await api.autoTranscribe(created.job_id, jurisdiction === 'texas_ufm' ? 'texas_ufm_hearing' : layout);
      } else if (mode === 'rough_draft' && audioFile) {
        await api.autoTranscribe(created.job_id, jurisdiction === 'texas_ufm' ? 'texas_ufm_hearing' : layout);
      }

      if (needsCloudHold && reservedToken) {
        const settleRes = await cloudApi.settleCloudJob(
          { job_token: reservedToken, actual_duration_s: Math.max(60, Math.round(audioDurationS ?? 60)) },
          `set-${reservedToken}`
        );
        setHostedBal(settleRes.wallet);
        syncHostedWalletToDisplay(activeReviewer, settleRes.wallet);
        onBalanceChanged?.();
      }

      const refreshed = await api.getJob(created.job_id);
      resetForm();
      onCreated(refreshed, mode);
      onClose();
    } catch (error) {
      if (reservedToken) {
        try {
          const rel = await cloudApi.releaseCloudJob({ job_token: reservedToken, reason_code: 'CLIENT_JOB_FAILED' });
          setHostedBal(rel.wallet);
          syncHostedWalletToDisplay(activeReviewer, rel.wallet);
        } catch {
          // 20-min / 60-min server reaper releases held funds automatically
        }
      }
      setErr(error instanceof ApiError ? error.message : String(error));
    } finally {
      setBusyMode(null);
    }
  };

  const busy = busyMode !== null;

  return (
    <Dialog
      open={open}
      onClose={() => !busy && onClose()}
      title="Create Job"
      width={740}
      footer={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            {modalTab === 'transcribe' ? (
              <>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy || (!audioFile && attachments.length === 0)}
                  onClick={() => submitJob('transcribe')}
                  title="Run automatic transcription, audio alignment & real speaker naming"
                >
                  {busyMode === 'transcribe'
                    ? 'Starting…'
                    : estimatedCost > 0
                      ? `Transcribe ($${estimatedCost.toFixed(2)})`
                      : 'Transcribe'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={busy}
                  onClick={() => submitJob('draft')}
                >
                  {busyMode === 'draft' ? 'Saving…' : 'Save Draft'}
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || (!draftFile && attachments.length === 0)}
                onClick={() => submitJob('rough_draft')}
                title="Parse speakers and Q/A and format according to jurisdiction & proceeding rules — ready for direct export or optional Workspace editing"
              >
                {busyMode === 'rough_draft'
                  ? 'Parsing Draft…'
                  : audioFile
                    ? `Parse Draft & Sync Audio ($${estimatedCost.toFixed(2)})`
                    : 'Parse & Format Rough Draft'}
              </button>
            )}
          </div>
          <button type="button" className="btn btn-secondary" onClick={onClose} disabled={busy}>
            Cancel
          </button>
        </div>
      }
    >
      <div className="ps-create-form">
        {/* Two Modal Mode Tabs */}
        <div
          className="ps-tabs"
          role="tablist"
          aria-label="New job mode"
          style={{ marginBottom: 4, borderBottom: '1px solid var(--color-divider)' }}
        >
          <button
            type="button"
            role="tab"
            aria-selected={modalTab === 'transcribe'}
            className={`ps-tab ${modalTab === 'transcribe' ? 'is-active' : ''}`}
            onClick={() => {
              setModalTab('transcribe');
              setErr(null);
            }}
          >
            <Mic size={13} style={{ marginRight: 6 }} />
            Transcribe Recording
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={modalTab === 'rough_draft'}
            className={`ps-tab ${modalTab === 'rough_draft' ? 'is-active' : ''}`}
            onClick={() => {
              setModalTab('rough_draft');
              setErr(null);
            }}
          >
            <FileText size={13} style={{ marginRight: 6 }} />
            Format Rough Draft
          </button>
        </div>

        {/* Jurisdiction & Proceeding Type (always visible in both tabs) */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <label htmlFor="ps-new-jurisdiction">Jurisdiction &amp; Proceeding</label>
            <span className="ps-create-hint">Drives cover wrapper, lines/page, Q/A rules, and borders</span>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <select
              id="ps-new-jurisdiction"
              aria-label="Jurisdiction"
              className="input"
              value={jurisdiction}
              onChange={(e) => {
                const next = e.target.value as FormatJurisdictionId;
                setJurisdiction(next);
                setLayout(next === 'texas_ufm' ? 'texas_ufm_hearing' : 'none');
              }}
            >
              {FORMAT_JURISDICTIONS.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.label}
                </option>
              ))}
            </select>
            <select
              id="ps-new-proceeding"
              aria-label="Proceeding Type"
              className="input"
              value={proceedingType}
              onChange={(e) => setProceedingType(e.target.value as ProceedingTypeId)}
            >
              {PROCEEDING_TYPES.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </div>
        </div>
        {/* Title */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <label htmlFor="ps-new-title">Provide a unique title for your job</label>
          </div>
          <div>
            <input
              id="ps-new-title"
              className="input"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Title * (e.g. whitlock depo — auto-fills from audio if left blank)"
            />
          </div>
        </div>

        {/* Rush Job */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <span>Rush Job</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <label className="ps-switch" aria-label="Rush Job">
              <input
                type="checkbox"
                checked={rush}
                onChange={(e) => setRush(e.target.checked)}
              />
              <span className="ps-switch-track" />
            </label>
            <span style={{ fontSize: 12, color: 'var(--color-muted)' }}>
              {rush ? 'Prioritized at top of scoping queue' : 'Standard turnaround'}
            </span>
          </div>
        </div>

        {/* Rough Draft Transcript Dropzone (Tab 2) */}
        {modalTab === 'rough_draft' && (
          <div className="ps-create-row">
            <div className="ps-create-label">
              <span>Rough Draft File</span>
              <span className="ps-create-hint">.docx, .txt, .rtf, or .srt transcript</span>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <input
                ref={draftInputRef}
                type="file"
                accept=".docx,.txt,.rtf,.srt"
                style={{ display: 'none' }}
                onChange={(e) => {
                  handleSelectDraft(e.target.files?.[0] ?? null);
                  e.target.value = '';
                }}
              />
              <div
                role="button"
                tabIndex={0}
                className={`ps-dropzone ${draftDragOver ? 'is-over' : ''}`}
                onClick={() => draftInputRef.current?.click()}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') draftInputRef.current?.click();
                }}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDraftDragOver(true);
                }}
                onDragLeave={() => setDraftDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDraftDragOver(false);
                  const f = e.dataTransfer.files?.[0];
                  if (f) handleSelectDraft(f);
                }}
              >
                <FileText size={14} style={{ flexShrink: 0 }} />
                <span>
                  Drag and drop or <b>click here</b> to select a rough draft (.docx, .txt, .rtf, .srt)
                </span>
              </div>

              {draftFile && (
                <div className="ps-uploaded-file">
                  <div className="ps-uploaded-icon">
                    <FileText size={16} />
                  </div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="ellip" style={{ fontWeight: 700, fontSize: 13 }}>
                      {draftFile.name}
                    </div>
                    <div className="tnum" style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
                      Ready · Smart speaker &amp; Q/A parser ({formatBytes(draftFile.size)})
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost btn-icon"
                    title="Remove rough draft file"
                    onClick={() => setDraftFile(null)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        {/* Audio Files Dropzone (Required on Tab 1, Optional Timestamp Sync on Tab 2) */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <span>{modalTab === 'rough_draft' ? 'Audio / Video (Optional)' : 'Audio Files'}</span>
            {modalTab === 'rough_draft' && (
              <span className="ps-create-hint">Leave blank for Text &amp; Formatting Mode</span>
            )}
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <input
              ref={audioInputRef}
              type="file"
              accept=".wav,.mp3,.m4a,.mp4,.ogg,.flac,.webm"
              style={{ display: 'none' }}
              onChange={(e) => {
                handleSelectAudio(e.target.files?.[0] ?? null);
                e.target.value = '';
              }}
            />
            <div
              role="button"
              tabIndex={0}
              className={`ps-dropzone ${audioDragOver ? 'is-over' : ''}`}
              onClick={() => audioInputRef.current?.click()}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') audioInputRef.current?.click();
              }}
              onDragOver={(e) => {
                e.preventDefault();
                setAudioDragOver(true);
              }}
              onDragLeave={() => setAudioDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setAudioDragOver(false);
                const dropped = e.dataTransfer.files;
                if (dropped && dropped.length > 1) {
                  // M-7: never keep one and silently drop the rest
                  setErr(
                    `You dropped ${dropped.length} files. One job holds one recording: if they are parts of the same hearing, join them in order into one file first, or make a job for each.`
                  );
                  return;
                }
                const f = dropped?.[0];
                if (f) handleSelectAudio(f);
              }}
            >
              <Upload size={14} style={{ flexShrink: 0 }} />
              <span>
                Drag and drop or <b>click here</b> to upload your audio file
              </span>
            </div>

            {audioFile && (
              <div className="ps-uploaded-file">
                <div className="ps-uploaded-icon">
                  <Mic size={16} />
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="ellip" style={{ fontWeight: 700, fontSize: 13 }}>
                    {audioFile.name}
                  </div>
                  <div className="tnum" style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
                    Ready · {formatHms(audioDurationS)} ({formatBytes(audioFile.size)})
                  </div>
                </div>
                <button
                  type="button"
                  className="btn btn-ghost btn-icon"
                  title="Remove audio file"
                  onClick={() => {
                    setAudioFile(null);
                    setAudioDurationS(null);
                  }}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <span style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
                Zoom multi-channel audio, For The Record (FTR), MP3, WAV, M4A, MP4 and other audio formats
              </span>
              {audioFile && (
                <span className="tnum" style={{ fontSize: 12, fontWeight: 700, color: 'var(--color-text)' }}>
                  Total audio duration: {formatHms(audioDurationS)}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Upload Attachments (Notices, Witness Lists, or Case Glossaries) */}
        {modalTab === 'transcribe' && (
        <div className="ps-create-row">
          <div className="ps-create-label">
            <span>Upload Attachments</span>
            <span className="ps-create-hint">Notices, witness lists, or case glossaries (optional)</span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <input
              ref={attInputRef}
              type="file"
              multiple
              accept=".txt,.csv,.md,.pdf,.docx"
              style={{ display: 'none' }}
              onChange={(e) => {
                if (e.target.files) handleAddAttachments(e.target.files);
                e.target.value = '';
              }}
            />
            <div
              role="button"
              tabIndex={0}
              className={`ps-dropzone ${attDragOver ? 'is-over' : ''}`}
              onClick={() => attInputRef.current?.click()}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') attInputRef.current?.click();
              }}
              onDragOver={(e) => {
                e.preventDefault();
                setAttDragOver(true);
              }}
              onDragLeave={() => setAttDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setAttDragOver(false);
                if (e.dataTransfer.files) handleAddAttachments(e.dataTransfer.files);
              }}
            >
              <FileText size={14} style={{ flexShrink: 0 }} />
              <span>
                Drag and drop or <b>click here</b> to upload attachments or raw transcripts
              </span>
            </div>
            {attachments.length > 0 && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {attachments.map((f, idx) => (
                  <span key={`${f.name}-${idx}`} className="ps-pill ps-pill-info" style={{ gap: 6 }}>
                    <span>{f.name} ({formatBytes(f.size)})</span>
                    <button
                      type="button"
                      style={{ border: 0, background: 'transparent', cursor: 'pointer', padding: 0, fontWeight: 800, color: 'inherit' }}
                      aria-label={`Remove ${f.name}`}
                      onClick={() => setAttachments((cur) => cur.filter((_, i) => i !== idx))}
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
        )}

        {/* Applied Rule Summary */}
        <div
          style={{
            padding: '8px 12px',
            background: 'var(--color-neutral-100)',
            border: '1px solid var(--color-divider)',
            fontSize: 12,
            color: 'var(--color-neutral-700)',
            display: 'flex',
            flexDirection: 'column',
            gap: 2,
          }}
        >
          <span>
            <b>{getFormatJurisdictionMeta(jurisdiction).label}:</b>{' '}
            {getFormatJurisdictionMeta(jurisdiction).summary}
          </span>
          <span>
            <b>{getProceedingTypeMeta(proceedingType).label}:</b>{' '}
            {getProceedingTypeMeta(proceedingType).summary}
          </span>
        </div>

        {/* Case (optional) */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <label htmlFor="ps-new-case-sel">Case</label>
            <span className="ps-create-hint">Associate this job with a case (optional)</span>
          </div>
          <div>
            <select
              id="ps-new-case-sel"
              className="input"
              value={caseId}
              onChange={(e) => setCaseId(e.target.value)}
            >
              <option value="">None (standalone job)</option>
              {cases.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title}{c.cause ? ` · Cause ${c.cause}` : ''}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Notes / Expected Names */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <label htmlFor="ps-new-notes">Notes &amp; Names</label>
            <span className="ps-create-hint">Optional speaker hints or case spellings</span>
          </div>
          <div>
            <textarea
              id="ps-new-notes"
              className="input"
              rows={2}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Optional: expected witness or counsel names (e.g. Dee Ann Whitlock, Rachel Okafor, Michael Delaney)"
            />
          </div>
        </div>

        {/* Tags & Deadline */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <label htmlFor="ps-new-tags">Tags &amp; Deadline</label>
            <span className="ps-create-hint">Comma separated tags and optional due date</span>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 170px', gap: 8 }}>
            <input
              id="ps-new-tags"
              className="input"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              placeholder="Add tags..."
            />
            <input
              aria-label="Deadline"
              className="input"
              type="date"
              value={deadline}
              onChange={(e) => setDeadline(e.target.value)}
            />
          </div>
        </div>

        {/* Engine Execution Mode Selector */}
        <div className="ps-create-row">
          <div className="ps-create-label">
            <label>Processing Engine</label>
            <span className="ps-create-hint">Local PC runs offline free; Cloud Fast-Lane uses hosted credits</span>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className={`btn btn-sm ${engineMode === 'local' ? 'btn-ink' : 'btn-secondary'}`}
              onClick={() => setEngineMode('local')}
            >
              Local PC Engine ($0.00 · Offline)
            </button>
            <button
              type="button"
              className={`btn btn-sm ${engineMode === 'cloud' ? 'btn-ink' : 'btn-secondary'}`}
              onClick={() => setEngineMode('cloud')}
              disabled={cloudTx !== 'simulated' && cloudTx !== 'live'}
              title={cloudTx === 'off' || cloudTx === null ? 'Hosted transcription is not available yet. Your recording is transcribed on this PC at no charge.' : undefined}
            >
              Cloud Fast-Lane ($15/hr Credits)
            </button>
          </div>
          {cloudTx === 'off' && (
            <div className="ps-create-hint" style={{ marginTop: 6 }}>
              Cloud Fast-Lane is not available yet. Recordings are transcribed on this PC, free and private.
            </div>
          )}
          {engineMode === 'cloud' && cloudTx === 'simulated' && (
            <div className="ps-create-hint" role="note" style={{ marginTop: 6 }}>
              Test mode: hosted transcription is not connected yet, so this recording is still transcribed on this PC.
              The credits shown are test credits, not real money.
            </div>
          )}
        </div>

        {/* Account Balance & Job Usage Strip */}
        <div className="ps-create-cost-bar" style={insufficientBalance ? { borderColor: 'var(--status-red-bd)', background: 'var(--status-red-bg)' } : undefined}>
          <div>
            <b>
              {engineMode === 'local' ? 'Local Compute:' : 'Cloud Balance:'}{' '}
              <span className="tnum">
                {engineMode === 'local' ? '$0.00' : `$${availableUsd.toFixed(2)}`}
              </span>
            </b>
            <span style={{ color: 'var(--color-muted)', marginLeft: 8, fontSize: 12 }}>
              {modalTab === 'rough_draft' && !audioFile
                ? 'Text & Formatting Mode · $0.00 (No audio transcription charge)'
                : engineMode === 'local'
                  ? 'On-Device Whisper Engine · Unlimited $0.00 local processing'
                  : estimatedCost > 0
                    ? `Cloud Fast-Lane hold: $${estimatedCost.toFixed(2)} ($15/hr${rush ? ' · Rush x1.25' : ''})`
                    : 'Attach audio for Cloud Fast-Lane ($15.00/hr · $0.25 min)'}
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {insufficientBalance ? (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => onOpenBilling?.(shortfall)}
              >
                Add Funds (+${Math.max(10, Math.ceil(shortfall))}) →
              </button>
            ) : (
              <span className="tnum" style={{ fontSize: 12, fontWeight: 700, color: 'var(--status-green-fg)' }}>
                {modalTab === 'rough_draft' && !audioFile
                  ? 'Text & Formatting Mode · $0.00 (No audio transcription charge)'
                  : engineMode === 'local'
                    ? 'Private Offline PC Run · $0.00'
                    : estimatedCost > 0
                      ? `After cloud job: $${Math.max(0, availableUsd - estimatedCost).toFixed(2)}`
                      : 'Covered by hosted wallet'}
              </span>
            )}
          </div>
        </div>

        {err && (
          <div className="ps-alert is-accent" role="alert" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
            <span>{err}</span>
            {insufficientBalance && onOpenBilling && (
              <button type="button" className="btn btn-primary btn-sm" onClick={() => onOpenBilling(shortfall)}>
                Add Funds →
              </button>
            )}
          </div>
        )}
      </div>
    </Dialog>
  );
};
