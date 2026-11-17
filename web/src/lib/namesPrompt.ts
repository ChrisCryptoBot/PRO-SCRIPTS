/**
 * The Expected Names panel's list logic (E-2): reorder, pin, and the live cut line.
 *
 * The engine (engine/pro_scripts/names_prompt.py) is the authority: it ranks, draws the cut line and writes the
 * prompt when the reporter saves.  This file only lets the panel redraw the cut line while the reporter is still
 * editing, with the SAME conservative token estimate (one token per three letters, one per punctuation mark), so
 * what they see while editing matches what the engine will do on save.  The test file pins both to the same values.
 */

export const TOKEN_LIMIT_DEFAULT = 200;

export interface NameRow {
  /** Engine id; absent for a name just added in the panel. */
  id?: string;
  name: string;
  /** Spoken variants, comma separated while editing. */
  variants: string;
  pinned: boolean;
  /** Why the name is on the list (from the engine); shown, never edited. */
  reason?: string;
  role?: string;
  /** A stable key for the list while editing (the engine id, or a temporary one for a new name). */
  key?: string;
}

export function estimateTokens(text: string): number {
  const words = text.match(/[A-Za-z0-9'’-]+/g) ?? [];
  const punct = (text.match(/[^\w\s'’-]/g) ?? []).length;
  return words.reduce((n, w) => n + Math.max(1, Math.ceil(w.length / 3)), 0) + punct;
}

/** Pinned names first, otherwise the order the reporter arranged (stable). */
export function orderRows(rows: NameRow[]): NameRow[] {
  return rows
    .map((r, i) => ({ r, i }))
    .sort((a, b) => Number(b.r.pinned) - Number(a.r.pinned) || a.i - b.i)
    .map((x) => x.r);
}

export interface Cut {
  /** How many rows (from the top) are sent to the recognizer. */
  included: number;
  /** Index of the first row below the line, or null when every name fits. */
  cutIndex: number | null;
  tokens: number;
  overBudget: boolean;
}

/** Same rule as the engine: walk the list in order; a pinned name is always in; the rest until the budget runs out,
 *  and then one straight line: everything below the first name that does not fit is cut. */
export function sentFlags(rows: NameRow[], baseTokens: number, limit: number = TOKEN_LIMIT_DEFAULT): boolean[] {
  let used = baseTokens;
  let cut = false;
  return orderRows(rows).map((r) => {
    if (!r.name.trim()) return false;
    const cost = estimateTokens(r.name.trim()) + 1;
    if (r.pinned) {
      used += cost;
      return true;
    }
    if (!cut && used + cost <= limit) {
      used += cost;
      return true;
    }
    cut = true;
    return false;
  });
}

export function computeCut(rows: NameRow[], baseTokens: number, limit: number = TOKEN_LIMIT_DEFAULT): Cut {
  const live = orderRows(rows.filter((r) => r.name.trim()));
  const flags = sentFlags(live, baseTokens, limit);
  const included = flags.filter(Boolean).length;
  let used = baseTokens;
  live.forEach((r, i) => {
    if (flags[i]) used += estimateTokens(r.name.trim()) + 1;
  });
  return { included, cutIndex: included < live.length ? included : null, tokens: used, overBudget: used > limit };
}

/** Move one row up or down within its own group (pinned or not); the pinned group always stays on top. */
export function moveRow(rows: NameRow[], index: number, dir: -1 | 1): NameRow[] {
  const list = orderRows(rows);
  const target = index + dir;
  if (target < 0 || target >= list.length || list[target].pinned !== list[index].pinned) return list;
  const next = list.slice();
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

export function splitVariants(text: string): string[] {
  return text
    .split(/[,;\n]+/)
    .map((v) => v.trim())
    .filter(Boolean);
}

/** The body of the save request: the list exactly as arranged. */
export function toSaveItems(rows: NameRow[]) {
  return orderRows(rows)
    .filter((r) => r.name.trim())
    .map((r) => ({
      ...(r.id ? { id: r.id } : {}),
      name: r.name.trim(),
      variants: splitVariants(r.variants),
      pinned: r.pinned,
      ...(r.role !== undefined ? { role: r.role } : {}),
    }));
}
