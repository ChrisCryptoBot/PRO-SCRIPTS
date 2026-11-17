import React, { useMemo } from 'react';
import type { HealthResponse, JobSummary } from '../api/types';
import { StatusLabel } from '../components/StatusLabel';
import { getJobBillingStatus, getJobPagesForBilling, getJobRatePerPage } from '../lib/billingTracker';

interface DashboardScreenProps {
  jobs: JobSummary[];
  health: HealthResponse | null;
  onOpenWorkspace: (jobId: string, queueFilter?: 'open' | 'inaudible' | 'gap' | 'speaker' | 'name' | 'record') => void;
  onOpenProcessing: (jobId: string) => void;
  onOpenDeliver: (jobId: string) => void;
  onGoJobs: () => void;
  onGoBilling: () => void;
}

const CAL_HEAD = ['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN'];

const openReview = (j: JobSummary) =>
  j.open_items.inaudible + j.open_items.gaps + j.open_items.speakers + j.open_items.names;

const deadlineOf = (j: JobSummary): string | null => {
  const d = (j.details as Record<string, unknown> | undefined)?.deadline;
  return typeof d === 'string' && /^\d{4}-\d{2}-\d{2}/.test(d) ? d.slice(0, 10) : null;
};

const isoDay = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

const money = (n: number) => `$${n.toFixed(2)}`;

/** What the job is waiting on, in the words a scopist would use. */
function currentStep(j: JobSummary): { text: string; tone: 'act' | 'wait' | 'done' } {
  if (j.delivered) return { text: 'Delivered', tone: 'done' };
  const running = j.stages.find((s) => s.status === 'running' || s.status === 'queued');
  if (running) return { text: `${running.label}…`, tone: 'wait' };
  if (j.open_items.record > 0) return { text: 'Confirm record start', tone: 'act' };
  const n = openReview(j);
  if (n > 0) return { text: `${n} review item${n === 1 ? '' : 's'}`, tone: 'act' };
  if (j.gate?.ready) return { text: 'Ready to deliver', tone: 'act' };
  const next = j.stages.find((s) => s.is_next);
  if (next) return { text: `Next: ${next.label}`, tone: 'wait' };
  return { text: 'Build and check', tone: 'wait' };
}

