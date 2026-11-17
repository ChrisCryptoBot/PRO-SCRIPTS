import {
  getLocalWorkstationProfiles,
  normalizePhoneDigits,
  saveLocalWorkstationProfile,
} from '../api/client';
import type {
  DeviceRegistrationRecord,
  DeviceSecurityState,
  TeamMember,
  WalletTransaction,
} from '../api/types';
import { getAccountWallet, saveAccountWallet } from './paymentUtils';

export const MAX_ACCOUNTS_PER_PC = 2;
export const REFERRAL_BONUS_USD = 25;
export const LS_DEVICE_SEC_KEY = 'pro_scripts.device_security';
export const SAMPLE_PEER_REF_CODE = 'VK-PEER25';

function makeDeviceId(): string {
  return `pc-${Math.random().toString(36).slice(2, 10).toUpperCase()}`;
}

export function generateAnonymousReferralCode(): string {
  const chars = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ';
  let out = 'VK-';
  for (let i = 0; i < 6; i += 1) {
    out += chars[Math.floor(Math.random() * chars.length)];
  }
  return out;
}

export function ensureAccountReferralCode(accountName: string): string {
  const list = getLocalWorkstationProfiles();
  const key = (accountName || '').trim().toLowerCase();
  const match = list.find((m) => m.name.trim().toLowerCase() === key);
  if (match?.referral_code && /^VK-[A-Z0-9]{4,10}$/.test(match.referral_code)) {
    return match.referral_code;
  }
  const code = generateAnonymousReferralCode();
  if (match) {
    saveLocalWorkstationProfile({ ...match, referral_code: code });
  }
  return code;
}

export function buildPrivateInviteUrl(code: string): string {
  const clean = encodeURIComponent(code.trim().toUpperCase());
  if (typeof window !== 'undefined' && window.location?.origin) {
    return `${window.location.origin}/#/login?ref=${clean}`;
  }
  return `/#/login?ref=${clean}`;
}

export function parseReferralFromUrl(): string {
  if (typeof window === 'undefined') return '';
  try {
    const hash = window.location.hash || '';
    const qIdx = hash.indexOf('?');
    if (qIdx >= 0) {
      const params = new URLSearchParams(hash.slice(qIdx + 1));
      const r = params.get('ref');
      if (r) return r.trim().toUpperCase();
    }
    const searchParams = new URLSearchParams(window.location.search || '');
    const sr = searchParams.get('ref');
    return sr ? sr.trim().toUpperCase() : '';
  } catch {
    return '';
  }
}

export function getDeviceSecurityState(): DeviceSecurityState {
  let state: DeviceSecurityState | null = null;
  try {
    const raw = localStorage.getItem(LS_DEVICE_SEC_KEY);
    if (raw) {
      state = JSON.parse(raw) as DeviceSecurityState;
    }
  } catch {
    state = null;
  }

  if (!state || !Array.isArray(state.registrations)) {
    state = {
      device_id: makeDeviceId(),
      registrations: [],
      fraud_flagged: false,
    };
  }

  // Reconcile any non-demo, non-dev accounts created on this PC so removing a card never clears the PC registration ledger.
  const knownIds = new Set(state.registrations.map((r) => r.account_id));
  const localAccounts = getLocalWorkstationProfiles().filter(
    (m) => m.id !== 'local-jordan' && !m.id.startsWith('dev-')
  );
  let mutated = false;
  for (const acc of localAccounts) {
    if (!knownIds.has(acc.id)) {
      state.registrations.push({
        account_id: acc.id,
        phone_digits: normalizePhoneDigits(acc.phone || ''),
        email: (acc.email || '').trim().toLowerCase(),
        registered_at: acc.created_at || acc.last_used_at || new Date().toISOString(),
        referral_code: acc.referral_code || generateAnonymousReferralCode(),
      });
      knownIds.add(acc.id);
      mutated = true;
    }
  }
  if (mutated) saveDeviceSecurityState(state);
  return state;
}

