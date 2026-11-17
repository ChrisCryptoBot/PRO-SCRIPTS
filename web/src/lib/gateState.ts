import type { GateResponse, GateRow, GateState } from '../api/types';
import type { StatusTone } from '../components/StatusLabel';

export interface GateVisual {
  state: GateState;
  badgeText: string;
  shortLabel: string;
  tone: StatusTone;
  pillClass: string;
  fgColor: string;
  bgColor: string;
  borderColor: string;
  blocksDelivery: boolean;
}

const GATE_VISUALS: Record<GateState, GateVisual> = {
  passed: {
    state: 'passed',
    badgeText: 'PASSED',
    shortLabel: 'PASSED',
    tone: 'success',
    pillClass: 'ps-pill-success',
    fgColor: 'var(--status-green-fg)',
    bgColor: 'var(--status-green-bg)',
    borderColor: 'var(--status-green-border)',
    blocksDelivery: false,
  },
  flagged: {
    state: 'flagged',
    badgeText: 'FLAGGED',
    shortLabel: 'FLAGGED',
    tone: 'yellow',
    pillClass: 'ps-pill-yellow',
    fgColor: 'var(--status-yellow-fg)',
    bgColor: 'var(--status-yellow-bg)',
    borderColor: 'var(--status-yellow-border)',
    blocksDelivery: true,
  },
  stale: {
    state: 'stale',
    badgeText: 'STALE',
    shortLabel: 'STALE',
    tone: 'warning',
    pillClass: 'ps-pill-warning',
    fgColor: 'var(--status-amber-fg)',
    bgColor: 'var(--status-amber-bg)',
    borderColor: 'var(--status-amber-border)',
    blocksDelivery: true,
  },
  failed: {
    state: 'failed',
    badgeText: 'FAILED / NOT RUN',
    shortLabel: 'FAILED',
    tone: 'danger',
    pillClass: 'ps-pill-danger',
    fgColor: 'var(--status-red-fg)',
    bgColor: 'var(--status-red-bg)',
    borderColor: 'var(--status-red-border)',
    blocksDelivery: true,
  },
};

export function resolveGateRowState(row: GateRow): GateState {
  if (
    row.state === 'passed' ||
    row.state === 'flagged' ||
    row.state === 'failed' ||
    row.state === 'stale'
  ) {
    return row.state;
  }
  return row.ok ? 'passed' : 'failed';
}

export function getGateVisual(row: GateRow): GateVisual {
  const base = GATE_VISUALS[resolveGateRowState(row)];
  if (row.overridden) {
    return {
      ...base,
      badgeText: 'OVERRIDDEN',
      shortLabel: 'OVERRIDDEN',
      tone: 'neutral',
      pillClass: 'ps-pill-neutral',
      fgColor: 'var(--color-neutral-700)',
      bgColor: 'var(--color-neutral-200)',
      borderColor: 'var(--color-neutral-400)',
      blocksDelivery: false,
    };
  }
  return base;
}

export function summarizeGate(gate: GateResponse | null | undefined): {
  ready: boolean;
  tone: StatusTone;
  label: string;
  counts: { passed: number; flagged: number; failed: number; stale: number; overridden: number };
} {
  if (!gate) {
    return {
      ready: false,
      tone: 'neutral',
      label: 'Checking…',
      counts: { passed: 0, flagged: 0, failed: 0, stale: 0, overridden: 0 },
    };
  }
  const counts = { passed: 0, flagged: 0, failed: 0, stale: 0, overridden: 0 };
  for (const r of gate.rows) {
    if (r.overridden) {
      counts.overridden += 1;
    }
    counts[resolveGateRowState(r)] += 1;
  }
  const allClear = gate.rows.every((r) => r.clear ?? (r.state === 'passed' || r.ok));
  const ready = Boolean(gate.ready) && allClear && gate.rows.length > 0;
  if (ready) {
    // All rows are clear. Break down: some may be overridden, the rest genuinely passed.
    const passedCount = counts.passed;
    const overriddenCount = counts.overridden;
    const parts: string[] = [];
    if (passedCount > 0) parts.push(`${passedCount} passed`);
    if (overriddenCount > 0) parts.push(`${overriddenCount} overridden`);
    return { ready: true, tone: 'success', label: parts.join(' · '), counts };
  }
  // An overridden row keeps its real state in `counts`, but it is no longer open: count open rows separately.
  const open = { failed: 0, stale: 0, flagged: 0 };
  for (const r of gate.rows) {
    const s = resolveGateRowState(r);
    if (!r.overridden && s !== 'passed') open[s] += 1;
  }
  const tone: StatusTone = open.failed > 0 ? 'danger' : open.stale > 0 ? 'warning' : 'yellow';
  const parts: string[] = [];
  if (open.failed > 0) parts.push(`${open.failed} failed/not run`);
  if (open.stale > 0) parts.push(`${open.stale} stale`);
  if (open.flagged > 0) parts.push(`${open.flagged} flagged`);
  const summary = parts.length > 0 ? parts.join(' · ') : `${gate.met} of ${gate.of} cleared`;
  // Show passed and overridden counts separately — an overridden row is not a pass.
  const clearParts: string[] = [];
  if (counts.passed > 0) clearParts.push(`${counts.passed} passed`);
  if (counts.overridden > 0) clearParts.push(`${counts.overridden} overridden`);
  const clearLabel = clearParts.length > 0 ? clearParts.join(' · ') : '0 passed';
  return { ready: false, tone, label: `${clearLabel} · ${summary}`, counts };
}
