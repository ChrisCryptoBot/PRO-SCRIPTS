/**
 * Keeps what a reviewer is typing safe until it is saved to the transcript (M-4).
 *
 * Saved edits already go to the engine through the audit-logged edit endpoint, and the engine writes them
 * atomically.  The only work that can be lost is text typed in an editor box but not saved yet (closed tab,
 * crash, moving to another line).  That text is kept here, on this PC, per job and per line, and offered
 * back next time.  Nothing here ever writes to the transcript: a person still presses Save, so every change
 * enters the audit log and change history through the one existing write path.
 */

export const DRAFT_DELAY_MS = 2000;
export const DRAFT_MAX_AGE_MS = 14 * 24 * 60 * 60 * 1000;
const PREFIX = 'ps-draft:';

export interface DraftStore {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface StoredDraft {
  base: string;
  text: string;
  at: number;
}

export interface LoadedDraft {
  text: string;
  at: number;
  /** The line or item changed since this text was typed, so it is offered, not applied. */
  stale: boolean;
}

function defaultStore(): DraftStore | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null;
  }
}

export function draftKey(jobId: string, key: string): string {
  return `${PREFIX}${jobId}:${key}`;
}

/** True when the draft reached storage.  False means it did not: the person must be told. */
export function saveDraft(
  jobId: string,
  key: string,
  base: string,
  text: string,
  now: number = Date.now(),
  store: DraftStore | null = defaultStore()
): boolean {
  if (!store) return false;
  try {
    const d: StoredDraft = { base, text, at: now };
    store.setItem(draftKey(jobId, key), JSON.stringify(d));
    return true;
  } catch {
    return false;
  }
}

export function loadDraft(
  jobId: string,
  key: string,
  base: string,
  now: number = Date.now(),
  store: DraftStore | null = defaultStore()
): LoadedDraft | null {
  if (!store) return null;
  try {
    const raw = store.getItem(draftKey(jobId, key));
    if (!raw) return null;
    const d = JSON.parse(raw) as Partial<StoredDraft>;
    if (typeof d.text !== 'string' || typeof d.base !== 'string' || typeof d.at !== 'number') {
      store.removeItem(draftKey(jobId, key));
      return null;
    }
    if (now - d.at > DRAFT_MAX_AGE_MS || d.text === base) {
      store.removeItem(draftKey(jobId, key));
      return null;
    }
    return { text: d.text, at: d.at, stale: d.base !== base };
  } catch {
    return null;
  }
}

export function clearDraft(jobId: string, key: string, store: DraftStore | null = defaultStore()): void {
  try {
    store?.removeItem(draftKey(jobId, key));
  } catch {
    /* nothing to do: the draft was a convenience */
  }
}

export type DraftStatus = 'saved' | 'saving' | 'unsaved' | 'unsaved_no_storage';

/** What the indicator says.  `dirty` = the box differs from the transcript; `stored` = the draft reached storage. */
export function draftStatus(dirty: boolean, pendingWrite: boolean, stored: boolean): DraftStatus {
  if (!dirty) return 'saved';
  if (pendingWrite) return 'saving';
  return stored ? 'unsaved' : 'unsaved_no_storage';
}

export function draftStatusText(status: DraftStatus): string {
  switch (status) {
    case 'saved':
      return 'Saved';
    case 'saving':
      return 'Saving draft…';
    case 'unsaved':
      return 'Not saved to the transcript yet. Your typing is kept on this PC if this page closes.';
    case 'unsaved_no_storage':
      return 'Not saved. This browser could not keep a draft, so save now.';
  }
}
