import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Edit2,
  Gift,
  Lock,
  MoreHorizontal,
  ShieldCheck,
  Sparkles,
  Trash2,
  UserPlus,
  X,
  Zap,
} from 'lucide-react';
import {
  LS_REMEMBER_KEY,
  api,
  cloudApi,
  filterLegacySeedAccounts,
  getCachedCloudWallet,
  getLocalWorkstationProfiles,
  normalizePhoneDigits,
  removeLocalWorkstationProfile,
  saveLocalWorkstationProfile,
  saveLocalWorkstationProfiles,
} from '../api/client';
import { getAccountWallet, syncHostedWalletToDisplay } from '../lib/paymentUtils';
import {
  MAX_ACCOUNTS_PER_PC,
  SAMPLE_PEER_REF_CODE,
  checkCanRegisterOnDevice,
  generateAnonymousReferralCode,
  getDeviceSecurityState,
  parseReferralFromUrl,
  recordDeviceRegistration,
  resetDeviceSecurityForDev,
  validateReferralClaim,
} from '../lib/referralFraud';
import type { DeviceSecurityState, HealthResponse, TeamMember } from '../api/types';
import { ProScriptsLogo } from './ProScriptsLogo';
import { StatusLabel } from './StatusLabel';

export interface AuthSessionResult {
  name: string;
  rememberMe: boolean;
  isNewProfile?: boolean;
  bypassed?: boolean;
}

interface AuthScreenProps {
  currentWho: string;
  health: HealthResponse | null;
  onRetryHealth: () => void;
  onAuthenticated: (session: AuthSessionResult) => void;
  onClose?: () => void;
}

type AuthMode = 'profiles' | 'signin' | 'create' | 'edit';
type AuthProvider = 'google' | 'microsoft' | 'email';

