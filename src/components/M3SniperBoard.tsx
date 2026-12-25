import { useEffect, useMemo, useState } from 'react';
import type { M3KlineMap, M3SnapshotData, M3StrategyView } from '../m3Types';
import { StockKlineChart, type KlineTradeMarker } from './StockKlineChart';
import {
  calcIntervalReturn,
  computeDailyChanges,
  resolvePeriodReturns,
  sliceCurveByRange,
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
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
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
    setHoverIdx(null);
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
    setHoverIdx(null);
    setViewMode(data.strategies[nextGrp.default_strategy_id]?.held_stocks.length > 0 ? 'live' : 'history');
  };

  // Full-history day-over-day returns so hovering bar 0 of a sliced range still displays true daily %
  const fullDailyMap = useMemo(() => {
    const map = new Map<string, number | null>();
    const main = strat.curve || [];
    const chgs = computeDailyChanges(main.map((p) => p[1]));
    for (let i = 0; i < main.length; i++) {
      map.set(main[i][0], chgs[i]);
    }
    return map;
  }, [strat.curve]);

  // Compute filtered interval-return (%) curves starting at 0.00%
  const chartData = useMemo(() => {
    const mainObjs = (strat.curve || []).map(([d, v]) => ({ d, v }));
    if (mainObjs.length < 2) return null;
    const slicedMain = sliceCurveByRange(mainObjs, rangeKey);
    if (slicedMain.length < 2) return null;

    const baseNav = slicedMain[0].v;
    const cashMap = new Map(cashCurveSource.map((p) => [p[0], p[1]]));
    const benchMap = new Map((bench?.curve || []).map((p) => [p[0], p[1]]));
    const cashBase = cashMap.get(slicedMain[0].d) || baseNav;
    const benchBase = benchMap.get(slicedMain[0].d) || baseNav;

    const ptsMain = slicedMain.map((pt) => [pt.d, calcIntervalReturn(pt.v, baseNav)] as [string, number]);
    let lastCash = cashBase;
    const ptsCash = slicedMain.map((pt) => {
      const hit = cashMap.get(pt.d);
      if (hit !== undefined && hit > 0) lastCash = hit;
      return [pt.d, calcIntervalReturn(lastCash, cashBase)] as [string, number];
    });
    let lastBench = benchBase;
    const ptsBench = bench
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
      for (const [, v] of arr) {
        if (v < minY) minY = v;
        if (v > maxY) maxY = v;
      }
    }
    const span = Math.max(maxY - minY, 0.02);
    minY -= span * 0.08;
    maxY += span * 0.1;
    const yTickDigits = maxY - minY >= 1 ? 0 : maxY - minY >= 0.15 ? 1 : 2;

    const w = 860;
    const h = 255;
    const padL = 62;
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
      w,
      h,
      padL,
      padR,
      padT,
      padB,
      ph,
      pw,
      xAt,
      yAt,
      minY,
      maxY,
      yTickDigits,
      ptsMain,
      ptsCash,
      ptsBench,
      mainPath: toPath(ptsMain),
      cashPath: toPath(ptsCash),
      benchPath: ptsBench ? toPath(ptsBench) : null,
      relIdx,
      relAfterEnd,
      yTicks,
    };
  }, [strat, bench, cashCurveSource, rangeKey, releaseDate]);

  const activeHover =
    chartData && hoverIdx !== null && chartData.ptsMain[hoverIdx]
      ? {
          d: chartData.ptsMain[hoverIdx][0],
          mainRet: chartData.ptsMain[hoverIdx][1],
          cashRet: chartData.ptsCash[hoverIdx][1],
          benchRet: chartData.ptsBench ? chartData.ptsBench[hoverIdx][1] : null,
          dailyRet: fullDailyMap.get(chartData.ptsMain[hoverIdx][0]) ?? null,
        }
      : null;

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
                setHoverIdx(null);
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
              {chartData ? `${chartData.ptsMain[0][0]} 至 ${chartData.ptsMain[chartData.ptsMain.length - 1][0]}` : `2018-01-02 至 ${data.meta.latest_trade_date}`}
              {' '}· 起点归零（0.00%）· 含虚线标注「发布日 {releaseDate}」，之后为真实云端前向
            </div>
          </div>
          <div className="segmented compact">
            {RANGE_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                className={rangeKey === opt.id ? 'active' : ''}
                onClick={() => {
                  setRangeKey(opt.id);
                  setHoverIdx(null);
                }}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        {chartData && (
          <div className="m3-chart-wrap">
            <div
              className="svg-wrap"
              onPointerMove={(e) => {
                const rect = e.currentTarget.getBoundingClientRect();
                const relX = ((e.clientX - rect.left) / rect.width) * chartData.w;
                const t = Math.max(0, Math.min(1, (relX - chartData.padL) / chartData.pw));
                setHoverIdx(Math.round(t * Math.max(0, chartData.ptsMain.length - 1)));
              }}
              onPointerLeave={() => setHoverIdx(null)}
            >
              <svg viewBox={`0 0 ${chartData.w} ${chartData.h}`} className="m3-line-svg" role="img" aria-label="M3 区间收益率曲线">
                {chartData.yTicks.map((val, idx) => {
                  const y = chartData.yAt(val);
                  return (
                    <g key={idx}>
                      <line x1={chartData.padL} x2={chartData.w - chartData.padR} y1={y} y2={y} stroke="#ECE7DB" strokeDasharray="3,3" />
                      <text x={chartData.padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="#86847C" className="tabular">
                        {fmtRatioPct(val, chartData.yTickDigits, true)}
                      </text>
                    </g>
                  );
                })}

                {/* 0% dashed baseline */}
                {chartData.minY <= 0 && chartData.maxY >= 0 && (
                  <line
                    x1={chartData.padL}
                    x2={chartData.w - chartData.padR}
                    y1={chartData.yAt(0)}
                    y2={chartData.yAt(0)}
                    stroke="#B5AE9E"
                    strokeDasharray="4,3"
                    strokeWidth="1.15"
                  />
                )}

                {/* Release day vertical dashed marker */}
                {chartData.relIdx >= 0 &&
                  (() => {
                    const rx = chartData.xAt(chartData.relIdx);
                    return (
                      <g>
                        {!chartData.relAfterEnd && (
                          <rect
                            x={rx}
                            y={chartData.padT}
                            width={Math.max(0, chartData.w - chartData.padR - rx)}
                            height={chartData.ph}
                            fill="rgba(201, 100, 66, 0.065)"
                          />
                        )}
                        <line
                          x1={rx}
                          x2={rx}
                          y1={chartData.padT}
                          y2={chartData.padT + chartData.ph}
                          stroke="#A85B26"
                          strokeWidth="1.4"
                          strokeDasharray="4,3"
                        />
                        <text
                          x={chartData.relAfterEnd ? rx - 2 : Math.min(rx, chartData.w - chartData.padR - 4)}
                          y={chartData.padT - 6}
                          textAnchor={rx > chartData.w - 130 ? 'end' : 'start'}
                          fontSize="10"
                          fontWeight="700"
                          fill="#A85B26"
                        >
                          发布日 {releaseDate}
                        </text>
                      </g>
                    );
                  })()}

                {chartData.benchPath && (
                  <path d={chartData.benchPath} fill="none" stroke="#9C9588" strokeWidth="1.4" strokeDasharray="4,3" />
                )}
                <path d={chartData.cashPath} fill="none" stroke="#2D6A4F" strokeWidth="1.45" opacity="0.78" />
                <path d={chartData.mainPath} fill="none" stroke="#C96442" strokeWidth="2.25" />

                {hoverIdx !== null && chartData.ptsMain[hoverIdx] && (
                  <line
                    x1={chartData.xAt(hoverIdx)}
                    x2={chartData.xAt(hoverIdx)}
                    y1={chartData.padT}
                    y2={chartData.padT + chartData.ph}
                    stroke="#3D3929"
                    strokeWidth="1"
                    strokeOpacity="0.35"
                  />
                )}

                {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                  const idx = Math.round(t * (chartData.ptsMain.length - 1));
                  return (
                    <text
                      key={t}
                      x={chartData.xAt(idx)}
                      y={chartData.h - 8}
                      textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'}
                      fontSize="10"
                      fill="#86847C"
                      className="tabular"
                    >
                      {rangeKey === '1m' || rangeKey === '3m'
                        ? chartData.ptsMain[idx][0].slice(5)
                        : chartData.ptsMain[idx][0].slice(0, 7)}
                    </text>
                  );
                })}
              </svg>

              {activeHover && (
                <div className="chart-tooltip tabular">
                  <div style={{ fontWeight: 700, marginBottom: 4 }}>
                    {activeHover.d}
                    <span
                      style={{
                        fontWeight: 500,
                        fontSize: 10.5,
                        color: activeHover.d > releaseDate ? '#E8AE82' : '#B5AE9E',
                        marginLeft: 6,
                      }}
                    >
                      {activeHover.d > releaseDate ? '发布后前向' : '历史回测'}
                    </span>
                  </div>
                  <div className="chart-tooltip-row">
                    <span style={{ color: '#cbd5e1' }}>
                      <span style={{ display: 'inline-block', width: 7, height: 7, borderRadius: '50%', background: '#b45309', marginRight: 5 }} />
                      {strat.title}
                    </span>
                    <strong style={{ color: activeHover.mainRet > 0 ? '#fca5a5' : activeHover.mainRet < 0 ? '#6ee7b7' : '#fff' }}>
                      {fmtRatioPct(activeHover.mainRet, 2, true)}
                    </strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span style={{ color: '#94a3b8' }}>当日涨跌</span>
                    <strong
                      style={{
                        color:
                          (activeHover.dailyRet ?? 0) > 0
                            ? '#fca5a5'
                            : (activeHover.dailyRet ?? 0) < 0
                              ? '#6ee7b7'
                              : '#fff',
                      }}
                    >
                      {fmtRatioPct(activeHover.dailyRet, 2, true)}
                    </strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span style={{ color: '#cbd5e1' }}>
                      <span style={{ display: 'inline-block', width: 7, height: 7, borderRadius: '50%', background: '#0d9488', marginRight: 5 }} />
                      现金基线
                    </span>
                    <strong>{fmtRatioPct(activeHover.cashRet, 2, true)}</strong>
                  </div>
                  {activeHover.benchRet !== null && (
                    <div className="chart-tooltip-row">
                      <span style={{ color: '#cbd5e1' }}>
                        <span style={{ display: 'inline-block', width: 7, height: 7, borderRadius: '50%', background: '#94a3b8', marginRight: 5 }} />
                        防守基准
                      </span>
                      <strong>{fmtRatioPct(activeHover.benchRet, 2, true)}</strong>
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="m3-kline-legend">
              <span><i style={{ background: '#C96442' }} /> {strat.title}</span>
              <span><i style={{ background: '#2D6A4F' }} /> {cashBaselineLabel}</span>
              {bench && <span><i style={{ background: '#9C9588' }} /> 纯防守底仓基准</span>}
              <span><i style={{ background: '#A85B26' }} /> 发布日实盘前向起点</span>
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
