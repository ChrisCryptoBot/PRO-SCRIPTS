import React, { useEffect, useMemo, useState } from 'react';
import { Download } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { AuditEntry } from '../../api/types';
import { InfoPopover } from '../InfoPopover';
import { StatusLabel } from '../StatusLabel';

interface AuditLogTabProps {
  jobId: string;
}

const HUMAN_ACTION_LABELS: Record<string, string> = {
  stage_run: 'Automated Step Finished',
  decided: 'Reviewed Flagged Spot',
  bulk_accepted: 'Approved Speaker Matches',
  line_edited: 'Edited Line Text',
  edited: 'Edited Line Text',
  relabelled: 'Changed Speaker Label',
  split: 'Split Paragraph into Two',
  merged: 'Combined Two Lines',
  inserted: 'Inserted New Line',
  deleted: 'Removed Line',
  record_marked: 'Set On-Record Start / End',
  front_saved: 'Saved Cover & Attorney Info',
  front_matter_written: 'Saved Cover & Attorney Info',
  index_saved: 'Saved Index Pages',
  built: 'Built Word & PDF Files',
  delivered: 'Delivered Final Transcript',
  imported: 'Imported Job',
  smart_cleanup: 'Smart Cleanup',
  billing_marked_billed: 'Marked as Billed',
  billing_marked_paid: 'Marked as Paid',
  invoice_created: 'Marked as Billed',
  invoice_issued: 'Marked as Billed',
  invoice_paid: 'Marked as Paid',
};

function friendlyActionLabel(action: string): string {
  const mapped = HUMAN_ACTION_LABELS[action];
  if (mapped) return mapped;
  return action.replace(/invoice/gi, 'billing').replace(/_/g, ' ');
}

function formatAuditValue(val: unknown): string {
  if (val == null) return '';
  if (typeof val === 'string') return val;
  if (typeof val === 'number' || typeof val === 'boolean') return String(val);
  if (Array.isArray(val)) return val.map(formatAuditValue).join(' – ');
  if (typeof val === 'object') {
    const obj = val as Record<string, unknown>;
    if ('version' in obj && 'pages' in obj) {
      return `Copy #${obj.version} (${obj.pages} pages)`;
    }
    if ('text' in obj) return String(obj.text);
    if ('action' in obj) return `${obj.action}${obj.edit ? `: "${obj.edit}"` : ''}`;
    return Object.entries(obj)
      .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${formatAuditValue(v)}`)
      .join(', ');
  }
  return String(val);
}

function friendlyAuditDetail(e: AuditEntry): string {
  if (e.action === 'stage_run' && e.stage) {
    const stageNames: Record<string, string> = {
      transcribe: 'Audio transcription',
      findcall: 'On-record start/end detection',
      gaps: 'Skipped-audio check',
      draft: 'First draft formatting',
      align: 'Audio-to-line syncing',
      recover: 'Unclear-word recovery',
      speakers: 'Speaker voice matching',
      build: 'Word & PDF file generation',
    };
    return `Completed: ${stageNames[String(e.stage)] || String(e.stage)}`;
  }
  if (e.after != null) {
    const afterStr = formatAuditValue(e.after);
    const beforeStr = e.before != null ? formatAuditValue(e.before) : '';
    return beforeStr ? `Changed from "${beforeStr}" to "${afterStr}"` : afterStr;
  }
  if (e.evidence) return formatAuditValue(e.evidence);
  if (e.stage) return `Step: ${String(e.stage)}`;
  return '—';
}

function friendlyTarget(e: AuditEntry): string {
  const parts: string[] = [];
  if (e.line_id) {
    const m = /:(\d+)$/.exec(e.line_id);
    parts.push(m ? `Line #${m[1]}` : e.line_id);
  }
  if (e.item_id) {
    parts.push(`Check ${e.item_id}`);
  }
  return parts.join(' · ') || 'Whole transcript';
}