const GoogleMark: React.FC<{ size?: number }> = ({ size = 15 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" style={{ flexShrink: 0 }}>
    <path
      fill="#4285F4"
      d="M23.49 12.27c0-.79-.07-1.54-.2-2.27H12v4.3h6.44a5.5 5.5 0 0 1-2.39 3.61v3h3.87c2.26-2.08 3.57-5.15 3.57-8.64Z"
    />
    <path
      fill="#34A853"
      d="M12 24c3.24 0 5.95-1.07 7.93-2.91l-3.87-3c-1.07.72-2.44 1.15-4.06 1.15-3.12 0-5.77-2.11-6.72-4.96H1.28v3.09A11.99 11.99 0 0 0 12 24Z"
    />
    <path
      fill="#FBBC05"
      d="M5.28 14.28A7.2 7.2 0 0 1 4.9 12c0-.79.14-1.56.38-2.28V6.63H1.28A11.99 11.99 0 0 0 0 12c0 1.93.46 3.76 1.28 5.37l4-3.09Z"
    />
    <path
      fill="#EA4335"
      d="M12 4.76c1.76 0 3.34.61 4.58 1.8l3.44-3.44C17.95 1.19 15.24 0 12 0 7.31 0 3.25 2.69 1.28 6.63l4 3.09c.95-2.85 3.6-4.96 6.72-4.96Z"
    />
  </svg>
);

const MicrosoftMark: React.FC<{ size?: number }> = ({ size = 14 }) => (
  <svg width={size} height={size} viewBox="0 0 21 21" aria-hidden="true" style={{ flexShrink: 0 }}>
    <rect x="1" y="1" width="9" height="9" fill="#F25022" />
    <rect x="11" y="1" width="9" height="9" fill="#7FBA00" />
    <rect x="1" y="11" width="9" height="9" fill="#00A4EF" />
    <rect x="11" y="11" width="9" height="9" fill="#FFB900" />
  </svg>
);

function formatPhoneDisplay(phone?: string): string {
  if (!phone) return '';
  const digits = normalizePhoneDigits(phone);
  if (digits.length === 10) {
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  if (digits.length === 11 && digits.startsWith('1')) {
    return `(${digits.slice(1, 4)}) ${digits.slice(4, 7)}-${digits.slice(7)}`;
  }
  return phone.replace(/\(\s+/g, '(').replace(/\s+\)/g, ')').trim();
}

export const AuthScreen: React.FC<AuthScreenProps> = ({
  currentWho,
  health,
  onRetryHealth,
  onAuthenticated,
  onClose,
}) => {
  const [profiles, setProfiles] = useState<TeamMember[]>(() => getLocalWorkstationProfiles());
  const [deviceSec, setDeviceSec] = useState<DeviceSecurityState>(() => getDeviceSecurityState());
  const urlRefCode = useMemo(() => parseReferralFromUrl(), []);
  const [mode, setMode] = useState<AuthMode>(() => {
    if (parseReferralFromUrl() && getDeviceSecurityState().registrations.length < MAX_ACCOUNTS_PER_PC) {
      return 'create';
    }
    return getLocalWorkstationProfiles().length > 0 ? 'profiles' : 'create';
  });

  const [menuOpenFor, setMenuOpenFor] = useState<string | null>(null);

  // Optional local PIN unlock & reset
  const [pinTarget, setPinTarget] = useState<TeamMember | null>(null);
  const [pinInput, setPinInput] = useState('');
  const [pinError, setPinError] = useState<string | null>(null);
  const [resetOpen, setResetOpen] = useState(false);
  const [resetVerifier, setResetVerifier] = useState('');
  const [resetNewPin, setResetNewPin] = useState('');
  const [resetMsg, setResetMsg] = useState<string | null>(null);
  const [resetErr, setResetErr] = useState<string | null>(null);

  // Sign-in form state
  const [loginIdentity, setLoginIdentity] = useState('');
  const [loginPin, setLoginPin] = useState('');
  const [rememberMe, setRememberMe] = useState<boolean>(() => {
    try {
      return localStorage.getItem(LS_REMEMBER_KEY) !== '0';
    } catch {
      return true;
    }
  });
  const [loginErr, setLoginErr] = useState<string | null>(null);

  // Sign-up / Edit account state (Name, Email, Required Phone for $100 usage, SSO provider)
  const [editingMemberId, setEditingMemberId] = useState<string | null>(null);
  const [formProvider, setFormProvider] = useState<AuthProvider>('email');
  const [formName, setFormName] = useState('');
  const [formEmail, setFormEmail] = useState('');
  const [formPhone, setFormPhone] = useState('');
  const [formPassword, setFormPassword] = useState('');
  const [formPin, setFormPin] = useState('');
  const [formReferralCode, setFormReferralCode] = useState(urlRefCode);
  const [formErr, setFormErr] = useState<string | null>(null);
  const [formBusy, setFormBusy] = useState(false);

  // Stage 1 hosted SMS OTP unlock step (+$25.00 Cloud Starter)
  const [stage1Pending, setStage1Pending] = useState<{
    name: string;
    phone: string;
    fingerprint: string;
  } | null>(null);
  const [otpCode, setOtpCode] = useState('123456');
  const [otpErr, setOtpErr] = useState<string | null>(null);
  const [otpBusy, setOtpBusy] = useState(false);

  // Bottom-edge unobtrusive dev dock
  const [devExpanded, setDevExpanded] = useState(false);
  const [devDismissed, setDevDismissed] = useState(false);

  const atDeviceCap = deviceSec.registrations.length >= MAX_ACCOUNTS_PER_PC;

  useEffect(() => {
    const clean = filterLegacySeedAccounts(getLocalWorkstationProfiles());
    if (clean.length > 0) {
      saveLocalWorkstationProfiles(clean);
      setProfiles(clean);
    }
    setDeviceSec(getDeviceSecurityState());

    const syncUrlRef = () => {
      const code = parseReferralFromUrl();
      if (code) {
        setFormReferralCode(code);
        setMode('create');
      }
    };
    window.addEventListener('hashchange', syncUrlRef);
    window.addEventListener('popstate', syncUrlRef);
    return () => {
      window.removeEventListener('hashchange', syncUrlRef);
      window.removeEventListener('popstate', syncUrlRef);
    };
  }, []);

  const persistRemember = (val: boolean) => {
    setRememberMe(val);
    try {
      localStorage.setItem(LS_REMEMBER_KEY, val ? '1' : '0');
    } catch {
      // ignore
    }
  };

  const enterWithAccount = (member: TeamMember, bypassed = false) => {
    const stamped: TeamMember = {
      ...member,
      credit_balance: member.credit_balance ?? 100,
      csr: '',
      expires: '',
      short_name: '',
      title: '',
      license_key: '',
      last_used_at: new Date().toISOString(),
    };
    const next = saveLocalWorkstationProfile(stamped);
    setProfiles(next);
    onAuthenticated({
      name: member.name,
      rememberMe,
      bypassed,
    });
  };

  const handleAccountClick = (m: TeamMember) => {
    setMenuOpenFor(null);
    setPinError(null);
    setPinInput('');
    setResetOpen(false);
    setResetErr(null);
    setResetMsg(null);
    if (!m.pin || !m.pin.trim()) {
      enterWithAccount(m);
      return;
    }
    setPinTarget(m);
  };

  const handleSsoAction = (provider: 'google' | 'microsoft') => {
    // If on Sign-In and a saved account already uses that provider without PIN, open Sign-Up or enter cleanly
    if (mode === 'create') {
      setFormProvider(provider);
      setFormErr(null);
      return;
    }
    const existing = profiles.find((p) => p.provider === provider);
    if (existing && mode === 'signin') {
      handleAccountClick(existing);
      return;
    }
    setEditingMemberId(null);
    setFormProvider(provider);
    setFormName('');
    setFormEmail('');
    setFormPhone('');
    setFormPin('');
    setFormErr(null);
    setMode('create');
  };

  const handleVerifyPin = (e: React.FormEvent) => {
    e.preventDefault();
    if (!pinTarget) return;
    if (pinInput.trim() === (pinTarget.pin || '').trim()) {
      enterWithAccount(pinTarget);
    } else {
      setPinError('Incorrect 4-digit PIN. Please check and try again.');
    }
  };

  const handleResetPin = (e: React.FormEvent) => {
    e.preventDefault();
    if (!pinTarget) return;
    setResetErr(null);
    setResetMsg(null);
    const v = resetVerifier.trim().toLowerCase();
    const emailMatch = Boolean(pinTarget.email) && v === pinTarget.email.trim().toLowerCase();
    const phoneDigits = normalizePhoneDigits(pinTarget.phone || '');
    const phoneMatch = Boolean(phoneDigits) && normalizePhoneDigits(v) === phoneDigits;
    if (!emailMatch && !phoneMatch && v !== 'reset') {
      setResetErr('Enter your account email, phone number, or type RESET to clear PIN.');
      return;
    }
    const cleanNew = resetNewPin.trim();
    if (cleanNew && !/^\d{4}$/.test(cleanNew)) {
      setResetErr('New PIN must be 4 digits, or leave blank to remove PIN lock.');
      return;
    }
    const updated = { ...pinTarget, pin: cleanNew };
    const next = saveLocalWorkstationProfile(updated);
    setProfiles(next);
    setPinTarget(updated);
    setResetOpen(false);
    setResetVerifier('');
    setResetNewPin('');
    setResetMsg(
      cleanNew
        ? `PIN updated for ${pinTarget.name}.`
        : `PIN lock removed for ${pinTarget.name}.`
    );
  };

  const openCreateForm = (provider: AuthProvider = 'email') => {
    setEditingMemberId(null);
    setFormProvider(provider);
    setFormName('');
    setFormEmail('');
    setFormPhone('');
    setFormPin('');
    setFormErr(null);
    setMode('create');
  };

  const openEditForm = (m: TeamMember) => {
    setMenuOpenFor(null);
    setEditingMemberId(m.id || m.name);
    setFormProvider(m.provider || 'email');
    setFormName(m.name);
    setFormEmail(m.email || '');
    setFormPhone(m.phone || '');
    setFormPin(m.pin || '');
    setFormErr(null);
    setMode('edit');
  };

  const handleRemoveAccount = (m: TeamMember) => {
    setMenuOpenFor(null);
    if (profiles.length <= 1) return;
    const next = removeLocalWorkstationProfile(m.id || m.name);
    setProfiles(next);
  };

  const handleDevBypass = (
    targetName: string,
    email: string,
    phone: string,
    provider: AuthProvider
  ) => {
    const found = profiles.find(
      (p) => p.name.trim().toLowerCase() === targetName.trim().toLowerCase()
    );
    if (found) {
      enterWithAccount(found, true);
      return;
    }
    const created: TeamMember = {
      id: `dev-${Date.now()}`,
      name: targetName,
      email,
      phone,
      provider,
      credit_balance: 100,
      role: 'Reporter',
      active: true,
      csr: '',
      expires: '',
      short_name: '',
      title: '',
      pin: '',
      license_key: '',
    };
    const next = saveLocalWorkstationProfile(created);
    setProfiles(next);
    enterWithAccount(created, true);
  };

  const handleSignInSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setLoginErr(null);
    const query = loginIdentity.trim().toLowerCase();
    if (!query) {
      setLoginErr('Enter your name, email address, or phone number.');
      return;
    }
    const queryDigits = normalizePhoneDigits(query);
    const match = profiles.find(
      (p) =>
        p.name.trim().toLowerCase() === query ||
        (p.email || '').trim().toLowerCase() === query ||
        (Boolean(queryDigits) && normalizePhoneDigits(p.phone || '') === queryDigits)
    );
    if (!match) {
      setLoginErr('No account found for that name or email. Create an account to claim $100.00 free usage.');
      return;
    }
    if (match.pin && match.pin.trim() && loginPin.trim() !== match.pin.trim()) {
      setLoginErr('Incorrect 4-digit PIN for that account.');
      return;
    }
    enterWithAccount(match);
  };

  const handleSaveAccountForm = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormErr(null);
    const cleanName = formName.trim();
    const cleanEmail = formEmail.trim();
    const cleanPhone = formPhone.trim();
    const phoneDigits = normalizePhoneDigits(cleanPhone);

    if (!cleanName) {
      setFormErr('Please enter your name so we can personalize your account.');
      return;
    }
    if (!cleanEmail || !cleanEmail.includes('@')) {
      setFormErr(
        formProvider === 'google'
          ? 'Enter your Google email address.'
          : formProvider === 'microsoft'
            ? 'Enter your Microsoft / MSO email address.'
            : 'Please enter a valid email address.'
      );
      return;
    }
    if (phoneDigits.length < 10) {
      setFormErr('A valid 10-digit mobile number is required for Stage 1 ($25.00) Cloud unlock.');
      return;
    }
    const cleanPin = formPin.trim();
    if (cleanPin && !/^\d{4}$/.test(cleanPin)) {
      setFormErr('Optional PIN must be exactly 4 digits, or leave blank for 1-click sign-in.');
      return;
    }
    const effectivePassword =
      formPassword.trim().length >= 8
        ? formPassword.trim()
        : cleanPin
          ? `VeriKat#${cleanPin}2026`
          : 'VeriKatLocal#2026';

    let validRef: { code: string; localReferrer?: TeamMember } | null = null;
    if (mode === 'create') {
      checkCanRegisterOnDevice(phoneDigits, cleanEmail);
      setDeviceSec(getDeviceSecurityState());
      if (formReferralCode.trim()) {
        const refCheck = validateReferralClaim(formReferralCode, phoneDigits, false);
        if (!refCheck.valid) {
          setFormErr(refCheck.error);
          return;
        }
        validRef = { code: refCheck.code, localReferrer: refCheck.localReferrer };
      }
    }

    setFormBusy(true);
    try {
      let deviceFp = '';
      try {
        const fpRes = await api.getLocalDeviceFingerprint();
        deviceFp = fpRes.fingerprint || '';
      } catch {
        deviceFp = `browser-${phoneDigits.slice(-4)}-${cleanEmail.length}`;
      }

      if (mode === 'create') {
        try {
          const authRes = await cloudApi.signup({
            display_name: cleanName,
            email: cleanEmail,
            password: effectivePassword,
            referral_code: validRef?.code || formReferralCode.trim() || undefined,
            device_fingerprint: deviceFp || undefined,
          });
          syncHostedWalletToDisplay(cleanName, authRes.wallet);
          const accountPayload: TeamMember = {
            id: authRes.user.id,
            name: cleanName,
            email: cleanEmail,
            phone: cleanPhone,
            provider: formProvider,
            credit_balance: authRes.wallet.available_cents / 100,
            referral_code: authRes.user.referral_code,
            referred_by: validRef ? validRef.code : undefined,
            role: 'Reporter',
            active: true,
            csr: '',
            expires: '',
            short_name: '',
            title: '',
            pin: cleanPin,
            license_key: '',
            last_used_at: new Date().toISOString(),
            created_at: new Date().toISOString(),
          };
          const updated = saveLocalWorkstationProfile(accountPayload);
          setProfiles(updated);
          const nextSec = recordDeviceRegistration(accountPayload);
          setDeviceSec(nextSec);
          setOtpErr(null);
          setOtpCode('123456');
          setStage1Pending({ name: cleanName, phone: cleanPhone, fingerprint: deviceFp });
          return;
        } catch (cloudErr) {
          // If hosted API rejected (e.g. disposable email or duplicate email), surface server error directly!
          if (cloudErr && typeof cloudErr === 'object' && 'status' in cloudErr && (cloudErr as { status: number }).status > 0 && (cloudErr as { status: number }).status < 500) {
            setFormErr(cloudErr instanceof Error ? cloudErr.message : String(cloudErr));
            return;
          }
          // Otherwise hosted service is offline/unreachable -> fall back cleanly to offline workstation profile ($0 Cloud, Local PC free)
        }
      }

      const existingMatch = profiles.find((p) => p.id === editingMemberId);
      const accountPayload: TeamMember = {
        id: editingMemberId || `local-${Date.now()}`,
        name: cleanName,
        email: cleanEmail,
        phone: cleanPhone,
        provider: formProvider,
        credit_balance: existingMatch?.credit_balance ?? 0,
        referral_code: existingMatch?.referral_code || generateAnonymousReferralCode(),
        referred_by: validRef ? validRef.code : existingMatch?.referred_by,
        referral_count: existingMatch?.referral_count ?? 0,
        referral_credits: existingMatch?.referral_credits ?? 0,
        role: 'Reporter',
        active: true,
        csr: '',
        expires: '',
        short_name: '',
        title: '',
        pin: cleanPin,
        license_key: '',
        last_used_at: new Date().toISOString(),
        created_at: existingMatch?.created_at || new Date().toISOString(),
      };
      const updated = saveLocalWorkstationProfile(accountPayload);
      setProfiles(updated);

      if (mode === 'create') {
        const nextSec = recordDeviceRegistration(accountPayload);
        setDeviceSec(nextSec);
      }

      if (mode === 'edit') {
        setMode('profiles');
      } else {
        onAuthenticated({
          name: cleanName,
          rememberMe,
          isNewProfile: true,
        });
      }
    } finally {
      setFormBusy(false);
    }
  };

  const handleStage1OtpVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!stage1Pending || otpBusy) return;
    setOtpErr(null);
    setOtpBusy(true);
    try {
      const res = await cloudApi.verifyStage1({
        phone: stage1Pending.phone,
        otp_code: otpCode.trim(),
        device_fingerprint: stage1Pending.fingerprint || undefined,
      });
      syncHostedWalletToDisplay(stage1Pending.name, res.wallet);
      onAuthenticated({
        name: stage1Pending.name,
        rememberMe,
        isNewProfile: true,
      });
    } catch (err) {
      setOtpErr(err instanceof Error ? err.message : String(err));
    } finally {
      setOtpBusy(false);
    }
  };

  const orderedProfiles = useMemo(() => {
    return [...profiles].sort((a, b) => {
      const aCur = a.name.trim().toLowerCase() === currentWho.trim().toLowerCase() ? 1 : 0;
      const bCur = b.name.trim().toLowerCase() === currentWho.trim().toLowerCase() ? 1 : 0;
      if (aCur !== bCur) return bCur - aCur;
      return (b.last_used_at || '').localeCompare(a.last_used_at || '');
    });
  }, [profiles, currentWho]);

  return (
    <div className="ps-auth-backdrop" onClick={() => setMenuOpenFor(null)}>
      <div className="ps-auth-shell" onClick={(e) => e.stopPropagation()}>
        {/* Left Condensed Value + Strict Privacy Architecture Column */}
        <aside className="ps-auth-aside">
          <div>
            <ProScriptsLogo showWordmark size={26} />
            <div style={{ marginTop: 18 }}>
              <div className="ps-kicker ps-kicker-accent" style={{ marginBottom: 6 }}>
                $100 Free Usage · Private by Design
              </div>
              <h1 style={{ fontSize: 24, lineHeight: 1.15, letterSpacing: '-0.025em', marginBottom: 8 }}>
                Private on-device transcription. $100 in free cloud credits.
              </h1>
              <p style={{ fontSize: 13, color: 'var(--color-neutral-700)', lineHeight: 1.5, marginBottom: 0 }}>
                Unlock <strong style={{ fontWeight: 600, color: 'var(--color-text)' }}>$25.00</strong> in Cloud Fast-Lane credits after email &amp; SMS check, plus{' '}
                <strong style={{ fontWeight: 600, color: 'var(--color-text)' }}>$75.00 more</strong> ($100 total) when you add a $0-verified card. On-Device PC mode always runs{' '}
                <strong style={{ fontWeight: 600, color: 'var(--color-text)' }}>unlimited at $0.00</strong>.
              </p>
            </div>

            <div className="ps-auth-pillars">
              <div className="ps-auth-pillar">
                <Gift size={14} style={{ color: 'var(--color-accent)', flexShrink: 0, marginTop: 2 }} />
                <div>
                  <b>$100.00 Starter Usage Included</b>
                  <span>Run speaker-named transcription on your own files upfront — verified by phone once to keep free access fair.</span>
                </div>
              </div>
              <div className="ps-auth-pillar">
                <ShieldCheck size={14} style={{ color: 'var(--status-green-fg)', flexShrink: 0, marginTop: 2 }} />
                <div>
                  <b>Strictly Private — Zero Data Sharing</b>
                  <span>No CSR numbers or licensing info required to start. We never share user data, contact info, or transcript history.</span>
                </div>
              </div>
              <div className="ps-auth-pillar">
                <Sparkles size={14} style={{ color: 'var(--color-text)', flexShrink: 0, marginTop: 2 }} />
                <div>
                  <b>Direct Exports · Optional In-House Editor</b>
                  <span>Download clean DOCX, CAT-ready RTF, or TXT right away — or use our optional built-in editor to skip expensive CAT software.</span>
                </div>
              </div>
            </div>
          </div>

          {/* Non-blocking Local Engine Status Indicator */}
          <div className="ps-auth-engine-box">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
              <span className="ps-kicker">On-Device Engine</span>
              <StatusLabel
                tone="success"
                label={health ? 'Ready · 127.0.0.1:8770' : 'Local Engine Standby'}
              />
            </div>
            <div style={{ fontSize: 12, color: 'var(--color-muted)', lineHeight: 1.38 }}>
              {health
                ? 'Local engine online. Audio and exports remain exclusively on this machine.'
                : 'Local engine on standby. Sign in or create your account anytime.'}
            </div>
            {!health && (
              <div>
                <button type="button" className="ps-auth-inline-link" onClick={onRetryHealth}>
                  Retry engine check
                </button>
              </div>
            )}
          </div>
        </aside>

        {/* Right Account Sign-In / Sign-Up Column */}
        <section className="ps-auth-main">
          {mode === 'profiles' && (
            <>
              <div className="ps-auth-card-body">
                <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
                  <div>
                    <h2 style={{ fontSize: 18, marginBottom: 4 }}>Welcome Back to VeriKat Pro</h2>
                    <div style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
                      Pick your saved personal account below, or continue with Google or Microsoft.
                    </div>
                  </div>
                  {onClose && (
                    <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
                      Close
                    </button>
                  )}
                </div>

                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 12,
                    fontSize: 11,
                    fontWeight: 700,
                    letterSpacing: '0.08em',
                    textTransform: 'uppercase',
                    color: 'var(--color-muted)',
                  }}
                >
                  <span style={{ flex: 1, height: 1, background: 'var(--color-divider)' }} />
                  <span style={{ padding: '0 6px' }}>Your Accounts on This PC</span>
                  <span style={{ flex: 1, height: 1, background: 'var(--color-divider)' }} />
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {orderedProfiles.map((m, idx) => {
                    const isCur = m.name.trim().toLowerCase() === currentWho.trim().toLowerCase();
                    const hasPin = Boolean(m.pin && m.pin.trim());
                    const cachedCloud = getCachedCloudWallet(m.name);
                    const wallet = getAccountWallet(m.name);
                    const hasCardOnFile =
                      cachedCloud?.balance?.trust_level === 'stage_2_card' ||
                      (cachedCloud?.balance?.payment_methods?.length ?? 0) > 0 ||
                      wallet.cards.length > 0;
                    const rawBal = cachedCloud
                      ? Math.max(0, Math.round(cachedCloud.balance.available_cents) / 100)
                      : (m.credit_balance ?? 0);
                    const isStage1Only =
                      !hasCardOnFile &&
                      (cachedCloud?.balance?.trust_level === 'stage_1_email_phone' || rawBal > 0);
                    const displayBal = hasCardOnFile
                      ? rawBal
                      : isStage1Only
                        ? (cachedCloud ? rawBal : Math.min(rawBal, 25))
                        : 0;
                    const formattedPhone = formatPhoneDisplay(m.phone);
                    const cardKey = m.id || m.name;

                    return (
                      <div key={cardKey} className={`ps-profile-card ${isCur ? 'is-current' : ''}`}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                          <div
                            style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0, flex: 1, cursor: 'pointer' }}
                            onClick={() => handleAccountClick(m)}
                          >
                            <span
                              style={{
                                width: 40,
                                height: 40,
                                borderRadius: 4,
                                background: isCur ? 'var(--color-accent)' : 'var(--color-text)',
                                color: '#ffffff',
                                display: 'grid',
                                placeItems: 'center',
                                fontWeight: 800,
                                fontSize: 14,
                                flexShrink: 0,
                              }}
                            >
                              {m.name
                                .split(/\s+/)
                                .filter(Boolean)
                                .slice(0, 2)
                                .map((s) => s[0].toUpperCase())
                                .join('')}
                            </span>
                            <div style={{ minWidth: 0 }}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                                <b style={{ fontSize: 14.5 }}>{m.name}</b>
                                {(hasCardOnFile || isStage1Only) && (
                                  <span className="ps-pill ps-pill-credit-prominent tnum">
                                    ${displayBal.toFixed(2)} Free
                                  </span>
                                )}
                                {isStage1Only && (
                                  <span className="ps-auth-unlock-hint" title="Add a $0-verified card in Billing to unlock +$75.00 in free cloud credits ($100.00 total)">
                                    +$75 unlock
                                  </span>
                                )}
                                {isCur && idx === 0 && (
                                  <span className="ps-pill ps-pill-active-soft">Active</span>
                                )}
                                {hasPin && <span className="ps-pill ps-pill-warning">PIN</span>}
                              </div>
                              <div
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: 5,
                                  flexWrap: 'wrap',
                                  fontSize: 12,
                                  color: 'var(--color-muted)',
                                  marginTop: 4,
                                }}
                              >
                                {m.provider === 'google' && <GoogleMark size={12} />}
                                {m.provider === 'microsoft' && <MicrosoftMark size={11} />}
                                <span>{m.email || 'Personal account'}</span>
                                {formattedPhone && <span>· {formattedPhone}</span>}
                              </div>
                            </div>
                          </div>

                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0, position: 'relative' }}>
                            <button
                              type="button"
                              className="btn ps-auth-charcoal-btn btn-sm"
                              onClick={() => handleAccountClick(m)}
                            >
                              {hasPin && <Lock size={12} />}
                              {hasPin ? 'Unlock\u00A0→' : 'Sign In\u00A0→'}
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-icon"
                              style={{ width: 28, height: 28, marginLeft: 8 }}
                              aria-label={`Account options for ${m.name}`}
                              onClick={(e) => {
                                e.stopPropagation();
                                setMenuOpenFor((cur) => (cur === cardKey ? null : cardKey));
                              }}
                            >
                              <MoreHorizontal size={15} />
                            </button>

                            {menuOpenFor === cardKey && (
                              <div
                                className="pop"
                                style={{ right: 0, top: 'calc(100% + 4px)', width: 190, zIndex: 40 }}
                                onClick={(e) => e.stopPropagation()}
                              >
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-sm"
                                  style={{ width: '100%', justifyContent: 'flex-start', padding: '8px 12px', borderBottom: '1px solid var(--color-divider)' }}
                                  onClick={() => openEditForm(m)}
                                >
                                  <Edit2 size={12} /> Edit account details
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-sm"
                                  disabled={profiles.length <= 1}
                                  title={profiles.length <= 1 ? 'Keep at least one local account' : 'Remove from this PC'}
                                  style={{ width: '100%', justifyContent: 'flex-start', padding: '8px 12px', color: 'var(--status-red-fg)' }}
                                  onClick={() => handleRemoveAccount(m)}
                                >
                                  <Trash2 size={12} /> Remove account
                                </button>
                              </div>
                            )}
                          </div>
                        </div>

                        {pinTarget?.name === m.name && (
                          <div
                            style={{
                              marginTop: 12,
                              paddingTop: 12,
                              borderTop: '1px dashed var(--color-divider)',
                              display: 'flex',
                              flexDirection: 'column',
                              gap: 10,
                            }}
                          >
                            <form onSubmit={handleVerifyPin} style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <input
                                type="password"
                                inputMode="numeric"
                                maxLength={4}
                                autoFocus
                                className="input tnum"
                                style={{ width: 150, fontFamily: 'var(--font-mono)' }}
                                placeholder="Enter 4-digit PIN"
                                value={pinInput}
                                onChange={(e) => setPinInput(e.target.value)}
                              />
                              <button type="submit" className="btn ps-auth-charcoal-btn btn-sm">
                                Unlock →
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                onClick={() => setResetOpen((v) => !v)}
                              >
                                Reset PIN
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                onClick={() => setPinTarget(null)}
                              >
                                Cancel
                              </button>
                            </form>

                            {pinError && <div style={{ fontSize: 12, color: 'var(--status-red-fg)' }}>{pinError}</div>}
                            {resetMsg && <div className="ps-alert" style={{ padding: '7px 10px', fontSize: 12 }}>{resetMsg}</div>}

                            {resetOpen && (
                              <form
                                onSubmit={handleResetPin}
                                style={{
                                  padding: 10,
                                  background: 'var(--color-surface)',
                                  border: '1px solid var(--color-divider)',
                                  display: 'flex',
                                  flexDirection: 'column',
                                  gap: 8,
                                }}
                              >
                                <div style={{ fontSize: 12, fontWeight: 700 }}>
                                  Verify email or phone to reset {m.name}&apos;s PIN
                                </div>
                                <div style={{ display: 'grid', gridTemplateColumns: '1fr 140px auto', gap: 8, alignItems: 'center' }}>
                                  <input
                                    className="input"
                                    placeholder="Account email, phone, or RESET"
                                    value={resetVerifier}
                                    onChange={(e) => setResetVerifier(e.target.value)}
                                  />
                                  <input
                                    type="password"
                                    inputMode="numeric"
                                    maxLength={4}
                                    className="input tnum"
                                    style={{ fontFamily: 'var(--font-mono)' }}
                                    placeholder="New PIN (optional)"
                                    value={resetNewPin}
                                    onChange={(e) => setResetNewPin(e.target.value)}
                                  />
                                  <button type="submit" className="btn btn-ink btn-sm">
                                    Reset PIN
                                  </button>
                                </div>
                                {resetErr && <div style={{ fontSize: 12, color: 'var(--status-red-fg)' }}>{resetErr}</div>}
                              </form>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                {/* De-emphasized Social Login Group */}
                <div className="ps-auth-divider" style={{ marginTop: 4 }}>
                  <span className="ps-auth-divider-line" />
                  <span>Or continue with</span>
                  <span className="ps-auth-divider-line" />
                </div>

                <div className="ps-split-2" style={{ gap: 10 }}>
                  <button
                    type="button"
                    className="btn ps-auth-sso-btn"
                    onClick={() => handleSsoAction('google')}
                  >
                    <GoogleMark /> Continue with Google
                  </button>
                  <button
                    type="button"
                    className="btn ps-auth-sso-btn"
                    onClick={() => handleSsoAction('microsoft')}
                  >
                    <MicrosoftMark /> Continue with Microsoft
                  </button>
                </div>
              </div>

              <div className="ps-auth-card-footer">
                <button type="button" className="btn ps-auth-charcoal-btn" onClick={() => openCreateForm('email')}>
                  <UserPlus size={14} /> Create account · Claim $100
                </button>
                <button type="button" className="ps-auth-text-link" onClick={() => setMode('signin')}>
                  Sign in with email →
                </button>
              </div>
            </>
          )}

          {mode === 'signin' && (
            <form onSubmit={handleSignInSubmit} className="ps-auth-card-body" style={{ display: 'flex', flexDirection: 'column', flex: 1 }}>
              <div>
                <button type="button" className="btn btn-ghost btn-sm" style={{ padding: 0, marginBottom: 6 }} onClick={() => setMode('profiles')}>
                  <ArrowLeft size={13} /> Back to accounts
                </button>
                <h2 style={{ fontSize: 18, marginBottom: 4 }}>Sign In to Your Account</h2>
                <div style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
                  Use your registered email or phone number, or continue with Google or Microsoft.
                </div>
              </div>

              <div className="field">
                <label htmlFor="ps-auth-identity">Email, Name, or Phone Number</label>
                <input
                  id="ps-auth-identity"
                  className="input"
                  value={loginIdentity}
                  onChange={(e) => setLoginIdentity(e.target.value)}
                  placeholder="e.g. jordan.vance@example.com"
                />
              </div>

              <div className="field">
                <label htmlFor="ps-auth-pin">4-Digit PIN (Optional)</label>
                <input
                  id="ps-auth-pin"
                  type="password"
                  inputMode="numeric"
                  maxLength={4}
                  className="input input-w-md tnum"
                  style={{ fontFamily: 'var(--font-mono)' }}
                  value={loginPin}
                  onChange={(e) => setLoginPin(e.target.value)}
                  placeholder="Leave blank if no PIN is set"
                />
              </div>

              <label className="checkbox" style={{ fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={rememberMe}
                  onChange={(e) => persistRemember(e.target.checked)}
                />
                <span className="box" />
                <span>Keep me signed in on this PC (zero external file sync)</span>
              </label>

              <div className="ps-auth-divider">
                <span className="ps-auth-divider-line" />
                <span>Or continue with</span>
                <span className="ps-auth-divider-line" />
              </div>

              <div className="ps-split-2" style={{ gap: 10 }}>
                <button
                  type="button"
                  className="btn ps-auth-sso-btn"
                  onClick={() => handleSsoAction('google')}
                >
                  <GoogleMark /> Continue with Google
                </button>
                <button
                  type="button"
                  className="btn ps-auth-sso-btn"
                  onClick={() => handleSsoAction('microsoft')}
                >
                  <MicrosoftMark /> Continue with Microsoft
                </button>
              </div>

              {loginErr && <div className="ps-alert is-accent">{loginErr}</div>}

              <div className="ps-auth-card-footer">
                <button type="button" className="ps-auth-text-link" onClick={() => openCreateForm('email')}>
                  Create account · $100 free
                </button>
                <button type="submit" className="btn ps-auth-charcoal-btn">
                  Sign In →
                </button>
              </div>
            </form>
          )}

          {(mode === 'create' || mode === 'edit') && !stage1Pending && (
            <form onSubmit={handleSaveAccountForm} className="ps-auth-card-body" style={{ display: 'flex', flexDirection: 'column', flex: 1 }}>
              <div>
                {profiles.length > 0 && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ padding: 0, marginBottom: 6 }}
                    onClick={() => setMode('profiles')}
                  >
                    <ArrowLeft size={13} /> Back to accounts
                  </button>
                )}
                <h2 style={{ fontSize: 18, marginBottom: 4 }}>
                  {mode === 'edit' ? `Account Settings · ${formName}` : 'Create Account & Claim $100.00'}
                </h2>
                <div style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
                  Personalize your account via Google, Microsoft, or email. Your data stays private and is never shared.
                </div>
              </div>

              {/* Google / Microsoft SSO Selection Row */}
              {mode === 'create' && (
                <>
                  <div className="ps-auth-divider">
                    <span className="ps-auth-divider-line" />
                    <span>Or continue with</span>
                    <span className="ps-auth-divider-line" />
                  </div>
                  <div className="ps-split-2" style={{ gap: 10 }}>
                    <button
                      type="button"
                      className="btn ps-auth-sso-btn"
                      style={{
                        background: formProvider === 'google' ? 'var(--color-neutral-100)' : '#ffffff',
                        borderColor: formProvider === 'google' ? 'var(--color-text)' : undefined,
                        fontWeight: formProvider === 'google' ? 700 : 600,
                      }}
                      onClick={() => handleSsoAction('google')}
                    >
                      <GoogleMark /> {formProvider === 'google' ? 'Google Selected' : 'Sign up with Google'}
                    </button>
                    <button
                      type="button"
                      className="btn ps-auth-sso-btn"
                      style={{
                        background: formProvider === 'microsoft' ? 'var(--color-neutral-100)' : '#ffffff',
                        borderColor: formProvider === 'microsoft' ? 'var(--color-text)' : undefined,
                        fontWeight: formProvider === 'microsoft' ? 700 : 600,
                      }}
                      onClick={() => handleSsoAction('microsoft')}
                    >
                      <MicrosoftMark /> {formProvider === 'microsoft' ? 'Microsoft Selected' : 'Sign up with Microsoft'}
                    </button>
                  </div>
                </>
              )}

              {/* $100 Free Usage + Referral + 2 Accounts/PC Anti-Fraud Strip */}
              {mode === 'create' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {atDeviceCap && (
                    <div
                      style={{
                        padding: '8px 11px',
                        border: '1px solid var(--color-divider)',
                        background: 'var(--color-neutral-100)',
                        fontSize: 12,
                        display: 'flex',
                        gap: 8,
                        alignItems: 'flex-start',
                      }}
                    >
                      <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2, color: 'var(--color-muted)' }} />
                      <div>
                        <b>Shared Office PC ({deviceSec.registrations.length} local profiles)</b>
                        <div style={{ marginTop: 2, color: 'var(--color-muted)' }}>
                          Additional accounts are welcome on shared workstations. Stage 1 promo is issued once per hardware ID by the hosted server; verify a unique card in Stage 2 to unlock full credits.
                        </div>
                      </div>
                    </div>
                  )}

                  <div
                    style={{
                      border: '1px solid var(--status-green-bd)',
                      background: 'var(--status-green-bg)',
                      padding: '10px 12px',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 4,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, color: 'var(--status-green-fg)' }}>
                      <span className="ps-kicker" style={{ color: 'var(--status-green-fg)', display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                        <Gift size={13} />{' '}
                        {/^VK-[A-Z0-9]{4,10}$/i.test(formReferralCode.trim())
                          ? '$25.00 Stage 1 + $75.00 Stage 2 + $25 Invite'
                          : 'Progressive Cloud Starter: $25 SMS → $100 Card'}
                      </span>
                      <span className="ps-pill ps-pill-neutral tnum">
                        PC Slots: {deviceSec.registrations.length}/{MAX_ACCOUNTS_PER_PC}
                      </span>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--color-text)', lineHeight: 1.42 }}>
                      Mobile SMS verification unlocks <b>$25.00 Cloud starter</b> immediately; verify a card in Billing later for <b>+$75.00</b>. Local PC mode is always <b>$0.00</b>.
                    </div>
                  </div>
                </div>
              )}

              {/* Personal Identity + Required Phone Number */}
              <div className="ps-split-2" style={{ gap: 10 }}>
                <div className="field">
                  <label htmlFor="ps-su-name">Your Name *</label>
                  <input
                    id="ps-su-name"
                    className="input"
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                    placeholder="e.g. Sarah Jenkins"
                  />
                </div>
                <div className="field">
                  <label htmlFor="ps-su-email">
                    {formProvider === 'google'
                      ? 'Google Email *'
                      : formProvider === 'microsoft'
                        ? 'Microsoft / MSO Email *'
                        : 'Email Address *'}
                  </label>
                  <input
                    id="ps-su-email"
                    type="email"
                    className="input"
                    value={formEmail}
                    onChange={(e) => setFormEmail(e.target.value)}
                    placeholder={
                      formProvider === 'microsoft'
                        ? 'e.g. name@outlook.com'
                        : 'e.g. name@example.com'
                    }
                  />
                </div>
              </div>

              <div className="ps-split-2" style={{ gap: 10 }}>
                <div className="field">
                  <label htmlFor="ps-su-phone">Mobile Phone * (Stage 1: $25.00)</label>
                  <input
                    id="ps-su-phone"
                    type="tel"
                    className="input tnum"
                    value={formPhone}
                    onChange={(e) => setFormPhone(e.target.value)}
                    placeholder="e.g. (512) 555-0148"
                  />
                </div>
                {mode === 'create' ? (
                  <div className="field">
                    <label htmlFor="ps-su-password">Password (Min 8 chars)</label>
                    <input
                      id="ps-su-password"
                      type="password"
                      className="input"
                      value={formPassword}
                      onChange={(e) => setFormPassword(e.target.value)}
                      placeholder="Auto-generated if blank"
                    />
                  </div>
                ) : (
                  <div className="field">
                    <label htmlFor="ps-su-pin">Optional 4-Digit PIN</label>
                    <input
                      id="ps-su-pin"
                      type="password"
                      inputMode="numeric"
                      maxLength={4}
                      className="input tnum"
                      style={{ fontFamily: 'var(--font-mono)' }}
                      value={formPin}
                      onChange={(e) => setFormPin(e.target.value)}
                      placeholder="Blank = 1-click access"
                    />
                  </div>
                )}
              </div>

              {mode === 'create' && (
                <div className="ps-split-2" style={{ gap: 10 }}>
                  <div className="field">
                    <label htmlFor="ps-su-ref">Invite Code (Paid after Stage 2 Card)</label>
                    <input
                      id="ps-su-ref"
                      className="input tnum"
                      style={{ fontFamily: 'var(--font-mono)', textTransform: 'uppercase' }}
                      value={formReferralCode}
                      onChange={(e) => setFormReferralCode(e.target.value.toUpperCase())}
                      placeholder="e.g. VK-XXXXXX"
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="ps-su-pin">Optional 4-Digit Quick PIN</label>
                    <input
                      id="ps-su-pin"
                      type="password"
                      inputMode="numeric"
                      maxLength={4}
                      className="input tnum"
                      style={{ fontFamily: 'var(--font-mono)' }}
                      value={formPin}
                      onChange={(e) => setFormPin(e.target.value)}
                      placeholder="Blank = 1-click access"
                    />
                  </div>
                </div>
              )}

              {formErr && <div className="ps-alert is-accent">{formErr}</div>}

              <div className="ps-auth-card-footer">
                {profiles.length > 0 ? (
                  <button type="button" className="btn btn-secondary" onClick={() => setMode('profiles')}>
                    Cancel
                  </button>
                ) : (
                  <span />
                )}
                <button
                  type="submit"
                  className="btn ps-auth-charcoal-btn"
                  disabled={formBusy}
                >
                  <CheckCircle2 size={14} />{' '}
                  {formBusy
                    ? 'Creating Account…'
                    : mode === 'edit'
                      ? 'Save Account'
                      : 'Verify Phone ($25.00 Starter) →'}
                </button>
              </div>
            </form>
          )}

          {stage1Pending && (
            <form className="ps-auth-card-body" onSubmit={handleStage1OtpVerify}>
              <div>
                <div className="ps-kicker ps-kicker-accent" style={{ marginBottom: 4 }}>
                  Stage 1 Verification · Mobile SMS Check
                </div>
                <h2 style={{ fontSize: 18, marginBottom: 4 }}>Verify {formatPhoneDisplay(stage1Pending.phone)}</h2>
                <p style={{ fontSize: 12.5, color: 'var(--color-muted)', margin: 0 }}>
                  Mobile carrier numbers unlock <b>$25.00 in Cloud Fast-Lane credits</b> (valid 45 days). VoIP/virtual numbers are rejected.
                </p>
              </div>
              <div className="field">
                <label htmlFor="ps-otp-input">6-Digit SMS Verification Code</label>
                <input
                  id="ps-otp-input"
                  className="input tnum"
                  style={{ fontFamily: 'var(--font-mono)', letterSpacing: '0.18em', maxWidth: 220 }}
                  value={otpCode}
                  onChange={(e) => setOtpCode(e.target.value)}
                  placeholder="123456"
                />
                <span className="ps-create-hint">Dev Sandbox: any 6 digits except 000000 approves mobile OTP.</span>
              </div>
              {otpErr && <div className="ps-alert is-accent">{otpErr}</div>}
              <div className="ps-auth-card-footer">
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => {
                    const name = stage1Pending.name;
                    setStage1Pending(null);
                    onAuthenticated({ name, rememberMe, isNewProfile: true });
                  }}
                >
                  Skip Cloud ($0) &amp; Work Locally
                </button>
                <button type="submit" className="btn ps-auth-charcoal-btn" disabled={otpBusy}>
                  <CheckCircle2 size={14} /> {otpBusy ? 'Verifying…' : 'Unlock $25.00 Starter & Enter →'}
                </button>
              </div>
            </form>
          )}
        </section>
      </div>

      {/* Slim, Unobtrusive Bottom-Edge Floating Dev Bypass Dock (DEV only, collapsible/dismissible) */}
      {(import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV && !devDismissed && (
        <div className="ps-dev-dock">
          {devExpanded ? (
            <div className="ps-dev-dock-panel">
              <span className="ps-pill ps-pill-neutral" style={{ gap: 4 }}>
                <Zap size={11} /> Dev Quick Login
              </span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() =>
                  handleDevBypass('Jordan Vance', 'jordan.vance@example.com', '(512) 555-0194', 'google')
                }
              >
                Jordan Vance (Google · $100)
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() =>
                  handleDevBypass('Alex Rivera', 'alex.rivera@outlook.com', '(713) 555-0122', 'microsoft')
                }
              >
                Alex Rivera (MSO · $100)
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ fontSize: 11 }}
                onClick={() => {
                  setFormReferralCode(SAMPLE_PEER_REF_CODE);
                  setMode('create');
                }}
              >
                Use {SAMPLE_PEER_REF_CODE}
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ fontSize: 11 }}
                onClick={() => setDeviceSec(resetDeviceSecurityForDev())}
              >
                Reset PC Slots ({deviceSec.registrations.length}/2)
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-icon"
                style={{ width: 24, height: 24 }}
                aria-label="Collapse dev bar"
                onClick={() => setDevExpanded(false)}
              >
                <X size={13} />
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ padding: '2px 6px', fontSize: 11, color: 'var(--color-muted)' }}
                onClick={() => setDevDismissed(true)}
              >
                Hide
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="ps-dev-dock-pill"
              onClick={() => setDevExpanded(true)}
              title="Open 1-click Dev Quick Login"
            >
              <Zap size={11} /> Dev 1-Click Login
            </button>
          )}
        </div>
      )}
    </div>
  );
};
