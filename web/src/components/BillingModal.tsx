import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  CreditCard,
  Gift,
  History,
  Lock,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import { api, cloudApi, getActiveLocalAccount, getCloudToken } from '../api/client';
import {
  MAX_TOPUP_USD,
  MIN_TOPUP_USD,
  STATEMENT_DESCRIPTOR,
  detectCardBrand,
  digitsOnly,
  evaluateTestCardOutcome,
  formatCardNumber,
  formatExpiry,
  getAccountWallet,
  luhnValid,
  processWalletTopUp,
  saveAccountWallet,
  syncHostedWalletToDisplay,
  validateBillingZip,
  validateCvc,
  validateExpiry,
  validateTopUpAmount,
} from '../lib/paymentUtils';
import {
  MAX_ACCOUNTS_PER_PC,
  REFERRAL_BONUS_USD,
  buildPrivateInviteUrl,
  ensureAccountReferralCode,
  getDeviceSecurityState,
} from '../lib/referralFraud';
import type { AccountWallet, CloudWalletBalance, SavedCard } from '../api/types';
import { Dialog } from './Dialog';
import { StatusLabel } from './StatusLabel';

type BillingTab = 'topup' | 'cards' | 'history' | 'referrals';

interface Pending3DS {
  amount: number;
  card: SavedCard;
  saveToWallet: boolean;
  idempotencyKey: string;
}

interface BillingModalProps {
  open: boolean;
  onClose: () => void;
  who: string;
  initialTab?: BillingTab;
  suggestedAmount?: number;
  onWalletUpdated?: (wallet: AccountWallet) => void;
  onToast?: (msg: string) => void;
}

const PRESET_AMOUNTS = [25, 50, 100, 250];

