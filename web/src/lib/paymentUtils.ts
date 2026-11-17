import {
  getCachedCloudWallet,
  getLocalWorkstationProfiles,
  saveCachedCloudWallet,
  saveLocalWorkstationProfile,
} from '../api/client';
import type {
  AccountWallet,
  CardBrand,
  CloudWalletBalance,
  CloudWalletTx,
  SavedCard,
  WalletTransaction,
} from '../api/types';

export const LS_WALLETS_KEY = 'pro_scripts.wallets';
export const HOURLY_USAGE_RATE = 15.0; // $15.00/hr retail ($0.25/min)
export const MIN_JOB_COST = 0.25;
export const MIN_TOPUP_USD = 10;
export const MAX_TOPUP_USD = 2500;
export const STATEMENT_DESCRIPTOR = 'VKPRO COMPUTE TOOLS';

export function digitsOnly(raw: string): string {
  return (raw || '').replace(/\D+/g, '');
}

export function detectCardBrand(raw: string): CardBrand {
  const d = digitsOnly(raw);
  if (/^3[47]/.test(d)) return 'Amex';
  if (/^4/.test(d)) return 'Visa';
  if (/^(5[1-5]|222[1-9]|22[3-9]\d|2[3-6]\d\d|27[01]\d|2720)/.test(d)) return 'Mastercard';
  if (/^(6011|65|64[4-9])/.test(d)) return 'Discover';
  return 'Card';
}

export function formatCardNumber(raw: string): string {
  const brand = detectCardBrand(raw);
  const d = digitsOnly(raw).slice(0, brand === 'Amex' ? 15 : 16);
  if (brand === 'Amex') {
    const p1 = d.slice(0, 4);
    const p2 = d.slice(4, 10);
    const p3 = d.slice(10, 15);
    return [p1, p2, p3].filter(Boolean).join(' ');
  }
  return d.replace(/(.{4})/g, '$1 ').trim();
}

export function formatExpiry(raw: string): string {
  const d = digitsOnly(raw).slice(0, 4);
  if (d.length <= 2) return d;
  return `${d.slice(0, 2)}/${d.slice(2)}`;
}

export function luhnValid(raw: string): boolean {
  const d = digitsOnly(raw);
  if (d.length < 13 || d.length > 19) return false;
  let sum = 0;
  let dbl = false;
  for (let i = d.length - 1; i >= 0; i -= 1) {
    let n = Number(d[i]);
    if (dbl) {
      n *= 2;
      if (n > 9) n -= 9;
    }
    sum += n;
    dbl = !dbl;
  }
  return sum % 10 === 0;
}

export function validateExpiry(
  raw: string,
  refDate = new Date()
): { valid: boolean; month?: number; year?: number; error?: string } {
  const clean = (raw || '').trim();
  const match = clean.match(/^(\d{2})\/(\d{2}|\d{4})$/);
  if (!match) {
    return { valid: false, error: 'Enter expiration as MM/YY.' };
  }
  const month = Number(match[1]);
  let year = Number(match[2]);
  if (match[2].length === 2) year += 2000;
  if (month < 1 || month > 12) {
    return { valid: false, error: 'Expiration month must be between 01 and 12.' };
  }
  const curYear = refDate.getFullYear();
  const curMonth = refDate.getMonth() + 1;
  if (year < curYear || (year === curYear && month < curMonth)) {
    return { valid: false, error: 'This card is expired. Use an active expiration date.' };
  }
  if (year > curYear + 25) {
    return { valid: false, error: 'Expiration year appears invalid.' };
  }
  return { valid: true, month, year };
}

export function validateCvc(cvc: string, brand: CardBrand): string | null {
  const d = digitsOnly(cvc);
  const wantLen = brand === 'Amex' ? 4 : 3;
  if (d.length !== wantLen) {
    return `Security code must be ${wantLen} digits for ${brand}.`;
  }
  return null;
}

export function validateBillingZip(zip: string): string | null {
  const clean = (zip || '').trim();
  if (!clean) return 'Billing ZIP / postal code is required for AVS verification.';
  if (!/^[A-Za-z0-9\s-]{3,10}$/.test(clean) || (digitsOnly(clean).length < 5 && !/[A-Za-z]/.test(clean))) {
    return 'Enter a valid 5-digit ZIP or postal code.';
  }
  return null;
}

export function validateTopUpAmount(rawAmount: number): string | null {
  if (!Number.isFinite(rawAmount) || rawAmount <= 0) {
    return 'Enter a valid positive dollar amount.';
  }
  if (rawAmount < MIN_TOPUP_USD) {
    return `Minimum top-up amount is $${MIN_TOPUP_USD.toFixed(2)}.`;
  }
  if (rawAmount > MAX_TOPUP_USD) {
    return `Single transaction limit is $${MAX_TOPUP_USD.toLocaleString()}.00.`;
  }
  return null;
}

export type SimulatedGatewayOutcome =
  | { ok: true }
  | { ok: false; code: 'declined' | 'insufficient_funds' | 'avs_cvc' | 'timeout' | 'requires_3ds'; message: string };

