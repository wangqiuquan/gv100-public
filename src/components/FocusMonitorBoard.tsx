import { useEffect, useMemo, useRef, useState } from 'react';
import type { FocusStrategy, QdiiMonitor } from '../types';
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
  strategies: FocusStrategy[];
  usFetchErrors: Record<string, string>;
  qdiiMonitor?: QdiiMonitor | null;
  initialStrategyId?: string;
  onOpenPlanner?: (strategyId: string) => void;
}

const RANGE_OPTIONS: Array<{ id: Extract<CurveRangeKey, '1m' | '3m' | '1y' | '3y' | 'all'>; label: string }> = [
  { id: '1m', label: '近1月' },
  { id: '3m', label: '近3月' },
  { id: '1y', label: '近1年' },
  { id: '3y', label: '近3年' },
  { id: 'all', label: '成立以来' },
];

export function FocusMonitorBoard({
  strategies,
  usFetchErrors,
  qdiiMonitor,
  initialStrategyId,
  onOpenPlanner,
}: Props) {
  const [selectedId, setSelectedId] = useState<string>(() => {
    if (initialStrategyId && strategies.some((s) => s.id === initialStrategyId)) {
      return initialStrategyId;
    }
    return strategies[0]?.id ?? '';
  });
  const [rangeId, setRangeId] = useState<(typeof RANGE_OPTIONS)[number]['id']>('1y');
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [pinnedIdx, setPinnedIdx] = useState<number | null>(null);
  const [showMarks, setShowMarks] = useState(true);
  const detailRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (initialStrategyId && strategies.some((s) => s.id === initialStrategyId)) {
      setSelectedId(initialStrategyId);
      setHoverIdx(null);
      setPinnedIdx(null);
    }
  }, [initialStrategyId, strategies]);

  const handleSelectCard = (id: string) => {
    setSelectedId(id);
    setHoverIdx(null);
    setPinnedIdx(null);
    if (typeof window !== 'undefined' && window.innerWidth <= 768 && detailRef.current) {
      window.setTimeout(() => {
        detailRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 40);
    }
  };

  const selected = strategies.find((s) => s.id === selectedId) ?? strategies[0];
  const errCount = Object.keys(usFetchErrors || {}).length;

  const selectedReturns = useMemo(() => {
    if (!selected) return null;
    const resolved = resolvePeriodReturns(selected.period_returns, selected.curve);
    return {
      ...resolved,
      d1: resolved.d1 !== null ? resolved.d1 : (Number.isFinite(selected.latest_daily_return) ? selected.latest_daily_return : null),
    };
  }, [selected]);

  // Day-over-day returns from FULL curve so even index 0 of sliced view has true daily return
  const fullDailyMap = useMemo(() => {
    const map = new Map<string, number | null>();
    if (!selected) return map;
    const chgs = computeDailyChanges(selected.curve.map((p) => p.nav));
    for (let i = 0; i < selected.curve.length; i++) {
      map.set(selected.curve[i].d, chgs[i]);
    }
    return map;
  }, [selected]);

  const slicedCurve = useMemo(() => {
    if (!selected) return [];
    return sliceCurveByRange(selected.curve, rangeId);
  }, [selected, rangeId]);

  const plotCurve = useMemo(() => {
    if (!slicedCurve.length) return [];
    const base = slicedCurve[0].nav || 1;
    return slicedCurve.map((p) => ({
      d: p.d,
      ret: calcIntervalReturn(p.nav, base),
      nav: p.nav / base,
      rawNav: p.nav,
    }));
  }, [slicedCurve]);

  const w = 820;
  const h = 240;
  const padL = 60;
  const padR = 14;
  const padT = 16;
  const padB = 26;
  const lo = plotCurve.length ? Math.min(0, ...plotCurve.map((p) => p.ret)) : -0.05;
  const hi = plotCurve.length ? Math.max(0, ...plotCurve.map((p) => p.ret)) : 0.05;
  const span = Math.max(hi - lo, 0.02);
  const minY = lo - span * 0.1;
  const maxY = hi + span * 0.1;
  const yTickDigits = maxY - minY >= 1 ? 0 : maxY - minY >= 0.15 ? 1 : 2;
  const xOf = (i: number) => padL + (plotCurve.length <= 1 ? 0 : (i / (plotCurve.length - 1)) * (w - padL - padR));
  const yOf = (v: number) => padT + (1 - (v - minY) / Math.max(maxY - minY, 1e-6)) * (h - padT - padB);
  const pathD = plotCurve.map((p, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(p.ret).toFixed(1)}`).join(' ');
  const activeIdx = pinnedIdx !== null && pinnedIdx < plotCurve.length ? pinnedIdx : hoverIdx;
  const activePt = activeIdx !== null && plotCurve[activeIdx] ? plotCurve[activeIdx] : null;
  const dockLeft = activeIdx !== null && plotCurve.length > 1 && activeIdx / (plotCurve.length - 1) > 0.55;

  // Switch / rebalance markers snapped onto visible curve points
  const fmtWeights = (ws: Array<{ name: string; weight: number }>) =>
    ws.map((x) => `${x.name}${Math.round(x.weight * 100)}%`).join(' + ') || '空仓';
  const switchMarks = useMemo(() => {
    if (!selected) return [];
    const dates = plotCurve.map((p) => p.d);
    const out: Array<{ idx: number; date: string; text: string }> = [];
    for (const sw of selected.recent_switches) {
      const idx = snapEventIndex(dates, sw.date);
      if (idx === null) continue;
      out.push({ idx, date: sw.date, text: `${fmtWeights(sw.from)} → ${fmtWeights(sw.to)}` });
    }
    return out;
  }, [selected, plotCurve]);
  const hoverSwitches = activeIdx !== null ? switchMarks.filter((m) => m.idx === activeIdx) : [];
  const releaseMarker = useMemo(
    () => findReleaseMarkerX(plotCurve.map((p) => p.d), selected?.release_date, xOf, { padL, w, padR }),
    [plotCurve, selected?.release_date],
  );

  return (
    <div>
      {errCount > 0 && (
        <div className="ref-strip diverged" style={{ marginBottom: 14 }}>
          <span>提示：本次快照有 {errCount} 个美股标的未拉取成功（{Object.keys(usFetchErrors).join(', ')}），仅展示完整可用的策略。</span>
        </div>
      )}

      <div className="ref-strip" style={{ marginBottom: 14 }}>
        <span>
          口径说明：本页基于公开数据源复算（跨市场组合以美元复权净值计、未折算汇率），年化收益率与本地同花顺/人民币账本存在正常口径差异。
        </span>
      </div>

      {qdiiMonitor && qdiiMonitor.items.length > 0 && (
        <div
          className="ref-strip tabular"
          aria-label="QDII 溢价与额度监控"
          style={{ marginBottom: 14, display: 'flex', flexWrap: 'wrap', gap: '8px 14px', alignItems: 'center' }}
        >
          <span style={{ fontWeight: 600, color: '#2F2E2A' }}>QDII 溢价与额度</span>
          {qdiiMonitor.items.map((it) => {
            const pctStr = `${it.premium_pct >= 0 ? '+' : ''}${(it.premium_pct * 100).toFixed(2)}%`;
            const badgeStyle =
              it.status === 'high'
                ? { background: '#FBEAE6', color: '#A33A29', border: '1px solid #ECC4BC' }
                : it.status === 'warn'
                  ? { background: '#FBF2E4', color: '#9A642E', border: '1px solid #EBD3AD' }
                  : { background: '#F4F1EA', color: '#4B483F', border: '1px solid #E4DED0' };
            return (
              <span
                key={it.code}
                title={`${it.name} 场内价 ${it.close.toFixed(3)}（${it.trade_date}）/ 净值 ${it.unit_nav.toFixed(4)}（${it.nav_date}）`}
                style={{
                  ...badgeStyle,
                  borderRadius: 6,
                  padding: '2px 8px',
                  fontSize: 12,
                  lineHeight: 1.5,
                  whiteSpace: 'nowrap',
                }}
              >
                {it.name.replace('ETF', '').replace('国泰', '').replace('广发', '')} {it.code}{' '}
                <strong>{pctStr}</strong>
              </span>
            );
          })}
          {qdiiMonitor.quota_summary.length > 0 && qdiiMonitor.quota_summary[0].buy !== null && (
            <span style={{ fontSize: 12, color: '#6E6A5F' }}>
              纳指100 QDII可购 {qdiiMonitor.quota_summary[0].buy}/{qdiiMonitor.quota_summary[0].total ?? '--'}
              （无限额 {qdiiMonitor.quota_summary[0].unlimited ?? 0} 只）
            </span>
          )}
        </div>
      )}

      <div className="focus-grid">
        {strategies.map((s) => {
          const cardReturns = resolvePeriodReturns(s.period_returns, s.curve);
          const d1Val = cardReturns.d1 !== null ? cardReturns.d1 : s.latest_daily_return;
          return (
            <button
              key={s.id}
              type="button"
              className={`focus-card ${selected?.id === s.id ? 'active' : ''}`}
              onClick={() => handleSelectCard(s.id)}
            >
              <div className="focus-card-top">
                <span className="focus-tag">{s.tag}</span>
                <div style={{ display: 'flex', gap: 4 }}>
                  {s.changed_today && <span className="switch-badge changed">今日新信号</span>}
                  <span className={`market-badge ${s.market_type === 'CN' ? 'cn' : 'uscn'}`}>
                    {s.market_type === 'CN' ? '纯A股' : '中美'}
                  </span>
                </div>
              </div>
              <h3 className="focus-card-title">{s.title}</h3>
              <div className="focus-holdings">
                {s.current_weights.map((hw) => {
                  const pctVal = hw.weight * 100;
                  const pctText = Math.abs(pctVal - Math.round(pctVal)) < 0.05 ? `${Math.round(pctVal)}%` : `${pctVal.toFixed(1)}%`;
                  return (
                    <span key={hw.symbol} className="holding-chip tabular">
                      {hw.name} {pctText}
                    </span>
                  );
                })}
              </div>
              <div className="focus-stats tabular">
                <span>
                  日涨跌 <strong className={retTone(d1Val)}>{fmtPct(d1Val, 2, true)}</strong>
                </span>
                <span>
                  近1年 <strong className={retTone(cardReturns.y1)}>{fmtPct(cardReturns.y1, 1, true)}</strong>
                </span>
                <span>
                  年化 <strong className={retTone(s.metrics_full.cagr)}>{fmtPct(s.metrics_full.cagr, 1, true)}</strong>
                </span>
                <span>
                  回撤 <strong className="tone-down">{fmtPct(s.metrics_full.mdd, 1)}</strong>
                </span>
              </div>
            </button>
          );
        })}
      </div>

      {selected && selectedReturns && (
        <section ref={detailRef} className="card" aria-label="精选策略详情">
          <div className="card-head">
            <div>
              <h2>
                {selected.title}{' '}
                <span className="code-chip">{selected.id}</span>
              </h2>
              <p className="card-desc">
                {selected.summary} · 最新行情 {selected.latest_date} · 上次调仓 {selected.last_switch_date}
                {selected.release_date ? ` · 发布日 ${selected.release_date}` : ''}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              {onOpenPlanner && (
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => onOpenPlanner(selected.id)}
                >
                  计算该策略发工资怎么买 →
                </button>
              )}
              <div className="segmented">
                {RANGE_OPTIONS.map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    className={rangeId === r.id ? 'active' : ''}
                    onClick={() => {
                      setRangeId(r.id);
                      setHoverIdx(null);
                      setPinnedIdx(null);
                    }}
                  >
                    {r.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="focus-period-grid tabular">
            <div className="regime-card">
              <small>日涨跌</small>
              <strong className={retTone(selectedReturns.d1)}>{fmtPct(selectedReturns.d1, 2, true)}</strong>
              <p>{selected.latest_date}</p>
            </div>
            <div className="regime-card">
              <small>近1月</small>
              <strong className={retTone(selectedReturns.m1)}>{fmtPct(selectedReturns.m1, 2, true)}</strong>
              <p>日历回溯 1 月</p>
            </div>
            <div className="regime-card">
              <small>近3月</small>
              <strong className={retTone(selectedReturns.m3)}>{fmtPct(selectedReturns.m3, 2, true)}</strong>
              <p>日历回溯 3 月</p>
            </div>
            <div className="regime-card">
              <small>近1年</small>
              <strong className={retTone(selectedReturns.y1)}>{fmtPct(selectedReturns.y1, 2, true)}</strong>
              <p>区间回撤 {fmtPct(selected.metrics_1y.mdd, 1)}</p>
            </div>
            <div className="regime-card">
              <small>成立以来</small>
              <strong className={retTone(selectedReturns.all)}>{fmtPct(selectedReturns.all, 1, true)}</strong>
              <p>起始 {selected.metrics_full.start_date}</p>
            </div>
          </div>

          <div className="focus-meta-line tabular">
            <button
              type="button"
              className={`chip-btn ${showMarks ? 'active' : ''}`}
              onClick={() => setShowMarks((v) => !v)}
              title="在曲线上标注调仓点"
            >
              ◆ 标注调仓点（当前区间 {switchMarks.length} 个{selected.switch_total ? ` / 共 ${selected.switch_total} 次` : ''}）
            </button>
            <span>全期年化 <strong className={retTone(selected.metrics_full.cagr)}>{fmtPct(selected.metrics_full.cagr, 1, true)}</strong></span>
            <span>全期最大回撤 <strong className="tone-down">{fmtPct(selected.metrics_full.mdd, 1)}</strong></span>
            <span>全期夏普 <strong>{fmtNum(selected.metrics_full.sharpe, 2)}</strong></span>
            <span>当前区间：{plotCurve[0]?.d} — {plotCurve[plotCurve.length - 1]?.d}（起点 0.00%）</span>
          </div>

          <div
            className="svg-wrap"
            onPointerMove={(e) => {
              if (pinnedIdx !== null) return;
              const rect = e.currentTarget.getBoundingClientRect();
              const relX = ((e.clientX - rect.left) / Math.max(rect.width, 1)) * w;
              const t = Math.max(0, Math.min(1, (relX - padL) / (w - padL - padR)));
              setHoverIdx(Math.round(t * Math.max(0, plotCurve.length - 1)));
            }}
            onClick={(e) => {
              const rect = e.currentTarget.getBoundingClientRect();
              const relX = ((e.clientX - rect.left) / Math.max(rect.width, 1)) * w;
              const t = Math.max(0, Math.min(1, (relX - padL) / (w - padL - padR)));
              const idx = Math.round(t * Math.max(0, plotCurve.length - 1));
              setPinnedIdx((prev) => (prev === idx ? null : idx));
            }}
            onPointerLeave={() => setHoverIdx(null)}
          >
            <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`${selected.title}区间收益率曲线`}>
              {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                const tv = minY + (maxY - minY) * t;
                return (
                  <g key={t}>
                    <line x1={padL} x2={w - padR} y1={yOf(tv)} y2={yOf(tv)} stroke="#EAE5D9" strokeWidth={0.85} strokeDasharray="2 3" />
                    <text x={padL - 8} y={yOf(tv) + 4} textAnchor="end" fontSize={11} fill="#86847C" className="tabular">
                      {fmtPct(tv, yTickDigits, true)}
                    </text>
                  </g>
                );
              })}
              {/* 0% dashed baseline */}
              {minY <= 0 && maxY >= 0 && (
                <line
                  x1={padL}
                  x2={w - padR}
                  y1={yOf(0)}
                  y2={yOf(0)}
                  stroke="#B5AE9E"
                  strokeDasharray="4 3"
                  strokeWidth={1.1}
                />
              )}
              {releaseMarker && (
                <g className="release-marker">
                  {releaseMarker.hasForwardPoints && (
                    <rect
                      x={releaseMarker.x}
                      y={padT}
                      width={Math.max(0, w - padR - releaseMarker.x)}
                      height={h - padT - padB}
                      fill="rgba(201, 100, 66, 0.06)"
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
              <path d={pathD} fill="none" stroke="#C96442" strokeWidth={2.2} strokeLinejoin="round" />
              {showMarks &&
                switchMarks.map((m, i) => {
                  const cx = xOf(m.idx);
                  const cy = yOf(plotCurve[m.idx].ret);
                  return (
                    <g key={`sw-${m.date}-${i}`}>
                      <line x1={cx} x2={cx} y1={padT} y2={h - padB} stroke="#C96442" strokeOpacity={0.2} strokeWidth={1} strokeDasharray="2 3" />
                      <path
                        d={`M${cx},${cy - 6.5} L${cx + 6.5},${cy} L${cx},${cy + 6.5} L${cx - 6.5},${cy} Z`}
                        fill="#C96442"
                        stroke="#FFFFFF"
                        strokeWidth={1.6}
                      />
                    </g>
                  );
                })}
              {plotCurve.length > 1 &&
                [0, 0.5, 1].map((t) => {
                  const i = Math.round(t * (plotCurve.length - 1));
                  return (
                    <text
                      key={t}
                      x={xOf(i)}
                      y={h - 6}
                      textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'}
                      fontSize={11}
                      fill="#86847C"
                      className="tabular"
                    >
                      {plotCurve[i].d}
                    </text>
                  );
                })}
              {activeIdx !== null && plotCurve[activeIdx] && (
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
                  <circle
                    cx={xOf(activeIdx)}
                    cy={yOf(plotCurve[activeIdx].ret)}
                    r={4.6}
                    fill="#C96442"
                    stroke="#FCFBF8"
                    strokeWidth={1.6}
                  />
                </g>
              )}
              <rect x={0} y={0} width={w} height={h} fill="transparent" style={{ cursor: 'crosshair' }} />
            </svg>
            {activePt && (
              <div className={`chart-tooltip tabular ${dockLeft ? 'dock-left' : ''}`}>
                {showMarks &&
                  hoverSwitches.map((m, i) => (
                    <div key={`tip-${i}`} style={{ marginBottom: 5, fontSize: 11, color: '#F0D9CC', maxWidth: 260, lineHeight: 1.45 }}>
                      <span style={{ color: '#E8AE82' }}>◆ 调仓</span> {m.text}
                    </div>
                  ))}
                <div style={{ fontWeight: 700, marginBottom: 3 }}>
                  {activePt.d}
                  {selected.release_date && (
                    <span
                      style={{
                        fontWeight: 500,
                        fontSize: 10.5,
                        color: activePt.d > selected.release_date ? '#E8AE82' : '#B5AE9E',
                        marginLeft: 6,
                      }}
                    >
                      {activePt.d > selected.release_date ? '发布后前向' : '历史回测'}
                    </span>
                  )}
                </div>
                <div className="chart-tooltip-row">
                  <span>当日涨跌</span>
                  <strong
                    style={{
                      color:
                        (fullDailyMap.get(activePt.d) ?? 0) > 0
                          ? '#F5B7AE'
                          : (fullDailyMap.get(activePt.d) ?? 0) < 0
                            ? '#9ED8BA'
                            : '#FAF9F5',
                    }}
                  >
                    {fmtPct(fullDailyMap.get(activePt.d) ?? null, 2, true)}
                  </strong>
                </div>
                <div className="chart-tooltip-row">
                  <span>区间累计</span>
                  <strong style={{ color: activePt.ret > 0 ? '#F5B7AE' : activePt.ret < 0 ? '#9ED8BA' : '#FAF9F5' }}>
                    {fmtPct(activePt.ret, 2, true)}
                  </strong>
                </div>
                <div className="chart-tooltip-row">
                  <span>归一化净值</span>
                  <strong>{activePt.nav.toFixed(3)}</strong>
                </div>
              </div>
            )}
          </div>

          <div className="table-scroll-wrap" style={{ marginTop: 14 }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>调仓日</th>
                  <th>信号日</th>
                  <th>调出持仓</th>
                  <th>调入持仓</th>
                  <th className="num">双边换手</th>
                </tr>
              </thead>
              <tbody>
                {selected.recent_switches.map((sw, i) => (
                  <tr key={`${sw.date}-${i}`}>
                    <td className="tabular">{sw.date}</td>
                    <td className="tabular" style={{ color: 'var(--ink-muted)' }}>{sw.signal_date}</td>
                    <td>{sw.from.map((x) => `${x.name}(${Math.round(x.weight * 100)}%)`).join(' / ') || '空仓'}</td>
                    <td><strong>{sw.to.map((x) => `${x.name}(${Math.round(x.weight * 100)}%)`).join(' / ') || '空仓'}</strong></td>
                    <td className="num">{fmtPct(sw.turnover, 1)}</td>
                  </tr>
                ))}
                {!selected.recent_switches.length && (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'center', color: 'var(--ink-muted)' }}>暂无调仓记录</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
