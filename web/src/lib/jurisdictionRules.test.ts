import { beforeEach, describe, expect, it } from 'vitest';
import {
  deleteCustomRule,
  getActiveJurisdiction,
  getCustomRules,
  getRulesForJurisdiction,
  saveCustomRule,
  setActiveJurisdiction,
} from './jurisdictionRules';

const memStorage = new Map<string, string>();
Object.defineProperty(globalThis, 'localStorage', {
  value: {
    getItem: (k: string) => memStorage.get(k) ?? null,
    setItem: (k: string, v: string) => {
      memStorage.set(k, v);
    },
    removeItem: (k: string) => {
      memStorage.delete(k);
    },
    clear: () => memStorage.clear(),
  },
  configurable: true,
});

describe('jurisdictionRules', () => {
  beforeEach(() => {
    memStorage.clear();
  });

  it('defaults to texas and persists jurisdiction changes', () => {
    expect(getActiveJurisdiction()).toBe('texas');
    setActiveJurisdiction('california');
    expect(getActiveJurisdiction()).toBe('california');
    const rules = getRulesForJurisdiction('california');
    expect(rules.some((r) => r.cite.includes('Cal. Rules of Court'))).toBe(true);
    expect(rules.some((r) => r.id === 'univ_14_standard')).toBe(true);
    expect(rules.some((r) => r.id === 'univ_expedited')).toBe(true);
  });

  it('always includes universal 14-day standard and expedited rules for every jurisdiction', () => {
    for (const id of ['texas', 'federal', 'california', 'florida', 'new_york', 'custom'] as const) {
      const rules = getRulesForJurisdiction(id);
      expect(rules.some((r) => r.id === 'univ_14_standard' && r.days === 14)).toBe(true);
      expect(rules.some((r) => r.id === 'univ_expedited' && r.days === 7)).toBe(true);
    }
  });

  it('saves and deletes custom rules cleanly', () => {
    const created = saveCustomRule({
      name: 'Local Rule 4.2 Fast Record',
      cite: 'Local Rule 4.2',
      days: 21,
      description: 'County standing order',
    });
    expect(getCustomRules()).toHaveLength(1);
    expect(getRulesForJurisdiction('texas')[0]?.id).not.toBe('');
    expect(getRulesForJurisdiction('federal').some((r) => r.id === created.id)).toBe(true);

    deleteCustomRule(created.id);
    expect(getCustomRules()).toHaveLength(0);
  });
});