export const DashboardScreen: React.FC<DashboardScreenProps> = ({
  jobs,
  onOpenWorkspace,
  onOpenProcessing,
  onOpenDeliver,
  onGoJobs,
  onGoBilling,
}) => {
  const today = new Date();
  const todayIso = isoDay(today);
  const weekIso = isoDay(new Date(today.getFullYear(), today.getMonth(), today.getDate() + 7));

  const needsInput = useMemo(
    () => jobs.filter((j) => !j.delivered && (j.open_items.record > 0 || openReview(j) > 0)),
    [jobs]
  );
  const ready = useMemo(() => jobs.filter((j) => j.gate?.ready && !j.delivered), [jobs]);
  const dueSoon = useMemo(
    () =>
      jobs
        .filter((j) => !j.delivered && deadlineOf(j) && deadlineOf(j)! <= weekIso)
        .sort((a, b) => deadlineOf(a)!.localeCompare(deadlineOf(b)!)),
    [jobs, weekIso]
  );
  const billedPending = jobs.filter((j) => getJobBillingStatus(j) === 'billed');
  const billedPendingTotal = billedPending.reduce(
    (a, j) => a + getJobPagesForBilling(j) * getJobRatePerPage(j),
    0
  );

  const queues = useMemo(() => {
    const sum = { inaudible: 0, gaps: 0, speakers: 0, names: 0 };
    for (const j of jobs) {
      sum.inaudible += j.open_items.inaudible;
      sum.gaps += j.open_items.gaps;
      sum.speakers += j.open_items.speakers;
      sum.names += j.open_items.names;
    }
    const max = Math.max(1, ...Object.values(sum));
    return [
      { key: 'inaudible' as const, label: 'Inaudibles', n: sum.inaudible },
      { key: 'gap' as const, label: 'Skipped speech', n: sum.gaps },
      { key: 'speaker' as const, label: 'Speakers', n: sum.speakers },
      { key: 'name' as const, label: 'Names', n: sum.names },
    ].map((q) => ({ ...q, pct: (q.n / max) * 100 }));
  }, [jobs]);
  const firstWithQueue = (key: 'inaudible' | 'gap' | 'speaker' | 'name') =>
    jobs.find((j) => (key === 'gap' ? j.open_items.gaps : key === 'speaker' ? j.open_items.speakers : key === 'name' ? j.open_items.names : j.open_items.inaudible) > 0);

  // Deadline calendar for the current month, Monday first (6 rows)
  const cal = useMemo(() => {
    const y = today.getFullYear();
    const m = today.getMonth();
    const offset = (new Date(y, m, 1).getDay() + 6) % 7;
    const days = new Date(y, m + 1, 0).getDate();
    const byDay = new Map<number, JobSummary[]>();
    for (const j of jobs) {
      const d = deadlineOf(j);
      if (!d || j.delivered) continue;
      const [yy, mm, dd] = d.split('-').map(Number);
      if (yy === y && mm - 1 === m) byDay.set(dd, [...(byDay.get(dd) ?? []), j]);
    }
    const cells = Array.from({ length: Math.ceil((offset + days) / 7) * 7 }, (_, i) => {
      const d = i - offset + 1;
      const inMonth = d >= 1 && d <= days;
      return { i, d: inMonth ? d : null, jobs: inMonth ? byDay.get(d) ?? [] : [], today: inMonth && d === today.getDate() };
    });
    return { label: today.toLocaleDateString('en-US', { month: 'long', year: 'numeric' }), cells };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobs, todayIso]);

  const inProgress = jobs.filter((j) => !j.delivered);

  const tile = (accent: boolean): React.CSSProperties => ({
    textAlign: 'left',
    border: 0,
    background: 'transparent',
    borderTop: accent ? '2px solid var(--color-accent)' : '2px solid transparent',
    color: 'var(--color-text)',
    padding: '15px 16px',
    cursor: 'pointer',
    display: 'flex',
    flexDirection: 'column',
    gap: 4,
    minWidth: 0,
  });
  const kicker: React.CSSProperties = { fontSize: 10.5, fontWeight: 700, letterSpacing: '0.09em', textTransform: 'uppercase', color: 'var(--color-muted)' };
  const big = (accent: boolean): React.CSSProperties => ({
    fontWeight: 700,
    fontSize: 34,
    lineHeight: 1,
    fontVariantNumeric: 'tabular-nums',
    color: accent ? 'var(--color-accent-700)' : 'var(--color-text)',
  });

  if (jobs.length === 0) {
    return (
      <div className="ps-empty">
        <b>No jobs yet</b>
        <span>
          Start with New job: attach the recording, run transcription, confirm where the record starts, and review what the
          machine was unsure of.
        </span>
      </div>
    );
  }

  return (
    <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 20, maxWidth: 1400 }}>
      <div className="ps-kpi-4">
        <button
          type="button"
          className="ps-kpi-cell"
          style={tile(needsInput.length > 0)}
          onClick={() => (needsInput[0] ? (needsInput[0].open_items.record > 0 ? onOpenProcessing(needsInput[0].job_id) : onOpenWorkspace(needsInput[0].job_id, 'open')) : onGoJobs())}
        >
          <span style={{ ...kicker, color: needsInput.length ? 'var(--color-accent)' : 'var(--color-muted)' }}>
            Needs your input
          </span>
          <span style={big(needsInput.length > 0)}>{needsInput.length}</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {needsInput[0] ? `${needsInput[0].case}: ${currentStep(needsInput[0]).text}` : 'Nothing is waiting on you'}
          </span>
        </button>
        <button type="button" className="ps-kpi-cell" style={tile(false)} onClick={() => (ready[0] ? onOpenDeliver(ready[0].job_id) : onGoJobs())}>
          <span style={kicker}>Ready to deliver</span>
          <span style={big(false)}>{ready.length}</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {ready[0] ? `${ready[0].case} passed every standard` : 'Jobs appear here when every standard passes'}
          </span>
        </button>
        <button type="button" className="ps-kpi-cell" style={tile(dueSoon.length > 0)} onClick={() => (dueSoon[0] ? onOpenWorkspace(dueSoon[0].job_id) : onGoJobs())}>
          <span style={kicker}>Due in the next 7 days</span>
          <span style={big(dueSoon.length > 0)}>{dueSoon.length}</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {dueSoon[0] ? `${dueSoon[0].case} · due ${deadlineOf(dueSoon[0])}` : 'No deadlines this week'}
          </span>
        </button>
        <button type="button" className="ps-kpi-cell" style={tile(billedPending.length > 0)} onClick={onGoBilling}>
          <span style={kicker}>Billed / pending</span>
          <span style={big(billedPending.length > 0)}>{money(billedPendingTotal)}</span>
          <span className="ellip" style={{ fontSize: 12.5, color: 'var(--color-muted)' }}>
            {billedPending.length
              ? `${billedPending.length} job${billedPending.length === 1 ? '' : 's'} awaiting payment`
              : 'No pending payouts'}
          </span>
        </button>
      </div>

      <div className="ps-split-2" style={{ alignItems: 'start' }}>
        <section className="ps-section">
          <div className="ps-section-head">
            <h4>Review work waiting</h4>
            <span>open items across all jobs</span>
          </div>
          {queues.map((q) => {
            const target = firstWithQueue(q.key);
            return (
              <button
                key={q.key}
                type="button"
                disabled={!target}
                onClick={() => target && onOpenWorkspace(target.job_id, q.key)}
                className="ps-bar-row"
              >
                <span>{q.label}</span>
                <span className="ps-bar">
                  <span style={{ width: `${q.n ? Math.max(6, q.pct) : 0}%` }} />
                </span>
                <b>{q.n}</b>
              </button>
            );
          })}
        </section>

        <section className="ps-section">
          <div className="ps-section-head">
            <h4>Deadlines</h4>
            <span>{cal.label}</span>
          </div>
          <div className="ps-cal">
            {CAL_HEAD.map((h) => (
              <div key={h} className="ps-cal-head">
                {h}
              </div>
            ))}
            {cal.cells.map((c) => (
              <div key={c.i} className={`ps-cal-day${c.today ? ' is-today' : ''}${c.d == null ? ' is-outside' : ''}`}>
                <span>{c.d ?? ''}</span>
                {c.jobs.slice(0, 1).map((j) => (
                  <button key={j.job_id} type="button" className="ps-cal-chip ellip" title={`${j.case} · ${j.title ?? ''}`} onClick={() => onOpenWorkspace(j.job_id)}>
                    {j.case}
                    {c.jobs.length > 1 ? ` +${c.jobs.length - 1}` : ''}
                  </button>
                ))}
              </div>
            ))}
          </div>
          {!jobs.some((j) => deadlineOf(j)) && (
            <span style={{ fontSize: 12, opacity: 0.7 }}>Set a deadline when you create a job, or on the job in Jobs.</span>
          )}
        </section>
      </div>

      <section className="ps-section">
        <div className="ps-section-head">
          <h4>In progress</h4>
          <span>{inProgress.length} job{inProgress.length === 1 ? '' : 's'}</span>
          <button type="button" className="btn btn-ghost" style={{ marginLeft: 'auto', color: 'var(--color-text)' }} onClick={onGoJobs}>
            All jobs →
          </button>
        </div>
        {inProgress.length === 0 ? (
          <span style={{ fontSize: 13, opacity: 0.75 }}>Every job has been delivered.</span>
        ) : (
          inProgress.slice(0, 8).map((j) => {
            const step = currentStep(j);
            return (
              <button
                key={j.job_id}
                type="button"
                className="ps-job-row"
                onClick={() => (j.open_items.record > 0 || !j.stages.some((s) => s.stage === 'draft' && s.status === 'done') ? onOpenProcessing(j.job_id) : onOpenWorkspace(j.job_id))}
              >
                <span className="ellip">
                  <b>{j.case}</b> · {j.title || j.hearing_date}
                </span>
                <span className="nowrap">
                  <StatusLabel
                    tone={step.tone === 'act' ? 'accent' : step.tone === 'done' ? 'ink' : 'muted'}
                    label={step.text}
                  />
                </span>
                <span className="nowrap" style={{ opacity: 0.65 }}>{deadlineOf(j) ? `due ${deadlineOf(j)}` : ''}</span>
              </button>
            );
          })
        )}
      </section>
    </div>
  );
};
