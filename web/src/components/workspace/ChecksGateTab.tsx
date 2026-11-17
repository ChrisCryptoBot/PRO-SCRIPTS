import React from 'react';
import { AlertCircle, AlertTriangle, Check, Clock, Send, RefreshCw, Download, Copy } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { CheckItem, GateResponse, JobSummary, VersionRow } from '../../api/types';
import { InfoPopover } from '../InfoPopover';
import { StatusLabel } from '../StatusLabel';
import {
  buildBillingPatch,
  formatBillingCopySummary,
  getJobBillingStatus,
  getJobPagesForBilling,
  getJobRatePerPage,
  type JobBillingStatus,
} from '../../lib/billingTracker';
import { getGateVisual, resolveGateRowState, summarizeGate } from '../../lib/gateState';

interface ChecksGateTabProps {
  jobId?: string;
  job?: JobSummary | null;
  gate: GateResponse | null;
  checks: CheckItem[];
  versions: VersionRow[];
  delivered?: JobSummary['delivered'];
  building: boolean;
  delivering?: boolean;
  onBuild: (pdf: boolean) => void;
  onDeliver: () => void;
  onJumpToPageLine: (pageLine: string) => void;
  onOpenQueue?: (filter: 'open' | 'inaudible' | 'gap' | 'speaker' | 'name' | 'record') => void;
  onRefresh?: () => Promise<void> | void;
  onToast?: (msg: string) => void;
}