/**
 * Maps standard Stripe-style local test card suffixes & explicit error triggers
 * so all real-world card failure/SCA paths can be tested predictably offline.
 */
export function evaluateTestCardOutcome(
  cardDigits: string,
  cvc: string,
  billingZip: string
): SimulatedGatewayOutcome {
  const d = digitsOnly(cardDigits);
  const c = digitsOnly(cvc);
  const z = (billingZip || '').trim();

  if (d.endsWith('0002') || d === '4000000000000002') {
    return {
      ok: false,
      code: 'declined',
      message: 'Card declined by issuer (generic_decline). Try a different card or contact your bank.',
    };
  }
  if (d.endsWith('9995') || d === '4000000000009995') {
    return {
      ok: false,
      code: 'insufficient_funds',
      message: 'Card declined due to insufficient funds. Lower the top-up amount or use another card.',
    };
  }
  if (d.endsWith('0019') || d === '4000000000000019' || c === '999' || z === '00000') {
    return {
      ok: false,
      code: 'avs_cvc',
      message: 'Security code (CVV) or billing ZIP AVS verification failed.',
    };
  }
  if (d.endsWith('0099') || d === '4000000000000099') {
    return {
      ok: false,
      code: 'timeout',
      message: 'Payment gateway timed out before settling. No charge occurred — safe to retry with the same key.',
    };
  }
  if (d.endsWith('3000') || d.endsWith('3220') || d === '4000000000003000') {
    return {
      ok: false,
      code: 'requires_3ds',
      message: 'Bank requires 3D Secure verification to authorize this payment.',
    };
  }
  return { ok: true };
}

export function calculateJobCost(
  durationSeconds: number | null,
  attachmentsCount: number,
  rush: boolean
): number {
  const baseMinutes =
    durationSeconds != null && Number.isFinite(durationSeconds) && durationSeconds > 0
      ? durationSeconds / 60
      : attachmentsCount > 0
        ? 1
        : 0;
  if (baseMinutes <= 0) return 0;
  let total = (baseMinutes / 60) * HOURLY_USAGE_RATE;
  if (rush) total *= 1.25;
  return Math.max(MIN_JOB_COST, Math.round(total * 100) / 100);
}

function walletKey(who: string): string {
  return (who || 'Jordan Vance').trim().toLowerCase();
}

function defaultWalletFor(who: string): AccountWallet {
  const member = getLocalWorkstationProfiles().find(
    (m) => m.name.trim().toLowerCase() === walletKey(who)
  );
  const startBal = member?.credit_balance ?? 100;
  return {
    balance: Math.round(startBal * 100) / 100,
    auto_reload_enabled: false,
    auto_reload_threshold: 10,
    auto_reload_amount: 50,
    cards: [],
    transactions: [
      {
        id: 'tx-starter',
        ts: new Date().toISOString(),
        type: 'promo',
        amount: startBal,
        balance_after: startBal,
        description: 'Starter usage balance ($100.00 free usage)',
        status: 'succeeded',
      },
    ],
  };
}

export function syncHostedWalletToDisplay(
  who: string,
  cloudBal: CloudWalletBalance,
  cloudTxs?: CloudWalletTx[]
): AccountWallet {
  saveCachedCloudWallet(who, cloudBal);
  const availUsd = Math.max(0, Math.round(cloudBal.available_cents) / 100);
  const cards: SavedCard[] = (cloudBal.payment_methods || []).map((pm) => ({
    id: pm.id,
    brand: (pm.brand as CardBrand) || 'Card',
    last4: pm.last4,
    exp_month: pm.exp_month,
    exp_year: pm.exp_year,
    cardholder: who,
    billing_zip: '',
    is_default: pm.is_default,
  }));
  const mappedTxs: WalletTransaction[] = (cloudTxs || []).map((t) => ({
    id: t.id,
    ts: t.created_at,
    type:
      t.type === 'promo_stage1' || t.type === 'promo_stage2'
        ? 'promo'
        : t.type === 'referral_reward'
          ? 'referral'
          : t.type === 'topup'
            ? 'topup'
            : t.type === 'settle' || t.type === 'hold'
              ? 'charge'
              : 'refund',
    amount: Math.round(t.amount_cents) / 100,
    balance_after: availUsd,
    description: `${t.reason_code || t.type}${t.reference_id ? ` · ${t.reference_id.slice(0, 12)}` : ''}`,
    idempotency_key: t.idempotency_key,
    status: 'succeeded',
  }));
  const cur = getAccountWallet(who);
  const nextWallet: AccountWallet = {
    ...cur,
    balance: availUsd,
    cards: cards.length > 0 ? cards : cur.cards,
    transactions: mappedTxs.length > 0 ? mappedTxs : cur.transactions,
  };
  saveAccountWallet(who, nextWallet);
  return nextWallet;
}

