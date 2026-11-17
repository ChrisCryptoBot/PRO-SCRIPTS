import React, { useEffect, useState } from 'react';
import { Check, Plus, Trash2, AlertTriangle, Sparkles } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { IndexResponse, IndexSpec } from '../../api/types';
import { InfoPopover } from '../InfoPopover';

interface IndexBuilderTabProps {
  jobId: string;
  onSaved: () => void;
  onToast: (msg: string) => void;
}

export const IndexBuilderTab: React.FC<IndexBuilderTabProps> = ({
  jobId,
  onSaved,
  onToast,
}) => {
  const [data, setData] = useState<IndexResponse | null>(null);
  const [spec, setSpec] = useState<IndexSpec | null>(null);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = async () => {
    setErr(null);
    try {
      const res = await api.getIndex(jobId);
      setData(res);
      setSpec({
        vol: res.spec?.vol ?? '1',
        date: res.spec?.date ?? '',
        witnesses: Array.isArray(res.spec?.witnesses) ? res.spec.witnesses : [],
        items_before: Array.isArray(res.spec?.items_before) ? res.spec.items_before : [],
        items: Array.isArray(res.spec?.items) ? res.spec.items : [],
        state: Array.isArray(res.spec?.state) ? res.spec.state : [],
        def: Array.isArray(res.spec?.def) ? res.spec.def : [],
      });
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    }
  };

  useEffect(() => {
    load();
  }, [jobId]);

  const save = async () => {
    if (!spec) return;
    setSaving(true);
    setErr(null);
    try {
      await api.saveIndex(jobId, spec);
      await load();
      onToast('Index specification saved.');
      onSaved();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  if (!spec || !data) {
    return (
      <div style={{ padding: 24 }}>
        {err ? <div className="ps-inline-alert">{err}</div> : 'Loading index specification…'}
      </div>
    );
  }

  const problems = data.validation?.problems ?? [];
  const anchors = data.anchors;
  const chronoLines =
    4 +
    spec.items_before.length +
    spec.witnesses.reduce((sum, w) => sum + 3 + (w.last ? 1 : 0), 0) +
    1 +
    spec.items.length +
    2;

  return (
    <div style={{ padding: '20px 24px 36px', height: '100%', overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h4 style={{ margin: 0 }}>Chronological &amp; Exhibit Index (Pages 3 &amp; 4)</h4>
            <InfoPopover
              buttonLabel="What is this page?"
              title="How the Index Pages Work"
              summary="Pages 3 and 4 of a court transcript list every witness, examination page number, and exhibit offered or admitted during the hearing."
              items={[
                {
                  term: 'Auto-Fill from Transcript Button',
                  meaning:
                    'Click "Auto-Fill from Transcript" on the right to automatically pull witnesses, examinations, and exhibits straight from your transcript.',
                },
                {
                  term: 'Witness Examination Columns (DX / CX / RD / RX / VD)',
                  meaning:
                    'The index automatically calculates the page numbers for Direct Examination (DX), Cross-Examination (CX), Redirect (RD), Recross (RX), and Voir Dire (VD).',
                },
                {
                  term: 'Exhibits (Off / Adm)',
                  meaning:
                    'Lists each State or Defense exhibit along with the exact page where it was Offered (Off) and Admitted (Adm).',
                },
              ]}
            />
          </div>
          <span className="tnum" style={{ fontSize: 12.5, color: 'var(--color-neutral-700)' }}>
            Builds Pages 3–4 automatically · Uses {chronoLines} of 25 available lines on Page 3
            {anchors.witnesses.length > 0 ? ` · ${anchors.witnesses.length} witness(es) found` : ''}
            {anchors.marks.length > 0 ? ` · ${anchors.marks.length} bookmark(s) found` : ''}
          </span>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={saving}
            title="Automatically scan the transcript for witnesses, examinations, and exhibits"
            onClick={async () => {
              try {
                const res = await api.suggestIndex(jobId);
                setSpec({
                  vol: res.spec?.vol ?? '1',
                  date: res.spec?.date ?? '',
                  witnesses: res.spec?.witnesses ?? [],
                  items_before: res.spec?.items_before ?? [],
                  items: res.spec?.items ?? [],
                  state: res.spec?.state ?? [],
                  def: res.spec?.def ?? [],
                });
                onToast('Auto-filled index from transcript.');
              } catch (e) {
                setErr(e instanceof ApiError ? e.message : String(e));
              }
            }}
          >
            <Sparkles size={14} /> Auto-Fill from Transcript
          </button>
          <button type="button" className="btn btn-primary" onClick={save} disabled={saving}>
            <Check size={14} /> {saving ? 'Saving…' : 'Save Index Pages'}
          </button>
        </div>
      </div>

      <div
        style={{
          padding: '12px 16px',
          background: 'var(--color-neutral-100)',
          border: '1px solid var(--color-divider)',
          fontSize: 12.5,
          lineHeight: 1.5,
          color: 'var(--color-neutral-800)',
        }}
      >
        <b>In plain English:</b> You don&apos;t need to count page numbers by hand. Click <b>Auto-Fill from Transcript</b> to detect witnesses and exhibits, review their names below, and click <b>Save Index Pages</b>.
      </div>

      {err && <div className="ps-inline-alert">{err}</div>}

      {problems.length > 0 && (
        <div className="ps-inline-alert">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 800 }}>
            <AlertTriangle size={14} /> {problems.length} index check(s) failed
          </div>
          <ul style={{ margin: '6px 0 0 18px', padding: 0 }}>
            {problems.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="ps-split-2" style={{ alignItems: 'start' }}>
        <section className="ps-section">
          <span className="ps-kicker">Header &amp; witnesses</span>
          <div className="ps-split-2" style={{ gap: 12 }}>
            <div className="field">
              <label>Volume</label>
              <input className="input" value={spec.vol} onChange={(e) => setSpec({ ...spec, vol: e.target.value })} />
            </div>
            <div className="field">
              <label>Date heading</label>
              <input className="input" value={spec.date} onChange={(e) => setSpec({ ...spec, date: e.target.value })} />
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 8 }}>
            <span className="ps-kicker">Witnesses</span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() =>
                setSpec({
                  ...spec,
                  witnesses: [...spec.witnesses, { key: anchors.witnesses[0] ?? '', first: '', last: '' }],
                })
              }
            >
              <Plus size={12} /> Add witness
            </button>
          </div>
          {spec.witnesses.length === 0 && (
            <span style={{ fontSize: 12.5, color: 'var(--color-neutral-600)' }}>
              No witnesses indexed yet.
            </span>
          )}
          {spec.witnesses.map((w, idx) => (
            <div key={idx} style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 32px', gap: 6 }}>
              <input
                className="input"
                placeholder="Anchor key"
                value={w.key}
                onChange={(e) => {
                  const next = [...spec.witnesses];
                  next[idx] = { ...w, key: e.target.value };
                  setSpec({ ...spec, witnesses: next });
                }}
              />
              <input
                className="input"
                placeholder="First name"
                value={w.first}
                onChange={(e) => {
                  const next = [...spec.witnesses];
                  next[idx] = { ...w, first: e.target.value };
                  setSpec({ ...spec, witnesses: next });
                }}
              />
              <input
                className="input"
                placeholder="Last name"
                value={w.last ?? ''}
                onChange={(e) => {
                  const next = [...spec.witnesses];
                  next[idx] = { ...w, last: e.target.value };
                  setSpec({ ...spec, witnesses: next });
                }}
              />
              <button
                type="button"
                className="btn btn-secondary btn-icon"
                aria-label="Remove witness"
                onClick={() => setSpec({ ...spec, witnesses: spec.witnesses.filter((_, i) => i !== idx) })}
              >
                <Trash2 size={13} />
              </button>
            </div>
          ))}
        </section>

        <section className="ps-section">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span className="ps-kicker">Opening events (before witnesses)</span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setSpec({ ...spec, items_before: [...spec.items_before, ['', '']] })}
            >
              <Plus size={12} /> Add event
            </button>
          </div>
          {spec.items_before.length === 0 && (
            <span style={{ fontSize: 12.5, color: 'var(--color-neutral-600)' }}>None added.</span>
          )}
          {spec.items_before.map(([label, mark], idx) => (
            <div key={idx} style={{ display: 'grid', gridTemplateColumns: '1fr 140px 32px', gap: 6 }}>
              <input
                className="input"
                placeholder="Event label"
                value={label}
                onChange={(e) => {
                  const next = [...spec.items_before];
                  next[idx] = [e.target.value, mark];
                  setSpec({ ...spec, items_before: next });
                }}
              />
              <input
                className="input"
                placeholder="Bookmark"
                value={mark}
                onChange={(e) => {
                  const next = [...spec.items_before];
                  next[idx] = [label, e.target.value];
                  setSpec({ ...spec, items_before: next });
                }}
              />
              <button
                type="button"
                className="btn btn-secondary btn-icon"
                onClick={() => setSpec({ ...spec, items_before: spec.items_before.filter((_, i) => i !== idx) })}
              >
                <Trash2 size={13} />
              </button>
            </div>
          ))}

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 10 }}>
            <span className="ps-kicker">Closing events (after witnesses)</span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setSpec({ ...spec, items: [...spec.items, ['', '']] })}
            >
              <Plus size={12} /> Add event
            </button>
          </div>
          {spec.items.map(([label, mark], idx) => (
            <div key={idx} style={{ display: 'grid', gridTemplateColumns: '1fr 150px 32px', gap: 6 }}>
              <input
                className="input"
                placeholder="Event label"
                value={label}
                onChange={(e) => {
                  const next = [...spec.items];
                  next[idx] = [e.target.value, mark];
                  setSpec({ ...spec, items: next });
                }}
              />
              <select
                className="input"
                aria-label={`Closing bookmark preset ${idx + 1}`}
                value={['adjourn', 'concluded', 'recessed', 'ruling'].includes(mark) ? mark : '__custom__'}
                onChange={(e) => {
                  const nextVal = e.target.value === '__custom__' ? '' : e.target.value;
                  const next = [...spec.items];
                  next[idx] = [label, nextVal];
                  setSpec({ ...spec, items: next });
                }}
              >
                <option value="adjourn">Adjourned (adjourn)</option>
                <option value="concluded">Concluded (concluded)</option>
                <option value="recessed">Recessed (recessed)</option>
                <option value="ruling">Court Ruling (ruling)</option>
                {!['adjourn', 'concluded', 'recessed', 'ruling'].includes(mark) && (
                  <option value="__custom__">{mark || 'Select landmark…'}</option>
                )}
              </select>
              <button
                type="button"
                className="btn btn-secondary btn-icon"
                onClick={() => setSpec({ ...spec, items: spec.items.filter((_, i) => i !== idx) })}
              >
                <Trash2 size={13} />
              </button>
            </div>
          ))}
        </section>
      </div>

      <div className="ps-split-2">
        {(['state', 'def'] as const).map((side) => (
          <section key={side} className="ps-section">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className="ps-kicker">{side === 'state' ? 'State exhibits' : 'Defense exhibits'}</span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setSpec({ ...spec, [side]: [...spec[side], { desc: '', mark: '' }] })}
              >
                <Plus size={12} /> Add exhibit
              </button>
            </div>
            {spec[side].length === 0 && (
              <span style={{ fontSize: 12.5, color: 'var(--color-neutral-600)' }}>No exhibits listed.</span>
            )}
            {spec[side].map((ex, idx) => (
              <div key={idx} style={{ display: 'grid', gridTemplateColumns: '1fr 130px 32px', gap: 6 }}>
                <input
                  className="input"
                  placeholder="Description (max 32 chars)"
                  maxLength={32}
                  value={ex.desc}
                  onChange={(e) => {
                    const next = [...spec[side]];
                    next[idx] = { ...ex, desc: e.target.value };
                    setSpec({ ...spec, [side]: next });
                  }}
                />
                <input
                  className="input"
                  placeholder="Bookmark or #'s"
                  value={ex.mark ?? (ex.nums ? ex.nums.join(', ') : '')}
                  onChange={(e) => {
                    const next = [...spec[side]];
                    next[idx] = { ...ex, mark: e.target.value };
                    setSpec({ ...spec, [side]: next });
                  }}
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-icon"
                  onClick={() => setSpec({ ...spec, [side]: spec[side].filter((_, i) => i !== idx) })}
                >
                  <Trash2 size={13} />
                </button>
              </div>
            ))}
          </section>
        ))}
      </div>
    </div>
  );
};
