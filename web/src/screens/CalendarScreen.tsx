import React, { useEffect, useMemo, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Check,
  BookOpen,
  Sparkles,
  CalendarDays,
  ListFilter,
  Plus,
  Trash2,
} from 'lucide-react';
import { api, ApiError } from '../api/client';
import type { JobSummary } from '../api/types';
import { Dialog } from '../components/Dialog';
import { StatusLabel } from '../components/StatusLabel';
import {
  JURISDICTIONS,
  type JurisdictionId,
  deleteCustomRule,
  getActiveJurisdiction,
  getJurisdictionMeta,
  getRulesForJurisdiction,
  saveCustomRule,
  setActiveJurisdiction,
} from '../lib/jurisdictionRules';
import { formatDurationMin } from '../lib/ufmWrap';

interface CalendarScreenProps {
  jobs: JobSummary[];
  onOpenWorkspace: (jobId: string) => void;
  onOpenDeliver: (jobId: string) => void;
  onRefreshJobs: () => Promise<void>;
  onToast: (msg: string) => void;
}

type CalendarViewMode = 'grid' | 'agenda' | 'rules';

const WEEK_DAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
const CUSTOM_DAYS_RULE_ID = '__custom_n_days__';

export function jobDeadline(j: JobSummary): string | null {
  const d = (j.details as Record<string, unknown> | undefined)?.deadline;
  return typeof d === 'string' && /^\d{4}-\d{2}-\d{2}/.test(d) ? d.slice(0, 10) : null;
}

const isoDay = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

function addDaysIso(iso: string, days: number): string {
  const parts = iso.split('-').map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return iso;
  const d = new Date(parts[0], parts[1] - 1, parts[2]);
  d.setDate(d.getDate() + days);
  return isoDay(d);
}

