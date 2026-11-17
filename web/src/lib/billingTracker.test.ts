import { describe, expect, it } from 'vitest';
import type { JobSummary } from '../api/types';
import {
  formatBillingCopySummary,
  getJobBillingStatus,
  getJobRatePerPage,
} from './billingTracker';

function makeJob(overrides: Partial<JobSummary> = {}): JobSummary {
  return {
    job_id: 'stone_1',
    case: 'State v. Avery Stone, Cause No. 99017-B',
    cause: '99017-B',
    audio: null,
    body_minutes: [0, 2],
    record: { start: 0.2, end: 1.85 },
    record_confirmed: true,
    stages: [],
    open_items: {
      inaudible: 0,
      gaps: 0,
      speakers: 0,
      names: 0,
      record: 0,
      checks_blocking: 0,
      checks_advisory: 0,
    },
    pages: { total: 8, first_body: 5, last_body: 6 },
    alignment: 'current',
    details: { billing_status: 'unbilled', rate_per_page: 2.0 },
    ...overrides,
  };
}

describe('billingTracker', () => {
  it('reads billing status and rate safely with defaults', () => {
    const j = makeJob({ details: { billing_status: 'billed', rate_per_page: 3.25 } });
    expect(getJobBillingStatus(j)).toBe('billed');
    expect(getJobRatePerPage(j)).toBe(3.25);

    const empty = makeJob({ details: {} });
    expect(getJobBillingStatus(empty)).toBe('unbilled');
    expect(getJobRatePerPage(empty)).toBe(2.0);
  });

  it('formats plain-text copy summary without duplicating Cause No.', () => {
    const j = makeJob();
    expect(formatBillingCopySummary(j, 8, 2.0)).toBe(
      'State v. Avery Stone, Cause No. 99017-B · 8 pp × $2.00 = $16.00'
    );

    const noCauseInTitle = makeJob({ case: 'Rivera Hearing', cause: '99023-C' });
    expect(formatBillingCopySummary(noCauseInTitle, 12, 3.5)).toBe(
      'Rivera Hearing · Cause No. 99023-C · 12 pp × $3.50 = $42.00'
    );
  });
});
