import React, { useEffect, useState } from 'react';
import { api, ApiError } from '../../api/client';

/** Speakers every Texas hearing can use without setup (the builder's built-in labels). */
export const BUILTIN_SPEAKERS: { code: string; label: string }[] = [
  { code: 'C', label: 'THE COURT' },
  { code: 'W', label: 'THE WITNESS' },
  { code: 'D', label: 'THE DEFENDANT' },
  { code: 'K', label: 'THE CLERK' },
  { code: 'BF', label: 'THE BAILIFF' },
  { code: 'R', label: 'THE REPORTER' },
  { code: 'Q', label: 'Q. (question)' },
  { code: 'A', label: 'A. (answer)' },
  { code: 'U', label: 'UNIDENTIFIED SPEAKER' },
];
const RESERVED = new Set(['C', 'W', 'D', 'K', 'BF', 'R', 'Q', 'A', 'U', 'V', 'P', 'X', 'B', 'N', 'S', 'SW', 'WIT', 'EO', 'EA', 'DEO', 'DEA', 'MARK']);

/** A short, unused code from the printed name: "MS. REYES" -> "RE", then "RE2"... */
export function codeFor(printed: string, taken: Set<string>): string {
  const words = printed.replace(/[^A-Za-z ]/g, ' ').trim().split(/\s+/).filter(Boolean);
  const last = (words[words.length - 1] || 'SPK').toUpperCase();
  for (const c of [last.slice(0, 2), last.slice(0, 3), last.slice(0, 1) + (words[0]?.[0] ?? 'X').toUpperCase()]) {
    if (c && !taken.has(c) && !RESERVED.has(c)) return c;
  }
  let n = 2;
  while (taken.has(`${last.slice(0, 2)}${n}`)) n++;
  return `${last.slice(0, 2)}${n}`;
}

export function useRoster(jobId: string, reloadKey: number) {
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [names, setNames] = useState<Record<string, string>>({});
  useEffect(() => {
    let live = true;
    api
      .getSpeakerRoster(jobId)
      .then((r) => {
        if (!live) return;
        setLabels(r.labels || {});
        setNames(r.names || {});
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [jobId, reloadKey]);
  const options = [
    ...Object.entries(labels).map(([code, label]) => ({ code, label: label.replace(/:\s*$/, '') })),
    ...BUILTIN_SPEAKERS,
  ];
  const addSpeaker = async (printedRaw: string): Promise<string> => {
    const printed = printedRaw.trim().toUpperCase().replace(/:\s*$/, '');
    const existing = Object.entries(labels).find(([, l]) => l.replace(/:\s*$/, '') === printed);
    if (existing) return existing[0];
    const code = codeFor(printed, new Set(Object.keys(labels)));
    const nextLabels = { ...labels, [code]: `${printed}:` };
    const nextNames = { ...names, [code]: printed.replace(/^(MR|MS|MRS|DR)\.?\s+/, '') };
    const r = await api.updateSpeakerRoster(jobId, nextLabels, nextNames);
    setLabels(r.labels || nextLabels);
    setNames(r.names || nextNames);
    return code;
  };
  return { options, addSpeaker, labels };
}

interface PickerProps {
  value: string;
  options: { code: string; label: string }[];
  onPick: (code: string) => void;
  onAdd: (printed: string) => Promise<string>;
  disabled?: boolean;
}

/** Choose who said a turn by name; "+ Add speaker" creates the label (e.g. MS. REYES) for this job. */
export const SpeakerPicker: React.FC<PickerProps> = ({ value, options, onPick, onAdd, disabled }) => {
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState('');
  const [err, setErr] = useState<string | null>(null);

  if (adding) {
    return (
      <form
        style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}
        onSubmit={async (e) => {
          e.preventDefault();
          if (!draft.trim()) return;
          try {
            setErr(null);
            const code = await onAdd(draft);
            setAdding(false);
            setDraft('');
            onPick(code);
          } catch (er) {
            setErr(er instanceof ApiError ? er.message : String(er));
          }
        }}
      >
        <input
          className="input"
          autoFocus
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="As printed, e.g. MS. REYES"
          aria-label="New speaker label as printed"
          style={{ flex: 1, minWidth: 160 }}
        />
        <button type="submit" className="btn btn-primary" disabled={!draft.trim()}>
          Add &amp; use
        </button>
        <button type="button" className="btn btn-secondary" onClick={() => setAdding(false)}>
          Cancel
        </button>
        {err && <span style={{ fontSize: 12, color: 'var(--color-accent-800)', width: '100%' }}>{err}</span>}
      </form>
    );
  }
  return (
    <select
      className="input"
      value={value}
      disabled={disabled}
      aria-label="Speaker"
      onChange={(e) => {
        if (e.target.value === '__add') setAdding(true);
        else onPick(e.target.value);
      }}
    >
      {!options.some((o) => o.code === value) && <option value={value}>{value}</option>}
      {options.map((o) => (
        <option key={o.code} value={o.code}>
          {o.label}
        </option>
      ))}
      <option value="__add">+ Add speaker…</option>
    </select>
  );
};
