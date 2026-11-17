import React, { useEffect, useState } from 'react';
import { AlertTriangle, Check, Send, RefreshCw, Download, Copy } from 'lucide-react';
import { api, ApiError } from '../api/client';
import type { GateResponse, JobSummary, PagesResponse } from '../api/types';
import { StatusLabel } from '../components/StatusLabel';
import {
  buildBillingPatch,
  formatBillingCopySummary,
  getJobBillingStatus,
  type JobBillingStatus,
} from '../lib/billingTracker';
import { getGateVisual } from '../lib/gateState';

interface DeliverScreenProps {
  jobs: JobSummary[];
  selectedJobId: string | null;
  onSelectJob: (jobId: string) => void;
  onOpenWorkspace: (jobId: string, tab?: 'transcript' | 'front' | 'index' | 'checks') => void;
  onRefreshJobs: () => Promise<void>;
  onToast: (msg: string) => void;
}

export const DeliverScreen: React.FC<DeliverScreenProps> = ({
  jobs,
  selectedJobId,
  onSelectJob,
  onOpenWorkspace,
  onRefreshJobs,
  onToast,
}) => {
  const activeId = selectedJobId || jobs[0]?.job_id || null;
  const summaryJob = jobs.find((j) => j.job_id === activeId) ?? null;

  const [jobDetail, setJobDetail] = useState<JobSummary | null>(null);
  const [gate, setGate] = useState<GateResponse | null>(null);
  const [pagesData, setPagesData] = useState<PagesResponse | null>(null);
  const [includePdf, setIncludePdf] = useState(true);
  const [humanFinishNote, setHumanFinishNote] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [deliveredResult, setDeliveredResult] = useState<{ to: string; files: string[] } | null>(null);

  const activeJob = jobDetail ?? summaryJob;
  const latestVersion =
    activeJob?.versions?.[activeJob.versions.length - 1]?.version ??
    activeJob?.latest_version ??
    activeJob?.delivered?.version ??
    null;

  useEffect(() => {
    if (!activeId) return;
    let active = true;
    setErr(null);
    setDeliveredResult(null);
    Promise.all([api.getJob(activeId), api.getGate(activeId), api.getPages(activeId)])
      .then(([jd, g, p]) => {
        if (!active) return;
        setJobDetail(jd);
        setGate(g);
        setPagesData(p);
      })
      .catch((e) => {
        if (active) setErr(e instanceof ApiError ? e.message : String(e));
      });
    return () => {
      active = false;
    };
  }, [activeId]);

  const buildNow = async () => {
    if (!activeId) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await api.buildVersion(activeId, includePdf);
      onToast(`Build v${res.version} queued.`);
      const [jd, g] = await Promise.all([api.getJob(activeId), api.getGate(activeId), onRefreshJobs()]);
      setJobDetail(jd);
      setGate(g);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const deliverNow = async () => {
    if (!activeId || !activeJob) return;
    const version = latestVersion ?? 1;
    setBusy(true);
    setErr(null);
    try {
      const res = await api.deliver(activeId, version);
      setDeliveredResult(res);
      onToast(`Delivered v${version} to local output folder.`);
      const [jd] = await Promise.all([api.getJob(activeId), onRefreshJobs()]);
      setJobDetail(jd);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (!activeId || !activeJob) {
    return <div style={{ padding: 28 }}>Select or import a job first to review delivery.</div>;
  }

  const deliveryPath = deliveredResult?.to || activeJob.delivered?.to || '';
  const deliveryFiles = deliveredResult?.files || activeJob.delivered?.files || [];

  const fileExtBadge = (filename: string) => {
    const ext = (filename.split('.').pop() || '').toUpperCase();
    const cls =
      ext === 'DOCX'
        ? 'ps-pill ps-pill-info'
        : ext === 'PDF'
          ? 'ps-pill ps-pill-danger'
          : 'ps-pill ps-pill-neutral';
    return { ext: ext || 'FILE', cls };
  };

  return (
    <div style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 18 }}>
      {/* Full Hearing Header & Selector */}
      <div
        className="ps-card-section"
        style={{ padding: '12px 16px', flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', flex: '1 1 520px', minWidth: 0 }}>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 800,
              letterSpacing: '0.08em',
              color: 'var(--color-muted)',
              fontFamily: "'Courier New', Courier, monospace",
            }}
          >
            HEARING
          </span>
          <select
            className="input"
            style={{ width: 'min(580px, 100%)', fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
            value={activeId}
            aria-label="Hearing"
            onChange={(e) => onSelectJob(e.target.value)}
          >
            {jobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {j.case}{j.cause && !j.case.includes(j.cause) ? `, Cause No. ${j.cause}` : ''} · {j.title || j.hearing_date || j.date}
              </option>
            ))}
          </select>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--color-text)' }}>
            {activeJob.case}
          </span>
          <span style={{ fontSize: 12, color: 'var(--color-muted)' }}>
            {activeJob.title || activeJob.hearing_date || activeJob.date}
          </span>
          <StatusLabel
            tone={activeJob.delivered ? 'success' : gate?.ready ? 'success' : 'warning'}
            label={activeJob.delivered ? `Delivered v${activeJob.delivered.version ?? 1}` : gate?.ready ? 'Ready to deliver' : 'Checks pending'}
          />
        </div>
      </div>

      {err && <div className="ps-alert is-accent">{err}</div>}

      <div className="ps-deliver-grid">
        {/* Left: Gate checklist (read-only validation pills, never interactive checkboxes) */}
        <section className="ps-card-section" style={{ padding: '16px' }}>
          <div className="ps-section-head">
            <div className="ps-kicker">Delivery gate</div>
            <StatusLabel
              tone={gate?.ready ? 'success' : 'danger'}
              label={gate ? (gate.ready ? 'All checks met' : `${gate.met} / ${gate.of} met`) : 'Checking…'}
            />
          </div>
          <div style={{ display: 'flex', flexDirection: 'column' }}>
            {(gate?.rows ?? []).map((row) => {
              const vis = getGateVisual(row);
              const cleared = Boolean(row.clear ?? (row.state === 'passed' || row.ok));
              return (
                <div
                  key={row.id}
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    justifyContent: 'space-between',
                    gap: 10,
                    padding: '10px 2px',
                    borderBottom: '1px solid var(--color-divider)',
                  }}
                >
                  <div style={{ fontSize: 12.5, minWidth: 0, flex: 1 }}>
                    <div style={{ fontWeight: 700, color: cleared ? 'var(--color-text)' : vis.fgColor }}>
                      {row.label}
                    </div>
                    <div style={{ color: cleared ? 'var(--color-muted)' : vis.fgColor, fontSize: 11.5, marginTop: 2 }}>
                      {row.overridden ? `Overridden: "${row.overridden.reason}" (${row.detail})` : row.detail}
                    </div>
                  </div>
                  <span
                    className={`ps-pill ${vis.pillClass}`}
                    style={{ flexShrink: 0, marginTop: 2 }}
                    title={cleared ? 'Checklist item cleared' : 'Checklist item blocked'}
                  >
                    {cleared ? <Check size={10} strokeWidth={3} /> : <AlertTriangle size={10} />}
                    {vis.badgeText}
                  </span>
                </div>
              );
            })}
          </div>
        </section>

        {/* Center: Bound 25-line UFM Preview */}
        <section className="ps-section" style={{ minWidth: 0 }}>
          <div className="ps-section-head">
            <div className="ps-kicker">
              Transcript preview ({pagesData?.total_pages ?? 0} total pages)
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => onOpenWorkspace(activeId, 'front')}
            >
              Edit front matter
            </button>
          </div>
          <div
            className="ufm-host ufm-scroll"
            style={{ maxHeight: 540, overflowY: 'auto', paddingRight: 4 }}
          >
            {(pagesData?.pages ?? []).slice(0, 4).map((pg) => (
              <div key={pg.page} className="ufm-sheet-frame" style={{ marginBottom: 14 }}>
                <div className="ufm-sheet-inner">
                  <div className="ufm-folio">
                    <span className="ufm-folio-kind">
                      {pg.page < (pagesData?.first_body_page ?? 1)
                        ? 'Front & Index'
                        : pg.page > (pagesData?.last_body_page ?? pg.page)
                          ? 'Certificate'
                          : 'Official Record · UFM 55'}
                    </span>
                    <span className="ufm-folio-num tnum">Page {pg.page}</span>
                  </div>
                  <div className="ufm">
                    {pg.lines.map((ln) => (
                      <div key={ln.n} className="ufm-line">
                        <span className="ln tnum">{ln.n}</span>
                        <span className="tx">{ln.text}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Right: Build & Deliver Actions */}
        <section className="ps-card-section" style={{ minWidth: 0, padding: '16px' }}>
          <div className="ps-section-head">
            <div className="ps-kicker">Delivery package</div>
            <StatusLabel
              tone={latestVersion != null ? 'info' : 'neutral'}
              label={latestVersion != null ? `Build v${latestVersion}` : 'No build yet'}
            />
          </div>

          <label className="checkbox" style={{ fontSize: 13 }}>
            <input
              type="checkbox"
              checked={includePdf}
              onChange={(e) => setIncludePdf(e.target.checked)}
            />
            <span className="box" />
            <span>Generate companion PDF copy</span>
          </label>

          <label className="checkbox" style={{ fontSize: 13 }}>
            <input
              type="checkbox"
              checked={humanFinishNote}
              onChange={(e) => setHumanFinishNote(e.target.checked)}
            />
            <span className="box" />
            <span>Include human-finishing QC certification</span>
          </label>

          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy}
            onClick={buildNow}
          >
            <RefreshCw size={14} /> Rebuild {latestVersion != null ? `v${latestVersion + 1}` : 'v1'}
          </button>

          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !gate?.ready}
            onClick={deliverNow}
          >
            <Send size={14} /> Deliver v{latestVersion ?? 1}
          </button>

          {(() => {
            const bst = getJobBillingStatus(activeJob);
            const setStatus = async (next: JobBillingStatus) => {
              setBusy(true);
              try {
                await api.updateJob(activeId, buildBillingPatch(activeJob, next));
                const [jd] = await Promise.all([api.getJob(activeId), onRefreshJobs()]);
                setJobDetail(jd);
                onToast(
                  next === 'paid'
                    ? `Marked ${activeJob.case} as Paid.`
                    : next === 'billed'
                      ? `Marked ${activeJob.case} as Billed.`
                      : `Reset ${activeJob.case} to Unbilled.`
                );
              } catch (e) {
                onToast(e instanceof ApiError ? e.message : String(e));
              } finally {
                setBusy(false);
              }
            };
            return (
              <div className="ps-section-hair" style={{ gap: 8, paddingTop: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span className="ps-kicker">Internal payout status</span>
                  <StatusLabel
                    tone={bst === 'paid' ? 'success' : bst === 'billed' ? 'accent' : 'muted'}
                    label={bst === 'paid' ? 'PAID' : bst === 'billed' ? 'BILLED' : 'UNBILLED'}
                  />
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  <button
                    type="button"
                    className={bst === 'unbilled' ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                    disabled={busy}
                    onClick={() => setStatus(bst === 'unbilled' ? 'billed' : 'unbilled')}
                  >
                    {bst === 'unbilled' ? 'Mark as Billed' : 'Unmark Billed'}
                  </button>
                  <button
                    type="button"
                    className={bst === 'billed' ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                    disabled={busy}
                    onClick={() => setStatus(bst === 'paid' ? 'billed' : 'paid')}
                  >
                    {bst === 'paid' ? 'Paid ✓' : 'Mark as Paid'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      const summary = formatBillingCopySummary(activeJob);
                      navigator.clipboard?.writeText(summary);
                      onToast(`Copied: ${summary}`);
                    }}
                  >
                    <Copy size={12} /> Copy Summary
                  </button>
                </div>
              </div>
            );
          })()}

          {!gate?.ready && (
            <div style={{ fontSize: 12, color: 'var(--status-red-fg)' }}>
              Delivery is locked until all {gate?.of ?? 8} gate checks pass.
            </div>
          )}

          {(deliveredResult || activeJob.delivered) && (
            <div className="ps-section-hair" style={{ minWidth: 0, gap: 8 }}>
              <div className="ps-kicker">Delivered files</div>
              {deliveryPath && (
                <div className="ps-copy-path" title={deliveryPath}>
                  <span>{deliveryPath}</span>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ flexShrink: 0, padding: '2px 6px' }}
                    onClick={() => {
                      navigator.clipboard?.writeText(deliveryPath);
                      onToast('Copied delivery folder path.');
                    }}
                  >
                    <Copy size={12} /> Copy
                  </button>
                </div>
              )}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 2 }}>
                {deliveryFiles.map((f) => {
                  const badge = fileExtBadge(f);
                  return (
                    <div key={f} style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, fontSize: 12 }}>
                      <span className={badge.cls} style={{ flexShrink: 0 }}>{badge.ext}</span>
                      {latestVersion != null && !f.startsWith('REVIEW_NOTES') ? (
                        <a
                          href={api.deliverableUrl(activeId, latestVersion, f)}
                          className="ellip"
                          title={f}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: 4, minWidth: 0, flex: 1 }}
                        >
                          <Download size={12} style={{ flexShrink: 0 }} />
                          <span className="ellip">{f}</span>
                        </a>
                      ) : (
                        <span className="ellip" title={f} style={{ minWidth: 0, flex: 1 }}>{f}</span>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
