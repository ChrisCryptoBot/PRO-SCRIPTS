import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Play, Pause, SkipBack, SkipForward, AlertTriangle, ChevronDown, ChevronUp } from 'lucide-react';
import { api } from '../api/client';
import type { GainMode, ItemKind } from '../api/types';
import { hms, mmss } from '../lib/ufmWrap';
import { InfoPopover } from './InfoPopover';

export interface TimelineTick {
  id: string;
  sec: number;
  pending: boolean;
  kind?: ItemKind;
  label: string;
}

function tickColor(kind?: ItemKind): string {
  if (kind === 'inaudible') return '#dc2626';
  if (kind === 'gap') return '#d97706';
  if (kind === 'speaker') return '#2563eb';
  if (kind === 'name') return '#0d9488';
  if (kind === 'record') return '#991b1b';
  return 'var(--color-accent)';
}

interface AudioDockProps {
  jobId: string;
  audioPresent: boolean;
  durationSec: number;
  recordStartSec: number | null;
  recordEndSec: number | null;
  currentTime: number;
  playing: boolean;
  follow: boolean;
  gain: GainMode;
  ticks?: TimelineTick[];
  selectedTickId?: string | null;
  onGainChange: (g: GainMode) => void;
  onFollowChange: (f: boolean) => void;
  onTimeChange: (t: number) => void;
  onPlayingChange: (p: boolean) => void;
  onCommitRecord: (startSec: number, endSec: number | null) => Promise<void>;
  onSelectTick?: (id: string) => void;
  clipTrigger?: { t0: number; t1: number; nonce: number } | null;
  onClipFinished?: (t0: number, t1: number) => void;
  audioRef: React.RefObject<HTMLAudioElement | null>;
}

const SPEEDS = [0.75, 1, 1.25, 1.5, 2];

