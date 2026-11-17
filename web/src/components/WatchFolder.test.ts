import { describe, expect, it } from 'vitest';
import { ago, folderLabel } from './WatchFolder';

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
