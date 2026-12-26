import { useEffect, useMemo, useState } from 'react';
import type { M3KlineMap, P61SnapshotData, P61StrategyView } from '../p61Types';
import { StockKlineChart, type KlineTradeMarker } from './StockKlineChart';
import { InteractiveEquityChart } from './InteractiveEquityChart';
import { resolvePeriodReturns, type CurveRangeKey } from '../curveUtils';
import { fmtPct as fmtRatioPct, retTone } from '../format';

interface Props {
  data: P61SnapshotData;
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
  TREND_RANK_ROTATE: '趋势排名轮出',
  TREND_REGIME_EXIT: '趋势关门避险',
  TREND_THESIS_INVALID: '趋势基本面证伪',
  TREND_CATASTROPHIC_STOP: '趋势-18%熔断',
  PANIC_HARVEST_60: '冰点60%收割',
  PANIC_THESIS_INVALID: '冰点基本面证伪',
  PANIC_CATASTROPHIC_STOP: '冰点-18%熔断',
  HARVEST_60: '冰点60%收割',
  RANK_ROTATE: '排名轮出',
  REGIME_EXIT: '趋势关门避险',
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

function getP61PeriodReturns(s: P61StrategyView) {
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

export function P61RelayBoard({ data, klines, initialStrategyId }: Props) {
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
  const stratReturns = useMemo(() => getP61PeriodReturns(strat), [strat]);
  const bench = strat.benchmark_id ? data.benchmarks[strat.benchmark_id] : null;
  const macro = data.macro;
  const releaseDate = strat.release_date || data.meta.release_date;
  const maxSlots = strat.max_slots || activeGroup.max_slots;
  const cashCurveSource =
    (strat.cash_baseline_id && data.cash_baselines?.[strat.cash_baseline_id]) || [];
  const cashBaselineLabel =
    strat.id.includes('P61_2')
      ? 'P61_2 1万纯现金（0% 空窗）'
      : strat.id.includes('P61_3')
        ? 'P61_3 标准纯现金（0% 空窗）'
        : strat.group === 'small_5k'
          ? 'P61_1 5千纯现金（0% 空窗）'
          : strat.group === 'small_10k'
            ? 'P61_1 1万纯现金（0% 空窗）'
            : 'P61_1 标准纯现金（0% 空窗）';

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

  // [date, sc_b20, mkt_b20, sc_ew_idx, sc_ew_ma20, sc_ew_ma60, gate_state_a, is_blackout, panic_on, sc_ew_ret_1d_pct]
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
    const mktPath = hist
      .map((r, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(r[2] ?? 0.5).toFixed(1)}`)
      .join(' ');
    const scPath = hist
      .map((r, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(r[1] ?? 0.5).toFixed(1)}`)
      .join(' ');
    return { w, h, padL, padR, padT, padB, pw, ph, xAt, yAt, hist, mktPath, scPath };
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
          statusLabel: h.sleeve === 'PANIC' ? '冰点接力持仓' : '趋势持仓中',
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
          statusLabel: q.sleeve === 'PANIC' ? '明日冰点买入' : '明日趋势买入',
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
        statusLabel: h.sleeve === 'PANIC' ? '冰点接力持仓' : '趋势持仓中',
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
        statusLabel: q.sleeve === 'PANIC' ? '明日冰点买入' : '明日趋势买入',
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
    if (activeMarker.statusLabel.includes('持仓')) return `${activeMarker.symbol}|${activeMarker.entryDate}|LIVE`;
    if (activeMarker.statusLabel.includes('明日'))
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
        const slv = q.sleeve === 'PANIC' ? '冰点' : '趋势';
        lines.push(
          shares > 0
            ? `明日买入(${slv}) ${q.name}(${q.symbol.slice(3)}) ${shares} 股 @≈¥${q.close.toFixed(2)} (单槽目标 ¥${Math.round(slot).toLocaleString()})`
            : `明日买入(${slv}) ${q.name}(${q.symbol.slice(3)}) ⚠ 预算不足1手（1手约 ¥${Math.round(q.close * 100).toLocaleString()}）`,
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
      rule: '1/15–31 与 4月趋势腿空仓',
      ok: !macro.is_blackout,
    },
    {
      label: 'State-A 趋势门控',
      value: macro.gate_state_a ? '多头开启' : '关闭待机',
      rule:
        macro.latest_sc_ew_ma20 !== null && macro.latest_sc_ew_ma60 !== null
          ? `MA20 ${macro.latest_sc_ew_ma20.toFixed(3)} / MA60 ${macro.latest_sc_ew_ma60.toFixed(3)}`
          : '需小盘 MA20 ≥ MA60',
      ok: macro.gate_state_a,
    },
    {
      label: '全市场站上 MA20 宽度',
      value: `${(macro.latest_mkt_b20 * 100).toFixed(1)}%`,
      rule: '≤12% 触发冰点 · ≥60% 收割',
      ok: macro.latest_mkt_b20 <= 0.12 || macro.latest_mkt_b20 >= 0.6,
    },
    {
      label: '单账户 M3 冰点接力',
      value: macro.panic_relay_trig ? '触发接力' : '待机观察',
      rule: `小盘宽度 ${(macro.latest_sc_b20 * 100).toFixed(1)}% · 非M3版 ρ=+${data.meta.corr_m3_p61_2.toFixed(2)}`,
      ok: macro.panic_relay_trig,
    },
  ];

  const years = Object.keys(strat.yearly_ret_pct || {}).sort();

  return (
    <div className="p61-board">
      <section className={`card p61-hero p61-hero-${strat.action.code.toLowerCase()}`}>
        <div className="p61-identity-strip">
          <span className="p61-identity-pill">新旗舰 · Phase 61 现金流接力（零调参权重）</span>
          <span className="p61-corr-note">1万2槽 / 5千1槽 / 标准SUE 均 9/9 年全正 · 纯非M3 ρ=+{data.meta.corr_m3_p61_2.toFixed(2)}</span>
          <span className="p61-status-text">{macro.status_text}</span>
        </div>

        <div className="m3-hero-top">
          <div>
            <div className="eyebrow">
              纯沪深主板 8–70亿 · 等权3因子（{strat.factor_type === 'sue' ? '季度SUE' : '真实OCF收益率'} + 反量价追高 + 小盘）· {maxSlots}槽 · 最少持有{strat.min_hold_days}日 · -18%熔断 · 发布日 {releaseDate}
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

          <div className="p61-hero-summary tabular">
            <div className="p61-sum-item">
              <small>全周期年化</small>
              <strong className={strat.metrics.full.cagr_pct >= 0 ? 'up' : 'down'}>
                {fmtPct(strat.metrics.full.cagr_pct)}
              </strong>
            </div>
            <div className="p61-sum-item">
              <small>最大回撤</small>
              <strong className="down">{fmtPct(strat.metrics.full.mdd_pct)}</strong>
            </div>
            <div className="p61-sum-item">
              <small>Sharpe</small>
              <strong>{strat.metrics.full.sharpe.toFixed(2)}</strong>
            </div>
            <div className="p61-sum-item">
              <small>胜率 / 盈亏比</small>
              <strong>
                {strat.metrics.trades_full.win_rate_pct.toFixed(1)}% / {strat.metrics.trades_full.payoff_ratio.toFixed(2)}
              </strong>
            </div>
          </div>
        </div>

        <div className="p61-gate-grid tabular">
          {gateItems.map((g) => (
            <div key={g.label} className={`p61-gate-card ${g.ok ? 'is-ok' : 'is-wait'}`}>
              <div className="p61-gate-head">
                <span className="p61-gate-dot">{g.ok ? '✓' : '○'}</span>
                <span className="p61-gate-label">{g.label}</span>
              </div>
              <div className="p61-gate-val">{g.value}</div>
              <div className="p61-gate-rule">{g.rule}</div>
            </div>
          ))}
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <div>
            <h3>切换资金档位（1万 / 5千 / 标准8槽）</h3>
            <div className="card-desc">
              <strong>P61_1</strong> 在 1万2槽 与 5千1槽 均实现 <strong>9/9 年全正</strong>；标准 8 槽默认推荐 <strong>P61_3 SUE 接力版（9/9 年全正）</strong>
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

        <div className="p61-variant-grid">
          {activeGroup.strategy_ids.map((sid) => {
            const s = data.strategies[sid];
            if (!s) return null;
            const sr = getP61PeriodReturns(s);
            const active = s.id === strat.id;
            return (
              <button
                key={sid}
                type="button"
                className={`p61-variant-card ${active ? 'active' : ''}`}
                onClick={() => {
                  setStratId(sid);
                  setSelectedKlineKey('');
                  setViewMode(s.held_stocks.length > 0 || s.action.queued_buys.length > 0 ? 'live' : 'history');
                }}
              >
                <div className="p61-variant-top">
                  <strong>{s.title}</strong>
                  <span className="p61-variant-badge">{s.badge}</span>
                </div>
                <div className="p61-variant-metrics tabular">
                  <span>年化 <strong className="up">{fmtPct(s.metrics.full.cagr_pct)}</strong></span>
                  <span>回撤 <strong className="down">{fmtPct(s.metrics.full.mdd_pct)}</strong></span>
                  <span>PF <strong>{s.metrics.trades_full.profit_factor.toFixed(2)}</strong></span>
                  <span>日 <strong className={retTone(sr.d1)}>{fmtRatioPct(sr.d1, 2, true)}</strong></span>
                </div>
                <div className="p61-variant-sub tabular">
                  Ref {fmtPct(s.metrics.ref.cagr_pct, 1)} · 胜率 {s.metrics.trades_full.win_rate_pct.toFixed(1)}% · 笔数 {s.trades_total_count} · 2x滑点 {fmtPct(s.metrics.full.slip_2x_cagr_pct, 1)}
                </div>
              </button>
            );
          })}
        </div>
      </section>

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
          accentColor="#8C3B2B"
          cashColor="#3B5284"
          benchColor="#9C9588"
          forwardFill="rgba(140, 59, 43, 0.065)"
          ariaLabel={`${strat.title} 区间收益率曲线`}
          resetKey={strat.id}
        />

        {macroChartData && (
          <div style={{ marginTop: 18 }}>
            <div className="card-desc" style={{ marginBottom: 6 }}>
              近 120 交易日全市场宽度（酒红实线）与小盘宽度（灰虚线）：<strong>≤12% 触发冰点接力</strong> · <strong>≥60% 收割</strong>（红底为财报黑窗）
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
                {macroChartData.hist.map((r, i) => {
                  if (!r[7]) return null;
                  const x = macroChartData.xAt(i);
                  const step = macroChartData.pw / Math.max(macroChartData.hist.length - 1, 1);
                  return (
                    <rect
                      key={`blk-${r[0]}`}
                      x={x - step / 2}
                      y={macroChartData.padT}
                      width={Math.max(step, 1)}
                      height={macroChartData.ph}
                      fill="rgba(140, 59, 43, 0.07)"
                    />
                  );
                })}
                <rect
                  x={macroChartData.padL}
                  y={macroChartData.yAt(0.12)}
                  width={macroChartData.pw}
                  height={macroChartData.yAt(0) - macroChartData.yAt(0.12)}
                  fill="rgba(184, 58, 45, 0.06)"
                />
                {[0, 0.12, 0.3, 0.6, 1].map((v) => (
                  <g key={v}>
                    <line
                      x1={macroChartData.padL}
                      x2={macroChartData.w - macroChartData.padR}
                      y1={macroChartData.yAt(v)}
                      y2={macroChartData.yAt(v)}
                      stroke={v === 0.6 ? '#2D6A4F' : v === 0.12 ? '#B83A2D' : 'rgba(0,0,0,0.07)'}
                      strokeDasharray={v === 0.12 || v === 0.6 ? '4,3' : '2,4'}
                    />
                    <text x={macroChartData.padL - 6} y={macroChartData.yAt(v) + 4} textAnchor="end" fontSize="10" fill="#767063">
                      {Math.round(v * 100)}%
                    </text>
                  </g>
                ))}
                <path d={macroChartData.scPath} fill="none" stroke="#9C9588" strokeWidth="1.25" strokeDasharray="3,3" />
                <path d={macroChartData.mktPath} fill="none" stroke="#8C3B2B" strokeWidth="2.1" />
                {breadthHoverIdx !== null && macroChartData.hist[breadthHoverIdx] && (
                  <g>
                    <line
                      x1={macroChartData.xAt(breadthHoverIdx)}
                      x2={macroChartData.xAt(breadthHoverIdx)}
                      y1={macroChartData.padT}
                      y2={macroChartData.padT + macroChartData.ph}
                      stroke="#8C3B2B"
                      strokeDasharray="3,3"
                      strokeOpacity="0.45"
                    />
                    <circle
                      cx={macroChartData.xAt(breadthHoverIdx)}
                      cy={macroChartData.yAt(macroChartData.hist[breadthHoverIdx][2] ?? 0)}
                      r="4"
                      fill="#8C3B2B"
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
                    <span>全市场宽度</span>
                    <strong>{((activeBreadth[2] ?? 0) * 100).toFixed(1)}%</strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span>小盘宽度</span>
                    <strong>{((activeBreadth[1] ?? 0) * 100).toFixed(1)}%</strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span>State-A / 冰点</span>
                    <strong>{activeBreadth[6] ? '开' : '关'} / {activeBreadth[8] ? '触发' : '待机'}{activeBreadth[7] ? ' (黑窗)' : ''}</strong>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </section>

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
            <label htmlFor="p61-cap-input">总资金（元）</label>
            <input
              id="p61-cap-input"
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
                    <th>状态 / 腿</th>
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
                        <td><span className={`p61-leg-tag ${q.sleeve === 'PANIC' ? 'panic' : 'buy'}`}>{q.sleeve === 'PANIC' ? '冰点买入' : '趋势买入'}</span></td>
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
                      <td><span className={`p61-leg-tag ${h.sleeve === 'PANIC' ? 'panic' : 'hold'}`}>{h.sleeve === 'PANIC' ? '冰点持仓' : '趋势持仓'}</span></td>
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
                          : h.sleeve === 'PANIC'
                            ? '冰点待宽度60%收割'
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
