import { useEffect, useId, useMemo, useState } from 'react';
import type { BasisKey, GvBasisPack, StrategyKey } from '../types';
import { findReleaseMarkerX, fmtNum, fmtPct, retTone } from '../format';
import {
  calcIntervalReturn,
  computeDailyChanges,
  resolvePeriodReturns,
  sliceCurveByRange,
  snapEventIndex,
  type CurveRangeKey,
} from '../curveUtils';

interface Props {
  activeBasis: BasisKey;
  etfPack: GvBasisPack;
  indexPack: GvBasisPack;
}

type GvSeriesKey = 'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50' | 'GRW' | 'VAL';

const SERIES_META: Array<{
  key: GvSeriesKey;
  stratKey: StrategyKey;
  label: string;
  color: string;
  dash?: string;
}> = [
  { key: 'R3', stratKey: 'R3_REGRESS_MOM', label: 'R3 25日回归动量', color: '#B83A2D' },
  { key: 'A3', stratKey: 'A3_FAST_EXIT', label: 'A3 成长快退', color: '#1F6A6E' },
  { key: 'F5', stratKey: 'F5_DYN_DEFENSE', label: 'F5 双刹车·金纳债', color: '#5B4B8A' },
  { key: 'F3', stratKey: 'F3_CN_BG', label: 'F3 双刹车·纯国内债金', color: '#8F5B1E' },
  { key: 'M50', stratKey: 'B_5050_M', label: '50/50 月度', color: '#C96442' },
  { key: 'Q50', stratKey: 'B_5050_Q', label: '50/50 季度', color: '#2D6A4F', dash: '5 3' },
  { key: 'GRW', stratKey: 'B_GRW', label: '单买成长100', color: '#495878', dash: '2 2' },
  { key: 'VAL', stratKey: 'B_VAL', label: '单买价值100', color: '#A85B26', dash: '2 2' },
];