function formatReadableDate(iso: string, withWeekday = false): string {
  const d = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('en-US', {
    ...(withWeekday ? { weekday: 'short' } : {}),
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
}

function formatJudgeLabel(raw?: string | null): string | null {
  const clean = (raw || '').trim();
  if (!clean) return null;
  if (/^(judge|hon\.|honorable|magistrate|justice)\b/i.test(clean)) {
    return clean;
  }
  return `Judge ${clean}`;
}

function showDistinctCause(caseTitle: string, cause?: string | null): boolean {
  const clean = (cause || '').trim();
  if (!clean) return false;
  return !caseTitle.toLowerCase().includes(clean.toLowerCase());
}

const openReviewCount = (j: JobSummary) =>
  j.open_items.inaudible + j.open_items.gaps + j.open_items.speakers + j.open_items.names;

export const CalendarScreen: React.FC<CalendarScreenProps> = ({
  jobs,
  onOpenWorkspace,
  onOpenDeliver,
  onRefreshJobs,
  onToast,
}) => {
  const today = useMemo(() => new Date(), []);
  const todayIso = useMemo(() => isoDay(today), [today]);

  const [viewMode, setViewMode] = useState<CalendarViewMode>('grid');
  const [viewDate, setViewDate] = useState<Date>(() => new Date(today.getFullYear(), today.getMonth(), 1));
  const [selectedDay, setSelectedDay] = useState<string | null>(todayIso);
  const [editJob, setEditJob] = useState<JobSummary | null>(null);
  const [editDateStr, setEditDateStr] = useState<string>('');
  const [busySaving, setBusySaving] = useState(false);

  // Jurisdiction & Custom Statutory Rules state
  const [jurisdiction, setJurisdiction] = useState<JurisdictionId>(() => getActiveJurisdiction());
  const [rulesNonce, setRulesNonce] = useState(0);
  const [addRuleOpen, setAddRuleOpen] = useState(false);
  const [newRuleName, setNewRuleName] = useState('');
  const [newRuleCite, setNewRuleCite] = useState('');
  const [newRuleDays, setNewRuleDays] = useState(21);
  const [newRuleDesc, setNewRuleDesc] = useState('');

  useEffect(() => {
    const syncJur = () => {
      setJurisdiction(getActiveJurisdiction());
      setRulesNonce((n) => n + 1);
    };
    window.addEventListener('ps-jurisdiction-updated', syncJur);
    window.addEventListener('storage', syncJur);
    return () => {
      window.removeEventListener('ps-jurisdiction-updated', syncJur);
      window.removeEventListener('storage', syncJur);
    };
  }, []);

  const jurMeta = useMemo(() => getJurisdictionMeta(jurisdiction), [jurisdiction]);
  const activeRules = useMemo(
    () => getRulesForJurisdiction(jurisdiction),
    [jurisdiction, rulesNonce]
  );

  // Calculator state
  const [calcJobId, setCalcJobId] = useState<string>(jobs[0]?.job_id ?? '');
  const [calcRuleId, setCalcRuleId] = useState<string>(() => activeRules[0]?.id ?? 'univ_14_standard');
  const [customNDays, setCustomNDays] = useState<number>(20);
  const [calcBaseDate, setCalcBaseDate] = useState<string>(todayIso);

  useEffect(() => {
    if (
      calcRuleId !== CUSTOM_DAYS_RULE_ID &&
      !activeRules.some((r) => r.id === calcRuleId) &&
      activeRules[0]
    ) {
      setCalcRuleId(activeRules[0].id);
    }
  }, [activeRules, calcRuleId]);

  const calcRule =
    calcRuleId === CUSTOM_DAYS_RULE_ID
      ? null
      : activeRules.find((r) => r.id === calcRuleId) ?? activeRules[0];
  const calcDays =
    calcRuleId === CUSTOM_DAYS_RULE_ID
      ? Math.max(1, Math.round(Number(customNDays) || 1))
      : calcRule?.days ?? 14;
  const calcCite =
    calcRuleId === CUSTOM_DAYS_RULE_ID
      ? `Custom +${calcDays} Days`
      : calcRule?.cite ?? 'Statutory Rule';

  const calcResultDate = useMemo(() => {
    if (!calcBaseDate) return '';
    try {
      return addDaysIso(calcBaseDate, calcDays);
    } catch {
      return '';
    }
  }, [calcBaseDate, calcDays]);

  // Month navigation
  const prevMonth = () => {
    setViewDate((d) => new Date(d.getFullYear(), d.getMonth() - 1, 1));
  };
  const nextMonth = () => {
    setViewDate((d) => new Date(d.getFullYear(), d.getMonth() + 1, 1));
  };
  const goToday = () => {
    setViewDate(new Date(today.getFullYear(), today.getMonth(), 1));
    setSelectedDay(todayIso);
  };

  const monthLabel = viewDate.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });

  // Map of date string -> jobs with that deadline
  const jobsByDeadline = useMemo(() => {
    const map = new Map<string, JobSummary[]>();
    for (const j of jobs) {
      const d = jobDeadline(j);
      if (!d) continue;
      const list = map.get(d) ?? [];
      list.push(j);
      map.set(d, list);
    }
    return map;
  }, [jobs]);

  // KPI Metrics
  const activeDeadlinesCount = useMemo(() => {
    return jobs.filter((j) => !j.delivered && jobDeadline(j)).length;
  }, [jobs]);

  const weekIso = useMemo(() => {
    const d = new Date(today);
    d.setDate(d.getDate() + 7);
    return isoDay(d);
  }, [today]);

  const dueWithin7Days = useMemo(() => {
    return jobs.filter((j) => !j.delivered && jobDeadline(j) && jobDeadline(j)! <= weekIso);
  }, [jobs, weekIso]);

  const overdueJobs = useMemo(() => {
    return jobs.filter((j) => !j.delivered && jobDeadline(j) && jobDeadline(j)! < todayIso);
  }, [jobs, todayIso]);

  const totalPagesInFlight = useMemo(() => {
    return jobs
      .filter((j) => !j.delivered && jobDeadline(j))
      .reduce((sum, j) => sum + (j.pages?.total ?? 0), 0);
  }, [jobs]);

  const totalOpenItems = useMemo(() => {
    return jobs
      .filter((j) => !j.delivered && jobDeadline(j))
      .reduce((sum, j) => sum + openReviewCount(j), 0);
  }, [jobs]);

  // Calendar cells generation (US standard Sunday-first, 6 rows max)
  const calendarCells = useMemo(() => {
    const y = viewDate.getFullYear();
    const m = viewDate.getMonth();
    const firstDay = new Date(y, m, 1);
    const offset = firstDay.getDay(); // 0 = Sun, 1 = Mon, ..., 6 = Sat
    const totalDays = new Date(y, m + 1, 0).getDate();
    const cellsCount = Math.ceil((offset + totalDays) / 7) * 7;

    return Array.from({ length: cellsCount }, (_, i) => {
      const dayNum = i - offset + 1;
      const inMonth = dayNum >= 1 && dayNum <= totalDays;
      const cellDateIso = inMonth
        ? `${y}-${String(m + 1).padStart(2, '0')}-${String(dayNum).padStart(2, '0')}`
        : null;
      const cellJobs = cellDateIso ? jobsByDeadline.get(cellDateIso) ?? [] : [];
      const isToday = cellDateIso === todayIso;

      return {
        i,
        dayNum: inMonth ? dayNum : null,
        dateIso: cellDateIso,
        inMonth,
        isToday,
        jobs: cellJobs,
        hasOverdue: cellJobs.some((j) => !j.delivered && cellDateIso! < todayIso),
      };
    });
  }, [viewDate, jobsByDeadline, todayIso]);

  // Agenda Groups
  const agendaSections = useMemo(() => {
    const overdue: JobSummary[] = [];
    const thisWeek: JobSummary[] = [];
    const thisMonth: JobSummary[] = [];
    const later: JobSummary[] = [];
    const delivered: JobSummary[] = [];
    const unscheduled: JobSummary[] = [];

    const monthEndIso = isoDay(new Date(today.getFullYear(), today.getMonth() + 1, 0));

    for (const j of jobs) {
      const d = jobDeadline(j);
      if (j.delivered) {
        delivered.push(j);
      } else if (!d) {
        unscheduled.push(j);
      } else if (d < todayIso) {
        overdue.push(j);
      } else if (d <= weekIso) {
        thisWeek.push(j);
      } else if (d <= monthEndIso) {
        thisMonth.push(j);
      } else {
        later.push(j);
      }
    }

    const sortFn = (a: JobSummary, b: JobSummary) => (jobDeadline(a) || '').localeCompare(jobDeadline(b) || '');
    overdue.sort(sortFn);
    thisWeek.sort(sortFn);
    thisMonth.sort(sortFn);
    later.sort(sortFn);

    return [
      { id: 'overdue', label: 'Overdue Deadlines', jobs: overdue, urgent: true },
      { id: 'this_week', label: 'Due This Week (Next 7 Days)', jobs: thisWeek, urgent: false },
      { id: 'this_month', label: 'Due Later This Month', jobs: thisMonth, urgent: false },
      { id: 'later', label: 'Future / Later Months', jobs: later, urgent: false },
      { id: 'unscheduled', label: 'Unscheduled Hearings (No Deadline Set)', jobs: unscheduled, urgent: false },
      { id: 'delivered', label: 'Completed and Delivered', jobs: delivered, urgent: false },
    ].filter((sec) => sec.jobs.length > 0);
  }, [jobs, today, todayIso, weekIso]);

  // Selected Day Jobs
  const selectedDayJobs = useMemo(() => {
    if (!selectedDay) return [];
    return jobsByDeadline.get(selectedDay) ?? [];
  }, [selectedDay, jobsByDeadline]);

  // Projected turnaround windows anchored to selectedDay from active jurisdiction + universal
  const quickWindows = useMemo(() => {
    if (!selectedDay) return [];
    const sortedPrimary = activeRules.filter((r) => !r.isUniversal && !r.isCustom).slice(0, 2);
    const std14 = activeRules.find((r) => r.id === 'univ_14_standard');
    const chosen: Array<{ ruleId: string; days: number; short: string; label: string; tone: 'warning' | 'info' | 'neutral' }> = [];
    if (sortedPrimary[0]) {
      chosen.push({
        ruleId: sortedPrimary[0].id,
        days: sortedPrimary[0].days,
        short: `+${sortedPrimary[0].days}d ${sortedPrimary[0].cite.replace(/^Tex\. R\. App\. P\.\s*/i, 'TRAP ').replace(/^Fed\. R\. App\. P\.\s*/i, 'FRAP ')}`,
        label: sortedPrimary[0].name,
        tone: 'warning',
      });
    }
    if (std14) {
      chosen.push({
        ruleId: std14.id,
        days: std14.days,
        short: '+14d Standard',
        label: std14.name,
        tone: 'info',
      });
    }
    if (sortedPrimary[1]) {
      chosen.push({
        ruleId: sortedPrimary[1].id,
        days: sortedPrimary[1].days,
        short: `+${sortedPrimary[1].days}d ${sortedPrimary[1].cite.replace(/^Tex\. R\. App\. P\.\s*/i, 'TRAP ').replace(/^Fed\. R\. App\. P\.\s*/i, 'FRAP ')}`,
        label: sortedPrimary[1].name,
        tone: 'neutral',
      });
    }
    return chosen.map((w) => ({ ...w, date: addDaysIso(selectedDay, w.days) }));
  }, [selectedDay, activeRules]);

  const quickByDate = useMemo(() => {
    const m = new Map<string, typeof quickWindows>();
    for (const w of quickWindows) {
      const list = m.get(w.date) ?? [];
      list.push(w);
      m.set(w.date, list);
    }
    return m;
  }, [quickWindows]);

  // Save deadline handler
  const handleSaveDeadline = async (targetJobId: string, newDateStr: string | null) => {
    setBusySaving(true);
    try {
      await api.updateJob(targetJobId, { deadline: newDateStr && newDateStr.trim() ? newDateStr.trim() : null });
      onToast(newDateStr ? `Set deadline for hearing to ${newDateStr}.` : 'Cleared hearing deadline.');
      setEditJob(null);
      await onRefreshJobs();
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusySaving(false);
    }
  };

  const handleApplyCalculated = async () => {
    if (!calcJobId || !calcResultDate) return;
    await handleSaveDeadline(calcJobId, calcResultDate);
  };

  const handleCreateCustomRule = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newRuleName.trim()) {
      onToast('Enter a rule name before saving.');
      return;
    }
    const created = saveCustomRule({
      name: newRuleName.trim(),
      cite: newRuleCite.trim() || 'Custom / Local Rule',
      days: Number(newRuleDays) || 14,
      description: newRuleDesc.trim(),
    });
    setNewRuleName('');
    setNewRuleCite('');
    setNewRuleDays(21);
    setNewRuleDesc('');
    setAddRuleOpen(false);
    setCalcRuleId(created.id);
    setRulesNonce((n) => n + 1);
    onToast(`Saved custom rule "${created.name}" (${created.days} days).`);
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', maxWidth: 1440, minWidth: 0 }}>
      {/* Sticky Top View Switcher, Jurisdiction Badge & Controls */}
      <div
        style={{
          position: 'sticky',
          top: 0,
          zIndex: 20,
          background: 'var(--color-bg)',
          borderBottom: '1px solid var(--color-divider)',
          padding: '12px 20px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 14,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <div className="seg">
            <button
              type="button"
              className={`seg-opt ${viewMode === 'grid' ? 'is-on' : ''}`}
              onClick={() => setViewMode('grid')}
            >
              <CalendarDays size={13} /> Month Grid
            </button>
            <button
              type="button"
              className={`seg-opt ${viewMode === 'agenda' ? 'is-on' : ''}`}
              onClick={() => setViewMode('agenda')}
            >
              <ListFilter size={13} /> Docket Agenda
            </button>
            <button
              type="button"
              className={`seg-opt ${viewMode === 'rules' ? 'is-on' : ''}`}
              onClick={() => setViewMode('rules')}
            >
              <BookOpen size={13} /> Statutory Rules
            </button>
          </div>

          <select
            aria-label="Active jurisdiction"
            className="input"
            value={jurisdiction}
            onChange={(e) => {
              const nextJur = e.target.value as JurisdictionId;
              setJurisdiction(nextJur);
              setActiveJurisdiction(nextJur);
              onToast(`Switched statutory rules to ${getJurisdictionMeta(nextJur).label}.`);
            }}
            style={{
              width: 'auto',
              minHeight: 28,
              padding: '2px 26px 2px 8px',
              fontSize: 11.5,
              fontWeight: 700,
              backgroundColor: '#ffffff',
            }}
            title="Switch active jurisdiction rules for statutory filing timelines"
          >
            {JURISDICTIONS.map((j) => (
              <option key={j.id} value={j.id}>
                {j.label}
              </option>
            ))}
          </select>

          <span style={{ fontSize: 12, color: 'var(--color-muted)' }}>
            {jurMeta.shortCode} statutory timelines and scoping turnaround
          </span>
        </div>

        {viewMode === 'grid' && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <button
                type="button"
                className="btn btn-secondary btn-icon"
                style={{ width: 30, height: 30 }}
                onClick={prevMonth}
                title="Previous month"
                aria-label="Previous month"
              >
                <ChevronLeft size={14} />
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={goToday}
                title="Jump to today"
              >
                Today
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-icon"
                style={{ width: 30, height: 30 }}
                onClick={nextMonth}
                title="Next month"
                aria-label="Next month"
              >
                <ChevronRight size={14} />
              </button>
            </div>
            <div style={{ fontWeight: 800, fontSize: 14.5, color: 'var(--color-text)', minWidth: 130, textAlign: 'right' }}>
              {monthLabel}
            </div>
          </div>
        )}
      </div>

      <div style={{ padding: '18px 20px 28px', display: 'flex', flexDirection: 'column', gap: 18, minWidth: 0 }}>
        {/* KPI Workload Ribbon (elevated visual weight) */}
        <div className="ps-kpi-4">
          <div className="ps-kpi-cell">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, flexWrap: 'wrap' }}>
              <span className="ps-kicker">Active deadlines</span>
              <StatusLabel tone={activeDeadlinesCount > 0 ? 'info' : 'neutral'} label={activeDeadlinesCount > 0 ? 'Scheduled' : 'None set'} />
            </div>
            <span className="ps-kpi-val">{activeDeadlinesCount}</span>
            <span className="ps-kpi-sub" style={{ marginTop: 'auto' }}>
              {activeDeadlinesCount === 1 ? '1 hearing scheduled' : `${activeDeadlinesCount} hearings scheduled`} · {jurMeta.shortCode} docket
            </span>
          </div>

          <div className="ps-kpi-cell">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, flexWrap: 'wrap' }}>
              <span className="ps-kicker">Due next 7 days</span>
              <StatusLabel tone={dueWithin7Days.length > 0 ? 'danger' : 'success'} label={dueWithin7Days.length > 0 ? 'Urgent' : 'Clear'} />
            </div>
            <span className={`ps-kpi-val ${dueWithin7Days.length > 0 ? 'is-accent' : ''}`}>{dueWithin7Days.length}</span>
            <span className="ps-kpi-sub" style={{ marginTop: 'auto' }}>
              {overdueJobs.length > 0 ? `${overdueJobs.length} overdue` : 'Zero overdue filings'}
            </span>
          </div>

          <div className="ps-kpi-cell">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, flexWrap: 'wrap' }}>
              <span className="ps-kicker">Transcript volume</span>
              <span className="ps-pill ps-pill-neutral">UFM 55</span>
            </div>
            <span className="ps-kpi-val tnum">{totalPagesInFlight}</span>
            <span className="ps-kpi-sub" style={{ marginTop: 'auto' }}>
              Total bound pages in flight
            </span>
          </div>

          <div className="ps-kpi-cell">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, flexWrap: 'wrap' }}>
              <span className="ps-kicker">Est. scoping</span>
              <StatusLabel tone={totalOpenItems > 0 ? 'warning' : 'success'} label={totalOpenItems > 0 ? 'Queued' : 'Up to date'} />
            </div>
            <span className="ps-kpi-val tnum">
              {totalOpenItems === 0 ? '0h' : `~${Math.max(1, Math.round((totalOpenItems * 1.5) / 60 * 10) / 10)}h`}
            </span>
            <span className="ps-kpi-sub" style={{ marginTop: 'auto' }}>
              {totalOpenItems} review items on scheduled jobs
            </span>
          </div>
        </div>

        {/* VIEW 1: MONTH GRID */}
        {viewMode === 'grid' && (
          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) clamp(310px, 28vw, 390px)', gap: 18, alignItems: 'start' }}>
            {/* Main Month Grid + Statutory Cue Legend */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div className="ps-section" style={{ padding: 0 }}>
                <div className="ps-cal" style={{ border: '1px solid var(--color-divider)', borderTop: '2px solid var(--color-rule)' }}>
                  {WEEK_DAYS.map((wd) => (
                    <div key={wd} className="ps-cal-head" style={{ padding: '8px 10px', fontSize: 11 }}>
                      {wd}
                    </div>
                  ))}
                  {calendarCells.map((c) => {
                    const isSelected = selectedDay === c.dateIso;
                    const cellWindows = c.dateIso ? quickByDate.get(c.dateIso) ?? [] : [];
                    return (
                      <div
                        key={c.i}
                        className={`ps-cal-day ${c.isToday ? 'is-today' : ''} ${!c.inMonth ? 'is-outside' : ''} ${isSelected ? 'is-selected' : ''}`}
                        style={{
                          minHeight: 88,
                          padding: 6,
                          cursor: c.inMonth ? 'pointer' : 'default',
                          background: isSelected
                            ? 'var(--color-neutral-100)'
                            : cellWindows.length > 0
                              ? '#fafcff'
                              : c.inMonth
                                ? '#ffffff'
                                : 'var(--color-bg)',
                        }}
                        onClick={() => {
                          if (c.dateIso) setSelectedDay(c.dateIso);
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                          <span
                            style={{
                              fontSize: 12,
                              fontWeight: c.isToday || isSelected ? 800 : 500,
                              color: c.isToday ? 'var(--color-text)' : c.inMonth ? 'var(--color-text)' : 'var(--color-muted)',
                            }}
                          >
                            {c.dayNum ?? ''}
                          </span>
                          {c.isToday && (
                            <span style={{ fontSize: 9.5, fontWeight: 800, textTransform: 'uppercase', letterSpacing: '0.05em', color: 'var(--color-accent)' }}>
                              Today
                            </span>
                          )}
                        </div>

                        <div style={{ display: 'flex', flexDirection: 'column', gap: 3, marginTop: 4 }}>
                          {c.jobs.map((j) => {
                            const isOver = !j.delivered && c.dateIso! < todayIso;
                            return (
                              <button
                                key={j.job_id}
                                type="button"
                                className="ps-cal-chip ellip"
                                style={{
                                  border: isOver ? '1px solid var(--status-red-border)' : j.delivered ? '1px solid var(--status-green-border)' : '1px solid var(--color-divider)',
                                  background: isOver ? 'var(--status-red-bg)' : j.delivered ? 'var(--status-green-bg)' : '#ffffff',
                                  color: isOver ? 'var(--status-red-fg)' : j.delivered ? 'var(--status-green-fg)' : 'var(--color-text)',
                                  textDecoration: j.delivered ? 'line-through' : 'none',
                                }}
                                title={`${j.case} · ${j.title || ''} (${j.pages?.total ?? '—'} pp)`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setSelectedDay(c.dateIso);
                                  setEditJob(j);
                                  setEditDateStr(c.dateIso ?? '');
                                }}
                              >
                                <span style={{ fontWeight: 700 }}>{j.case}</span>
                                {j.pages?.total ? ` · ${j.pages.total}p` : ''}
                              </button>
                            );
                          })}
                          {cellWindows.map((w) => (
                            <span
                              key={w.ruleId}
                              className={`ps-pill ps-pill-${w.tone} ellip`}
                              style={{
                                display: 'block',
                                maxWidth: '100%',
                                fontSize: 9,
                                padding: '1px 4px',
                                borderStyle: 'dashed',
                              }}
                              title={`Projected ${w.label} deadline if filed on ${selectedDay ? formatReadableDate(selectedDay) : ''}`}
                            >
                              {w.short}
                            </span>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {selectedDay && (
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 10,
                    flexWrap: 'wrap',
                    padding: '8px 12px',
                    background: '#ffffff',
                    border: '1px solid var(--color-divider)',
                    fontSize: 11.5,
                    color: 'var(--color-muted)',
                  }}
                >
                  <span>
                    {jurMeta.shortCode} windows from <b style={{ color: 'var(--color-text)' }}>{formatReadableDate(selectedDay)}</b>:
                  </span>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {quickWindows.map((w) => (
                      <span key={w.ruleId} className={`ps-pill ps-pill-${w.tone}`}>
                        {w.short} → {formatReadableDate(w.date)}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* Right: Selected Day Inspector & Quick Setting (Sticky under Calendar bar) */}
            <div className="ps-card-section" style={{ padding: 16, position: 'sticky', top: 68, alignSelf: 'start' }}>
              <div className="ps-section-head">
                <div className="ps-kicker">Day Inspector</div>
                <span className="tnum" style={{ fontWeight: 800, fontSize: 13 }}>
                  {selectedDay ? formatReadableDate(selectedDay, true) : 'Select a day'}
                </span>
              </div>

              {selectedDayJobs.length === 0 ? (
                <div className="ps-empty-state" style={{ padding: 14 }}>
                  <div className="ps-empty-state-title" style={{ fontSize: 13 }}>
                    No hearings due on {selectedDay ? formatReadableDate(selectedDay) : 'this day'}
                  </div>
                  <div className="ps-empty-state-body" style={{ fontSize: 12 }}>
                    Assign an active proceeding below or project a {jurMeta.shortCode} / turnaround window from this date:
                  </div>
                  {selectedDay && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, width: '100%', marginTop: 4 }}>
                      {quickWindows.map((w) => (
                        <button
                          key={w.ruleId}
                          type="button"
                          className="btn btn-secondary btn-sm"
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            width: '100%',
                            gap: 8,
                            padding: '6px 10px',
                            background: 'var(--color-surface)',
                            border: '1px solid var(--color-neutral-400)',
                            fontSize: 11.5,
                            textAlign: 'left',
                            cursor: 'pointer',
                          }}
                          onClick={() => {
                            setCalcBaseDate(selectedDay);
                            setCalcRuleId(w.ruleId);
                            setViewMode('rules');
                          }}
                          title="Click to project and apply this deadline in the Statutory Deadline Calculator"
                        >
                          <span style={{ fontWeight: 700, color: 'var(--color-text)' }}>{w.short}</span>
                          <span
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 6,
                              fontSize: 11,
                              fontFamily: 'var(--font-mono)',
                              color: 'var(--color-text)',
                            }}
                          >
                            <span>{formatReadableDate(w.date)}</span>
                            <span className="ps-pill ps-pill-neutral" style={{ padding: '1px 6px', fontSize: 10 }}>
                              + Apply
                            </span>
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 4 }}>
                  {selectedDayJobs.map((j) => {
                    const revCount = openReviewCount(j);
                    const isOver = !j.delivered && selectedDay! < todayIso;
                    const judgeLabel = formatJudgeLabel(j.judge);
                    return (
                      <div
                        key={j.job_id}
                        style={{
                          padding: 10,
                          border: '1px solid var(--color-divider)',
                          borderTop: isOver ? '2px solid var(--status-red-dot)' : '2px solid var(--color-rule)',
                          background: 'var(--color-bg)',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 6 }}>
                          <b style={{ fontSize: 13 }}>{j.case}</b>
                          {j.delivered ? (
                            <StatusLabel tone="success" label="Delivered" />
                          ) : isOver ? (
                            <StatusLabel tone="danger" label="Overdue" />
                          ) : (
                            <StatusLabel tone="warning" label="Pending" />
                          )}
                        </div>

                        <div style={{ fontSize: 11.5, color: 'var(--color-neutral-700)' }}>
                          {showDistinctCause(j.case, j.cause) ? `Cause ${j.cause} · ` : ''}
                          {judgeLabel ? `${judgeLabel} · ` : ''}
                          {formatDurationMin(j.body_minutes, j.record)} · {j.pages?.total ?? '—'} pp
                        </div>

                        <div style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
                          {j.delivered ? 'Completed filing' : `${revCount} open review item(s)`}
                        </div>

                        <div style={{ display: 'flex', gap: 6, marginTop: 4, flexWrap: 'wrap' }}>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => onOpenWorkspace(j.job_id)}
                          >
                            Workspace →
                          </button>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            onClick={() => {
                              setEditJob(j);
                              setEditDateStr(selectedDay ?? '');
                            }}
                          >
                            Change deadline
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Quick Assign Hearing to Selected Day */}
              <div className="ps-section-hair" style={{ marginTop: 8, paddingTop: 12 }}>
                <div className="ps-kicker">Set deadline for hearing</div>
                <div style={{ fontSize: 12, color: 'var(--color-muted)', marginBottom: 6 }}>
                  Pick an existing hearing to set its deadline to{' '}
                  <b style={{ color: 'var(--color-text)' }}>
                    {selectedDay ? formatReadableDate(selectedDay) : 'this day'}
                  </b>
                  :
                </div>
                <select
                  className="input"
                  style={{ width: '100%', fontSize: 12 }}
                  onChange={(e) => {
                    const targetId = e.target.value;
                    if (!targetId || !selectedDay) return;
                    handleSaveDeadline(targetId, selectedDay);
                    e.target.value = '';
                  }}
                  defaultValue=""
                >
                  <option value="" disabled>
                    Select hearing to set deadline…
                  </option>
                  {jobs
                    .filter((j) => !j.delivered)
                    .map((j) => (
                      <option key={j.job_id} value={j.job_id}>
                        {j.case} (currently: {jobDeadline(j) ? formatReadableDate(jobDeadline(j)!) : 'none'})
                      </option>
                    ))}
                </select>
              </div>
            </div>
          </div>
        )}

        {/* VIEW 2: DOCKET AGENDA */}
        {viewMode === 'agenda' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
            {agendaSections.length === 0 && (
              <div className="ps-empty-state">
                <div className="ps-empty-state-title">No proceedings on docket yet</div>
                <div className="ps-empty-state-body">
                  Create or import a hearing job first, or open Statutory Rules to calculate due dates.
                </div>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => setViewMode('rules')}>
                  <BookOpen size={13} /> Open Statutory Rules Calculator
                </button>
              </div>
            )}
            {agendaSections.map((sec) => (
              <section key={sec.id} className="ps-section" style={{ borderTop: sec.urgent ? '2px solid var(--color-accent)' : '2px solid var(--color-rule)' }}>
                <div className="ps-section-head">
                  <div className="ps-kicker" style={{ color: sec.urgent ? 'var(--color-accent)' : undefined }}>
                    {sec.label} ({sec.jobs.length})
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {sec.jobs.map((j) => {
                    const dl = jobDeadline(j);
                    const revCount = openReviewCount(j);
                    const isOver = !j.delivered && dl && dl < todayIso;
                    const isDueSoon = !j.delivered && dl && dl <= weekIso && !isOver;
                    const judgeLabel = formatJudgeLabel(j.judge);

                    let daysText = 'No deadline';
                    if (dl) {
                      const diffDays = Math.round((new Date(dl + 'T00:00:00').getTime() - new Date(todayIso + 'T00:00:00').getTime()) / 86400000);
                      if (diffDays === 0) daysText = 'Due today!';
                      else if (diffDays === 1) daysText = 'Due tomorrow';
                      else if (diffDays > 1) daysText = `Due in ${diffDays} days`;
                      else daysText = `Overdue by ${Math.abs(diffDays)} day(s)`;
                    }

                    return (
                      <div
                        key={j.job_id}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 16,
                          padding: '14px 16px',
                          background: '#ffffff',
                          border: '1px solid var(--color-divider)',
                          borderTop: isOver ? '2px solid var(--color-accent)' : isDueSoon ? '2px solid var(--color-accent)' : '2px solid var(--color-rule)',
                          flexWrap: 'wrap',
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0, flex: '1 1 300px' }}>
                          <span
                            style={{
                              width: 8,
                              height: 8,
                              flexShrink: 0,
                              background: isOver ? 'var(--color-accent)' : isDueSoon ? 'var(--color-accent)' : j.delivered ? 'var(--color-neutral-400)' : 'var(--color-text)',
                            }}
                          />

                          <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                              <b style={{ fontSize: 14 }}>{j.case}</b>
                              {showDistinctCause(j.case, j.cause) && (
                                <span className="tnum" style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                                  Cause {j.cause}
                                </span>
                              )}
                              <span
                                className="ps-kicker"
                                style={{
                                  fontSize: 9.5,
                                  padding: '2px 6px',
                                  border: '1px solid var(--color-divider)',
                                  background: isOver ? 'var(--color-accent-100)' : 'var(--color-neutral-100)',
                                  color: isOver ? 'var(--color-accent-800)' : 'var(--color-neutral-800)',
                                }}
                              >
                                {daysText}
                              </span>
                            </div>

                            <div style={{ fontSize: 12.5, color: 'var(--color-neutral-700)' }}>
                              {j.hearing_date ? `Hearing on ${j.hearing_date} · ` : ''}
                              {judgeLabel ? `${judgeLabel} · ` : ''}
                              {formatDurationMin(j.body_minutes, j.record)} · {j.pages?.total ?? '—'} pages
                            </div>

                            <div style={{ fontSize: 12, color: 'var(--color-muted)', display: 'flex', alignItems: 'center', gap: 8 }}>
                              <span>Deadline: <b className="tnum">{dl ?? 'None set'}</b></span>
                              <span>·</span>
                              <span>{j.delivered ? 'Delivered' : `${revCount} review items (${j.open_items.speakers} spk · ${j.open_items.inaudible} inaud)`}</span>
                            </div>
                          </div>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => {
                              setEditJob(j);
                              setEditDateStr(dl ?? todayIso);
                            }}
                          >
                            Change deadline
                          </button>

                          {j.gate?.ready && !j.delivered ? (
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              onClick={() => onOpenDeliver(j.job_id)}
                            >
                              Final Checklist →
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              onClick={() => onOpenWorkspace(j.job_id)}
                            >
                              Workspace →
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        )}

        {/* VIEW 3: STATUTORY RULES & DUE DATE CALCULATOR */}
        {viewMode === 'rules' && (
          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) clamp(320px, 32vw, 420px)', gap: 20, alignItems: 'start' }}>
            {/* Rules Reference Guide */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div className="ps-section">
                <div className="ps-section-head">
                  <div className="ps-kicker">
                    {jurMeta.fullName} · Official Deadlines Reference
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => setAddRuleOpen((v) => !v)}
                  >
                    <Plus size={13} /> {addRuleOpen ? 'Close Custom Rule Form' : 'Add Custom Rule'}
                  </button>
                </div>
                <p style={{ margin: 0, fontSize: 13, color: 'var(--color-neutral-700)', lineHeight: 1.5 }}>
                  {jurMeta.referenceNote}
                </p>

                {addRuleOpen && (
                  <form
                    onSubmit={handleCreateCustomRule}
                    style={{
                      marginTop: 12,
                      padding: 14,
                      background: 'var(--color-neutral-100)',
                      border: '1px solid var(--color-text)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 10,
                    }}
                  >
                    <div className="ps-kicker">Save Custom Statutory / Local Rule</div>
                    <div className="ps-split-2" style={{ gap: 10 }}>
                      <div className="field">
                        <label>Rule Title</label>
                        <input
                          className="input"
                          placeholder="e.g. Local Family Court Expedited Order"
                          value={newRuleName}
                          onChange={(e) => setNewRuleName(e.target.value)}
                          required
                        />
                      </div>
                      <div className="field">
                        <label>Citation / Source</label>
                        <input
                          className="input"
                          placeholder="e.g. Local Rule 4.2 / Standing Order"
                          value={newRuleCite}
                          onChange={(e) => setNewRuleCite(e.target.value)}
                        />
                      </div>
                    </div>
                    <div className="ps-split-2" style={{ gap: 10 }}>
                      <div className="field">
                        <label>Turnaround / Filing Days</label>
                        <input
                          type="number"
                          min={1}
                          max={730}
                          className="input tnum"
                          value={newRuleDays}
                          onChange={(e) => setNewRuleDays(Number(e.target.value))}
                          required
                        />
                      </div>
                      <div className="field">
                        <label>Notes / Description</label>
                        <input
                          className="input"
                          placeholder="Optional summary of when this deadline applies"
                          value={newRuleDesc}
                          onChange={(e) => setNewRuleDesc(e.target.value)}
                        />
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setAddRuleOpen(false)}
                      >
                        Cancel
                      </button>
                      <button type="submit" className="btn btn-primary btn-sm">
                        <Check size={13} /> Save Custom Rule
                      </button>
                    </div>
                  </form>
                )}
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {activeRules.map((r) => (
                  <div
                    key={r.id}
                    style={{
                      padding: 14,
                      background: '#ffffff',
                      border: '1px solid var(--color-divider)',
                      borderTop: r.isCustom
                        ? '2px solid var(--color-accent)'
                        : '2px solid var(--color-rule)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 6,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 8 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <b style={{ fontSize: 13.5 }}>{r.name}</b>
                        {r.isCustom && (
                          <span className="ps-pill ps-pill-info" style={{ fontSize: 9.5 }}>
                            Custom
                          </span>
                        )}
                        {r.isUniversal && (
                          <span className="ps-pill ps-pill-neutral" style={{ fontSize: 9.5 }}>
                            Universal
                          </span>
                        )}
                      </div>
                      <span className="ps-kicker" style={{ fontSize: 10, padding: '2px 5px', border: '1px solid var(--color-divider)' }}>
                        {r.days} Days
                      </span>
                    </div>

                    <span className="tnum" style={{ fontSize: 11.5, color: 'var(--color-accent-700)', fontFamily: 'var(--font-mono)' }}>
                      {r.cite}
                    </span>

                    <p style={{ margin: 0, fontSize: 12.5, color: 'var(--color-neutral-700)' }}>
                      {r.description}
                    </p>

                    <div style={{ marginTop: 4, display: 'flex', alignItems: 'center', gap: 8 }}>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setCalcRuleId(r.id)}
                      >
                        Use in calculator →
                      </button>
                      {r.isCustom && (
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{ color: 'var(--color-accent-700)' }}
                          onClick={() => {
                            deleteCustomRule(r.id);
                            setRulesNonce((n) => n + 1);
                            onToast(`Removed custom rule "${r.name}".`);
                          }}
                          title="Delete custom rule"
                        >
                          <Trash2 size={12} /> Remove
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Interactive Statutory Calculator — Sticky right underneath Calendar bar */}
            <div
              className="ps-section"
              style={{
                background: '#ffffff',
                border: '1.5px solid var(--color-text)',
                padding: 18,
                display: 'flex',
                flexDirection: 'column',
                gap: 14,
                position: 'sticky',
                top: 68,
                alignSelf: 'start',
              }}
            >
              <div className="ps-section-head">
                <div className="ps-kicker" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Sparkles size={14} /> Deadline Calculator
                </div>
                <span className="ps-pill ps-pill-neutral" style={{ fontSize: 10 }}>
                  {jurMeta.shortCode}
                </span>
              </div>

              <p style={{ margin: 0, fontSize: 12.5, color: 'var(--color-muted)' }}>
                Calculates statutory due dates using {jurMeta.label} or universal turnaround schedules and applies them directly to any hearing.
              </p>

              <div className="field">
                <label>Target Hearing</label>
                <select
                  className="input"
                  style={{ width: '100%', fontSize: 12.5 }}
                  value={calcJobId}
                  onChange={(e) => {
                    const jId = e.target.value;
                    setCalcJobId(jId);
                    const matched = jobs.find((j) => j.job_id === jId);
                    if (matched?.hearing_date) setCalcBaseDate(matched.hearing_date);
                  }}
                >
                  {jobs.map((j) => (
                    <option key={j.job_id} value={j.job_id}>
                      {j.case} ({j.hearing_date || 'No date'})
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label>Applicable Statutory / Turnaround Rule</label>
                <select
                  className="input"
                  style={{ width: '100%', fontSize: 12.5 }}
                  value={calcRuleId}
                  onChange={(e) => setCalcRuleId(e.target.value)}
                >
                  {activeRules.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} ({r.days} days)
                    </option>
                  ))}
                  <option value={CUSTOM_DAYS_RULE_ID}>Custom (+N Days)</option>
                </select>
              </div>

              {calcRuleId === CUSTOM_DAYS_RULE_ID && (
                <div className="field">
                  <label>Custom Days (+N)</label>
                  <input
                    type="number"
                    min={1}
                    max={730}
                    className="input tnum"
                    value={customNDays}
                    onChange={(e) => setCustomNDays(Number(e.target.value))}
                  />
                </div>
              )}

              <div className="field">
                <label>Notice of Appeal / Hearing Base Date</label>
                <input
                  type="date"
                  className="input tnum"
                  style={{ width: '100%' }}
                  value={calcBaseDate}
                  onChange={(e) => setCalcBaseDate(e.target.value)}
                />
              </div>

              <div
                style={{
                  padding: '12px 14px',
                  background: 'var(--color-neutral-100)',
                  border: '1px solid var(--color-divider)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                }}
              >
                <span className="ps-kicker">Projected Statutory Filing Deadline</span>
                <div style={{ fontSize: 20, fontWeight: 800, color: 'var(--color-text)' }}>
                  {calcResultDate || '—'}
                </div>
                <span style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
                  {calcCite} · {calcDays} calendar days from base date
                </span>
              </div>

              <button
                type="button"
                className="btn btn-primary"
                style={{ justifyContent: 'center' }}
                disabled={!calcJobId || !calcResultDate || busySaving}
                onClick={handleApplyCalculated}
              >
                <Check size={14} /> Apply deadline to hearing
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Edit Deadline Dialog */}
      <Dialog
        open={Boolean(editJob)}
        onClose={() => setEditJob(null)}
        title={`Set deadline: ${editJob?.case ?? ''}`}
        footer={
          <>
            <button
              type="button"
              className="btn btn-ghost"
              style={{ marginRight: 'auto' }}
              disabled={busySaving}
              onClick={() => editJob && handleSaveDeadline(editJob.job_id, null)}
            >
              Clear deadline
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setEditJob(null)}
              disabled={busySaving}
            >
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busySaving || !editDateStr}
              onClick={() => editJob && handleSaveDeadline(editJob.job_id, editDateStr)}
            >
              Save deadline
            </button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <p style={{ margin: 0, fontSize: 13 }}>
            Choose the deadline date for <b>{editJob?.case}</b>
            {editJob && showDistinctCause(editJob.case, editJob.cause) ? ` (Cause ${editJob.cause})` : ''}. This date is stored in the hearing record and appears on your docket planner.
          </p>

          <div className="field">
            <label>Filing Deadline Date</label>
            <input
              type="date"
              className="input tnum"
              value={editDateStr}
              onChange={(e) => setEditDateStr(e.target.value)}
            />
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12, color: 'var(--color-muted)', alignSelf: 'center', marginRight: 4 }}>
              Presets:
            </span>
            {[
              ['Today', 0],
              ['Expedited (+7d)', 7],
              ['+10 days (Accel)', 10],
              ['Standard (+14d)', 14],
              ['+30 days (Appeal)', 30],
            ].map(([lbl, days]) => (
              <button
                key={lbl}
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  const d = new Date();
                  d.setDate(d.getDate() + (days as number));
                  setEditDateStr(isoDay(d));
                }}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>
      </Dialog>
    </div>
  );
};