export const BillingModal: React.FC<BillingModalProps> = ({
  open,
  onClose,
  who,
  initialTab = 'topup',
  suggestedAmount,
  onWalletUpdated,
  onToast,
}) => {
  const [tab, setTab] = useState<BillingTab>(initialTab);
  const [wallet, setWallet] = useState<AccountWallet>(() => getAccountWallet(who));
  const [cloudBal, setCloudBal] = useState<CloudWalletBalance | null>(null);
  const [cloudSynced, setCloudSynced] = useState<boolean>(false);
  const [stage2Busy, setStage2Busy] = useState<boolean>(false);

  // Top-up checkout state
  const [amountInput, setAmountInput] = useState<string>('50');
  const [selectedCardId, setSelectedCardId] = useState<string>('new');

  // New card form state (tokenized on submit; PAN/CVV never persisted)
  const [cardholder, setCardholder] = useState<string>('');
  const [cardNumber, setCardNumber] = useState<string>('');
  const [expiry, setExpiry] = useState<string>('');
  const [cvc, setCvc] = useState<string>('');
  const [billingZip, setBillingZip] = useState<string>('');
  const [saveCardChecked, setSaveCardChecked] = useState<boolean>(true);

  const [submitting, setSubmitting] = useState<boolean>(false);
  const [errMsg, setErrMsg] = useState<string | null>(null);
  const [errCode, setErrCode] = useState<string | null>(null);
  const [pending3DS, setPending3DS] = useState<Pending3DS | null>(null);
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() => `idem-${Date.now()}`);

  const refreshKey = () => setIdempotencyKey(`idem-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`);

  useEffect(() => {
    if (!open) return;
    const w = getAccountWallet(who);
    setWallet(w);
    setTab(initialTab);
    setErrMsg(null);
    setErrCode(null);
    setPending3DS(null);
    setCardholder((prev) => prev || who);
    refreshKey();

    if (suggestedAmount && suggestedAmount > 0) {
      const clamped = Math.max(MIN_TOPUP_USD, Math.ceil(suggestedAmount));
      setAmountInput(String(Math.min(MAX_TOPUP_USD, clamped)));
    } else {
      setAmountInput('50');
    }

    const defCard = w.cards.find((c) => c.is_default) || w.cards[0];
    setSelectedCardId(defCard ? defCard.id : 'new');

    if (getCloudToken()) {
      Promise.all([cloudApi.getBalance(who), cloudApi.getTransactions()])
        .then(([bal, txs]) => {
          setCloudBal(bal);
          setCloudSynced(true);
          const synced = syncHostedWalletToDisplay(who, bal, txs);
          setWallet(synced);
          onWalletUpdated?.(synced);
        })
        .catch(() => {
          setCloudSynced(false);
        });
    } else {
      setCloudSynced(false);
    }
  }, [open, who, initialTab, suggestedAmount]);

  const cardBrand = useMemo(() => detectCardBrand(cardNumber), [cardNumber]);
  const parsedAmount = useMemo(() => Number(amountInput), [amountInput]);
  const showDevHelpers = (import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV;
  const referralCode = useMemo(() => ensureAccountReferralCode(who), [who, open]);
  const privateInviteUrl = useMemo(() => buildPrivateInviteUrl(referralCode), [referralCode]);
  const activeAccount = useMemo(() => getActiveLocalAccount(who), [who, open, wallet.balance]);
  const deviceSec = useMemo(() => getDeviceSecurityState(), [open]);

  const commitTopUpSuccess = async (
    amount: number,
    cardObj: SavedCard,
    shouldSaveCard: boolean,
    idemKey: string
  ) => {
    if (getCloudToken() && cloudSynced) {
      try {
        let pmId = cardObj.id;
        if (!pmId.startsWith('pm_')) {
          await cloudApi.createSetupIntent();
          let deviceFp = '';
          try {
            deviceFp = (await api.getLocalDeviceFingerprint()).fingerprint;
          } catch {
            deviceFp = '';
          }
          const verifyRes = await cloudApi.verifyCard({
            payment_method_id: `pm_card_${cardObj.last4}_${Date.now()}`,
            device_fingerprint: deviceFp || undefined,
            card_last4: cardObj.last4,
            card_brand: cardObj.brand,
            exp_month: cardObj.exp_month,
            exp_year: cardObj.exp_year,
            funding: cardObj.last4 === '0099' ? 'prepaid' : 'credit',
          });
          pmId = verifyRes.payment_method_id;
        }
        await cloudApi.topUp({ amount_cents: Math.round(amount * 100), payment_method_id: pmId }, idemKey);
        const [freshBal, freshTxs] = await Promise.all([cloudApi.getBalance(who), cloudApi.getTransactions()]);
        setCloudBal(freshBal);
        const synced = syncHostedWalletToDisplay(who, freshBal, freshTxs);
        setWallet(synced);
        onWalletUpdated?.(synced);
        setCardNumber('');
        setExpiry('');
        setCvc('');
        setPending3DS(null);
        setErrMsg(null);
        setErrCode(null);
        refreshKey();
        onToast?.(`Added $${amount.toFixed(2)} via hosted Stripe ledger (${cardObj.brand} •••• ${cardObj.last4}).`);
        if (suggestedAmount && suggestedAmount > 0) {
          onClose();
        } else {
          setTab('history');
        }
        return;
      } catch (cloudErr) {
        setErrMsg(cloudErr instanceof Error ? cloudErr.message : String(cloudErr));
        setPending3DS(null);
        return;
      }
    }

    const curWallet = getAccountWallet(who);
    if (shouldSaveCard && !curWallet.cards.some((c) => c.id === cardObj.id)) {
      const resetDefaults = curWallet.cards.map((c) => ({ ...c, is_default: false }));
      saveAccountWallet(who, {
        ...curWallet,
        cards: [{ ...cardObj, is_default: true }, ...resetDefaults],
      });
    }
    const { wallet: updated, duplicate } = processWalletTopUp(who, amount, cardObj, idemKey);
    setWallet(updated);
    onWalletUpdated?.(updated);
    setCardNumber('');
    setExpiry('');
    setCvc('');
    setPending3DS(null);
    setErrMsg(null);
    setErrCode(null);
    refreshKey();
    onToast?.(
      duplicate
        ? 'Payment already settled (duplicate charge prevented).'
        : `Added $${amount.toFixed(2)} using ${cardObj.brand} •••• ${cardObj.last4}.`
    );
    if (suggestedAmount && suggestedAmount > 0) {
      onClose();
    } else {
      setTab('history');
    }
  };

  const handleStage2CardUnlock = async () => {
    if (stage2Busy) return;
    setErrMsg(null);
    const rawDigits = digitsOnly(cardNumber);
    if (!luhnValid(rawDigits)) {
      setErrMsg('Enter a valid credit or debit card number below first to run the $0 SetupIntent check.');
      return;
    }
    const expRes = validateExpiry(expiry);
    if (!expRes.valid || !expRes.month || !expRes.year) {
      setErrMsg(expRes.error || 'Enter card expiry MM/YY first.');
      return;
    }
    setStage2Busy(true);
    try {
      await cloudApi.createSetupIntent();
      let deviceFp = '';
      try {
        deviceFp = (await api.getLocalDeviceFingerprint()).fingerprint;
      } catch {
        deviceFp = '';
      }
      const res = await cloudApi.verifyCard({
        payment_method_id: `pm_setup_${rawDigits.slice(-4)}_${Date.now()}`,
        device_fingerprint: deviceFp || undefined,
        card_last4: rawDigits.slice(-4),
        card_brand: detectCardBrand(rawDigits),
        exp_month: expRes.month,
        exp_year: expRes.year,
        funding: rawDigits.endsWith('0099') ? 'prepaid' : 'credit',
      });
      const [freshBal, freshTxs] = await Promise.all([cloudApi.getBalance(who), cloudApi.getTransactions()]);
      setCloudBal(freshBal);
      const synced = syncHostedWalletToDisplay(who, freshBal, freshTxs);
      setWallet(synced);
      onWalletUpdated?.(synced);
      onToast?.(
        res.promo_granted
          ? `Stage 2 verified! +$${(res.granted_cents / 100).toFixed(2)} unlocked ($100.00 total starter).`
          : 'Card verified for Stage 2 Cloud Fast-Lane.'
      );
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setStage2Busy(false);
    }
  };

  const handlePaySubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setErrMsg(null);
    setErrCode(null);

    const amtErr = validateTopUpAmount(parsedAmount);
    if (amtErr) {
      setErrMsg(amtErr);
      return;
    }

    let cardToCharge: SavedCard;
    let rawDigits = '';
    let rawCvc = '';
    let zipToCheck = '';

    if (selectedCardId !== 'new') {
      const found = wallet.cards.find((c) => c.id === selectedCardId);
      if (!found) {
        setErrMsg('Selected card is unavailable. Add a new card below.');
        setSelectedCardId('new');
        return;
      }
      const now = new Date();
      if (
        found.exp_year < now.getFullYear() ||
        (found.exp_year === now.getFullYear() && found.exp_month < now.getMonth() + 1)
      ) {
        setErrMsg(`Saved ${found.brand} •••• ${found.last4} is expired. Please enter a valid card.`);
        return;
      }
      cardToCharge = found;
      rawDigits = `424242424242${found.last4}`;
      rawCvc = '123';
      zipToCheck = found.billing_zip;
    } else {
      if (!cardholder.trim()) {
        setErrMsg('Cardholder name is required.');
        return;
      }
      rawDigits = digitsOnly(cardNumber);
      if (!luhnValid(rawDigits)) {
        setErrMsg('Card number failed validation check. Please verify all digits.');
        return;
      }
      const expRes = validateExpiry(expiry);
      if (!expRes.valid || !expRes.month || !expRes.year) {
        setErrMsg(expRes.error || 'Invalid expiration date.');
        return;
      }
      const cvcErr = validateCvc(cvc, cardBrand);
      if (cvcErr) {
        setErrMsg(cvcErr);
        return;
      }
      const zipErr = validateBillingZip(billingZip);
      if (zipErr) {
        setErrMsg(zipErr);
        return;
      }
      rawCvc = cvc;
      zipToCheck = billingZip.trim();
      cardToCharge = {
        id: `card-${Date.now()}`,
        brand: cardBrand,
        last4: rawDigits.slice(-4),
        exp_month: expRes.month,
        exp_year: expRes.year,
        cardholder: cardholder.trim(),
        billing_zip: zipToCheck,
        is_default: saveCardChecked || wallet.cards.length === 0,
      };
    }

    setSubmitting(true);
    try {
      const outcome = evaluateTestCardOutcome(rawDigits, rawCvc, zipToCheck);
      if (!outcome.ok) {
        if (outcome.code === 'requires_3ds') {
          setPending3DS({
            amount: parsedAmount,
            card: cardToCharge,
            saveToWallet: selectedCardId === 'new' && saveCardChecked,
            idempotencyKey,
          });
          return;
        }
        setErrCode(outcome.code);
        setErrMsg(outcome.message);
        if (outcome.code !== 'timeout') {
          refreshKey();
        }
        return;
      }
      commitTopUpSuccess(
        parsedAmount,
        cardToCharge,
        selectedCardId === 'new' && saveCardChecked,
        idempotencyKey
      );
    } finally {
      setSubmitting(false);
    }
  };

  const setDefaultCard = (cardId: string) => {
    const nextCards = wallet.cards.map((c) => ({ ...c, is_default: c.id === cardId }));
    const nextWallet = { ...wallet, cards: nextCards };
    saveAccountWallet(who, nextWallet);
    setWallet(nextWallet);
    onWalletUpdated?.(nextWallet);
    onToast?.('Updated default payment method.');
  };

  const removeCard = (cardId: string) => {
    const filtered = wallet.cards.filter((c) => c.id !== cardId);
    if (filtered.length > 0 && !filtered.some((c) => c.is_default)) {
      filtered[0] = { ...filtered[0], is_default: true };
    }
    const pausedAutoReload = filtered.length === 0 && wallet.auto_reload_enabled;
    const nextWallet: AccountWallet = {
      ...wallet,
      cards: filtered,
      auto_reload_enabled: filtered.length === 0 ? false : wallet.auto_reload_enabled,
    };
    saveAccountWallet(who, nextWallet);
    setWallet(nextWallet);
    onWalletUpdated?.(nextWallet);
    if (selectedCardId === cardId) {
      setSelectedCardId(filtered[0]?.id || 'new');
    }
    onToast?.(
      pausedAutoReload
        ? 'Removed card and paused auto-reload (no default card on file).'
        : 'Removed payment method.'
    );
  };

  const toggleAutoReload = (enabled: boolean, threshold?: number, reloadAmt?: number) => {
    if (enabled && wallet.cards.length === 0) {
      setErrMsg('Save at least one credit/debit card before enabling Auto-Reload.');
      return;
    }
    const nextWallet: AccountWallet = {
      ...wallet,
      auto_reload_enabled: enabled,
      auto_reload_threshold: threshold ?? wallet.auto_reload_threshold,
      auto_reload_amount: reloadAmt ?? wallet.auto_reload_amount,
    };
    saveAccountWallet(who, nextWallet);
    setWallet(nextWallet);
    onWalletUpdated?.(nextWallet);
  };

  const applyTestCard = (num: string, zip = '78701', code = '123') => {
    setSelectedCardId('new');
    setCardNumber(formatCardNumber(num));
    setExpiry('08/29');
    setCvc(code);
    setBillingZip(zip);
    setCardholder((prev) => prev || who);
    setErrMsg(null);
    setErrCode(null);
    setPending3DS(null);
  };

  return (
    <Dialog
      open={open}
      onClose={() => !submitting && onClose()}
      title="Usage Balance & Payment Methods"
      width={680}
      footer={
        tab === 'topup' && !pending3DS ? (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
            <span style={{ fontSize: 11.5, color: 'var(--color-muted)', display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              <Lock size={12} /> Encrypted tokenization · Descriptor: <b>{STATEMENT_DESCRIPTOR}</b>
            </span>
            <div style={{ display: 'flex', gap: 8 }}>
              <button type="button" className="btn btn-secondary btn-sm" onClick={onClose} disabled={submitting}>
                Cancel
              </button>
              <button
                type="submit"
                form="ps-billing-topup-form"
                className="btn btn-primary btn-sm"
                disabled={submitting}
              >
                <CreditCard size={13} />{' '}
                {submitting
                  ? 'Authorizing…'
                  : Number.isFinite(parsedAmount) && parsedAmount > 0
                    ? `Pay $${parsedAmount.toFixed(2)} →`
                    : 'Pay Now →'}
              </button>
            </div>
          </div>
        ) : (
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            Close
          </button>
        )
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        {/* Current Usage Balance Summary Ribbon */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 10,
            padding: '10px 12px',
            background: 'var(--color-neutral-100)',
            border: '1px solid var(--color-divider)',
          }}
        >
          <div>
            <div className="ps-kicker">
              Account Usage Balance · {who}{' '}
              {cloudSynced ? '· Hosted Verified Ledger' : '· Offline Cached View'}
            </div>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginTop: 2, flexWrap: 'wrap' }}>
              <span className="tnum" style={{ fontSize: 22, fontWeight: 800 }}>
                ${wallet.balance.toFixed(2)}
              </span>
              <span style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                {cloudBal ? (
                  <>
                    Promo: ${(cloudBal.promo_cents / 100).toFixed(2)}
                    {cloudBal.promo_expires_at ? ` (exp ${new Date(cloudBal.promo_expires_at).toLocaleDateString()})` : ''}
                    {' · '}Paid: ${(cloudBal.paid_cents / 100).toFixed(2)}
                    {cloudBal.held_cents > 0 ? ` · Held: $${(cloudBal.held_cents / 100).toFixed(2)}` : ''}
                  </>
                ) : (
                  <>at $15.00/audio hr (~{Math.floor((wallet.balance / 15) * 60)} min remaining)</>
                )}
              </span>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            {cloudBal?.trust_level && (
              <span
                className={`ps-pill ${
                  cloudBal.trust_level === 'stage_2_card'
                    ? 'ps-pill-success'
                    : cloudBal.trust_level === 'stage_1_email_phone'
                      ? 'ps-pill-info'
                      : 'ps-pill-neutral'
                }`}
              >
                {cloudBal.trust_level === 'stage_2_card'
                  ? 'Stage 2 · $100 Full Access'
                  : cloudBal.trust_level === 'stage_1_email_phone'
                    ? 'Stage 1 · $25 Unlocked'
                    : 'Unverified · Local Only'}
              </span>
            )}
            {wallet.auto_reload_enabled && (
              <span className="ps-pill ps-pill-info">
                Auto-Reload ${wallet.auto_reload_amount} below ${wallet.auto_reload_threshold}
              </span>
            )}
          </div>
        </div>

        {/* Progressive Trust Stage 2 Unlock Prompt ($0 SetupIntent -> +$75.00) */}
        {cloudSynced && cloudBal?.trust_level === 'stage_1_email_phone' && (
          <div
            style={{
              padding: '10px 12px',
              border: '1px solid var(--status-green-bd)',
              background: 'var(--status-green-bg)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              flexWrap: 'wrap',
            }}
          >
            <div style={{ fontSize: 12.5, lineHeight: 1.4 }}>
              <b style={{ color: 'var(--status-green-fg)' }}>Unlock Remaining +$75.00 Cloud Starter ($100.00 Total)</b>
              <div style={{ color: 'var(--color-text)' }}>
                Enter a non-prepaid credit or debit card below and run a $0 SetupIntent check (no charge) to unlock Stage 2 &amp; release referral rewards.
              </div>
            </div>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={stage2Busy}
              onClick={handleStage2CardUnlock}
            >
              {stage2Busy ? 'Checking Card…' : 'Verify Card ($0) → Unlock +$75'}
            </button>
          </div>
        )}

        {/* Modal Tabs */}
        <div className="ps-tabs" role="tablist">
          <button
            type="button"
            className={`ps-tab ${tab === 'topup' ? 'active' : ''}`}
            onClick={() => {
              setTab('topup');
              setErrMsg(null);
            }}
          >
            <CreditCard size={13} /> Add Funds
          </button>
          <button
            type="button"
            className={`ps-tab ${tab === 'cards' ? 'active' : ''}`}
            onClick={() => {
              setTab('cards');
              setErrMsg(null);
            }}
          >
            <ShieldCheck size={13} /> Saved Cards ({wallet.cards.length})
          </button>
          <button
            type="button"
            className={`ps-tab ${tab === 'history' ? 'active' : ''}`}
            onClick={() => {
              setTab('history');
              setErrMsg(null);
            }}
          >
            <History size={13} /> Usage &amp; Receipts ({wallet.transactions.length})
          </button>
          <button
            type="button"
            className={`ps-tab ${tab === 'referrals' ? 'active' : ''}`}
            onClick={() => {
              setTab('referrals');
              setErrMsg(null);
            }}
          >
            <Gift size={13} /> Give ${REFERRAL_BONUS_USD}, Get ${REFERRAL_BONUS_USD}
          </button>
        </div>

        {/* TAB 1: ADD FUNDS */}
        {tab === 'topup' && (
          <>
            {pending3DS ? (
              <div
                style={{
                  border: '1px solid var(--status-amber-bd)',
                  background: 'var(--status-amber-bg)',
                  padding: 16,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 12,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--status-amber-fg)' }}>
                  <ShieldCheck size={17} />
                  <b>3D Secure / SCA Bank Challenge Required</b>
                </div>
                <div style={{ fontSize: 13, lineHeight: 1.45 }}>
                  Your card issuer requires one-step verification for{' '}
                  <b>${pending3DS.amount.toFixed(2)}</b> on{' '}
                  <b>
                    {pending3DS.card.brand} •••• {pending3DS.card.last4}
                  </b>
                  .
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() =>
                      commitTopUpSuccess(
                        pending3DS.amount,
                        pending3DS.card,
                        pending3DS.saveToWallet,
                        pending3DS.idempotencyKey
                      )
                    }
                  >
                    <CheckCircle2 size={14} /> Authorize Bank Challenge →
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      setPending3DS(null);
                      setErrMsg('3D Secure verification was canceled. Your card was not charged.');
                      refreshKey();
                    }}
                  >
                    Cancel Verification
                  </button>
                </div>
              </div>
            ) : (
              <form
                id="ps-billing-topup-form"
                onSubmit={handlePaySubmit}
                style={{ display: 'flex', flexDirection: 'column', gap: 14 }}
              >
                {/* Amount Selection */}
                <div className="field">
                  <label>Select Top-Up Amount ($10.00 – $2,500.00)</label>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                    {PRESET_AMOUNTS.map((amt) => (
                      <button
                        key={amt}
                        type="button"
                        className={`btn btn-sm ${Number(amountInput) === amt ? 'btn-ink' : 'btn-secondary'}`}
                        onClick={() => {
                          setAmountInput(String(amt));
                          setErrMsg(null);
                        }}
                      >
                        ${amt}
                      </button>
                    ))}
                    <div className="input-prefix-wrap" style={{ width: 120 }}>
                      <span className="input-prefix-sym">$</span>
                      <input
                        aria-label="Custom top-up amount"
                        type="number"
                        min={MIN_TOPUP_USD}
                        max={MAX_TOPUP_USD}
                        step="1"
                        className="tnum"
                        value={amountInput}
                        onChange={(e) => {
                          setAmountInput(e.target.value);
                          setErrMsg(null);
                        }}
                      />
                    </div>
                  </div>
                </div>

                {/* Saved Card Picker (if any exist) */}
                {wallet.cards.length > 0 && (
                  <div className="field">
                    <label>Payment Method</label>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {wallet.cards.map((c) => (
                        <label
                          key={c.id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            padding: '8px 10px',
                            border: `1px solid ${selectedCardId === c.id ? 'var(--color-text)' : 'var(--color-divider)'}`,
                            background: selectedCardId === c.id ? 'var(--color-neutral-100)' : '#ffffff',
                            cursor: 'pointer',
                          }}
                        >
                          <span style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
                            <input
                              type="radio"
                              name="ps-pay-card"
                              checked={selectedCardId === c.id}
                              onChange={() => {
                                setSelectedCardId(c.id);
                                setErrMsg(null);
                              }}
                            />
                            <b>{c.brand}</b>
                            <span style={{ fontFamily: 'var(--font-mono)' }}>•••• {c.last4}</span>
                            <span style={{ color: 'var(--color-muted)', fontSize: 12 }}>
                              Exp {String(c.exp_month).padStart(2, '0')}/{String(c.exp_year).slice(-2)}
                            </span>
                          </span>
                          {c.is_default && <span className="ps-pill ps-pill-neutral">Default</span>}
                        </label>
                      ))}
                      <label
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 8,
                          padding: '8px 10px',
                          border: `1px solid ${selectedCardId === 'new' ? 'var(--color-text)' : 'var(--color-divider)'}`,
                          background: selectedCardId === 'new' ? 'var(--color-neutral-100)' : '#ffffff',
                          cursor: 'pointer',
                          fontSize: 13,
                        }}
                      >
                        <input
                          type="radio"
                          name="ps-pay-card"
                          checked={selectedCardId === 'new'}
                          onChange={() => {
                            setSelectedCardId('new');
                            setErrMsg(null);
                          }}
                        />
                        <Plus size={13} /> <b>Use a new credit or debit card</b>
                      </label>
                    </div>
                  </div>
                )}

                {/* New Card Entry Fields */}
                {selectedCardId === 'new' && (
                  <div
                    style={{
                      border: '1px solid var(--color-divider)',
                      background: 'var(--color-neutral-100)',
                      padding: 12,
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 10,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <span className="ps-kicker">Card Details</span>
                      <span className="ps-pill ps-pill-neutral">{cardBrand}</span>
                    </div>

                    <div className="ps-split-2" style={{ gap: 10 }}>
                      <div className="field">
                        <label htmlFor="ps-cc-name">Cardholder Name *</label>
                        <input
                          id="ps-cc-name"
                          className="input"
                          style={{ background: '#ffffff' }}
                          value={cardholder}
                          onChange={(e) => setCardholder(e.target.value)}
                          placeholder="Name on card"
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="ps-cc-num">Card Number *</label>
                        <input
                          id="ps-cc-num"
                          inputMode="numeric"
                          className="input tnum"
                          style={{ background: '#ffffff', fontFamily: 'var(--font-mono)' }}
                          value={cardNumber}
                          onChange={(e) => {
                            setCardNumber(formatCardNumber(e.target.value));
                            setErrMsg(null);
                          }}
                          placeholder="1234 5678 9012 3456"
                        />
                      </div>
                    </div>

                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 10 }}>
                      <div className="field">
                        <label htmlFor="ps-cc-exp">Expiration (MM/YY) *</label>
                        <input
                          id="ps-cc-exp"
                          inputMode="numeric"
                          maxLength={5}
                          className="input tnum"
                          style={{ background: '#ffffff', fontFamily: 'var(--font-mono)' }}
                          value={expiry}
                          onChange={(e) => setExpiry(formatExpiry(e.target.value))}
                          placeholder="MM/YY"
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="ps-cc-cvc">CVV ({cardBrand === 'Amex' ? '4 digits' : '3 digits'}) *</label>
                        <input
                          id="ps-cc-cvc"
                          type="password"
                          inputMode="numeric"
                          maxLength={4}
                          className="input tnum"
                          style={{ background: '#ffffff', fontFamily: 'var(--font-mono)' }}
                          value={cvc}
                          onChange={(e) => setCvc(digitsOnly(e.target.value).slice(0, 4))}
                          placeholder={cardBrand === 'Amex' ? '4 digits' : '3 digits'}
                        />
                      </div>
                      <div className="field">
                        <label htmlFor="ps-cc-zip">Billing ZIP *</label>
                        <input
                          id="ps-cc-zip"
                          className="input tnum"
                          style={{ background: '#ffffff', fontFamily: 'var(--font-mono)' }}
                          value={billingZip}
                          onChange={(e) => setBillingZip(e.target.value)}
                          placeholder="78701"
                        />
                      </div>
                    </div>

                    <label className="checkbox" style={{ fontSize: 12.5 }}>
                      <input
                        type="checkbox"
                        checked={saveCardChecked}
                        onChange={(e) => setSaveCardChecked(e.target.checked)}
                      />
                      <span className="box" />
                      <span>Save masked card (•••• last 4 only; CVV is never stored)</span>
                    </label>

                    {showDevHelpers && (
                      <div style={{ borderTop: '1px dashed var(--color-divider)', paddingTop: 8, display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                        <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--color-muted)' }}>
                          Test scenarios:
                        </span>
                        <button type="button" className="btn btn-ghost btn-sm" style={{ padding: '2px 6px', fontSize: 11 }} onClick={() => applyTestCard('4242424242424242')}>
                          Valid Visa
                        </button>
                        <button type="button" className="btn btn-ghost btn-sm" style={{ padding: '2px 6px', fontSize: 11 }} onClick={() => applyTestCard('4000000000003000')}>
                          3DS Bank Check
                        </button>
                        <button type="button" className="btn btn-ghost btn-sm" style={{ padding: '2px 6px', fontSize: 11 }} onClick={() => applyTestCard('4000000000000002')}>
                          Declined
                        </button>
                        <button type="button" className="btn btn-ghost btn-sm" style={{ padding: '2px 6px', fontSize: 11 }} onClick={() => applyTestCard('4000000000009995')}>
                          Insufficient Funds
                        </button>
                        <button type="button" className="btn btn-ghost btn-sm" style={{ padding: '2px 6px', fontSize: 11 }} onClick={() => applyTestCard('4000000000000019', '00000', '999')}>
                          AVS/CVV Fail
                        </button>
                        <button type="button" className="btn btn-ghost btn-sm" style={{ padding: '2px 6px', fontSize: 11 }} onClick={() => applyTestCard('4000000000000099')}>
                          Network Timeout
                        </button>
                      </div>
                    )}
                  </div>
                )}

                {errMsg && (
                  <div className="ps-alert is-accent" role="alert" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
                    <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <AlertTriangle size={15} /> {errMsg}
                    </span>
                    {errCode === 'timeout' && (
                      <button type="submit" className="btn btn-secondary btn-sm">
                        <RefreshCw size={12} /> Safe Retry
                      </button>
                    )}
                  </div>
                )}
              </form>
            )}
          </>
        )}

        {/* TAB 2: SAVED CARDS & AUTO-RELOAD */}
        {tab === 'cards' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {wallet.cards.length === 0 ? (
              <div className="ps-empty-state">
                <div className="ps-empty-state-icon">
                  <CreditCard size={16} />
                </div>
                <div className="ps-empty-state-title">No saved payment methods</div>
                <div className="ps-empty-state-body">
                  Add a credit or debit card in Add Funds to enable 1-click top-ups and optional auto-reload.
                </div>
                <button type="button" className="btn btn-primary btn-sm" onClick={() => setTab('topup')}>
                  <Plus size={13} /> Add a Card
                </button>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {wallet.cards.map((c) => (
                  <div
                    key={c.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '10px 12px',
                      border: '1px solid var(--color-divider)',
                      background: '#ffffff',
                    }}
                  >
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <b>{c.brand}</b>
                        <span style={{ fontFamily: 'var(--font-mono)' }}>•••• {c.last4}</span>
                        {c.is_default && <span className="ps-pill ps-pill-success">Default</span>}
                      </div>
                      <div style={{ fontSize: 12, color: 'var(--color-muted)', marginTop: 2 }}>
                        {c.cardholder} · Exp {String(c.exp_month).padStart(2, '0')}/{String(c.exp_year).slice(-2)} · ZIP {c.billing_zip}
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 6 }}>
                      {!c.is_default && (
                        <button type="button" className="btn btn-secondary btn-sm" onClick={() => setDefaultCard(c.id)}>
                          Set Default
                        </button>
                      )}
                      <button type="button" className="btn btn-ghost btn-sm" style={{ color: 'var(--status-red-fg)' }} onClick={() => removeCard(c.id)}>
                        <Trash2 size={13} /> Remove
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* Auto-Reload Safeguard */}
            <div style={{ padding: 12, border: '1px solid var(--color-divider)', background: 'var(--color-neutral-100)', display: 'flex', flexDirection: 'column', gap: 10 }}>
              <label className="checkbox" style={{ fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={wallet.auto_reload_enabled}
                  onChange={(e) => toggleAutoReload(e.target.checked)}
                />
                <span className="box" />
                <span>
                  <b>Auto-Reload Protection</b> — top up automatically so long jobs never stall mid-queue
                </span>
              </label>

              {wallet.auto_reload_enabled && (
                <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', paddingLeft: 24, fontSize: 12.5 }}>
                  <span>When balance drops below</span>
                  <select
                    className="input"
                    style={{ width: 95 }}
                    value={wallet.auto_reload_threshold}
                    onChange={(e) => toggleAutoReload(true, Number(e.target.value), wallet.auto_reload_amount)}
                  >
                    <option value={10}>$10</option>
                    <option value={20}>$20</option>
                    <option value={50}>$50</option>
                  </select>
                  <span>add</span>
                  <select
                    className="input"
                    style={{ width: 95 }}
                    value={wallet.auto_reload_amount}
                    onChange={(e) => toggleAutoReload(true, wallet.auto_reload_threshold, Number(e.target.value))}
                  >
                    <option value={25}>$25</option>
                    <option value={50}>$50</option>
                    <option value={100}>$100</option>
                  </select>
                </div>
              )}

              {errMsg && <div className="ps-alert is-accent">{errMsg}</div>}
            </div>
          </div>
        )}

        {/* TAB 3: RECEIPTS & USAGE LEDGER */}
        {tab === 'history' && (
          <div className="ps-table-wrap" style={{ maxHeight: 280, overflow: 'auto', border: '1px solid var(--color-divider)' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Description</th>
                  <th>Status</th>
                  <th style={{ textAlign: 'right' }}>Amount</th>
                  <th style={{ textAlign: 'right' }}>Balance</th>
                </tr>
              </thead>
              <tbody>
                {wallet.transactions.map((tx) => (
                  <tr key={tx.id}>
                    <td className="nowrap" style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                      {tx.ts.slice(0, 10)}
                    </td>
                    <td style={{ fontSize: 12.5 }}>
                      <b>{tx.description}</b>
                      {tx.descriptor && (
                        <div style={{ fontSize: 11, color: 'var(--color-muted)' }}>
                          Statement: {tx.descriptor}
                        </div>
                      )}
                    </td>
                    <td className="nowrap">
                      <StatusLabel
                        tone={tx.status === 'succeeded' ? 'success' : tx.status === 'declined' ? 'danger' : 'warning'}
                        label={tx.status}
                      />
                    </td>
                    <td
                      className="nowrap tnum"
                      style={{
                        textAlign: 'right',
                        fontWeight: 700,
                        color: tx.amount >= 0 ? 'var(--status-green-fg)' : 'var(--color-text)',
                      }}
                    >
                      {tx.amount >= 0 ? `+$${tx.amount.toFixed(2)}` : `-$${Math.abs(tx.amount).toFixed(2)}`}
                    </td>
                    <td className="nowrap tnum" style={{ textAlign: 'right' }}>
                      ${tx.balance_after.toFixed(2)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* TAB 4: QUIET REFERRAL LOOP (GIVE $25, GET $25) */}
        {tab === 'referrals' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div
              style={{
                border: '1px solid var(--status-green-bd)',
                background: 'var(--status-green-bg)',
                padding: 14,
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                <span className="ps-kicker" style={{ color: 'var(--status-green-fg)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <Gift size={14} /> Give ${REFERRAL_BONUS_USD}.00, Get ${REFERRAL_BONUS_USD}.00 Usage
                </span>
                <span className="ps-pill ps-pill-success">Anonymous Link · Zero Name Attached</span>
              </div>
              <div style={{ fontSize: 12.5, lineHeight: 1.48 }}>
                Share your private invite link in a DM. When a colleague signs up on their own PC with a verified phone number, they get <b>$125.00</b> starter usage and you receive <b>+$25.00</b> automatically.
              </div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 2 }}>
                <input
                  readOnly
                  className="input tnum"
                  style={{ background: '#ffffff', fontFamily: 'var(--font-mono)', fontSize: 12, flex: 1 }}
                  value={privateInviteUrl}
                />
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => {
                    navigator.clipboard?.writeText(privateInviteUrl);
                    onToast?.(`Copied anonymous referral link (${referralCode}).`);
                  }}
                >
                  <Copy size={13} /> Copy Private Link
                </button>
              </div>
            </div>

            <div className="ps-split-3" style={{ gap: 10 }}>
              <div className="ps-kpi-cell" style={{ padding: '10px 12px' }}>
                <span className="ps-kicker">Your Invite Code</span>
                <span style={{ fontFamily: 'var(--font-mono)', fontSize: 16, fontWeight: 800, marginTop: 4 }}>
                  {referralCode}
                </span>
              </div>
              <div className="ps-kpi-cell" style={{ padding: '10px 12px' }}>
                <span className="ps-kicker">Peers Credited</span>
                <span className="tnum" style={{ fontSize: 18, fontWeight: 800, marginTop: 4 }}>
                  {activeAccount?.referral_count ?? 0}
                </span>
              </div>
              <div className="ps-kpi-cell" style={{ padding: '10px 12px' }}>
                <span className="ps-kicker">Credits Earned</span>
                <span className="tnum" style={{ fontSize: 18, fontWeight: 800, color: 'var(--status-green-fg)', marginTop: 4 }}>
                  +${(activeAccount?.referral_credits ?? 0).toFixed(2)}
                </span>
              </div>
            </div>

            <div style={{ padding: '10px 12px', background: 'var(--color-neutral-100)', border: '1px solid var(--color-divider)', fontSize: 12, color: 'var(--color-muted)', lineHeight: 1.45 }}>
              <b>Anti-Fraud Protection:</b> Maximum <b>{MAX_ACCOUNTS_PER_PC} accounts</b> can be registered on one computer (<b>{deviceSec.registrations.length}/{MAX_ACCOUNTS_PER_PC}</b> used on this PC). Referral bonuses require a separate device and unique phone number — never shared or synced publicly.
            </div>
          </div>
        )}
      </div>
    </Dialog>
  );
};
