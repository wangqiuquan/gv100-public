import { useEffect, useMemo, useRef, useState } from 'react';
import { fmtDateTime } from '../format';
import type { M3SnapshotData } from '../m3Types';
import type { P48SnapshotData } from '../p48Types';
import type { P59SnapshotData } from '../p59Types';
import type { P61SnapshotData } from '../p61Types';
import type { P63SnapshotData } from '../p63Types';
import type { SnapshotData } from '../types';

export interface SystemHealthDrawerProps {
  data: SnapshotData;
  m3Data: M3SnapshotData | null;
  p48Data: P48SnapshotData | null;
  p59Data: P59SnapshotData | null;
  p61Data: P61SnapshotData | null;
  p63Data: P63SnapshotData | null;
  errors?: Partial<Record<'m3' | 'p48' | 'p59' | 'p61' | 'p63', string>>;
  onOpenChange?: (open: boolean) => void;
}

interface ExtendedGvDataSources {
  cn_etf?: string;
  cn_etf_ths_count?: number;
  cn_etf_fallbacks?: string[];
  cn_etf_ths_error?: string | null;
  cn_index?: string;
  us_etf?: string;
  nav_513100?: string;
  calendar_source?: string;
  pre5y_backfill_failures?: string[];
  t2_prem_513100_skipped?: boolean | number | string[];
}

interface ExtendedGvMeta {
  common_cn_date?: string;
  hfq_tail_extended?: string[];
  data_sources?: ExtendedGvDataSources;
  pre5y_backfill_failures?: string[];
  t2_prem_513100_skipped?: boolean | number | string[];
}

const P61_SUE_BASE_DATE = '2026-10-31';

function calcDaysBetween(fromIso: string, toIso: string): number {
  const t0 = Date.parse(`${fromIso.slice(0, 10)}T00:00:00Z`);
  const t1 = Date.parse(`${toIso.slice(0, 10)}T00:00:00Z`);
  if (!Number.isFinite(t0) || !Number.isFinite(t1)) return 0;
  return Math.max(0, Math.round((t1 - t0) / 86_400_000));
}

