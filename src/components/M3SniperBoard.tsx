import { useEffect, useMemo, useState } from 'react';
import type { M3KlineMap, M3SnapshotData, M3StrategyView } from '../m3Types';
import { StockKlineChart, type KlineTradeMarker } from './StockKlineChart';
import { InteractiveEquityChart } from './InteractiveEquityChart';
import {
  resolvePeriodReturns,
  type CurveRangeKey,
} from '../curveUtils';
import { fmtPct as fmtRatioPct, retTone } from '../format';

interface Props {
  data: M3SnapshotData;
  klines: M3KlineMap | null;
  initialStrategyId?: string;
}

const ETF_LABELS: Record<string, string> = {
  USHJ511010: '国债ETF(511010)',
  USHJ511220: '城投债ETF(511220)',
  USHJ518880: '黄金ETF(518880)',
  USHJ513100: '纳指ETF(513100)',
};

const REASON_SHORT: Record<string, string> = {
  BREADTH_NORM: '宽度修复',
  THESIS_INVALID: '基本面证伪',
  CATASTROPHIC_STOP: '极端熔断',
  MAX_HOLD: '35日到期',
  DELIST: '退市清算',
};

const AUCTION_FLAG_ZH: Record<string, string> = {
  limit_up_blocked: '一字涨停风险',
  limit_down_risk: '跌停风险',
  large_gap_up: '大幅高开',
  large_gap_down: '大幅低开',
  zero_auction_vol: '竞价无量',
};

const RANGE_OPTIONS: Array<{ id: Extract<CurveRangeKey, '1m' | '3m' | '1y' | '3y' | 'all'>; label: string }> = [
  { id: '1m', label: '近1月' },
  { id: '3m', label: '近3月' },
  { id: '1y', label: '近1年' },
  { id: '3y', label: '近3年' },
  { id: 'all', label: '成立以来' },
];

