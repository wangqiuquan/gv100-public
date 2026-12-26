import { useEffect, useMemo, useState } from 'react';
import type { M3KlineMap, P59SnapshotData, P59StrategyView } from '../p59Types';
import { StockKlineChart, type KlineTradeMarker } from './StockKlineChart';
import { InteractiveEquityChart } from './InteractiveEquityChart';
import { resolvePeriodReturns, type CurveRangeKey } from '../curveUtils';
import { fmtPct as fmtRatioPct, retTone } from '../format';

interface Props {
  data: P59SnapshotData;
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
  RANK_ROTATE: '排名轮出',
  REGIME_EXIT: '大盘关门避险',
  THESIS_INVALID: '基本面证伪',
  CATASTROPHIC_STOP: '-18%熔断',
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

function getP59PeriodReturns(s: P59StrategyView) {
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

export function P59SchmittBoard({ data, klines, initialStrategyId }: Props) {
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
  const [breadthHoverIdx, setBreadthHoverIdx] = useState<number | null>(null);
  const [capitalInput, setCapitalInput] = useState<string>(String(matchedInitial.group.default_capital));
  const [copied, setCopied] = useState(false);
  const [viewMode, setViewMode] = useState<'live' | 'history'>(() =>
    data.strategies[matchedInitial.stratId]?.held_stocks.length > 0 ||
    data.strategies[matchedInitial.stratId]?.action.queued_buys.length > 0
      ? 'live'
      : 'history',
  );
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
    setViewMode(
      data.strategies[initialStrategyId].held_stocks.length > 0 ||
        data.strategies[initialStrategyId].action.queued_buys.length > 0
        ? 'live'
        : 'history',
    );
  }, [initialStrategyId, data.strategies, groups]);

  const activeGroup = groups.find((g) => g.id === groupId) || groups[0];
  const strat =
    data.strategies[stratId] ||
    data.strategies[activeGroup.default_strategy_id] ||
    data.strategies[data.selected_strategies[0]];
  const stratReturns = useMemo(() => getP59PeriodReturns(strat), [strat]);
  const bench = strat.benchmark_id ? data.benchmarks[strat.benchmark_id] : null;
  const macro = data.macro;
  const releaseDate = strat.release_date || data.meta.release_date;
  const maxSlots = strat.max_slots || activeGroup.max_slots;
  const cashCurveSource =
    (strat.cash_baseline_id && data.cash_baselines?.[strat.cash_baseline_id]) || [];
  const cashBaselineLabel =
    strat.gate_type === 'h5'
      ? 'P59_3 1万纯现金（0% 空窗）'
      : strat.group === 'small_5k'
        ? 'P59_1 5千纯现金（0% 空窗）'
        : strat.group === 'small_10k'
          ? 'P59_1 1万纯现金（0% 空窗）'
          : 'P59_1 标准纯现金（0% 空窗）';

  const handleSelectGroup = (gid: string) => {
    const nextGrp = groups.find((g) => g.id === gid);
    if (!nextGrp) return;
    setGroupId(nextGrp.id);
    setStratId(nextGrp.default_strategy_id);
    setCapitalInput(String(nextGrp.default_capital));
    setSelectedKlineKey('');
    const nextS = data.strategies[nextGrp.default_strategy_id];
    setViewMode(nextS && (nextS.held_stocks.length > 0 || nextS.action.queued_buys.length > 0) ? 'live' : 'history');
  };

  const macroChartData = useMemo(() => {
    const hist = (macro.history || []).slice(-120);
    if (hist.length < 2) return null;
    const w = 860;
    const h = 175;
    const padL = 48;
    const padR = 16;
    const padT = 18;
    const padB = 26;
    const pw = w - padL - padR;
    const ph = h - padT - padB;
    const xAt = (i: number) => padL + (i / (hist.length - 1)) * pw;
    const yAt = (v: number) => padT + (1 - Math.max(0, Math.min(1, v))) * ph;
    const b20Path = hist
      .map((r, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(r[1] ?? 0.5).toFixed(1)}`)
      .join(' ');
    const min20Path = hist
      .map((r, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(r[2] ?? 0.5).toFixed(1)}`)
      .join(' ');
    return { w, h, padL, padR, padT, padB, pw, ph, xAt, yAt, hist, b20Path, min20Path };
  }, [macro.history]);

