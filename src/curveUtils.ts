import type { PeriodReturns } from './types';

export type CurveRangeKey = '1m' | '3m' | '1y' | '3y' | 'all' | 'post_revision';

/**
 * Snap an event date to the first chart point on/after it (execution day).
 * Returns null when the event lies outside the visible range.
 */
export function snapEventIndex(dates: string[], eventDate: string): number | null {
  if (!dates.length || !eventDate) return null;
  if (eventDate < dates[0] || eventDate > dates[dates.length - 1]) return null;
  let lo = 0;
  let hi = dates.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (dates[mid] < eventDate) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

const RANGE_MONTHS: Partial<Record<CurveRangeKey, number>> = {
  '1m': 1,
  '3m': 3,
  '1y': 12,
  '3y': 36,
};

/** Subtract exact calendar months from a YYYY-MM-DD date string, clamping to month-end. */
export function subtractCalendarMonths(dateStr: string, months: number): string {
  const parts = dateStr.split('-');
  const y = Number(parts[0]);
  const m = Number(parts[1]); // 1..12
  const d = Number(parts[2]);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) return dateStr;
  const totalMonths = y * 12 + (m - 1) - months;
  const targetY = Math.floor(totalMonths / 12);
  const targetM = (((totalMonths % 12) + 12) % 12) + 1; // 1..12
  const lastDay = new Date(Date.UTC(targetY, targetM, 0)).getUTCDate();
  const targetD = Math.min(d, lastDay);
  return `${String(targetY).padStart(4, '0')}-${String(targetM).padStart(2, '0')}-${String(targetD).padStart(2, '0')}`;
}

/** Return index of the last bar whose date is <= cutoff, or -1 if none exists. */
export function findLastIndexOnOrBefore<T extends { d: string }>(points: T[], cutoff: string): number {
  let lo = 0;
  let hi = points.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid].d <= cutoff) {
      ans = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return ans;
}

/**
 * Slice a date-ordered curve by range key.
 * Calendar ranges anchor on the LAST trading bar <= cutoff so period return matches backend exactly.
 */
export function sliceCurveByRange<T extends { d: string }>(points: T[], rangeKey: CurveRangeKey): T[] {
  if (points.length < 2 || rangeKey === 'all') return points;
  if (rangeKey === 'post_revision') {
    const idx = points.findIndex((p) => p.d >= '2024-10-29');
    return idx >= 0 && points.length - idx >= 2 ? points.slice(idx) : points;
  }
  const months = RANGE_MONTHS[rangeKey];
  if (!months) return points;
  const lastDate = points[points.length - 1].d;
  const cutoff = subtractCalendarMonths(lastDate, months);
  const anchorIdx = findLastIndexOnOrBefore(points, cutoff);
  if (anchorIdx >= 0 && anchorIdx < points.length - 1) {
    return points.slice(anchorIdx);
  }
  return points;
}

/** Compute day-over-day simple returns: val[i] / val[i - 1] - 1. */
export function computeDailyChanges(values: number[]): Array<number | null> {
  return values.map((v, i) => {
    if (i === 0) return null;
    const prev = values[i - 1];
    if (!Number.isFinite(v) || !Number.isFinite(prev) || prev <= 0) return null;
    return v / prev - 1;
  });
}

/** Compute cumulative interval return (decimal ratio) from a base value. */
export function calcIntervalReturn(val: number, base: number): number {
  if (!Number.isFinite(val) || !Number.isFinite(base) || base <= 0) return 0;
  return val / base - 1;
}

/** Compute exact calendar lookback period returns from a curve, matching the backend contract. */
export function computePeriodReturnsFromCurve(
  points: Array<{ d: string; nav: number }>,
): PeriodReturns {
  const n = points.length;
  if (n < 2) {
    return { d1: null, m1: null, m3: null, y1: null, all: null };
  }
  const last = points[n - 1];
  const prev = points[n - 2];
  const first = points[0];
  const lastNav = last.nav;
  if (!Number.isFinite(lastNav) || lastNav <= 0) {
    return { d1: null, m1: null, m3: null, y1: null, all: null };
  }

  const calcLookback = (months: number): number | null => {
    const cutoff = subtractCalendarMonths(last.d, months);
    const idx = findLastIndexOnOrBefore(points, cutoff);
    if (idx < 0 || idx >= n - 1) return null;
    const base = points[idx].nav;
    if (!Number.isFinite(base) || base <= 0) return null;
    return lastNav / base - 1;
  };

  const d1 = Number.isFinite(prev.nav) && prev.nav > 0 ? lastNav / prev.nav - 1 : null;
  const all = Number.isFinite(first.nav) && first.nav > 0 ? lastNav / first.nav - 1 : null;

  return {
    d1,
    m1: calcLookback(1),
    m3: calcLookback(3),
    y1: calcLookback(12),
    all,
  };
}

/**
 * Use backend-provided period_returns when present; fall back to client-side curve calculation
 * only when the object or specific field is undefined (preserving explicit backend nulls).
 */
export function resolvePeriodReturns(
  provided: PeriodReturns | undefined,
  curve: Array<{ d: string; nav: number }>,
): PeriodReturns {
  const fallback = computePeriodReturnsFromCurve(curve);
  if (!provided) return fallback;
  return {
    d1: provided.d1 !== undefined ? provided.d1 : fallback.d1,
    m1: provided.m1 !== undefined ? provided.m1 : fallback.m1,
    m3: provided.m3 !== undefined ? provided.m3 : fallback.m3,
    y1: provided.y1 !== undefined ? provided.y1 : fallback.y1,
    all: provided.all !== undefined ? provided.all : fallback.all,
  };
}
