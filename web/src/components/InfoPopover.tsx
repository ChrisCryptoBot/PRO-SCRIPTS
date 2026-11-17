import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { HelpCircle, X } from 'lucide-react';

export interface InfoPopoverItem {
  term: string;
  meaning: string;
}

interface InfoPopoverProps {
  title: string;
  summary?: string;
  items?: InfoPopoverItem[];
  buttonLabel?: string;
  align?: 'left' | 'right';
  direction?: 'down' | 'up';
  width?: number;
}

export const InfoPopover: React.FC<InfoPopoverProps> = ({
  title,
  summary,
  items = [],
  buttonLabel,
  align = 'left',
  direction = 'down',
  width = 340,
}) => {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  const [coords, setCoords] = useState<{
    top?: number;
    bottom?: number;
    left: number;
    actualWidth: number;
  }>({ left: 16, actualWidth: width });

  const updatePosition = useCallback(() => {
    const btn = btnRef.current;
    if (!btn || typeof window === 'undefined') return;
    const zoom = parseFloat(getComputedStyle(document.documentElement).zoom || '1') || 1;
    const vw = window.innerWidth / zoom;
    const vh = window.innerHeight / zoom;

    const rawRect = btn.getBoundingClientRect();
    const rect = {
      left: rawRect.left / zoom,
      right: rawRect.right / zoom,
      top: rawRect.top / zoom,
      bottom: rawRect.bottom / zoom,
    };

    const inspEl = btn.closest('.ws-insp');
    const rawInspRect = inspEl?.getBoundingClientRect();
    const inspRect = rawInspRect
      ? { left: rawInspRect.left / zoom, right: rawInspRect.right / zoom }
      : null;

    const pad = 12 / zoom;
    const visLeft = inspRect ? Math.max(pad, inspRect.left + 8) : pad;
    const visRight = inspRect ? Math.min(vw - pad, inspRect.right - 8) : vw - pad;
    const availInPanel = visRight - visLeft;
    const actualWidth = Math.max(
      180,
      Math.min(width, vw - pad * 2, availInPanel >= 220 ? availInPanel : vw - pad * 2)
    );

    let left = align === 'right' ? rect.right - actualWidth : rect.left;
    if (inspEl && align === 'right') {
      left = visRight - actualWidth;
    }
    if (left + actualWidth > visRight) {
      left = visRight - actualWidth;
    }
    if (left < visLeft && visLeft + actualWidth <= vw - pad) {
      left = visLeft;
    }
    // Hard viewport guarantee in CSS-zoomed coordinates
    left = Math.min(left, vw - actualWidth - pad);
    left = Math.max(pad, left);

    if (direction === 'up') {
      setCoords({
        bottom: Math.max(pad, vh - rect.top + 6),
        left,
        actualWidth,
      });
    } else {
      setCoords({
        top: Math.max(pad, Math.min(vh - 140, rect.bottom + 6)),
        left,
        actualWidth,
      });
    }
  }, [align, direction, width]);

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
  }, [open, updatePosition]);

  // Second-pass viewport guard: if measured rendered rect still touches/exceeds viewport edge, clamp it cleanly
  useLayoutEffect(() => {
    if (!open || !popRef.current || typeof window === 'undefined') return;
    const zoom = parseFloat(getComputedStyle(document.documentElement).zoom || '1') || 1;
    const popRect = popRef.current.getBoundingClientRect();
    const maxScreenRight = window.innerWidth - 12;
    if (popRect.right > maxScreenRight) {
      const overflowCss = (popRect.right - maxScreenRight) / zoom;
      setCoords((prev) => {
        const nextLeft = Math.max(12 / zoom, prev.left - overflowCss);
        if (Math.abs(nextLeft - prev.left) < 0.5) return prev;
        return { ...prev, left: nextLeft };
      });
    } else if (popRect.left < 12) {
      const underflowCss = (12 - popRect.left) / zoom;
      setCoords((prev) => ({ ...prev, left: prev.left + underflowCss }));
    }
  }, [open, coords.left, coords.actualWidth]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (
        wrapRef.current &&
        !wrapRef.current.contains(target) &&
        (!popRef.current || !popRef.current.contains(target))
      ) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    const onScrollOrResize = () => updatePosition();
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('resize', onScrollOrResize);
    window.addEventListener('scroll', onScrollOrResize, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('resize', onScrollOrResize);
      window.removeEventListener('scroll', onScrollOrResize, true);
    };
  }, [open, updatePosition]);

  return (
    <div
      ref={wrapRef}
      className="ps-popover"
      style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}
    >
      <button
        ref={btnRef}
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
        title={title}
        aria-expanded={open}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 4,
          padding: buttonLabel ? '2px 8px' : '2px 5px',
          fontSize: 11.5,
          fontWeight: 600,
          color: open ? '#ffffff' : 'var(--color-neutral-800)',
          background: open ? 'var(--color-text)' : 'var(--color-neutral-100)',
          border: '1px solid var(--color-neutral-400)',
          borderRadius: 2,
          cursor: 'pointer',
          lineHeight: 1.3,
          whiteSpace: 'nowrap',
        }}
      >
        <HelpCircle size={12} />
        {buttonLabel ? <span>{buttonLabel}</span> : null}
      </button>

      {open &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={popRef}
            className="pop"
            onClick={(e) => e.stopPropagation()}
            style={{
              position: 'fixed',
              boxSizing: 'border-box',
              maxWidth: 'calc(100vw - 24px)',
              ...(coords.bottom != null
                ? { bottom: coords.bottom, top: 'auto' }
                : { top: coords.top ?? 60 }),
              left: coords.left,
              width: coords.actualWidth,
              maxHeight: '72vh',
              overflowY: 'auto',
              padding: '14px 16px',
              background: '#ffffff',
              border: '1.5px solid var(--color-text)',
              borderRadius: 2,
              boxShadow: '0 10px 28px rgba(0,0,0,0.16)',
              zIndex: 2000,
              textAlign: 'left',
              fontWeight: 400,
              textTransform: 'none',
              letterSpacing: 'normal',
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                marginBottom: 8,
                paddingBottom: 6,
                borderBottom: '1px solid var(--color-divider)',
              }}
            >
              <strong style={{ fontSize: 13, color: 'var(--color-text)' }}>{title}</strong>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="Close explanation"
                style={{
                  border: 0,
                  background: 'transparent',
                  cursor: 'pointer',
                  padding: 2,
                  color: 'var(--color-muted)',
                  display: 'inline-flex',
                }}
              >
                <X size={14} />
              </button>
            </div>

            {summary && (
              <p
                style={{
                  margin: items.length > 0 ? '0 0 10px' : 0,
                  fontSize: 12.5,
                  lineHeight: 1.5,
                  color: 'var(--color-neutral-800)',
                }}
              >
                {summary}
              </p>
            )}

            {items.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {items.map((it, idx) => (
                  <div
                    key={idx}
                    style={{
                      fontSize: 12,
                      lineHeight: 1.45,
                      color: 'var(--color-neutral-800)',
                      paddingTop: idx > 0 ? 6 : 0,
                      borderTop: idx > 0 ? '1px dashed var(--color-divider)' : 'none',
                    }}
                  >
                    <div style={{ fontWeight: 700, color: 'var(--color-text)', marginBottom: 2 }}>
                      {it.term}
                    </div>
                    <div>{it.meaning}</div>
                  </div>
                ))}
              </div>
            )}
          </div>,
          document.body
        )}
    </div>
  );
};
