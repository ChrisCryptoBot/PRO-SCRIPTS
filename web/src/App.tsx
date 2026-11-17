import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Bell,
  Search,
  Plus,
  ChevronsLeft,
  ChevronsRight,
  Calendar,
  Briefcase,
  FileText,
  FolderKanban,
  Settings,
  RefreshCw,
  ChevronDown,
  LogOut,
  KeyRound,
  CreditCard,
  DollarSign,
  Gift,
  Copy,
} from 'lucide-react';
import {
  api,
  ApiError,
  getActiveLocalAccount,
  getLocalWorkstationProfiles,
  getReviewer,
  saveLocalWorkstationProfiles,
  setReviewer,
} from './api/client';
import type { EngineEvent, HealthResponse, JobSummary, TeamMember } from './api/types';
import { AuthScreen, type AuthSessionResult } from './components/AuthScreen';
import { BillingModal } from './components/BillingModal';
import { ErrorBoundary } from './components/ErrorBoundary';
import { ImportJobModal, NewJobModal } from './components/JobModals';
import { ProScriptsLogo } from './components/ProScriptsLogo';
import { StatusLabel } from './components/StatusLabel';
import { WorkspaceScreen } from './components/workspace/WorkspaceScreen';
import { getAccountWallet } from './lib/paymentUtils';
import {
  REFERRAL_BONUS_USD,
  buildPrivateInviteUrl,
  ensureAccountReferralCode,
} from './lib/referralFraud';
import { CalendarScreen, jobDeadline } from './screens/CalendarScreen';
import { DeliverScreen } from './screens/DeliverScreen';
import { JobsScreen } from './screens/JobsScreen';
import {
  BillingTrackerScreen,
  CasesScreen,
  SettingsScreen,
} from './screens/SecondaryScreens';

type ScreenId =
  | 'jobs'
  | 'calendar'
  | 'workspace'
  | 'deliver'
  | 'cases'
  | 'billing'
  | 'settings';

interface NotifEntry {
  id: string;
  title: string;
  sub: string;
  jobId?: string;
}

const SCREENS: ScreenId[] = ['jobs', 'calendar', 'workspace', 'deliver', 'cases', 'settings'];

function formatEngineError(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  const raw = e instanceof Error ? e.message : String(e);
  if (/failed to fetch|networkerror|load failed|fetch/i.test(raw)) {
    return 'Local engine unreachable on port 8770. Make sure the local service is running, then click Retry.';
  }
  return raw;
}

