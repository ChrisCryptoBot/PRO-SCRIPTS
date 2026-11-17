import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { WatchFolderSettings } from '../components/WatchFolder';
import {
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  EyeOff,
  FileText,
  FileUp,
  Lock,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
} from 'lucide-react';
import {
  api,
  ApiError,
  cloudApi,
  getActiveLocalAccount,
  getCloudToken,
  getReviewer,
  saveLocalWorkstationProfile,
  setReviewer,
} from '../api/client';
import type {
  CaseRecord,
  CloudWalletBalance,
  HealthResponse,
  JobSummary,
  PortalPayload,
  WorkspaceConfig,
} from '../api/types';
import { Dialog } from '../components/Dialog';
import { StatusLabel } from '../components/StatusLabel';
import {
  formatBillingCopySummary,
  getJobBilledAt,
  getJobBillingStatus,
  getJobPaidAt,
  getJobPagesForBilling,
  getJobRatePerPage,
  type JobBillingStatus,
} from '../lib/billingTracker';
import {
  JURISDICTIONS,
  type JurisdictionId,
  getActiveJurisdiction,
  setActiveJurisdiction,
} from '../lib/jurisdictionRules';
import {
  FORMAT_JURISDICTIONS,
  type FormatJurisdictionId,
  getDefaultFormattingJurisdiction,
  setDefaultFormattingJurisdiction,
} from '../lib/proceedingRules';
import { getAccountWallet, syncHostedWalletToDisplay } from '../lib/paymentUtils';
import {
  MAX_ACCOUNTS_PER_PC,
  REFERRAL_BONUS_USD,
  getDeviceSecurityState,
} from '../lib/referralFraud';

