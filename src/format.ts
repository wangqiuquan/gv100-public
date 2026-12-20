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
