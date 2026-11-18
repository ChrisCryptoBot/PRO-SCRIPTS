import React, { useCallback, useEffect, useState } from 'react';
import { ArrowDown, ArrowUp, Pin, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { ExpectedNamesResponse } from '../../api/types';
import {
  computeCut,
  moveRow,
  orderRows,
  sentFlags,
  toSaveItems,
  TOKEN_LIMIT_DEFAULT,
  type NameRow,
} from '../../lib/namesPrompt';

/**
 * The names the speech recognizer is told to expect (E-2).  Built automatically from the job, its papers, the case
 * glossary and the court directory; ranked; cut at the recognizer's limit.  The reporter can add, remove, reorder,
 * pin, respell and add spoken variants, and what they save always wins over automation.
 */
export const ExpectedNamesPanel: React.FC<{
  jobId: string;
  onToast: (msg: string) => void;
  onChanged?: () => void;
}> = ({ jobId, onToast, onChanged }) => {
  const [data, setData] = useState<ExpectedNamesResponse | null>(null);
  const [rows, setRows] = useState<NameRow[]>([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [newName, setNewName] = useState('');

  const adopt = useCallback((d: ExpectedNamesResponse) => {
    setData(d);
    setRows(
      d.entries.map((e) => ({
        key: e.id,
        id: e.id,
        name: e.name,
        variants: e.variants.join(', '),
        pinned: e.pinned,
        reason: e.reason,
        role: e.role,
      }))
    );
    setDirty(false);
  }, []);

  useEffect(() => {
    let live = true;
    setErr(null);
    api
      .getExpectedNames(jobId)
      .then((d) => live && adopt(d))
      .catch((e) => live && setErr(e instanceof ApiError ? e.message : String(e)));
    return () => {
      live = false;
    };
  }, [jobId, adopt]);

  const edit = (next: NameRow[]) => {
    setRows(next);
    setDirty(true);
  };
  const patchRow = (key: string | undefined, patch: Partial<NameRow>) =>
    edit(rows.map((r) => (r.key === key ? { ...r, ...patch } : r)));

  const run = async (fn: () => Promise<ExpectedNamesResponse>, done: string) => {
    setBusy(true);
    setErr(null);
    try {
      adopt(await fn());
      onToast(done);
      onChanged?.();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (err && !data) {
    return (
      <div role="alert" style={{ color: 'var(--status-red-fg)', fontSize: 13 }}>
        {err}
      </div>
    );
  }
  if (!data) return <div style={{ fontSize: 13, color: 'var(--color-muted)' }}>Loading the expected names…</div>;

  const limit = data.prompt.limit ?? TOKEN_LIMIT_DEFAULT;
  const base = data.prompt.base_tokens ?? 6;
  const shown = orderRows(rows);
  const flags = sentFlags(shown, base, limit);
  const cut = computeCut(shown, base, limit);
  const firstOut = flags.indexOf(false);
  const addRow = (name: string) => {
    const n = name.trim();
    if (!n) return;
    edit([...rows, { key: `new-${Date.now()}-${rows.length}`, name: n, variants: '', pinned: false, reason: 'added by you' }]);
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }} data-testid="expected-names-panel">
      <p style={{ margin: 0, fontSize: 12.5, color: 'var(--color-muted)', lineHeight: 1.5 }}>
        These names are given to the speech recognizer before it listens, so it spells them right. It only reads about the
        last {limit} word-pieces of what it is given, so the list is ranked and cut. <b>Your changes always win</b> over the
        automatic ones, and pinned names are never cut.
      </p>

      <div
        data-testid="names-status"
        style={{
          fontSize: 12.5,
          padding: '6px 10px',
          borderRadius: 6,
          background: 'var(--color-surface)',
          border: '1px solid var(--color-divider)',
        }}
      >
        {data.confirmed
          ? `Reviewed and saved${data.confirmed_by ? ` by ${data.confirmed_by}` : ''}.`
          : 'Built automatically. Nobody has reviewed it yet: look it over, fix anything, and press Save list.'}
        {data.transcribed_with_a_prompt && data.changed_since_transcription && (
          <div role="status" style={{ marginTop: 4, color: 'var(--color-accent-700)', fontWeight: 600 }}>
            This list changed after the recording was transcribed. Re-run Transcribe so the recognizer uses it.
          </div>
        )}
        {data.audio_check && data.audio_check.occurrences > 0 && (
          <div data-testid="names-audio-check" style={{ marginTop: 4 }}>
            Checked at the audio: {data.audio_check.verified} of {data.audio_check.occurrences} heard as written
            {data.audio_check.proposed ? ` · ${data.audio_check.proposed} spelling fix${data.audio_check.proposed === 1 ? '' : 'es'} to review` : ''}
            {data.audio_check.doubted ? ` · ${data.audio_check.doubted} heard differently, to listen to` : ''}
            {data.audio_check.unconfirmed ? ` · ${data.audio_check.unconfirmed} unclear (not flagged)` : ''}.
          </div>
        )}
        {data.warning && (
          <div role="alert" style={{ marginTop: 4, color: 'var(--status-red-fg)' }}>
            {data.warning}
          </div>
        )}
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }} data-testid="names-list">
        {shown.length === 0 && (
          <div style={{ fontSize: 13, color: 'var(--color-muted)', padding: '8px 0' }}>
            No names yet. Add the judge, the parties, the attorneys and any witness you know of.
          </div>
        )}
        {shown.map((r, i) => (
          <React.Fragment key={r.key ?? i}>
            {i === firstOut && firstOut > -1 && (
              <div
                data-testid="cut-line"
                role="separator"
                style={{
                  margin: '6px 0',
                  borderTop: '2px dashed var(--color-accent-700)',
                  paddingTop: 4,
                  fontSize: 11.5,
                  fontWeight: 700,
                  color: 'var(--color-accent-700)',
                }}
              >
                CUT LINE: names below are NOT sent to the recognizer (the {limit}-token budget is used up)
              </div>
            )}
            <div
              data-testid="name-row"
              data-sent={flags[i] ? 'yes' : 'no'}
              style={{
                display: 'grid',
                gridTemplateColumns: '28px minmax(150px, 1.2fr) minmax(130px, 1fr) auto',
                gap: 6,
                alignItems: 'center',
                opacity: flags[i] ? 1 : 0.55,
              }}
            >
              <span className="tnum" style={{ fontSize: 11.5, color: 'var(--color-muted)', textAlign: 'right' }}>
                {i + 1}
              </span>
              <input
                className="input"
                aria-label={`Name ${i + 1}`}
                value={r.name}
                onChange={(e) => patchRow(r.key, { name: e.target.value })}
              />
              <input
                className="input"
                aria-label={`Spoken variants for ${r.name || `name ${i + 1}`}`}
                placeholder="how it may sound or be mis-spelled"
                value={r.variants}
                onChange={(e) => patchRow(r.key, { variants: e.target.value })}
              />
              <span style={{ display: 'inline-flex', gap: 2 }}>
                <button
                  type="button"
                  className={`btn btn-sm btn-icon ${r.pinned ? 'btn-primary' : 'btn-ghost'}`}
                  aria-pressed={r.pinned}
                  title={r.pinned ? 'Pinned: never cut. Click to unpin.' : 'Pin: never cut by the line'}
                  onClick={() => patchRow(r.key, { pinned: !r.pinned })}
                >
                  <Pin size={13} />
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-icon btn-ghost"
                  aria-label={`Move ${r.name} up`}
                  disabled={i === 0 || shown[i - 1].pinned !== r.pinned}
                  onClick={() => edit(moveRow(rows, i, -1))}
                >
                  <ArrowUp size={13} />
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-icon btn-ghost"
                  aria-label={`Move ${r.name} down`}
                  disabled={i === shown.length - 1 || shown[i + 1].pinned !== r.pinned}
                  onClick={() => edit(moveRow(rows, i, 1))}
                >
                  <ArrowDown size={13} />
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-icon btn-ghost"
                  aria-label={`Remove ${r.name}`}
                  title="Remove this name"
                  onClick={() => edit(rows.filter((x) => x.key !== r.key))}
                >
                  <Trash2 size={13} />
                </button>
              </span>
              {r.reason && (
                <span
                  data-testid="name-reason"
                  style={{ gridColumn: '2 / span 3', fontSize: 11, color: 'var(--color-muted)', marginTop: -2 }}
                >
                  {r.reason}
                </span>
              )}
            </div>
          </React.Fragment>
        ))}
      </div>

      <div style={{ display: 'flex', gap: 6 }}>
        <input
          className="input"
          style={{ flex: 1 }}
          aria-label="Add a name"
          placeholder="Add a name (as it should be spelled)"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              addRow(newName);
              setNewName('');
            }
          }}
        />
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => {
            addRow(newName);
            setNewName('');
          }}
        >
          <Plus size={13} /> Add
        </button>
      </div>

      {data.suggestions.length > 0 && (
        <div data-testid="name-suggestions" style={{ fontSize: 12.5 }}>
          <b>The first pass wrote these two ways.</b> Pick the right spelling to add it (nothing is added for you):
          {data.suggestions.map((g) => (
            <div key={g.spellings.join('|')} style={{ marginTop: 4, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {g.spellings.map((sp, k) => (
                <button key={sp} type="button" className="btn btn-sm btn-secondary" onClick={() => addRow(sp)}>
                  Add {sp} ({g.counts[k]}×)
                </button>
              ))}
            </div>
          ))}
        </div>
      )}

      <div>
        <div className="ps-kicker" style={{ marginBottom: 4 }}>
          The exact prompt the recognizer is given{dirty ? ' (as last saved; it changes when you save)' : ''}
        </div>
        <pre
          data-testid="prompt-text"
          style={{
            margin: 0,
            whiteSpace: 'pre-wrap',
            fontSize: 12,
            padding: '6px 8px',
            background: 'var(--color-surface)',
            border: '1px solid var(--color-divider)',
            borderRadius: 6,
          }}
        >
          {data.prompt.sent || '(empty: no names, or the prompt is switched off)'}
        </pre>
        <div style={{ fontSize: 11, color: 'var(--color-muted)', marginTop: 2 }}>
          {dirty ? `With your edits: about ${cut.tokens} of ${limit}.` : `About ${data.prompt.tokens ?? 0} of ${limit}.`}{' '}
          Counted with a cautious estimate, so a name just above the line may still fit.
        </div>
      </div>

      {err && (
        <div role="alert" style={{ color: 'var(--status-red-fg)', fontSize: 12.5 }}>
          {err}
        </div>
      )}

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <button
          type="button"
          className="btn btn-primary btn-sm"
          disabled={busy || (!dirty && data.confirmed)}
          onClick={() => run(() => api.saveExpectedNames(jobId, toSaveItems(rows)), 'Expected names saved. The recognizer uses them the next time Transcribe runs.')}
        >
          {busy ? 'Saving…' : data.confirmed && !dirty ? 'Saved' : 'Save list'}
        </button>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy || dirty}
          title={dirty ? 'Save your edits first' : 'Look again at the job, its papers, the case glossary and the court directory. Only adds names.'}
          onClick={() => run(() => api.refreshExpectedNames(jobId, false), 'Looked again: new names are added at the end.')}
        >
          <RefreshCw size={13} /> Look for new names
        </button>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy || dirty}
          title={dirty ? 'Save your edits first' : 'Forget the order you set and rank automatically again. Pins and removals stay.'}
          onClick={() => run(() => api.refreshExpectedNames(jobId, true), 'Ranked again automatically.')}
        >
          Rank automatically again
        </button>
      </div>
    </div>
  );
};
