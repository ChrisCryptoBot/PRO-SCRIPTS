import React, { useCallback, useEffect, useState } from 'react';
import { FolderOpen, RefreshCw } from 'lucide-react';
import { api, ApiError } from '../api/client';
import type { InboxEvent, InboxStatus } from '../api/types';

/** How long ago, in plain words, for the little "last checked" line. */
export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return 'not yet';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return 'not yet';
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 5) return 'just now';
  if (s < 90) return `${s} seconds ago`;
  const m = Math.round(s / 60);
  if (m < 90) return `${m} minutes ago`;
  return `${Math.round(m / 60)} hours ago`;
}

export function folderLabel(path: string): string {
  const parts = path.split(/[\\/]+/).filter(Boolean);
  return parts[parts.length - 1] || path;
}

/** Polls the engine for the watch folder's state (every 10 s while the page is open). */
export function useInbox(intervalMs = 10000) {
  const [status, setStatus] = useState<InboxStatus | null>(null);
  const reload = useCallback(async () => {
    try {
      setStatus(await api.getInbox());
    } catch {
      setStatus(null);
    }
  }, []);
  useEffect(() => {
    void reload();
    const t = setInterval(() => void reload(), intervalMs);
    return () => clearInterval(t);
  }, [reload, intervalMs]);
  return { status, reload, setStatus };
}

const STATUS_WORD: Record<InboxEvent['status'], string> = {
  imported: 'Job made',
  ignored: 'Skipped',
  failed: 'Problem',
  duplicate: 'Already had it',
  held: 'Needs you',
};

/** Inbox events a person must act on (shown on the Jobs screen): failures, and files held because they look like
 *  numbered parts of one hearing (M-7).  Newest first, at most three. */
export function needsAttention(recent: InboxEvent[]): InboxEvent[] {
  return recent.filter((e) => e.status === 'failed' || e.status === 'held').slice(0, 3);
}

/** The small line on the Jobs screen: is the watch folder on, when it last looked, and anything that went wrong. */
export const InboxIndicator: React.FC<{ onOpenSettings?: () => void }> = ({ onOpenSettings }) => {
  const { status } = useInbox();
  if (!status || !status.enabled) return null;
  const problems = needsAttention(status.recent);
  return (
    <div
      data-testid="inbox-indicator"
      role="status"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 4,
        fontSize: 12.5,
        padding: '6px 10px',
        border: '1px solid var(--color-divider)',
        borderRadius: 6,
        background: 'var(--color-surface)',
      }}
    >
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <FolderOpen size={14} />
        {status.watching ? (
          <span>
            <b>Watching the inbox</b> ({folderLabel(status.folder)}) · last checked {ago(status.last_scan_at)}
            {status.waiting > 0 ? ` · ${status.waiting} file${status.waiting === 1 ? '' : 's'} still copying` : ''}
            {status.scanning ? ' · checking now' : ''}
          </span>
        ) : (
          <span style={{ color: 'var(--status-red-fg)' }}>
            <b>The watch folder is on but not watching:</b> {status.error ?? 'the folder could not be found.'}
          </span>
        )}
        {onOpenSettings && (
          <button type="button" className="btn btn-ghost btn-sm" style={{ marginLeft: 'auto' }} onClick={onOpenSettings}>
            Settings
          </button>
        )}
      </div>
      {problems.map((e) => (
        <div key={e.at + e.file} role="alert" data-testid="inbox-problem" style={{ color: 'var(--status-red-fg)' }}>
          {e.message}
        </div>
      ))}
    </div>
  );
};

/** Settings card: choose the folder, turn it on, see what it has done. */
export const WatchFolderSettings: React.FC<{ onToast: (m: string) => void }> = ({ onToast }) => {
  const { status, setStatus } = useInbox(5000);
  const [folder, setFolder] = useState('');
  const [enabled, setEnabled] = useState(false);
  const [move, setMove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    if (status && !loaded) {
      setFolder(status.folder);
      setEnabled(status.enabled);
      setMove(status.move_processed);
      setLoaded(true);
    }
  }, [status, loaded]);

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const st = await api.saveInbox(folder.trim(), enabled, move);
      setStatus(st);
      onToast(st.enabled ? 'Watch folder saved and on.' : 'Watch folder saved (off).');
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const scanNow = async () => {
    setBusy(true);
    try {
      setStatus(await api.scanInboxNow());
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ps-card-section" data-testid="watch-folder-settings">
      <div className="ps-section-head">
        <div className="ps-kicker">Watch folder (inbox)</div>
      </div>
      <p style={{ margin: 0, fontSize: 13, color: 'var(--color-muted)', lineHeight: 1.5 }}>
        Drop a recording into this folder and a job is made and transcribed for you. Case details are read from the file
        name where they are there; the rest is left blank for you. A recording is only picked up once it has finished
        copying, the same recording never makes two jobs, and the folder itself is never changed unless you turn that on
        below. It is <b>off</b> until you turn it on.
      </p>
      <div className="field">
        <label htmlFor="watch-folder-path">Folder to watch</label>
        <input
          id="watch-folder-path"
          className="input"
          placeholder="e.g. C:\Reporting\Inbox"
          value={folder}
          onChange={(e) => setFolder(e.target.value)}
        />
      </div>
      <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 13 }}>
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        Watch this folder and make a job for each new recording
      </label>
      <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 13 }}>
        <input type="checkbox" checked={move} onChange={(e) => setMove(e.target.checked)} />
        After a job is made, move the recording into a <code>_processed</code> folder inside the inbox
      </label>
      {err && (
        <div role="alert" style={{ color: 'var(--status-red-fg)', fontSize: 12.5 }}>
          {err}
        </div>
      )}
      {status?.enabled && !status.watching && (
        <div role="alert" style={{ color: 'var(--status-red-fg)', fontSize: 12.5 }}>
          {status.error ?? 'The folder could not be found on this PC.'}
        </div>
      )}
      <div style={{ display: 'flex', gap: 8 }}>
        <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={save}>
          {busy ? 'Saving…' : 'Save watch folder'}
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={busy || !status?.watching}
          onClick={scanNow}
          title="Look in the folder now instead of waiting"
        >
          <RefreshCw size={13} /> Check now
        </button>
      </div>
      {status && status.recent.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 12 }} data-testid="inbox-recent">
          <div className="ps-kicker">What it has done</div>
          {status.recent.slice(0, 8).map((e) => (
            <div key={e.at + e.file + e.status} style={{ color: e.status === 'failed' ? 'var(--status-red-fg)' : undefined }}>
              <b>{STATUS_WORD[e.status]}:</b> {e.message}
            </div>
          ))}
        </div>
      )}
    </section>
  );
};
