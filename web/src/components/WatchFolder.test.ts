import { describe, expect, it } from 'vitest';
import { ago, folderLabel, needsAttention } from './WatchFolder';

describe('watch folder helpers', () => {
  const now = Date.parse('2026-11-17T12:00:00Z');
  it('says how long ago in plain words', () => {
    expect(ago(null, now)).toBe('not yet');
    expect(ago('nonsense', now)).toBe('not yet');
    expect(ago('2026-11-17T11:59:58Z', now)).toBe('just now');
    expect(ago('2026-11-17T11:59:30Z', now)).toBe('30 seconds ago');
    expect(ago('2026-11-17T11:55:00Z', now)).toBe('5 minutes ago');
    expect(ago('2026-11-17T09:00:00Z', now)).toBe('3 hours ago');
  });
  it('shows just the last folder name, not the whole path', () => {
    expect(folderLabel('C:\\Reporting\\Inbox')).toBe('Inbox');
    expect(folderLabel('/home/x/inbox/')).toBe('inbox');
    expect(folderLabel('')).toBe('');
  });
});

describe('needsAttention', () => {
  const ev = (status: string, file: string) =>
    ({ at: '2026-01-05T09:00:00', status, file, message: file, job_id: null }) as never;
  it('lists failures and held parts of one hearing, not routine events', () => {
    const got = needsAttention([
      ev('imported', 'a.wav'),
      ev('held', 'Stone_part2.wav'),
      ev('duplicate', 'b.wav'),
      ev('failed', 'c.wav'),
      ev('ignored', 'notes.txt'),
    ]);
    expect(got.map((e) => e.file)).toEqual(['Stone_part2.wav', 'c.wav']);
  });
  it('shows at most three', () => {
    expect(needsAttention([1, 2, 3, 4].map((n) => ev('held', `p${n}.wav`)))).toHaveLength(3);
  });
});
