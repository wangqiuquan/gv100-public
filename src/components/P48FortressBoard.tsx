import { useEffect, useMemo, useState } from 'react';
import type { M3KlineMap, P48SnapshotData, P48StrategyView } from '../p48Types';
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
  data: P48SnapshotData;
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
  VAL_TARGET_22: '估值修复+22%',
  B60_WARM_18: '宽度回暖+18%',
  THESIS_INVALID: '基本面证伪',
  CATASTROPHIC_STOP: '-16%熔断',
  MAX_HOLD: '到期退出',
  BREADTH_NORM: '冰点修复止盈',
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

function getP48PeriodReturns(s: P48StrategyView) {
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

export function P48FortressBoard({ data, klines, initialStrategyId }: Props) {
  const groups = data.strategy_groups;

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
  const stratReturns = useMemo(() => getP48PeriodReturns(strat), [strat]);
  const bench = strat.benchmark_id ? data.benchmarks[strat.benchmark_id] : null;
  const macro = data.macro;
  const releaseDate = strat.release_date || data.meta.release_date;
  const maxSlots = strat.max_slots || activeGroup.max_slots;
  const cashCurveSource =
    (strat.cash_baseline_id && data.cash_baselines?.[strat.cash_baseline_id]) || [];
  const cashBaselineLabel =
    strat.group === 'small_10k' ? 'P48 1万纯现金（0% 空窗）' : 'P48 标准纯现金（0% 空窗）';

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

  const fullDailyMap = useMemo(() => {
    const map = new Map<string, number | null>();
    const main = strat.curve || [];
    const chgs = computeDailyChanges(main.map((p) => p[1]));
    for (let i = 0; i < main.length; i++) {
      map.set(main[i][0], chgs[i]);
    }
    return map;
  }, [strat.curve]);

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

  const macroChartData = useMemo(() => {
    const hist = (macro.history || []).slice(-120);
    if (hist.length < 2) return null;
    const w = 860;
    const h = 165;
    const padL = 46;
    const padR = 16;
    const padT = 16;
    const padB = 26;
    const pw = w - padL - padR;
    const ph = h - padT - padB;
    const xAt = (i: number) => padL + (i / (hist.length - 1)) * pw;
    const yAt = (v: number) => padT + ((1 - v) / 1) * ph;
    const b20Path = hist
      .map((r, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(r[1] ?? 0.5).toFixed(1)}`)
      .join(' ');
    const b60Path = hist
      .map((r, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(r[3] ?? 0.5).toFixed(1)}`)
      .join(' ');
    return { w, h, padL, padR, padT, padB, pw, ph, xAt, yAt, hist, b20Path, b60Path };
  }, [macro.history]);

  const visibleTrades = useMemo(() => {
    const rev = [...strat.trades].reverse();
    if (selectedCampaignId === 'all') return rev;
    const camp = strat.campaigns.find((c) => String(c.id) === selectedCampaignId);
    if (!camp) return rev;
    return rev.filter((t) => t.entry_date >= camp.start_date && t.entry_date <= camp.end_date);
  }, [strat, selectedCampaignId]);

  const activeMarker: KlineTradeMarker | null = useMemo(() => {
    if (selectedKlineKey) {
      const h = strat.held_stocks.find((x) => x.kline_key === selectedKlineKey);
      if (h) {
        return {
          symbol: h.symbol,
          name: h.name,
          statusLabel: h.entry_leg === 'S14_1B' ? '持仓中(S14冰点腿)' : '持仓中(P48低波腿)',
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
          statusLabel: q.entry_leg === 'S14_1B' ? '明日买入(S14)' : '明日买入(P48)',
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
          statusLabel: tr.entry_leg === 'S14_1B' ? '已平仓(S14)' : '已平仓(P48)',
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
        statusLabel: h.entry_leg === 'S14_1B' ? '持仓中(S14冰点腿)' : '持仓中(P48低波腿)',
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
        statusLabel: '明日买入',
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
        statusLabel: tr.entry_leg === 'S14_1B' ? '已平仓(S14)' : '已平仓(P48)',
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
    if (activeMarker.statusLabel.startsWith('持仓中')) return `${activeMarker.symbol}|${activeMarker.entryDate}|LIVE`;
    if (activeMarker.statusLabel.startsWith('明日买入'))
      return `${activeMarker.symbol}|${data.meta.latest_trade_date}|CAND`;
    return `${activeMarker.symbol}|${activeMarker.entryDate}|${activeMarker.exitDate}`;
  }, [activeMarker, data.meta.latest_trade_date]);

  const capital = Math.max(0, Number(capitalInput) || 0);
  const orderPlanLines = useMemo(() => {
    if (strat.action.queued_buys.length > 0) {
      const slot = capital / maxSlots;
      return strat.action.queued_buys.map((q) => {
        const shares = Math.floor(slot / (q.close * 100)) * 100;
        const tag = q.entry_leg === 'S14_1B' ? '[S14冰点]' : '[P48低波]';
        const note =
          shares > 0
            ? `买入 ${shares} 股 @≈¥${q.close.toFixed(2)}`
            : `⚠ 预算不足1手（1手约 ¥${Math.round(q.close * 100).toLocaleString()}）`;
        return `${tag} ${q.name}(${q.symbol.slice(3)}) ${note} (单槽目标 ¥${Math.round(slot).toLocaleString()})`;
      });
    }
    if (strat.held_stocks.length > 0) {
      const slot = capital / maxSlots;
      return strat.held_stocks.map((h) => {
        const shares = Math.floor(slot / (h.current_px * 100)) * 100;
        const act = h.queued_sell_reason ? '明日卖出' : '继续持有';
        const tag = h.entry_leg === 'S14_1B' ? '[S14]' : '[P48]';
        return shares > 0
          ? `${tag} ${h.name}(${h.symbol.slice(3)}) ${act} ${shares} 股 (现价 ¥${h.current_px.toFixed(2)})`
          : `${tag} ${h.name}(${h.symbol.slice(3)}) ${act} (现价 ¥${h.current_px.toFixed(2)} · 预算不足1手)`;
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
        return lots > 0
          ? `${label} 买入 ${lots} 手 (${shares}股) @≈¥${rawPx.toFixed(3)} · 约 ¥${Math.round(est).toLocaleString()} (${(w * 100).toFixed(0)}%)`
          : `${label} 目标 ${(w * 100).toFixed(0)}% · ⚠ 1手约 ¥${Math.round(rawPx * 100).toLocaleString()}，资金不足1手`;
      }
      return `${label} 目标仓位 ${(w * 100).toFixed(0)}% (约 ¥${Math.round(tgt).toLocaleString()})`;
    });
    if (allocated > 0) {
      lines.push(
        `合计已配 ≈¥${Math.round(allocated).toLocaleString()} · 剩余零钱 ≈¥${Math.round(Math.max(0, capital - allocated)).toLocaleString()}`,
      );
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

  const gateItems = [
    {
      label: '站上 MA20 宽度',
      value: `${(macro.latest_pct_above_ma20 * 100).toFixed(1)}%`,
      rule: '需 > 15%（避开冰点）',
      ok: macro.gate_b20_ok,
    },
    {
      label: '近 20 日最低宽度',
      value: `${(macro.latest_min_b20_20d * 100).toFixed(1)}%`,
      rule: '需 > 12%（避开余震）',
      ok: macro.gate_min_b20_ok,
    },
    {
      label: '站上 MA60 宽度',
      value: `${(macro.latest_pct_above_ma60 * 100).toFixed(1)}%`,
      rule: '需 ≤ 40%（中期偏冷）',
      ok: macro.gate_b60_ok,
    },
    {
      label: '等权指数 / MA120',
      value: macro.latest_ew_ratio.toFixed(3),
      rule: '需 ≥ 0.90（趋势底线）',
      ok: macro.gate_ew_trend_ok,
    },
  ];

  const years = Object.keys(strat.yearly_ret_pct || {}).sort();

  return (
    <div className="p48-board">
      {/* 1. Distinct P48 Header & Mutual-Exclusion Banner */}
      <section className={`card p48-hero p48-hero-${strat.action.code.toLowerCase()}`}>
        <div className="p48-vs-m3-strip">
          <span className="p48-identity-pill">独立新线 · P48_1 低波股息堡垒</span>
          <span className="p48-mutex-note">与线上 M3 冰点狙击 100% 错峰互斥（M3_active=0）</span>
          <span className="p48-mutex-status">{macro.vs_m3_status}</span>
        </div>

        <div className="m3-hero-top">
          <div>
            <div className="eyebrow">
              纯沪深主板 · {maxSlots}槽低波现金流股息 · {(strat.min_commission ?? 0) === 0 ? '免最低5元佣金' : '标准万2.5最低5元'} · -16%止损 / 65日到期 · 发布日 {releaseDate}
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
              <span>净值 <strong>{strat.latest_nav.toFixed(4)}</strong></span>
            </div>
          </div>

          <div className="p48-hero-summary tabular">
            <div className="p48-sum-item">
              <small>全周期年化</small>
              <strong className={strat.metrics.full.cagr_pct >= 0 ? 'up' : 'down'}>
                {fmtPct(strat.metrics.full.cagr_pct)}
              </strong>
            </div>
            <div className="p48-sum-item">
              <small>最大回撤</small>
              <strong className="down">{fmtPct(strat.metrics.full.mdd_pct)}</strong>
            </div>
            <div className="p48-sum-item">
              <small>Sharpe</small>
              <strong>{strat.metrics.full.sharpe.toFixed(2)}</strong>
            </div>
            <div className="p48-sum-item">
              <small>胜率 / 盈亏比</small>
              <strong>
                {strat.metrics.trades_full.win_rate_pct.toFixed(1)}% / {strat.metrics.trades_full.payoff_ratio.toFixed(2)}
              </strong>
            </div>
          </div>
        </div>

        {/* 4-Condition Non-Panic Macro Gate Matrix */}
        <div className="p48-gate-grid tabular">
          {gateItems.map((g) => (
            <div key={g.label} className={`p48-gate-card ${g.ok ? 'is-ok' : 'is-wait'}`}>
              <div className="p48-gate-head">
                <span className="p48-gate-dot">{g.ok ? '✓' : '○'}</span>
                <span className="p48-gate-label">{g.label}</span>
              </div>
              <div className="p48-gate-val">{g.value}</div>
              <div className="p48-gate-rule">{g.rule}</div>
            </div>
          ))}
        </div>
      </section>

      {/* 2. Tier & Strategy Selector */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3>切换资金档位与空窗期防守配置</h3>
            <div className="card-desc">
              {strat.is_relay
                ? '同账户错峰接力：冰点期切入 S14_1B（-20%/35日/宽度60%修复），非恐慌中冷切入 P48_1（-16%/65日/估值+22%），空窗守城投债+黄金'
                : '纯 P48_1 低波现金流股息堡垒（与 M3/S14 零开仓重叠），空窗期自动配置对应防守 ETF 底仓'}
            </div>
          </div>
          <div className="segmented compact">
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
        </div>

        <div className="p48-variant-grid">
          {activeGroup.strategy_ids.map((sid) => {
            const s = data.strategies[sid];
            if (!s) return null;
            const sr = getP48PeriodReturns(s);
            const active = s.id === strat.id;
            return (
              <button
                key={sid}
                type="button"
                className={`p48-variant-card ${active ? 'active' : ''}`}
                onClick={() => {
                  setStratId(sid);
                  setSelectedKlineKey('');
                  setSelectedCampaignId('all');
                  setHoverIdx(null);
                  setViewMode(s.held_stocks.length > 0 ? 'live' : 'history');
                }}
              >
                <div className="p48-variant-top">
                  <strong>{s.title}</strong>
                  <span className="p48-variant-badge">{s.badge}</span>
                </div>
                <div className="p48-variant-metrics tabular">
                  <span>年化 <strong className="up">{fmtPct(s.metrics.full.cagr_pct)}</strong></span>
                  <span>回撤 <strong className="down">{fmtPct(s.metrics.full.mdd_pct)}</strong></span>
                  <span>PF <strong>{s.metrics.trades_full.profit_factor.toFixed(2)}</strong></span>
                  <span>日 <strong className={retTone(sr.d1)}>{fmtRatioPct(sr.d1, 2, true)}</strong></span>
                </div>
                <div className="p48-variant-sub tabular">
                  笔数 {s.metrics.trades_full.round_trips}
                  {s.is_relay && s.leg_trade_counts
                    ? ` (P48:${s.leg_trade_counts.P48_1 ?? 0} / S14:${s.leg_trade_counts.S14_1B ?? 0})`
                    : ''}
                  {' · '}持仓 {s.held_stocks.length} 只
                  {' · '}2x滑点 {fmtPct(s.metrics.full.slip_2x_cagr_pct)}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* 3. Full Interactive NAV Curve & Macro Dual Breadth */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3>区间累计收益曲线与基准对照</h3>
            <div className="card-desc">
              {activeHover
                ? `${activeHover.d} ｜ 策略 ${fmtRatioPct(activeHover.mainRet, 2, true)}（当日 ${fmtRatioPct(activeHover.dailyRet, 2, true)}）｜ ${cashBaselineLabel} ${fmtRatioPct(activeHover.cashRet, 2, true)}${bench && activeHover.benchRet !== null ? ` ｜ 纯ETF基准 ${fmtRatioPct(activeHover.benchRet, 2, true)}` : ''}`
                : '悬停查看每日收益；虚线标记策略正式上线前向边界（2026-12-25）'}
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
          <div className="chart-wrap">
            <svg
              viewBox={`0 0 ${chartData.w} ${chartData.h}`}
              className="perf-svg"
              onMouseLeave={() => setHoverIdx(null)}
              onMouseMove={(e) => {
                const rect = e.currentTarget.getBoundingClientRect();
                const relX = ((e.clientX - rect.left) / rect.width) * chartData.w;
                const clamped = Math.max(chartData.padL, Math.min(chartData.w - chartData.padR, relX));
                const idx = Math.round(((clamped - chartData.padL) / chartData.pw) * (chartData.ptsMain.length - 1));
                setHoverIdx(Math.max(0, Math.min(chartData.ptsMain.length - 1, idx)));
              }}
            >
              {chartData.yTicks.map((yt) => (
                <g key={yt}>
                  <line
                    x1={chartData.padL}
                    x2={chartData.w - chartData.padR}
                    y1={chartData.yAt(yt)}
                    y2={chartData.yAt(yt)}
                    stroke="rgba(45,106,79,0.10)"
                    strokeDasharray="3,4"
                  />
                  <text
                    x={chartData.padL - 8}
                    y={chartData.yAt(yt) + 4}
                    textAnchor="end"
                    fontSize="11"
                    fill="#767063"
                  >
                    {`${(yt * 100).toFixed(chartData.yTickDigits)}%`}
                  </text>
                </g>
              ))}
              {chartData.relIdx >= 0 && (
                <g>
                  <line
                    x1={chartData.xAt(chartData.relIdx)}
                    x2={chartData.xAt(chartData.relIdx)}
                    y1={chartData.padT}
                    y2={chartData.h - chartData.padB}
                    stroke="#2D6A4F"
                    strokeDasharray="4,3"
                    strokeOpacity="0.65"
                  />
                  <text
                    x={Math.min(chartData.w - 86, chartData.xAt(chartData.relIdx) + 4)}
                    y={chartData.padT + 10}
                    fontSize="10"
                    fill="#2D6A4F"
                  >
                    上线边界 {releaseDate}
                  </text>
                </g>
              )}
              {chartData.benchPath && (
                <path d={chartData.benchPath} fill="none" stroke="#9A9385" strokeWidth="1.4" strokeDasharray="4,3" />
              )}
              <path d={chartData.cashPath} fill="none" stroke="#C96442" strokeWidth="1.4" strokeOpacity="0.72" />
              <path d={chartData.mainPath} fill="none" stroke="#2D6A4F" strokeWidth="2.3" />
              {hoverIdx !== null && chartData.ptsMain[hoverIdx] && (
                <>
                  <line
                    x1={chartData.xAt(hoverIdx)}
                    x2={chartData.xAt(hoverIdx)}
                    y1={chartData.padT}
                    y2={chartData.h - chartData.padB}
                    stroke="#2D6A4F"
                    strokeOpacity="0.35"
                  />
                  <circle
                    cx={chartData.xAt(hoverIdx)}
                    cy={chartData.yAt(chartData.ptsMain[hoverIdx][1])}
                    r="4"
                    fill="#2D6A4F"
                    stroke="#FCFBF8"
                    strokeWidth="1.5"
                  />
                </>
              )}
              <text x={chartData.padL} y={chartData.h - 8} fontSize="11" fill="#767063">
                {chartData.ptsMain[0][0]}
              </text>
              <text x={chartData.w - chartData.padR} y={chartData.h - 8} textAnchor="end" fontSize="11" fill="#767063">
                {chartData.ptsMain[chartData.ptsMain.length - 1][0]}
              </text>
            </svg>
            <div className="p48-chart-legend">
              <span><i style={{ background: '#2D6A4F' }} />{strat.title}</span>
              <span><i style={{ background: '#C96442' }} />{cashBaselineLabel}</span>
              {bench && <span><i style={{ background: '#9A9385' }} />纯ETF基准（{bench.description}）</span>}
            </div>
          </div>
        )}

        {macroChartData && (
          <div style={{ marginTop: 18 }}>
            <div className="card-desc" style={{ marginBottom: 6 }}>
              近 120 交易日宽度监控：<strong>深绿 = 站上 MA60（≤40% 中冷区）</strong>，<strong>赤陶 = 站上 MA20（&gt;15% 非冰点）</strong>
            </div>
            <svg viewBox={`0 0 ${macroChartData.w} ${macroChartData.h}`} className="perf-svg">
              <rect
                x={macroChartData.padL}
                y={macroChartData.yAt(0.4)}
                width={macroChartData.pw}
                height={macroChartData.yAt(0) - macroChartData.yAt(0.4)}
                fill="rgba(45,106,79,0.08)"
              />
              {[0, 0.12, 0.4, 0.72, 1].map((v) => (
                <g key={v}>
                  <line
                    x1={macroChartData.padL}
                    x2={macroChartData.w - macroChartData.padR}
                    y1={macroChartData.yAt(v)}
                    y2={macroChartData.yAt(v)}
                    stroke={v === 0.4 ? '#2D6A4F' : v === 0.12 ? '#B83A2D' : 'rgba(0,0,0,0.07)'}
                    strokeDasharray={v === 0.4 || v === 0.12 ? '4,3' : '2,4'}
                  />
                  <text x={macroChartData.padL - 6} y={macroChartData.yAt(v) + 4} textAnchor="end" fontSize="10" fill="#767063">
                    {Math.round(v * 100)}%
                  </text>
                </g>
              ))}
              <path d={macroChartData.b20Path} fill="none" stroke="#C96442" strokeWidth="1.4" strokeOpacity="0.82" />
              <path d={macroChartData.b60Path} fill="none" stroke="#2D6A4F" strokeWidth="2.1" />
              <text x={macroChartData.padL} y={macroChartData.h - 6} fontSize="10" fill="#767063">
                {macroChartData.hist[0][0]}
              </text>
              <text x={macroChartData.w - macroChartData.padR} y={macroChartData.h - 6} textAnchor="end" fontSize="10" fill="#767063">
                {macroChartData.hist[macroChartData.hist.length - 1][0]}
              </text>
            </svg>
          </div>
        )}
      </section>

      {/* 4. Order Sizing Helper & Yearly Returns */}
      <div className="p48-two-col">
        <section className="card">
          <div className="card-head">
            <div>
              <h3>资金下单参考（整手 100 股）</h3>
              <div className="card-desc">输入你的实际资金，生成当前信号对应的整手买卖清单</div>
            </div>
            <button type="button" className="btn-ghost" onClick={handleCopy}>
              {copied ? '已复制 ✓' : '复制清单'}
            </button>
          </div>
          <div className="p48-cap-row">
            <label htmlFor="p48-cap-input">总资金（元）</label>
            <input
              id="p48-cap-input"
              type="number"
              min={1000}
              step={1000}
              value={capitalInput}
              onChange={(e) => setCapitalInput(e.target.value)}
              className="planner-input tabular"
            />
          </div>
          <ul className="p48-plan-list tabular">
            {orderPlanLines.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        </section>

        <section className="card">
          <div className="card-head">
            <div>
              <h3>分段指标与逐年收益</h3>
              <div className="card-desc">Dev 2018–2022 ｜ Ref 2023–2026（历史参考期）｜ 全周期</div>
            </div>
          </div>
          <div className="p48-seg-grid tabular">
            <div className="regime-card">
              <small>Dev 2018–2022</small>
              <strong>{fmtPct(strat.metrics.dev.cagr_pct)}</strong>
              <p>MDD {fmtPct(strat.metrics.dev.mdd_pct)} · PF {strat.metrics.trades_dev.profit_factor.toFixed(2)}</p>
            </div>
            <div className="regime-card">
              <small>Ref 2023–2026</small>
              <strong>{fmtPct(strat.metrics.ref.cagr_pct)}</strong>
              <p>MDD {fmtPct(strat.metrics.ref.mdd_pct)} · PF {strat.metrics.trades_ref.profit_factor.toFixed(2)}</p>
            </div>
          </div>
          <div className="p48-year-strip tabular">
            {years.map((yr) => {
              const v = strat.yearly_ret_pct[yr];
              return (
                <div key={yr} className="p48-year-cell">
                  <small>{yr}</small>
                  <strong className={v >= 0 ? 'up' : 'down'}>{fmtPct(v, 1)}</strong>
                </div>
              );
            })}
          </div>
        </section>
      </div>

      {/* 5. Individual Stock K-line Chart & Trades */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3>个股 K 线图与买卖点回放</h3>
            <div className="card-desc">点击任意持仓或历史交易行，查看 K 线、MA20、成交量与 B/S 精确买卖点</div>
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

        {activeMarker && (
          <StockKlineChart
            bars={klines?.[activeKlineKey] || []}
            marker={activeMarker}
            stopPctLabel={16}
          />
        )}

        <div className="table-scroll-hint">← 左右滑动查看完整表格 →</div>
        <div className="table-wrap">
          {viewMode === 'live' ? (
            strat.held_stocks.length === 0 ? (
              <div className="m3-empty-kline">
                当前无持仓个股，策略正处于空窗期防守。切换「历史战役」可回看全部 {strat.trades.length} 笔历史个股 K 线买卖点。
              </div>
            ) : (
              <table className="data-table m3-trade-table">
                <thead>
                  <tr>
                    <th>来源腿</th>
                    <th>股票</th>
                    <th>买入日期</th>
                    <th>买价 / 现价</th>
                    <th>股息率</th>
                    <th>持仓</th>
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
                        <span className={`p48-leg-tag ${h.entry_leg === 'S14_1B' ? 's14' : 'p48'}`}>
                          {h.entry_leg === 'S14_1B' ? 'S14冰点' : 'P48低波'}
                        </span>
                      </td>
                      <td>
                        <strong>{h.name}</strong> <span className="muted">{h.symbol.slice(3)}</span>
                      </td>
                      <td>{h.entry_date}</td>
                      <td>¥{h.entry_px.toFixed(2)} → ¥{h.current_px.toFixed(2)}</td>
                      <td>{(h.entry_div * 100).toFixed(2)}%</td>
                      <td>{h.hold_days}天</td>
                      <td className={h.unrealized_ret_pct >= 0 ? 'up' : 'down'}>
                        <strong>{fmtPct(h.unrealized_ret_pct)}</strong>
                      </td>
                      <td>
                        {h.queued_sell_reason
                          ? `明日卖出(${REASON_SHORT[h.queued_sell_reason] || h.queued_sell_reason})`
                          : '持有待修复'}
                        {(() => {
                          const gr = data.stock_guardrails?.[h.symbol];
                          if (!gr?.has_risk) return null;
                          return (
                            <span style={{ marginLeft: 6, fontSize: 11, color: '#A33A29' }}>
                              {gr.risk_flags[0] ? AUCTION_FLAG_ZH[gr.risk_flags[0]] || gr.risk_flags[0] : '风险公告'}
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
                  <th>来源腿</th>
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
                {visibleTrades.slice(0, 80).map((t) => (
                  <tr
                    key={`${t.kline_key}|${t.entry_leg}`}
                    className={activeKlineKey === t.kline_key ? 'm3-row-selected' : ''}
                    onClick={() => setSelectedKlineKey(t.kline_key)}
                  >
                    <td>
                      <span className={`p48-leg-tag ${t.entry_leg === 'S14_1B' ? 's14' : 'p48'}`}>
                        {t.entry_leg === 'S14_1B' ? 'S14冰点' : 'P48低波'}
                      </span>
                    </td>
                    <td>
                      <strong>{t.name}</strong> <span className="muted">{t.symbol.slice(3)}</span>
                    </td>
                    <td>{t.entry_date}</td>
                    <td>{t.exit_date}</td>
                    <td>¥{t.entry_px.toFixed(2)} → ¥{t.exit_px.toFixed(2)}</td>
                    <td>{t.hold_days}天</td>
                    <td className={t.net_ret_pct >= 0 ? 'up' : 'down'}>
                      <strong>{fmtPct(t.net_ret_pct)}</strong>
                    </td>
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