export function SystemHealthDrawer({
  data,
  m3Data,
  p48Data,
  p59Data,
  p61Data,
  p63Data,
  errors,
  onOpenChange,
}: SystemHealthDrawerProps) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  const setDrawerOpen = (next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
  };

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setDrawerOpen(false);
      }
    };
    const onPointerDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setDrawerOpen(false);
      }
    };
    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('mousedown', onPointerDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('mousedown', onPointerDown);
    };
  }, [open]);

  const diagnostics = useMemo(() => {
    const extMeta = data.meta as SnapshotData['meta'] & ExtendedGvMeta;
    const ds = extMeta.data_sources ?? {};
    const fallbacks = Array.isArray(ds.cn_etf_fallbacks) ? ds.cn_etf_fallbacks : [];
    const pre5yFailures = Array.isArray(extMeta.pre5y_backfill_failures)
      ? extMeta.pre5y_backfill_failures
      : Array.isArray(ds.pre5y_backfill_failures)
        ? ds.pre5y_backfill_failures
        : [];
    const usErrors = data.meta.us_fetch_errors ? Object.entries(data.meta.us_fetch_errors) : [];
    const t2SkippedRaw = extMeta.t2_prem_513100_skipped ?? ds.t2_prem_513100_skipped;
    const t2SkippedCount = Array.isArray(t2SkippedRaw)
      ? t2SkippedRaw.length
      : typeof t2SkippedRaw === 'number'
        ? t2SkippedRaw
        : t2SkippedRaw
          ? 1
          : 0;

    const lines: Array<{ key: string; label: string; date: string | null; generatedAt?: string; error?: string }> = [
      { key: 'gv100', label: 'GV100', date: data.meta.latest_trade_date || null, generatedAt: data.meta.generated_at },
      { key: 'm3', label: 'M3', date: m3Data?.meta.latest_trade_date || null, generatedAt: m3Data?.meta.generated_at, error: errors?.m3 },
      { key: 'p48', label: 'P48', date: p48Data?.meta.latest_trade_date || null, generatedAt: p48Data?.meta.generated_at, error: errors?.p48 },
      { key: 'p59', label: 'P59', date: p59Data?.meta.latest_trade_date || null, generatedAt: p59Data?.meta.generated_at, error: errors?.p59 },
      { key: 'p61', label: 'P61', date: p61Data?.meta.latest_trade_date || null, generatedAt: p61Data?.meta.generated_at, error: errors?.p61 },
      { key: 'p63', label: 'P63', date: p63Data?.meta.latest_trade_date || null, generatedAt: p63Data?.meta.generated_at, error: errors?.p63 },
    ];

    const errorEntries = lines.filter((l) => Boolean(l.error));
    const loadedDates = lines.filter((l) => l.date).map((l) => l.date as string);
    const maxDate = loadedDates.length > 0 ? [...loadedDates].sort().pop()! : data.meta.latest_trade_date;
    const allAligned = loadedDates.length > 0 && loadedDates.every((d) => d === maxDate);
    const loadedCount = lines.filter((l) => l.date).length;

    const sueRefDate = p61Data?.meta.latest_trade_date || maxDate || new Date().toISOString().slice(0, 10);
    const sueDaysElapsed = calcDaysBetween(P61_SUE_BASE_DATE, sueRefDate);
    const sueStale = sueDaysElapsed >= 45;

    const hasErr = errorEntries.length > 0 || usErrors.length > 0;
    const hasWarn =
      !allAligned ||
      fallbacks.length > 0 ||
      pre5yFailures.length > 0 ||
      t2SkippedCount > 0 ||
      !data.signal_alignment.aligned ||
      Boolean(ds.cn_etf_ths_error);

    let level: 'is-ok' | 'is-warn' | 'is-err' = 'is-ok';
    let shortText = `${loadedCount}线已对齐`;
    if (hasErr) {
      level = 'is-err';
      shortText = '加载异常';
    } else if (hasWarn) {
      level = 'is-warn';
      if (fallbacks.length > 0) shortText = '存在回退';
      else if (!allAligned) shortText = '日期未齐';
      else shortText = '存在提醒';
    }

    return {
      lines,
      maxDate,
      allAligned,
      loadedCount,
      ds,
      fallbacks,
      pre5yFailures,
      usErrors,
      t2SkippedCount,
      errorEntries,
      sueDaysElapsed,
      sueRefDate,
      sueStale,
      level,
      shortText,
    };
  }, [data, m3Data, p48Data, p59Data, p61Data, p63Data, errors]);

  return (
    <div className="health-drawer-wrap" ref={wrapRef}>
      <button
        type="button"
        className="health-trigger"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setDrawerOpen(!open)}
      >
        <span className={`health-dot ${diagnostics.level}`} aria-hidden="true" />
        <span className="tabular">{diagnostics.maxDate || '—'}</span>
        <span>·</span>
        <span>{diagnostics.shortText}</span>
      </button>

      {open && (
        <div className="health-popover" role="dialog" aria-label="系统数据健康诊断">
          <div className="health-popover-head">
            <div>
              <strong>数据与健康诊断</strong>
              <div className="cell-sub tabular">快照生成：{fmtDateTime(data.meta.generated_at)}</div>
            </div>
            <button type="button" className="btn-ghost" onClick={() => setDrawerOpen(false)} aria-label="关闭诊断弹窗">
              关闭
            </button>
          </div>

          <div className="health-section">
            <div className="health-section-title">6 线快照日期对齐</div>
            <div className="health-grid">
              {diagnostics.lines.map((line) => {
                const isErr = Boolean(line.error);
                const isAligned = Boolean(line.date && line.date === diagnostics.maxDate);
                const pillClass = isErr ? 'is-err' : isAligned ? 'is-ok' : 'is-warn';
                const pillText = isErr ? '加载失败' : !line.date ? '未载入' : isAligned ? '已对齐' : '日期滞后';
                return (
                  <div className="health-row" key={line.key}>
                    <span><strong>{line.label}</strong></span>
                    <span className="tabular">{line.date ?? '—'}</span>
                    <span className={`health-pill ${pillClass}`}>{pillText}</span>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="health-section">
            <div className="health-section-title">数据源与信号诊断</div>
            <div className="health-grid">
              <div className="health-row">
                <span>GV100 信号一致性</span>
                <span className="tabular">
                  ETF:{data.signal_alignment.etf_side} / 指数:{data.signal_alignment.index_side}
                </span>
                <span className={`health-pill ${data.signal_alignment.aligned ? 'is-ok' : 'is-warn'}`}>
                  {data.signal_alignment.aligned ? '一致' : '分化'}
                </span>
              </div>
              <div className="health-row">
                <span>国内 ETF 回退 (cn_etf_fallbacks)</span>
                <span className="tabular">{diagnostics.fallbacks.length} 只</span>
                <span className={`health-pill ${diagnostics.fallbacks.length > 0 ? 'is-warn' : 'is-ok'}`}>
                  {diagnostics.ds.cn_etf ?? (diagnostics.fallbacks.length > 0 ? '已回退' : '主源')}
                </span>
              </div>
              <div className="health-row">
                <span>5年前回补失败 (pre5y_backfill_failures)</span>
                <span className="tabular">{diagnostics.pre5yFailures.length} 项</span>
                <span className={`health-pill ${diagnostics.pre5yFailures.length > 0 ? 'is-warn' : 'is-ok'}`}>
                  {diagnostics.pre5yFailures.length > 0 ? '需关注' : '无'}
                </span>
              </div>
              <div className="health-row">
                <span>美股抓取异常 (us_fetch_errors)</span>
                <span className="tabular">{diagnostics.usErrors.length} 项</span>
                <span className={`health-pill ${diagnostics.usErrors.length > 0 ? 'is-err' : 'is-ok'}`}>
                  {diagnostics.usErrors.length > 0 ? '有报错' : '正常'}
                </span>
              </div>
              <div className="health-row">
                <span>513100 溢价剔除 (t2_prem_513100_skipped)</span>
                <span className="tabular">{diagnostics.t2SkippedCount} 项</span>
                <span className={`health-pill ${diagnostics.t2SkippedCount > 0 ? 'is-warn' : 'is-ok'}`}>
                  {diagnostics.t2SkippedCount > 0 ? '已跳过' : '未触发'}
                </span>
              </div>
            </div>
            {diagnostics.fallbacks.length > 0 && (
              <div className="cell-sub" style={{ marginTop: 6 }}>
                回退来源：{diagnostics.ds.cn_etf ?? '备用公开源'}（THS 命中 {diagnostics.ds.cn_etf_ths_count ?? 0} 只）
                {diagnostics.ds.cn_etf_ths_error ? ` · 错误：${diagnostics.ds.cn_etf_ths_error}` : ''}
              </div>
            )}
          </div>

          <div className="health-section">
            <div className="health-section-title">P61 SUE 因子时效提醒</div>
            <div className="health-row">
              <span>基准财报截止 {P61_SUE_BASE_DATE}</span>
              <span className="tabular">已过 {diagnostics.sueDaysElapsed} 天</span>
              <span className={`health-pill ${diagnostics.sueStale ? 'is-warn' : 'is-ok'}`}>
                {diagnostics.sueStale ? '建议更新' : '时效内'}
              </span>
            </div>
            <div className="cell-sub" style={{ marginTop: 4 }}>
              参考截止 {diagnostics.sueRefDate}；财报季结束后请及时刷新 P61 SUE 扩展快照。
            </div>
          </div>

          {diagnostics.errorEntries.length > 0 && (
            <div className="health-section">
              <div className="health-section-title">加载异常摘要</div>
              <div className="health-grid">
                {diagnostics.errorEntries.map((err) => (
                  <div className="health-row" key={err.key}>
                    <strong>{err.label}</strong>
                    <span style={{ gridColumn: 'span 2', fontSize: 12 }}>{err.error}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
