import React, { useEffect, useState } from 'react';
import { Check, AlertTriangle } from 'lucide-react';
import { api, ApiError, LS_PROFILE_KEY } from '../../api/client';
import type {
  FormatJurisdictionId,
  FrontMatterFields,
  FrontMatterPreviewResponse,
  ProceedingTypeId,
  ReporterProfile,
} from '../../api/types';
import {
  FORMAT_JURISDICTIONS,
  PROCEEDING_TYPES,
  getFormatJurisdictionMeta,
  getProceedingTypeMeta,
} from '../../lib/proceedingRules';
import { InfoPopover } from '../InfoPopover';

const EMPTY_PROFILE: ReporterProfile = {
  full_name: '',
  short_name: '',
  csr: '',
  expires: '',
  title: 'Official Court Reporter',
};

const EMPTY_FIELDS: FrontMatterFields = {
  jurisdiction: 'texas_ufm',
  proceeding_type: 'court_hearing',
  margin_timestamps: false,
  witness_name: '',
  claim_no: '',
  policy_no: '',
  date_of_loss: '',
  docket_no: '',
  incident_no: '',
  source_device: '',
  cause: '',
  volume: '1',
  court_number: '',
  county: '',
  city: '',
  zip: '',
  defendant: '',
  hearing_title: '',
  hearing_date: '',
  judge: '',
  state: {
    attorneys: [{ name: '', sbot: '' }],
    title: '',
    office: '',
    address: '',
    city_state_zip: '',
    phone: '',
  },
  defense: {
    name: '',
    sbot: '',
    address: '',
    suite: '',
    city_state_zip: '',
    phone: '',
  },
  also_present: [],
  cert: {
    date: '',
    amount: '',
    paid_by: '',
  },
};

function normalizeFields(raw: Partial<FrontMatterFields> | null | undefined): FrontMatterFields {
  const f = raw ?? {};
  const st = f.state ?? ({} as FrontMatterFields['state']);
  let attorneys: Array<{ name: string; sbot?: string }>;
  if (Array.isArray(st.attorneys)) {
    attorneys = st.attorneys.length ? st.attorneys : [{ name: '', sbot: '' }];
  } else if (typeof st.attorneys === 'string' && st.attorneys.trim()) {
    attorneys = st.attorneys
      .split(/[;\n]+/)
      .map((s) => ({ name: s.trim(), sbot: '' }))
      .filter((x) => x.name);
  } else {
    attorneys = [{ name: '', sbot: '' }];
  }
  const also = Array.isArray(f.also_present)
    ? f.also_present
    : typeof f.also_present === 'string' && f.also_present.trim()
      ? f.also_present.split(/\n+/)
      : [];
  return {
    ...EMPTY_FIELDS,
    ...f,
    state: { ...EMPTY_FIELDS.state, ...st, attorneys },
    defense: { ...EMPTY_FIELDS.defense, ...(f.defense ?? {}) },
    also_present: also,
    cert: { ...EMPTY_FIELDS.cert, ...(f.cert ?? {}) },
  };
}

function loadSavedProfile(): ReporterProfile | null {
  try {
    const raw = localStorage.getItem(LS_PROFILE_KEY);
    return raw ? (JSON.parse(raw) as ReporterProfile) : null;
  } catch {
    return null;
  }
}

interface FrontMatterTabProps {
  jobId: string;
  onSaved: () => void;
  onToast: (msg: string) => void;
}