  const activeBreadth =
    macroChartData && breadthHoverIdx !== null && macroChartData.hist[breadthHoverIdx]
      ? macroChartData.hist[breadthHoverIdx]
      : null;

  const visibleTrades = useMemo(() => [...strat.trades].reverse(), [strat.trades]);

  const activeMarker: KlineTradeMarker | null = useMemo(() => {
    if (selectedKlineKey) {
      const h = strat.held_stocks.find((x) => x.kline_key === selectedKlineKey);
      if (h) {
        return {
          symbol: h.symbol,
          name: h.name,
          statusLabel: '滞回持仓中',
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
          statusLabel: '明日买入候选',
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
        statusLabel: '滞回持仓中',
        entryDate: h.entry_date,
        entryPx: h.entry_px,
        pubDate: h.pub_date,
        holdDays: h.hold_days,
        netRetPct: h.unrealized_ret_pct,
      };
    }
    if (viewMode === 'live' && strat.action.queued_buys.length > 0) {
      const q = strat.action.queued_buys[0];
      return {
        symbol: q.symbol,
        name: q.name,
        statusLabel: '明日买入候选',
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
    if (activeMarker.statusLabel === '滞回持仓中') return `${activeMarker.symbol}|${activeMarker.entryDate}|LIVE`;
    if (activeMarker.statusLabel === '明日买入候选')
      return `${activeMarker.symbol}|${data.meta.latest_trade_date}|CAND`;
    return `${activeMarker.symbol}|${activeMarker.entryDate}|${activeMarker.exitDate}`;
  }, [activeMarker, data.meta.latest_trade_date]);

  const capital = Math.max(0, Number(capitalInput) || 0);
  const orderPlanLines = useMemo(() => {
    const lines: string[] = [];
    if (strat.action.queued_sells.length > 0) {
      for (const s of strat.action.queued_sells) {
        const h = strat.held_stocks.find((x) => x.symbol === s.symbol);
        lines.push(`明日卖出 ${h?.name || s.symbol}(${s.symbol.slice(3)}) · ${REASON_SHORT[s.reason] || s.reason}`);
      }
    }
    if (strat.action.queued_buys.length > 0) {
      const slot = capital / maxSlots;
      for (const q of strat.action.queued_buys) {
        const shares = Math.floor(slot / (q.close * 100)) * 100;
        lines.push(
          shares > 0
            ? `明日买入 ${q.name}(${q.symbol.slice(3)}) ${shares} 股 @≈¥${q.close.toFixed(2)} (单槽目标 ¥${Math.round(slot).toLocaleString()})`
            : `明日买入 ${q.name}(${q.symbol.slice(3)}) ⚠ 预算不足1手（1手约 ¥${Math.round(q.close * 100).toLocaleString()}）`,
        );
      }
      return lines;
    }
    if (strat.held_stocks.length > 0) {
      const slot = capital / maxSlots;
      return strat.held_stocks.map((h) => {
        const shares = Math.floor(slot / (h.current_px * 100)) * 100;
        const act = h.queued_sell_reason ? '明日卖出' : '继续持有';
        return shares > 0
          ? `${h.name}(${h.symbol.slice(3)}) ${act} ${shares} 股 (现价 ¥${h.current_px.toFixed(2)} · 持${h.hold_days}天)`
          : `${h.name}(${h.symbol.slice(3)}) ${act} (现价 ¥${h.current_px.toFixed(2)} · 预算不足1手)`;
      });
    }
    const entries = Object.entries(strat.target_weights);
    if (entries.length === 0) {
      return [`空仓现金保留 ¥${Math.round(capital).toLocaleString()}（无防守 ETF 底仓）`];
    }
    const spotMap = data.etf_latest_prices || {};
    let allocated = 0;
    for (const [sym, w] of entries) {
      const tgt = capital * w;
      const rawPx = spotMap[sym]?.close;
      const label = ETF_LABELS[sym] || sym;
      if (rawPx && rawPx > 0) {
        const lots = Math.floor(tgt / (rawPx * 100));
        const shares = lots * 100;
        const est = shares * rawPx;
        allocated += est;
        lines.push(
          lots > 0
            ? `${label} 买入 ${lots} 手 (${shares}股) @≈¥${rawPx.toFixed(3)} · 约 ¥${Math.round(est).toLocaleString()} (${(w * 100).toFixed(0)}%)`
            : `${label} 目标 ${(w * 100).toFixed(0)}% · ⚠ 1手约 ¥${Math.round(rawPx * 100).toLocaleString()}，资金不足1手`,
        );
      } else {
        lines.push(`${label} 目标仓位 ${(w * 100).toFixed(0)}% (约 ¥${Math.round(tgt).toLocaleString()})`);
      }
    }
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
      label: '财报黑窗避雷',
      value: macro.is_blackout ? '避雷空仓' : '安全可交易',
      rule: '1/15–31 与 4月强制空仓',
      ok: !macro.is_blackout,
    },
    {
      label: '小盘趋势 (MA20/60)',
      value: macro.trend_bull ? '多头开启' : '偏弱待桥接',
      rule:
        macro.latest_sc_ew_ma20 !== null && macro.latest_sc_ew_ma60 !== null
          ? `${macro.latest_sc_ew_ma20.toFixed(3)} / ${macro.latest_sc_ew_ma60.toFixed(3)}`
          : '需 MA20 ≥ MA60',
      ok: macro.trend_bull,
    },
    {
      label: '小盘站上 MA20 宽度',
      value: `${(macro.latest_sc_b20 * 100).toFixed(1)}%`,
      rule: `近20日最低 ${(macro.latest_sc_b20_min20 * 100).toFixed(1)}%（洗盘≤18%）`,
      ok: macro.latest_sc_b20 >= 0.25,
    },
    {
      label: '施密特门控 (H1 / H5)',
      value: `${macro.gate_h1_open ? '开' : '关'} / ${macro.gate_h5_open ? '开' : '关'}`,
      rule: `锁存态 H1:${macro.h1_b_on ? '桥接' : '常态'} · H5:${macro.h5_b_on ? '桥接' : '常态'}`,
      ok: strat.gate_open,
    },
  ];

  const years = Object.keys(strat.yearly_ret_pct || {}).sort();

  return (
    <div className="p59-board">
      {/* 1. Distinct Indigo Header & Schmitt Gate Matrix */}
      <section className={`card p59-hero p59-hero-${strat.action.code.toLowerCase()}`}>
        <div className="p59-identity-strip">
          <span className="p59-identity-pill">独立新线 · Phase 59 施密特无相位轮动</span>
          <span className="p59-corr-note">与 M3 相关性 +{data.meta.corr_m3_std.toFixed(2)} · 100% 无相位漂移</span>
          <span className="p59-status-text">{macro.status_text}</span>
        </div>

        <div className="m3-hero-top">
          <div>
            <div className="eyebrow">
              纯沪深主板 8–60亿 · {maxSlots}槽日频滞回 · 最少持有{strat.min_hold_days}日 · 缓冲{strat.hold_rank}名(盈利站上MA20×2) · -18%熔断 · 发布日 {releaseDate}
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

          <div className="p59-hero-summary tabular">
            <div className="p59-sum-item">
              <small>全周期年化</small>
              <strong className={strat.metrics.full.cagr_pct >= 0 ? 'up' : 'down'}>
                {fmtPct(strat.metrics.full.cagr_pct)}
              </strong>
            </div>
            <div className="p59-sum-item">
              <small>最大回撤</small>
              <strong className="down">{fmtPct(strat.metrics.full.mdd_pct)}</strong>
            </div>
            <div className="p59-sum-item">
              <small>Sharpe</small>
              <strong>{strat.metrics.full.sharpe.toFixed(2)}</strong>
            </div>
            <div className="p59-sum-item">
              <small>胜率 / 盈亏比</small>
              <strong>
                {strat.metrics.trades_full.win_rate_pct.toFixed(1)}% / {strat.metrics.trades_full.payoff_ratio.toFixed(2)}
              </strong>
            </div>
          </div>
        </div>

        <div className="p59-gate-grid tabular">
          {gateItems.map((g) => (
            <div key={g.label} className={`p59-gate-card ${g.ok ? 'is-ok' : 'is-wait'}`}>
              <div className="p59-gate-head">
                <span className="p59-gate-dot">{g.ok ? '✓' : '○'}</span>
                <span className="p59-gate-label">{g.label}</span>
              </div>
              <div className="p59-gate-val">{g.value}</div>
              <div className="p59-gate-rule">{g.rule}</div>
            </div>
          ))}
        </div>
      </section>

      {/* 2. Tier & Variant Selector */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3>切换资金档位（1万 / 5千 / 标准8槽）</h3>
            <div className="card-desc">
              小资金 1 万默认推荐 <strong>P59_3（2018–2026 9/9 年全正）</strong>；5 千与标准 8 槽采用 <strong>P59_1 施密特 MA10 主旗舰</strong>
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

        <div className="p59-variant-grid">
          {activeGroup.strategy_ids.map((sid) => {
            const s = data.strategies[sid];
            if (!s) return null;
            const sr = getP59PeriodReturns(s);
            const active = s.id === strat.id;
            return (
              <button
                key={sid}
                type="button"
                className={`p59-variant-card ${active ? 'active' : ''}`}
                onClick={() => {
                  setStratId(sid);
                  setSelectedKlineKey('');
                  setViewMode(s.held_stocks.length > 0 || s.action.queued_buys.length > 0 ? 'live' : 'history');
                }}
              >
                <div className="p59-variant-top">
                  <strong>{s.title}</strong>
                  <span className="p59-variant-badge">{s.badge}</span>
                </div>
                <div className="p59-variant-metrics tabular">
                  <span>年化 <strong className="up">{fmtPct(s.metrics.full.cagr_pct)}</strong></span>
                  <span>回撤 <strong className="down">{fmtPct(s.metrics.full.mdd_pct)}</strong></span>
                  <span>PF <strong>{s.metrics.trades_full.profit_factor.toFixed(2)}</strong></span>
                  <span>日 <strong className={retTone(sr.d1)}>{fmtRatioPct(sr.d1, 2, true)}</strong></span>
                </div>
                <div className="p59-variant-sub tabular">
                  Ref {fmtPct(s.metrics.ref.cagr_pct, 1)} · 笔数 {s.trades_total_count} · 持仓 {s.held_stocks.length}只 · 2x滑点 {fmtPct(s.metrics.full.slip_2x_cagr_pct, 1)}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* 3. Unified High-Precision Interactive Equity Curve + Breadth Chart */}
      <section className="card">
        <div className="card-head">
          <div>
            <h3>区间累计收益曲线与基准对照</h3>
            <div className="card-desc">
              起点归零（0.00%）· 悬停或点击曲线任意位置锁定查看当日涨跌与累计收益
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
          benchLabel={bench ? `纯ETF基准（${bench.description}）` : undefined}
          releaseDate={releaseDate}
          rangeKey={rangeKey}
          accentColor="#3B5284"
          cashColor="#C96442"
          benchColor="#9C9588"
          forwardFill="rgba(59, 82, 132, 0.065)"
          ariaLabel={`${strat.title} 区间收益率曲线`}
          resetKey={strat.id}
        />

        {macroChartData && (
          <div style={{ marginTop: 18 }}>
            <div className="card-desc" style={{ marginBottom: 6 }}>
              近 120 交易日小盘站上 MA20 宽度：<strong>洗盘 ≤18%</strong> · <strong>点火 ≥25%</strong> · <strong>维持 ≥35%</strong>（灰区为财报黑窗）
            </div>
            <div className="svg-wrap" onPointerLeave={() => setBreadthHoverIdx(null)}>
              <svg
                viewBox={`0 0 ${macroChartData.w} ${macroChartData.h}`}
                className="eq-line-svg"
                onPointerMove={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect();
                  const relX = ((e.clientX - rect.left) / Math.max(rect.width, 1)) * macroChartData.w;
                  const t = Math.max(0, Math.min(1, (relX - macroChartData.padL) / macroChartData.pw));
                  setBreadthHoverIdx(Math.round(t * (macroChartData.hist.length - 1)));
                }}
              >
                {/* Blackout vertical bands */}
                {macroChartData.hist.map((r, i) => {
                  if (!r[10]) return null;
                  const x = macroChartData.xAt(i);
                  const step = macroChartData.pw / Math.max(macroChartData.hist.length - 1, 1);
                  return (
                    <rect
                      key={`blk-${r[0]}`}
                      x={x - step / 2}
                      y={macroChartData.padT}
                      width={Math.max(step, 1)}
                      height={macroChartData.ph}
                      fill="rgba(184, 58, 45, 0.07)"
                    />
                  );
                })}
                <rect
                  x={macroChartData.padL}
                  y={macroChartData.yAt(0.18)}
                  width={macroChartData.pw}
                  height={macroChartData.yAt(0) - macroChartData.yAt(0.18)}
                  fill="rgba(184, 58, 45, 0.06)"
                />
                {[0, 0.18, 0.25, 0.35, 0.6, 1].map((v) => (
                  <g key={v}>
                    <line
                      x1={macroChartData.padL}
                      x2={macroChartData.w - macroChartData.padR}
                      y1={macroChartData.yAt(v)}
                      y2={macroChartData.yAt(v)}
                      stroke={v === 0.35 ? '#3B5284' : v === 0.25 ? '#C96442' : v === 0.18 ? '#B83A2D' : 'rgba(0,0,0,0.07)'}
                      strokeDasharray={v === 0.18 || v === 0.25 || v === 0.35 ? '4,3' : '2,4'}
                    />
                    <text x={macroChartData.padL - 6} y={macroChartData.yAt(v) + 4} textAnchor="end" fontSize="10" fill="#767063">
                      {Math.round(v * 100)}%
                    </text>
                  </g>
                ))}
                <path d={macroChartData.min20Path} fill="none" stroke="#9C9588" strokeWidth="1.2" strokeDasharray="3,3" />
                <path d={macroChartData.b20Path} fill="none" stroke="#3B5284" strokeWidth="2.1" />
                {breadthHoverIdx !== null && macroChartData.hist[breadthHoverIdx] && (
                  <g>
                    <line
                      x1={macroChartData.xAt(breadthHoverIdx)}
                      x2={macroChartData.xAt(breadthHoverIdx)}
                      y1={macroChartData.padT}
                      y2={macroChartData.padT + macroChartData.ph}
                      stroke="#3B5284"
                      strokeDasharray="3,3"
                      strokeOpacity="0.45"
                    />
                    <circle
                      cx={macroChartData.xAt(breadthHoverIdx)}
                      cy={macroChartData.yAt(macroChartData.hist[breadthHoverIdx][1] ?? 0)}
                      r="4"
                      fill="#3B5284"
                      stroke="#FCFBF8"
                      strokeWidth="1.5"
                    />
                  </g>
                )}
                <text x={macroChartData.padL} y={macroChartData.h - 6} fontSize="10" fill="#767063">
                  {macroChartData.hist[0][0]}
                </text>
                <text x={macroChartData.w - macroChartData.padR} y={macroChartData.h - 6} textAnchor="end" fontSize="10" fill="#767063">
                  {macroChartData.hist[macroChartData.hist.length - 1][0]}
                </text>
                <rect x={0} y={0} width={macroChartData.w} height={macroChartData.h} fill="transparent" style={{ cursor: 'crosshair' }} />
              </svg>
              {activeBreadth && (
                <div className={`chart-tooltip tabular ${breadthHoverIdx !== null && breadthHoverIdx > macroChartData.hist.length * 0.55 ? 'dock-left' : ''}`}>
                  <div style={{ fontWeight: 700, marginBottom: 3 }}>{activeBreadth[0]}</div>
                  <div className="chart-tooltip-row">
                    <span>小盘宽度 sc_b20</span>
                    <strong>{((activeBreadth[1] ?? 0) * 100).toFixed(1)}%</strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span>20日最低</span>
                    <strong>{((activeBreadth[2] ?? 0) * 100).toFixed(1)}%</strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span>门控 H1 / H5</span>
                    <strong>{activeBreadth[8] ? '开' : '关'} / {activeBreadth[9] ? '开' : '关'}{activeBreadth[10] ? ' (黑窗)' : ''}</strong>
                  </div>
                </div>
              )}
            </div>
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
            <label htmlFor="p59-cap-input">总资金（元）</label>
            <input
              id="p59-cap-input"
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
              <div className="card-desc">Dev 2018–2022 ｜ Ref 2023–2026（零调参参考期）｜ 9 年全周期</div>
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
            <div className="card-desc">点击任意持仓、明日候选或历史交易行，查看 K 线、MA20、成交量与 B/S 买卖点</div>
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
                当前/明日 ({strat.held_stocks.length + strat.action.queued_buys.length})
              </button>
              <button
                type="button"
                className={viewMode === 'history' ? 'active' : ''}
                onClick={() => {
                  setViewMode('history');
                  setSelectedKlineKey('');
                }}
              >
                历史交易 (近 {strat.trades.length} 笔 / 共 {strat.trades_total_count} 笔)
              </button>
            </div>
          </div>
        </div>

        {activeMarker && (
          <StockKlineChart
            bars={klines?.[activeKlineKey] || []}
            marker={activeMarker}
            stopPctLabel={18}
          />
        )}

        <div className="table-scroll-hint">← 左右滑动查看完整表格 →</div>
        <div className="table-wrap">
          {viewMode === 'live' ? (
            strat.held_stocks.length === 0 && strat.action.queued_buys.length === 0 ? (
              <div className="m3-empty-kline">
                当前无持仓个股与待买信号，策略处于空窗防守。切换「历史交易」可回看最近 {strat.trades.length} 笔个股 K 线买卖点。
              </div>
            ) : (
              <table className="data-table m3-trade-table">
                <thead>
                  <tr>
                    <th>状态</th>
                    <th>股票</th>
                    <th>日期</th>
                    <th>买价 / 现价</th>
                    <th>量价相关</th>
                    <th>持仓</th>
                    <th>浮盈亏</th>
                    <th>动作 / 风控</th>
                  </tr>
                </thead>
                <tbody className="tabular">
                  {strat.action.queued_buys.map((q) => {
                    const kk = `${q.symbol}|${data.meta.latest_trade_date}|CAND`;
                    return (
                      <tr
                        key={kk}
                        className={activeKlineKey === kk ? 'm3-row-selected' : ''}
                        onClick={() => setSelectedKlineKey(kk)}
                      >
                        <td><span className="p59-leg-tag buy">明日买入</span></td>
                        <td><strong>{q.name}</strong> <span className="muted">{q.symbol.slice(3)}</span></td>
                        <td>{q.signal_date}</td>
                        <td>昨收 ¥{q.close.toFixed(2)}</td>
                        <td>{q.pv_corr.toFixed(2)}</td>
                        <td>—</td>
                        <td>—</td>
                        <td>
                          次日开盘整手买入
                          {data.stock_guardrails?.[q.symbol]?.has_risk && (
                            <span style={{ marginLeft: 6, fontSize: 11, color: '#A33A29' }}>
                              {AUCTION_FLAG_ZH[data.stock_guardrails[q.symbol].risk_flags[0]] || '风险公告'}
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {strat.held_stocks.map((h) => (
                    <tr
                      key={h.kline_key}
                      className={activeKlineKey === h.kline_key ? 'm3-row-selected' : ''}
                      onClick={() => setSelectedKlineKey(h.kline_key)}
                    >
                      <td><span className="p59-leg-tag hold">持仓中</span></td>
                      <td><strong>{h.name}</strong> <span className="muted">{h.symbol.slice(3)}</span></td>
                      <td>{h.entry_date}</td>
                      <td>¥{h.entry_px.toFixed(2)} → ¥{h.current_px.toFixed(2)}</td>
                      <td>{h.entry_pv_corr.toFixed(2)}</td>
                      <td>{h.hold_days}天</td>
                      <td className={h.unrealized_ret_pct >= 0 ? 'up' : 'down'}>
                        <strong>{fmtPct(h.unrealized_ret_pct)}</strong>
                      </td>
                      <td>
                        {h.queued_sell_reason
                          ? `明日卖出(${REASON_SHORT[h.queued_sell_reason] || h.queued_sell_reason})`
                          : '滞回持有'}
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
                    <td><strong>{t.name}</strong> <span className="muted">{t.symbol.slice(3)}</span></td>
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
