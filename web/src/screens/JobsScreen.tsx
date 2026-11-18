import React, { useMemo, useState } from 'react';
import { ChainAlerts } from '../components/ChainAlerts';
import { InboxIndicator } from '../components/WatchFolder';
import {
  Download,
  FolderOpen,
  Plus,
  Trash2,
  Calendar,
  ArrowRight,
  CheckCircle2,
  Edit2,
  ChevronDown,
  ChevronUp,
  Sparkles,
  Copy,
  Play,
  Send,
} from 'lucide-react';
import { api, ApiError } from '../api/client';
import type { JobSummary } from '../api/types';
import { Dialog } from '../components/Dialog';
import { InfoPopover } from '../components/InfoPopover';
import { StatusLabel } from '../components/StatusLabel';
import {
  buildBillingPatch,
  formatBillingCopySummary,
  getJobBillingStatus,
} from '../lib/billingTracker';
import { extractRecordBounds, mmss } from '../lib/ufmWrap';
import { jobDeadline } from './CalendarScreen';

type JobsFilter = 'all' | 'needs_input' | 'processing' | 'ready' | 'delivered';

interface JobsScreenProps {
  jobs: JobSummary[];
  onOpenWorkspace: (
    jobId: string,
    queueFilter?: 'open' | 'inaudible' | 'gap' | 'speaker' | 'name' | 'record'
  ) => void;
  onOpenDeliver: (jobId: string) => void;
  onOpenImport: () => void;
  onOpenSettings?: () => void;
  onOpenNew: () => void;
  onRefreshJobs: () => Promise<void>;
  onToast: (msg: string) => void;
  onGoCalendar?: () => void;
}

function openItemSummary(j: JobSummary): string {
  const c = j.open_items;
  const parts: string[] = [];
  if (c.inaudible) parts.push(`${c.inaudible} unclear`);
  if (c.gaps) parts.push(`${c.gaps} skipped audio`);
  if (c.speakers) parts.push(`${c.speakers} speaker check${c.speakers === 1 ? '' : 's'}`);
  if (c.names) parts.push(`${c.names} name spelling${c.names === 1 ? '' : 's'}`);
  if (c.record) parts.push(`${c.record} start/end`);
  if (c.checks_blocking) parts.push(`${c.checks_blocking} blanks/format`);
  return parts.length ? parts.join(' · ') : 'All clear';
}

function formatOnRecordMmss(j: JobSummary): { text: string; title?: string } {
  const { startMin, endMin } = extractRecordBounds(j);
  if (startMin != null && endMin != null && endMin > startMin && endMin < 900) {
    const durSec = (endMin - startMin) * 60;
    return {
      text: mmss(durSec),
      title: `On-record window: ${mmss(startMin * 60)} – ${mmss(endMin * 60)}`,
    };
  }
  if (j.duration_s && j.duration_s > 0) {
    return { text: mmss(j.duration_s), title: 'Audio duration' };
  }
  if (typeof j.body_minutes === 'number' && j.body_minutes > 0 && j.body_minutes < 900) {
    return { text: mmss(j.body_minutes * 60) };
  }
  return { text: '—' };
}

interface BlockerBadge {
  key: string;
  label: string;
  tone: 'danger' | 'warning' | 'success';
  queueFilter?: 'open' | 'inaudible' | 'gap' | 'speaker' | 'name' | 'record';
}

function getBlockerBadges(j: JobSummary): BlockerBadge[] {
  const c = j.open_items;
  const out: BlockerBadge[] = [];
  if (!j.record_confirmed && !j.delivered) {
    out.push({ key: 'unconf', label: 'Confirm Start/End', tone: 'danger', queueFilter: 'record' });
  }
  if (c.checks_blocking) {
    out.push({ key: 'block', label: `${c.checks_blocking} Blanks / Format`, tone: 'danger', queueFilter: 'open' });
  }
  if (c.inaudible) {
    out.push({ key: 'ina', label: `${c.inaudible} Unclear`, tone: 'danger', queueFilter: 'inaudible' });
  }
  if (c.gaps) {
    out.push({ key: 'gap', label: `${c.gaps} Skipped Audio`, tone: 'warning', queueFilter: 'gap' });
  }
  if (c.speakers) {
    out.push({ key: 'spk', label: `${c.speakers} Speaker${c.speakers === 1 ? '' : 's'}`, tone: 'warning', queueFilter: 'speaker' });
  }
  if (c.names) {
    out.push({ key: 'nam', label: `${c.names} Name${c.names === 1 ? '' : 's'}`, tone: 'warning', queueFilter: 'name' });
  }
  if (c.record && j.record_confirmed) {
    out.push({ key: 'rec', label: `${c.record} Start/End`, tone: 'danger', queueFilter: 'record' });
  }
  return out;
}

const isoDay = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

interface UpNextAction {
  id: string;
  jobId: string;
  kicker: string;
  tone: 'danger' | 'warning' | 'success' | 'info';
  urgency: 'high' | 'medium' | 'normal';
  title: string;
  cause: string;
  detail: string;
  actionLabel: string;
  onClick: () => void;
}