export function saveDeviceSecurityState(state: DeviceSecurityState): void {
  try {
    localStorage.setItem(LS_DEVICE_SEC_KEY, JSON.stringify(state));
  } catch {
    // ignore storage errors
  }
}

export function checkCanRegisterOnDevice(
  phoneDigits: string,
  email: string
): {
  allowed: boolean;
  count: number;
  max: number;
  fraudFlagged: boolean;
  reason?: string;
} {
  const sec = getDeviceSecurityState();
  const cleanEmail = (email || '').trim().toLowerCase();
  const cleanPhone = normalizePhoneDigits(phoneDigits);
  const existingAccounts = getLocalWorkstationProfiles();

  if (sec.registrations.length >= MAX_ACCOUNTS_PER_PC) {
    const flagged: DeviceSecurityState = {
      ...sec,
      fraud_flagged: true,
      fraud_reason: `Attempted to register account #${sec.registrations.length + 1} on device ${sec.device_id} (max ${MAX_ACCOUNTS_PER_PC}).`,
    };
    saveDeviceSecurityState(flagged);
    return {
      allowed: false,
      count: sec.registrations.length,
      max: MAX_ACCOUNTS_PER_PC,
      fraudFlagged: true,
      reason: `Device limit reached (${sec.registrations.length}/${MAX_ACCOUNTS_PER_PC} accounts max per PC). Additional registrations are blocked by anti-fraud protection.`,
    };
  }

  const dupPhone =
    sec.registrations.some((r) => Boolean(cleanPhone) && r.phone_digits === cleanPhone) ||
    existingAccounts.some(
      (a) => Boolean(cleanPhone) && normalizePhoneDigits(a.phone || '') === cleanPhone
    );
  if (dupPhone) {
    return {
      allowed: false,
      count: sec.registrations.length,
      max: MAX_ACCOUNTS_PER_PC,
      fraudFlagged: false,
      reason: 'That phone number is already registered for starter usage. Sign in to the existing account instead.',
    };
  }

  const dupEmail =
    sec.registrations.some((r) => Boolean(cleanEmail) && r.email === cleanEmail) ||
    existingAccounts.some(
      (a) => Boolean(cleanEmail) && (a.email || '').trim().toLowerCase() === cleanEmail
    );
  if (dupEmail) {
    return {
      allowed: false,
      count: sec.registrations.length,
      max: MAX_ACCOUNTS_PER_PC,
      fraudFlagged: false,
      reason: 'An account with this email is already registered. Sign in instead.',
    };
  }

  return {
    allowed: true,
    count: sec.registrations.length,
    max: MAX_ACCOUNTS_PER_PC,
    fraudFlagged: sec.fraud_flagged,
  };
}

export function recordDeviceRegistration(account: TeamMember): DeviceSecurityState {
  const sec = getDeviceSecurityState();
  if (!sec.registrations.some((r) => r.account_id === account.id)) {
    const rec: DeviceRegistrationRecord = {
      account_id: account.id,
      phone_digits: normalizePhoneDigits(account.phone || ''),
      email: (account.email || '').trim().toLowerCase(),
      registered_at: account.created_at || new Date().toISOString(),
      referral_code: account.referral_code || generateAnonymousReferralCode(),
    };
    sec.registrations.push(rec);
  }
  saveDeviceSecurityState(sec);
  return sec;
}

export function resetDeviceSecurityForDev(): DeviceSecurityState {
  const fresh: DeviceSecurityState = {
    device_id: makeDeviceId(),
    registrations: [],
    fraud_flagged: false,
  };
  saveDeviceSecurityState(fresh);
  return fresh;
}

