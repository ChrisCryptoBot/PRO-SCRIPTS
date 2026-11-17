import { beforeAll, describe, expect, it } from 'vitest';
import {
  calculateJobCost,
  deductJobUsage,
  detectCardBrand,
  evaluateTestCardOutcome,
  formatCardNumber,
  formatExpiry,
  getAccountWallet,
  luhnValid,
  processWalletTopUp,
  saveAccountWallet,
  validateBillingZip,
  validateCvc,
  validateExpiry,
  validateTopUpAmount,
} from './paymentUtils';
import type { SavedCard } from '../api/types';

beforeAll(() => {
  if (typeof globalThis.localStorage === 'undefined') {
    const store = new Map<string, string>();
    (globalThis as unknown as { localStorage: Storage }).localStorage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => {
        store.set(k, v);
      },
      removeItem: (k: string) => {
        store.delete(k);
      },
      clear: () => {
        store.clear();
      },
      key: (idx: number) => Array.from(store.keys())[idx] ?? null,
      get length() {
        return store.size;
      },
    };
  }
});

describe('paymentUtils validation & edge cases', () => {
  it('detects major card brands and formats numbers cleanly', () => {
    expect(detectCardBrand('4242424242424242')).toBe('Visa');
    expect(detectCardBrand('5555555555554444')).toBe('Mastercard');
    expect(detectCardBrand('2221000000000009')).toBe('Mastercard');
    expect(detectCardBrand('378282246310005')).toBe('Amex');
    expect(detectCardBrand('6011000990139424')).toBe('Discover');
    expect(formatCardNumber('378282246310005')).toBe('3782 822463 10005');
    expect(formatExpiry('0829')).toBe('08/29');
  });

  it('validates card numbers with Luhn check', () => {
    expect(luhnValid('4242 4242 4242 4242')).toBe(true);
    expect(luhnValid('3782 822463 10005')).toBe(true);
    expect(luhnValid('4242 4242 4242 4243')).toBe(false);
    expect(luhnValid('1234')).toBe(false);
  });

  it('rejects expired or malformed MM/YY dates and handles future dates', () => {
    const ref = new Date(2026, 10, 16); // Nov 2026
    expect(validateExpiry('13/28', ref).valid).toBe(false);
    expect(validateExpiry('10/26', ref).valid).toBe(false); // past month in current year
    expect(validateExpiry('12/25', ref).valid).toBe(false); // past year
    expect(validateExpiry('11/26', ref).valid).toBe(true);
    expect(validateExpiry('08/29', ref).valid).toBe(true);
  });

  it('enforces brand-specific CVV lengths, billing ZIP, and top-up bounds', () => {
    expect(validateCvc('1234', 'Amex')).toBeNull();
    expect(validateCvc('123', 'Amex')).toContain('4 digits');
    expect(validateCvc('123', 'Visa')).toBeNull();
    expect(validateCvc('1234', 'Visa')).toContain('3 digits');
    expect(validateBillingZip('')).toBeTruthy();
    expect(validateBillingZip('78701')).toBeNull();
    expect(validateTopUpAmount(5)).toContain('Minimum');
    expect(validateTopUpAmount(3000)).toContain('Single transaction limit');
    expect(validateTopUpAmount(50)).toBeNull();
  });

  it('simulates processor edge cases cleanly (decline, insufficient funds, AVS, timeout, 3DS)', () => {
    expect(evaluateTestCardOutcome('4000000000000002', '123', '78701')).toMatchObject({
      ok: false,
      code: 'declined',
    });
    expect(evaluateTestCardOutcome('4000000000009995', '123', '78701')).toMatchObject({
      ok: false,
      code: 'insufficient_funds',
    });
    expect(evaluateTestCardOutcome('4000000000000019', '123', '78701')).toMatchObject({
      ok: false,
      code: 'avs_cvc',
    });
    expect(evaluateTestCardOutcome('4000000000000099', '123', '78701')).toMatchObject({
      ok: false,
      code: 'timeout',
    });
    expect(evaluateTestCardOutcome('4000000000003000', '123', '78701')).toMatchObject({
      ok: false,
      code: 'requires_3ds',
    });
    expect(evaluateTestCardOutcome('4242424242424242', '123', '78701')).toEqual({ ok: true });
  });

  it('enforces idempotent top-ups, job deduction, shortfall check, and auto-reload', () => {
    localStorage.clear();
    const who = 'Pay Tester';
    const card: SavedCard = {
      id: 'c-1',
      brand: 'Visa',
      last4: '4242',
      exp_month: 8,
      exp_year: 2029,
      cardholder: 'Pay Tester',
      billing_zip: '78701',
      is_default: true,
    };
    saveAccountWallet(who, {
      balance: 15,
      auto_reload_enabled: true,
      auto_reload_threshold: 10,
      auto_reload_amount: 50,
      cards: [card],
      transactions: [],
    });

    // Idempotent double-submit protection
    const r1 = processWalletTopUp(who, 25, card, 'idem-1');
    const r2 = processWalletTopUp(who, 25, card, 'idem-1');
    expect(r1.duplicate).toBe(false);
    expect(r2.duplicate).toBe(true);
    expect(getAccountWallet(who).balance).toBe(40);

    // Insufficient balance rejection
    const fail = deductJobUsage(who, 45, 'Long Hearing');
    expect(fail.ok).toBe(false);
    if (!fail.ok) expect(fail.shortfall).toBe(5);

    // Deduction triggering auto-reload (40 - 35 = 5 < threshold 10 -> +50 = 55)
    const ok = deductJobUsage(who, 35, 'Deposition');
    expect(ok.ok).toBe(true);
    if (ok.ok) {
      expect(ok.autoReloaded).toBe(true);
      expect(ok.wallet.balance).toBe(55);
    }

    // 1 minute 45 seconds = 105s at $15/hr = $0.44
    expect(calculateJobCost(105, 0, false)).toBe(0.44);
  });
});