export const AuditLogTab: React.FC<AuditLogTabProps> = ({ jobId }) => {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [filterAction, setFilterAction] = useState('all');
  const [query, setQuery] = useState('');
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getAudit(jobId)
      .then((res) => {
        if (active) setEntries(res.entries);
      })
      .catch((e) => {
        if (active) setErr(e instanceof ApiError ? e.message : String(e));
      });
    return () => {
      active = false;
    };
  }, [jobId]);

  const actions = useMemo(
    () => Array.from(new Set(entries.map((e) => e.action))).sort(),
    [entries]
  );

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return [...entries].reverse().filter((e) => {
      if (filterAction !== 'all' && e.action !== filterAction) return false;
      if (!q) return true;
      return JSON.stringify(e).toLowerCase().includes(q);
    });
  }, [entries, filterAction, query]);

  const downloadJsonl = () => {
    const body = entries.map((e) => JSON.stringify(e)).join('\n') + '\n';
    const blob = new Blob([body], { type: 'application/x-ndjson' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${jobId}-audit.jsonl`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div style={{ padding: '20px 24px 36px', height: '100%', overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h4 style={{ margin: 0 }}>Change History (Your Automatic Activity Log)</h4>
            <InfoPopover
              buttonLabel="What is this page?"
              title="Why Change History Exists"
              summary="Every time you or the computer transcribes audio, edits a line, changes a speaker's name, or creates a PDF, it is recorded here automatically with the date and time."
              items={[
                {
                  term: 'Do I need to do anything here?',
                  meaning:
                    'No! This log is completely automatic. It is kept on your computer so you always have a clear history of what was changed and when.',
                },
                {
                  term: 'Search & Filter',
                  meaning:
                    'If you ever want to see when a specific word or speaker name was changed, type it in the search box below.',
                },
              ]}
            />
          </div>
          <span style={{ fontSize: 12.5, color: 'var(--color-neutral-700)' }}>
            {entries.length} saved activity record(s) showing every edit and completed step in plain English.
          </span>
        </div>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={downloadJsonl}
          disabled={!entries.length}
          title="Download a backup file of this change history"
        >
          <Download size={13} /> Download History File
        </button>
      </div>

      {/* Plain-English explanation banner */}
      <div
        style={{
          padding: '12px 16px',
          background: 'var(--color-neutral-100)',
          border: '1px solid var(--color-divider)',
          fontSize: 12.5,
          lineHeight: 1.5,
          color: 'var(--color-neutral-800)',
        }}
      >
        <b>In plain English:</b> Think of this page as your automatic receipt book. Whenever you fix a typo, assign a speaker, or build a new PDF, VeriKat Pro writes down what changed and when. You never have to edit or manage this page.
      </div>

      {err && <div className="ps-inline-alert">{err}</div>}

      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
        <input
          className="input"
          style={{ width: 260 }}
          placeholder="Search by word, speaker, or person…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select
          className="input"
          style={{ width: 240 }}
          value={filterAction}
          onChange={(e) => setFilterAction(e.target.value)}
        >
          <option value="all">All activity ({entries.length})</option>
          {actions.map((a) => (
            <option key={a} value={a}>
              {friendlyActionLabel(a)}
            </option>
          ))}
        </select>
      </div>

      <div className="ps-table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Date &amp; Time</th>
              <th>What Happened</th>
              <th>Who</th>
              <th>Where</th>
              <th>Details (Before → After)</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((e, i) => (
              <tr key={i}>
                <td className="nowrap tnum" style={{ fontSize: 12, color: 'var(--color-neutral-700)' }}>
                  {e.ts.replace('T', ' ').slice(0, 19)}
                </td>
                <td className="nowrap">
                  <StatusLabel tone="ink" label={friendlyActionLabel(e.action)} />
                </td>
                <td className="nowrap">{e.reviewer === 'pipeline' ? 'Automated System' : e.reviewer}</td>
                <td className="nowrap" style={{ fontSize: 12 }}>
                  {friendlyTarget(e)}
                </td>
                <td style={{ fontSize: 12.5 }}>
                  {friendlyAuditDetail(e)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
