import { useCallback, useEffect, useRef, useState } from 'react';
import {
  DRAFT_DELAY_MS,
  clearDraft,
  draftStatus,
  draftStatusText,
  loadDraft,
  saveDraft,
  type DraftStatus,
} from './editDrafts';

/**
 * Keep an editor box's unsaved text safe (M-4).  `key` names the thing edited (null = nothing open), `base` is
 * the text as it is in the transcript right now, `text` is what is in the box.  Call `clear()` after a
 * successful save.  Nothing here writes to the transcript.
 */
export function useEditDraft(
  jobId: string | null | undefined,
  key: string | null,
  base: string,
  text: string,
  setText: (t: string) => void
) {
  const [status, setStatus] = useState<DraftStatus>('saved');
  const [restoredAt, setRestoredAt] = useState<number | null>(null);
  const [stale, setStale] = useState<string | null>(null);
  const dirtyRef = useRef(false);
  const setTextRef = useRef(setText);
  setTextRef.current = setText;

  // The thing being edited changed (or the page just opened): offer back what was typed and never saved.
  useEffect(() => {
    dirtyRef.current = false;
    setRestoredAt(null);
    setStale(null);
    setStatus('saved');
    if (!jobId || !key) return;
    const d = loadDraft(jobId, key, base);
    if (!d) return;
    if (d.stale) {
      setStale(d.text);
    } else {
      setTextRef.current(d.text);
      setRestoredAt(d.at);
    }
  }, [jobId, key, base]);

  // While typing: keep a draft on this PC every couple of seconds.
  useEffect(() => {
    if (!jobId || !key) return;
    if (text === base) {
      if (dirtyRef.current) {
        clearDraft(jobId, key);
        dirtyRef.current = false;
      }
      setStatus('saved');
      return;
    }
    dirtyRef.current = true;
    setStatus(draftStatus(true, true, false));
    const t = setTimeout(() => {
      const ok = saveDraft(jobId, key, base, text);
      setStatus(draftStatus(true, false, ok));
    }, DRAFT_DELAY_MS);
    return () => clearTimeout(t);
  }, [jobId, key, base, text]);

  // Closing the page while a write is pending, or when no draft could be kept, would lose the typing.
  useEffect(() => {
    if (status !== 'saving' && status !== 'unsaved_no_storage') return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [status]);

  const clear = useCallback(() => {
    if (jobId && key) clearDraft(jobId, key);
    dirtyRef.current = false;
    setRestoredAt(null);
    setStale(null);
    setStatus('saved');
  }, [jobId, key]);

  const restoreStale = useCallback(() => {
    if (stale !== null) {
      setTextRef.current(stale);
      setStale(null);
    }
  }, [stale]);

  return { status, restoredAt, stale, clear, restoreStale };
}

/** One quiet line under an editor box: Saved / Saving draft / Not saved, plus any restore notice. */
export function DraftIndicator(props: {
  draft: ReturnType<typeof useEditDraft>;
}) {
  const { status, restoredAt, stale, restoreStale } = props.draft;
  const bad = status === 'unsaved_no_storage';
  return (
    <div data-testid="draft-indicator" style={{ fontSize: 11.5, lineHeight: 1.4 }}>
      <span style={{ color: bad ? 'var(--status-red-fg)' : status === 'saved' ? 'var(--color-muted)' : 'var(--color-neutral-700)' }}>
        {draftStatusText(status)}
      </span>
      {restoredAt !== null && status !== 'saved' && (
        <span style={{ color: 'var(--color-muted)' }}>
          {' '}
          Restored your unsaved text from {new Date(restoredAt).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.
        </span>
      )}
      {stale !== null && (
        <span style={{ color: 'var(--color-neutral-700)' }}>
          {' '}
          You had unsaved text here before this line changed.{' '}
          <button type="button" className="btn btn-sm" onClick={restoreStale}>
            Restore it
          </button>
        </span>
      )}
    </div>
  );
}
