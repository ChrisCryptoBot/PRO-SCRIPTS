import { describe, expect, it } from 'vitest';
import {
  DRAFT_MAX_AGE_MS,
  clearDraft,
  draftStatus,
  draftStatusText,
  loadDraft,
  saveDraft,
  type DraftStore,
} from './editDrafts';

function memoryStore(): DraftStore & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (k) => (data.has(k) ? (data.get(k) as string) : null),
    setItem: (k, v) => void data.set(k, v),
    removeItem: (k) => void data.delete(k),
  };
}

describe('editDrafts', () => {
  it('keeps unsaved typing and offers it back after a reload (same line, same text underneath)', () => {
    const st = memoryStore();
    expect(saveDraft('job1', 'line:p1.txt:4', 'MR. GRANT: Thank you.', 'MR. GRANT: Thank you, Your Honor.', 1000, st)).toBe(true);
    const d = loadDraft('job1', 'line:p1.txt:4', 'MR. GRANT: Thank you.', 2000, st);
    expect(d).toEqual({ text: 'MR. GRANT: Thank you, Your Honor.', at: 1000, stale: false });
  });

  it('keeps drafts per job and per line, so moving to another line loses nothing', () => {
    const st = memoryStore();
    saveDraft('job1', 'line:a', 'one', 'one edited', 1, st);
    saveDraft('job1', 'line:b', 'two', 'two edited', 1, st);
    saveDraft('job2', 'line:a', 'one', 'other job', 1, st);
    expect(loadDraft('job1', 'line:a', 'one', 2, st)?.text).toBe('one edited');
    expect(loadDraft('job1', 'line:b', 'two', 2, st)?.text).toBe('two edited');
    expect(loadDraft('job2', 'line:a', 'one', 2, st)?.text).toBe('other job');
  });

  it('marks a draft stale (offered, not applied) when the line changed underneath it', () => {
    const st = memoryStore();
    saveDraft('job1', 'line:a', 'old text', 'my typing', 1, st);
    const d = loadDraft('job1', 'line:a', 'new text from someone else', 2, st);
    expect(d?.stale).toBe(true);
    expect(d?.text).toBe('my typing');
  });

  it('forgets a draft that equals the transcript, an expired draft, and a corrupt one', () => {
    const st = memoryStore();
    saveDraft('j', 'k', 'same', 'same', 1, st);
    expect(loadDraft('j', 'k', 'same', 2, st)).toBeNull();
    expect(st.data.size).toBe(0);

    saveDraft('j', 'k', 'a', 'b', 1, st);
    expect(loadDraft('j', 'k', 'a', 1 + DRAFT_MAX_AGE_MS + 1, st)).toBeNull();
    expect(st.data.size).toBe(0);

    st.setItem('ps-draft:j:k', '{not json');
    expect(loadDraft('j', 'k', 'a', 5, st)).toBeNull();
  });

  it('clearDraft removes only that draft', () => {
    const st = memoryStore();
    saveDraft('j', 'x', 'a', 'b', 1, st);
    saveDraft('j', 'y', 'a', 'c', 1, st);
    clearDraft('j', 'x', st);
    expect(loadDraft('j', 'x', 'a', 2, st)).toBeNull();
    expect(loadDraft('j', 'y', 'a', 2, st)?.text).toBe('c');
  });

  it('says so when storage is full or blocked, instead of pretending the text is safe', () => {
    const broken: DraftStore = {
      getItem: () => null,
      setItem: () => {
        throw new Error('QuotaExceededError');
      },
      removeItem: () => {},
    };
    expect(saveDraft('j', 'k', 'a', 'b', 1, broken)).toBe(false);
    expect(saveDraft('j', 'k', 'a', 'b', 1, null)).toBe(false);
    expect(draftStatus(true, false, false)).toBe('unsaved_no_storage');
    expect(draftStatusText('unsaved_no_storage')).toMatch(/^Not saved\./);
  });

  it('status: Saved / Saving / Not saved', () => {
    expect(draftStatus(false, false, false)).toBe('saved');
    expect(draftStatus(true, true, false)).toBe('saving');
    expect(draftStatus(true, false, true)).toBe('unsaved');
    expect(draftStatusText('saved')).toBe('Saved');
    expect(draftStatusText('saving')).toMatch(/Saving/);
    expect(draftStatusText('unsaved')).toMatch(/Not saved to the transcript yet/);
  });
});