export const AudioDock: React.FC<AudioDockProps> = ({
  jobId,
  audioPresent,
  durationSec,
  recordStartSec,
  recordEndSec,
  currentTime,
  playing,
  follow,
  gain,
  ticks = [],
  selectedTickId = null,
  onGainChange,
  onFollowChange,
  onTimeChange,
  onPlayingChange,
  onCommitRecord,
  onSelectTick,
  clipTrigger,
  onClipFinished,
  audioRef,
}) => {
  const waveRef = useRef<HTMLDivElement | null>(null);
  const clipAudioRef = useRef<HTMLAudioElement | null>(null);
  const [speed, setSpeed] = useState(1);
  const [zoom, setZoom] = useState<1 | 2 | 4>(1);
  const [hoverSec, setHoverSec] = useState<number | null>(null);
  const [hoverPct, setHoverPct] = useState<number>(0);
  const [dragging, setDragging] = useState<'scrub' | 'start' | 'end' | null>(null);
  const [dragStartSec, setDragStartSec] = useState<number | null>(recordStartSec);
  const [dragEndSec, setDragEndSec] = useState<number | null>(recordEndSec);
  const [audioErr, setAudioErr] = useState<string | null>(null);
  const [clipBusy, setClipBusy] = useState(false);
  const [mediaDuration, setMediaDuration] = useState<number>(0);
  const [realPeaks, setRealPeaks] = useState<number[] | null>(null);

  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem('ps_audio_dock_collapsed') === '1';
    } catch {
      return false;
    }
  });
  const [dockHeight, setDockHeight] = useState<number>(() => {
    try {
      const v = localStorage.getItem('ps_audio_dock_height');
      return v ? Math.max(90, Math.min(320, Number(v))) : 125;
    } catch {
      return 125;
    }
  });
  const [isResizing, setIsResizing] = useState(false);

  const toggleCollapsed = () => {
    setCollapsed((cur) => {
      const next = !cur;
      try {
        localStorage.setItem('ps_audio_dock_collapsed', next ? '1' : '0');
      } catch {}
      return next;
    });
  };

  const handleResizeStart = (e: React.PointerEvent) => {
    e.preventDefault();
    setIsResizing(true);
    const startY = e.clientY;
    const startH = collapsed ? 125 : dockHeight;
    if (collapsed) setCollapsed(false);

    const onPointerMove = (ev: PointerEvent) => {
      const deltaY = startY - ev.clientY;
      const newH = Math.max(70, Math.min(350, startH + deltaY));
      if (newH < 80) {
        setCollapsed(true);
      } else {
        setCollapsed(false);
        setDockHeight(newH);
      }
    };

    const onPointerUp = (ev: PointerEvent) => {
      setIsResizing(false);
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      const deltaY = startY - ev.clientY;
      const finalH = Math.max(70, Math.min(350, startH + deltaY));
      if (finalH >= 80) {
        try {
          localStorage.setItem('ps_audio_dock_height', String(Math.round(finalH)));
          localStorage.setItem('ps_audio_dock_collapsed', '0');
        } catch {}
      } else {
        try {
          localStorage.setItem('ps_audio_dock_collapsed', '1');
        } catch {}
      }
    };

    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
  };

  useEffect(() => {
    if (!audioPresent) {
      setRealPeaks(null);
      return;
    }
    let active = true;
    api
      .getWaveform(jobId, 260)
      .then((res) => {
        if (!active) return;
        if (Array.isArray(res.peaks) && res.peaks.length > 0) {
          setRealPeaks(res.peaks);
        }
        if (res.duration_s && res.duration_s > 0) {
          setMediaDuration(res.duration_s);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [jobId, audioPresent]);

  const effectiveDuration = Math.max(
    mediaDuration || durationSec || 120,
    currentTime,
    recordEndSec ?? 0,
    1
  );

  useEffect(() => {
    if (dragging !== 'start') setDragStartSec(recordStartSec);
  }, [recordStartSec, dragging]);

  useEffect(() => {
    if (dragging !== 'end') setDragEndSec(recordEndSec);
  }, [recordEndSec, dragging]);

  useEffect(() => {
    setAudioErr(null);
  }, [jobId]);

  useEffect(() => {
    if (audioRef.current) audioRef.current.playbackRate = speed;
  }, [speed, audioRef]);

  useEffect(() => {
    if (!clipTrigger || !audioPresent) return;
    const { t0, t1 } = clipTrigger;
    const el = clipAudioRef.current;
    if (!el) return;
    if (audioRef.current && !audioRef.current.paused) {
      audioRef.current.pause();
      onPlayingChange(false);
    }
    el.src = api.clipUrl(jobId, Math.max(0, t0), Math.max(t0 + 0.5, t1), gain);
    el.playbackRate = speed;
    setClipBusy(true);
    let cancelled = false;
    let timer: number | undefined;
    el.onended = () => {
      if (!cancelled) {
        if (timer) window.clearTimeout(timer);
        setClipBusy(false);
        onClipFinished?.(t0, t1);
      }
    };
    el.onerror = () => {
      if (!cancelled) {
        if (timer) window.clearTimeout(timer);
        setClipBusy(false);
        setAudioErr('Could not load clip WAV.');
      }
    };
    el.play()
      .then(() => {
        onTimeChange(t0);
        timer = window.setTimeout(() => {
          if (!cancelled) onClipFinished?.(t0, t1);
        }, 650);
      })
      .catch(() => {
        if (!cancelled) {
          setClipBusy(false);
          setAudioErr('Audio playback blocked until interaction.');
        }
      });
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [clipTrigger?.nonce]);

  const bars = useMemo(() => {
    if (realPeaks && realPeaks.length > 0) return realPeaks;
    return Array.from({ length: 260 }, (_, i) =>
      Math.min(1, Math.max(0.12, 0.2 + 0.55 * Math.abs(Math.sin(i * 0.23 + 0.8) * Math.cos(i * 0.09))))
    );
  }, [realPeaks]);

  // Zoom viewport calculations
  const viewSpan = effectiveDuration / zoom;
  const viewStart = useMemo(() => {
    if (zoom === 1) return 0;
    return Math.min(Math.max(0, currentTime - viewSpan / 2), Math.max(0, effectiveDuration - viewSpan));
  }, [zoom, currentTime, viewSpan, effectiveDuration]);
  const viewEnd = viewStart + viewSpan;

  const secToPct = (sec: number) => ((sec - viewStart) / Math.max(0.001, viewSpan)) * 100;

  const visibleBars = useMemo(() => {
    if (zoom === 1) return bars.map((amp, idx) => ({ amp, sec: (idx / Math.max(1, bars.length - 1)) * effectiveDuration }));
    const out: Array<{ amp: number; sec: number }> = [];
    for (let i = 0; i < bars.length; i++) {
      const s = (i / Math.max(1, bars.length - 1)) * effectiveDuration;
      if (s >= viewStart - 0.5 && s <= viewEnd + 0.5) {
        out.push({ amp: bars[i], sec: s });
      }
    }
    return out.length ? out : bars.map((amp, idx) => ({ amp, sec: (idx / Math.max(1, bars.length - 1)) * effectiveDuration }));
  }, [bars, zoom, viewStart, viewEnd, effectiveDuration]);

  const rulerMarks = useMemo(() => {
    const count = 5;
    return Array.from({ length: count + 1 }, (_, i) => {
      const pct = (i / count) * 100;
      const sec = viewStart + (i / count) * viewSpan;
      return { pct, label: mmss(sec) };
    });
  }, [viewStart, viewSpan]);

  const clientXToSec = (clientX: number) => {
    const rect = waveRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return { sec: 0, pct: 0 };
    const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    return { sec: viewStart + ratio * viewSpan, pct: ratio * 100 };
  };

  const togglePlay = () => {
    const el = audioRef.current;
    if (!el || !audioPresent) return;
    if (clipAudioRef.current && !clipAudioRef.current.paused) {
      clipAudioRef.current.pause();
      setClipBusy(false);
    }
    if (el.paused) {
      el.play().then(() => onPlayingChange(true)).catch(() => {
        setAudioErr('Audio unavailable or blocked.');
      });
    } else {
      el.pause();
      onPlayingChange(false);
    }
  };

  const seekBy = (delta: number) => {
    const next = Math.min(effectiveDuration, Math.max(0, currentTime + delta));
    if (audioRef.current) audioRef.current.currentTime = next;
    onTimeChange(next);
  };

  const seekTo = (sec: number) => {
    const next = Math.min(effectiveDuration, Math.max(0, sec));
    if (audioRef.current) audioRef.current.currentTime = next;
    onTimeChange(next);
  };

  const waveHeight = Math.max(30, Math.min(180, dockHeight - 75));

  const handlePointerDown = (e: React.PointerEvent, mode: 'scrub' | 'start' | 'end') => {
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    setDragging(mode);
    const { sec } = clientXToSec(e.clientX);
    if (mode === 'scrub') {
      if (audioRef.current) audioRef.current.currentTime = sec;
      onTimeChange(sec);
    } else if (mode === 'start') {
      setDragStartSec(sec);
    } else {
      setDragEndSec(sec);
    }
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    const { sec, pct } = clientXToSec(e.clientX);
    setHoverSec(sec);
    setHoverPct(pct);
    if (!dragging) return;
    if (dragging === 'scrub') {
      if (audioRef.current) audioRef.current.currentTime = sec;
      onTimeChange(sec);
    } else if (dragging === 'start') {
      setDragStartSec(Math.min(sec, (dragEndSec ?? effectiveDuration) - 0.5));
    } else {
      setDragEndSec(Math.max(sec, (dragStartSec ?? 0) + 0.5));
    }
  };

  const handlePointerUp = async () => {
    if (!dragging) return;
    const mode = dragging;
    setDragging(null);
    if (mode === 'start' || mode === 'end') {
      const nextStart = dragStartSec ?? recordStartSec ?? 0;
      const nextEnd = dragEndSec ?? recordEndSec ?? null;
      await onCommitRecord(
        Number(nextStart.toFixed(2)),
        nextEnd != null ? Number(nextEnd.toFixed(2)) : null
      );
    }
  };

  const curPct = Math.min(100, Math.max(0, secToPct(currentTime)));
  const startPct =
    dragStartSec != null ? secToPct(dragStartSec) : null;
  const endPct =
    dragEndSec != null ? secToPct(dragEndSec) : null;
  const clampedStartPct = startPct != null ? Math.min(100, Math.max(0, startPct)) : null;
  const clampedEndPct = endPct != null ? Math.min(100, Math.max(0, endPct)) : null;

  if (!audioPresent) {
    return (
      <div
        className="wave-dock"
        style={{
          padding: '8px 16px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
        }}
      >
        <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--color-text)' }}>
          No audio attached — Text &amp; Formatting Mode
        </span>
        <span style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
          Audio pipeline skipped · Edit transcript text, batch-rename speakers, and export clean DOCX / PDF
        </span>
      </div>
    );
  }

  return (
    <div className={`wave-dock ${collapsed ? 'is-collapsed' : ''}`}>
      <audio
        ref={audioRef}
        src={audioPresent ? api.audioUrl(jobId) : undefined}
        preload="metadata"
        onLoadedMetadata={(e) => {
          const d = e.currentTarget.duration;
          if (Number.isFinite(d) && d > 0) setMediaDuration(d);
        }}
        onTimeUpdate={(e) => {
          if (dragging !== 'scrub') onTimeChange(e.currentTarget.currentTime);
        }}
        onPlay={() => onPlayingChange(true)}
        onPause={() => onPlayingChange(false)}
        onError={() => {
          if (audioPresent) setAudioErr('Audio stream could not be decoded.');
        }}
      />
      <audio ref={clipAudioRef} preload="none" />

      {/* Draggable & Collapsible Resize Handle Bar */}
      <div
        className={`wave-dock-resizer ${isResizing ? 'is-active' : ''}`}
        onPointerDown={handleResizeStart}
        onDoubleClick={toggleCollapsed}
        title="Drag up/down to resize sound bar · Double-click to collapse/expand"
        style={{
          height: 10,
          marginTop: -3,
          marginBottom: 2,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          cursor: 'ns-resize',
          userSelect: 'none',
          position: 'relative',
        }}
      >
        <div
          className="wave-dock-handle"
          style={{
            width: 48,
            height: 4,
            borderRadius: 2,
            background: isResizing ? 'var(--color-accent)' : 'var(--color-divider)',
            transition: 'background 0.15s ease',
          }}
        />
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            toggleCollapsed();
          }}
          className="btn btn-ghost btn-sm"
          style={{
            position: 'absolute',
            right: 8,
            top: -3,
            height: 20,
            padding: '1px 6px',
            fontSize: 10.5,
            color: 'var(--color-muted)',
            gap: 2,
          }}
          title={collapsed ? 'Expand audio dock' : 'Collapse audio dock'}
        >
          {collapsed ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
          <span style={{ fontSize: 10 }}>{collapsed ? 'Expand Sound Bar' : 'Collapse'}</span>
        </button>
      </div>

      {collapsed ? (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            padding: '2px 0 4px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <button
              type="button"
              className="btn btn-secondary btn-icon"
              style={{ width: 26, height: 26 }}
              onClick={() => seekBy(-2)}
              disabled={!audioPresent}
              title="Back 2 seconds (Left arrow)"
              aria-label="Back 2 seconds"
            >
              <SkipBack size={12} />
            </button>
            <button
              type="button"
              className="btn btn-ink btn-icon"
              style={{ width: 26, height: 26 }}
              onClick={togglePlay}
              disabled={!audioPresent}
              title="Play / Pause (Space)"
              aria-label={playing ? 'Pause audio' : 'Play audio'}
            >
              {playing ? <Pause size={12} /> : <Play size={12} />}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-icon"
              style={{ width: 26, height: 26 }}
              onClick={() => seekBy(2)}
              disabled={!audioPresent}
              title="Forward 2 seconds (Right arrow)"
              aria-label="Forward 2 seconds"
            >
              <SkipForward size={12} />
            </button>

            <div className="tnum" style={{ font: '600 11.5px var(--font-mono)', marginLeft: 6 }}>
              {hms(currentTime)}{' '}
              <span style={{ color: 'var(--color-neutral-600)' }}>/ {hms(effectiveDuration)}</span>
            </div>

            {/* Compact scrubber line */}
            <div
              style={{
                width: 140,
                height: 5,
                background: 'var(--color-neutral-200)',
                borderRadius: 2.5,
                overflow: 'hidden',
                marginLeft: 8,
                cursor: 'pointer',
              }}
              onClick={(e) => {
                const rect = e.currentTarget.getBoundingClientRect();
                const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
                seekTo(pct * effectiveDuration);
              }}
              title="Click to seek"
            >
              <div
                style={{
                  width: `${Math.min(100, (currentTime / (effectiveDuration || 1)) * 100)}%`,
                  height: '100%',
                  background: 'var(--color-accent)',
                }}
              />
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span className="ps-kicker" style={{ fontSize: 10.5 }}>
              Audio {gain === 'none' ? 'Raw' : gain === 'agc' ? 'Auto-Level' : 'Boost ×8'} · {speed}×
            </span>
            <label className="checkbox" style={{ fontSize: 11.5 }} title="Automatically scroll the transcript page as audio plays">
              <input
                type="checkbox"
                checked={follow}
                onChange={(e) => onFollowChange(e.target.checked)}
              />
              <span className="box" />
              <span>Auto-scroll</span>
            </label>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              style={{ fontSize: 11, padding: '2px 8px', height: 24, gap: 4 }}
              onClick={toggleCollapsed}
              title="Expand full waveform scrubber"
            >
              <ChevronUp size={12} /> Full Audio Player
            </button>
          </div>
        </div>
      ) : (
        <>
          {/* Timeline strip with ruler, dedicated boundary cap lane, dense waveform, and item pin rail */}
          <div>
            <div className="wave-ruler">
              {rulerMarks.map((rm, idx) => (
                <span
                  key={idx}
                  style={{
                    position: 'absolute',
                    left: `${rm.pct}%`,
                    transform:
                      idx === 0 ? 'none' : idx === rulerMarks.length - 1 ? 'translateX(-100%)' : 'translateX(-50%)',
                  }}
                >
                  {rm.label}
                </span>
              ))}
            </div>

            <div className="wave-markers-lane" aria-hidden="true" />

            <div
              ref={waveRef}
              className="wave"
              style={{ height: waveHeight }}
              tabIndex={0}
              role="slider"
          aria-label="Audio scrubber"
          aria-valuemin={0}
          aria-valuemax={Math.round(effectiveDuration)}
          aria-valuenow={Math.round(currentTime)}
          onPointerDown={(e) => handlePointerDown(e, 'scrub')}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerLeave={() => {
            if (!dragging) setHoverSec(null);
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft') {
              e.preventDefault();
              seekBy(-2);
            } else if (e.key === 'ArrowRight') {
              e.preventDefault();
              seekBy(2);
            }
          }}
        >
          {clampedStartPct != null && (
            <div
              className="wave-onrecord"
              style={{
                left: `${clampedStartPct}%`,
                width: `${Math.max(0, (clampedEndPct ?? 100) - clampedStartPct)}%`,
              }}
            />
          )}

          {hoverSec != null && (
            <>
              {dragging !== 'scrub' && (
                <div className="wave-hover-line" style={{ left: `${hoverPct}%` }} />
              )}
              <div className="wave-tip" style={{ left: `${hoverPct}%` }}>
                {mmss(hoverSec)}
              </div>
            </>
          )}

          {/* Color-coded trouble spot vertical ticks right on the scrubber */}
          {ticks.map((tk) => {
            const pct = secToPct(tk.sec);
            if (pct < 0 || pct > 100) return null;
            const isCurrent = selectedTickId === tk.id;
            return (
              <span
                key={`scrub-${tk.id}`}
                className={`wave-scrub-tick ${isCurrent ? 'is-current' : ''}`}
                style={{
                  left: `${pct}%`,
                  background: tickColor(tk.kind),
                  opacity: tk.pending || isCurrent ? 0.9 : 0.35,
                }}
              />
            );
          })}

          <div
            style={{
              height: '100%',
              display: 'flex',
              alignItems: 'center',
              padding: '0 2px',
              gap: 1,
            }}
          >
            {visibleBars.map((bar, idx) => {
              const barPct = secToPct(bar.sec);
              const inRecord =
                (dragStartSec == null || bar.sec >= dragStartSec) &&
                (dragEndSec == null || bar.sec <= dragEndSec);
              const isPast = barPct <= curPct;
              return (
                <span
                  key={idx}
                  style={{
                    flex: '1 1 0',
                    minWidth: 1,
                    height: Math.max(3, Math.round(bar.amp * (waveHeight - 10))),
                    background: isPast
                      ? 'var(--color-text)'
                      : inRecord
                        ? 'var(--color-neutral-500)'
                        : 'var(--color-neutral-300)',
                  }}
                />
              );
            })}
          </div>

          <div className="wave-playhead" style={{ left: `${curPct}%` }} />

          {startPct != null && startPct >= 0 && startPct <= 100 && (
            <div
              className="wave-marker"
              style={{ left: `${startPct}%` }}
              title={`Record start (${mmss(dragStartSec)}). Drag to adjust.`}
              onPointerDown={(e) => handlePointerDown(e, 'start')}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
            >
              <span className="wave-marker-tag">START {mmss(dragStartSec)}</span>
            </div>
          )}
          {endPct != null && endPct >= 0 && endPct <= 100 && (
            <div
              className="wave-marker is-end"
              style={{ left: `${endPct}%` }}
              title={`Record end (${mmss(dragEndSec)}). Drag to adjust.`}
              onPointerDown={(e) => handlePointerDown(e, 'end')}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
            >
              <span className="wave-marker-tag">END {mmss(dragEndSec)}</span>
            </div>
          )}
        </div>

        {/* Dedicated bottom pin rail for review items */}
        <div className="wave-tick-rail" aria-label="Review item timeline markers">
          {ticks.map((tk) => {
            const pct = secToPct(tk.sec);
            if (pct < 0 || pct > 100) return null;
            const isCurrent = selectedTickId === tk.id;
            return (
              <button
                key={tk.id}
                type="button"
                className={`wave-item-tick ${isCurrent ? 'is-current' : ''}`}
                title={tk.label}
                style={{
                  left: `${Math.min(99.5, Math.max(0.5, pct))}%`,
                  background: tickColor(tk.kind),
                  opacity: tk.pending || isCurrent ? 1 : 0.45,
                }}
                onClick={() => onSelectTick?.(tk.id)}
              />
            );
          })}
        </div>
      </div>

      {/* Transport, Zoom, Legend & Gain Strip */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <button
            type="button"
            className="btn btn-secondary btn-icon"
            style={{ width: 28, height: 28 }}
            onClick={() => seekBy(-2)}
            disabled={!audioPresent}
            title="Back 2 seconds (Left arrow)"
            aria-label="Back 2 seconds"
          >
            <SkipBack size={13} />
          </button>
          <button
            type="button"
            className="btn btn-ink btn-icon"
            style={{ width: 30, height: 30 }}
            onClick={togglePlay}
            disabled={!audioPresent}
            title="Play / Pause (Space)"
            aria-label={playing ? 'Pause audio' : 'Play audio'}
          >
            {playing ? <Pause size={14} /> : <Play size={14} />}
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-icon"
            style={{ width: 28, height: 28 }}
            onClick={() => seekBy(2)}
            disabled={!audioPresent}
            title="Forward 2 seconds (Right arrow)"
            aria-label="Forward 2 seconds"
          >
            <SkipForward size={13} />
          </button>
        </div>

        <div className="tnum" style={{ font: '600 12px var(--font-mono)' }}>
          {hms(currentTime)}{' '}
          <span style={{ color: 'var(--color-neutral-600)' }}>/ {hms(effectiveDuration)}</span>
        </div>

        <span className="wave-transport-sep" aria-hidden="true" />

        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="ps-kicker">Audio clarity</span>
          <div className="seg">
            {(['none', 'agc', 'x8'] as GainMode[]).map((g) => (
              <button
                key={g}
                type="button"
                className={`seg-opt ${gain === g ? 'is-on' : ''}`}
                style={{ padding: '3px 8px', fontSize: 11 }}
                title={
                  g === 'none'
                    ? 'Original courtroom volume without adjustment'
                    : g === 'agc'
                      ? 'Auto-Level (AGC): automatically evens out quiet and loud voices'
                      : 'Loud Boost (×8): turns up very faint or distant voices by 8×'
                }
                onClick={() => onGainChange(g)}
              >
                {g === 'none' ? 'Original' : g === 'agc' ? 'Auto-Level' : 'Loud Boost (×8)'}
              </button>
            ))}
          </div>
          <InfoPopover
            direction="up"
            buttonLabel="Audio Help"
            title="Audio Player & Volume Controls Explained"
            summary="Use these controls when listening to flagged spots or proofreading your transcript:"
            items={[
              {
                term: 'Original (Raw Audio)',
                meaning: 'Plays the recording at its original courtroom volume with no changes.',
              },
              {
                term: 'Auto-Level (AGC — Automatic Gain Control)',
                meaning:
                  'Recommended. Automatically balances volume so quiet witnesses are easier to hear without loud voices booming.',
              },
              {
                term: 'Loud Boost (×8)',
                meaning:
                  'Multiplies volume by 8× so you can hear whispers, sidebars, or people speaking far from the microphone.',
              },
              {
                term: 'Wave Zoom (1× / 2× / 4×)',
                meaning:
                  'Magnifies the sound wave bar so you can see brief pauses and click an exact word.',
              },
              {
                term: 'Speed (0.75× to 2×)',
                meaning:
                  'Slows down fast talkers (0.75×) so you can catch every syllable, or speeds up playback.',
              },
            ]}
          />
        </div>

        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <span className="ps-kicker">Wave zoom</span>
          <div className="seg">
            {([1, 2, 4] as const).map((z) => (
              <button
                key={z}
                type="button"
                className={`seg-opt ${zoom === z ? 'is-on' : ''}`}
                style={{ padding: '3px 6px', fontSize: 11 }}
                onClick={() => setZoom(z)}
                title={`Zoom in on the audio wave (${z}x)`}
              >
                {z}×
              </button>
            ))}
          </div>
        </div>

        <button
          type="button"
          className="btn btn-secondary btn-sm tnum"
          onClick={() => setSpeed(SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length])}
          title="Click to change playback speed (0.75× slow, 1× normal, 1.25×, 1.5×, 2×)"
        >
          Speed: {speed}×
        </button>

        {clipBusy && (
          <span className="ps-kicker ps-kicker-accent">
            Playing short clip ({gain === 'none' ? 'Original' : gain === 'agc' ? 'Auto-Level' : 'Loud Boost ×8'})
          </span>
        )}
        {(audioErr || !audioPresent) && (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, color: 'var(--color-accent-700)' }}>
            <AlertTriangle size={13} />
            {!audioPresent ? 'No recording attached' : audioErr}
          </span>
        )}

        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10 }}>
          {ticks.length > 0 && (
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 10.5, fontFamily: 'var(--font-mono)', color: 'var(--color-muted)' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }} title="Red pins mark unclear or mumbled words">
                <span style={{ width: 6, height: 6, background: '#dc2626' }} /> Unclear
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }} title="Amber pins mark possible skipped speech">
                <span style={{ width: 6, height: 6, background: '#d97706' }} /> Skipped
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }} title="Blue pins mark speaker questions">
                <span style={{ width: 6, height: 6, background: '#2563eb' }} /> Speaker
              </span>
            </div>
          )}
          <label
            className="checkbox"
            style={{ fontSize: 12 }}
            title="Automatically scroll the transcript page as the audio plays"
          >
            <input
              type="checkbox"
              checked={follow}
              onChange={(e) => onFollowChange(e.target.checked)}
            />
            <span className="box" />
            <span>Auto-scroll page</span>
          </label>
        </div>
      </div>
      </>
      )}
    </div>
  );
};