export const SettingsScreen: React.FC<{
  health: HealthResponse | null;
  who: string;
  onWhoChange: (w: string) => void;
  onOpenBilling?: (tab?: 'topup' | 'cards' | 'history' | 'referrals') => void;
  onToast: (msg: string) => void;
}> = ({ health, who, onWhoChange, onOpenBilling, onToast }) => {
  const initialAcc = getActiveLocalAccount(who || getReviewer());
  const [nameInput, setNameInput] = useState(who || initialAcc?.name || getReviewer());
  const [emailInput, setEmailInput] = useState(initialAcc?.email || '');
  const [phoneInput, setPhoneInput] = useState(initialAcc?.phone || '');
  const [ws, setWs] = useState<WorkspaceConfig | null>(null);
  const [jurisdiction, setJurisdiction] = useState<JurisdictionId>(() => getActiveJurisdiction());
  const [formattingJurisdiction, setFormattingJurisdiction] = useState<FormatJurisdictionId>(() =>
    getDefaultFormattingJurisdiction()
  );
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [cloudBal, setCloudBal] = useState<CloudWalletBalance | null>(null);

  const liveBalance = cloudBal ? cloudBal.available_cents / 100 : getAccountWallet(who || getReviewer()).balance;

  useEffect(() => {
    const acc = getActiveLocalAccount(who || getReviewer());
    setNameInput(who || acc?.name || getReviewer());
    setEmailInput(acc?.email || '');
    setPhoneInput(acc?.phone || '');
    if (getCloudToken()) {
      cloudApi
        .getBalance(who || getReviewer())
        .then((b) => {
          setCloudBal(b);
          syncHostedWalletToDisplay(who || getReviewer(), b);
        })
        .catch(() => setCloudBal(null));
    } else {
      setCloudBal(null);
    }
  }, [who]);

  useEffect(() => {
    api
      .getWorkspace()
      .then((w) => setWs(w))
      .catch(() => undefined);
  }, []);

  const saveAll = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const cleaned = nameInput.trim() || 'Jordan Vance';
      const acc = getActiveLocalAccount(who || cleaned);
      saveLocalWorkstationProfile({
        ...(acc || {}),
        name: cleaned,
        email: emailInput.trim(),
        phone: phoneInput.trim(),
        credit_balance: liveBalance,
      });
      setReviewer(cleaned);
      onWhoChange(cleaned);
      setActiveJurisdiction(jurisdiction);
      setDefaultFormattingJurisdiction(formattingJurisdiction);
      if (ws) {
        const savedWs = await api.updateWorkspace({
          default_rate_per_page: Number(ws.default_rate_per_page) || 2.0,
          human_finishing_rate: Number(ws.human_finishing_rate) || 1.25,
          rush_multiplier: Number(ws.rush_multiplier) || 1.25,
          net_days: Number(ws.net_days) || 30,
          default_whisper_model: ws.default_whisper_model,
          ai_assist: ws.ai_assist,
        });
        setWs(savedWs);
      }
      onToast('Saved your account details & privacy defaults.');
    } catch (error) {
      onToast(error instanceof ApiError ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ padding: 20, maxWidth: 1020, display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div className="ps-section-head">
        <span style={{ fontSize: 'var(--type-secondary)', color: 'var(--color-muted)' }}>
          Personal account preferences and on-device engine settings. Zero external file sync and zero data sharing.
        </span>
      </div>

      <form onSubmit={saveAll} style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        <div className="ps-split-2" style={{ alignItems: 'start' }}>
          <section className="ps-card-section">
            <div className="ps-section-head">
              <div className="ps-kicker">Your Account and Engine Defaults</div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                {cloudBal?.trust_level && (
                  <span className="ps-pill ps-pill-info">
                    {cloudBal.trust_level === 'stage_2_card'
                      ? 'Stage 2 Verified'
                      : cloudBal.trust_level === 'stage_1_email_phone'
                        ? 'Stage 1 Verified'
                        : 'Unverified'}
                  </span>
                )}
                <span className="ps-pill ps-pill-neutral tnum">
                  PC Slots: {getDeviceSecurityState().registrations.length}/{MAX_ACCOUNTS_PER_PC}
                </span>
                <span className="ps-pill ps-pill-success tnum">
                  ${liveBalance.toFixed(2)} {cloudBal ? 'Cloud Credits' : 'Cached Credits'}
                </span>
              </div>
            </div>
            <div className="field">
              <label>Your Name</label>
              <input
                className="input"
                placeholder="e.g. Jordan Vance"
                value={nameInput}
                onChange={(e) => setNameInput(e.target.value)}
              />
            </div>
            <div className="ps-split-2" style={{ gap: 12 }}>
              <div className="field">
                <label>Account Email</label>
                <input
                  className="input"
                  type="email"
                  value={emailInput}
                  onChange={(e) => setEmailInput(e.target.value)}
                  placeholder="name@example.com"
                />
              </div>
              <div className="field">
                <label>Verified Phone ($100 Trial)</label>
                <input
                  className="input tnum"
                  type="tel"
                  value={phoneInput}
                  onChange={(e) => setPhoneInput(e.target.value)}
                  placeholder="(512) 555-0194"
                />
              </div>
            </div>
            {onOpenBilling && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', paddingTop: 2, alignItems: 'center' }}>
                <button type="button" className="btn btn-ink btn-sm" onClick={() => onOpenBilling('topup')}>
                  Add Funds / Top Up
                </button>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpenBilling('cards')}>
                  Saved Cards and Auto-Reload
                </button>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpenBilling('referrals')}>
                  Refer a Reporter (+${REFERRAL_BONUS_USD})
                </button>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpenBilling('history')}>
                  Receipts and Ledger
                </button>
              </div>
            )}
            {ws && (
              <>
                <div className="field">
                  <label>Default speech model</label>
                  <select
                    className="input"
                    value={ws.default_whisper_model}
                    onChange={(e) => setWs({ ...ws, default_whisper_model: e.target.value })}
                  >
                    <option value="small.en">Fast local (CPU / GPU)</option>
                    <option value="medium.en">Balanced local</option>
                    <option value="distil-large-v3">High accuracy local</option>
                    <option value="large-v3">Maximum accuracy local</option>
                  </select>
                </div>
                <div className="ps-split-2" style={{ gap: 12 }}>
                  <div className="field">
                    <label>Default Statutory Rules (Calendar Deadlines)</label>
                    <select
                      className="input"
                      value={jurisdiction}
                      onChange={(e) => {
                        const nextJur = e.target.value as JurisdictionId;
                        setJurisdiction(nextJur);
                        setActiveJurisdiction(nextJur);
                      }}
                    >
                      {JURISDICTIONS.map((j) => (
                        <option key={j.id} value={j.id}>
                          {j.label} — {j.fullName}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>Default Formatting Jurisdiction (Transcripts)</label>
                    <select
                      className="input"
                      value={formattingJurisdiction}
                      onChange={(e) => {
                        const nextFmt = e.target.value as FormatJurisdictionId;
                        setFormattingJurisdiction(nextFmt);
                        setDefaultFormattingJurisdiction(nextFmt);
                      }}
                    >
                      {FORMAT_JURISDICTIONS.map((j) => (
                        <option key={j.id} value={j.id}>
                          {j.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </>
            )}
          </section>

          <section className="ps-card-section">
            <div className="ps-section-head">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <div className="ps-kicker">Data Privacy and Clean Export Policy</div>
                <span className="ps-pill ps-pill-success">On-Device Only</span>
              </div>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div
                style={{
                  padding: '10px 12px',
                  background: 'var(--color-neutral-100)',
                  border: '1px solid var(--color-divider)',
                  display: 'flex',
                  gap: 10,
                  alignItems: 'flex-start',
                }}
              >
                <EyeOff size={15} style={{ color: 'var(--color-accent)', flexShrink: 0, marginTop: 2 }} />
                <div>
                  <b style={{ fontSize: 13, display: 'block', marginBottom: 2 }}>
                    Personal Account, Zero Data Sharing
                  </b>
                  <span style={{ fontSize: 12.5, color: 'var(--color-muted)', lineHeight: 1.45 }}>
                    Your name, email, and phone number are used solely for your account and $100 starter balance — never sold, shared, or linked to CSR credentials.
                  </span>
                </div>
              </div>

              <div
                style={{
                  padding: '10px 12px',
                  background: 'var(--color-neutral-100)',
                  border: '1px solid var(--color-divider)',
                  display: 'flex',
                  gap: 10,
                  alignItems: 'flex-start',
                }}
              >
                <ShieldCheck size={15} style={{ color: 'var(--status-green-fg)', flexShrink: 0, marginTop: 2 }} />
                <div>
                  <b style={{ fontSize: 13, display: 'block', marginBottom: 2 }}>
                    Clean, Neutral Document Output
                  </b>
                  <span style={{ fontSize: 12.5, color: 'var(--color-muted)', lineHeight: 1.45 }}>
                    Exported TXT, RTF, and DOCX documents contain speaker-named dialogue only — zero embedded application metadata or author stamps.
                  </span>
                </div>
              </div>

              <div
                style={{
                  padding: '10px 12px',
                  background: 'var(--color-neutral-100)',
                  border: '1px solid var(--color-divider)',
                  display: 'flex',
                  gap: 10,
                  alignItems: 'flex-start',
                }}
              >
                <Lock size={15} style={{ color: 'var(--color-text)', flexShrink: 0, marginTop: 2 }} />
                <div>
                  <b style={{ fontSize: 13, display: 'block', marginBottom: 2 }}>
                    Exclusive Local Storage (127.0.0.1)
                  </b>
                  <span style={{ fontSize: 12.5, color: 'var(--color-muted)', lineHeight: 1.45 }}>
                    Audio files never leave your computer. Deleting a job removes its local workspace folder immediately with zero cloud copies.
                  </span>
                </div>
              </div>
            </div>
          </section>
        </div>

        <section className="ps-card-section">
          <div className="ps-section-head">
            <div className="ps-kicker">Local processing and optional endpoint</div>
            <StatusLabel tone="success" label="Local offline engine · no key required" />
          </div>
          <p style={{ margin: 0, fontSize: 13, color: 'var(--color-muted)' }}>
            {ws?.ai_assist?.note ||
              'All transcription, multi-decode consensus, speaker voice-prints, glossary scans, and index extraction run locally on this PC.'}
          </p>
          {ws && (
            <div className="ps-split-2" style={{ marginTop: 4 }}>
              <div className="field">
                <label>Optional local model endpoint (blank for built-in rules)</label>
                <input
                  className="input"
                  value={ws.ai_assist.endpoint}
                  placeholder="Optional local URL (leave blank for offline rules)"
                  onChange={(e) =>
                    setWs({
                      ...ws,
                      ai_assist: { ...ws.ai_assist, endpoint: e.target.value },
                    })
                  }
                />
              </div>
              <div className="field">
                <label>Delivery output directory</label>
                <div className="ps-copy-path" title={ws.delivery_dir ?? ''}>
                  <span>{ws.delivery_dir || 'Not configured'}</span>
                  {ws.delivery_dir && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ flexShrink: 0, padding: '2px 6px' }}
                      onClick={() => {
                        navigator.clipboard?.writeText(ws.delivery_dir ?? '');
                        onToast('Copied delivery directory path.');
                      }}
                    >
                      <Copy size={12} /> Copy
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}
        </section>

        <div>
          <button type="submit" className="btn btn-ink" disabled={saving}>
            <Check size={14} /> {saving ? 'Saving…' : 'Save all settings'}
          </button>
        </div>
      </form>

      <WatchFolderSettings onToast={onToast} />

      <div className="ps-section-hair" style={{ paddingTop: 10 }}>
        <button
          type="button"
          onClick={() => setDiagnosticsOpen((v) => !v)}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            padding: '6px 10px',
            border: '1px solid var(--color-divider)',
            borderRadius: 2,
            background: diagnosticsOpen ? 'var(--color-neutral-100)' : 'transparent',
            cursor: 'pointer',
            fontSize: 12.5,
            fontWeight: 600,
            color: 'var(--color-text)',
          }}
        >
          {diagnosticsOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          Engine diagnostics &amp; runtime details
        </button>
        {diagnosticsOpen && (
          <div className="ps-split-2" style={{ fontSize: 13, marginTop: 10, padding: '10px 12px', border: '1px solid var(--color-divider)', background: 'var(--color-neutral-100)' }}>
            <div>Engine version: <b className="tnum">{health?.engine ?? '—'}</b></div>
            <div>Execution host: <b>{health?.location ?? 'this PC'}</b></div>
            <div>Pipeline runtime ready: <b>{health?.pipeline_python_ok ? 'Yes' : 'No'}</b></div>
            <div>Command runner reachable: <b>{health?.crp_ok ? 'Yes' : 'No'}</b></div>
            <div>Cloud models enabled: <b>{health?.hosted_models ? 'On' : 'Off (100% local)'}</b></div>
            <div>Queued background runs: <b className="tnum">{health?.queued ?? 0}</b></div>
          </div>
        )}
      </div>
    </div>
  );
};

const PROPER_NOUN_STOP = new Set([
  'The', 'This', 'That', 'These', 'Those', 'Yes', 'No', 'Okay', 'Good', 'Well', 'Thank', 'Thanks',
  'Your', 'Honor', 'Court', 'State', 'Defense', 'Counsel', 'Morning', 'Afternoon', 'Objection',
  'Sustained', 'Overruled', 'Motion', 'Order', 'Here', 'There', 'Where', 'When', 'What', 'Which',
  'Please', 'Right', 'Just', 'Now', 'Then', 'And', 'But', 'For', 'With', 'All', 'Proceed', 'Record',
  'On', 'Off', 'Judge', 'Witness', 'Clerk', 'Bailiff', 'Reporter', 'Texas', 'County',
]);

export const CasesScreen: React.FC<{
  jobs: JobSummary[];
  onOpenWorkspace: (jobId: string) => void;
}> = ({ jobs, onOpenWorkspace }) => {
  const [cases, setCases] = useState<CaseRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [newTitle, setNewTitle] = useState('');
  const [newCause, setNewCause] = useState('');
  const [newTerm, setNewTerm] = useState('');
  const [newPref, setNewPref] = useState('');
  const [syncJobId, setSyncJobId] = useState(jobs[0]?.job_id ?? '');
  const [msg, setMsg] = useState<string | null>(null);
  const [extractBusy, setExtractBusy] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState('');
  const [newSpkCode, setNewSpkCode] = useState('');
  const [newSpkLabel, setNewSpkLabel] = useState('');

  const load = useCallback(async () => {
    const res = await api.listCases();
    setCases(res.cases);
    setSelectedId((cur) => cur || res.cases[0]?.id || null);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const activeCase = cases.find((c) => c.id === selectedId) ?? null;
  const totalGlossaryTerms = useMemo(
    () => cases.reduce((sum, c) => sum + c.glossary.length, 0),
    [cases]
  );
  const totalLinkedHearings = useMemo(
    () => cases.reduce((sum, c) => sum + (c.jobs?.length ?? 0), 0),
    [cases]
  );

  const addCaseSpeaker = async () => {
    if (!activeCase || !newSpkCode.trim() || !newSpkLabel.trim()) return;
    const nextSpeakers = [
      ...(activeCase.speakers ?? []),
      { code: newSpkCode.trim().toUpperCase(), label: newSpkLabel.trim().toUpperCase() },
    ];
    await api.saveCase({ ...activeCase, speakers: nextSpeakers });
    setNewSpkCode('');
    setNewSpkLabel('');
    await load();
    setMsg('Added speaker shorthand to case roster.');
  };

  const removeCaseSpeaker = async (idx: number) => {
    if (!activeCase) return;
    await api.saveCase({
      ...activeCase,
      speakers: (activeCase.speakers ?? []).filter((_, i) => i !== idx),
    });
    await load();
  };

  const createNewCase = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;
    const saved = await api.saveCase({
      title: newTitle.trim(),
      cause: newCause.trim(),
      glossary: [],
      speakers: [],
    });
    setNewTitle('');
    setNewCause('');
    await load();
    setSelectedId(saved.id);
    setMsg(`Saved case "${saved.title}".`);
  };

  const addGlossaryTerm = async () => {
    if (!activeCase || !newTerm.trim()) return;
    const nextGlossary = [
      ...activeCase.glossary,
      {
        term: newTerm.trim(),
        preferred: (newPref || newTerm).trim(),
        category: 'Glossary',
      },
    ];
    await api.saveCase({ ...activeCase, glossary: nextGlossary });
    setNewTerm('');
    setNewPref('');
    await load();
    setMsg(`Glossary updated (${nextGlossary.length} total term${nextGlossary.length === 1 ? '' : 's'} for "${activeCase.title}").`);
  };

  const removeGlossaryTerm = async (idx: number) => {
    if (!activeCase) return;
    await api.saveCase({
      ...activeCase,
      glossary: activeCase.glossary.filter((_, i) => i !== idx),
    });
    await load();
  };

  const syncToJob = async () => {
    if (!activeCase || !syncJobId) return;
    await api.saveCase(activeCase);
    const res = await api.applyCaseToJob(activeCase.id, syncJobId);
    setMsg(`Synced ${res.expected_names.length} glossary term(s) to hearing.`);
  };

  const extractProperNouns = async () => {
    if (!activeCase || !syncJobId) return;
    setExtractBusy(true);
    try {
      const res = await api.getLines(syncJobId);
      const existing = new Set(
        activeCase.glossary.map((g) => (g.preferred || g.term).trim().toLowerCase())
      );
      const found: string[] = [];
      const addCandidate = (raw: string) => {
        const clean = raw.replace(/[.,;:!?"'()]+$/g, '').trim();
        if (clean.length < 3) return;
        const words = clean.split(/\s+/);
        if (words.every((w) => PROPER_NOUN_STOP.has(w))) return;
        const key = clean.toLowerCase();
        if (existing.has(key) || found.some((f) => f.toLowerCase() === key)) return;
        found.push(clean);
      };

      const titlePat = /\b(?:Mr|Mrs|Ms|Dr|Judge|Officer|Sgt|Lt|Capt|Det|Trooper|Hon)\.\s+([A-Z][a-zA-Z'-]+(?:\s+[A-Z][a-zA-Z'-]+)?)/g;
      const multiPat = /\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,2})\b/g;

      for (const ln of res.lines) {
        if (!ln.text || ln.code === 'X') continue;
        let m: RegExpExecArray | null;
        titlePat.lastIndex = 0;
        while ((m = titlePat.exec(ln.text)) !== null) {
          addCandidate(m[1]);
        }
        multiPat.lastIndex = 0;
        while ((m = multiPat.exec(ln.text)) !== null) {
          const phrase = m[1];
          if (!phrase.split(/\s+/).some((w) => PROPER_NOUN_STOP.has(w))) {
            addCandidate(phrase);
          }
        }
      }

      if (found.length === 0) {
        setMsg('No additional proper nouns found in selected transcript.');
      } else {
        const appended = found.slice(0, 25).map((term) => ({
          term,
          preferred: term,
          category: 'Proper Noun',
        }));
        await api.saveCase({
          ...activeCase,
          glossary: [...activeCase.glossary, ...appended],
        });
        await load();
        setMsg(`Extracted ${appended.length} proper noun(s) from transcript into glossary.`);
      }
    } finally {
      setExtractBusy(false);
    }
  };

  const handleBulkImport = async () => {
    if (!activeCase || !importText.trim()) return;
    const existing = new Set(
      activeCase.glossary.map((g) => (g.preferred || g.term).trim().toLowerCase())
    );
    const lines = importText
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    const additions: Array<{ term: string; preferred: string; category: string }> = [];
    for (const ln of lines) {
      const sep = ln.includes('\t') ? '\t' : ln.includes(',') ? ',' : null;
      const parts = sep ? ln.split(sep).map((p) => p.trim()) : [ln];
      const term = parts[0];
      const preferred = parts[1] || term;
      if (!term || existing.has(preferred.toLowerCase())) continue;
      existing.add(preferred.toLowerCase());
      additions.push({ term, preferred, category: 'Imported' });
    }
    if (additions.length > 0) {
      await api.saveCase({
        ...activeCase,
        glossary: [...activeCase.glossary, ...additions],
      });
      await load();
      setMsg(`Imported ${additions.length} glossary entry(ies).`);
    }
    setImportText('');
    setImportOpen(false);
  };

  return (
    <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="ps-section-head" style={{ gap: 12 }}>
        <div>
          <span style={{ fontSize: 'var(--type-secondary)', color: 'var(--color-muted)' }}>
            Sync shared case styles, expected spellings, and speaker rosters directly into any hearing.
          </span>
        </div>
        <form onSubmit={createNewCase} style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <input
            className="input input-w-md"
            placeholder="Case style (e.g. State v. Stone)"
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
          />
          <input
            className="input input-w-sm"
            placeholder="Cause No."
            value={newCause}
            onChange={(e) => setNewCause(e.target.value)}
          />
          <button type="submit" className="btn btn-ink btn-sm">
            <Plus size={14} /> Add case
          </button>
        </form>
      </div>

      {msg && <div className="ps-alert">{msg}</div>}

      {/* Summary Ribbon */}
      <div className="ps-kpi-4" style={{ gridTemplateColumns: 'repeat(3, minmax(0, 1fr))' }}>
        <div className="ps-kpi-cell">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
            <span className="ps-kicker">Saved cases</span>
            <StatusLabel tone={cases.length > 0 ? 'info' : 'neutral'} label={cases.length > 0 ? 'Indexed' : 'Empty'} />
          </div>
          <span className="ps-kpi-val">{cases.length}</span>
          <span className="ps-kpi-sub">Shared case styles &amp; cause records</span>
        </div>

        <div className="ps-kpi-cell">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
            <span className="ps-kicker">Glossary terms</span>
            <span className="ps-pill ps-pill-neutral">Proper nouns</span>
          </div>
          <span className="ps-kpi-val">{totalGlossaryTerms}</span>
          <span className="ps-kpi-sub">Verified names &amp; terminology across cases</span>
        </div>

        <div className="ps-kpi-cell">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
            <span className="ps-kicker">Linked hearings</span>
            <span className="ps-pill ps-pill-success">Sync-ready</span>
          </div>
          <span className="ps-kpi-val">{totalLinkedHearings}</span>
          <span className="ps-kpi-sub">Proceedings synced with case rosters</span>
        </div>
      </div>

      <div className="ps-split-cases" style={{ alignItems: 'start' }}>
        <section className="ps-card-section">
          <div className="ps-section-head">
            <div className="ps-kicker">Cases ({cases.length})</div>
            <span className="ps-pill ps-pill-neutral">Select to manage</span>
          </div>
          {cases.length === 0 ? (
            <div className="ps-empty-state">
              <div className="ps-empty-state-icon">
                <FileText size={16} />
              </div>
              <div className="ps-empty-state-title">No shared case records yet</div>
              <div className="ps-empty-state-body">
                Add a case style and cause number above to maintain persistent name spellings and speaker rosters across multiple hearings.
              </div>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, background: 'var(--color-surface)', padding: 10, border: '1px solid var(--color-divider)' }}>
              {cases.map((c) => {
                const selected = c.id === selectedId;
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => setSelectedId(c.id)}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                      padding: '12px 14px',
                      border: selected ? '2px solid var(--color-text)' : '1px solid var(--color-divider)',
                      background: selected ? '#ffffff' : 'var(--color-neutral-100)',
                      boxShadow: selected ? 'var(--shadow-sm)' : undefined,
                      textAlign: 'left',
                      cursor: 'pointer',
                      color: 'var(--color-text)',
                      width: '100%',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, width: '100%' }}>
                      <span style={{ fontWeight: 800, fontSize: 15, letterSpacing: '-0.01em' }}>{c.title}</span>
                      {selected && <span className="ps-pill ps-pill-info">Selected</span>}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', fontSize: 12 }}>
                      <span className="tnum" style={{ color: 'var(--color-neutral-700)', fontFamily: 'var(--font-mono)' }}>
                        Cause {c.cause || '—'}
                      </span>
                      <span style={{ color: 'var(--color-neutral-400)' }}>·</span>
                      <span className="ps-pill ps-pill-neutral tnum">
                        {c.glossary.length} {c.glossary.length === 1 ? 'term' : 'terms'}
                      </span>
                      <span className="ps-pill ps-pill-neutral tnum">
                        {(c.jobs?.length ?? 0)} {(c.jobs?.length ?? 0) === 1 ? 'hearing' : 'hearings'}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </section>

        {activeCase ? (
          <section className="ps-card-section">
            <div className="ps-section-head">
              <div className="ps-kicker">Dictionary &amp; Speaker Manager · {activeCase.title}</div>
              {jobs.length > 0 && (
                <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                  <select
                    className="input"
                    style={{ width: 'min(180px, 100%)', minHeight: 30, fontSize: 12 }}
                    value={syncJobId}
                    onChange={(e) => setSyncJobId(e.target.value)}
                  >
                    {jobs.map((j) => (
                      <option key={j.job_id} value={j.job_id}>
                        {j.case}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={syncToJob}
                  >
                    <RefreshCw size={12} /> Sync to job
                  </button>
                </div>
              )}
            </div>

            {/* Quick Import & Transcript Noun Extraction Toolbar */}
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={!jobs.length || !syncJobId || extractBusy}
                onClick={extractProperNouns}
              >
                <Sparkles size={13} /> {extractBusy ? 'Scanning…' : 'Extract proper nouns from transcript'}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setImportOpen(true)}
              >
                <FileUp size={13} /> Import CSV / Word list
              </button>
            </div>

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <input
                className="input"
                style={{ flex: 1, minWidth: 140 }}
                placeholder="Term / phrase (e.g. Whitcomb)"
                value={newTerm}
                onChange={(e) => setNewTerm(e.target.value)}
              />
              <input
                className="input"
                style={{ flex: 1, minWidth: 140 }}
                placeholder="Preferred spelling (optional)"
                value={newPref}
                onChange={(e) => setNewPref(e.target.value)}
              />
              <button type="button" className="btn btn-ink btn-sm" onClick={addGlossaryTerm}>
                <Plus size={14} /> Add
              </button>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column' }}>
              {activeCase.glossary.length === 0 ? (
                <div className="ps-empty-state" style={{ padding: 14 }}>
                  <div className="ps-empty-state-title" style={{ fontSize: 13 }}>
                    No glossary terms for this case yet
                  </div>
                  <div className="ps-empty-state-body" style={{ fontSize: 12 }}>
                    Add expected witness spellings above, import a CSV/word list, or scan proper nouns from the active transcript.
                  </div>
                </div>
              ) : (
                activeCase.glossary.map((g, i) => (
                  <div
                    key={i}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 8,
                      padding: '8px 4px',
                      borderBottom: '1px solid var(--color-divider)',
                      fontSize: 12.5,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <b>{g.preferred || g.term}</b>
                      {g.preferred && g.preferred !== g.term && (
                        <span style={{ color: 'var(--color-muted)' }}>(variant: {g.term})</span>
                      )}
                      {g.category && (
                        <span className="ps-pill ps-pill-neutral">{g.category}</span>
                      )}
                    </div>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: 2, color: 'var(--color-muted)' }}
                      onClick={() => removeGlossaryTerm(i)}
                      aria-label="Remove term"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                ))
              )}
            </div>

            {/* Case Speaker Shorthand & Courtroom Roster */}
            <div className="ps-section-hair" style={{ paddingTop: 12, gap: 8 }}>
              <div className="ps-section-head">
                <div className="ps-kicker">Case speaker shorthand roster</div>
                <span style={{ fontSize: 11, color: 'var(--color-muted)' }}>
                  UFM codes: C = THE COURT · W = THE WITNESS
                </span>
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <input
                  className="input tnum"
                  style={{ width: 90, fontFamily: 'var(--font-mono)' }}
                  placeholder="Code (PR)"
                  value={newSpkCode}
                  onChange={(e) => setNewSpkCode(e.target.value)}
                />
                <input
                  className="input"
                  style={{ flex: 1, minWidth: 160 }}
                  placeholder="Official speaker label (e.g. MS. REYES:)"
                  value={newSpkLabel}
                  onChange={(e) => setNewSpkLabel(e.target.value)}
                />
                <button type="button" className="btn btn-secondary btn-sm" onClick={addCaseSpeaker}>
                  <Plus size={13} /> Add speaker
                </button>
              </div>
              {(activeCase.speakers ?? []).length > 0 ? (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {(activeCase.speakers ?? []).map((sp, idx) => (
                    <span
                      key={`${sp.code}-${idx}`}
                      className="ps-pill ps-pill-neutral"
                      style={{ gap: 6 }}
                    >
                      <b style={{ fontFamily: 'var(--font-mono)' }}>{sp.code}</b> → {sp.label}
                      <button
                        type="button"
                        onClick={() => removeCaseSpeaker(idx)}
                        style={{ border: 0, background: 'transparent', padding: 0, cursor: 'pointer', color: 'var(--color-muted)' }}
                        aria-label={`Remove speaker ${sp.code}`}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
              ) : (
                <div style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                  No custom case speakers stored yet. Add counsel or witness codes above to share across hearings.
                </div>
              )}
            </div>

            {activeCase.jobs && activeCase.jobs.length > 0 && (
              <div className="ps-section-hair" style={{ paddingTop: 10 }}>
                <div className="ps-kicker">Linked hearings</div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {activeCase.jobs.map((j) => (
                    <button
                      key={j.job_id}
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => onOpenWorkspace(j.job_id)}
                    >
                      {j.hearing_date || j.job_id} →
                    </button>
                  ))}
                </div>
              </div>
            )}
          </section>
        ) : (
          <div className="ps-empty-state">
            <div className="ps-empty-state-title">Select a case</div>
            <div className="ps-empty-state-body">
              Choose a case from the left panel or create a new one above to manage its dictionary and speaker roster.
            </div>
          </div>
        )}
      </div>

      {/* Bulk Import CSV / Word List Modal */}
      <Dialog
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title={`Import Word List · ${activeCase?.title ?? ''}`}
        footer={
          <>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => setImportOpen(false)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-ink btn-sm"
              disabled={!importText.trim()}
              onClick={handleBulkImport}
            >
              <FileUp size={13} /> Import terms
            </button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <p style={{ margin: 0, fontSize: 12.5, color: 'var(--color-muted)' }}>
            Enter one term per line (or <code>misspelling, Preferred Spelling</code>), or upload a CSV / TXT glossary file.
          </p>
          <label className="btn btn-secondary btn-sm" style={{ alignSelf: 'flex-start', cursor: 'pointer' }}>
            <FileUp size={13} /> Load .csv or .txt file
            <input
              type="file"
              accept=".csv,.txt"
              style={{ display: 'none' }}
              onChange={async (e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (!file) return;
                const txt = await file.text();
                setImportText((prev) => (prev ? `${prev}\n${txt}` : txt));
              }}
            />
          </label>
          <textarea
            className="input"
            rows={7}
            placeholder={"Officer Dale Whitcomb\nMarisol Reyes\nWickman, Whitcomb"}
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
          />
        </div>
      </Dialog>
    </div>
  );
};

export const ReporterPortalScreen: React.FC<{
  jobs: JobSummary[];
  onOpenDeliver: (jobId: string) => void;
}> = ({ jobs, onOpenDeliver }) => {
  const [selectedId, setSelectedId] = useState(jobs[0]?.job_id ?? '');
  const [portal, setPortal] = useState<PortalPayload | null>(null);
  const [commentText, setCommentText] = useState('');
  const [pageLine, setPageLine] = useState('');

  const loadPortal = useCallback(async () => {
    if (!selectedId) return;
    const res = await api.getPortal(selectedId);
    setPortal(res);
  }, [selectedId]);

  useEffect(() => {
    loadPortal();
  }, [loadPortal]);

  const postComment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedId || !commentText.trim()) return;
    await api.addComment(selectedId, commentText.trim(), pageLine.trim() || null, 'Reporter');
    setCommentText('');
    setPageLine('');
    await loadPortal();
  };

  const versions = portal?.job?.versions ?? [];
  const latest = versions[versions.length - 1];
  const docxName = latest?.docx ? latest.docx.split(/[\\/]/).pop() : null;
  const pdfName = latest?.pdf ? latest.pdf.split(/[\\/]/).pop() : null;

  return (
    <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="ps-section-head">
        <div>
          <span style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            Download finished UFM deliverables and post certificate or page sign-off notes.
          </span>
        </div>
        {jobs.length > 0 && (
          <select
            className="input"
            style={{ width: 'min(280px, 100%)' }}
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
          >
            {jobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {j.case} · {j.hearing_date || ''}
              </option>
            ))}
          </select>
        )}
      </div>

      {portal && (
        <div className="ps-split-2" style={{ alignItems: 'start' }}>
          <section className="ps-section">
            <div className="ps-kicker">Deliverables &amp; Gate Status</div>
            <div style={{ fontSize: 15, fontWeight: 700 }}>{portal.job.case}</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', fontSize: 13 }}>
              <StatusLabel
                tone={(portal.job.gate?.met ?? 0) === (portal.job.gate?.of ?? 7) ? 'ink' : 'accent'}
                label={`Gate ${portal.job.gate?.met ?? 0}/${portal.job.gate?.of ?? 7} passed`}
              />
              <span className="tnum" style={{ color: 'var(--color-muted)' }}>
                {latest ? `Latest build: v${latest.version} (${latest.pages} pp)` : 'No build yet'}
              </span>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 4 }}>
              {latest && docxName && (
                <a className="btn btn-primary btn-sm" href={api.deliverableUrl(portal.job.job_id, latest.version, docxName)}>
                  <Download size={14} /> Download DOCX
                </a>
              )}
              {latest && pdfName && (
                <a className="btn btn-secondary btn-sm" href={api.deliverableUrl(portal.job.job_id, latest.version, pdfName)}>
                  <Download size={14} /> Download PDF
                </a>
              )}
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpenDeliver(portal.job.job_id)}>
                Open Delivery package
              </button>
            </div>
          </section>

          <section className="ps-section">
            <div className="ps-kicker">Reporter Review Notes ({portal.comments.length})</div>
            <form onSubmit={postComment} style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <input
                className="input tnum"
                style={{ width: 90 }}
                placeholder="p5:12"
                value={pageLine}
                onChange={(e) => setPageLine(e.target.value)}
              />
              <input
                className="input"
                style={{ flex: 1, minWidth: 160 }}
                placeholder="Add reporter note or sign-off…"
                value={commentText}
                onChange={(e) => setCommentText(e.target.value)}
              />
              <button type="submit" className="btn btn-secondary btn-sm">Post</button>
            </form>
            <div>
              {portal.comments.map((cmt) => (
                <div
                  key={cmt.id}
                  style={{
                    padding: '8px 4px',
                    borderBottom: '1px solid var(--color-divider)',
                    fontSize: 12.5,
                  }}
                >
                  <div style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
                    <b style={{ color: 'var(--color-text)' }}>{cmt.author}</b> ({cmt.role}) {cmt.page_line ? `· ${cmt.page_line}` : ''} · {cmt.ts.slice(0, 16)}
                  </div>
                  <div style={{ marginTop: 2 }}>{cmt.text}</div>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}
    </div>
  );
};

interface BillingTrackerScreenProps {
  jobs: JobSummary[];
  onRefreshJobs: () => void;
  onOpenWorkspace: (jobId: string, tab?: 'transcript' | 'front' | 'index' | 'checks' | 'audit') => void;
  onToast: (msg: string) => void;
}

const fmtShortDate = (iso: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
};

export const BillingTrackerScreen: React.FC<BillingTrackerScreenProps> = ({
  jobs,
  onRefreshJobs,
  onOpenWorkspace,
  onToast,
}) => {
  const [filter, setFilter] = useState<'all' | JobBillingStatus>('all');
  const [rateDrafts, setRateDrafts] = useState<Record<string, string>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const monthKey = useMemo(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
  }, []);

  const kpis = useMemo(() => {
    let unbilledPages = 0;
    let unbilledJobs = 0;
    let unbilledAmount = 0;
    let billedPendingAmount = 0;
    let billedPendingJobs = 0;
    let billedPendingPages = 0;
    let paidThisMonthAmount = 0;
    let paidThisMonthJobs = 0;
    let paidAllTimeAmount = 0;
    let deliveredPages = 0;
    let deliveredJobs = 0;

    for (const j of jobs) {
      const pages = getJobPagesForBilling(j);
      const rate = getJobRatePerPage(j);
      const st = getJobBillingStatus(j);
      const paidAt = getJobPaidAt(j);
      const amount = pages * rate;

      if (j.delivered || st === 'billed' || st === 'paid') {
        deliveredJobs += 1;
        deliveredPages += pages;
      }
      if (st === 'unbilled') {
        unbilledJobs += 1;
        unbilledPages += pages;
        unbilledAmount += amount;
      } else if (st === 'billed') {
        billedPendingJobs += 1;
        billedPendingPages += pages;
        billedPendingAmount += amount;
      } else if (st === 'paid') {
        paidAllTimeAmount += amount;
        if (!paidAt || paidAt.slice(0, 7) === monthKey) {
          paidThisMonthJobs += 1;
          paidThisMonthAmount += amount;
        }
      }
    }
    return {
      unbilledPages,
      unbilledJobs,
      unbilledAmount,
      billedPendingAmount,
      billedPendingJobs,
      billedPendingPages,
      paidThisMonthAmount,
      paidThisMonthJobs,
      paidAllTimeAmount,
      deliveredPages,
      deliveredJobs,
    };
  }, [jobs, monthKey]);

  const sortedJobs = useMemo(() => {
    const list = [...jobs].filter((j) => (filter === 'all' ? true : getJobBillingStatus(j) === filter));
    const order: Record<JobBillingStatus, number> = { unbilled: 0, billed: 1, paid: 2 };
    list.sort((a, b) => {
      const delivDiff = Number(Boolean(b.delivered)) - Number(Boolean(a.delivered));
      if (delivDiff !== 0) return delivDiff;
      const stDiff = order[getJobBillingStatus(a)] - order[getJobBillingStatus(b)];
      if (stDiff !== 0) return stDiff;
      return (a.case || a.title || '').localeCompare(b.case || b.title || '');
    });
    return list;
  }, [jobs, filter]);

  const setBillingStatus = async (job: JobSummary, nextStatus: JobBillingStatus) => {
    setSavingId(job.job_id);
    try {
      const nowIso = new Date().toISOString();
      const existingBilled = getJobBilledAt(job);
      const rateDraft = Number(rateDrafts[job.job_id]);
      const rate = Number.isFinite(rateDraft) && rateDraft > 0 ? rateDraft : getJobRatePerPage(job);
      const patch: Record<string, unknown> = {
        billing_status: nextStatus,
        rate_per_page: rate,
      };
      if (nextStatus === 'unbilled') {
        patch.billed_at = null;
        patch.paid_at = null;
      } else if (nextStatus === 'billed') {
        patch.billed_at = existingBilled ?? nowIso;
        patch.paid_at = null;
      } else if (nextStatus === 'paid') {
        patch.billed_at = existingBilled ?? nowIso;
        patch.paid_at = nowIso;
      }
      await api.updateJob(job.job_id, patch);
      onRefreshJobs();
      onToast(
        nextStatus === 'paid'
          ? `Marked ${job.case || job.title} as Paid`
          : nextStatus === 'billed'
            ? `Marked ${job.case || job.title} as Billed`
            : `Reset ${job.case || job.title} to Unbilled`
      );
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : 'Failed to update billing status');
    } finally {
      setSavingId(null);
    }
  };

  const commitRate = async (job: JobSummary) => {
    const raw = rateDrafts[job.job_id];
    if (raw == null) return;
    const parsed = Number(raw);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setRateDrafts((prev) => {
        const next = { ...prev };
        delete next[job.job_id];
        return next;
      });
      return;
    }
    if (Math.abs(parsed - getJobRatePerPage(job)) < 0.001) return;
    setSavingId(job.job_id);
    try {
      await api.updateJob(job.job_id, { rate_per_page: Number(parsed.toFixed(2)) });
      onRefreshJobs();
      onToast(`Saved $${parsed.toFixed(2)}/pg rate for ${job.case || job.title}`);
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : 'Failed to update page rate');
    } finally {
      setSavingId(null);
    }
  };

  const copySummary = async (job: JobSummary) => {
    const pages = getJobPagesForBilling(job);
    const rateRaw = Number(rateDrafts[job.job_id]);
    const rate = Number.isFinite(rateRaw) && rateRaw > 0 ? rateRaw : getJobRatePerPage(job);
    const summary = formatBillingCopySummary(job, pages, rate);
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(summary);
      }
    } catch {
      // clipboard fallback ignored in headless contexts; toast still surfaces summary
    }
    setCopiedId(job.job_id);
    setTimeout(() => setCopiedId((cur) => (cur === job.job_id ? null : cur)), 1600);
    onToast(`Copied: ${summary}`);
  };

  const money = (n: number) =>
    `$${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

  const kpiCardStyle = (accent?: boolean): React.CSSProperties => ({
    textAlign: 'left',
    background: 'transparent',
    borderTop: accent ? '2px solid var(--color-accent)' : '2px solid transparent',
    padding: '15px 16px',
    display: 'flex',
    flexDirection: 'column',
    gap: 5,
    minWidth: 0,
  });

  const kpiLabelStyle: React.CSSProperties = {
    fontSize: 10.5,
    fontWeight: 700,
    letterSpacing: '0.09em',
    textTransform: 'uppercase',
    color: 'var(--color-muted)',
  };

  const kpiValueStyle = (accent?: boolean): React.CSSProperties => ({
    fontWeight: 700,
    fontSize: 30,
    lineHeight: 1.05,
    fontVariantNumeric: 'tabular-nums',
    color: accent ? 'var(--color-accent-700)' : 'var(--color-text)',
  });

  return (
    <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 18, maxWidth: 1360 }}>
      <div className="ps-kpi-4">
        <div className="ps-kpi-cell" style={kpiCardStyle(kpis.unbilledPages > 0)}>
          <span style={kpiLabelStyle}>Unbilled Pages</span>
          <span style={kpiValueStyle(kpis.unbilledPages > 0)}>{kpis.unbilledPages} pp</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {kpis.unbilledJobs} job{kpis.unbilledJobs === 1 ? '' : 's'} · {money(kpis.unbilledAmount)} est.
          </span>
        </div>
        <div className="ps-kpi-cell" style={kpiCardStyle(kpis.billedPendingAmount > 0)}>
          <span style={kpiLabelStyle}>Billed / Pending</span>
          <span style={kpiValueStyle(kpis.billedPendingAmount > 0)}>{money(kpis.billedPendingAmount)}</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {kpis.billedPendingJobs} billed ({kpis.billedPendingPages} pp awaiting payout)
          </span>
        </div>
        <div className="ps-kpi-cell" style={kpiCardStyle(false)}>
          <span style={kpiLabelStyle}>Paid This Month</span>
          <span style={kpiValueStyle(false)}>{money(kpis.paidThisMonthAmount)}</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {kpis.paidThisMonthJobs} job{kpis.paidThisMonthJobs === 1 ? '' : 's'} settled · {money(kpis.paidAllTimeAmount)} total
          </span>
        </div>
        <div className="ps-kpi-cell" style={kpiCardStyle(false)}>
          <span style={kpiLabelStyle}>Total Pages Delivered</span>
          <span style={kpiValueStyle(false)}>{kpis.deliveredPages} pp</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {kpis.deliveredJobs} of {jobs.length} job{jobs.length === 1 ? '' : 's'} delivered or billed
          </span>
        </div>
      </div>

      <section className="ps-section" style={{ gap: 12 }}>
        <div className="ps-section-head" style={{ flexWrap: 'wrap', gap: 10 }}>
          <div>
            <h4>Internal Payout Ledger</h4>
            <span style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
              Internal tracking only. No client-facing invoices or tool-branded templates are generated—use Copy Summary to paste figures into QuickBooks, Word, or your own billing sheet.
            </span>
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginLeft: 'auto' }}>
            {(['all', 'unbilled', 'billed', 'paid'] as const).map((key) => {
              const active = filter === key;
              const label =
                key === 'all'
                  ? `All (${jobs.length})`
                  : key === 'unbilled'
                    ? 'Unbilled'
                    : key === 'billed'
                      ? 'Billed / Pending'
                      : 'Paid';
              return (
                <button
                  key={key}
                  type="button"
                  className={active ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                  onClick={() => setFilter(key)}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        {sortedJobs.length === 0 ? (
          <div style={{ padding: '18px 4px', fontSize: 13, color: 'var(--color-muted)' }}>
            No jobs match the selected filter.
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr
                  style={{
                    borderBottom: '1px solid var(--color-border-strong)',
                    textAlign: 'left',
                    fontSize: 11,
                    textTransform: 'uppercase',
                    letterSpacing: '0.07em',
                    color: 'var(--color-muted)',
                  }}
                >
                  <th style={{ padding: '8px 8px 8px 4px' }}>Case Style &amp; Cause No.</th>
                  <th style={{ padding: '8px 8px', width: 70 }}>Pages</th>
                  <th style={{ padding: '8px 8px', width: 92 }}>Rate / pg</th>
                  <th style={{ padding: '8px 8px', width: 84 }}>Total</th>
                  <th style={{ padding: '8px 8px', width: 112 }}>Status</th>
                  <th style={{ padding: '8px 4px 8px 8px', textAlign: 'right' }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {sortedJobs.map((j) => {
                  const status = getJobBillingStatus(j);
                  const pages = getJobPagesForBilling(j);
                  const storedRate = getJobRatePerPage(j);
                  const draftStr = rateDrafts[j.job_id];
                  const effectiveRate =
                    draftStr != null && Number.isFinite(Number(draftStr)) && Number(draftStr) > 0
                      ? Number(draftStr)
                      : storedRate;
                  const total = pages * effectiveRate;
                  const billedAt = getJobBilledAt(j);
                  const paidAt = getJobPaidAt(j);
                  const causeStr = (j.cause || '').trim();
                  const caseTitle = (j.case || j.title || j.job_id).trim();
                  const showCauseSub = Boolean(causeStr) && !caseTitle.toLowerCase().includes(causeStr.toLowerCase());
                  const busy = savingId === j.job_id;
                  const copied = copiedId === j.job_id;

                  return (
                    <tr key={j.job_id} style={{ borderBottom: '1px solid var(--color-divider)' }}>
                      <td style={{ padding: '11px 10px 11px 4px', minWidth: 220 }}>
                        <button
                          type="button"
                          onClick={() => onOpenWorkspace(j.job_id, 'checks')}
                          style={{
                            border: 0,
                            background: 'transparent',
                            padding: 0,
                            textAlign: 'left',
                            cursor: 'pointer',
                            color: 'var(--color-text)',
                            fontWeight: 700,
                            fontSize: 13.5,
                          }}
                        >
                          {caseTitle}
                        </button>
                        <div style={{ fontSize: 11.5, color: 'var(--color-muted)', marginTop: 2 }}>
                          {showCauseSub ? `Cause No. ${causeStr} · ` : ''}
                          {j.delivered
                            ? `Delivered${j.delivered.version ? ` v${j.delivered.version}` : ''}`
                            : `Gate ${j.gate?.met ?? 0}/${j.gate?.of ?? 7}`}
                          {j.hearing_date ? ` · ${j.hearing_date}` : ''}
                        </div>
                      </td>
                      <td className="tnum" style={{ padding: '11px 10px', fontWeight: 600 }}>
                        {pages} pp
                      </td>
                      <td style={{ padding: '11px 10px' }}>
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          <span style={{ color: 'var(--color-muted)', fontSize: 12 }}>$</span>
                          <input
                            type="number"
                            min="0.25"
                            step="0.25"
                            className="ps-inline-rate tnum"
                            aria-label={`Rate per page for ${caseTitle}`}
                            value={draftStr ?? storedRate.toFixed(2)}
                            onChange={(e) =>
                              setRateDrafts((prev) => ({ ...prev, [j.job_id]: e.target.value }))
                            }
                            onBlur={() => commitRate(j)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') {
                                (e.currentTarget as HTMLInputElement).blur();
                              }
                            }}
                          />
                        </div>
                      </td>
                      <td className="tnum" style={{ padding: '11px 10px', fontWeight: 700 }}>
                        {money(total)}
                      </td>
                      <td style={{ padding: '11px 10px' }}>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, alignItems: 'flex-start' }}>
                          <StatusLabel
                            tone={status === 'paid' ? 'success' : status === 'billed' ? 'accent' : 'muted'}
                            label={status === 'paid' ? 'PAID' : status === 'billed' ? 'BILLED' : 'UNBILLED'}
                          />
                          {status === 'paid' && paidAt && (
                            <span style={{ fontSize: 11, color: 'var(--color-muted)' }}>
                              Paid {fmtShortDate(paidAt)}
                            </span>
                          )}
                          {status === 'billed' && billedAt && (
                            <span style={{ fontSize: 11, color: 'var(--color-muted)' }}>
                              Billed {fmtShortDate(billedAt)}
                            </span>
                          )}
                        </div>
                      </td>
                      <td style={{ padding: '11px 4px 11px 8px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                        <div style={{ display: 'inline-flex', gap: 6, flexWrap: 'nowrap', justifyContent: 'flex-end', alignItems: 'center' }}>
                          {status === 'unbilled' && (
                            <>
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                disabled={busy}
                                onClick={() => setBillingStatus(j, 'billed')}
                              >
                                Mark as Billed
                              </button>
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={busy}
                                onClick={() => setBillingStatus(j, 'paid')}
                              >
                                Mark as Paid
                              </button>
                            </>
                          )}
                          {status === 'billed' && (
                            <>
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                disabled={busy}
                                onClick={() => setBillingStatus(j, 'paid')}
                              >
                                Mark as Paid
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                disabled={busy}
                                onClick={() => setBillingStatus(j, 'unbilled')}
                                title="Move back to Unbilled"
                              >
                                Unbill
                              </button>
                            </>
                          )}
                          {status === 'paid' && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              disabled={busy}
                              onClick={() => setBillingStatus(j, 'billed')}
                              title="Toggle back to Billed / Pending"
                            >
                              <Check size={13} /> Paid · Toggle
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => copySummary(j)}
                            title="Copy plain-text billing summary to clipboard"
                          >
                            {copied ? <Check size={13} /> : <Copy size={13} />}
                            {copied ? 'Copied' : 'Copy Summary'}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};
