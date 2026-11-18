import React from 'react';
import { AlertTriangle } from 'lucide-react';
import type { JobSummary } from '../api/types';

/** Which jobs' unattended chains need a person, worst first: stopped, then waiting on something, then the record. */
export function jobsNeedingAction(jobs: JobSummary[]): JobSummary[] {
  const rank: Record<string, number> = { halted: 0, attention: 1, waiting_record: 2 };
  return jobs
    .filter((j) => j.chain && j.chain.state in rank)
    .sort((a, b) => rank[a.chain!.state] - rank[b.chain!.state]);
}

/** The Jobs screen's "Action required" list (E-3): a stopped chain is never silent. */
export const ChainAlerts: React.FC<{ jobs: JobSummary[]; onOpen: (jobId: string) => void }> = ({ jobs, onOpen }) => {
  const list = jobsNeedingAction(jobs);
  if (!list.length) return null;
  return (
    <section
      aria-label="Jobs that need you"
      data-testid="chain-alerts"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 4,
        padding: '8px 12px',
        border: '1px solid var(--color-divider)',
        borderRadius: 6,
        background: 'var(--color-surface)',
      }}
    >
      <div className="ps-kicker">Action required</div>
      {list.map((j) => {
        const c = j.chain!;
        const bad = c.state === 'halted';
        return (
          <div key={j.job_id} role={bad ? 'alert' : 'status'} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
            {bad && <AlertTriangle size={14} style={{ color: 'var(--status-red-fg)', flexShrink: 0 }} />}
            <span style={{ color: bad ? 'var(--status-red-fg)' : undefined, flex: 1 }}>
              <b>{j.title || j.case || j.job_id}:</b> {c.message}
            </span>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpen(j.job_id)}>
              Open
            </button>
          </div>
        );
      })}
    </section>
  );
};