function fmtPct(v: number, digits = 2): string {
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%`;
}

function getM3PeriodReturns(s: M3StrategyView) {
  const mapped = (s.curve || []).map(([d, nav]) => ({ d, nav }));
  const resolved = resolvePeriodReturns(s.period_returns, mapped);
  return {
    ...resolved,
    d1:
      resolved.d1 !== null
        ? resolved.d1
        : typeof s.latest_daily_return === 'number' && Number.isFinite(s.latest_daily_return)
          ? s.latest_daily_return
          : null,
  };
}

export function M3SniperBoard({ data, klines, initialStrategyId }: Props) {
  const groups = useMemo(() => {
    if (data.strategy_groups && data.strategy_groups.length > 0) return data.strategy_groups;
    return [
      {
        id: 'standard' as const,
        label: '标准版 · 10只（3套）',
        short_label: '标准 10只',
        default_strategy_id: data.selected_strategies[1] || data.selected_strategies[0],
        default_capital: 200000,
        max_slots: 10,
        strategy_ids: data.selected_strategies,
      },
    ];
  }, [data.strategy_groups, data.selected_strategies]);

  const matchedInitial = useMemo(() => {
    if (initialStrategyId && data.strategies[initialStrategyId]) {
      const g = groups.find((grp) => grp.strategy_ids.includes(initialStrategyId)) || groups[0];
      return { group: g, stratId: initialStrategyId };
    }
    const g = groups[0];
    return { group: g, stratId: g.default_strategy_id || data.selected_strategies[0] };
  }, [initialStrategyId, data.strategies, data.selected_strategies, groups]);

  const [groupId, setGroupId] = useState<string>(matchedInitial.group.id);
  const [stratId, setStratId] = useState<string>(matchedInitial.stratId);
  const [rangeKey, setRangeKey] = useState<(typeof RANGE_OPTIONS)[number]['id']>('all');
  const [capitalInput, setCapitalInput] = useState<string>(String(matchedInitial.group.default_capital));
  const [copied, setCopied] = useState(false);
  const [viewMode, setViewMode] = useState<'live' | 'history'>(() =>
    data.strategies[matchedInitial.stratId]?.held_stocks.length > 0 ? 'live' : 'history',
  );
  const [selectedCampaignId, setSelectedCampaignId] = useState<string>('all');
  const [selectedKlineKey, setSelectedKlineKey] = useState<string>('');

  useEffect(() => {
    if (!initialStrategyId || !data.strategies[initialStrategyId]) return;
    const g = groups.find((grp) => grp.strategy_ids.includes(initialStrategyId));
    if (g) {
      setGroupId(g.id);
      setCapitalInput(String(g.default_capital));
    }
    setStratId(initialStrategyId);
    setSelectedKlineKey('');
    setSelectedCampaignId('all');
    setViewMode(data.strategies[initialStrategyId].held_stocks.length > 0 ? 'live' : 'history');
  }, [initialStrategyId, data.strategies, groups]);

  const activeGroup = groups.find((g) => g.id === groupId) || groups[0];
  const strat =
    data.strategies[stratId] ||
    data.strategies[activeGroup.default_strategy_id] ||
    data.strategies[data.selected_strategies[0]];
  const stratReturns = useMemo(() => getM3PeriodReturns(strat), [strat]);
  const bench = strat.benchmark_id ? data.benchmarks[strat.benchmark_id] : null;
  const latestBreadthPct = data.breadth.latest_pct_above_ma20 * 100;
  const releaseDate = strat.release_date || data.meta.release_date;
  const maxSlots = strat.max_slots || activeGroup.max_slots || 10;
  const stopPctLabel = Math.round(
    (strat.catastrophic_stop_pct ?? (strat.group === 'standard' || !strat.group ? 0.25 : 0.2)) * 100,
  );
  const reasonLabel = (r: string) => (r === 'CATASTROPHIC_STOP' ? `-${stopPctLabel}%熔断` : REASON_SHORT[r] || r);
  const cashCurveSource =
    (strat.cash_baseline_id && data.cash_baselines?.[strat.cash_baseline_id]) || data.cash_baseline_curve;
  const cashBaselineLabel =
    strat.group === 'small_5k'
      ? 'S14 5千原版（0% 现金）'
      : strat.group === 'small_10k'
        ? 'S14 1万原版（0% 现金）'
        : 'M3 原版（0% 现金）';

  const handleSelectGroup = (gid: string) => {
    const nextGrp = groups.find((g) => g.id === gid);
    if (!nextGrp) return;
    setGroupId(nextGrp.id);
    setStratId(nextGrp.default_strategy_id);
    setCapitalInput(String(nextGrp.default_capital));
    setSelectedKlineKey('');
    setSelectedCampaignId('all');
    setViewMode(data.strategies[nextGrp.default_strategy_id]?.held_stocks.length > 0 ? 'live' : 'history');
  };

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
    if (selectedKlineKey) {
      const h = strat.held_stocks.find((x) => x.kline_key === selectedKlineKey);
      if (h) {
        return {
          symbol: h.symbol,
          name: h.name,
          statusLabel: '持仓中',
          entryDate: h.entry_date,
          entryPx: h.entry_px,
          pubDate: h.pub_date,
          holdDays: h.hold_days,
          netRetPct: h.unrealized_ret_pct,
        };
      }
      const q = strat.action.queued_buys.find(
        (x) => `${x.symbol}|${data.meta.latest_trade_date}|CAND` === selectedKlineKey,
      );
      if (q) {
        return {
          symbol: q.symbol,
          name: q.name,
          statusLabel: '明日计划买入',
          entryDate: data.meta.latest_trade_date,
          entryPx: q.close,
          signalDate: q.signal_date,
        };
      }
      const tr = strat.trades.find((x) => x.kline_key === selectedKlineKey);
      if (tr) {
        return {
          symbol: tr.symbol,
          name: tr.name,
          statusLabel: '已平仓',
          signalDate: tr.signal_date,
          pubDate: tr.pub_date,
          entryDate: tr.entry_date,
          entryPx: tr.entry_px,
          exitDate: tr.exit_date,
          exitPx: tr.exit_px,
          holdDays: tr.hold_days,
          netRetPct: tr.net_ret_pct,
          reason: tr.reason,
        };
      }
    }
    if (viewMode === 'live' && strat.held_stocks.length > 0) {
      const h = strat.held_stocks[0];
      return {
        symbol: h.symbol,
        name: h.name,
        statusLabel: '持仓中',
        entryDate: h.entry_date,
        entryPx: h.entry_px,
        pubDate: h.pub_date,
        holdDays: h.hold_days,
        netRetPct: h.unrealized_ret_pct,
      };
    }
    if (strat.action.queued_buys.length > 0) {
      const q = strat.action.queued_buys[0];
      return {
        symbol: q.symbol,
        name: q.name,
        statusLabel: '明日计划买入',
        entryDate: data.meta.latest_trade_date,
        entryPx: q.close,
        signalDate: q.signal_date,
      };
    }
    if (visibleTrades.length > 0) {
      const tr = visibleTrades[0];
      return {
        symbol: tr.symbol,
        name: tr.name,
        statusLabel: '已平仓',
        signalDate: tr.signal_date,
        pubDate: tr.pub_date,
        entryDate: tr.entry_date,
        entryPx: tr.entry_px,
        exitDate: tr.exit_date,
        exitPx: tr.exit_px,
        holdDays: tr.hold_days,
        netRetPct: tr.net_ret_pct,
        reason: tr.reason,
      };
    }
    return null;
  }, [selectedKlineKey, strat, viewMode, visibleTrades, data.meta.latest_trade_date]);

  const activeKlineKey = useMemo(() => {
    if (!activeMarker) return '';
    if (activeMarker.statusLabel === '持仓中') return `${activeMarker.symbol}|${activeMarker.entryDate}|LIVE`;
    if (activeMarker.statusLabel === '明日计划买入')
      return `${activeMarker.symbol}|${data.meta.latest_trade_date}|CAND`;
    return `${activeMarker.symbol}|${activeMarker.entryDate}|${activeMarker.exitDate}`;
  }, [activeMarker, data.meta.latest_trade_date]);

  const capital = Math.max(0, Number(capitalInput) || 0);
  const orderPlanLines = useMemo(() => {
    if (strat.action.queued_buys.length > 0) {
      const slot = capital / maxSlots;
      return strat.action.queued_buys.map((q) => {
        const shares = Math.floor(slot / (q.close * 100)) * 100;
        const note =
          shares > 0
            ? `买入 ${shares} 股 @≈¥${q.close.toFixed(2)}`
            : `⚠ 预算不足1手（1手约 ¥${Math.round(q.close * 100).toLocaleString()}）`;
        return `${q.name}(${q.symbol.slice(3)}) ${note} (单槽目标 ¥${Math.round(slot).toLocaleString()})`;
      });
    }
    if (strat.held_stocks.length > 0) {
      const slot = capital / maxSlots;
      return strat.held_stocks.map((h) => {
        const shares = Math.floor(slot / (h.current_px * 100)) * 100;
        const act = h.queued_sell_reason ? '明日卖出' : '继续持有';
        return shares > 0
          ? `${h.name}(${h.symbol.slice(3)}) ${act} ${shares} 股 (现价 ¥${h.current_px.toFixed(2)})`
          : `${h.name}(${h.symbol.slice(3)}) ${act} (现价 ¥${h.current_px.toFixed(2)} · 预算不足1手)`;
      });
    }
    const entries = Object.entries(strat.target_weights);
    if (entries.length === 0) {
      return [`空仓现金保留 ¥${Math.round(capital).toLocaleString()}（无防守 ETF 底仓）`];
    }
    const spotMap = data.etf_latest_prices || {};
    let allocated = 0;
    const lines = entries.map(([sym, w]) => {
      const tgt = capital * w;
      const rawPx = spotMap[sym]?.close;
      const label = ETF_LABELS[sym] || sym;
      if (rawPx && rawPx > 0) {
        const lots = Math.floor(tgt / (rawPx * 100));
        const shares = lots * 100;
        const est = shares * rawPx;
        allocated += est;
        if (lots > 0) {
          return `${label} 买入 ${lots} 手 (${shares}股) @≈¥${rawPx.toFixed(3)} · 约 ¥${Math.round(est).toLocaleString()} (目标 ${(w * 100).toFixed(0)}%)`;
        }
        return `${label} 目标 ${(w * 100).toFixed(0)}% (¥${Math.round(tgt).toLocaleString()}) · ⚠ 1手约 ¥${Math.round(rawPx * 100).toLocaleString()}，资金不足1手`;
      }
      return `${label} 目标仓位 ${(w * 100).toFixed(0)}% (约 ¥${Math.round(tgt).toLocaleString()})`;
    });
    if (allocated > 0) {
      const remain = Math.max(0, capital - allocated);
      lines.push(`合计已配 ≈¥${Math.round(allocated).toLocaleString()} · 剩余零钱现金 ≈¥${Math.round(remain).toLocaleString()}`);
    }
    return lines;
  }, [strat, capital, maxSlots, data.etf_latest_prices]);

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
            <div className="eyebrow">
              纯沪深主板 · {maxSlots}槽冰点狙击 · {(strat.min_commission ?? 5) === 0 ? '免最低5元佣金' : '标准万2.5最低5元'} · -{stopPctLabel}%熔断 · 发布日 {releaseDate}
            </div>
            <div className="m3-hero-heading-row">
              <h2 className="m3-action-heading">{strat.action.label}</h2>
              <span className={`m3-d1-badge tabular ${retTone(stratReturns.d1)}`}>
                今日涨跌 {fmtRatioPct(stratReturns.d1, 2, true)}
              </span>
            </div>
            <p className="m3-action-detail">{strat.action.detail}</p>
            <div className="m3-hero-period-strip tabular">
              <span>近1月 <strong className={retTone(stratReturns.m1)}>{fmtRatioPct(stratReturns.m1, 2, true)}</strong></span>
              <span>近3月 <strong className={retTone(stratReturns.m3)}>{fmtRatioPct(stratReturns.m3, 2, true)}</strong></span>
              <span>近1年 <strong className={retTone(stratReturns.y1)}>{fmtRatioPct(stratReturns.y1, 2, true)}</strong></span>
              <span>成立以来 <strong className={retTone(stratReturns.all)}>{fmtRatioPct(stratReturns.all, 1, true)}</strong></span>
            </div>
          </div>
          <div className="m3-breadth-box">
            <div className="m3-breadth-label">全主板站上 MA20 宽度</div>
            <div
              className={`m3-breadth-val tabular ${latestBreadthPct <= 12 ? 'panic' : latestBreadthPct >= 60 ? 'warm' : ''}`}
            >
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

      {/* 2. Capital-Tier Segmented Selector + 3-Strategy Cards */}
      {groups.length > 1 && (
        <div className="basis-bar">
          <div className="segmented" role="group" aria-label="资金体量分组切换">
            {groups.map((g) => (
              <button
                key={g.id}
                type="button"
                className={groupId === g.id ? 'active' : ''}
                onClick={() => handleSelectGroup(g.id)}
              >
                {g.label}
              </button>
            ))}
          </div>
          <span className="card-desc tabular">
            {activeGroup.id === 'standard'
              ? '标准版 10 槽（空窗期 511010/518880/513100）'
              : `小资金 ${activeGroup.max_slots} 槽（免最低5元 · 空窗期 511220 城投债一手约 ¥${Math.round((data.etf_latest_prices?.USHJ511220?.close || 10.1) * 100)}）`}
          </span>
        </div>
      )}

      <section className="m3-strat-grid">
        {activeGroup.strategy_ids.map((sid) => {
          const s = data.strategies[sid];
          if (!s) return null;
          const active = sid === strat.id;
          const pr = getM3PeriodReturns(s);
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
                <span className={`m3-d1-badge compact tabular ${retTone(pr.d1)}`}>
                  今日 {fmtRatioPct(pr.d1, 2, true)}
                </span>
              </div>
              <div className="m3-strat-title">{s.title}</div>
              <div className="m3-card-period-strip tabular">
                <span>1月 <strong className={retTone(pr.m1)}>{fmtRatioPct(pr.m1, 1, true)}</strong></span>
                <span>3月 <strong className={retTone(pr.m3)}>{fmtRatioPct(pr.m3, 1, true)}</strong></span>
                <span>1年 <strong className={retTone(pr.y1)}>{fmtRatioPct(pr.y1, 1, true)}</strong></span>
              </div>
              <div className="m3-strat-kpis tabular">
                <div>
                  <span>全期年化</span>
                  <strong className="up">{s.metrics.full.cagr_pct.toFixed(2)}%</strong>
                </div>
                <div>
                  <span>最大回撤</span>
                  <strong className="down">{s.metrics.full.mdd_pct.toFixed(2)}%</strong>
                </div>
                <div>
                  <span>夏普 / 卡玛</span>
                  <strong>
                    {s.metrics.full.sharpe.toFixed(2)} / {s.metrics.full.calmar.toFixed(2)}
                  </strong>
                </div>
                <div>
                  <span>最新净值</span>
                  <strong>{s.latest_nav.toFixed(4)}</strong>
                </div>
              </div>
              <div className="m3-strat-foot tabular">
                战役WR {s.metrics.campaigns_full.campaign_wr_pct.toFixed(1)}% · 单股WR{' '}
                {s.metrics.trades_full.win_rate_pct.toFixed(1)}% · 2x滑点 {s.metrics.full.slip_2x_cagr_pct.toFixed(2)}%
              </div>
            </button>
          );
        })}
      </section>

      {/* 3. Equity Curve (interval % starting at 0.00% + interactive hover tooltip) */}
      <section className="card">
        <div className="card-head-row">
          <div>
            <h3>{strat.title} · 区间收益率曲线</h3>
            <div className="card-desc">
              起点归零（0.00%）· 悬停或点击曲线任意位置锁定查看当日涨跌与累计收益 · 发布日 {releaseDate}
            </div>
          </div>
          <div className="segmented compact">
            {RANGE_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                className={rangeKey === opt.id ? 'active' : ''}
                onClick={() => setRangeKey(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <InteractiveEquityChart
          title={strat.title}
          curve={strat.curve}
          cashCurve={strat.cash_baseline_id !== strat.id ? cashCurveSource : undefined}
          cashLabel={cashBaselineLabel}
          benchCurve={bench?.curve}
          benchLabel="纯防守底仓基准"
          releaseDate={releaseDate}
          rangeKey={rangeKey}
          accentColor="#C96442"
          cashColor="#2D6A4F"
          benchColor="#9C9588"
          forwardFill="rgba(201, 100, 66, 0.065)"
          ariaLabel="M3 区间收益率曲线"
          resetKey={strat.id}
        />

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
            <h3>
              实盘跟单仓位计算（
              {strat.action.queued_buys.length > 0
                ? '明日买入清单'
                : strat.held_stocks.length > 0
                  ? '当前持仓'
                  : '空窗期防守底仓'}
              ）
            </h3>
            <div className="card-desc">
              输入总资金，个股按整手（100股）给出下单参考；空窗期按防守 ETF 目标比例分配，支持一键复制清单
            </div>
          </div>
          <div className="m3-calc-controls">
            <label className="m3-cap-label">
              资金（元）
              <input
                type="number"
                min="1000"
                step={activeGroup.id === 'standard' ? '10000' : '1000'}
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
          {orderPlanLines.map((line, i) => {
            const sym =
              strat.action.queued_buys.length > 0
                ? strat.action.queued_buys[i]?.symbol
                : strat.held_stocks.length > 0
                  ? strat.held_stocks[i]?.symbol
                  : undefined;
            const gr = sym ? data.stock_guardrails?.[sym] : undefined;
            const riskNotice = gr?.notices?.find((n) => n.risk_keywords && n.risk_keywords.length > 0);
            return (
              <div key={i} className="m3-order-row" style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', justifyContent: 'space-between' }}>
                <span>{line}</span>
                {gr && (gr.auction?.auction_pct !== null && gr.auction?.auction_pct !== undefined || gr.has_risk) && (
                  <span style={{ display: 'inline-flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', fontSize: 12 }}>
                    {gr.auction?.auction_pct !== null && gr.auction?.auction_pct !== undefined && (
                      <span
                        style={{
                          padding: '1px 6px',
                          borderRadius: 5,
                          background: gr.risk_flags.length > 0 ? '#FBEAE6' : '#F4F1EA',
                          color: gr.risk_flags.length > 0 ? '#A33A29' : '#57534E',
                          border: gr.risk_flags.length > 0 ? '1px solid #ECC4BC' : '1px solid #E4DED0',
                        }}
                      >
                        竞价 {gr.auction.auction_pct >= 0 ? '+' : ''}
                        {gr.auction.auction_pct.toFixed(2)}%
                        {gr.risk_flags.length > 0 ? ` · ${AUCTION_FLAG_ZH[gr.risk_flags[0]] || gr.risk_flags[0]}` : ''}
                      </span>
                    )}
                    {riskNotice && (
                      <a
                        href={riskNotice.url || undefined}
                        target="_blank"
                        rel="noreferrer"
                        style={{
                          padding: '1px 6px',
                          borderRadius: 5,
                          background: '#FBF2E4',
                          color: '#9A642E',
                          border: '1px solid #EBD3AD',
                          textDecoration: 'none',
                        }}
                        title={riskNotice.title}
                      >
                        公告风险({riskNotice.risk_keywords[0]})
                      </a>
                    )}
                  </span>
                )}
              </div>
            );
          })}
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
                onClick={() => {
                  setViewMode('live');
                  setSelectedKlineKey('');
                }}
              >
                当前持仓 ({strat.held_stocks.length})
              </button>
              <button
                type="button"
                className={viewMode === 'history' ? 'active' : ''}
                onClick={() => {
                  setViewMode('history');
                  setSelectedKlineKey('');
                }}
              >
                历史战役 ({strat.campaigns.length}波 / {strat.trades.length}笔)
              </button>
            </div>
            {viewMode === 'history' && (
              <select
                value={selectedCampaignId}
                onChange={(e) => {
                  setSelectedCampaignId(e.target.value);
                  setSelectedKlineKey('');
                }}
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

        {/* Rendered Candlestick K-line Chart with dynamic stop label */}
        {activeMarker && (
          <StockKlineChart
            bars={klines?.[activeKlineKey] || []}
            marker={activeMarker}
            stopPctLabel={stopPctLabel}
          />
        )}

        {/* Clickable Trades Table */}
        <div className="table-scroll-hint">← 左右滑动查看完整表格 →</div>
        <div className="table-wrap">
          {viewMode === 'live' ? (
            strat.held_stocks.length === 0 ? (
              <div className="m3-empty-kline">
                当前无持仓个股，策略正处于空窗期持有防守 ETF 底仓。切换「历史战役」可回看全部 {strat.trades.length} 笔历史个股 K 线买卖点。
              </div>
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
                      <td>
                        <strong>{h.name}</strong> <span className="muted">{h.symbol.slice(3)}</span>
                      </td>
                      <td>{h.entry_date}</td>
                      <td>¥{h.entry_px.toFixed(2)}</td>
                      <td>¥{h.current_px.toFixed(2)}</td>
                      <td>{h.hold_days} 天</td>
                      <td className={h.unrealized_ret_pct >= 0 ? 'up' : 'down'}>{fmtPct(h.unrealized_ret_pct)}</td>
                      <td>
                        {h.queued_sell_reason ? `明日卖出(${reasonLabel(h.queued_sell_reason)})` : '持有待修复'}
                        {(() => {
                          const gr = data.stock_guardrails?.[h.symbol];
                          const riskNotice = gr?.notices?.find((n) => n.risk_keywords && n.risk_keywords.length > 0);
                          if (!gr?.has_risk) return null;
                          return (
                            <span style={{ display: 'inline-flex', gap: 4, marginLeft: 6, flexWrap: 'wrap', fontSize: 11 }}>
                              {gr.risk_flags.length > 0 && (
                                <span style={{ color: '#A33A29', background: '#FBEAE6', padding: '1px 5px', borderRadius: 4 }}>
                                  {AUCTION_FLAG_ZH[gr.risk_flags[0]] || gr.risk_flags[0]}
                                </span>
                              )}
                              {riskNotice && (
                                <a
                                  href={riskNotice.url || undefined}
                                  target="_blank"
                                  rel="noreferrer"
                                  onClick={(e) => e.stopPropagation()}
                                  style={{ color: '#9A642E', background: '#FBF2E4', padding: '1px 5px', borderRadius: 4, textDecoration: 'none' }}
                                  title={riskNotice.title}
                                >
                                  公告:{riskNotice.risk_keywords[0]}
                                </a>
                              )}
                            </span>
                          );
                        })()}
                      </td>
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
                    <td>
                      <strong>{t.name}</strong> <span className="muted">{t.symbol.slice(3)}</span>
                    </td>
                    <td>{t.entry_date}</td>
                    <td>{t.exit_date}</td>
                    <td>
                      ¥{t.entry_px.toFixed(2)} → ¥{t.exit_px.toFixed(2)}
                    </td>
                    <td>{t.hold_days}天</td>
                    <td className={t.net_ret_pct >= 0 ? 'up' : 'down'}>
                      <strong>{fmtPct(t.net_ret_pct)}</strong>
                    </td>
                    <td>{reasonLabel(t.reason)}</td>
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
