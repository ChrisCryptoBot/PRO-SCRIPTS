import { beforeAll, beforeEach, describe, expect, it } from 'vitest';
import {
  LS_LOCAL_MEMBERS_KEY,
  saveLocalWorkstationProfile,
} from '../api/client';
import {
  MAX_ACCOUNTS_PER_PC,
  REFERRAL_BONUS_USD,
  applyReferralBonusCredits,
  checkCanRegisterOnDevice,
  ensureAccountReferralCode,
  getDeviceSecurityState,
  recordDeviceRegistration,
  resetDeviceSecurityForDev,
  validateReferralClaim,
} from './referralFraud';
import { getAccountWallet } from './paymentUtils';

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

beforeEach(() => {
  localStorage.clear();
  resetDeviceSecurityForDev();
});

describe('referralFraud & 2-accounts-per-PC enforcement', () => {
  it('generates opaque anonymous referral codes without user PII', () => {
    saveLocalWorkstationProfile({
      id: 'acc-1',
      name: 'Jordan Vance',
      email: 'sample.user.0001@gmail.com',
      phone: '5125550101',
    });
    const code = ensureAccountReferralCode('Jordan Vance');
    expect(code).toMatch(/^VK-[A-Z0-9]{6}$/);
    expect(code.toLowerCase()).not.toContain('sample');
    expect(code.toLowerCase()).not.toContain('vance');
    // Calling again returns the same persisted code
    expect(ensureAccountReferralCode('Jordan Vance')).toBe(code);
  });

  it('allows up to 2 accounts per PC and flags fraud on the 3rd attempt even after card deletion', () => {
    const acc1 = {
      id: 'local-1',
      name: 'User One',
      email: 'one@example.com',
      phone: '(512) 555-0101',
      role: 'Reporter' as const,
      active: true,
    };
    expect(checkCanRegisterOnDevice(acc1.phone, acc1.email).allowed).toBe(true);
    saveLocalWorkstationProfile(acc1);
    recordDeviceRegistration(acc1);

    const acc2 = {
      id: 'local-2',
      name: 'User Two',
      email: 'two@example.com',
      phone: '(512) 555-0102',
      role: 'Reporter' as const,
      active: true,
    };
    expect(checkCanRegisterOnDevice(acc2.phone, acc2.email).allowed).toBe(true);
    saveLocalWorkstationProfile(acc2);
    recordDeviceRegistration(acc2);

    // Deleting an account from local list must NOT allow bypassing the 2-account device limit
    localStorage.setItem(LS_LOCAL_MEMBERS_KEY, JSON.stringify([acc1]));

    const thirdAttempt = checkCanRegisterOnDevice('(512) 555-0199', 'three@example.com');
    expect(thirdAttempt.allowed).toBe(false);
    expect(thirdAttempt.fraudFlagged).toBe(true);
    expect(thirdAttempt.count).toBe(MAX_ACCOUNTS_PER_PC);
    expect(thirdAttempt.reason).toContain('2 accounts');
    expect(getDeviceSecurityState().fraud_flagged).toBe(true);
  });

  it('blocks same-PC self-referrals and grants Give $25 Get $25 for valid peer referrals', () => {
    const referrer = {
      id: 'local-ref',
      name: 'Jordan Vance',
      email: 'sample.user.0001@gmail.com',
      phone: '(512) 555-0111',
      referral_code: 'VK-88K2M4',
      credit_balance: 100,
      role: 'Reporter' as const,
      active: true,
    };
    saveLocalWorkstationProfile(referrer);
    recordDeviceRegistration(referrer);

    // Same-PC redemption is blocked by anti-fraud check
    const samePc = validateReferralClaim('VK-88K2M4', '(214) 555-0199', false);
    expect(samePc.valid).toBe(false);
    if (!samePc.valid) expect(samePc.fraudBlocked).toBe(true);

    // External peer code or simulated separate device succeeds and awards $25 to both
    const remoteClaim = validateReferralClaim('VK-PEER25', '(214) 555-0199', false);
    expect(remoteClaim.valid).toBe(true);

    const peerAcc = {
      id: 'local-peer',
      name: 'Sarah Jenkins',
      email: 'sarah@outlook.com',
      phone: '(214) 555-0199',
      credit_balance: 100,
      role: 'Reporter' as const,
      active: true,
    };
    saveLocalWorkstationProfile(peerAcc);

    const res = applyReferralBonusCredits('Sarah Jenkins', 'VK-88K2M4', referrer);
    expect(res.newBalance).toBe(100 + REFERRAL_BONUS_USD);
    expect(res.referrerCredited).toBe(true);
    expect(getAccountWallet('Sarah Jenkins').balance).toBe(125);
    expect(getAccountWallet('Jordan Vance').balance).toBe(125);
  });
});