export const ChecksGateTab: React.FC<ChecksGateTabProps> = ({
  jobId,
  job = null,
  gate,
  checks,
  versions,
  delivered,
  building,
  delivering = false,
  onBuild,
  onDeliver,
  onJumpToPageLine,
  onOpenQueue,
  onRefresh,
  onToast,
}) => {
  const [billingBusy, setBillingBusy] = React.useState(false);
  const [overridingRow, setOverridingRow] = React.useState<string | null>(null);
  const [overrideReason, setOverrideReason] = React.useState('');
  const [overrideBusy, setOverrideBusy] = React.useState(false);

  const handleOverride = async (rowId: string) => {
    if (!jobId) return;
    const reason = overrideReason.trim();
    const minLen = gate?.overrides?.min_reason ?? 10;
    if (reason.length < minLen) {
      onToast?.(`Type the reason for the override (at least ${minLen} characters).`);
      return;
    }
    setOverrideBusy(true);
    try {
      await api.overrideGate(jobId, rowId, reason);
      setOverridingRow(null);
      setOverrideReason('');
      onToast?.('Checklist item overridden and logged to delivery record.');
      await onRefresh?.();
    } catch (err) {
      onToast?.(err instanceof ApiError ? err.message : String(err));
    } finally {
      setOverrideBusy(false);
    }
  };

  const blocking = checks.filter((c) => Boolean(c.blocking) || c.severity === 'blocking');
  const advisory = checks.filter((c) => !(Boolean(c.blocking) || c.severity === 'blocking'));
  const latestVersion =
    versions[versions.length - 1]?.version ??
    delivered?.version ??
    1;

  return (
    <div style={{ padding: '20px 24px 36px', height: '100%', overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h4 style={{ margin: 0 }}>Final Readiness Checklist and Delivery</h4>
            <InfoPopover
              buttonLabel="What is this page?"
              title="How the Final Readiness Checklist Works"
              summary={`Before sending a transcript to a judge, attorney, or firm, VeriKat Pro automatically checks ${gate?.of ?? 8} court-reporting requirements so no blank fields or formatting issues slip through.`}
              items={[
                {
                  term: `${gate?.of ?? 8} Quality Checks (Left Column)`,
                  meaning:
                    'Checks that all flagged audio spots were reviewed, the on-record start/end times were confirmed, no [BLANK] placeholders remain on the cover page, and the Word & PDF page counts match.',
                },
                {
                  term: 'Must-Fix vs. Optional Note (Right Column)',
                  meaning:
                    '"Must Fix" means a required blank (like [CAUSE] or [Judge]) still needs to be filled in on the Cover & Attorneys tab, or a line exceeds 55 characters. "Optional Note" is an allowed blank (like an unknown SBOT bar number).',
                },
                {
                  term: 'Mark as Delivered / Save Final Package',
                  meaning:
                    'Once every check is passed or overridden, clicking "Mark as Delivered / Save Final Package" copies your finished Word (.docx) and PDF files into your local delivered folder and marks the job as Delivered on the Jobs screen.',
                },
              ]}
            />
          </div>
          <span style={{ fontSize: 12.5, color: 'var(--color-neutral-700)' }}>
            Automatic {gate?.of ?? 8}-point check to make sure your Word (.docx) and PDF files are 100% ready for court delivery.
          </span>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          {delivered && (
            <StatusLabel
              tone="success"
              label={`Delivered v${delivered.version ?? latestVersion}`}
            />
          )}
          <button
            type="button"
            className="btn btn-secondary"
            disabled={building || delivering}
            onClick={() => onBuild(false)}
            title="Build a fresh Microsoft Word (.docx) file from your current edits"
          >
            <RefreshCw size={13} /> Update Word (.docx)
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={building || delivering}
            onClick={() => onBuild(true)}
            title="Build fresh Microsoft Word (.docx) and court-boxed PDF files"
          >
            {building ? 'Building files…' : 'Update Word + PDF'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!gate?.ready || delivering || building}
            onClick={onDeliver}
            title={
              gate?.ready
                ? 'Save final Word & PDF package to your local delivered folder and mark this job as Delivered'
                : 'Complete the remaining checklist items below to unlock final delivery'
            }
          >
            <Send size={13} />{' '}
            {delivering
              ? 'Saving Final Package…'
              : delivered
                ? `Save Final Package Again (v${latestVersion})`
                : 'Mark as Delivered / Save Final Package'}
          </button>
        </div>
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
        <b>In plain English:</b> You don&apos;t have to manually check line lengths or hunt for empty brackets. As you finish reviewing flagged audio spots in <b>1. Transcript &amp; Audio</b> and fill in the case blanks in <b>2. Cover &amp; Attorneys</b>, these {gate?.of ?? 8} items check themselves off automatically.
      </div>

      <div className="ps-split-2" style={{ alignItems: 'start' }}>
        <section className="ps-section">
          {(() => {
            const gs = summarizeGate(gate);
            return (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span className="ps-kicker">{gate ? `${gate.of}-point readiness checklist` : 'Readiness checklist'}</span>
                <StatusLabel tone={gs.tone} label={gate ? gs.label : 'Loading'} />
              </div>
            );
          })()}
          <div>
            {(gate?.rows ?? []).map((row) => {
              const vis = getGateVisual(row);
              const isPassed = vis.state === 'passed';
              const handleJump = () => {
                if (row.id === 'record') onOpenQueue?.('record');
                else if (row.id === 'inaudible') onOpenQueue?.('inaudible');
                else if (row.id === 'gaps' || row.id === 'undrafted') onOpenQueue?.('gap');
                else if (row.id === 'speakers') onOpenQueue?.('speaker');
                else if (row.id === 'names') onOpenQueue?.('name');
                else if (row.id === 'checks' || row.id === 'current') onBuild(true);
              };
              const isActionable =
                !isPassed &&
                !row.overridden &&
                (row.id === 'checks' || row.id === 'current' || Boolean(onOpenQueue));
              return (
                <div
                  key={row.id}
                  data-gate-state={vis.state}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '20px minmax(0, 1fr) auto',
                    gap: 10,
                    alignItems: 'start',
                    padding: '9px 0',
                    borderTop: '1px solid var(--color-divider)',
                  }}
                >
                  <span
                    style={{
                      width: 17,
                      height: 17,
                      marginTop: 2,
                      display: 'grid',
                      placeItems: 'center',
                      background: vis.bgColor,
                      border: `1.5px solid ${vis.borderColor}`,
                      color: vis.fgColor,
                    }}
                  >
                    {row.overridden ? (
                      <Check size={11} />
                    ) : vis.state === 'passed' ? (
                      <Check size={11} />
                    ) : vis.state === 'stale' ? (
                      <Clock size={11} />
                    ) : vis.state === 'flagged' ? (
                      <AlertTriangle size={11} />
                    ) : (
                      <AlertCircle size={11} />
                    )}
                  </span>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 13 }}>{row.label}</div>
                    {row.overridden ? (
                      <div style={{ fontSize: 11, color: 'var(--color-neutral-700)', marginTop: 2 }}>
                        Overridden by {row.overridden.by}: &ldquo;{row.overridden.reason}&rdquo; ({row.detail})
                      </div>
                    ) : isActionable ? (
                      <button
                        type="button"
                        onClick={handleJump}
                        title={
                          row.id === 'checks' || row.id === 'current'
                            ? 'Click to build a fresh Word & PDF copy now'
                            : 'Click to jump directly to this review queue'
                        }
                        style={{
                          border: 0,
                          background: 'transparent',
                          padding: 0,
                          margin: 0,
                          font: 'inherit',
                          fontSize: 12,
                          color: vis.fgColor,
                          textDecoration: 'underline',
                          textUnderlineOffset: 2,
                          cursor: 'pointer',
                          textAlign: 'left',
                        }}
                      >
                        {row.detail} →
                      </button>
                    ) : (
                      <div style={{ fontSize: 12, color: isPassed ? 'var(--color-neutral-700)' : vis.fgColor }}>
                        {row.detail}
                      </div>
                    )}
                    {row.overridable && !row.overridden && gate?.overrides?.enabled && (
                      <div style={{ marginTop: 4 }}>
                        {overridingRow === row.id ? (
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}>
                            <input
                              type="text"
                              placeholder={`Reason for override (min ${gate.overrides?.min_reason ?? 10} chars)…`}
                              value={overrideReason}
                              onChange={(e) => setOverrideReason(e.target.value)}
                              style={{ fontSize: 12, padding: '4px 8px', borderRadius: 4, border: '1px solid var(--color-divider)' }}
                              disabled={overrideBusy}
                            />
                            <div style={{ display: 'flex', gap: 6 }}>
                              <button
                                type="button"
                                className="btn btn-secondary"
                                style={{ fontSize: 11, padding: '2px 8px' }}
                                disabled={overrideBusy || overrideReason.trim().length < (gate.overrides?.min_reason ?? 10)}
                                onClick={() => handleOverride(row.id)}
                              >
                                {overrideBusy ? 'Saving…' : 'Confirm Override'}
                              </button>
                              <button
                                type="button"
                                className="btn btn-secondary"
                                style={{ fontSize: 11, padding: '2px 8px' }}
                                disabled={overrideBusy}
                                onClick={() => {
                                  setOverridingRow(null);
                                  setOverrideReason('');
                                }}
                              >
                                Cancel
                              </button>
                            </div>
                          </div>
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setOverridingRow(row.id);
                              setOverrideReason('');
                            }}
                            style={{
                              border: 0,
                              background: 'transparent',
                              padding: 0,
                              fontSize: 11,
                              color: 'var(--color-neutral-600)',
                              textDecoration: 'underline',
                              cursor: 'pointer',
                            }}
                          >
                            Override with reason…
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                  <span className={`ps-pill ${vis.pillClass}`} style={{ marginTop: 2 }}>
                    {vis.badgeText}
                  </span>
                </div>
              );
            })}
          </div>
        </section>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 22 }}>
          <section className="ps-section">
            <span className="ps-kicker">
              Blank fields &amp; line-length checks ({blocking.length} must fix · {advisory.length} optional notes)
            </span>
            {(() => {
              const checksRow = gate?.rows.find((r) => r.id === 'checks');
              const checksState = checksRow ? resolveGateRowState(checksRow) : versions.length === 0 ? 'failed' : 'passed';
              if (checks.length === 0) {
                if (checksState === 'failed' || versions.length === 0) {
                  return (
                    <p style={{ margin: 0, fontSize: 13, color: 'var(--status-red-fg)', fontWeight: 600 }}>
                      Format checks have not run (no valid build yet or build failed). Build a copy above to run blank and line-length checks.
                    </p>
                  );
                }
                if (checksState === 'stale') {
                  return (
                    <p style={{ margin: 0, fontSize: 13, color: 'var(--status-amber-fg)', fontWeight: 600 }}>
                      Stale — the transcript or cover fields changed after the last build. Rebuild to verify blank fields and line lengths.
                    </p>
                  );
                }
                return (
                  <p style={{ margin: 0, fontSize: 13, color: 'var(--status-green-fg)' }}>
                    All clear — no missing cover page blanks or line-length issues found across any page.
                  </p>
                );
              }
              return (
              <div className="ps-table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Priority</th>
                      <th>Page : Line</th>
                      <th>What Needs Attention</th>
                    </tr>
                  </thead>
                  <tbody>
                    {checks.map((c, idx) => {
                      const isBlock = Boolean(c.blocking) || c.severity === 'blocking';
                      return (
                        <tr key={idx}>
                          <td>
                            <StatusLabel tone={isBlock ? 'accent' : 'muted'} label={isBlock ? 'Must Fix' : 'Optional Note'} />
                          </td>
                          <td className="nowrap">
                            {c.page_line ? (
                              <button
                                type="button"
                                className="btn btn-ghost"
                                style={{ padding: 0, fontSize: 12 }}
                                title="Click to jump directly to this page and line in the transcript"
                                onClick={() => onJumpToPageLine(c.page_line!)}
                              >
                                {c.page_line}
                              </button>
                            ) : (
                              '—'
                            )}
                          </td>
                          <td>{c.message}</td>
                        </tr>
                      );
                    })}
                    </tbody>
                  </table>
                </div>
              );
            })()}
          </section>

          {job && (
            <section className="ps-section">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                <span className="ps-kicker">Internal Billing &amp; Payout Status</span>
                {(() => {
                  const bst = getJobBillingStatus(job);
                  return (
                    <StatusLabel
                      tone={bst === 'paid' ? 'success' : bst === 'billed' ? 'accent' : 'muted'}
                      label={bst === 'paid' ? 'PAID' : bst === 'billed' ? 'BILLED' : 'UNBILLED'}
                    />
                  );
                })()}
              </div>
              <div style={{ fontSize: 12.5, color: 'var(--color-neutral-700)' }}>
                {(() => {
                  const pages = getJobPagesForBilling(job);
                  const rate = getJobRatePerPage(job);
                  return (
                    <span className="tnum">
                      {pages} pp × ${rate.toFixed(2)} = <b>${(pages * rate).toFixed(2)}</b> · Internal tracker only (no client invoice template generated)
                    </span>
                  );
                })()}
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                {(() => {
                  const bst = getJobBillingStatus(job);
                  const updateStatus = async (next: JobBillingStatus) => {
                    if (!jobId) return;
                    setBillingBusy(true);
                    try {
                      await api.updateJob(jobId, buildBillingPatch(job, next));
                      await onRefresh?.();
                      onToast?.(
                        next === 'paid'
                          ? `Marked ${job.case || job.title} as Paid`
                          : next === 'billed'
                            ? `Marked ${job.case || job.title} as Billed`
                            : `Reset ${job.case || job.title} to Unbilled`
                      );
                    } catch (e) {
                      onToast?.(e instanceof ApiError ? e.message : String(e));
                    } finally {
                      setBillingBusy(false);
                    }
                  };
                  return (
                    <>
                      <button
                        type="button"
                        className={bst === 'unbilled' ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                        disabled={billingBusy}
                        onClick={() => updateStatus(bst === 'unbilled' ? 'billed' : 'unbilled')}
                      >
                        {bst === 'unbilled' ? 'Mark as Billed' : 'Unmark Billed'}
                      </button>
                      <button
                        type="button"
                        className={bst === 'billed' ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                        disabled={billingBusy}
                        onClick={() => updateStatus(bst === 'paid' ? 'billed' : 'paid')}
                      >
                        {bst === 'paid' ? 'Paid ✓ (Toggle)' : 'Mark as Paid'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => {
                          const summary = formatBillingCopySummary(job);
                          navigator.clipboard?.writeText(summary);
                          onToast?.(`Copied: ${summary}`);
                        }}
                      >
                        <Copy size={12} /> Copy Summary
                      </button>
                    </>
                  );
                })()}
              </div>
            </section>
          )}

          {delivered && (
            <section className="ps-section" style={{ borderTop: '2px solid var(--status-green-dot)' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                <span className="ps-kicker">Final Delivered Package</span>
                <StatusLabel tone="success" label={`Delivered · Copy #${delivered.version ?? latestVersion}`} />
              </div>
              {delivered.to && (
                <div className="ps-copy-path" title={delivered.to} style={{ marginTop: 6 }}>
                  <span>{delivered.to}</span>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ flexShrink: 0, padding: '2px 6px' }}
                    onClick={() => {
                      navigator.clipboard?.writeText(delivered.to!);
                      onToast?.('Copied delivered folder path to clipboard.');
                    }}
                  >
                    <Copy size={12} /> Copy Path
                  </button>
                </div>
              )}
              {jobId && delivered.files && delivered.files.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 8 }}>
                  {delivered.files.map((fn) => (
                    <a
                      key={fn}
                      className="btn btn-secondary btn-sm"
                      href={api.deliverableUrl(jobId, delivered.version ?? latestVersion, fn)}
                      download
                      title={`Download final delivered ${fn}`}
                    >
                      <Download size={12} /> {fn}
                    </a>
                  ))}
                </div>
              )}
            </section>
          )}

          <section className="ps-section">
            <span className="ps-kicker">Saved Word and PDF versions ({versions.length})</span>
            {versions.length === 0 ? (
              <p style={{ margin: 0, fontSize: 13, color: 'var(--color-neutral-700)' }}>
                No files built yet. Click <b>Update Word + PDF</b> above to generate your downloadable files.
              </p>
            ) : (
              <div className="ps-table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Copy</th>
                      <th>Pages</th>
                      <th>Status</th>
                      <th>Download</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...versions].reverse().map((v) => {
                      const docxName = v.docx ? v.docx.split(/[\\/]/).pop() : null;
                      const pdfName = v.pdf ? v.pdf.split(/[\\/]/).pop() : null;
                      return (
                        <tr key={v.version}>
                          <td className="tnum"><b>Copy #{v.version}</b></td>
                          <td className="tnum">
                            {v.pages ?? '—'} pages
                            {v.degraded && (
                              <div role="alert" data-testid="version-degraded" style={{ fontSize: 11.5, color: 'var(--status-red-fg)', fontWeight: 600, marginTop: 2 }}>
                                {v.degraded.note}
                              </div>
                            )}
                          </td>
                          <td>
                            <StatusLabel
                              tone={v.stale ? 'accent' : 'ink'}
                              label={v.stale ? 'Edited since build' : 'Up to date'}
                            />
                          </td>
                          <td className="nowrap">
                            {jobId && (docxName || pdfName) ? (
                              <span style={{ display: 'inline-flex', gap: 10 }}>
                                {docxName && (
                                  <a
                                    href={api.deliverableUrl(jobId, v.version, docxName)}
                                    style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 3, color: '#1D4ED8', fontWeight: 600 }}
                                    title="Download formatted Microsoft Word (.docx) transcript"
                                  >
                                    <Download size={12} /> Word (.docx)
                                  </a>
                                )}
                                {pdfName && (
                                  <a
                                    href={api.deliverableUrl(jobId, v.version, pdfName)}
                                    style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 3, color: '#1D4ED8', fontWeight: 600 }}
                                    title="Download official court-boxed PDF transcript"
                                  >
                                    <Download size={12} /> Court PDF
                                  </a>
                                )}
                              </span>
                            ) : (
                              '—'
                            )}
                          </td>
                        </tr>
                      );
                    })}
                    </tbody>
                  </table>
                </div>
              )}
          </section>
        </div>
      </div>
    </div>
  );
};
