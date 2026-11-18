import { describe, expect, it } from 'vitest';
import type { JobSummary } from '../api/types';
import { jobsNeedingAction } from './ChainAlerts';

const job = (id: string, state?: string): JobSummary =>
  ({ job_id: id, case: id, ...(state ? { chain: { state, message: `${id} message` } } : {}) }) as unknown as JobSummary;

describe('jobsNeedingAction', () => {
  it('lists stopped chains first, then ones waiting on something, then record confirmations; nothing else', () => {
    const out = jobsNeedingAction([
      job('a', 'review'),
      job('b', 'waiting_record'),
      job('c', 'running'),
      job('d', 'halted'),
      job('e'),
      job('f', 'attention'),
      job('g', 'off'),
    ]);
    expect(out.map((j) => j.job_id)).toEqual(['d', 'f', 'b']);
  });

  it('is empty when every chain is fine', () => {
    expect(jobsNeedingAction([job('a', 'running'), job('b', 'review')])).toEqual([]);
  });
});