export function getAccountWallet(who: string): AccountWallet {
  const cachedCloud = getCachedCloudWallet(who);
  const k = walletKey(who);
  try {
    const raw = localStorage.getItem(LS_WALLETS_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, AccountWallet>) : {};
    if (map[k]) {
      const baseWallet: AccountWallet = {
        ...map[k],
        cards: Array.isArray(map[k].cards) ? map[k].cards : [],
        transactions: Array.isArray(map[k].transactions) ? map[k].transactions : [],
      };
      if (cachedCloud) {
        return {
          ...baseWallet,
          balance: Math.max(0, Math.round(cachedCloud.balance.available_cents) / 100),
        };
      }
      return baseWallet;
    }
  } catch {
    // ignore storage errors
  }
  const fallback = defaultWalletFor(who);
  if (cachedCloud) {
    fallback.balance = Math.max(0, Math.round(cachedCloud.balance.available_cents) / 100);
  }
  return fallback;
}

export function saveAccountWallet(who: string, wallet: AccountWallet): void {
  const k = walletKey(who);
  const cleanBalance = Math.max(0, Math.round(wallet.balance * 100) / 100);
  const nextWallet: AccountWallet = { ...wallet, balance: cleanBalance };
  try {
    const raw = localStorage.getItem(LS_WALLETS_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, AccountWallet>) : {};
    map[k] = nextWallet;
    localStorage.setItem(LS_WALLETS_KEY, JSON.stringify(map));
  } catch {
    // ignore
  }
  const existing = getLocalWorkstationProfiles().find(
    (m) => m.name.trim().toLowerCase() === k
  );
  if (existing) {
    saveLocalWorkstationProfile({ ...existing, credit_balance: cleanBalance });
  }
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(
      new CustomEvent('ps-wallet-updated', {
        detail: { who: k, balance: cleanBalance },
      })
    );
  }
}

export function processWalletTopUp(
  who: string,
  amount: number,
  card: SavedCard,
  idempotencyKey: string
): { wallet: AccountWallet; duplicate: boolean } {
  const cur = getAccountWallet(who);
  const dup = cur.transactions.find(
    (t) => t.idempotency_key && t.idempotency_key === idempotencyKey && t.status === 'succeeded'
  );
  if (dup) {
    return { wallet: cur, duplicate: true };
  }
  const cleanAmount = Math.round(amount * 100) / 100;
  const nextBal = Math.round((cur.balance + cleanAmount) * 100) / 100;
  const tx: WalletTransaction = {
    id: `tx-${Date.now()}`,
    ts: new Date().toISOString(),
    type: 'topup',
    amount: cleanAmount,
    balance_after: nextBal,
    description: `Account top-up (${card.brand} •••• ${card.last4})`,
    descriptor: STATEMENT_DESCRIPTOR,
    card_label: `${card.brand} •••• ${card.last4}`,
    idempotency_key: idempotencyKey,
    status: 'succeeded',
  };
  const nextWallet: AccountWallet = {
    ...cur,
    balance: nextBal,
    transactions: [tx, ...cur.transactions],
  };
  saveAccountWallet(who, nextWallet);
  return { wallet: nextWallet, duplicate: false };
}

export function deductJobUsage(
  who: string,
  cost: number,
  jobLabel: string
): { ok: true; wallet: AccountWallet; autoReloaded: boolean } | { ok: false; shortfall: number; wallet: AccountWallet } {
  const cur = getAccountWallet(who);
  const cleanCost = Math.round(Math.max(0, cost) * 100) / 100;
  if (cleanCost === 0) {
    return { ok: true, wallet: cur, autoReloaded: false };
  }
  if (cur.balance + 1e-6 < cleanCost) {
    return {
      ok: false,
      shortfall: Math.round((cleanCost - cur.balance) * 100) / 100,
      wallet: cur,
    };
  }

  let nextBal = Math.round((cur.balance - cleanCost) * 100) / 100;
  const txs: WalletTransaction[] = [
    {
      id: `tx-${Date.now()}`,
      ts: new Date().toISOString(),
      type: 'charge',
      amount: -cleanCost,
      balance_after: nextBal,
      description: `Transcription job · ${jobLabel}`,
      status: 'succeeded',
    },
    ...cur.transactions,
  ];

  // Auto-reload guard if enabled & default card exists & balance drops below threshold
  let autoReloaded = false;
  const defaultCard = cur.cards.find((c) => c.is_default) || cur.cards[0];
  if (cur.auto_reload_enabled && defaultCard && nextBal < cur.auto_reload_threshold) {
    const reloadAmt = cur.auto_reload_amount || 50;
    nextBal = Math.round((nextBal + reloadAmt) * 100) / 100;
    autoReloaded = true;
    txs.unshift({
      id: `tx-ar-${Date.now() + 1}`,
      ts: new Date().toISOString(),
      type: 'auto_reload',
      amount: reloadAmt,
      balance_after: nextBal,
      description: `Auto-reload (${defaultCard.brand} •••• ${defaultCard.last4})`,
      descriptor: STATEMENT_DESCRIPTOR,
      card_label: `${defaultCard.brand} •••• ${defaultCard.last4}`,
      status: 'succeeded',
    });
  }

  const nextWallet: AccountWallet = {
    ...cur,
    balance: nextBal,
    transactions: txs,
  };
  saveAccountWallet(who, nextWallet);
  return { ok: true, wallet: nextWallet, autoReloaded };
}
