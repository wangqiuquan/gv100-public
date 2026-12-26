import { useEffect, useMemo, useState } from 'react';
import {
  calcIntervalReturn,
  computeDailyChanges,
  sliceCurveByRange,
  type CurveRangeKey,
} from '../curveUtils';
import { fmtPct as fmtRatioPct } from '../format';

export interface EquityChartProps {
  title: string;
  curve: Array<[string, number]>;
  cashCurve?: Array<[string, number]>;
  cashLabel?: string;
  benchCurve?: Array<[string, number]>;
  benchLabel?: string;
  releaseDate?: string;
  rangeKey: Extract<CurveRangeKey, '1m' | '3m' | '1y' | '3y' | 'all'>;
  accentColor?: string;
  cashColor?: string;
  benchColor?: string;
  forwardFill?: string;
  ariaLabel?: string;
  resetKey?: string;
}

export function InteractiveEquityChart({
  title,
  curve,
  cashCurve,
  cashLabel = '纯现金基线',
  benchCurve,
  benchLabel = '纯防守底仓基准',
  releaseDate,
  rangeKey,
  accentColor = '#2D6A4F',
  cashColor = '#C96442',
  benchColor = '#9C9588',
  forwardFill = 'rgba(45, 106, 79, 0.06)',
  ariaLabel = '策略区间收益率折线图',
  resetKey,
}: EquityChartProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [pinnedIdx, setPinnedIdx] = useState<number | null>(null);

  useEffect(() => {
    setHoverIdx(null);
    setPinnedIdx(null);
  }, [rangeKey, resetKey]);

  const fullDailyMap = useMemo(() => {
    const map = new Map<string, number | null>();
    const chgs = computeDailyChanges((curve || []).map((p) => p[1]));
    for (let i = 0; i < (curve || []).length; i++) {
      map.set(curve[i][0], chgs[i]);
    }
    return map;
  }, [curve]);

  const fullCashDailyMap = useMemo(() => {
    const map = new Map<string, number | null>();
    if (!cashCurve || cashCurve.length < 2) return map;
    const chgs = computeDailyChanges(cashCurve.map((p) => p[1]));
    for (let i = 0; i < cashCurve.length; i++) {
      map.set(cashCurve[i][0], chgs[i]);
    }
    return map;
  }, [cashCurve]);

  const chartData = useMemo(() => {
    const mainObjs = (curve || []).map(([d, v]) => ({ d, v }));
    if (mainObjs.length < 2) return null;
    const slicedMain = sliceCurveByRange(mainObjs, rangeKey);
    if (slicedMain.length < 2) return null;

    const baseNav = slicedMain[0].v;
    const cashMap = new Map((cashCurve || []).map((p) => [p[0], p[1]]));
    const benchMap = new Map((benchCurve || []).map((p) => [p[0], p[1]]));

    const resolveStart = (m: Map<string, number>, d0: string): number => {
      const hit = m.get(d0);
      if (hit !== undefined && hit > 0) return hit;
      for (const [k, val] of m) {
        if (k >= d0 && val > 0) return val;
      }
      return baseNav;
    };

    const cashBase = cashCurve && cashCurve.length > 0 ? resolveStart(cashMap, slicedMain[0].d) : baseNav;
    const benchBase = benchCurve && benchCurve.length > 0 ? resolveStart(benchMap, slicedMain[0].d) : baseNav;

    const ptsMain = slicedMain.map((pt) => [pt.d, calcIntervalReturn(pt.v, baseNav), pt.v / baseNav] as [string, number, number]);

    let lastCash = cashBase;
    const ptsCash =
      cashCurve && cashCurve.length > 0
        ? slicedMain.map((pt) => {
            const hit = cashMap.get(pt.d);
            if (hit !== undefined && hit > 0) lastCash = hit;
            return [pt.d, calcIntervalReturn(lastCash, cashBase)] as [string, number];
          })
        : null;

    let lastBench = benchBase;
    const ptsBench =
      benchCurve && benchCurve.length > 0
        ? slicedMain.map((pt) => {
            const hit = benchMap.get(pt.d);
            if (hit !== undefined && hit > 0) lastBench = hit;
            return [pt.d, calcIntervalReturn(lastBench, benchBase)] as [string, number];
          })
        : null;

    let minY = 0;
    let maxY = 0;
    for (const arr of [ptsMain, ptsCash, ptsBench]) {
      if (!arr) continue;
      for (const pt of arr) {
        const v = pt[1];
        if (v < minY) minY = v;
        if (v > maxY) maxY = v;
      }
    }
    const span = Math.max(maxY - minY, 0.02);
    minY -= span * 0.08;
    maxY += span * 0.12;
    const yTickDigits = maxY - minY >= 1 ? 0 : maxY - minY >= 0.15 ? 1 : 2;

    const w = 860;
    const h = 285;
    const padL = 62;
    const padR = 18;
    const padT = 22;
    const padB = 30;
    const pw = w - padL - padR;
    const ph = h - padT - padB;
    const denom = Math.max(ptsMain.length - 1, 1);
    const xAt = (i: number) => padL + (i / denom) * pw;
    const yAt = (v: number) => padT + ((maxY - v) / Math.max(maxY - minY, 1e-6)) * ph;

    const toPath = (arr: Array<[string, number] | [string, number, number]>) =>
      arr.map((pt, idx) => `${idx === 0 ? 'M' : 'L'}${xAt(idx).toFixed(1)},${yAt(pt[1]).toFixed(1)}`).join(' ');

    const rawRelIdx = releaseDate ? ptsMain.findIndex(([d]) => d >= releaseDate) : -1;
    const relAfterEnd = Boolean(releaseDate && rawRelIdx < 0 && releaseDate > ptsMain[ptsMain.length - 1][0]);
    const relIdx = relAfterEnd ? ptsMain.length - 1 : rawRelIdx;
    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => minY + (maxY - minY) * t);

    return {
      w,
      h,
      padL,
      padR,
      padT,
      padB,
      pw,
      ph,
      xAt,
      yAt,
      minY,
      maxY,
      yTickDigits,
      ptsMain,
      ptsCash,
      ptsBench,
      mainPath: toPath(ptsMain),
      cashPath: ptsCash ? toPath(ptsCash) : null,
      benchPath: ptsBench ? toPath(ptsBench) : null,
      relIdx,
      relAfterEnd,
      yTicks,
    };
  }, [curve, cashCurve, benchCurve, rangeKey, releaseDate]);

  if (!chartData) return null;

  const activeIdx =
    pinnedIdx !== null && pinnedIdx < chartData.ptsMain.length
      ? pinnedIdx
      : hoverIdx !== null && hoverIdx < chartData.ptsMain.length
        ? hoverIdx
        : null;

  const activeHover =
    activeIdx !== null
      ? {
          d: chartData.ptsMain[activeIdx][0],
          mainRet: chartData.ptsMain[activeIdx][1],
          normNav: chartData.ptsMain[activeIdx][2],
          cashRet: chartData.ptsCash ? chartData.ptsCash[activeIdx][1] : null,
          cashDailyRet: fullCashDailyMap.get(chartData.ptsMain[activeIdx][0]) ?? null,
          benchRet: chartData.ptsBench ? chartData.ptsBench[activeIdx][1] : null,
          dailyRet: fullDailyMap.get(chartData.ptsMain[activeIdx][0]) ?? null,
        }
      : null;

  const dockLeft = activeIdx !== null && chartData.ptsMain.length > 1 && activeIdx / (chartData.ptsMain.length - 1) > 0.55;

  const idxFromClientX = (svg: SVGSVGElement, clientX: number): number => {
    const rect = svg.getBoundingClientRect();
    const relX = ((clientX - rect.left) / Math.max(rect.width, 1)) * chartData.w;
    const t = Math.max(0, Math.min(1, (relX - chartData.padL) / chartData.pw));
    return Math.round(t * Math.max(0, chartData.ptsMain.length - 1));
  };

  return (
    <div className="eq-chart-wrap">
      <div className="svg-wrap" onPointerLeave={() => setHoverIdx(null)}>
        <svg
          viewBox={`0 0 ${chartData.w} ${chartData.h}`}
          className="eq-line-svg"
          role="img"
          aria-label={ariaLabel}
          onPointerMove={(e) => {
            if (pinnedIdx === null) {
              setHoverIdx(idxFromClientX(e.currentTarget, e.clientX));
            }
          }}
          onPointerDown={(e) => {
            const idx = idxFromClientX(e.currentTarget, e.clientX);
            setHoverIdx(idx);
          }}
          onClick={(e) => {
            const idx = idxFromClientX(e.currentTarget, e.clientX);
            setPinnedIdx((prev) => (prev === idx ? null : idx));
          }}
        >
          {/* Y grid & ticks */}
          {chartData.yTicks.map((val, idx) => {
            const y = chartData.yAt(val);
            return (
              <g key={idx}>
                <line
                  x1={chartData.padL}
                  x2={chartData.w - chartData.padR}
                  y1={y}
                  y2={y}
                  stroke="#EAE5D9"
                  strokeWidth="0.85"
                  strokeDasharray="2,3"
                />
                <text
                  x={chartData.padL - 8}
                  y={y + 4}
                  textAnchor="end"
                  fontSize="10.5"
                  fill="#86847C"
                  className="tabular"
                >
                  {fmtRatioPct(val, chartData.yTickDigits, true)}
                </text>
              </g>
            );
          })}

          {/* 0% baseline */}
          {chartData.minY <= 0 && chartData.maxY >= 0 && (
            <line
              x1={chartData.padL}
              x2={chartData.w - chartData.padR}
              y1={chartData.yAt(0)}
              y2={chartData.yAt(0)}
              stroke="#B8B0A0"
              strokeDasharray="4,3"
              strokeWidth="1"
            />
          )}

          {/* Release date boundary */}
          {releaseDate && chartData.relIdx >= 0 && (() => {
            const rx = chartData.xAt(chartData.relIdx);
            return (
              <g>
                {!chartData.relAfterEnd && (
                  <rect
                    x={rx}
                    y={chartData.padT}
                    width={Math.max(0, chartData.w - chartData.padR - rx)}
                    height={chartData.ph}
                    fill={forwardFill}
                  />
                )}
                <line
                  x1={rx}
                  x2={rx}
                  y1={chartData.padT}
                  y2={chartData.padT + chartData.ph}
                  stroke={accentColor}
                  strokeWidth="1.4"
                  strokeDasharray="4,3"
                  strokeOpacity="0.82"
                />
                <text
                  x={chartData.relAfterEnd ? rx - 2 : Math.min(rx + 4, chartData.w - chartData.padR - 4)}
                  y={chartData.padT - 6}
                  textAnchor={rx > chartData.w - 135 ? 'end' : 'start'}
                  fontSize="10"
                  fontWeight="700"
                  fill={accentColor}
                >
                  {`发布日 ${releaseDate}`}
                </text>
              </g>
            );
          })()}

          {/* Series paths */}
          {chartData.benchPath && (
            <path d={chartData.benchPath} fill="none" stroke={benchColor} strokeWidth="1.45" strokeDasharray="4,3" />
          )}
          {chartData.cashPath && (
            <path d={chartData.cashPath} fill="none" stroke={cashColor} strokeWidth="1.5" strokeOpacity="0.78" />
          )}
          <path d={chartData.mainPath} fill="none" stroke={accentColor} strokeWidth="2.35" strokeLinejoin="round" />

          {/* Hover / Pinned crosshair & dots */}
          {activeIdx !== null && chartData.ptsMain[activeIdx] && (
            <g>
              <line
                x1={chartData.xAt(activeIdx)}
                x2={chartData.xAt(activeIdx)}
                y1={chartData.padT}
                y2={chartData.padT + chartData.ph}
                stroke="#3D3929"
                strokeWidth="1"
                strokeDasharray={pinnedIdx !== null ? 'none' : '3,3'}
                strokeOpacity={pinnedIdx !== null ? 0.55 : 0.38}
              />
              {chartData.ptsBench && (
                <circle
                  cx={chartData.xAt(activeIdx)}
                  cy={chartData.yAt(chartData.ptsBench[activeIdx][1])}
                  r="3.6"
                  fill={benchColor}
                  stroke="#FCFBF8"
                  strokeWidth="1.4"
                />
              )}
              {chartData.ptsCash && (
                <circle
                  cx={chartData.xAt(activeIdx)}
                  cy={chartData.yAt(chartData.ptsCash[activeIdx][1])}
                  r="3.8"
                  fill={cashColor}
                  stroke="#FCFBF8"
                  strokeWidth="1.4"
                />
              )}
              <circle
                cx={chartData.xAt(activeIdx)}
                cy={chartData.yAt(chartData.ptsMain[activeIdx][1])}
                r="4.8"
                fill={accentColor}
                stroke="#FCFBF8"
                strokeWidth="1.8"
              />
            </g>
          )}

          {/* X-axis dates */}
          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const idx = Math.round(t * (chartData.ptsMain.length - 1));
            return (
              <text
                key={t}
                x={chartData.xAt(idx)}
                y={chartData.h - 8}
                textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'}
                fontSize="10.5"
                fill="#86847C"
                className="tabular"
              >
                {rangeKey === '1m' || rangeKey === '3m'
                  ? chartData.ptsMain[idx][0].slice(5)
                  : chartData.ptsMain[idx][0].slice(0, 7)}
              </text>
            );
          })}

          {/* Full-area transparent hit rect for effortless hover & tap selection */}
          <rect
            x={0}
            y={0}
            width={chartData.w}
            height={chartData.h}
            fill="transparent"
            style={{ cursor: 'crosshair' }}
          />
        </svg>

        {activeHover && (
          <div className={`chart-tooltip tabular ${dockLeft ? 'dock-left' : ''}`}>
            <div style={{ fontWeight: 700, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <span>{activeHover.d}</span>
              {releaseDate && (
                <span
                  style={{
                    fontWeight: 500,
                    fontSize: 10.5,
                    color: activeHover.d > releaseDate ? '#E8AE82' : '#B5AE9E',
                  }}
                >
                  {activeHover.d > releaseDate ? '发布后前向' : '历史回测'}
                </span>
              )}
              {pinnedIdx !== null && (
                <span style={{ fontSize: 10, color: '#F0D9CC', opacity: 0.9 }}>已锁定</span>
              )}
            </div>
            <div className="chart-tooltip-row">
              <span style={{ color: '#E2DDD2' }}>
                <span
                  style={{
                    display: 'inline-block',
                    width: 7,
                    height: 7,
                    borderRadius: '50%',
                    background: accentColor,
                    marginRight: 5,
                  }}
                />
                {title.replace(/（.*?）/g, '')}
              </span>
              <strong style={{ color: activeHover.mainRet > 0 ? '#FCA5A5' : activeHover.mainRet < 0 ? '#6EE7B7' : '#FFF' }}>
                {fmtRatioPct(activeHover.mainRet, 2, true)}
              </strong>
            </div>
            <div className="chart-tooltip-row">
              <span style={{ color: '#B5AE9E' }}>当日涨跌</span>
              <strong
                style={{
                  color:
                    (activeHover.dailyRet ?? 0) > 0
                      ? '#FCA5A5'
                      : (activeHover.dailyRet ?? 0) < 0
                        ? '#6EE7B7'
                        : '#FFF',
                }}
              >
                {fmtRatioPct(activeHover.dailyRet, 2, true)}
              </strong>
            </div>
            <div className="chart-tooltip-row">
              <span style={{ color: '#B5AE9E' }}>区间净值</span>
              <strong>{activeHover.normNav.toFixed(4)}</strong>
            </div>
            {activeHover.cashRet !== null && (
              <div className="chart-tooltip-row">
                <span style={{ color: '#D8D2C5' }}>
                  <span
                    style={{
                      display: 'inline-block',
                      width: 7,
                      height: 7,
                      borderRadius: '50%',
                      background: cashColor,
                      marginRight: 5,
                    }}
                  />
                  {cashLabel.replace(/（.*?）/g, '')}
                </span>
                <span>
                  <strong>{fmtRatioPct(activeHover.cashRet, 2, true)}</strong>
                  {activeHover.cashDailyRet !== null && (
                    <span style={{ fontSize: 10.5, color: '#B5AE9E', marginLeft: 4 }}>
                      (日{fmtRatioPct(activeHover.cashDailyRet, 2, true)})
                    </span>
                  )}
                </span>
              </div>
            )}
            {activeHover.benchRet !== null && (
              <div className="chart-tooltip-row">
                <span style={{ color: '#D8D2C5' }}>
                  <span
                    style={{
                      display: 'inline-block',
                      width: 7,
                      height: 7,
                      borderRadius: '50%',
                      background: benchColor,
                      marginRight: 5,
                    }}
                  />
                  {benchLabel.replace(/（.*?）/g, '')}
                </span>
                <strong>{fmtRatioPct(activeHover.benchRet, 2, true)}</strong>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="eq-chart-footer">
        <div className="board-legend-row" style={{ marginTop: 0 }}>
          <span><i style={{ background: accentColor }} /> {title}</span>
          {chartData.ptsCash && <span><i style={{ background: cashColor }} /> {cashLabel}</span>}
          {chartData.ptsBench && <span><i style={{ background: benchColor }} /> {benchLabel}</span>}
          {releaseDate && <span><i style={{ background: accentColor, opacity: 0.65 }} /> 发布日 {releaseDate}</span>}
        </div>
        <div className="chart-pin-hint">
          {pinnedIdx !== null ? (
            <button type="button" className="pin-clear-btn" onClick={() => setPinnedIdx(null)}>
              已锁定 {activeHover?.d} · 点击解锁
            </button>
          ) : (
            <span>悬停查看 · 点击曲线锁定日期</span>
          )}
        </div>
      </div>
    </div>
  );
}
