import { describe, expect, it } from 'vitest';
import type { GateResponse, GateRow } from '../api/types';
import { getGateVisual, resolveGateRowState, summarizeGate } from './gateState';

describe('gateState', () => {
  const makeRow = (id: string, state: GateRow['state'], ok = false, extra: Partial<GateRow> = {}): GateRow => ({
    id,
    label: `Check ${id}`,
    state,
    ok,
    detail: `${state} detail`,
    ...extra,
  });

  it('resolves four states correctly', () => {
    expect(resolveGateRowState(makeRow('1', 'passed', true))).toBe('passed');
    expect(resolveGateRowState(makeRow('2', 'flagged', false))).toBe('flagged');
    expect(resolveGateRowState(makeRow('3', 'failed', false))).toBe('failed');
    expect(resolveGateRowState(makeRow('4', 'stale', false))).toBe('stale');
    // Fallback if state is undefined
    expect(resolveGateRowState({ id: '5', label: 'test', ok: true, detail: '' })).toBe('passed');
    expect(resolveGateRowState({ id: '6', label: 'test', ok: false, detail: '' })).toBe('failed');
  });

  it('returns distinct visuals for each state', () => {
    const passed = getGateVisual(makeRow('1', 'passed', true));
    expect(passed.badgeText).toBe('PASSED');
    expect(passed.blocksDelivery).toBe(false);

    const flagged = getGateVisual(makeRow('2', 'flagged', false));
    expect(flagged.badgeText).toBe('FLAGGED');
    expect(flagged.blocksDelivery).toBe(true);

    const stale = getGateVisual(makeRow('3', 'stale', false));
    expect(stale.badgeText).toBe('STALE');
    expect(stale.blocksDelivery).toBe(true);

    const failed = getGateVisual(makeRow('4', 'failed', false));
    expect(failed.badgeText).toBe('FAILED / NOT RUN');
    expect(failed.blocksDelivery).toBe(true);
  });

  it('marks overridden rows as non-blocking with OVERRIDDEN badge', () => {
    const row = makeRow('inaudible', 'flagged', false, {
      clear: true,
      overridden: {
        by: 'Riley Scopist',
        reason: 'Audio verified inaudible',
        at: '2026-11-17T12:00:00',
        state: 'flagged',
      },
    });
    const vis = getGateVisual(row);
    expect(vis.badgeText).toBe('OVERRIDDEN');
    expect(vis.blocksDelivery).toBe(false);
  });

  it('summarizes gate correctly when all rows pass', () => {
    const gate: GateResponse = {
      ready: true,
      met: 8,
      of: 8,
      rows: [
        makeRow('record', 'passed', true, { clear: true }),
        makeRow('inaudible', 'passed', true, { clear: true }),
        makeRow('gaps', 'passed', true, { clear: true }),
        makeRow('undrafted', 'passed', true, { clear: true }),
        makeRow('speakers', 'passed', true, { clear: true }),
        makeRow('names', 'passed', true, { clear: true }),
        makeRow('checks', 'passed', true, { clear: true }),
        makeRow('current', 'passed', true, { clear: true }),
      ],
    };
    const summary = summarizeGate(gate);
    expect(summary.ready).toBe(true);
    expect(summary.tone).toBe('success');
    expect(summary.counts.passed).toBe(8);
    expect(summary.counts.failed).toBe(0);
    expect(summary.label).toBe('8 passed');
  });

  it('summarizes gate correctly when some rows are overridden', () => {
    const gate: GateResponse = {
      ready: true,
      met: 8,
      of: 8,
      rows: [
        makeRow('record', 'passed', true, { clear: true }),
        makeRow('inaudible', 'flagged', false, {
          clear: true,
          overridden: { by: 'Riley', reason: 'Checked audio', at: 'now', state: 'flagged' },
        }),
        makeRow('gaps', 'passed', true, { clear: true }),
        makeRow('undrafted', 'passed', true, { clear: true }),
        makeRow('speakers', 'passed', true, { clear: true }),
        makeRow('names', 'passed', true, { clear: true }),
        makeRow('checks', 'passed', true, { clear: true }),
        makeRow('current', 'passed', true, { clear: true }),
      ],
    };
    const summary = summarizeGate(gate);
    expect(summary.ready).toBe(true);
    expect(summary.tone).toBe('success');
    expect(summary.counts.overridden).toBe(1);
    expect(summary.label).toBe('7 passed · 1 overridden');
  });

  it('blocks gate and reports failed/stale/flagged items', () => {
    const gate: GateResponse = {
      ready: false,
      met: 5,
      of: 8,
      rows: [
        makeRow('record', 'failed', false, { clear: false }),
        makeRow('inaudible', 'flagged', false, { clear: false }),
        makeRow('gaps', 'stale', false, { clear: false }),
        makeRow('undrafted', 'passed', true, { clear: true }),
        makeRow('speakers', 'passed', true, { clear: true }),
        makeRow('names', 'passed', true, { clear: true }),
        makeRow('checks', 'passed', true, { clear: true }),
        makeRow('current', 'passed', true, { clear: true }),
      ],
    };
    const summary = summarizeGate(gate);
    expect(summary.ready).toBe(false);
    expect(summary.tone).toBe('danger'); // failed takes highest precedence
    expect(summary.counts.failed).toBe(1);
    expect(summary.counts.stale).toBe(1);
    expect(summary.counts.flagged).toBe(1);
    expect(summary.label).toContain('1 failed/not run');
    expect(summary.label).toContain('1 stale');
    expect(summary.label).toContain('1 flagged');
  });

  it('does not count an overridden row as a pass, and an overridden stale row is not open', () => {
    const gate: GateResponse = {
      ready: false,
      met: 3,
      of: 8,
      rows: [
        makeRow('record', 'flagged', false, { clear: false }),
        makeRow('inaudible', 'flagged', false, { clear: true, overridden: { by: 'R', reason: 'checked at audio', at: 't', state: 'flagged' } }),
        makeRow('gaps', 'stale', false, { clear: true, overridden: { by: 'R', reason: 'checked at audio', at: 't', state: 'stale' } }),
        makeRow('undrafted', 'passed', true, { clear: true }),
        makeRow('speakers', 'passed', true, { clear: true }),
        makeRow('names', 'passed', true, { clear: true }),
        makeRow('checks', 'passed', true, { clear: true }),
        makeRow('current', 'passed', true, { clear: true }),
      ],
    };
    const summary = summarizeGate(gate);
    expect(summary.ready).toBe(false);
    expect(summary.label).toContain('5 passed');
    expect(summary.label).toContain('2 overridden');
    expect(summary.label).toContain('1 flagged');
    expect(summary.label).not.toContain('stale');
    expect(summary.tone).toBe('yellow');
  });
});
