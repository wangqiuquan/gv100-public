import { useMemo, useRef, useState } from 'react';
import type { FocusStrategy } from '../types';
import { findReleaseMarkerX, fmtNum, fmtPct, retTone } from '../format';

interface Props {
  strategies: FocusStrategy[];
  usFetchErrors: Record<string, string>;
  onOpenPlanner?: (strategyId: string) => void;
}

const RANGE_OPTIONS = [
  { id: '3m', label: '近3月', days: 92 },
  { id: '1y', label: '近1年', days: 366 },
  { id: '3y', label: '近3年', days: 1096 },
  { id: 'all', label: '全部', days: 0 },
] as const;

export function FocusMonitorBoard({ strategies, usFetchErrors, onOpenPlanner }: Props) {
  const [selectedId, setSelectedId] = useState<string>(strategies[0]?.id ?? '');
  const [rangeId, setRangeId] = useState<(typeof RANGE_OPTIONS)[number]['id']>('1y');
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const detailRef = useRef<HTMLElement | null>(null);

  const handleSelectCard = (id: string) => {
    setSelectedId(id);
    setHoverIdx(null);
    if (typeof window !== 'undefined' && window.innerWidth <= 768 && detailRef.current) {
      window.setTimeout(() => {
        detailRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 40);
    }
  };

  const selected = strategies.find((s) => s.id === selectedId) ?? strategies[0];
  const errCount = Object.keys(usFetchErrors || {}).length;

  const slicedCurve = useMemo(() => {
    if (!selected) return [];
    const pts = selected.curve;
    const opt = RANGE_OPTIONS.find((r) => r.id === rangeId);
    if (!opt || opt.days === 0 || pts.length < 2) return pts;
    const endDt = new Date(`${pts[pts.length - 1].d}T00:00:00Z`);
    const cutoff = new Date(endDt.getTime() - opt.days * 86_400_000).toISOString().slice(0, 10);
    const filtered = pts.filter((p) => p.d >= cutoff);
    return filtered.length >= 2 ? filtered : pts;
  }, [selected, rangeId]);

  const normCurve = useMemo(() => {
    if (!slicedCurve.length) return [];
    const base = slicedCurve[0].nav || 1;
    return slicedCurve.map((p) => ({ d: p.d, nav: p.nav / base }));
  }, [slicedCurve]);

  const periodRet = normCurve.length >= 2 ? normCurve[normCurve.length - 1].nav - 1 : 0;

  const w = 820;
  const h = 240;
  const padL = 50;
  const padR = 14;
  const padT = 14;
  const padB = 26;
  const lo = normCurve.length ? Math.min(...normCurve.map((p) => p.nav)) : 0.9;
  const hi = normCurve.length ? Math.max(...normCurve.map((p) => p.nav)) : 1.1;
  const pad = Math.max(0.03, (hi - lo) * 0.1);
  const minY = lo - pad;
  const maxY = hi + pad;
  const xOf = (i: number) => padL + (normCurve.length <= 1 ? 0 : (i / (normCurve.length - 1)) * (w - padL - padR));
  const yOf = (v: number) => padT + (1 - (v - minY) / Math.max(maxY - minY, 1e-6)) * (h - padT - padB);
  const pathD = normCurve.map((p, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(p.nav).toFixed(1)}`).join(' ');
  const activePt = hoverIdx !== null && normCurve[hoverIdx] ? normCurve[hoverIdx] : null;
  const releaseMarker = useMemo(
    () => findReleaseMarkerX(normCurve.map((p) => p.d), selected?.release_date, xOf, { padL, w, padR }),
    [normCurve, selected?.release_date],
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

      <div className="focus-grid">
        {strategies.map((s) => (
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
                日涨跌 <strong className={retTone(s.latest_daily_return)}>{fmtPct(s.latest_daily_return, 2, true)}</strong>
              </span>
              <span>
                近1年 <strong className={retTone(s.metrics_1y.cagr)}>{fmtPct(s.metrics_1y.cagr, 1, true)}</strong>
              </span>
              <span>
                年化 <strong className={retTone(s.metrics_full.cagr)}>{fmtPct(s.metrics_full.cagr, 1, true)}</strong>
              </span>
              <span>
                回撤 <strong className="tone-down">{fmtPct(s.metrics_full.mdd, 1)}</strong>
              </span>
            </div>
          </button>
        ))}
      </div>

      {selected && (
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
                    onClick={() => { setRangeId(r.id); setHoverIdx(null); }}
                  >
                    {r.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="grid-3" style={{ marginBottom: 14 }}>
            <div className="regime-card">
              <small>所选区间累计收益</small>
              <strong className={retTone(periodRet)}>{fmtPct(periodRet, 2, true)}</strong>
              <p>{normCurve[0]?.d} — {normCurve[normCurve.length - 1]?.d}</p>
            </div>
            <div className="regime-card">
              <small>2020以来年化 / 夏普</small>
              <strong className={retTone(selected.metrics_full.cagr)}>
                {fmtPct(selected.metrics_full.cagr, 1, true)} / {fmtNum(selected.metrics_full.sharpe, 2)}
              </strong>
              <p>区间起始 {selected.metrics_full.start_date}</p>
            </div>
            <div className="regime-card">
              <small>2020以来最大回撤 / 近1年</small>
              <strong className="tone-down">{fmtPct(selected.metrics_full.mdd, 1)}</strong>
              <p>
                近1年 <span className={retTone(selected.metrics_1y.cagr)}>{fmtPct(selected.metrics_1y.cagr, 1, true)}</span> · 回撤 {fmtPct(selected.metrics_1y.mdd, 1)}
              </p>
            </div>
          </div>

          <div
            className="svg-wrap"
            onPointerMove={(e) => {
              const rect = e.currentTarget.getBoundingClientRect();
              const relX = ((e.clientX - rect.left) / rect.width) * w;
              const t = Math.max(0, Math.min(1, (relX - padL) / (w - padL - padR)));
              setHoverIdx(Math.round(t * Math.max(0, normCurve.length - 1)));
            }}
            onPointerLeave={() => setHoverIdx(null)}
          >
            <svg viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`${selected.title}净值曲线`}>
              {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                const tv = minY + (maxY - minY) * t;
                return (
                  <g key={t}>
                    <line x1={padL} x2={w - padR} y1={yOf(tv)} y2={yOf(tv)} stroke="#eef2f6" strokeWidth={1} />
                    <text x={padL - 8} y={yOf(tv) + 4} textAnchor="end" fontSize={11} fill="#64748b">
                      {tv.toFixed(2)}
                    </text>
                  </g>
                );
              })}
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
              <path d={pathD} fill="none" stroke="#1d4ed8" strokeWidth={2.2} strokeLinejoin="round" />
              {normCurve.length > 1 &&
                [0, 0.5, 1].map((t) => {
                  const i = Math.round(t * (normCurve.length - 1));
                  return (
                    <text key={t} x={xOf(i)} y={h - 6} textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'} fontSize={11} fill="#64748b">
                      {normCurve[i].d}
                    </text>
                  );
                })}
              {hoverIdx !== null && normCurve[hoverIdx] && (
                <line x1={xOf(hoverIdx)} x2={xOf(hoverIdx)} y1={padT} y2={h - padB} stroke="#0f172a" strokeWidth={1} strokeOpacity={0.3} />
              )}
            </svg>
            {activePt && (
              <div className="chart-tooltip tabular">
                <div style={{ fontWeight: 700 }}>
                  {activePt.d}
                  {selected.release_date && (
                    <span style={{ fontWeight: 500, fontSize: 10.5, color: activePt.d > selected.release_date ? '#fbbf24' : '#94a3b8', marginLeft: 6 }}>
                      {activePt.d > selected.release_date ? '发布后前向' : '历史回测'}
                    </span>
                  )}
                </div>
                <div className="chart-tooltip-row">
                  <span>归一化净值</span>
                  <strong>{activePt.nav.toFixed(3)}</strong>
                </div>
              </div>
            )}
          </div>

          <div className="table-wrap" style={{ marginTop: 14 }}>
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
                  <tr><td colSpan={5} style={{ textAlign: 'center', color: 'var(--ink-muted)' }}>暂无调仓记录</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