export const JobsScreen: React.FC<JobsScreenProps> = ({
  jobs,
  onOpenWorkspace,
  onOpenDeliver,
  onOpenImport,
  onOpenSettings,
  onOpenNew,
  onRefreshJobs,
  onToast,
  onGoCalendar,
}) => {
  const [filter, setFilter] = useState<JobsFilter>('all');
  const [q, setQ] = useState('');
  const [removeJob, setRemoveJob] = useState<JobSummary | null>(null);
  const [busyRemove, setBusyRemove] = useState(false);

  // Quick deadline editor modal state
  const [editDeadlineJob, setEditDeadlineJob] = useState<JobSummary | null>(null);
  const [deadlineInput, setDeadlineInput] = useState('');
  const [busySavingDeadline, setBusySavingDeadline] = useState(false);

  // Expanded row drawers (matching AutoScript quick-export drawer)
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [busyActionId, setBusyActionId] = useState<string | null>(null);

  const toggleExpand = (jobId: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(jobId)) next.delete(jobId);
      else next.add(jobId);
      return next;
    });
  };

  const today = useMemo(() => new Date(), []);
  const todayIso = useMemo(() => isoDay(today), [today]);
  const weekIso = useMemo(() => {
    const d = new Date(today);
    d.setDate(d.getDate() + 7);
    return isoDay(d);
  }, [today]);

  // Compute prioritized "Up Next" actions (max 3)
  const upNextActions = useMemo<UpNextAction[]>(() => {
    const actions: UpNextAction[] = [];

    for (const j of jobs) {
      const openTotal =
        j.open_items.inaudible +
        j.open_items.gaps +
        j.open_items.speakers +
        j.open_items.names +
        j.open_items.record;
      const dl = jobDeadline(j);

      // Priority 1: Unconfirmed record boundary window
      if (!j.record_confirmed && !j.delivered) {
        const { startMin, endMin } = extractRecordBounds(j);
        const windowStr =
          startMin != null
            ? ` (${mmss(startMin * 60)} – ${endMin != null ? mmss(endMin * 60) : 'end'})`
            : '';
        actions.push({
          id: `bounds-${j.job_id}`,
          jobId: j.job_id,
          kicker: 'CONFIRM BOUNDS',
          tone: 'danger',
          urgency: 'high',
          title: j.case,
          cause: j.cause || '',
          detail: `On-record window unconfirmed. Review machine proposal${windowStr}.`,
          actionLabel: 'Confirm bounds',
          onClick: () => onOpenWorkspace(j.job_id, 'record'),
        });
      }

      // Priority 2: Overdue or imminent statutory deadline
      if (dl && !j.delivered) {
        if (dl < todayIso) {
          actions.push({
            id: `overdue-${j.job_id}`,
            jobId: j.job_id,
            kicker: 'OVERDUE DEADLINE',
            tone: 'danger',
            urgency: 'high',
            title: j.case,
            cause: j.cause || '',
            detail: `Procedural deadline expired on ${dl}. ${openTotal} open items remain.`,
            actionLabel: 'Resolve now',
            onClick: () => onOpenWorkspace(j.job_id, 'open'),
          });
        } else if (dl <= weekIso) {
          actions.push({
            id: `soon-${j.job_id}`,
            jobId: j.job_id,
            kicker: 'DUE SOON',
            tone: 'warning',
            urgency: 'medium',
            title: j.case,
            cause: j.cause || '',
            detail:
              openTotal > 0
                ? `Due ${dl} (this week). ${openTotal} items in scoping queue.`
                : `Due ${dl} (this week). All scoping items clear — ready to export or build.`,
            actionLabel: openTotal > 0 ? 'Scoping queue' : 'Open workspace',
            onClick: () => onOpenWorkspace(j.job_id, 'open'),
          });
        }
      }

      // Priority 3: Ready to deliver
      if (j.gate?.ready && !j.delivered) {
        actions.push({
          id: `ready-${j.job_id}`,
          jobId: j.job_id,
          kicker: 'READY TO DELIVER',
          tone: 'success',
          urgency: 'medium',
          title: j.case,
          cause: j.cause || '',
          detail: `All ${j.gate.of} audit gates passed. Transcript is ready for certification & delivery.`,
          actionLabel: 'Deliver transcript',
          onClick: () => onOpenDeliver(j.job_id),
        });
      }

      // Priority 4: Active review queue
      if (openTotal > 0 && j.record_confirmed && !j.delivered) {
        const estMin = Math.max(1, Math.ceil(openTotal * 0.25));
        actions.push({
          id: `review-${j.job_id}`,
          jobId: j.job_id,
          kicker: 'RESUME REVIEW',
          tone: 'info',
          urgency: 'normal',
          title: j.case,
          cause: j.cause || '',
          detail: `${openTotal} items queued (${openItemSummary(j)}) · ~${estMin} min scoping estimate.`,
          actionLabel: `Resume review (${openTotal})`,
          onClick: () => onOpenWorkspace(j.job_id, 'open'),
        });
      }
    }

    // Sort: high urgency first, then medium, then normal
    const rank: Record<string, number> = { high: 0, medium: 1, normal: 2 };
    actions.sort((a, b) => rank[a.urgency] - rank[b.urgency]);

    // Deduplicate by job if multiple triggers fired for the same hearing, keep highest urgency
    const seenJobs = new Set<string>();
    const deduped: UpNextAction[] = [];
    for (const a of actions) {
      if (!seenJobs.has(a.jobId)) {
        seenJobs.add(a.jobId);
        deduped.push(a);
      }
      if (deduped.length >= 3) break;
    }

    return deduped;
  }, [jobs, todayIso, weekIso, onOpenWorkspace, onOpenDeliver]);

  const visible = useMemo(() => {
    const query = q.trim().toLowerCase();
    return jobs.filter((j) => {
      const openTotal =
        j.open_items.inaudible +
        j.open_items.gaps +
        j.open_items.speakers +
        j.open_items.names +
        j.open_items.record;
      const isProcessing = j.stages.some((s) => s.status === 'running' || s.status === 'queued');
      if (filter === 'needs_input' && !(!j.record_confirmed || openTotal > 0)) return false;
      if (filter === 'processing' && !isProcessing) return false;
      if (filter === 'ready' && !(j.gate?.ready && !j.delivered)) return false;
      if (filter === 'delivered' && !j.delivered) return false;

      if (!query) return true;
      return `${j.case} ${j.title ?? ''} ${j.cause ?? ''} ${j.judge ?? ''} ${j.hearing_date ?? j.date ?? ''}`
        .toLowerCase()
        .includes(query);
    });
  }, [jobs, filter, q]);

  const exportCsv = () => {
    const rows = [
      [
        'job_id',
        'case',
        'title',
        'cause',
        'hearing_date',
        'deadline',
        'body_minutes',
        'total_pages',
        'open_items',
        'gate_ready',
        'delivered',
      ],
      ...visible.map((j) => [
        j.job_id,
        j.case,
        j.title ?? '',
        j.cause ?? '',
        j.hearing_date ?? j.date ?? '',
        jobDeadline(j) ?? '',
        String(j.body_minutes ?? ''),
        String(j.pages?.total ?? ''),
        openItemSummary(j),
        String(Boolean(j.gate?.ready)),
        j.delivered?.at ?? '',
      ]),
    ];
    const csv = rows
      .map((r) => r.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(','))
      .join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'verikat-pro-jobs.csv';
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleSaveDeadline = async () => {
    if (!editDeadlineJob) return;
    setBusySavingDeadline(true);
    try {
      const val = deadlineInput.trim() || null;
      await api.updateJob(editDeadlineJob.job_id, { deadline: val });
      onToast(val ? `Updated deadline for ${editDeadlineJob.case} to ${val}.` : `Cleared deadline for ${editDeadlineJob.case}.`);
      setEditDeadlineJob(null);
      await onRefreshJobs();
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusySavingDeadline(false);
    }
  };

  const applyDeadlinePreset = (daysFromToday: number | null) => {
    if (daysFromToday === null) {
      setDeadlineInput('');
      return;
    }
    const d = new Date(today);
    d.setDate(d.getDate() + daysFromToday);
    setDeadlineInput(isoDay(d));
  };

  return (
    <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 16 }}>
      <InboxIndicator onOpenSettings={onOpenSettings} />
      <ChainAlerts jobs={jobs} onOpen={(id) => onOpenWorkspace(id)} />
      {/* "UP NEXT" COMMAND CENTER */}
      <section
        aria-label="Up next queue"
        style={{
          border: '2px solid var(--color-text)',
          background: 'var(--color-surface)',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: 'var(--shadow-md)',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 10,
            flexWrap: 'wrap',
            background: 'var(--color-text)',
            color: '#ffffff',
            padding: '10px 18px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span
              style={{
                fontFamily: "'Courier New', Courier, monospace",
                fontWeight: 800,
                fontSize: 11,
                letterSpacing: '0.08em',
                background: 'var(--color-accent)',
                color: '#ffffff',
                padding: '3px 8px',
                borderRadius: 2,
              }}
            >
              UP NEXT
            </span>
            <span style={{ fontSize: 'var(--type-section-title)', fontWeight: 800, color: '#ffffff', letterSpacing: '-0.015em' }}>
              Prioritized Proceedings and Actions
            </span>
          </div>
          {onGoCalendar && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={onGoCalendar}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                fontSize: 12,
                color: '#ffffff',
                border: '1px solid rgba(255,255,255,0.28)',
                background: 'rgba(255,255,255,0.08)',
              }}
            >
              <Calendar size={13} />
              Open Deadline Planner →
            </button>
          )}
        </div>

        <div style={{ padding: '16px 18px' }}>
          {upNextActions.length === 0 ? (
            <div
              style={{
                padding: '14px 16px',
                background: '#ffffff',
                border: '1px solid var(--color-divider)',
                fontSize: 13,
                color: 'var(--color-text)',
                display: 'flex',
                alignItems: 'center',
                gap: 10,
              }}
            >
              <CheckCircle2 size={16} style={{ color: 'var(--status-green-dot)', flexShrink: 0 }} />
              <span>All proceedings are clear. No pending gate blockers, unconfirmed bounds, or imminent deadlines.</span>
            </div>
          ) : (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(310px, 1fr))',
                gap: 14,
              }}
            >
              {upNextActions.map((action) => {
                const pillCls = `ps-pill ps-pill-${action.tone}`;
                const isPrimaryCta = action.tone === 'danger' || action.tone === 'success';
                return (
                  <div
                    key={action.id}
                    style={{
                      border: '1.5px solid var(--color-text)',
                      background: '#ffffff',
                      padding: '16px 18px',
                      display: 'flex',
                      flexDirection: 'column',
                      justifyContent: 'space-between',
                      gap: 14,
                      boxShadow: 'var(--shadow-sm)',
                    }}
                  >
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                        <span className={pillCls}>{action.kicker}</span>
                      </div>
                      <div
                        style={{
                          fontWeight: 800,
                          fontSize: 16.5,
                          color: 'var(--color-text)',
                          letterSpacing: '-0.015em',
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                        }}
                        title={action.title}
                      >
                        {action.title}
                      </div>
                      <div style={{ fontSize: 13, color: 'var(--color-neutral-800)', lineHeight: 1.45 }}>
                        {action.detail}
                      </div>
                    </div>

                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'flex-end',
                        paddingTop: 10,
                        borderTop: '1px solid var(--color-neutral-200)',
                      }}
                    >
                      <button
                        type="button"
                        className={`btn ${isPrimaryCta ? 'btn-primary' : 'btn-ink'} btn-sm`}
                        style={{
                          fontSize: 12.5,
                          padding: '6px 13px',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 6,
                        }}
                        onClick={action.onClick}
                      >
                        {action.actionLabel}
                        <ArrowRight size={13} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* FILTER BAR & ACTIONS */}
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <div className="seg">
          {(
            [
              ['all', `All (${jobs.length})`],
              ['needs_input', 'Needs input'],
              ['processing', 'Processing'],
              ['ready', 'Ready'],
              ['delivered', 'Delivered'],
            ] as [JobsFilter, string][]
          ).map(([k, lbl]) => (
            <button
              key={k}
              type="button"
              className={`seg-opt ${filter === k ? 'is-on' : ''}`}
              onClick={() => setFilter(k)}
            >
              {lbl}
            </button>
          ))}
        </div>

        <input
          className="input"
          style={{ width: 'min(260px, 100%)', minWidth: 160 }}
          placeholder="Filter jobs by case, cause, judge…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />

        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="btn btn-secondary btn-sm" onClick={exportCsv} disabled={!visible.length}>
            <Download size={14} /> Export CSV
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onOpenImport}>
            <FolderOpen size={14} /> Import existing
          </button>
        </div>
      </div>

      <div style={{ fontSize: 12, color: 'var(--color-muted)', marginTop: -4 }}>
        Expand any row (<b style={{ color: 'var(--color-text)' }}>▾</b>) for direct <b style={{ color: 'var(--color-text)' }}>DOCX</b>, CAT-ready <b style={{ color: 'var(--color-text)' }}>RTF</b>, and <b style={{ color: 'var(--color-text)' }}>TXT</b> downloads right away — <b style={{ color: 'var(--color-text)' }}>Open &amp; Review</b> (Workspace) is optional if you want in-house editing without separate CAT software.
      </div>

      {/* JOBS TABLE */}
      <div className="ps-table-wrap" style={{ background: '#ffffff', border: '1px solid var(--color-divider)' }}>
        <table className="table" style={{ tableLayout: 'fixed', width: '100%' }}>
          <colgroup>
            <col style={{ width: '28%' }} />
            <col style={{ width: '19%' }} />
            <col style={{ width: '23%' }} />
            <col style={{ width: '13%' }} />
            <col style={{ width: '17%' }} />
          </colgroup>
          <thead>
            <tr>
              <th>Case / Hearing</th>
              <th>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <span>Items to Check</span>
                  <InfoPopover
                    buttonLabel="What's this?"
                    title="What Do These Badges Mean?"
                    summary="Click any badge on a job row to jump straight to that exact spot in the transcript:"
                    items={[
                      {
                        term: 'All Clear (Green)',
                        meaning: 'Every audio spot and cover field has been checked. Ready to download Word & PDF.',
                      },
                      {
                        term: 'Blanks / Format (Red)',
                        meaning:
                          'Cover page blanks (like Cause No., Judge, or Attorney Address) still need to be filled in on the Cover & Attorneys tab.',
                      },
                      {
                        term: 'Unclear (Red)',
                        meaning: 'Spots where someone mumbled or spoke softly—listen to the short audio clip and confirm the words.',
                      },
                      {
                        term: 'Skipped Audio (Gold)',
                        meaning: 'A few seconds of sound that might be speech or just background noise.',
                      },
                      {
                        term: 'Speakers (Gold)',
                        meaning: 'Confirm which person is speaking on lines where voices sounded similar.',
                      },
                    ]}
                  />
                </span>
              </th>
              <th>Status</th>
              <th>Due / Length</th>
              <th style={{ textAlign: 'right' }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {visible.length === 0 && (
              <tr>
                <td colSpan={5} style={{ padding: 20 }}>
                  <div className="ps-empty-state">
                    <div className="ps-empty-state-title">No matching hearing jobs</div>
                    <div className="ps-empty-state-body">
                      {jobs.length === 0
                        ? 'Create a new proceeding with + New job in the header, or import an existing job.json folder from disk.'
                        : 'Clear your active filter or search term to view all proceedings.'}
                    </div>
                    {jobs.length === 0 && (
                      <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                        <button type="button" className="btn btn-primary btn-sm" onClick={onOpenNew}>
                          <Plus size={14} /> New job
                        </button>
                        <button type="button" className="btn btn-secondary btn-sm" onClick={onOpenImport}>
                          <FolderOpen size={14} /> Import existing
                        </button>
                      </div>
                    )}
                  </div>
                </td>
              </tr>
            )}
            {visible.map((j) => {
              const badges = getBlockerBadges(j);
              const dl = jobDeadline(j);
              const isOverdue = Boolean(dl && !j.delivered && dl < todayIso);
              const isDueSoon = Boolean(dl && !j.delivered && dl >= todayIso && dl <= weekIso);
              const recMmss = formatOnRecordMmss(j);
              const hasUrgent =
                isOverdue ||
                (!j.record_confirmed && !j.delivered && j.workflow_status !== 'draft') ||
                j.open_items.checks_blocking > 0 ||
                j.open_items.inaudible > 0;
              const rowCls =
                j.delivered || j.gate?.ready
                  ? 'ps-job-row-clear'
                  : hasUrgent
                    ? 'ps-job-row-urgent'
                    : 'ps-job-row-review';
              const isExpanded = expandedIds.has(j.job_id);
              const wf = j.workflow_status ?? (j.delivered ? 'delivered' : j.gate?.ready ? 'ready_for_proofreading' : j.has_transcript ? 'ready_for_editing' : 'draft');
              const rosterLabels = Object.values(j.speaker_roster?.labels ?? {}).map((s) => s.replace(/:$/, ''));
              const rosterNames = Object.values(j.speaker_roster?.names ?? {}).filter(Boolean);
              const subBits = [
                j.title && j.title !== j.case ? j.title : null,
                j.hearing_date || j.date || null,
                j.cause && !j.case.includes(j.cause) ? `Cause ${j.cause}` : null,
                j.pages?.total ? `${j.pages.total} pp` : null,
              ].filter(Boolean);

              return (
                <React.Fragment key={j.job_id}>
                  <tr className={rowCls}>
                    <td style={{ overflow: 'hidden', borderLeft: isExpanded ? '3px solid var(--color-text)' : undefined }}>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        style={{
                          padding: 0,
                          justifyContent: 'flex-start',
                          width: '100%',
                          fontWeight: 800,
                          fontSize: 15,
                          letterSpacing: '-0.015em',
                          color: 'var(--color-text)',
                          textAlign: 'left',
                          display: 'block',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                        title={j.case}
                        onClick={() => onOpenWorkspace(j.job_id)}
                      >
                        {j.case}
                      </button>
                      {subBits.length > 0 && (
                        <div
                          className="ellip"
                          style={{ fontSize: 11.5, fontWeight: 500, color: 'var(--color-neutral-700)', marginTop: 2 }}
                          title={subBits.join(' · ')}
                        >
                          {subBits.join(' · ')}
                        </div>
                      )}
                    </td>

                    {/* Second most prominent column: Open Items as scannable tinted badges */}
                    <td>
                      {wf === 'draft' && !j.has_transcript ? (
                        <span className="ps-pill ps-pill-neutral">Awaiting audio</span>
                      ) : badges.length === 0 ? (
                        <span className="ps-pill ps-pill-success">All clear</span>
                      ) : (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                          {badges.map((b) => (
                            <button
                              key={b.key}
                              type="button"
                              className={`ps-pill ps-pill-${b.tone}`}
                              style={{ cursor: 'pointer' }}
                              title={`Open ${b.label} in Workspace`}
                              onClick={() => onOpenWorkspace(j.job_id, b.queueFilter)}
                            >
                              {b.label}
                            </button>
                          ))}
                        </div>
                      )}
                    </td>

                    <td className="nowrap">
                      {wf === 'delivered' ? (
                        <StatusLabel
                          tone="success"
                          label={`Delivered v${j.delivered?.version ?? j.latest_version ?? 1}`}
                        />
                      ) : wf === 'processing' ? (
                        <StatusLabel tone="info" label="Processing…" />
                      ) : wf === 'ready_for_proofreading' ? (
                        <StatusLabel
                          tone="success"
                          label={`Ready · ${j.gate?.met ?? 0}/${j.gate?.of ?? 7}`}
                        />
                      ) : wf === 'ready_for_editing' ? (
                        <StatusLabel
                          tone="warning"
                          label="Ready for Editing"
                        />
                      ) : (
                        <StatusLabel tone="neutral" label="Draft" />
                      )}
                    </td>

                    {/* Compact Due Date + Duration column */}
                    <td className="nowrap">
                      {dl ? (
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          <span
                            className="tnum"
                            style={{
                              fontWeight: isOverdue || isDueSoon ? 700 : 500,
                              color: isOverdue
                                ? 'var(--status-red-fg)'
                                : isDueSoon
                                  ? 'var(--status-amber-fg)'
                                  : 'var(--color-neutral-600)',
                              fontFamily: 'var(--font-mono)',
                              fontSize: 11,
                            }}
                          >
                            {dl}
                          </span>
                          <button
                            type="button"
                            className="btn btn-ghost btn-icon"
                            style={{ width: 18, height: 18, padding: 0, color: 'var(--color-muted)' }}
                            title="Edit deadline"
                            onClick={() => {
                              setEditDeadlineJob(j);
                              setDeadlineInput(dl);
                            }}
                          >
                            <Edit2 size={10} />
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{
                            padding: '1px 3px',
                            fontSize: 11,
                            color: 'var(--color-neutral-600)',
                            fontFamily: 'inherit',
                            fontWeight: 500,
                          }}
                          onClick={() => {
                            setEditDeadlineJob(j);
                            setDeadlineInput('');
                          }}
                        >
                          + Deadline
                        </button>
                      )}
                      {recMmss.text !== '—' && (
                        <div
                          className="tnum"
                          style={{ fontSize: 11, color: 'var(--color-muted)', fontFamily: 'var(--font-mono)', marginTop: 1 }}
                          title={recMmss.title}
                        >
                          {recMmss.text}
                        </div>
                      )}
                    </td>

                    <td className="nowrap">
                      <div style={{ display: 'flex', gap: 4, alignItems: 'center', justifyContent: 'flex-end' }}>
                        {wf === 'draft' && j.audio_exists ? (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            style={{ padding: '4px 8px', fontSize: 11.5 }}
                            disabled={busyActionId === j.job_id}
                            onClick={async () => {
                              setBusyActionId(j.job_id);
                              try {
                                await api.autoTranscribe(j.job_id, 'none');
                                onToast(`On-device transcription queued for ${j.case} ($0.00 local compute).`);
                                await onRefreshJobs();
                              } catch (e) {
                                onToast(e instanceof ApiError ? e.message : String(e));
                              } finally {
                                setBusyActionId(null);
                              }
                            }}
                          >
                            <Play size={11} /> Transcribe
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            style={{ padding: '4px 8px', fontSize: 11.5 }}
                            title="Optional in-house editor: review flagged audio spots, fill in cover/index, or build boxed PDF (or use ▾ to export straight to Word / CAT software)"
                            onClick={() => onOpenWorkspace(j.job_id)}
                          >
                            Open &amp; Review
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-ghost btn-icon"
                          style={{
                            width: 26,
                            height: 26,
                            background: isExpanded ? 'var(--status-blue-bg)' : undefined,
                            color: isExpanded ? 'var(--status-blue-fg)' : 'var(--color-neutral-700)',
                          }}
                          aria-expanded={isExpanded}
                          aria-label={`Toggle exports drawer for ${j.case}`}
                          title="Expand quick exports (DOCX, RTF, TXT) & actions"
                          onClick={() => toggleExpand(j.job_id)}
                        >
                          {isExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                        </button>
                      </div>
                    </td>
                  </tr>

                  {isExpanded && (
                    <tr className="ps-job-drawer-row">
                      <td colSpan={5} style={{ padding: 0 }}>
                        <div className="ps-job-drawer" style={{ borderLeft: '3px solid var(--color-text)' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            {wf === 'processing' ? (
                              <span style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                                Automated transcription &amp; speaker naming running in background…
                              </span>
                            ) : j.has_transcript || wf !== 'draft' ? (
                              <div className="ps-export-group">
                                <a
                                  className="ps-export-link"
                                  href={api.exportUrl(j.job_id, 'docx')}
                                  download
                                  title="Download Microsoft Word (.docx) with speaker names"
                                >
                                  <Download size={12} /> DOCX
                                </a>
                                {(() => {
                                  const latestVerObj = j.versions?.[j.versions.length - 1];
                                  const pdfName = latestVerObj?.pdf ? latestVerObj.pdf.split(/[\\/]/).pop() : null;
                                  if (!latestVerObj || !pdfName) return null;
                                  return (
                                    <a
                                      className="ps-export-link"
                                      href={api.deliverableUrl(j.job_id, latestVerObj.version, pdfName)}
                                      download
                                      title="Download official court-boxed PDF transcript"
                                    >
                                      <Download size={12} /> PDF
                                    </a>
                                  );
                                })()}
                                <a
                                  className="ps-export-link"
                                  href={api.exportUrl(j.job_id, 'rtf')}
                                  download
                                  title="Download CAT-compatible Rich Text (.rtf) for Eclipse / Case CATalyst"
                                >
                                  <Download size={12} /> RTF
                                </a>
                                <a
                                  className="ps-export-link"
                                  href={api.exportUrl(j.job_id, 'txt')}
                                  download
                                  title="Download plain text (.txt) with resolved speaker names"
                                >
                                  <Download size={12} /> TXT
                                </a>
                                <button
                                  type="button"
                                  className="ps-export-link"
                                  disabled={busyActionId === j.job_id}
                                  title="Re-scan transcript to identify speaker names & fix spelled-out names"
                                  onClick={async () => {
                                    setBusyActionId(j.job_id);
                                    try {
                                      const res = await api.smartCleanup(j.job_id);
                                      const count = Object.keys(res.speaker_names || {}).length;
                                      onToast(`Auto-named ${count} speakers & resolved spelled-out terms for ${j.case}.`);
                                      await onRefreshJobs();
                                    } catch (e) {
                                      onToast(e instanceof ApiError ? e.message : String(e));
                                    } finally {
                                      setBusyActionId(null);
                                    }
                                  }}
                                >
                                  <Sparkles size={12} />
                                  {busyActionId === j.job_id ? 'Naming…' : 'Auto-Name'}
                                </button>
                              </div>
                            ) : (
                              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                                <span style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                                  No transcript generated yet.
                                </span>
                                <button
                                  type="button"
                                  className="btn btn-primary btn-sm"
                                  disabled={busyActionId === j.job_id}
                                  onClick={async () => {
                                    setBusyActionId(j.job_id);
                                    try {
                                      await api.autoTranscribe(j.job_id);
                                      onToast(`Started on-device transcription for ${j.case} ($0.00 local compute).`);
                                      await onRefreshJobs();
                                    } catch (e) {
                                      onToast(e instanceof ApiError ? e.message : String(e));
                                    } finally {
                                      setBusyActionId(null);
                                    }
                                  }}
                                >
                                  <Sparkles size={12} />
                                  {busyActionId === j.job_id ? 'Starting…' : 'Transcribe Now'}
                                </button>
                              </div>
                            )}

                            {(rosterLabels.length > 0 || rosterNames.length > 0) && (
                              <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
                                {(rosterLabels.length > 0 ? rosterLabels : rosterNames).slice(0, 5).map((lbl) => (
                                  <span key={lbl} className="ps-pill ps-pill-neutral">
                                    {lbl}
                                  </span>
                                ))}
                              </div>
                            )}
                          </div>

                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            {j.gate?.ready && !j.delivered ? (
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                disabled={busyActionId === j.job_id}
                                title="Save final Word & PDF package to your local delivered folder and mark this job as Delivered"
                                onClick={async () => {
                                  setBusyActionId(j.job_id);
                                  try {
                                    const ver =
                                      j.versions?.[j.versions.length - 1]?.version ??
                                      j.latest_version ??
                                      1;
                                    const res = await api.deliver(j.job_id, ver);
                                    onToast(
                                      `Marked "${j.case}" as Delivered (v${ver}) and saved final package to ${res.to || 'local output folder'}.`
                                    );
                                    await onRefreshJobs();
                                  } catch (e) {
                                    onToast(e instanceof ApiError ? e.message : String(e));
                                  } finally {
                                    setBusyActionId(null);
                                  }
                                }}
                              >
                                <Send size={12} /> Mark as Delivered / Save Final Package
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                title={
                                  j.delivered
                                    ? 'Open 4. Final Checklist in Workspace to view delivered files or rebuild'
                                    : 'Open 4. Final Checklist in Workspace to complete remaining readiness items'
                                }
                                onClick={() => onOpenDeliver(j.job_id)}
                              >
                                {j.delivered
                                  ? `Delivered Package (v${j.delivered.version ?? 1})`
                                  : `Final Checklist (${j.gate?.met ?? 0}/${j.gate?.of ?? 7})`}
                              </button>
                            )}
                            {(() => {
                              const bst = getJobBillingStatus(j);
                              return (
                                <>
                                  <StatusLabel
                                    tone={bst === 'paid' ? 'success' : bst === 'billed' ? 'warning' : 'neutral'}
                                    label={bst === 'paid' ? 'Paid' : bst === 'billed' ? 'Billed' : 'Unbilled'}
                                  />
                                  <button
                                    type="button"
                                    className={bst === 'unbilled' ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                                    disabled={busyActionId === j.job_id}
                                    onClick={async () => {
                                      setBusyActionId(j.job_id);
                                      try {
                                        const next = bst === 'unbilled' ? 'billed' : 'unbilled';
                                        await api.updateJob(j.job_id, buildBillingPatch(j, next));
                                        onToast(
                                          next === 'billed'
                                            ? `Marked "${j.case}" as Billed.`
                                            : `Reset "${j.case}" to Unbilled.`
                                        );
                                        await onRefreshJobs();
                                      } catch (e) {
                                        onToast(e instanceof ApiError ? e.message : String(e));
                                      } finally {
                                        setBusyActionId(null);
                                      }
                                    }}
                                  >
                                    {bst === 'unbilled' ? 'Mark as Billed' : 'Unmark Billed'}
                                  </button>
                                  <button
                                    type="button"
                                    className={bst === 'billed' ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                                    disabled={busyActionId === j.job_id}
                                    onClick={async () => {
                                      setBusyActionId(j.job_id);
                                      try {
                                        const next = bst === 'paid' ? 'billed' : 'paid';
                                        await api.updateJob(j.job_id, buildBillingPatch(j, next));
                                        onToast(
                                          next === 'paid'
                                            ? `Marked "${j.case}" as Paid.`
                                            : `Reverted "${j.case}" to Billed / Pending.`
                                        );
                                        await onRefreshJobs();
                                      } catch (e) {
                                        onToast(e instanceof ApiError ? e.message : String(e));
                                      } finally {
                                        setBusyActionId(null);
                                      }
                                    }}
                                  >
                                    {bst === 'paid' ? 'Paid ✓' : 'Mark as Paid'}
                                  </button>
                                  <button
                                    type="button"
                                    className="btn btn-secondary btn-sm"
                                    title="Copy plain-text billing summary to clipboard"
                                    onClick={() => {
                                      const txt = formatBillingCopySummary(j);
                                      navigator.clipboard?.writeText(txt);
                                      onToast(`Copied: ${txt}`);
                                    }}
                                  >
                                    <Copy size={12} /> Copy Summary
                                  </button>
                                </>
                              );
                            })()}
                            {j.job_path && (
                              <button
                                type="button"
                                className="btn btn-ghost btn-icon"
                                title={`Copy folder path: ${j.job_path}`}
                                onClick={() => {
                                  navigator.clipboard?.writeText(j.job_path!);
                                  onToast('Copied job path to clipboard.');
                                }}
                              >
                                <Copy size={13} />
                              </button>
                            )}
                            <button
                              type="button"
                              className="btn btn-ghost btn-icon"
                              style={{ color: 'var(--color-accent)' }}
                              title={`Remove ${j.case}`}
                              aria-label={`Remove ${j.case}`}
                              onClick={() => setRemoveJob(j)}
                            >
                              <Trash2 size={14} />
                            </button>
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* QUICK DEADLINE EDIT MODAL */}
      <Dialog
        open={Boolean(editDeadlineJob)}
        onClose={() => setEditDeadlineJob(null)}
        title={`Set Deadline · ${editDeadlineJob?.case ?? ''}`}
        footer={
          <>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setEditDeadlineJob(null)}
              disabled={busySavingDeadline}
            >
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busySavingDeadline}
              onClick={handleSaveDeadline}
            >
              {busySavingDeadline ? 'Saving…' : 'Save Deadline'}
            </button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <p style={{ margin: 0, fontSize: 13, color: 'var(--color-muted)' }}>
            Specify the filing deadline or turnaround target for this proceeding.
          </p>

          <div>
            <label style={{ display: 'block', fontSize: 11.5, fontWeight: 700, marginBottom: 5 }}>
              DEADLINE DATE (YYYY-MM-DD)
            </label>
            <input
              type="date"
              className="input"
              style={{ width: '100%', fontFamily: 'ui-monospace, monospace' }}
              value={deadlineInput}
              onChange={(e) => setDeadlineInput(e.target.value)}
            />
          </div>

          <div>
            <label style={{ display: 'block', fontSize: 11, fontWeight: 700, color: 'var(--color-muted)', marginBottom: 6 }}>
              QUICK PRESETS &amp; TEXAS STATUTORY RULES
            </label>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => applyDeadlinePreset(0)}
              >
                Today
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => applyDeadlinePreset(7)}
              >
                +7 Days
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => applyDeadlinePreset(10)}
                title="Tex. R. App. P. 35.1(b) Accelerated Appeal"
              >
                +10d (TRAP 35.1(b))
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => applyDeadlinePreset(14)}
                title="Standard 14-day turnaround"
              >
                +14d (Expedited)
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => applyDeadlinePreset(30)}
                title="Tex. R. App. P. 35.1(a) Standard Notice of Appeal"
              >
                +30d (TRAP 35.1(a))
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ color: 'var(--color-accent)' }}
                onClick={() => applyDeadlinePreset(null)}
              >
                Clear Deadline
              </button>
            </div>
          </div>
        </div>
      </Dialog>

      {/* REMOVE JOB DIALOG */}
      <Dialog
        open={Boolean(removeJob)}
        onClose={() => setRemoveJob(null)}
        title={`Remove job "${removeJob?.case ?? ''}" from workspace?`}
        footer={
          <>
            <button type="button" className="btn btn-secondary" onClick={() => setRemoveJob(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busyRemove}
              onClick={async () => {
                if (!removeJob) return;
                setBusyRemove(true);
                try {
                  await api.deleteJob(removeJob.job_id, false);
                  onToast(`Removed ${removeJob.case} from workspace registry (files on disk kept).`);
                  setRemoveJob(null);
                  await onRefreshJobs();
                } catch (e) {
                  onToast(e instanceof ApiError ? e.message : String(e));
                } finally {
                  setBusyRemove(false);
                }
              }}
            >
              Remove from list
            </button>
          </>
        }
      >
        <p style={{ margin: 0 }}>
          Removes this hearing from the VeriKat Pro list. Underlying transcript and audio files in the job folder
          stay untouched on disk.
        </p>
      </Dialog>
    </div>
  );
};
