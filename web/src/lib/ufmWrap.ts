/**
 * Texas UFM wrapping & formatting helpers — exact TypeScript port of
 * `FORMAT INSTRUCTIONS/UFM_HEARING_BUILDER/build_volume.py` (`sent` and `wrap`).
 */

export const UFM_WIDTH = 55;
export const UFM_LINES_PER_PAGE = 25;

// 55-column ruler strings
export const RULER_TENS =
  '         1         2         3         4         5     ';
export const RULER_ONES =
  '1234567890123456789012345678901234567890123456789012345';

/**
 * Normalize whitespace and apply UFM two-space sentence spacing rules
 * while keeping abbreviations ("Mr.", "Mrs.", "No. 1", etc.) single-spaced.
 */
export function sent(t: string): string {
  return t
    .trim()
    .replace(/\s+/g, ' ')
    .replace(/([.?!]["')]?) (?=["'(]?[A-Z0-9])/g, '$1  ')
    .replace(/([:]) (?=["']?[A-Z])/g, '$1  ')
    .replace(/\b(Mr|Mrs|Ms|Dr|Jr|Sr|St|Mt|vs)\.  (?=[A-Za-z0-9])/g, '$1. ')
    .replace(/\b(No|Nos)\.  (?=\d)/g, '$1. ');
}

/**
 * Wrap one logical turn with `first` prefix on line 0 and `cont` prefix on continuations.
 */
export function wrapUfm(
  first: string,
  text: string,
  cont = '',
  width = UFM_WIDTH
): string[] {
  const normalized = sent(text) + ' ';
  const toks = normalized.match(/\S+ {1,2}/g) ?? [];
  const lines: string[] = [];
  let cur = first;
  let fresh = true;
  for (const tk of toks) {
    if (!fresh && (cur + tk).replace(/\s+$/, '').length > width) {
      lines.push(cur.replace(/\s+$/, ''));
      cur = cont;
      fresh = true;
    }
    cur += tk;
    fresh = false;
  }
  lines.push(cur.replace(/\s+$/, ''));
  return lines;
}

export function linePrefix(
  code: string,
  speakerLabels?: Record<string, string>
): string {
  if (code === 'Q') return '    Q.   ';
  if (code === 'A') return '    A.   ';
  if (code === '+') return '';
  if (code === 'P' || code === 'W') return ' '.repeat(14);
  if (code === 'X') return ' '.repeat(18);
  const label = speakerLabels?.[code];
  if (label) {
    return ' '.repeat(14) + label + '  ';
  }
  return ' '.repeat(14) + code + ':  ';
}

export function wrapRecordText(
  code: string,
  text: string,
  speakerLabels?: Record<string, string>,
  width = UFM_WIDTH
): string[] {
  if (code === 'X') {
    return [' '.repeat(18) + text.trim()];
  }
  return wrapUfm(linePrefix(code, speakerLabels), text, '', width);
}

export function parseRawTurn(raw: string): { code: string; text: string } {
  const m = raw.match(/^([A-Za-z0-9+]+):\s?(.*)$/s);
  if (!m) {
    return { code: '+', text: raw };
  }
  return { code: m[1], text: m[2] };
}

export function mmss(sec: number | null | undefined): string {
  if (sec == null || Number.isNaN(sec) || !Number.isFinite(sec)) return '--:--';
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${rem.toString().padStart(2, '0')}`;
}

export function hms(sec: number | null | undefined): string {
  if (sec == null || Number.isNaN(sec) || !Number.isFinite(sec)) return '--:--:--';
  const clamped = Math.max(0, sec);
  const h = Math.floor(clamped / 3600);
  const m = Math.floor((clamped % 3600) / 60);
  const s = Math.floor(clamped % 60);
  const tenths = Math.floor((clamped - Math.floor(clamped)) * 10);
  return `${h.toString().padStart(2, '0')}:${m.toString().padStart(2, '0')}:${s
    .toString()
    .padStart(2, '0')}.${tenths}`;
}

export function minToMmss(min: number | null | undefined): string {
  if (min == null || Number.isNaN(min) || !Number.isFinite(min)) return '--:--';
  return mmss(min * 60);
}

export function formatDurationMin(
  min: number | [number, number] | number[] | null | undefined,
  fallbackRecord?: { start: number | null; end: number | null } | null
): string {
  let val: number | null = null;
  if (typeof min === 'number') {
    val = min;
  } else if (Array.isArray(min) && min.length >= 2 && min[0] != null && min[1] != null) {
    val = Number(min[1]) - Number(min[0]);
  } else if (fallbackRecord?.start != null && fallbackRecord?.end != null) {
    val = fallbackRecord.end - fallbackRecord.start;
  }
  if (val == null || Number.isNaN(val) || !Number.isFinite(val) || val <= 0) {
    return '—';
  }
  if (val < 1) {
    return `${Math.round(val * 60)} sec`;
  }
  const rounded = Math.round(val);
  if (rounded < 60) return `${rounded} min`;
  const h = Math.floor(rounded / 60);
  const m = rounded % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

export function extractRecordBounds(job: {
  record?: { start: number | null; end: number | null } | null;
  body_minutes?: number | [number, number] | number[] | null;
}): { startMin: number | null; endMin: number | null } {
  const s =
    job.record?.start != null
      ? Number(job.record.start)
      : Array.isArray(job.body_minutes) && job.body_minutes[0] != null
        ? Number(job.body_minutes[0])
        : null;
  const e =
    job.record?.end != null
      ? Number(job.record.end)
      : Array.isArray(job.body_minutes) && job.body_minutes[1] != null
        ? Number(job.body_minutes[1])
        : null;
  return { startMin: s, endMin: e };
}