export function validateReferralClaim(
  rawCode: string,
  newPhoneDigits: string,
  simulatePeerDevice = false
):
  | { valid: true; code: string; bonusUsd: number; localReferrer?: TeamMember }
  | { valid: false; fraudBlocked: boolean; error: string } {
  const code = (rawCode || '').trim().toUpperCase();
  if (!code) {
    return { valid: false, fraudBlocked: false, error: 'Enter a valid invite code (e.g. VK-XXXXXX).' };
  }
  if (!/^VK-[A-Z0-9]{4,10}$/.test(code)) {
    return { valid: false, fraudBlocked: false, error: 'Invite code format is invalid (expected VK-XXXXXX).' };
  }

  const sec = getDeviceSecurityState();
  const localAccounts = getLocalWorkstationProfiles();
  const matchingLocal = localAccounts.find(
    (m) => (m.referral_code || '').trim().toUpperCase() === code
  );
  const onSameDeviceRegistry = sec.registrations.some(
    (r) => r.referral_code.trim().toUpperCase() === code
  );

  // Prevent same-phone self-referral always
  const cleanPhone = normalizePhoneDigits(newPhoneDigits);
  if (
    matchingLocal &&
    cleanPhone &&
    normalizePhoneDigits(matchingLocal.phone || '') === cleanPhone
  ) {
    return {
      valid: false,
      fraudBlocked: true,
      error: 'Anti-fraud check: cannot apply a referral using the same phone number.',
    };
  }

  // Prevent same-PC self-referral unless explicit cross-device test simulation is active
  if (!simulatePeerDevice && (matchingLocal || onSameDeviceRegistry)) {
    return {
      valid: false,
      fraudBlocked: true,
      error:
        'Anti-fraud check: referral bonuses require a peer to sign up on a different computer (same-PC referral blocked).',
    };
  }

  return {
    valid: true,
    code,
    bonusUsd: REFERRAL_BONUS_USD,
    localReferrer: matchingLocal,
  };
}

export function applyReferralBonusCredits(
  newAccountName: string,
  refCode: string,
  localReferrer?: TeamMember
): { newBalance: number; referrerCredited: boolean } {
  const newWallet = getAccountWallet(newAccountName);
  const alreadyClaimed = newWallet.transactions.some((t) => t.type === 'referral');
  let newBalance = newWallet.balance;
  if (!alreadyClaimed) {
    newBalance = Math.round((newWallet.balance + REFERRAL_BONUS_USD) * 100) / 100;
    const welcomeTx: WalletTransaction = {
      id: `tx-ref-in-${Date.now()}`,
      ts: new Date().toISOString(),
      type: 'referral',
      amount: REFERRAL_BONUS_USD,
      balance_after: newBalance,
      description: `Invite welcome bonus (${refCode})`,
      status: 'succeeded',
    };
    saveAccountWallet(newAccountName, {
      ...newWallet,
      balance: newBalance,
      transactions: [welcomeTx, ...newWallet.transactions],
    });
  }

  let referrerCredited = false;
  if (localReferrer) {
    const refWallet = getAccountWallet(localReferrer.name);
    const nextRefBal = Math.round((refWallet.balance + REFERRAL_BONUS_USD) * 100) / 100;
    const rewardTx: WalletTransaction = {
      id: `tx-ref-out-${Date.now() + 1}`,
      ts: new Date().toISOString(),
      type: 'referral',
      amount: REFERRAL_BONUS_USD,
      balance_after: nextRefBal,
      description: 'Peer referral credit ($25.00 · verified peer joined)',
      status: 'succeeded',
    };
    saveAccountWallet(localReferrer.name, {
      ...refWallet,
      balance: nextRefBal,
      transactions: [rewardTx, ...refWallet.transactions],
    });
    saveLocalWorkstationProfile({
      ...localReferrer,
      credit_balance: nextRefBal,
      referral_count: (localReferrer.referral_count ?? 0) + 1,
      referral_credits: (localReferrer.referral_credits ?? 0) + REFERRAL_BONUS_USD,
    });
    referrerCredited = true;
  }

  return { newBalance, referrerCredited };
}
