import type { JobSummary } from '../api/types';

export type JobBillingStatus = 'unbilled' | 'billed' | 'paid';

export function getJobBillingStatus(j: JobSummary): JobBillingStatus {
  const raw = (j.details as Record<string, unknown> | undefined)?.billing_status;
  if (raw === 'billed' || raw === 'paid') return raw;
  return 'unbilled';
}

export function getJobRatePerPage(j: JobSummary): number {
  const raw = (j.details as Record<string, unknown> | undefined)?.rate_per_page;
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : 2.0;
}

export function getJobBilledAt(j: JobSummary): string | null {
  const raw = (j.details as Record<string, unknown> | undefined)?.billed_at;
  return typeof raw === 'string' && raw ? raw : null;
}

export function getJobPaidAt(j: JobSummary): string | null {
  const raw = (j.details as Record<string, unknown> | undefined)?.paid_at;
  return typeof raw === 'string' && raw ? raw : null;
}

export function getJobPagesForBilling(j: JobSummary): number {
  return j.pages?.total ?? 0;
}

export function formatBillingCopySummary(
  j: JobSummary,
  pages = getJobPagesForBilling(j),
  rate = getJobRatePerPage(j)
): string {
  const cleanCase = (j.case || j.title || j.job_id).trim();
  const cause = (j.cause || '').trim();
  const hasCause = Boolean(cause) && !cleanCase.toLowerCase().includes(cause.toLowerCase());
  const prefix = hasCause ? `${cleanCase} · Cause No. ${cause}` : cleanCase;
  const total = (pages * rate).toFixed(2);
  return `${prefix} · ${pages} pp × $${rate.toFixed(2)} = $${total}`;
}

export function buildBillingPatch(
  j: JobSummary,
  nextStatus: JobBillingStatus,
  rateOverride?: number
): Record<string, unknown> {
  const nowIso = new Date().toISOString();
  const existingBilled = getJobBilledAt(j);
  const rate =
    rateOverride != null && Number.isFinite(rateOverride) && rateOverride > 0
      ? Number(rateOverride.toFixed(2))
      : getJobRatePerPage(j);
  if (nextStatus === 'unbilled') {
    return { billing_status: 'unbilled', rate_per_page: rate, billed_at: null, paid_at: null };
  }
  if (nextStatus === 'billed') {
    return {
      billing_status: 'billed',
      rate_per_page: rate,
      billed_at: existingBilled ?? nowIso,
      paid_at: null,
    };
  }
  return {
    billing_status: 'paid',
    rate_per_page: rate,
    billed_at: existingBilled ?? nowIso,
    paid_at: nowIso,
  };
}
