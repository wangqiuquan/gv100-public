import { useEffect, useMemo, useState } from 'react';
import type { BasisKey, GvBasisPack, GvWindowKey, StrategyKey } from '../types';
import { findReleaseMarkerX, fmtNum, fmtPct, retTone } from '../format';

interface Props {
  activeBasis: BasisKey;
  etfPack: GvBasisPack;
  indexPack: GvBasisPack;
}

const SERIES_META: Array<{ key: 'R3' | 'M50' | 'Q50' | 'GRW' | 'VAL'; stratKey: StrategyKey; label: string; color: string; dash?: string }> = [
  { key: 'R3', stratKey: 'R3_REGRESS_MOM', label: 'R3 25日回归动量', color: '#dc2626' },
  { key: 'M50', stratKey: 'B_5050_M', label: '50/50 月度', color: '#2563eb' },
  { key: 'Q50', stratKey: 'B_5050_Q', label: '50/50 季度', color: '#0d9488', dash: '5 3' },
  { key: 'GRW', stratKey: 'B_GRW', label: '单买成长100', color: '#6366f1', dash: '2 2' },
  { key: 'VAL', stratKey: 'B_VAL', label: '单买价值100', color: '#d97706', dash: '2 2' },
];

export function PerformanceChart({ activeBasis, etfPack, indexPack }: Props) {
  const defaultWin: GvWindowKey = activeBasis === 'etf_basis' ? 'etf_live' : 'full';
  const [windowKey, setWindowKey] = useState<GvWindowKey>(defaultWin);
  const [hidden, setHidden] = useState<Record<string, boolean>>({});
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  useEffect(() => {
    setWindowKey(activeBasis === 'etf_basis' ? 'etf_live' : 'full');
    setHoverIdx(null);
  }, [activeBasis]);

  // Pick actual data pack for selected window
  const pack =
    windowKey === 'etf_live'
      ? etfPack.windows.full!
      : (indexPack.windows[windowKey] ?? indexPack.windows.full!);

  const curve = pack.curve;
  const visibleSeries = SERIES_META.filter((s) => !hidden[s.key]);

  const { minY, maxY, w, h, padL, padR, padT, padB } = useMemo(() => {
    let lo = Infinity;
    let hi = -Infinity;
    for (const pt of curve) {
      for (const s of visibleSeries) {
        const val = pt[s.key];
        if (val < lo) lo = val;
        if (val > hi) hi = val;
      }
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) {
      lo = 0.8;
      hi = 1.2;
    }
    const pad = Math.max(0.05, (hi - lo) * 0.08);
    return { minY: lo - pad, maxY: hi + pad, w: 840, h: 300, padL: 52, padR: 16, padT: 16, padB: 28 };
  }, [curve, visibleSeries]);

  const xOf = (idx: number) =>
    padL + (curve.length <= 1 ? 0 : (idx / (curve.length - 1)) * (w - padL - padR));
  const yOf = (val: number) =>
    padT + (1 - (val - minY) / Math.max(maxY - minY, 1e-6)) * (h - padT - padB);

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => minY + (maxY - minY) * t);
  const activePt = hoverIdx !== null && curve[hoverIdx] ? curve[hoverIdx] : null;
  const sampleYears = Object.keys(pack.metrics.R3_REGRESS_MOM.yearly_returns || {}).sort();
  const releaseDate = etfPack.release_date ?? indexPack.release_date;
  const releaseMarker = useMemo(
    () => findReleaseMarkerX(curve.map((p) => p.d), releaseDate, xOf, { padL, w, padR }),
    [curve, releaseDate, padL, w, padR],
  );

  const toggleSeries = (k: string) => {
    setHidden((prev) => ({ ...prev, [k]: !prev[k] }));
  };

  return (
    <section className="card" aria-label="净值与指标对比">
      <div className="card-head">
        <div>
          <h2>净值曲线与核心指标对比</h2>
          <p className="card-desc">
            严格因果回测（t 日收盘出信号 → t+1 开盘成交，单边 8 bps 成本）· {pack.start_date} 至 {pack.end_date}
            {releaseDate ? ` · 发布日 ${releaseDate}（虚线后为发布后前向）` : ''}
          </p>
        </div>
        <div className="segmented" role="tablist">
          <button
            type="button"
            className={windowKey === 'etf_live' ? 'active' : ''}
            onClick={() => { setWindowKey('etf_live'); setHoverIdx(null); }}
          >
            场内 ETF 实盘期
          </button>
          <button
            type="button"
            className={windowKey === 'post_revision' ? 'active' : ''}
            onClick={() => { setWindowKey('post_revision'); setHoverIdx(null); }}
          >
            2024.10 修订后
          </button>
          <button
            type="button"
            className={windowKey === 'full' ? 'active' : ''}
            onClick={() => { setWindowKey('full'); setHoverIdx(null); }}
          >
            14年全收益
          </button>
        </div>
      </div>

      <div className="chart-legend">
        {SERIES_META.map((s) => (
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
          <span className="legend-chip" style={{ cursor: 'default', borderColor: '#fde68a', background: '#fffbeb', color: '#b45309' }}>
            <span style={{ display: 'inline-block', width: 10, height: 0, borderTop: '2px dashed #d97706' }} />
            {`发布日 ${releaseDate}`}
          </span>
        )}
      </div>

      <div
        className="svg-wrap"
        onPointerMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const relX = ((e.clientX - rect.left) / rect.width) * w;
          const t = Math.max(0, Math.min(1, (relX - padL) / (w - padL - padR)));
          setHoverIdx(Math.round(t * Math.max(0, curve.length - 1)));
        }}
        onPointerLeave={() => setHoverIdx(null)}
      >
        <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label="策略净值折线图">
          {yTicks.map((tv) => (
            <g key={tv}>
              <line x1={padL} x2={w - padR} y1={yOf(tv)} y2={yOf(tv)} stroke="#eef2f6" strokeWidth={1} />
              <text x={padL - 8} y={yOf(tv) + 4} textAnchor="end" fontSize={11} fill="#64748b">
                {tv.toFixed(tv >= 10 ? 1 : 2)}
              </text>
            </g>
          ))}
          {/* Baseline 1.0 */}
          {minY < 1 && maxY > 1 && (
            <line x1={padL} x2={w - padR} y1={yOf(1)} y2={yOf(1)} stroke="#cbd5e1" strokeDasharray="3 3" strokeWidth={1} />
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
                  fill="rgba(217, 119, 6, 0.06)"
                />
              )}
              <line
                x1={releaseMarker.x}
                x2={releaseMarker.x}
                y1={padT}
                y2={h - padB}
                stroke="#d97706"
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
                fill="#b45309"
              >
                {`发布日 ${releaseMarker.date}`}
              </text>
            </g>
          )}
          {/* X labels */}
          {curve.length > 1 &&
            [0, 0.25, 0.5, 0.75, 1].map((t) => {
              const i = Math.round(t * (curve.length - 1));
              return (
                <text key={t} x={xOf(i)} y={h - 8} textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'} fontSize={11} fill="#64748b">
                  {curve[i].d}
                </text>
              );
            })}
          {visibleSeries.map((s) => {
            const dAttr = curve
              .map((pt, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(pt[s.key]).toFixed(1)}`)
              .join(' ');
            return (
              <path
                key={s.key}
                d={dAttr}
                fill="none"
                stroke={s.color}
                strokeWidth={s.key === 'R3' ? 2.4 : 1.75}
                strokeDasharray={s.dash}
                strokeLinejoin="round"
              />
            );
          })}
          {hoverIdx !== null && curve[hoverIdx] && (
            <line x1={xOf(hoverIdx)} x2={xOf(hoverIdx)} y1={padT} y2={h - padB} stroke="#0f172a" strokeWidth={1} strokeOpacity={0.3} />
          )}
        </svg>

        {activePt && (
          <div className="chart-tooltip tabular">
            <div style={{ fontWeight: 700, marginBottom: 4 }}>
              {activePt.d}
              {releaseDate && (
                <span style={{ fontWeight: 500, fontSize: 10.5, color: activePt.d > releaseDate ? '#fbbf24' : '#94a3b8', marginLeft: 6 }}>
                  {activePt.d > releaseDate ? '发布后前向' : '历史回测'}
                </span>
              )}
            </div>
            {visibleSeries.map((s) => (
              <div className="chart-tooltip-row" key={s.key}>
                <span style={{ color: '#cbd5e1' }}>
                  <span style={{ display: 'inline-block', width: 7, height: 7, borderRadius: '50%', background: s.color, marginRight: 5 }} />
                  {s.label}
                </span>
                <strong>{activePt[s.key].toFixed(3)}</strong>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="table-wrap" style={{ marginTop: 14 }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>策略</th>
              <th className="num">累计收益</th>
              <th className="num">年化 CAGR</th>
              <th className="num">最大回撤</th>
              <th className="num">夏普</th>
              <th className="num">卡玛</th>
              <th className="num">年化波动</th>
            </tr>
          </thead>
          <tbody>
            {SERIES_META.map((s) => {
              const m = pack.metrics[s.stratKey];
              return (
                <tr key={s.key}>
                  <td>
                    <span className="legend-swatch" style={{ background: s.color, display: 'inline-block', marginRight: 7 }} />
                    <strong>{s.label}</strong>
                  </td>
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
        <div className="table-wrap" style={{ marginTop: 14 }}>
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
              {SERIES_META.map((s) => (
                <tr key={s.key}>
                  <td><strong>{s.label}</strong></td>
                  {sampleYears.map((yr) => {
                    const val = pack.metrics[s.stratKey].yearly_returns[yr];
                    return (
                      <td key={yr} className={`num ${retTone(val)}`}>
                        {fmtPct(val, 1, true)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
