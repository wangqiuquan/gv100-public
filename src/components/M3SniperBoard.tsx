import { useMemo, useState } from 'react';
import type { M3KlineMap, M3SnapshotData } from '../m3Types';
import { StockKlineChart, type KlineTradeMarker } from './StockKlineChart';

interface Props {
  data: M3SnapshotData;
  klines: M3KlineMap | null;
}

const ETF_LABELS: Record<string, string> = {
  USHJ511010: '国债ETF(511010)',
  USHJ518880: '黄金ETF(518880)',
  USHJ513100: '纳指ETF(513100)',
};

const REASON_SHORT: Record<string, string> = {
  BREADTH_NORM: '宽度修复',
  THESIS_INVALID: '基本面证伪',
  CATASTROPHIC_STOP: '-25%熔断',
  MAX_HOLD: '35日到期',
  DELIST: '退市清算',
};

function fmtPct(v: number, digits = 2): string {
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%`;
}

export function M3SniperBoard({ data, klines }: Props) {
  const [stratId, setStratId] = useState<string>(data.selected_strategies[1] || data.selected_strategies[0]);
  const [rangeKey, setRangeKey] = useState<'all' | '3y' | '1y'>('all');
  const [capitalInput, setCapitalInput] = useState<string>('200000');
  const [copied, setCopied] = useState(false);
  const [viewMode, setViewMode] = useState<'live' | 'history'>(() =>
    data.strategies[data.selected_strategies[0]]?.held_stocks.length > 0 ? 'live' : 'history'
  );
  const [selectedCampaignId, setSelectedCampaignId] = useState<string>('all');
  const [selectedKlineKey, setSelectedKlineKey] = useState<string>('');

  const strat = data.strategies[stratId];
  const bench = strat.benchmark_id ? data.benchmarks[strat.benchmark_id] : null;
  const latestBreadthPct = data.breadth.latest_pct_above_ma20 * 100;
  const releaseDate = data.meta.release_date;

  // Compute filtered equity curves
  const chartData = useMemo(() => {
    const main = strat.curve;
    if (!main.length) return null;
    const cutoffDate =
      rangeKey === 'all'
        ? '0000-01-01'
        : (() => {
            const last = new Date(main[main.length - 1][0]);
            last.setFullYear(last.getFullYear() - (rangeKey === '3y' ? 3 : 1));
            return last.toISOString().slice(0, 10);
          })();
    const slicedMain = main.filter((p) => p[0] >= cutoffDate);
    if (slicedMain.length < 2) return null;
    const baseNav = slicedMain[0][1];
    const cashMap = new Map(data.cash_baseline_curve.map((p) => [p[0], p[1]]));
    const benchMap = new Map((bench?.curve || []).map((p) => [p[0], p[1]]));
    const cashBase = cashMap.get(slicedMain[0][0]) || baseNav;
    const benchBase = benchMap.get(slicedMain[0][0]) || baseNav;

    const ptsMain = slicedMain.map(([d, v]) => [d, v / baseNav] as [string, number]);
    let lastCash = cashBase;
    const ptsCash = slicedMain.map(([d]) => {
      const hit = cashMap.get(d);
      if (hit !== undefined && hit > 0) lastCash = hit;
      return [d, lastCash / cashBase] as [string, number];
    });
    let lastBench = benchBase;
    const ptsBench = bench
      ? slicedMain.map(([d]) => {
          const hit = benchMap.get(d);
          if (hit !== undefined && hit > 0) lastBench = hit;
          return [d, lastBench / benchBase] as [string, number];
        })
      : null;

    let minY = Infinity;
    let maxY = -Infinity;
    for (const arr of [ptsMain, ptsCash, ptsBench]) {
      if (!arr) continue;
      for (const [, v] of arr) {
        if (v < minY) minY = v;
        if (v > maxY) maxY = v;
      }
    }
    const span = Math.max(maxY - minY, 0.05);
    minY -= span * 0.06;
    maxY += span * 0.08;

    const w = 860;
    const h = 255;
    const padL = 52;
    const padR = 18;
    const padT = 22;
    const padB = 30;
    const pw = w - padL - padR;
    const ph = h - padT - padB;
    const xAt = (i: number) => padL + (i / (ptsMain.length - 1)) * pw;
    const yAt = (v: number) => padT + ((maxY - v) / (maxY - minY)) * ph;

    const toPath = (arr: Array<[string, number]>) =>
      arr.map(([, v], idx) => `${idx === 0 ? 'M' : 'L'}${xAt(idx).toFixed(1)},${yAt(v).toFixed(1)}`).join(' ');

    const rawRelIdx = ptsMain.findIndex(([d]) => d >= releaseDate);
    const relAfterEnd = rawRelIdx < 0 && releaseDate > ptsMain[ptsMain.length - 1][0];
    const relIdx = relAfterEnd ? ptsMain.length - 1 : rawRelIdx;
    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => minY + (maxY - minY) * t);

    return {
      w, h, padL, padR, padT, padB, ph, pw, xAt, yAt,
      ptsMain,
      mainPath: toPath(ptsMain),
      cashPath: toPath(ptsCash),
      benchPath: ptsBench ? toPath(ptsBench) : null,
      relIdx,
      relAfterEnd,
      yTicks,
    };
  }, [strat, bench, data.cash_baseline_curve, rangeKey, releaseDate]);

  // Compute filtered trades list
  const visibleTrades = useMemo(() => {
    const rev = [...strat.trades].reverse();
    if (selectedCampaignId === 'all') return rev;
    const camp = strat.campaigns.find((c) => String(c.id) === selectedCampaignId);
    if (!camp) return rev;
    return rev.filter((t) => t.entry_date >= camp.start_date && t.entry_date <= camp.end_date);
  }, [strat, selectedCampaignId]);

  // Determine currently active K-line marker
  const activeMarker: KlineTradeMarker | null = useMemo(() => {
    // 1. Check user-selected key across held, queued buys, and historical trades
    if (selectedKlineKey) {
      const h = strat.held_stocks.find((x) => x.kline_key === selectedKlineKey);
      if (h) {
        return {
          symbol: h.symbol, name: h.name, statusLabel: '持仓中',
          entryDate: h.entry_date, entryPx: h.entry_px, pubDate: h.pub_date,
          holdDays: h.hold_days, netRetPct: h.unrealized_ret_pct,
        };
      }
      const q = strat.action.queued_buys.find((x) => `${x.symbol}|${data.meta.latest_trade_date}|CAND` === selectedKlineKey);
      if (q) {
        return {
          symbol: q.symbol, name: q.name, statusLabel: '明日计划买入',
          entryDate: data.meta.latest_trade_date, entryPx: q.close, signalDate: q.signal_date,
        };
      }
      const tr = strat.trades.find((x) => x.kline_key === selectedKlineKey);
      if (tr) {
        return {
          symbol: tr.symbol, name: tr.name, statusLabel: '已平仓',
          signalDate: tr.signal_date, pubDate: tr.pub_date,
          entryDate: tr.entry_date, entryPx: tr.entry_px,
          exitDate: tr.exit_date, exitPx: tr.exit_px,
          holdDays: tr.hold_days, netRetPct: tr.net_ret_pct, reason: tr.reason,
        };
      }
    }
    // 2. Default: first held stock if live wave, else latest queued buy, else latest closed trade
    if (viewMode === 'live' && strat.held_stocks.length > 0) {
      const h = strat.held_stocks[0];
      return {
        symbol: h.symbol, name: h.name, statusLabel: '持仓中',
        entryDate: h.entry_date, entryPx: h.entry_px, pubDate: h.pub_date,
        holdDays: h.hold_days, netRetPct: h.unrealized_ret_pct,
      };
    }
    if (strat.action.queued_buys.length > 0) {
      const q = strat.action.queued_buys[0];
      return {
        symbol: q.symbol, name: q.name, statusLabel: '明日计划买入',
        entryDate: data.meta.latest_trade_date, entryPx: q.close, signalDate: q.signal_date,
      };
    }
    if (visibleTrades.length > 0) {
      const tr = visibleTrades[0];
      return {
        symbol: tr.symbol, name: tr.name, statusLabel: '已平仓',
        signalDate: tr.signal_date, pubDate: tr.pub_date,
        entryDate: tr.entry_date, entryPx: tr.entry_px,
        exitDate: tr.exit_date, exitPx: tr.exit_px,
        holdDays: tr.hold_days, netRetPct: tr.net_ret_pct, reason: tr.reason,
      };
    }
    return null;
  }, [selectedKlineKey, strat, viewMode, visibleTrades, data.meta.latest_trade_date]);

  const activeKlineKey = useMemo(() => {
    if (!activeMarker) return '';
    if (activeMarker.statusLabel === '持仓中') return `${activeMarker.symbol}|${activeMarker.entryDate}|LIVE`;
    if (activeMarker.statusLabel === '明日计划买入') return `${activeMarker.symbol}|${data.meta.latest_trade_date}|CAND`;
    return `${activeMarker.symbol}|${activeMarker.entryDate}|${activeMarker.exitDate}`;
  }, [activeMarker, data.meta.latest_trade_date]);

  // Position sizing helper
  const capital = Math.max(0, Number(capitalInput) || 0);
  const orderPlanLines = useMemo(() => {
    if (strat.action.queued_buys.length > 0) {
      const slot = capital / 10;
      return strat.action.queued_buys.map((q) => {
        const shares = Math.floor(slot / (q.close * 100)) * 100;
        return `${q.name}(${q.symbol.slice(3)}) 买入 ${shares} 股 @≈¥${q.close.toFixed(2)} (目标 ¥${Math.round(slot).toLocaleString()})`;
      });
    }
    if (strat.held_stocks.length > 0) {
      const slot = capital / 10;
      return strat.held_stocks.map((h) => {
        const shares = Math.floor(slot / (h.current_px * 100)) * 100;
        return `${h.name}(${h.symbol.slice(3)}) ${h.queued_sell_reason ? '明日卖出' : '继续持有'} ${shares} 股 (现价 ¥${h.current_px.toFixed(2)})`;
      });
    }
    return Object.entries(strat.target_weights).map(([sym, w]) => {
      return `${ETF_LABELS[sym] || sym} 目标仓位 ${(w * 100).toFixed(0)}% (约 ¥${Math.round(capital * w).toLocaleString()})`;
    });
  }, [strat, capital]);

  const handleCopy = () => {
    const header = `【${strat.title} · ${data.meta.latest_trade_date}】${strat.action.label}\n总资金 ¥${capital.toLocaleString()}\n`;
    navigator.clipboard?.writeText(header + orderPlanLines.join('\n')).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  };

  return (
    <div className="m3-board">
      {/* 1. Today's Action Banner & Breadth Thermometer */}
      <section className={`card m3-hero m3-hero-${strat.action.code.toLowerCase()}`}>
        <div className="m3-hero-top">
          <div>
            <div className="eyebrow">纯沪深主板 · 零紧止损冰点狙击 · 发布日 {releaseDate}</div>
            <h2 className="m3-action-heading">{strat.action.label}</h2>
            <p className="m3-action-detail">{strat.action.detail}</p>
          </div>
          <div className="m3-breadth-box">
            <div className="m3-breadth-label">全主板站上 MA20 宽度</div>
            <div className={`m3-breadth-val tabular ${latestBreadthPct <= 12 ? 'panic' : latestBreadthPct >= 60 ? 'warm' : ''}`}>
              {latestBreadthPct.toFixed(1)}%
            </div>
            <div className="m3-breadth-sub tabular">
              当日等权 {fmtPct(data.breadth.latest_ew_ret_1d_pct)} · 活跃 {data.meta.active_stock_count} 股
            </div>
          </div>
        </div>

        {/* Breadth thermometer bar */}
        <div className="m3-thermo-wrap">
          <div className="m3-thermo-track">
            <div className="m3-thermo-zone buy" style={{ width: '12%' }} />
            <div className="m3-thermo-zone neutral" style={{ left: '12%', width: '48%' }} />
            <div className="m3-thermo-zone harvest" style={{ left: '60%', width: '40%' }} />
            <div className="m3-thermo-pin" style={{ left: `${Math.max(1, Math.min(99, latestBreadthPct))}%` }} />
          </div>
          <div className="m3-thermo-ticks tabular">
            <span>0%</span>
            <span className="t-buy">12% 冰点买入线</span>
            <span className="t-harv">60% 修复收割线</span>
            <span>100%</span>
          </div>
        </div>
      </section>

      {/* 2. 3-Strategy Selector Cards */}
      <section className="m3-strat-grid">
        {data.selected_strategies.map((sid) => {
          const s = data.strategies[sid];
          const active = sid === stratId;
          return (
            <button
              key={sid}
              type="button"
              className={`card m3-strat-card ${active ? 'active' : ''}`}
              onClick={() => {
                setStratId(sid);
                setSelectedKlineKey('');
              }}
            >
              <div className="m3-strat-head">
                <span className="m3-strat-badge">{s.badge}</span>
                <span className="tabular m3-strat-nav">净值 {s.latest_nav.toFixed(4)}</span>
              </div>
              <div className="m3-strat-title">{s.title}</div>
              <div className="m3-strat-kpis tabular">
                <div>
                  <span>全期年化</span>
                  <strong className="up">{s.metrics.full.cagr_pct.toFixed(2)}%</strong>
                </div>
                <div>
                  <span>最大回撤</span>
                  <strong>{s.metrics.full.mdd_pct.toFixed(2)}%</strong>
                </div>
                <div>
                  <span>夏普 / 卡玛</span>
                  <strong>{s.metrics.full.sharpe.toFixed(2)} / {s.metrics.full.calmar.toFixed(2)}</strong>
                </div>
                <div>
                  <span>战役胜率</span>
                  <strong>{s.metrics.campaigns_full.campaign_wr_pct.toFixed(1)}%</strong>
                </div>
              </div>
              <div className="m3-strat-foot tabular">
                单股 WR {s.metrics.trades_full.win_rate_pct.toFixed(1)}% · PF {s.metrics.trades_full.profit_factor.toFixed(2)} · 2x滑点 {s.metrics.full.slip_2x_cagr_pct.toFixed(2)}%
              </div>
            </button>
          );
        })}
      </section>

      {/* 3. Equity Curve (with 2026-12-20 release marker) */}
      <section className="card">
        <div className="card-head-row">
          <div>
            <h3>{strat.title} · 连续净值曲线</h3>
            <div className="card-desc">
              2018-01-02 至 {data.meta.latest_trade_date}（含虚线标注「发布日 {releaseDate}」，之后为真实云端前向）
            </div>
          </div>
          <div className="segmented compact">
            {(['all', '3y', '1y'] as const).map((rk) => (
              <button key={rk} type="button" className={rangeKey === rk ? 'active' : ''} onClick={() => setRangeKey(rk)}>
                {rk === 'all' ? '全期(9年)' : rk === '3y' ? '近3年' : '近1年'}
              </button>
            ))}
          </div>
        </div>

        {chartData && (
          <div className="m3-chart-wrap">
            <svg viewBox={`0 0 ${chartData.w} ${chartData.h}`} className="m3-line-svg" role="img" aria-label="M3 净值曲线">
              {chartData.yTicks.map((val, idx) => {
                const y = chartData.yAt(val);
                return (
                  <g key={idx}>
                    <line x1={chartData.padL} x2={chartData.w - chartData.padR} y1={y} y2={y} stroke="#e5e7eb" strokeDasharray="3,3" />
                    <text x={chartData.padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="#6b7280" className="tabular">
                      {val.toFixed(2)}
                    </text>
                  </g>
                );
              })}

              {/* Release day vertical dashed marker */}
              {chartData.relIdx >= 0 && (() => {
                const rx = chartData.xAt(chartData.relIdx);
                return (
                  <g>
                    {!chartData.relAfterEnd && (
                      <rect x={rx} y={chartData.padT} width={Math.max(0, chartData.w - chartData.padR - rx)} height={chartData.ph} fill="rgba(245,158,11,0.08)" />
                    )}
                    <line x1={rx} x2={rx} y1={chartData.padT} y2={chartData.padT + chartData.ph} stroke="#d97706" strokeWidth="1.4" strokeDasharray="4,3" />
                    <text x={chartData.relAfterEnd ? rx - 2 : Math.min(rx, chartData.w - chartData.padR - 4)} y={chartData.padT - 6} textAnchor={rx > chartData.w - 130 ? 'end' : 'start'} fontSize="10" fontWeight="700" fill="#b45309">
                      发布日 {releaseDate}
                    </text>
                  </g>
                );
              })()}

              {chartData.benchPath && (
                <path d={chartData.benchPath} fill="none" stroke="#94a3b8" strokeWidth="1.4" strokeDasharray="4,3" />
              )}
              <path d={chartData.cashPath} fill="none" stroke="#0d9488" strokeWidth="1.4" opacity="0.7" />
              <path d={chartData.mainPath} fill="none" stroke="#b45309" strokeWidth="2.2" />

              {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                const idx = Math.round(t * (chartData.ptsMain.length - 1));
                return (
                  <text key={t} x={chartData.xAt(idx)} y={chartData.h - 8} textAnchor="middle" fontSize="10" fill="#6b7280" className="tabular">
                    {chartData.ptsMain[idx][0].slice(0, 7)}
                  </text>
                );
              })}
            </svg>
            <div className="m3-kline-legend">
              <span><i style={{ background: '#b45309' }} /> {strat.title}</span>
              <span><i style={{ background: '#0d9488' }} /> M3 原版（0% 现金）</span>
              {bench && <span><i style={{ background: '#94a3b8' }} /> 纯防守底仓基准</span>}
              <span><i style={{ background: '#d97706' }} /> 发布日实盘前向起点</span>
            </div>
          </div>
        )}

        {/* Yearly returns strip */}
        <div className="m3-yearly-strip tabular">
          {Object.entries(strat.yearly_ret_pct).map(([yr, ret]) => (
            <div key={yr} className={`m3-yr-pill ${ret >= 0 ? 'pos' : 'neg'}`}>
              <span>{yr}</span>
              <strong>{fmtPct(ret, 1)}</strong>
            </div>
          ))}
        </div>
      </section>

      {/* 4. Position Calculator & Copy Order List */}
      <section className="card">
        <div className="card-head-row">
          <div>
            <h3>实盘跟单仓位计算（{strat.action.queued_buys.length > 0 ? '明日买入清单' : strat.held_stocks.length > 0 ? '当前持仓' : '空窗期防守底仓'}）</h3>
            <div className="card-desc">输入总资金，个股按整手（100股）给出下单参考；空窗期按防守 ETF 目标比例分配，支持一键复制清单</div>
          </div>
          <div className="m3-calc-controls">
            <label className="m3-cap-label">
              资金（元）
              <input
                type="number"
                min="10000"
                step="10000"
                value={capitalInput}
                onChange={(e) => setCapitalInput(e.target.value)}
                className="m3-cap-input tabular"
              />
            </label>
            <button type="button" className="btn-secondary" onClick={handleCopy}>
              {copied ? '已复制' : '复制清单'}
            </button>
          </div>
        </div>
        <div className="m3-order-list tabular">
          {orderPlanLines.map((line, i) => (
            <div key={i} className="m3-order-row">{line}</div>
          ))}
        </div>
      </section>

      {/* 5. Interactive Stock K-Line & Trade Explorer */}
      <section className="card">
        <div className="card-head-row">
          <div>
            <h3>个股 K 线图与买卖点回放</h3>
            <div className="card-desc">点击下方任意持仓或历史交易行，查看对应个股 K 线、MA20、成交量与 B/S 精确买卖点</div>
          </div>
          <div className="m3-explorer-controls">
            <div className="segmented compact">
              <button
                type="button"
                className={viewMode === 'live' ? 'active' : ''}
                onClick={() => { setViewMode('live'); setSelectedKlineKey(''); }}
              >
                当前持仓 ({strat.held_stocks.length})
              </button>
              <button
                type="button"
                className={viewMode === 'history' ? 'active' : ''}
                onClick={() => { setViewMode('history'); setSelectedKlineKey(''); }}
              >
                历史战役 ({strat.campaigns.length}波 / {strat.trades.length}笔)
              </button>
            </div>
            {viewMode === 'history' && (
              <select
                value={selectedCampaignId}
                onChange={(e) => { setSelectedCampaignId(e.target.value); setSelectedKlineKey(''); }}
                className="planner-select compact"
                aria-label="选择历史战役"
              >
                <option value="all">全部战役（最近倒序）</option>
                {[...strat.campaigns].reverse().map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    #{c.id} {c.start_date} → {c.end_date} ({fmtPct(c.campaign_ret_pct, 1)})
                  </option>
                ))}
              </select>
            )}
          </div>
        </div>

        {/* Rendered Candlestick K-line Chart */}
        {activeMarker && (
          <StockKlineChart
            bars={klines?.[activeKlineKey] || []}
            marker={activeMarker}
          />
        )}

        {/* Clickable Trades Table */}
        <div className="table-scroll-hint">← 左右滑动查看完整表格 →</div>
        <div className="table-wrap">
          {viewMode === 'live' ? (
            strat.held_stocks.length === 0 ? (
              <div className="m3-empty-kline">当前无持仓个股，策略正处于空窗期持有防守 ETF 底仓。切换「历史战役」可回看全部 {strat.trades.length} 笔历史个股 K 线买卖点。</div>
            ) : (
              <table className="data-table m3-trade-table">
                <thead>
                  <tr>
                    <th>股票</th>
                    <th>买入日期</th>
                    <th>买入价</th>
                    <th>现价</th>
                    <th>持仓天数</th>
                    <th>浮盈亏</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody className="tabular">
                  {strat.held_stocks.map((h) => (
                    <tr
                      key={h.kline_key}
                      className={activeKlineKey === h.kline_key ? 'm3-row-selected' : ''}
                      onClick={() => setSelectedKlineKey(h.kline_key)}
                    >
                      <td><strong>{h.name}</strong> <span className="muted">{h.symbol.slice(3)}</span></td>
                      <td>{h.entry_date}</td>
                      <td>¥{h.entry_px.toFixed(2)}</td>
                      <td>¥{h.current_px.toFixed(2)}</td>
                      <td>{h.hold_days} 天</td>
                      <td className={h.unrealized_ret_pct >= 0 ? 'up' : 'down'}>{fmtPct(h.unrealized_ret_pct)}</td>
                      <td>{h.queued_sell_reason ? `明日卖出(${REASON_SHORT[h.queued_sell_reason] || h.queued_sell_reason})` : '持有待修复'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )
          ) : (
            <table className="data-table m3-trade-table">
              <thead>
                <tr>
                  <th>股票</th>
                  <th>买入日</th>
                  <th>卖出日</th>
                  <th>买价 / 卖价</th>
                  <th>持仓</th>
                  <th>净收益</th>
                  <th>退出原因</th>
                </tr>
              </thead>
              <tbody className="tabular">
                {visibleTrades.slice(0, 60).map((t) => (
                  <tr
                    key={t.kline_key}
                    className={activeKlineKey === t.kline_key ? 'm3-row-selected' : ''}
                    onClick={() => setSelectedKlineKey(t.kline_key)}
                  >
                    <td><strong>{t.name}</strong> <span className="muted">{t.symbol.slice(3)}</span></td>
                    <td>{t.entry_date}</td>
                    <td>{t.exit_date}</td>
                    <td>¥{t.entry_px.toFixed(2)} → ¥{t.exit_px.toFixed(2)}</td>
                    <td>{t.hold_days}天</td>
                    <td className={t.net_ret_pct >= 0 ? 'up' : 'down'}><strong>{fmtPct(t.net_ret_pct)}</strong></td>
                    <td>{REASON_SHORT[t.reason] || t.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </div>
  );
}
