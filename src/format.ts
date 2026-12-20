export function fmtPct(v: number | undefined | null, digits = 2, signed = false): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  const sign = signed && v > 0 ? '+' : '';
  return `${sign}${(v * 100).toFixed(digits)}%`;
}

export function fmtNum(v: number | undefined | null, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

/** A-share convention: positive = red, negative = green */
export function retTone(v: number | undefined | null): string {
  if (typeof v !== 'number' || !Number.isFinite(v) || v === 0) return 'tone-flat';
  return v > 0 ? 'tone-up' : 'tone-down';
}

export function fmtDateTime(iso: string | undefined): string {
  if (!iso) return '—';
  const m = iso.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/);
  if (m) return `${m[1]} ${m[2]} 北京时间`;
  return iso.slice(0, 16);
}

export function daysUntil(targetDate: string, fromDate?: string): number {
  const start = fromDate ? new Date(`${fromDate}T00:00:00Z`) : new Date();
  const end = new Date(`${targetDate}T00:00:00Z`);
  return Math.max(0, Math.round((end.getTime() - start.getTime()) / 86_400_000));
}

export interface ReleaseMarker {
  x: number;
  labelAnchor: 'start' | 'middle' | 'end';
  atRightEdge: boolean;
  hasForwardPoints: boolean;
  date: string;
}

export function findReleaseMarkerX(
  dates: string[],
  releaseDate: string | undefined,
  xOf: (idx: number) => number,
  bounds: { padL: number; w: number; padR: number },
): ReleaseMarker | null {
  if (!releaseDate || dates.length < 2) return null;
  if (releaseDate < dates[0]) return null;
  if (releaseDate >= dates[dates.length - 1]) {
    return {
      x: xOf(dates.length - 1),
      labelAnchor: 'end',
      atRightEdge: true,
      hasForwardPoints: false,
      date: releaseDate,
    };
  }
  let idx = dates.findIndex((d) => d >= releaseDate);
  if (idx < 0) return null;
  let x = xOf(idx);
  if (idx > 0 && dates[idx] > releaseDate) {
    const t0 = Date.parse(`${dates[idx - 1]}T00:00:00Z`);
    const t1 = Date.parse(`${dates[idx]}T00:00:00Z`);
    const tr = Date.parse(`${releaseDate}T00:00:00Z`);
    if (Number.isFinite(t0) && Number.isFinite(t1) && Number.isFinite(tr) && t1 > t0) {
      const frac = Math.max(0, Math.min(1, (tr - t0) / (t1 - t0)));
      x = xOf(idx - 1) + frac * (xOf(idx) - xOf(idx - 1));
    }
  }
  const labelAnchor: 'start' | 'middle' | 'end' =
    x > bounds.w - bounds.padR - 115 ? 'end' : x < bounds.padL + 85 ? 'start' : 'middle';
  return {
    x,
    labelAnchor,
    atRightEdge: false,
    hasForwardPoints: true,
    date: releaseDate,
  };
}