export const FrontMatterTab: React.FC<FrontMatterTabProps> = ({
  jobId,
  onSaved,
  onToast,
}) => {
  const [fields, setFields] = useState<FrontMatterFields | null>(null);
  const [profile, setProfile] = useState<ReporterProfile>(EMPTY_PROFILE);
  const [useProfile, setUseProfile] = useState(false);
  const [preview, setPreview] = useState<FrontMatterPreviewResponse | null>(null);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setErr(null);
    api
      .getFrontMatter(jobId)
      .then((res) => {
        if (!active) return;
        setFields(normalizeFields(res.fields));
        if (res.profile) {
          setProfile({ ...EMPTY_PROFILE, ...res.profile });
          setUseProfile(Boolean(res.profile.full_name || res.profile.csr));
        } else {
          const saved = loadSavedProfile();
          if (saved) setProfile({ ...EMPTY_PROFILE, ...saved });
        }
      })
      .catch((e) => {
        if (active) setErr(e instanceof ApiError ? e.message : String(e));
      });
    return () => {
      active = false;
    };
  }, [jobId]);

  useEffect(() => {
    if (!fields) return;
    let active = true;
    const t = window.setTimeout(() => {
      api
        .previewFrontMatter(fields, useProfile ? profile : undefined)
        .then((res) => {
          if (active) setPreview(res);
        })
        .catch(() => {});
    }, 180);
    return () => {
      active = false;
      window.clearTimeout(t);
    };
  }, [fields, profile, useProfile]);

  const save = async () => {
    if (!fields) return;
    setSaving(true);
    setErr(null);
    try {
      const res = await api.saveFrontMatter(jobId, fields, useProfile ? profile : undefined);
      setPreview(res);
      if (useProfile) {
        try {
          localStorage.setItem(LS_PROFILE_KEY, JSON.stringify(profile));
        } catch {
          // ignore
        }
      }
      onToast('Front matter saved.');
      onSaved();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  if (!fields) {
    return (
      <div style={{ padding: 24 }}>
        {err ? <div className="ps-inline-alert">{err}</div> : 'Loading caption and certificate…'}
      </div>
    );
  }

  const upd = <K extends keyof FrontMatterFields>(k: K, v: FrontMatterFields[K]) =>
    setFields((prev) => (prev ? { ...prev, [k]: v } : prev));

  const syncRulesToJob = async (
    patch: Partial<{
      jurisdiction: FormatJurisdictionId;
      proceeding_type: ProceedingTypeId;
      margin_timestamps: boolean;
    }>
  ) => {
    setFields((prev) => (prev ? { ...prev, ...patch } : prev));
    try {
      await api.updateJob(jobId, patch);
      onSaved();
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : String(e));
    }
  };

  const activeJurisdiction = fields.jurisdiction ?? 'texas_ufm';
  const activeProceeding = fields.proceeding_type ?? 'court_hearing';
  const jurMeta = getFormatJurisdictionMeta(activeJurisdiction);
  const procMeta = getProceedingTypeMeta(activeProceeding);
  const problems = preview?.problems ?? [];

  const normalizeEntries = (
    src: Record<string, string> | string[] | undefined
  ): Array<{ lineNo: number; text: string }> => {
    if (!src) return [];
    if (Array.isArray(src)) {
      return src.map((text, idx) => ({ lineNo: idx + 1, text: String(text ?? '') }));
    }
    return Object.entries(src)
      .map(([k, v]) => ({ lineNo: Number(k), text: String(v ?? '') }))
      .sort((a, b) => a.lineNo - b.lineNo);
  };

  const frontEntries = normalizeEntries(preview?.front);
  const page1 = frontEntries.filter((x) => x.lineNo >= 1 && x.lineNo <= 24);
  const page2 = frontEntries.filter((x) => x.lineNo >= 25);
  const certEntries = normalizeEntries(preview?.cert);
  const useDynamicPages = Boolean(
    preview?.front_pages &&
      preview.front_pages.length > 0 &&
      (activeJurisdiction !== 'texas_ufm' || activeProceeding !== 'court_hearing')
  );

  const renderSheet = (label: string, folio: string, entries: Array<{ lineNo: number; text: string }>) => (
    <div className={`ufm-sheet-frame is-jur-${activeJurisdiction}`} style={{ margin: '0 0 18px' }}>
      <div className="ufm-sheet-inner">
        <div className="ufm-folio">
          <span className="ufm-folio-kind">{label}</span>
          <span className="ufm-folio-num">{folio}</span>
        </div>
        <div className="ufm-host">
          <div className="ufm" style={{ '--ufm-gutters': '90px' } as React.CSSProperties}>
            {entries.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--color-neutral-600)', padding: '8px 0' }}>
                No caption lines entered yet.
              </div>
            ) : (
              entries.map(({ lineNo, text }) => {
                const over = text.length > jurMeta.width;
                return (
                  <div
                    key={lineNo}
                    className="ufm-line"
                    style={{
                      gridTemplateColumns: `2.4em ${jurMeta.width}ch`,
                      background: over ? 'var(--color-accent-100)' : undefined,
                    }}
                  >
                    <span className="ln">{lineNo}</span>
                    <span className="tx" style={{ color: over ? 'var(--color-accent-800)' : undefined }}>
                      {text}
                    </span>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div style={{ padding: '20px 24px 36px', height: '100%', overflow: 'auto' }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'baseline',
          justifyContent: 'space-between',
          gap: 12,
          marginBottom: 18,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h4 style={{ margin: 0 }}>Cover Page, Appearances &amp; Reporter Certificate</h4>
            <InfoPopover
              buttonLabel="What is this page?"
              title="How Cover & Attorney Information Works"
              summary="Type the case details and lawyer contact information once on the left, and VeriKat Pro automatically formats Page 1 (Cover Page), Page 2 (Appearances), and the Reporter's Certificate at the back of the transcript."
              items={[
                {
                  term: 'SBOT (State Bar of Texas Number)',
                  meaning:
                    'The 8-digit bar card number for each attorney. If you do not have it yet, you can leave it blank and fill it in later.',
                },
                {
                  term: 'CSR (Certified Shorthand Reporter #)',
                  meaning:
                    'Your optional court reporter certification number and expiration date for the signature block at the end of the volume.',
                },
                {
                  term: '55-Character Line Limit',
                  meaning:
                    'Court transcript boxes allow up to 55 characters per line. The live preview on the right highlights any line in red if an address or title is too long.',
                },
              ]}
            />
          </div>
          <span style={{ fontSize: 12.5, color: 'var(--color-neutral-700)' }}>
            Fill in the blanks below and watch Page 1, Page 2, and the Certificate update live on the right.
          </span>
        </div>
        <button
          type="button"
          className="btn btn-ink"
          onClick={save}
          disabled={saving || problems.length > 0}
        >
          <Check size={14} /> {saving ? 'Saving…' : 'Save Cover & Certificate'}
        </button>
      </div>

      <div
        style={{
          padding: '12px 16px',
          marginBottom: 16,
          background: 'var(--color-neutral-100)',
          border: '1px solid var(--color-divider)',
          fontSize: 12.5,
          lineHeight: 1.5,
          color: 'var(--color-neutral-800)',
        }}
      >
        <b>In plain English:</b> Everything you type here automatically replaces the <code>[BRACKETED]</code> placeholders on the cover page, lawyer appearances page, and final certificate page.
      </div>

      {err && <div className="ps-inline-alert" style={{ marginBottom: 14 }}>{err}</div>}

      {problems.length > 0 && (
        <div className="ps-inline-alert" style={{ marginBottom: 16 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 800 }}>
            <AlertTriangle size={14} /> {problems.length} line width issue(s) to shorten before saving
          </div>
          <ul style={{ margin: '6px 0 0 18px', padding: 0 }}>
            {problems.map((p, i) => (
              <li key={i}>{typeof p === 'string' ? p : `${p.field ? `${p.field}: ` : ''}${p.message}`}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="ps-split-2" style={{ alignItems: 'start' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 22 }}>
          <section className="ps-section">
            <span className="ps-kicker">Jurisdiction and Proceeding Rules</span>
            <div className="ps-split-2" style={{ gap: 12 }}>
              <div className="field">
                <label htmlFor="fm-jurisdiction">Jurisdiction</label>
                <select
                  id="fm-jurisdiction"
                  className="input"
                  value={activeJurisdiction}
                  onChange={(e) =>
                    syncRulesToJob({ jurisdiction: e.target.value as FormatJurisdictionId })
                  }
                >
                  {FORMAT_JURISDICTIONS.map((j) => (
                    <option key={j.id} value={j.id}>
                      {j.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="fm-proceeding-type">Proceeding Type</label>
                <select
                  id="fm-proceeding-type"
                  className="input"
                  value={activeProceeding}
                  onChange={(e) =>
                    syncRulesToJob({ proceeding_type: e.target.value as ProceedingTypeId })
                  }
                >
                  {PROCEEDING_TYPES.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div style={{ fontSize: 12, color: 'var(--color-muted)', marginTop: 2 }}>
              {jurMeta.summary} · {procMeta.summary}
            </div>
            {activeJurisdiction !== 'texas_ufm' && (
              <label className="checkbox" style={{ fontSize: 12.5, marginTop: 4 }}>
                <input
                  type="checkbox"
                  checked={Boolean(fields.margin_timestamps)}
                  onChange={(e) => syncRulesToJob({ margin_timestamps: e.target.checked })}
                />
                <span className="box" />
                <span>Include optional margin timestamps on synced lines</span>
              </label>
            )}
          </section>

          <section className="ps-section">
            <span className="ps-kicker">Caption and Identifier</span>
            {(activeProceeding === 'oral_deposition' || activeProceeding === 'euo') && (
              <div className="field">
                <label>Witness name</label>
                <input
                  className="input"
                  value={fields.witness_name ?? ''}
                  onChange={(e) => upd('witness_name', e.target.value)}
                  placeholder="Full name of deponent / witness"
                />
              </div>
            )}
            {activeProceeding === 'euo' && (
              <div className="ps-split-2" style={{ gap: 12 }}>
                <div className="field">
                  <label>Claim No.</label>
                  <input className="input" value={fields.claim_no ?? ''} onChange={(e) => upd('claim_no', e.target.value)} />
                </div>
                <div className="field">
                  <label>Policy No.</label>
                  <input className="input" value={fields.policy_no ?? ''} onChange={(e) => upd('policy_no', e.target.value)} />
                </div>
                <div className="field">
                  <label>Date of Loss</label>
                  <input className="input" value={fields.date_of_loss ?? ''} onChange={(e) => upd('date_of_loss', e.target.value)} />
                </div>
              </div>
            )}
            {activeProceeding === 'arbitration_admin' && (
              <div className="field">
                <label>Docket / Agency No.</label>
                <input className="input" value={fields.docket_no ?? ''} onChange={(e) => upd('docket_no', e.target.value)} />
              </div>
            )}
            {activeProceeding === 'recorded_media' && (
              <div className="ps-split-2" style={{ gap: 12 }}>
                <div className="field">
                  <label>File / Incident No.</label>
                  <input className="input" value={fields.incident_no ?? ''} onChange={(e) => upd('incident_no', e.target.value)} />
                </div>
                <div className="field">
                  <label>Source Device</label>
                  <input className="input" value={fields.source_device ?? ''} onChange={(e) => upd('source_device', e.target.value)} placeholder="e.g. BWC Unit 42 / 911 Dispatch" />
                </div>
              </div>
            )}
            <div className="ps-split-2" style={{ gap: 12 }}>
              <div className="field">
                <label>
                  {activeProceeding === 'euo'
                    ? 'Claim / Reference No.'
                    : activeProceeding === 'arbitration_admin'
                      ? 'Docket No.'
                      : activeProceeding === 'recorded_media'
                        ? 'File / Case No.'
                        : 'Cause number'}
                </label>
                <input className="input" value={fields.cause} onChange={(e) => upd('cause', e.target.value)} />
              </div>
              <div className="field">
                <label>Volume</label>
                <input className="input" value={fields.volume} onChange={(e) => upd('volume', e.target.value)} />
              </div>
              {procMeta.hasCourt && (
                <>
                  <div className="field">
                    <label>Court number</label>
                    <input className="input" value={fields.court_number} onChange={(e) => upd('court_number', e.target.value)} />
                  </div>
                  <div className="field">
                    <label>County</label>
                    <input className="input" value={fields.county} onChange={(e) => upd('county', e.target.value)} />
                  </div>
                </>
              )}
              <div className="field">
                <label>City</label>
                <input className="input" value={fields.city} onChange={(e) => upd('city', e.target.value)} />
              </div>
              <div className="field">
                <label>ZIP</label>
                <input className="input" value={fields.zip} onChange={(e) => upd('zip', e.target.value)} />
              </div>
            </div>
            <div className="field">
              <label>Defendant</label>
              <input className="input" value={fields.defendant} onChange={(e) => upd('defendant', e.target.value)} />
            </div>
            <div className="ps-split-2" style={{ gap: 12 }}>
              <div className="field">
                <label>Hearing title</label>
                <input className="input" value={fields.hearing_title} onChange={(e) => upd('hearing_title', e.target.value)} />
              </div>
              <div className="field">
                <label>Hearing date (YYYY-MM-DD)</label>
                <input className="input" value={fields.hearing_date} onChange={(e) => upd('hearing_date', e.target.value)} />
              </div>
            </div>
            <div className="field">
              <label>Presiding judge</label>
              <input className="input" value={fields.judge} onChange={(e) => upd('judge', e.target.value)} />
            </div>
          </section>

          <section className="ps-section">
            <span className="ps-kicker">Appearances — State / Prosecution</span>
            {(Array.isArray(fields.state.attorneys) ? fields.state.attorneys : []).map((att, idx) => (
              <div key={idx} className="ps-split-2" style={{ gap: 12 }}>
                <div className="field">
                  <label>Attorney {idx + 1}</label>
                  <input
                    className="input"
                    value={att.name}
                    onChange={(e) => {
                      const next = [...(fields.state.attorneys as Array<{ name: string; sbot?: string }>)];
                      next[idx] = { ...att, name: e.target.value };
                      upd('state', { ...fields.state, attorneys: next });
                    }}
                  />
                </div>
                <div className="field">
                  <label>Bar number (SBOT)</label>
                  <input
                    className="input"
                    value={att.sbot ?? ''}
                    onChange={(e) => {
                      const next = [...(fields.state.attorneys as Array<{ name: string; sbot?: string }>)];
                      next[idx] = { ...att, sbot: e.target.value };
                      upd('state', { ...fields.state, attorneys: next });
                    }}
                  />
                </div>
              </div>
            ))}
            {Array.isArray(fields.state.attorneys) && fields.state.attorneys.length < 2 && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                style={{ alignSelf: 'flex-start' }}
                onClick={() =>
                  upd('state', {
                    ...fields.state,
                    attorneys: [...(fields.state.attorneys as Array<{ name: string; sbot?: string }>), { name: '', sbot: '' }],
                  })
                }
              >
                + Add co-counsel
              </button>
            )}
            <div className="ps-split-2" style={{ gap: 12 }}>
              <div className="field">
                <label>Title</label>
                <input className="input" value={fields.state.title} onChange={(e) => upd('state', { ...fields.state, title: e.target.value })} />
              </div>
              <div className="field">
                <label>Office</label>
                <input className="input" value={fields.state.office} onChange={(e) => upd('state', { ...fields.state, office: e.target.value })} />
              </div>
              <div className="field">
                <label>Street address</label>
                <input className="input" value={fields.state.address} onChange={(e) => upd('state', { ...fields.state, address: e.target.value })} />
              </div>
              <div className="field">
                <label>City, State ZIP</label>
                <input className="input" value={fields.state.city_state_zip} onChange={(e) => upd('state', { ...fields.state, city_state_zip: e.target.value })} />
              </div>
            </div>
            <div className="field">
              <label>Telephone</label>
              <input className="input" value={fields.state.phone} onChange={(e) => upd('state', { ...fields.state, phone: e.target.value })} />
            </div>
          </section>

          <section className="ps-section">
            <span className="ps-kicker">Appearances — Defense</span>
            <div className="ps-split-2" style={{ gap: 12 }}>
              <div className="field">
                <label>Attorney name</label>
                <input className="input" value={fields.defense.name} onChange={(e) => upd('defense', { ...fields.defense, name: e.target.value })} />
              </div>
              <div className="field">
                <label>Bar number (SBOT)</label>
                <input className="input" value={fields.defense.sbot} onChange={(e) => upd('defense', { ...fields.defense, sbot: e.target.value })} />
              </div>
              <div className="field">
                <label>Street address</label>
                <input className="input" value={fields.defense.address} onChange={(e) => upd('defense', { ...fields.defense, address: e.target.value })} />
              </div>
              <div className="field">
                <label>Suite</label>
                <input className="input" value={fields.defense.suite} onChange={(e) => upd('defense', { ...fields.defense, suite: e.target.value })} />
              </div>
              <div className="field">
                <label>City, State ZIP</label>
                <input className="input" value={fields.defense.city_state_zip} onChange={(e) => upd('defense', { ...fields.defense, city_state_zip: e.target.value })} />
              </div>
              <div className="field">
                <label>Telephone</label>
                <input className="input" value={fields.defense.phone} onChange={(e) => upd('defense', { ...fields.defense, phone: e.target.value })} />
              </div>
            </div>
            <div className="field">
              <label>Also present (one per line, up to 7)</label>
              <textarea
                className="input"
                rows={2}
                value={Array.isArray(fields.also_present) ? fields.also_present.join('\n') : fields.also_present}
                onChange={(e) => upd('also_present', e.target.value.split('\n'))}
              />
            </div>
          </section>

          <section className="ps-section">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className="ps-kicker">Optional signature block</span>
              <label className="checkbox" style={{ fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={useProfile}
                  onChange={(e) => setUseProfile(e.target.checked)}
                />
                <span className="box" />
                <span>Include optional custom signature</span>
              </label>
            </div>
            <div className="ps-split-2" style={{ gap: 12 }}>
              <div className="field">
                <label>Certificate date (YYYY-MM-DD)</label>
                <input
                  className="input"
                  value={fields.cert.date}
                  onChange={(e) => upd('cert', { ...fields.cert, date: e.target.value })}
                />
              </div>
              <div className="field">
                <label>Fee amount ($)</label>
                <input
                  className="input"
                  type="number"
                  step="0.01"
                  value={fields.cert.amount}
                  onChange={(e) =>
                    upd('cert', {
                      ...fields.cert,
                      amount: e.target.value === '' ? '' : Number(e.target.value),
                    })
                  }
                />
              </div>
            </div>
            <div className="field">
              <label>Paid by</label>
              <input
                className="input"
                value={fields.cert.paid_by}
                onChange={(e) => upd('cert', { ...fields.cert, paid_by: e.target.value })}
              />
            </div>

            {useProfile && (
              <div className="ps-split-2" style={{ gap: 12, marginTop: 4 }}>
                <div className="field">
                  <label>Reporter full name</label>
                  <input className="input" value={profile.full_name} onChange={(e) => setProfile((p) => ({ ...p, full_name: e.target.value }))} />
                </div>
                <div className="field">
                  <label>Short signature name</label>
                  <input className="input" value={profile.short_name} onChange={(e) => setProfile((p) => ({ ...p, short_name: e.target.value }))} />
                </div>
                <div className="field">
                  <label>CSR certification #</label>
                  <input className="input" value={profile.csr} onChange={(e) => setProfile((p) => ({ ...p, csr: e.target.value }))} />
                </div>
                <div className="field">
                  <label>Expiration date</label>
                  <input className="input" value={profile.expires} onChange={(e) => setProfile((p) => ({ ...p, expires: e.target.value }))} />
                </div>
                <div className="field">
                  <label>Official title</label>
                  <input className="input" value={profile.title} onChange={(e) => setProfile((p) => ({ ...p, title: e.target.value }))} />
                </div>
              </div>
            )}
          </section>
        </div>

        <div>
          {useDynamicPages ? (
            <>
              {(preview?.front_pages ?? []).map((pg, idx) => (
                <React.Fragment key={`fp-${idx}`}>
                  {renderSheet(
                    pg.label,
                    `Page ${pg.page ?? idx + 1}`,
                    pg.lines.map((text, i) => ({ lineNo: i + 1, text }))
                  )}
                </React.Fragment>
              ))}
              {(preview?.ending_pages ?? []).map((pg, idx) => (
                <React.Fragment key={`ep-${idx}`}>
                  {renderSheet(
                    pg.label,
                    `End ${idx + 1}`,
                    pg.lines.map((text, i) => ({ lineNo: i + 1, text }))
                  )}
                </React.Fragment>
              ))}
            </>
          ) : (
            <>
              {renderSheet('Cover caption', 'Page 1', page1)}
              {renderSheet('Appearances', 'Page 2', page2)}
              {renderSheet('Reporter certificate', 'Cert', certEntries)}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