export function PerformanceChart({ activeBasis, etfPack, indexPack }: Props) {
  const gradBaseId = useId().replace(/:/g, '');
  const [rangeKey, setRangeKey] = useState<CurveRangeKey>('all');
  const [hidden, setHidden] = useState<Record<string, boolean>>({});
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [pinnedIdx, setPinnedIdx] = useState<number | null>(null);
  const [showMarks, setShowMarks] = useState(true);

  useEffect(() => {
    setRangeKey('all');
    setHidden({});
    setHoverIdx(null);
    setPinnedIdx(null);
  }, [activeBasis]);

  // Strictly follow activeBasis — never silently switch between ETF and Index packs!
  const basisPack = activeBasis === 'etf_basis' ? etfPack : indexPack;
  const fullPack = basisPack.windows?.full ?? null;
  const fullCurve = fullPack?.curve ?? [];
  const activeSeriesMeta = useMemo(
    () => (fullPack ? SERIES_META.filter((s) => Boolean(fullPack.metrics[s.stratKey])) : []),
    [fullPack],
  );

  const rangeOptions = useMemo<Array<{ id: CurveRangeKey; label: string }>>(() => {
    const opts: Array<{ id: CurveRangeKey; label: string }> = [
      { id: '1m', label: '近1月' },
      { id: '3m', label: '近3月' },
      { id: '1y', label: '近1年' },
    ];
    if (activeBasis === 'index_basis') {
      opts.push({ id: 'post_revision', label: '2024.10 修订后' });
    }
    opts.push({ id: 'all', label: '成立以来' });
    return opts;
  }, [activeBasis]);

  const effectiveRange: CurveRangeKey =
    rangeKey === 'post_revision' && activeBasis !== 'index_basis' ? 'all' : rangeKey;

  const slicedCurve = useMemo(
    () => sliceCurveByRange(fullCurve, effectiveRange),
    [fullCurve, effectiveRange],
  );

  // Compute day-over-day returns from the FULL curve so bar 0 of a sliced range still has true 1D change
  const dailyChangeMaps = useMemo(() => {
    const out: Record<GvSeriesKey, Map<string, number | null>> = {
      R3: new Map(),
      A3: new Map(),
      F5: new Map(),
      F3: new Map(),
      M50: new Map(),
      Q50: new Map(),
      GRW: new Map(),
      VAL: new Map(),
    };
    for (const s of activeSeriesMeta) {
      const chgs = computeDailyChanges(fullCurve.map((pt) => pt[s.key] ?? NaN));
      const m = out[s.key];
      for (let i = 0; i < fullCurve.length; i++) {
        m.set(fullCurve[i].d, chgs[i]);
      }
    }
    return out;
  }, [fullCurve, activeSeriesMeta]);

  const periodReturnsMap = useMemo(() => {
    const out = {} as Partial<Record<StrategyKey, ReturnType<typeof resolvePeriodReturns>>>;
    for (const s of activeSeriesMeta) {
      out[s.stratKey] = resolvePeriodReturns(
        basisPack.strategy_returns?.[s.stratKey],
        fullCurve
          .map((pt) => ({ d: pt.d, nav: pt[s.key] ?? NaN }))
          .filter((pt) => Number.isFinite(pt.nav) && pt.nav > 0),
      );
    }
    return out;
  }, [basisPack, fullCurve, activeSeriesMeta]);

  // Metrics pack for the metrics table (use post_revision pack when that slice is selected on index_basis)
  const metricsPack =
    effectiveRange === 'post_revision' && activeBasis === 'index_basis' && indexPack.windows.post_revision
      ? indexPack.windows.post_revision
      : fullPack;

  const visibleSeries = activeSeriesMeta.filter((s) => !hidden[s.key]);

  const basePoint = slicedCurve[0];
  const chartPoints = useMemo(() => {
    if (!basePoint) return [];
    const safeRet = (val: number | undefined, base: number | undefined) => {
      if (typeof val !== 'number' || typeof base !== 'number') return NaN;
      if (!Number.isFinite(val) || !Number.isFinite(base) || base <= 0) return NaN;
      return calcIntervalReturn(val, base);
    };
    const safeNorm = (val: number | undefined, base: number | undefined) => {
      if (typeof val !== 'number' || typeof base !== 'number') return NaN;
      if (!Number.isFinite(val) || !Number.isFinite(base) || base <= 0) return NaN;
      return val / base;
    };
    const firstValid = (key: GvSeriesKey) => {
      for (const pt of slicedCurve) {
        const v = pt[key];
        if (typeof v === 'number' && Number.isFinite(v) && v > 0) return v;
      }
      return undefined;
    };
    const baseR3 = firstValid('R3');
    const baseA3 = firstValid('A3');
    const baseF5 = firstValid('F5');
    const baseF3 = firstValid('F3');
    const baseM50 = firstValid('M50');
    const baseQ50 = firstValid('Q50');
    const baseGRW = firstValid('GRW');
    const baseVAL = firstValid('VAL');
    return slicedCurve.map((pt) => ({
      d: pt.d,
      R3: safeRet(pt.R3, baseR3),
      A3: safeRet(pt.A3, baseA3),
      F5: safeRet(pt.F5, baseF5),
      F3: safeRet(pt.F3, baseF3),
      M50: safeRet(pt.M50, baseM50),
      Q50: safeRet(pt.Q50, baseQ50),
      GRW: safeRet(pt.GRW, baseGRW),
      VAL: safeRet(pt.VAL, baseVAL),
      normR3: safeNorm(pt.R3, baseR3),
      normA3: safeNorm(pt.A3, baseA3),
      normF5: safeNorm(pt.F5, baseF5),
      normF3: safeNorm(pt.F3, baseF3),
      normM50: safeNorm(pt.M50, baseM50),
      normQ50: safeNorm(pt.Q50, baseQ50),
      normGRW: safeNorm(pt.GRW, baseGRW),
      normVAL: safeNorm(pt.VAL, baseVAL),
    }));
  }, [slicedCurve, basePoint]);

  const { minY, maxY, w, h, padL, padR, padT, padB } = useMemo(() => {
    let lo = 0;
    let hi = 0;
    for (const pt of chartPoints) {
      for (const s of visibleSeries) {
        const val = pt[s.key];
        if (!Number.isFinite(val)) continue;
        if (val < lo) lo = val;
        if (val > hi) hi = val;
      }
    }
    const span = Math.max(hi - lo, 0.02);
    const pad = span * 0.09;
    return {
      minY: lo - pad,
      maxY: hi + pad,
      w: 840,
      h: 300,
      padL: 62,
      padR: 16,
      padT: 18,
      padB: 28,
    };
  }, [chartPoints, visibleSeries]);

  const xOf = (idx: number) =>
    padL + (chartPoints.length <= 1 ? 0 : (idx / (chartPoints.length - 1)) * (w - padL - padR));
  const yOf = (val: number) =>
    padT + (1 - (val - minY) / Math.max(maxY - minY, 1e-6)) * (h - padT - padB);

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => minY + (maxY - minY) * t);
  const yTickDigits = maxY - minY >= 1 ? 0 : maxY - minY >= 0.15 ? 1 : 2;
  const activeIdx = pinnedIdx !== null && pinnedIdx < chartPoints.length ? pinnedIdx : hoverIdx;
  const activePt = activeIdx !== null && chartPoints[activeIdx] ? chartPoints[activeIdx] : null;
  const dockLeft = activeIdx !== null && chartPoints.length > 1 && activeIdx / (chartPoints.length - 1) > 0.55;
  const sampleYears = Object.keys(metricsPack?.metrics?.R3_REGRESS_MOM?.yearly_returns || {}).sort();
  const releaseDate = basisPack.release_date;
  const releaseMarker = useMemo(
    () => findReleaseMarkerX(chartPoints.map((p) => p.d), releaseDate, xOf, { padL, w, padR }),
    [chartPoints, releaseDate, padL, w, padR],
  );

  const primarySeries = useMemo(
    () =>
      visibleSeries.find((s) => s.key === 'R3') ??
      visibleSeries.find((s) => s.key === 'F5') ??
      null,
    [visibleSeries],
  );

  const primaryArea = useMemo(() => {
    if (!primarySeries || chartPoints.length < 2) return null;
    const baseY = h - padB;
    const segments: string[] = [];
    let current: Array<[number, number]> = [];
    let lastValid: { x: number; y: number } | null = null;
    const flush = () => {
      if (current.length >= 2) {
        const line = current
          .map(([cx, cy], idx) => `${idx === 0 ? 'M' : 'L'}${cx.toFixed(1)},${cy.toFixed(1)}`)
          .join(' ');
        const firstX = current[0][0].toFixed(1);
        const lastX = current[current.length - 1][0].toFixed(1);
        segments.push(`${line} L${lastX},${baseY.toFixed(1)} L${firstX},${baseY.toFixed(1)} Z`);
      }
      current = [];
    };
    for (let i = 0; i < chartPoints.length; i++) {
      const val = chartPoints[i][primarySeries.key];
      if (!Number.isFinite(val)) {
        flush();
        continue;
      }
      const cx = xOf(i);
      const cy = yOf(val);
      current.push([cx, cy]);
      lastValid = { x: cx, y: cy };
    }
    flush();
    return {
      key: primarySeries.key,
      color: primarySeries.color,
      d: segments.join(' '),
      lastValid,
    };
  }, [primarySeries, chartPoints, minY, maxY, w, h, padL, padR, padT, padB]);

  const toggleSeries = (k: string) => {
    setHidden((prev) => ({ ...prev, [k]: !prev[k] }));
  };

  // Switch (R3 / A3 / F5 / F3) and rebalance (50/50 monthly / quarterly) markers snapped onto visible chart points
  const eventMarks = useMemo(() => {
    const dates = chartPoints.map((p) => p.d);
    const out: Array<{ idx: number; key: 'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50'; date: string; text: string; color: string }> = [];
    for (const ev of basisPack.switch_history.R3_REGRESS_MOM) {
      if (ev.direction !== 'G_TO_V' && ev.direction !== 'V_TO_G') continue;
      const idx = snapEventIndex(dates, ev.date);
      if (idx === null) continue;
      const toG = ev.direction === 'V_TO_G';
      out.push({
        idx,
        key: 'R3',
        date: ev.date,
        text: `R3 切换 → ${toG ? '成长100' : '价值100'}（持有 ${ev.holding_days} 天，上段 ${fmtPct(ev.segment_return, 2, true)}）`,
        color: toG ? '#495878' : '#9A642E',
      });
    }
    for (const ev of basisPack.switch_history.A3_FAST_EXIT ?? []) {
      if (ev.direction !== 'G_TO_V' && ev.direction !== 'V_TO_G') continue;
      const idx = snapEventIndex(dates, ev.date);
      if (idx === null) continue;
      const toG = ev.direction === 'V_TO_G';
      out.push({
        idx,
        key: 'A3',
        date: ev.date,
        text: `A3 切换 → ${toG ? '成长100' : '价值100'}（持有 ${ev.holding_days} 天，上段 ${fmtPct(ev.segment_return, 2, true)}）`,
        color: '#1F6A6E',
      });
    }
    for (const [key, label, color, list] of [
      ['F5', 'F5 金纳债防守', '#5B4B8A', basisPack.switch_history.F5_DYN_DEFENSE ?? []],
      ['F3', 'F3 纯国内债金', '#8F5B1E', basisPack.switch_history.F3_CN_BG ?? []],
    ] as const) {
      for (const ev of list) {
        if (ev.direction !== 'TO_DEF' && ev.direction !== 'TO_G' && ev.direction !== 'TO_V' && ev.direction !== 'REBAL') continue;
        const idx = snapEventIndex(dates, ev.date);
        if (idx === null) continue;
        const text =
          ev.direction === 'REBAL'
            ? `${label} 再平衡 → ${ev.target}（持有 ${ev.holding_days} 天，上段 ${fmtPct(ev.segment_return, 2, true)}）`
            : `${label} → ${ev.target}（持有 ${ev.holding_days} 天，上段 ${fmtPct(ev.segment_return, 2, true)}）`;
        out.push({
          idx,
          key,
          date: ev.date,
          text,
          color,
        });
      }
    }
    for (const [key, label, list] of [
      ['M50', '50/50 月度再平衡', basisPack.switch_history.B_5050_M],
      ['Q50', '50/50 季度再平衡', basisPack.switch_history.B_5050_Q],
    ] as const) {
      for (const ev of list) {
        const idx = snapEventIndex(dates, ev.date);
        if (idx === null) continue;
        out.push({
          idx,
          key,
          date: ev.date,
          text: `${label}（调前成长 ${fmtPct(ev.pre_g, 1)} → 50%）`,
          color: key === 'M50' ? '#C96442' : '#2D6A4F',
        });
      }
    }
    return out;
  }, [chartPoints, basisPack]);
  const hoverMarks = activeIdx !== null ? eventMarks.filter((m) => m.idx === activeIdx && !hidden[m.key]) : [];

  const rangeStart = chartPoints[0]?.d ?? fullPack?.start_date ?? '—';
  const rangeEnd = chartPoints[chartPoints.length - 1]?.d ?? fullPack?.end_date ?? '—';

  if (!fullPack || !metricsPack) {
    return (
      <section className="card" aria-label="收益率曲线与指标对比">
        <div className="loading-box">当前口径暂无完整收益率曲线数据。</div>
      </section>
    );
  }

  return (
    <section className="card" aria-label="收益率曲线与指标对比">
      <div className="card-head">
        <div>
          <h2>区间收益率曲线与核心指标对比（{activeBasis === 'etf_basis' ? '场内ETF实盘' : '全收益指数'}）</h2>
          <p className="card-desc">
            严格因果回测（t 日收盘出信号 → t+1 开盘成交，单边 8 bps 成本）· 区间起点归零（0.00%）· {rangeStart} 至 {rangeEnd}
            {releaseDate ? ` · 发布日 ${releaseDate}（虚线后为发布后前向）` : ''}
          </p>
        </div>
        <div className="segmented" role="tablist" aria-label="收益率区间切换">
          {rangeOptions.map((opt) => (
            <button
              key={opt.id}
              type="button"
              className={effectiveRange === opt.id ? 'active' : ''}
              onClick={() => {
                setRangeKey(opt.id);
                setHoverIdx(null);
                setPinnedIdx(null);
              }}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      <div className="chart-legend">
        {activeSeriesMeta.map((s) => (
          <button
            key={s.key}
            type="button"
            className={`legend-chip ${hidden[s.key] ? 'off' : ''}`}
            onClick={() => toggleSeries(s.key)}
          >
            <span className="legend-swatch" style={{ background: s.color }} />
            {s.label}
          </button>
        ))}
        {releaseDate && (
          <span
            className="legend-chip"
            style={{ cursor: 'default', borderColor: '#E9C1B0', background: '#FBF0EB', color: '#B45332' }}
          >
            <span style={{ display: 'inline-block', width: 10, height: 0, borderTop: '2px dashed #C96442' }} />
            {`发布日 ${releaseDate}`}
          </span>
        )}
        <button
          type="button"
          className={`legend-chip ${showMarks ? '' : 'off'}`}
          onClick={() => setShowMarks((v) => !v)}
          title="在曲线上标注 R3 切换点与 50/50 再平衡点"
        >
          <span style={{ color: '#495878', fontSize: 11, lineHeight: 1 }}>◆</span>
          <span style={{ color: '#9A642E', fontSize: 11, lineHeight: 1 }}>◆</span>
          切换点 / 再平衡点
        </button>
      </div>

      <div
        className="svg-wrap"
        onPointerMove={(e) => {
          if (pinnedIdx !== null) return;
          if ((e.target as Element).closest?.('.chart-tooltip')) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const relX = ((e.clientX - rect.left) / Math.max(rect.width, 1)) * w;
          const t = Math.max(0, Math.min(1, (relX - padL) / (w - padL - padR)));
          setHoverIdx(Math.round(t * Math.max(0, chartPoints.length - 1)));
        }}
        onClick={(e) => {
          if ((e.target as Element).closest?.('.chart-tooltip')) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const relX = ((e.clientX - rect.left) / Math.max(rect.width, 1)) * w;
          const t = Math.max(0, Math.min(1, (relX - padL) / (w - padL - padR)));
          const idx = Math.round(t * Math.max(0, chartPoints.length - 1));
          setPinnedIdx((prev) => (prev === idx ? null : idx));
        }}
        onPointerLeave={() => setHoverIdx(null)}
      >
        <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label="策略区间收益率折线图">
          <defs>
            {primaryArea && (
              <linearGradient id={`${gradBaseId}-${primaryArea.key}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={primaryArea.color} stopOpacity="0.16" />
                <stop offset="68%" stopColor={primaryArea.color} stopOpacity="0.03" />
                <stop offset="100%" stopColor={primaryArea.color} stopOpacity="0" />
              </linearGradient>
            )}
          </defs>
          {yTicks.map((tv) => (
            <g key={tv}>
              <line x1={padL} x2={w - padR} y1={yOf(tv)} y2={yOf(tv)} stroke="#EAE5D9" strokeWidth={0.85} strokeDasharray="2 3" />
              <text x={padL - 8} y={yOf(tv) + 4} textAnchor="end" fontSize={11} fill="#86847C" className="tabular">
                {fmtPct(tv, yTickDigits, true)}
              </text>
            </g>
          ))}
          {/* 0% dashed baseline */}
          {minY <= 0 && maxY >= 0 && (
            <line
              x1={padL}
              x2={w - padR}
              y1={yOf(0)}
              y2={yOf(0)}
              stroke="#B8B0A0"
              strokeDasharray="4 3"
              strokeWidth={1}
            />
          )}
          {/* Post-release forward shading & vertical boundary line */}
          {releaseMarker && (
            <g className="release-marker">
              {releaseMarker.hasForwardPoints && (
                <rect
                  x={releaseMarker.x}
                  y={padT}
                  width={Math.max(0, w - padR - releaseMarker.x)}
                  height={h - padT - padB}
                  fill="rgba(201, 100, 66, 0.08)"
                />
              )}
              <line
                x1={releaseMarker.x}
                x2={releaseMarker.x}
                y1={padT}
                y2={h - padB}
                stroke="#C96442"
                strokeWidth={1.6}
                strokeDasharray="4 3"
              />
              <text
                x={
                  releaseMarker.labelAnchor === 'end'
                    ? releaseMarker.x - 4
                    : releaseMarker.labelAnchor === 'start'
                      ? releaseMarker.x + 4
                      : releaseMarker.x
                }
                y={padT + 11}
                textAnchor={releaseMarker.labelAnchor}
                fontSize={10.5}
                fontWeight={600}
                fill="#B45332"
              >
                {`发布日 ${releaseMarker.date}`}
              </text>
            </g>
          )}
          {/* X labels */}
          {chartPoints.length > 1 &&
            [0, 0.25, 0.5, 0.75, 1].map((t) => {
              const i = Math.round(t * (chartPoints.length - 1));
              return (
                <text
                  key={t}
                  x={xOf(i)}
                  y={h - 8}
                  textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'}
                  fontSize={11}
                  fill="#86847C"
                  className="tabular"
                >
                  {chartPoints[i].d}
                </text>
              );
            })}
          {primaryArea && primaryArea.d && (
            <path
              d={primaryArea.d}
              fill={`url(#${gradBaseId}-${primaryArea.key})`}
              stroke="none"
            />
          )}
          {visibleSeries.map((s) => {
            let started = false;
            const dAttr = chartPoints
              .map((pt, i) => {
                const val = pt[s.key];
                if (!Number.isFinite(val)) {
                  started = false;
                  return '';
                }
                const cmd = started ? 'L' : 'M';
                started = true;
                return `${cmd}${xOf(i).toFixed(1)},${yOf(val).toFixed(1)}`;
              })
              .filter(Boolean)
              .join(' ');
            if (!dAttr) return null;
            return (
              <path
                key={s.key}
                d={dAttr}
                fill="none"
                stroke={s.color}
                strokeWidth={s.key === 'R3' || s.key === 'F5' ? 2.25 : s.key === 'A3' || s.key === 'F3' ? 2.0 : 1.7}
                strokeDasharray={s.dash}
                strokeLinejoin="round"
              />
            );
          })}
          {primaryArea && primaryArea.lastValid && activeIdx === null && (
            <g className="curve-end-halo" pointerEvents="none">
              <circle
                cx={primaryArea.lastValid.x}
                cy={primaryArea.lastValid.y}
                r={9}
                fill={primaryArea.color}
                fillOpacity={0.13}
              />
              <circle
                cx={primaryArea.lastValid.x}
                cy={primaryArea.lastValid.y}
                r={5.2}
                fill={primaryArea.color}
                fillOpacity={0.22}
              />
              <circle
                cx={primaryArea.lastValid.x}
                cy={primaryArea.lastValid.y}
                r={3.2}
                fill={primaryArea.color}
                stroke="#FFFFFF"
                strokeWidth={1.5}
              />
            </g>
          )}
          {showMarks &&
            eventMarks
              .filter((m) => !hidden[m.key] && chartPoints[m.idx] && Number.isFinite(chartPoints[m.idx][m.key]))
              .map((m, i) => {
                const cx = xOf(m.idx);
                const cy = yOf(chartPoints[m.idx][m.key]);
                if (m.key === 'R3') {
                  return (
                    <g key={`ev-${m.key}-${m.date}-${i}`}>
                      <line x1={cx} x2={cx} y1={padT} y2={h - padB} stroke={m.color} strokeOpacity={0.22} strokeWidth={1} strokeDasharray="2 3" />
                      <path
                        d={`M${cx},${cy - 6.5} L${cx + 6.5},${cy} L${cx},${cy + 6.5} L${cx - 6.5},${cy} Z`}
                        fill={m.color}
                        stroke="#FFFFFF"
                        strokeWidth={1.6}
                      />
                    </g>
                  );
                }
                if (m.key === 'A3') {
                  return (
                    <path
                      key={`ev-${m.key}-${m.date}-${i}`}
                      d={`M${cx},${cy - 4.8} L${cx + 4.8},${cy} L${cx},${cy + 4.8} L${cx - 4.8},${cy} Z`}
                      fill="#FFFFFF"
                      stroke={m.color}
                      strokeWidth={1.7}
                    />
                  );
                }
                if (m.key === 'F5') {
                  return (
                    <path
                      key={`ev-${m.key}-${m.date}-${i}`}
                      d={`M${cx},${cy - 5} L${cx + 4.8},${cy + 3.8} L${cx - 4.8},${cy + 3.8} Z`}
                      fill="#FFFFFF"
                      stroke={m.color}
                      strokeWidth={1.6}
                    />
                  );
                }
                if (m.key === 'F3') {
                  return (
                    <rect
                      key={`ev-${m.key}-${m.date}-${i}`}
                      x={cx - 3.6}
                      y={cy - 3.6}
                      width={7.2}
                      height={7.2}
                      fill="#FFFFFF"
                      stroke={m.color}
                      strokeWidth={1.6}
                    />
                  );
                }
                return (
                  <circle
                    key={`ev-${m.key}-${m.date}-${i}`}
                    cx={cx}
                    cy={cy}
                    r={m.key === 'Q50' ? 4.4 : 3.2}
                    fill="#FFFFFF"
                    stroke={m.color}
                    strokeWidth={1.7}
                  />
                );
              })}
          {activeIdx !== null && chartPoints[activeIdx] && (
            <g>
              <line
                x1={xOf(activeIdx)}
                x2={xOf(activeIdx)}
                y1={padT}
                y2={h - padB}
                stroke="#3D3929"
                strokeWidth={1}
                strokeDasharray={pinnedIdx !== null ? 'none' : '3 3'}
                strokeOpacity={pinnedIdx !== null ? 0.55 : 0.34}
              />
              {visibleSeries.map((s) => {
                const val = chartPoints[activeIdx][s.key];
                if (!Number.isFinite(val)) return null;
                return (
                  <circle
                    key={`dot-${s.key}`}
                    cx={xOf(activeIdx)}
                    cy={yOf(val)}
                    r={s.key === 'R3' ? 4.6 : 3.6}
                    fill={s.color}
                    stroke="#FCFBF8"
                    strokeWidth={1.5}
                  />
                );
              })}
            </g>
          )}
          <rect x={0} y={0} width={w} height={h} fill="transparent" style={{ cursor: 'crosshair' }} />
        </svg>

        {activePt && (
          <div className={`chart-tooltip tabular ${dockLeft ? 'dock-left' : ''}`}>
            <div style={{ fontWeight: 700, marginBottom: 4 }}>
              {activePt.d}
              {releaseDate && (
                <span
                  style={{
                    fontWeight: 500,
                    fontSize: 10.5,
                    color: activePt.d > releaseDate ? '#E8AE82' : '#B5AE9E',
                    marginLeft: 6,
                  }}
                >
                  {activePt.d > releaseDate ? '发布后前向' : '历史回测'}
                </span>
              )}
            </div>
            {showMarks &&
              hoverMarks.map((m, i) => (
                <div key={`tip-${m.key}-${i}`} style={{ marginBottom: 4, fontSize: 11, color: '#F0D9CC', maxWidth: '100%', lineHeight: 1.45 }}>
                  <span style={{ color: m.color === '#495878' ? '#AFC0E0' : m.color === '#9A642E' ? '#E8B887' : '#F0D9CC' }}>●</span> {m.text}
                </div>
              ))}
            {visibleSeries.map((s) => {
              const cumRet = activePt[s.key];
              const d1 = dailyChangeMaps[s.key].get(activePt.d) ?? null;
              const normNav = activePt[`norm${s.key}` as const];
              return (
                <div className="chart-tooltip-row" key={s.key}>
                  <span style={{ color: '#D8D2C5' }}>
                    <span
                      style={{
                        display: 'inline-block',
                        width: 7,
                        height: 7,
                        borderRadius: '50%',
                        background: s.color,
                        marginRight: 5,
                      }}
                    />
                    {s.label}
                  </span>
                  <span style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <strong style={{ color: Number.isFinite(cumRet) ? (cumRet > 0 ? '#F5B7AE' : cumRet < 0 ? '#9ED8BA' : '#FAF9F5') : '#A8A295' }}>
                      {fmtPct(cumRet, 2, true)}
                    </strong>
                    <span style={{ color: '#A8A295', marginLeft: 5 }}>
                      日 {fmtPct(d1, 2, true)} · {Number.isFinite(normNav) ? normNav.toFixed(3) : '—'}
                    </span>
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="table-scroll-hint">← 左右滑动查看完整指标表 →</div>
      <div className="table-scroll-wrap sticky-first" style={{ marginTop: 14 }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>策略</th>
              <th className="num">日涨跌</th>
              <th className="num">近1月</th>
              <th className="num">近3月</th>
              <th className="num">近1年</th>
              <th className="num">累计收益</th>
              <th className="num">年化 CAGR</th>
              <th className="num">最大回撤</th>
              <th className="num">夏普</th>
              <th className="num">卡玛</th>
              <th className="num">年化波动</th>
            </tr>
          </thead>
          <tbody>
            {activeSeriesMeta.map((s) => {
              const m = metricsPack.metrics[s.stratKey];
              const pr = periodReturnsMap[s.stratKey];
              if (!m || !pr) return null;
              return (
                <tr key={s.key}>
                  <td>
                    <span className="legend-swatch" style={{ background: s.color, display: 'inline-block', marginRight: 7 }} />
                    <strong>{s.label}</strong>
                  </td>
                  <td className={`num ${retTone(pr.d1)}`}><strong>{fmtPct(pr.d1, 2, true)}</strong></td>
                  <td className={`num ${retTone(pr.m1)}`}>{fmtPct(pr.m1, 2, true)}</td>
                  <td className={`num ${retTone(pr.m3)}`}>{fmtPct(pr.m3, 2, true)}</td>
                  <td className={`num ${retTone(pr.y1)}`}>{fmtPct(pr.y1, 2, true)}</td>
                  <td className={`num ${retTone(m.total_return)}`}><strong>{fmtPct(m.total_return, 2, true)}</strong></td>
                  <td className={`num ${retTone(m.cagr)}`}><strong>{fmtPct(m.cagr, 2, true)}</strong></td>
                  <td className="num tone-down">{fmtPct(m.mdd, 2)}</td>
                  <td className="num">{fmtNum(m.sharpe, 2)}</td>
                  <td className="num">{fmtNum(m.calmar, 2)}</td>
                  <td className="num">{fmtPct(m.ann_vol, 2)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {sampleYears.length >= 2 && (
        <div className="table-scroll-wrap sticky-first" style={{ marginTop: 14 }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>逐年收益</th>
                {sampleYears.map((yr) => (
                  <th key={yr} className="num">{yr}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {activeSeriesMeta.map((s) => {
                const sm = metricsPack.metrics[s.stratKey];
                if (!sm) return null;
                return (
                  <tr key={s.key}>
                    <td><strong>{s.label}</strong></td>
                    {sampleYears.map((yr) => {
                      const val = sm.yearly_returns[yr];
                      return (
                        <td key={yr} className={`num ${retTone(val)}`}>
                          {fmtPct(val, 1, true)}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