/** "#/workspace/<job id>" <-> {screen, job}.  Lets reload, back and forward keep your place. */
function readHash(): { screen: ScreenId; job: string | null } {
  const [, s, j] = (window.location.hash || '').replace(/^#/, '').split('/');
  if (s === 'dashboard') return { screen: 'jobs', job: null };
  if (s === 'deliver') return { screen: 'workspace', job: j ? decodeURIComponent(j) : null };
  const screen = (SCREENS as string[]).includes(s) ? (s as ScreenId) : 'jobs';
  return { screen, job: j ? decodeURIComponent(j) : null };
}

export const App: React.FC = () => {
  const [screen, setScreen] = useState<ScreenId>(() => readHash().screen);
  const [activeJobId, setActiveJobId] = useState<string | null>(() => readHash().job);
  useEffect(() => {
    const jobScoped = screen === 'workspace' || screen === 'deliver';
    const want = `#/${screen}${jobScoped && activeJobId ? `/${encodeURIComponent(activeJobId)}` : ''}`;
    if (window.location.hash !== want) window.history.pushState(null, '', want);
  }, [screen, activeJobId]);
  useEffect(() => {
    const onPop = () => {
      const h = readHash();
      setScreen(h.screen);
      if (h.job) setActiveJobId(h.job);
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  const [wsQueueFilter, setWsQueueFilter] = useState<
    'open' | 'inaudible' | 'gap' | 'speaker' | 'name' | 'record' | undefined
  >(undefined);
  const [wsSubTab, setWsSubTab] = useState<'transcript' | 'front' | 'index' | 'checks' | 'audit'>(
    'transcript'
  );

  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [eventNonce, setEventNonce] = useState(0);

  const [who, setWho] = useState<string>(() => getReviewer());
  const [authOpen, setAuthOpen] = useState<boolean>(() => {
    const h = (window.location.hash || '').toLowerCase();
    return h.startsWith('#/login') || h.startsWith('#/signin');
  });
  const [isSignedOut, setIsSignedOut] = useState<boolean>(() => {
    const h = (window.location.hash || '').toLowerCase();
    return h.startsWith('#/login') || h.startsWith('#/signin');
  });
  const [activePopover, setActivePopover] = useState<'search' | 'notif' | 'user' | null>(null);
  const headerRef = useRef<HTMLElement | null>(null);
  const [workstationProfiles, setWorkstationProfiles] = useState<TeamMember[]>(() =>
    getLocalWorkstationProfiles()
  );

  const applyActiveUser = useCallback((name: string, toastMsg?: string) => {
    const cleanName = name.trim() || 'Jordan Vance';
    setReviewer(cleanName);
    setWho(cleanName);
    setIsSignedOut(false);
    const stampedList = getLocalWorkstationProfiles().map((m) =>
      m.name.trim().toLowerCase() === cleanName.toLowerCase()
        ? { ...m, last_used_at: new Date().toISOString() }
        : m
    );
    saveLocalWorkstationProfiles(stampedList);
    setWorkstationProfiles(stampedList);
    setActivePopover(null);
    setAuthOpen(false);
    if (window.location.hash.toLowerCase().startsWith('#/login') || window.location.hash.toLowerCase().startsWith('#/signin')) {
      window.history.pushState(null, '', '#/jobs');
    }
    const first = cleanName.split(/\s+/)[0] || cleanName;
    const bal = stampedList.find((m) => m.name.trim().toLowerCase() === cleanName.toLowerCase())?.credit_balance ?? 100;
    setToast(toastMsg ?? `Welcome back, ${first}! $${bal.toFixed(2)} free usage ready.`);
  }, []);

  const [railCollapsed, setRailCollapsed] = useState<boolean>(() => {
    try {
      if (readHash().screen === 'workspace') return true;
      if (window.innerWidth < 1000) return true;
      return localStorage.getItem('ps-rail-hidden') === '1';
    } catch {
      return false;
    }
  });

  useEffect(() => {
    if (screen === 'workspace') {
      setRailCollapsed(true);
    }
  }, [screen]);

  const [railTooltip, setRailTooltip] = useState<{
    label: string;
    count?: number;
    urgent?: boolean;
    top: number;
    left: number;
  } | null>(null);

  const showRailTip = useCallback(
    (el: HTMLElement, label: string, count?: number, urgent?: boolean) => {
      if (!railCollapsed) return;
      const zoom = parseFloat(getComputedStyle(document.documentElement).zoom || '1') || 1;
      const rect = el.getBoundingClientRect();
      setRailTooltip({
        label,
        count,
        urgent,
        top: (rect.top + rect.height / 2) / zoom,
        left: rect.right / zoom + 10,
      });
    },
    [railCollapsed]
  );

  const hideRailTip = useCallback(() => setRailTooltip(null), []);

  useEffect(() => {
    if (!railCollapsed) setRailTooltip(null);
  }, [railCollapsed]);

  const toggleRail = useCallback(() => {
    setRailCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem('ps-rail-hidden', next ? '1' : '0');
      } catch {
        // per-viewer convenience only
      }
      return next;
    });
  }, []);
  const [search, setSearch] = useState('');
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  const [notifs, setNotifs] = useState<NotifEntry[]>([]);

  const [importOpen, setImportOpen] = useState(false);
  const [newOpen, setNewOpen] = useState(false);
  const [billingOpen, setBillingOpen] = useState(false);
  const [billingTab, setBillingTab] = useState<'topup' | 'cards' | 'history' | 'referrals'>('topup');
  const [billingSuggested, setBillingSuggested] = useState<number | undefined>(undefined);
  const [walletNonce, setWalletNonce] = useState(0);
  const [toast, setToast] = useState<string | null>(null);

  const openBilling = useCallback(
    (tab: 'topup' | 'cards' | 'history' | 'referrals' = 'topup', suggestedAmount?: number) => {
      setActivePopover(null);
      setBillingTab(tab);
      setBillingSuggested(suggestedAmount);
      setBillingOpen(true);
    },
    []
  );

  useEffect(() => {
    if (!activePopover) return;
    const onDown = (e: MouseEvent) => {
      if (headerRef.current && !headerRef.current.contains(e.target as Node)) {
        setActivePopover(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setActivePopover(null);
    };
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [activePopover]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 4200);
    return () => window.clearTimeout(t);
  }, [toast]);

  const loadGlobal = useCallback(async () => {
    try {
      setErr(null);
      const [h, j] = await Promise.all([api.health(), api.listJobs()]);
      setHealth(h);
      setJobs(j.jobs);
      setActiveJobId((cur) => cur || j.jobs[0]?.job_id || null);
      setWorkstationProfiles(getLocalWorkstationProfiles());
    } catch (e) {
      setHealth(null);
      setWorkstationProfiles(getLocalWorkstationProfiles());
      setErr(formatEngineError(e));
    }
  }, []);

  useEffect(() => {
    loadGlobal();
  }, [loadGlobal, eventNonce]);

  // Live SSE updates from FastAPI engine
  useEffect(() => {
    const es = new EventSource('/api/events');
    const handleEvent = (raw: string) => {
      try {
        const ev = JSON.parse(raw) as EngineEvent;
        if (!ev || !ev.type) return;
        setEventNonce((n) => n + 1);
        const label =
          ev.type === 'stage_done' || ev.type === 'stage_finished'
            ? `Stage ${ev.stage ?? ''} finished`
            : ev.type === 'build_ready'
              ? 'Transcript build finished'
              : ev.type === 'items_refreshed'
                ? 'Review queues refreshed'
                : ev.type === 'needs_input'
                  ? 'Job requires reviewer confirmation'
                  : null;
        if (label) {
          setNotifs((prev) => [
            {
              id: `${Date.now()}-${Math.random()}`,
              title: label,
              sub: ev.job_id ? `Job: ${ev.job_id}` : 'Engine notification',
              jobId: typeof ev.job_id === 'string' ? ev.job_id : undefined,
            },
            ...prev.slice(0, 14),
          ]);
        }
      } catch {
        // ignore ping or non-JSON keepalive
      }
    };
    es.onmessage = (e) => handleEvent(e.data);
    // after an engine restart the stream reconnects: re-read everything, events may have been missed
    es.onopen = () => setEventNonce((n) => n + 1);
    return () => es.close();
  }, []);

  // Safety net for missed events: refresh often while a stage runs, occasionally otherwise.
  const anyRunning = Boolean(health?.running) || jobs.some((j) => j.stages.some((s) => s.status === 'running' || s.status === 'queued'));
  useEffect(() => {
    const t = window.setInterval(loadGlobal, anyRunning ? 4000 : 20000);
    return () => window.clearInterval(t);
  }, [anyRunning, loadGlobal]);

  // Global "/" search shortcut
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const inInput =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);
      if (e.key === '/' && !inInput) {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const searchHits = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return [];
    return jobs
      .filter((j) =>
        `${j.case} ${j.title ?? ''} ${j.cause ?? ''} ${j.judge ?? ''} ${j.hearing_date ?? j.date ?? ''}`
          .toLowerCase()
          .includes(q)
      )
      .slice(0, 6);
  }, [jobs, search]);

  const openWorkspace = (
    jobId: string,
    qFilter?: 'open' | 'inaudible' | 'gap' | 'speaker' | 'name' | 'record',
    tab: 'transcript' | 'front' | 'index' | 'checks' | 'audit' = 'transcript'
  ) => {
    setActiveJobId(jobId);
    setWsQueueFilter(qFilter);
    setWsSubTab(tab);
    setScreen('workspace');
    setRailCollapsed(true);
    setActivePopover(null);
  };

  const openDeliver = (jobId: string) => {
    openWorkspace(jobId, undefined, 'checks');
  };

  useEffect(() => {
    const onWalletChange = () => {
      setWalletNonce((n) => n + 1);
      setWorkstationProfiles(getLocalWorkstationProfiles());
    };
    window.addEventListener('ps-wallet-updated', onWalletChange);
    window.addEventListener('storage', onWalletChange);
    return () => {
      window.removeEventListener('ps-wallet-updated', onWalletChange);
      window.removeEventListener('storage', onWalletChange);
    };
  }, []);

  const openTotalCount = jobs.reduce(
    (acc, j) =>
      acc +
      j.open_items.inaudible +
      j.open_items.gaps +
      j.open_items.speakers +
      j.open_items.names +
      j.open_items.record,
    0
  );

  const initials = who
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((s) => s[0].toUpperCase())
    .join('') || 'U';
  const activeAccount = useMemo(() => getActiveLocalAccount(who), [who, workstationProfiles, walletNonce]);
  const firstName = who.split(/\s+/).filter(Boolean)[0] || who;
  const usageBalance = useMemo(
    () => getAccountWallet(who).balance,
    [who, workstationProfiles, walletNonce]
  );

  const dueWithin7DaysCount = useMemo(() => {
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const sevenDaysOut = today + 7 * 86400000;
    return jobs.filter((j) => {
      if (j.delivered) return false;
      const dl = jobDeadline(j);
      if (!dl) return false;
      const t = new Date(`${dl}T00:00:00`).getTime();
      return t <= sevenDaysOut;
    }).length;
  }, [jobs]);

  type NavItem = { id: ScreenId; label: string; icon: React.ReactNode; count?: number; urgent?: boolean };
  const workNav: NavItem[] = [
    { id: 'jobs', label: 'Jobs', icon: <Briefcase size={15} />, count: jobs.length || undefined },
    {
      id: 'calendar',
      label: 'Calendar',
      icon: <Calendar size={15} />,
      count: dueWithin7DaysCount > 0 ? dueWithin7DaysCount : undefined,
      urgent: dueWithin7DaysCount > 0,
    },
    {
      id: 'workspace',
      label: 'Workspace',
      icon: <FileText size={15} />,
      count: openTotalCount > 0 ? openTotalCount : undefined,
      urgent: openTotalCount > 0,
    },
  ];
  const practiceNav: NavItem[] = [
    { id: 'cases', label: 'Cases', icon: <FolderKanban size={15} /> },
    { id: 'billing', label: 'Billing', icon: <DollarSign size={15} /> },
  ];

  const screenTitle: Record<ScreenId, string> = {
    jobs: 'Jobs',
    calendar: 'Calendar and Deadline Planner',
    workspace: 'Optional In-House Workspace',
    deliver: 'Build and Deliver',
    cases: 'Cases and Glossary',
    billing: 'Billing and Payout Tracker',
    settings: 'Settings',
  };

  const inWorkspace = screen === 'workspace';

  const renderNavBtn = (n: NavItem) => {
    const active = screen === n.id;
    return (
      <button
        key={n.id}
        type="button"
        className={`ps-nav-btn ${active ? 'is-active' : ''}`}
        aria-label={typeof n.count === 'number' ? `${n.label} (${n.count})` : n.label}
        title={
          n.id === 'workspace'
            ? 'Optional in-house CAT & proofing editor — skip if exporting DOCX/RTF/TXT straight from Jobs'
            : undefined
        }
        onMouseEnter={(e) =>
          showRailTip(
            e.currentTarget,
            n.id === 'workspace' ? 'Workspace (Optional Editor)' : n.label,
            n.count,
            n.urgent
          )
        }
        onMouseLeave={hideRailTip}
        onFocus={(e) => showRailTip(e.currentTarget, n.label, n.count, n.urgent)}
        onBlur={hideRailTip}
        onClick={() => {
          hideRailTip();
          setScreen(n.id);
          if (n.id === 'workspace' || window.innerWidth < 1000) setRailCollapsed(true);
        }}
      >
        <span style={{ display: 'inline-flex', alignItems: 'center', color: active ? 'var(--color-text)' : 'var(--color-neutral-700)', flexShrink: 0 }}>
          {n.icon}
        </span>
        {!railCollapsed && (
          <>
            <span style={{ flex: 1 }}>{n.label}</span>
            {typeof n.count === 'number' && (
              <span className={`tnum ps-nav-badge ${n.urgent ? 'is-urgent' : ''}`}>
                {n.count}
              </span>
            )}
          </>
        )}
        {railCollapsed && n.urgent && <span className="ps-nav-dot-urgent" aria-hidden="true" />}
      </button>
    );
  };

  const engineLabel = health
    ? health.running
      ? `Running · ${health.running.label ?? health.running.stage ?? 'Stage'}`
      : 'Ready · Local PC'
    : 'Offline · Port 8770';
  const collapsedEngineTip = health
    ? health.running
      ? `Local Engine: ${engineLabel}`
      : 'Local Engine: Ready · All runs stay on this PC'
    : 'Local Engine: Offline · Click to retry';

  if (authOpen) {
    return (
      <div className="ps-app">
        <AuthScreen
          currentWho={who}
          health={health}
          onRetryHealth={loadGlobal}
          onAuthenticated={(sess: AuthSessionResult) => {
            setWorkstationProfiles(getLocalWorkstationProfiles());
            applyActiveUser(
              sess.name,
              sess.isNewProfile
                ? `Welcome, ${sess.name.split(/\s+/)[0]}! Account ready ($${getAccountWallet(sess.name).balance.toFixed(2)} Cloud balance).`
                : sess.bypassed
                  ? `Dev Quick Login: welcome back, ${sess.name}.`
                  : undefined
            );
            loadGlobal();
          }}
          onClose={isSignedOut ? undefined : () => setAuthOpen(false)}
        />
        {toast && (
          <div className="ps-toast" role="status">
            <span>{toast}</span>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="ps-app">
      <div className={`ps-shell ${railCollapsed ? 'is-collapsed' : ''}`}>
        {!railCollapsed && (
          <div
            className="ps-rail-backdrop"
            onClick={() => setRailCollapsed(true)}
            aria-hidden="true"
          />
        )}
        {/* Left Navigation Rail */}
        <aside className="ps-rail">
          <div className="ps-rail-brand">
            {railCollapsed ? (
              <button
                type="button"
                className="ps-brand-btn"
                onClick={toggleRail}
                onMouseEnter={(e) => showRailTip(e.currentTarget, 'VeriKat Pro · Expand sidebar')}
                onMouseLeave={hideRailTip}
                onFocus={(e) => showRailTip(e.currentTarget, 'VeriKat Pro · Expand sidebar')}
                onBlur={hideRailTip}
                aria-label="Expand sidebar"
              >
                <ProScriptsLogo size={22} />
              </button>
            ) : (
              <>
                <button
                  type="button"
                  className="ps-brand-btn"
                  onClick={toggleRail}
                  title="Collapse sidebar"
                  aria-label="Collapse sidebar"
                >
                  <ProScriptsLogo showWordmark size={22} />
                </button>
                <button
                  type="button"
                  className="ps-rail-collapse-btn"
                  onClick={toggleRail}
                  title="Collapse sidebar"
                  aria-label="Collapse sidebar"
                >
                  <ChevronsLeft size={12} />
                </button>
              </>
            )}
          </div>

          <nav style={{ display: 'flex', flexDirection: 'column', padding: '10px 0', overflowY: 'auto', flex: 1 }}>
            {!railCollapsed && <div className="ps-rail-group">Work</div>}
            {workNav.map(renderNavBtn)}
            <div className="ps-rail-group" style={{ marginTop: railCollapsed ? 8 : 12 }}>
              {railCollapsed ? '' : 'Practice'}
            </div>
            {practiceNav.map(renderNavBtn)}
          </nav>

          <div className="ps-rail-footer">
            {railCollapsed ? (
              <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8, width: '100%' }}>
                <button
                  type="button"
                  className={`ps-rail-engine-sq ${health ? (health.running ? 'is-running' : '') : 'is-offline'}`}
                  onClick={loadGlobal}
                  onMouseEnter={(e) => showRailTip(e.currentTarget, collapsedEngineTip)}
                  onMouseLeave={hideRailTip}
                  onFocus={(e) => showRailTip(e.currentTarget, collapsedEngineTip)}
                  onBlur={hideRailTip}
                  aria-label={collapsedEngineTip}
                >
                  <span
                    style={{
                      width: 8,
                      height: 8,
                      borderRadius: 2,
                      display: 'block',
                      background: health
                        ? health.running
                          ? 'var(--status-blue-dot)'
                          : 'var(--status-green-dot)'
                        : 'var(--status-red-dot)',
                      animation: health?.running ? 'psPulse 1.4s infinite' : undefined,
                    }}
                  />
                </button>
                <button
                  type="button"
                  className="ps-rail-expand-btn"
                  onClick={toggleRail}
                  onMouseEnter={(e) => showRailTip(e.currentTarget, 'Expand sidebar')}
                  onMouseLeave={hideRailTip}
                  onFocus={(e) => showRailTip(e.currentTarget, 'Expand sidebar')}
                  onBlur={hideRailTip}
                  aria-label="Expand sidebar"
                >
                  <ChevronsRight size={13} />
                </button>
              </div>
            ) : (
              <>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <div className="ps-kicker" style={{ color: 'var(--color-muted)' }}>
                    Local engine
                  </div>
                  {!health && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: '1px 4px', fontSize: 10.5 }}
                      onClick={loadGlobal}
                      title="Retry engine connection"
                    >
                      <RefreshCw size={10} /> Retry
                    </button>
                  )}
                </div>
                <div
                  onClick={!health ? loadGlobal : undefined}
                  style={{ cursor: !health ? 'pointer' : 'default' }}
                  title={!health ? 'Click to retry local engine connection' : undefined}
                >
                  <StatusLabel
                    tone={health ? (health.running ? 'info' : 'success') : 'danger'}
                    label={engineLabel}
                  />
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--color-muted)', lineHeight: 1.35 }}>
                  {health
                    ? health.queued > 0
                      ? `${health.queued} queued behind active run`
                      : 'All runs stay on this PC'
                    : 'Unreachable — start engine or click Retry'}
                </div>
              </>
            )}
          </div>
        </aside>

        {/* Main Column */}
        <main className="ps-main">
          <header ref={headerRef} className={`ps-header ${inWorkspace ? 'is-ws-hidden' : ''}`}>
            <button
              type="button"
              className="ps-mobile-brand-trigger"
              onClick={toggleRail}
              title="Open sidebar · VeriKat Pro"
              aria-label="Open navigation menu"
            >
              <ProScriptsLogo size={20} />
            </button>

            <div
              className="ellip"
              style={{
                fontWeight: 800,
                fontSize: inWorkspace ? 16 : 18,
                letterSpacing: '-0.02em',
                whiteSpace: 'nowrap',
                minWidth: 0,
              }}
              title={screenTitle[screen]}
            >
              {screenTitle[screen]}
            </div>

            <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'nowrap', flexShrink: 0 }}>
              {/* Search Box */}
              <div style={{ position: 'relative' }}>
                <label
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    border: '1px solid var(--color-divider)',
                    background: 'var(--color-surface)',
                    padding: '0 8px',
                    height: 32,
                    width: 'clamp(140px, 18vw, 220px)',
                  }}
                >
                  <Search size={13} />
                  <input
                    ref={searchInputRef}
                    value={search}
                    onChange={(e) => {
                      setSearch(e.target.value);
                      setActivePopover('search');
                    }}
                    onFocus={() => setActivePopover('search')}
                    onBlur={() =>
                      window.setTimeout(
                        () => setActivePopover((cur) => (cur === 'search' ? null : cur)),
                        180
                      )
                    }
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && searchHits[0]) {
                        openWorkspace(searchHits[0].job_id);
                      }
                    }}
                    placeholder="Search jobs, cause…"
                    aria-label="Search jobs"
                    style={{
                      border: 0,
                      outline: 0,
                      background: 'transparent',
                      font: 'inherit',
                      fontSize: 12.5,
                      flex: 1,
                      minWidth: 0,
                      color: 'var(--color-text)',
                    }}
                  />
                  <span
                    style={{
                      font: '600 10px ui-monospace, Menlo, monospace',
                      border: '1px solid var(--color-divider)',
                      padding: '0 4px',
                      opacity: 0.6,
                    }}
                  >
                    /
                  </span>
                </label>

                {activePopover === 'search' && search.trim() !== '' && (
                  <div className="pop" style={{ top: 36, right: 0, width: 320, maxHeight: 320, overflow: 'auto' }}>
                    {searchHits.map((j) => (
                      <button
                        key={j.job_id}
                        type="button"
                        onMouseDown={() => openWorkspace(j.job_id)}
                        style={{
                          display: 'flex',
                          flexDirection: 'column',
                          width: '100%',
                          textAlign: 'left',
                          border: 0,
                          borderBottom: '1px solid var(--color-divider)',
                          background: 'transparent',
                          padding: '8px 12px',
                          cursor: 'pointer',
                          color: 'var(--color-text)',
                        }}
                      >
                        <b style={{ fontSize: 13 }}>{j.case}</b>
                        <span style={{ fontSize: 11.5, opacity: 0.72 }}>
                          {j.title || j.hearing_date || j.date}
                          {j.cause ? ` · ${j.cause}` : ''}
                        </span>
                      </button>
                    ))}
                    {searchHits.length === 0 && (
                      <div style={{ padding: '10px 12px', fontSize: 12.5, opacity: 0.72 }}>
                        No jobs match “{search}”.
                      </div>
                    )}
                  </div>
                )}
              </div>

              {!inWorkspace && (
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ height: 32, padding: '0 10px', fontSize: 13 }}
                  onClick={() => {
                    setActivePopover(null);
                    setNewOpen(true);
                  }}
                >
                  <Plus size={14} /> New job
                </button>
              )}

              <button
                type="button"
                className="btn btn-secondary btn-icon"
                style={{ width: 32, height: 32, position: 'relative' }}
                onClick={() => setActivePopover((cur) => (cur === 'notif' ? null : 'notif'))}
                aria-label="Notifications"
                aria-expanded={activePopover === 'notif'}
              >
                <Bell size={15} />
                {notifs.length > 0 && (
                  <span
                    style={{
                      position: 'absolute',
                      top: -5,
                      right: -5,
                      background: 'var(--color-accent)',
                      color: 'var(--color-bg)',
                      fontSize: 9.5,
                      fontWeight: 800,
                      padding: '1px 4px',
                    }}
                  >
                    {notifs.length}
                  </span>
                )}
              </button>

              <div style={{ position: 'relative' }}>
                <button
                  type="button"
                  onClick={() => setActivePopover((cur) => (cur === 'user' ? null : 'user'))}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    border: 0,
                    background: 'transparent',
                    padding: '2px 4px',
                    cursor: 'pointer',
                    textAlign: 'left',
                    color: 'var(--color-text)',
                  }}
                  title="Account menu & privacy settings"
                  aria-expanded={activePopover === 'user'}
                >
                  <span
                    style={{
                      width: 30,
                      height: 30,
                      background: 'var(--color-text)',
                      color: 'var(--color-bg)',
                      display: 'grid',
                      placeItems: 'center',
                      fontWeight: 800,
                      fontSize: 11.5,
                    }}
                  >
                    {initials}
                  </span>
                  {!inWorkspace && (
                    <div style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.15 }}>
                      <span style={{ fontSize: 12.5, fontWeight: 700, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        {who} <ChevronDown size={12} style={{ opacity: 0.65 }} />
                      </span>
                      <span className="tnum" style={{ fontSize: 11, fontWeight: 700, color: 'var(--status-green-fg)' }}>
                        ${usageBalance.toFixed(2)} free usage
                      </span>
                    </div>
                  )}
                </button>

                {activePopover === 'user' && (
                  <div className="pop" style={{ right: 0, top: 'calc(100% + 6px)', width: 300, zIndex: 90 }}>
                    <div style={{ padding: '10px 12px', borderBottom: '1px solid var(--color-divider)', background: 'var(--color-neutral-100)' }}>
                      <div style={{ fontSize: 10.5, fontWeight: 800, letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--color-accent-700)' }}>
                        Welcome back, {firstName}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, marginTop: 4 }}>
                        <b style={{ fontSize: 13.5 }}>{who}</b>
                        <span className="ps-pill ps-pill-success tnum">
                          ${usageBalance.toFixed(2)} Free
                        </span>
                      </div>
                      {(activeAccount?.email || activeAccount?.phone) && (
                        <div style={{ fontSize: 11.5, color: 'var(--color-muted)', marginTop: 3 }}>
                          {activeAccount.email}{activeAccount.phone ? ` · ${activeAccount.phone}` : ''}
                        </div>
                      )}
                      <div style={{ fontSize: 11, color: 'var(--color-muted)', marginTop: 4 }}>
                        Private on this device · Zero data sharing
                      </div>
                    </div>

                    {workstationProfiles.length > 1 && (
                      <div style={{ padding: '6px 0', borderBottom: '1px solid var(--color-divider)' }}>
                        <div style={{ padding: '4px 12px', fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.08em', color: 'var(--color-muted)' }}>
                          Switch Account
                        </div>
                        {workstationProfiles.map((m) => {
                          const isCur = m.name.trim().toLowerCase() === who.trim().toLowerCase();
                          const mBal = getAccountWallet(m.name).balance;
                          return (
                            <button
                              key={m.id || m.name}
                              type="button"
                              onClick={() => {
                                if (m.pin && m.pin.trim() && !isCur) {
                                  setActivePopover(null);
                                  setAuthOpen(true);
                                } else {
                                  applyActiveUser(m.name);
                                }
                              }}
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'space-between',
                                width: '100%',
                                textAlign: 'left',
                                border: 0,
                                background: isCur ? 'var(--color-neutral-100)' : 'transparent',
                                padding: '7px 12px',
                                cursor: 'pointer',
                                color: 'var(--color-text)',
                              }}
                            >
                              <div style={{ minWidth: 0 }}>
                                <div style={{ fontSize: 12.5, fontWeight: isCur ? 800 : 600 }}>{m.name}</div>
                                <div style={{ fontSize: 11, color: 'var(--color-muted)' }} className="tnum">
                                  {m.email || 'Account'} · ${mBal.toFixed(2)}
                                </div>
                              </div>
                              {isCur ? (
                                <span className="ps-pill ps-pill-success">Active</span>
                              ) : (
                                <span style={{ fontSize: 11.5, color: 'var(--color-accent-700)', fontWeight: 700 }}>
                                  {m.pin ? 'PIN' : 'Switch'}
                                </span>
                              )}
                            </button>
                          );
                        })}
                      </div>
                    )}

                      <div style={{ padding: '8px 12px', borderBottom: '1px solid var(--color-divider)', background: 'var(--status-green-bg)' }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                          <span style={{ fontSize: 11.5, fontWeight: 800, color: 'var(--status-green-fg)', display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                            <Gift size={12} /> Give ${REFERRAL_BONUS_USD}, Get ${REFERRAL_BONUS_USD}
                          </span>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            style={{ padding: '1px 6px', fontSize: 11, color: 'var(--status-green-fg)', fontWeight: 700 }}
                            onClick={() => {
                              const code = ensureAccountReferralCode(who);
                              navigator.clipboard?.writeText(buildPrivateInviteUrl(code));
                              setActivePopover(null);
                              showToast(`Copied anonymous invite link (${code}).`);
                            }}
                          >
                            <Copy size={11} /> Copy Invite Link
                          </button>
                        </div>
                        <div style={{ fontSize: 11, color: 'var(--color-muted)', marginTop: 2 }}>
                          No name attached · Valid on a peer&apos;s PC
                        </div>
                      </div>

                    <div style={{ padding: '6px 8px', display: 'flex', flexDirection: 'column', gap: 4 }}>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        style={{ justifyContent: 'flex-start' }}
                        onClick={() => openBilling('topup')}
                      >
                        <CreditCard size={13} /> Add Funds and Payment Methods
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        style={{ justifyContent: 'flex-start' }}
                        onClick={() => openBilling('referrals')}
                      >
                        <Gift size={13} /> Refer a Peer (+${REFERRAL_BONUS_USD} Usage)
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        style={{ justifyContent: 'flex-start' }}
                        onClick={() => {
                          setActivePopover(null);
                          setIsSignedOut(false);
                          setAuthOpen(true);
                        }}
                      >
                        <KeyRound size={13} /> {activeAccount ? 'Switch Account / Add Profile' : 'Sign In / Create Account ($100)'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        style={{ justifyContent: 'flex-start' }}
                        onClick={() => {
                          setActivePopover(null);
                          setScreen('settings');
                        }}
                      >
                        <Settings size={13} /> Account and Privacy Settings
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ justifyContent: 'flex-start', color: 'var(--color-accent-700)' }}
                        onClick={() => {
                          setActivePopover(null);
                          setIsSignedOut(true);
                          setAuthOpen(true);
                        }}
                      >
                        <LogOut size={13} /> Sign Out
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>

            {activePopover === 'notif' && (
              <div className="pop" style={{ right: 16, top: 'calc(100% + 4px)', width: 340, maxHeight: 340, overflow: 'auto' }}>
                <div style={{ padding: '8px 12px', borderBottom: '2px solid var(--color-divider)', fontWeight: 800, fontSize: 13 }}>
                  Engine and Queue Notifications
                </div>
                {notifs.length === 0 ? (
                  <div style={{ padding: 12, fontSize: 12.5, opacity: 0.72 }}>
                    Listening for local engine updates.
                  </div>
                ) : (
                  notifs.map((n) => (
                    <button
                      key={n.id}
                      type="button"
                      onClick={() => {
                        setActivePopover(null);
                        if (n.jobId) openWorkspace(n.jobId);
                      }}
                      style={{
                        display: 'block',
                        width: '100%',
                        textAlign: 'left',
                        border: 0,
                        borderBottom: '1px solid var(--color-divider)',
                        background: 'transparent',
                        padding: '8px 12px',
                        cursor: 'pointer',
                        color: 'var(--color-text)',
                      }}
                    >
                      <div style={{ fontWeight: 700, fontSize: 12.5 }}>{n.title}</div>
                      <div style={{ fontSize: 11.5, opacity: 0.7 }}>{n.sub}</div>
                    </button>
                  ))
                )}
              </div>
            )}
          </header>

          {err && (
            <div
              className="ps-alert is-accent"
              style={{
                margin: '10px 20px 0',
                flexDirection: 'row',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 12,
                background: 'var(--status-red-bg)',
                borderColor: 'var(--status-red-border)',
              }}
              role="alert"
            >
              <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <b style={{ color: 'var(--status-red-fg)' }}>Local engine unreachable</b>
                <span style={{ fontSize: 12.5, color: 'var(--status-red-fg)' }}>{err}</span>
              </div>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                style={{ flexShrink: 0, borderColor: 'var(--status-red-border)', color: 'var(--status-red-fg)' }}
                onClick={loadGlobal}
              >
                <RefreshCw size={13} /> Retry connection
              </button>
            </div>
          )}

          <div className={inWorkspace ? 'ps-fixed' : 'ps-scroll'}>
            <ErrorBoundary resetKey={`${screen}:${activeJobId ?? ''}`}>
            {screen === 'jobs' ? (
              <JobsScreen
                jobs={jobs}
                onOpenWorkspace={(id, qf) => openWorkspace(id, qf, 'transcript')}
                onOpenDeliver={openDeliver}
                onOpenImport={() => setImportOpen(true)}
                onOpenNew={() => setNewOpen(true)}
                onRefreshJobs={loadGlobal}
                onToast={showToast}
                onGoCalendar={() => setScreen('calendar')}
                onOpenSettings={() => setScreen('settings')}
              />
            ) : screen === 'calendar' ? (
              <CalendarScreen
                jobs={jobs}
                onOpenWorkspace={(id) => openWorkspace(id, undefined, 'transcript')}
                onOpenDeliver={openDeliver}
                onRefreshJobs={loadGlobal}
                onToast={showToast}
              />
            ) : screen === 'workspace' ? (
              activeJobId ? (
                <WorkspaceScreen
                  jobId={activeJobId}
                  initialSubTab={wsSubTab}
                  initialQueueFilter={wsQueueFilter}
                  onBackToJobs={() => setScreen('jobs')}
                  onGoDeliver={openDeliver}
                  onRefreshJobs={loadGlobal}
                  onToast={showToast}
                  lastEventNonce={eventNonce}
                  railHidden={railCollapsed}
                  onToggleRail={toggleRail}
                />
              ) : (
                <div style={{ padding: 28, maxWidth: 560, display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div style={{ fontWeight: 700, fontSize: 15 }}>Optional In-House Proofing &amp; CAT Workspace</div>
                  <div style={{ fontSize: 13, color: 'var(--color-muted)', lineHeight: 1.5 }}>
                    No job selected. You don&apos;t need to learn Workspace just to get output — expand any job row on <b>Jobs</b> to download DOCX, CAT-ready RTF, or TXT immediately. Use Workspace anytime you want built-in proofing, cover/index editing, or boxed PDF delivery without separate CAT software.
                  </div>
                  <div>
                    <button type="button" className="btn btn-secondary btn-sm" onClick={() => setScreen('jobs')}>
                      ← Back to Jobs &amp; Direct Exports
                    </button>
                  </div>
                </div>
              )
            ) : screen === 'deliver' ? (
              <DeliverScreen
                jobs={jobs}
                selectedJobId={activeJobId}
                onSelectJob={setActiveJobId}
                onOpenWorkspace={(id, tab) => openWorkspace(id, undefined, tab ?? 'transcript')}
                onRefreshJobs={loadGlobal}
                onToast={showToast}
              />
            ) : screen === 'cases' ? (
              <CasesScreen jobs={jobs} onOpenWorkspace={(id) => openWorkspace(id)} />
            ) : screen === 'billing' ? (
              <BillingTrackerScreen
                jobs={jobs}
                onRefreshJobs={loadGlobal}
                onOpenWorkspace={(id, tab) => openWorkspace(id, undefined, tab ?? 'checks')}
                onToast={showToast}
              />
            ) : (
              <SettingsScreen
                health={health}
                who={who}
                onWhoChange={(nextWho) => {
                  setWho(nextWho);
                  setWorkstationProfiles(getLocalWorkstationProfiles());
                }}
                onOpenBilling={(tab) => openBilling(tab ?? 'topup')}
                onToast={showToast}
              />
            )}
            </ErrorBoundary>
          </div>
        </main>
      </div>

      <ImportJobModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onCreated={(j) => {
          showToast(`Imported ${j.case}`);
          loadGlobal();
          openWorkspace(j.job_id);
        }}
      />

      <NewJobModal
        open={newOpen}
        onClose={() => setNewOpen(false)}
        onOpenBilling={(shortfall) => openBilling('topup', shortfall)}
        onBalanceChanged={() => {
          setWalletNonce((n) => n + 1);
          setWorkstationProfiles(getLocalWorkstationProfiles());
        }}
        onCreated={(j, mode) => {
          const label = j.title || j.case;
          setActiveJobId(j.job_id);
          loadGlobal();
          if (mode === 'rough_draft') {
            showToast(
              j.audio_exists
                ? `Parsed "${label}" & syncing audio — download DOCX/RTF/TXT on Jobs or open Workspace (optional).`
                : `Parsed & formatted "${label}" — expand its row for instant DOCX/RTF/TXT export, or edit in Workspace (optional).`
            );
            setScreen('jobs');
            return;
          }
          if (mode === 'draft') {
            showToast(
              j.has_transcript
                ? `Saved & ingested "${label}" — Ready for Editing.`
                : `Saved draft "${label}".`
            );
          } else if (j.workflow_status === 'ready_for_editing') {
            showToast(`Transcribed & auto-named speakers for "${label}".`);
          } else {
            showToast(`Auto-transcription & speaker naming started for "${label}".`);
          }
          setScreen('jobs');
        }}
      />

      <BillingModal
        open={billingOpen}
        onClose={() => setBillingOpen(false)}
        who={who}
        initialTab={billingTab}
        suggestedAmount={billingSuggested}
        onWalletUpdated={() => {
          setWalletNonce((n) => n + 1);
          setWorkstationProfiles(getLocalWorkstationProfiles());
        }}
        onToast={showToast}
      />

      {railTooltip &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            className="ps-rail-tooltip"
            role="tooltip"
            style={{ top: railTooltip.top, left: railTooltip.left }}
          >
            <span>{railTooltip.label}</span>
            {typeof railTooltip.count === 'number' && (
              <span
                className="tnum"
                style={{
                  padding: '1px 5px',
                  borderRadius: 2,
                  fontSize: 10,
                  fontWeight: 800,
                  background: railTooltip.urgent ? 'var(--color-accent)' : 'rgba(255,255,255,0.18)',
                  color: '#ffffff',
                }}
              >
                {railTooltip.count}
              </span>
            )}
          </div>,
          document.body
        )}

      {toast && (
        <div className="ps-toast" role="status">
          <span>{toast}</span>
        </div>
      )}
    </div>
  );
};
