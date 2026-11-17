import { describe, expect, it } from 'vitest';
import {
  computeCut,
  estimateTokens,
  moveRow,
  orderRows,
  sentFlags,
  splitVariants,
  toSaveItems,
  type NameRow,
} from './namesPrompt';

const row = (name: string, extra: Partial<NameRow> = {}): NameRow => ({ name, variants: '', pinned: false, ...extra });

describe('namesPrompt', () => {
  it('estimates tokens exactly as the engine does (values taken from names_prompt.estimate_tokens)', () => {
    const vectors: Array<[string, number]> = [
      ['Whitfield', 3],
      ['Court hearing. ', 6],
      ['Court hearing. , Number 77123-Q.', 13],
      ['Odalys Brandt-Lee', 6],
      ["O'Brien, Q.", 6],
      ['Corwin Hale', 4],
      ['a', 1],
      ['', 0],
      ['Zephyrine Okoro, Number 99-A.', 11],
    ];
    for (const [text, n] of vectors) expect(estimateTokens(text), text).toBe(n);
  });

  it('puts pinned names first and otherwise keeps the reporter order', () => {
    const rows = [row('A'), row('B', { pinned: true }), row('C'), row('D', { pinned: true })];
    expect(orderRows(rows).map((r) => r.name)).toEqual(['B', 'D', 'A', 'C']);
  });

  it('moves a name within its own group only', () => {
    const rows = [row('P1', { pinned: true }), row('P2', { pinned: true }), row('A'), row('B')];
    expect(moveRow(rows, 1, -1).map((r) => r.name)).toEqual(['P2', 'P1', 'A', 'B']);
    expect(moveRow(rows, 1, 1).map((r) => r.name)).toEqual(['P1', 'P2', 'A', 'B']);     // cannot leave the pinned group
    expect(moveRow(rows, 2, -1).map((r) => r.name)).toEqual(['P1', 'P2', 'A', 'B']);    // cannot join it either
    expect(moveRow(rows, 3, -1).map((r) => r.name)).toEqual(['P1', 'P2', 'B', 'A']);
  });

  it('draws one straight cut line at the budget and never cuts a pinned name', () => {
    const many = Array.from({ length: 60 }, (_, i) => row(`Quillon Marberry${i}`));
    const base = 6;
    const cut = computeCut(many, base);
    expect(cut.cutIndex).not.toBeNull();
    expect(cut.tokens).toBeLessThanOrEqual(200);
    expect(cut.included).toBe(cut.cutIndex);
    const flags = sentFlags(many, base);
    const firstOut = flags.indexOf(false);
    expect(flags.slice(firstOut).every((f) => !f)).toBe(true);                         // nothing below the line is sent

    // pin the LAST name: it moves to the top and survives
    const pinned = many.map((r, i) => (i === 59 ? { ...r, pinned: true } : r));
    const f2 = sentFlags(pinned, base);
    expect(orderRows(pinned)[0].name).toBe('Quillon Marberry59');
    expect(f2[0]).toBe(true);
  });

  it('keeps every pinned name even over budget and says so', () => {
    const pinned = Array.from({ length: 70 }, (_, i) => row(`Quillon Marberry${i}`, { pinned: true }));
    const cut = computeCut(pinned, 6);
    expect(cut.included).toBe(70);
    expect(cut.overBudget).toBe(true);
    expect(cut.cutIndex).toBeNull();
  });

  it('a short list has no cut line', () => {
    const cut = computeCut([row('Corwin Hale'), row('Theron Vask')], 6);
    expect(cut.cutIndex).toBeNull();
    expect(cut.included).toBe(2);
  });

  it('ignores blank rows', () => {
    const cut = computeCut([row('Corwin Hale'), row('   ')], 6);
    expect(cut.included).toBe(1);
    expect(toSaveItems([row('Corwin Hale'), row('  ')])).toHaveLength(1);
  });

  it('turns the edited list into the save request exactly as arranged', () => {
    const items = toSaveItems([
      row('Zephyrine Okoro', { variants: 'Zefferin O\'Core; Zeph Okoro' }),
      row('Corwin Hale', { id: 'n1', pinned: true, role: 'judge' }),
    ]);
    expect(items).toEqual([
      { id: 'n1', name: 'Corwin Hale', variants: [], pinned: true, role: 'judge' },
      { name: 'Zephyrine Okoro', variants: ["Zefferin O'Core", 'Zeph Okoro'], pinned: false },
    ]);
  });

  it('splits spoken variants on commas, semicolons and new lines', () => {
    expect(splitVariants('a, b;c\n d ,, ')).toEqual(['a', 'b', 'c', 'd']);
  });
});
