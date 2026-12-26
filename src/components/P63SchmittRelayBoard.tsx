import { useEffect, useId, useMemo, useState } from 'react';
import type { M3KlineMap, P63SnapshotData } from '../p63Types';
import { fmtNum } from '../format';
import { StockKlineChart, type KlineTradeMarker } from './StockKlineChart';
import { InteractiveEquityChart } from './InteractiveEquityChart';
import {
  BoardHero,
  GateTelemetryStrip,
  GuardrailBadges,
  OrderTicketsCard,
  RangeSelector,
  SectionCard,
  SegmentAndYearsCard,
  TierSelector,
  VariantCard,
  buildActionSummaryText,
  buildDefensiveEtfTickets,
  buildSegmentedPath,
  copyOrderTickets,
  countPositiveYears,
  fmtSignedPct,
  fmtUnitPct,
  normalizeStopPct,
  resolveBoardPeriodReturns,
  type BoardRangeKey,
  type GateTelemetryItem,
  type OrderTicketItem,
} from './StrategyBoardPrimitives';

interface Props {
  data: P63SnapshotData;
  klines: M3KlineMap | null;
  initialStrategyId?: string;
}

const REASON_SHORT: Record<string, string> = {
  TREND_RANK_ROTATE: '趋势排名轮出',
  TREND_REGIME_EXIT: '迟滞关门避险',
  TREND_THESIS_INVALID: '趋势基本面证伪',
  TREND_CATASTROPHIC_STOP: '趋势-18%熔断',
  PANIC_HARVEST_60: '冰点60%收割',
  PANIC_THESIS_INVALID: '冰点基本面证伪',
  PANIC_CATASTROPHIC_STOP: '冰点-18%熔断',
  HARVEST_60: '冰点60%收割',
  RANK_ROTATE: '排名轮出',
  REGIME_EXIT: '迟滞关门避险',
  THESIS_INVALID: '基本面证伪',
  CATASTROPHIC_STOP: '-18%熔断',
  DELIST: '退市清算',
};

export function P63SchmittRelayBoard({ data, klines, initialStrategyId }: Props) {
  const breadthGradId = `${useId().replace(/:/g, '')}-p63-breadth`;
  const groups = useMemo(() => {
    if (data.strategy_groups && data.strategy_groups.length > 0) return data.strategy_groups;
    return [
      {
        id: 'standard' as const,
        label: '标准版',
        short_label: '标准',
        default_strategy_id: data.selected_strategies[0],
        default_capital: 200000,
        max_slots: 8,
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
  const [rangeKey, setRangeKey] = useState<BoardRangeKey>('all');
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
  const stratReturns = useMemo(
    () => resolveBoardPeriodReturns(strat.period_returns, strat.curve, strat.latest_daily_return),
    [strat],
  );
  const bench = strat.benchmark_id ? data.benchmarks[strat.benchmark_id] : null;
  const macro = data.macro;
  const releaseDate = strat.release_date || data.meta.release_date;
  const frozenShort = (data.meta.frozen_backtest_end || '').slice(5);
  const stopPctLabel = normalizeStopPct(strat.catastrophic_stop_pct, 18);
  const maxSlots = strat.max_slots || activeGroup.max_slots;
  const stratPosYears = countPositiveYears(strat.yearly_ret_pct);
  const allPosSummary = useMemo(() => {
    const ids = groups.map((g) => g.default_strategy_id).filter((id) => Boolean(data.strategies[id]));
    const allFull = ids.filter((id) => {
      const py = countPositiveYears(data.strategies[id].yearly_ret_pct);
      return py.total > 0 && py.pos === py.total;
    }).length;
    return `默认档位 ${allFull}/${ids.length} 全年正`;
  }, [groups, data.strategies]);
  const cashCurveSource = (strat.cash_baseline_id && data.cash_baselines?.[strat.cash_baseline_id]) || [];
  const cashBaselineLabel = strat.id.includes('STD4')
    ? 'P63_2 集中4槽纯现金（0% 空窗）'
    : strat.group === 'small_5k'
      ? 'P63_2 5千纯现金（0% 空窗）'
      : strat.group === 'small_10k'
        ? 'P63_2 1万纯现金（0% 空窗）'
        : 'P63_2 标准8槽纯现金（0% 空窗）';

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

  // [date, sc_b20, mkt_b20, sc_ew_idx, sc_ew_ma20, sc_ew_ma60, gate_bh_schmitt, is_blackout, panic_on, sc_ew_ret_1d_pct, gate_state_a?, gate_bh_raw?]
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
    const scPath = buildSegmentedPath(hist, (r) => r[1], xAt, yAt);
    const mktPath = buildSegmentedPath(hist, (r) => r[2], xAt, yAt);
    const baseY = padT + ph;
    const scAreaSegs: string[] = [];
    let scCurr: Array<[number, number]> = [];
    let scLast: { x: number; y: number } | null = null;
    const flushSc = () => {
      if (scCurr.length >= 2) {
        const line = scCurr
          .map(([cx, cy], idx) => `${idx === 0 ? 'M' : 'L'}${cx.toFixed(1)},${cy.toFixed(1)}`)
          .join(' ');
        scAreaSegs.push(`${line} L${scCurr[scCurr.length - 1][0].toFixed(1)},${baseY.toFixed(1)} L${scCurr[0][0].toFixed(1)},${baseY.toFixed(1)} Z`);
      }
      scCurr = [];
    };
    for (let i = 0; i < hist.length; i++) {
      const v = hist[i][1];
      if (typeof v !== 'number' || !Number.isFinite(v)) {
        flushSc();
        continue;
      }
      const cx = xAt(i);
      const cy = yAt(v);
      scCurr.push([cx, cy]);
      scLast = { x: cx, y: cy };
    }
    flushSc();
    return { w, h, padL, padR, padT, padB, pw, ph, xAt, yAt, hist, scPath, scAreaPath: scAreaSegs.join(' '), scLast, mktPath };
  }, [macro.history]);

  const activeBreadth =
    macroChartData && breadthHoverIdx !== null && macroChartData.hist[breadthHoverIdx]
      ? macroChartData.hist[breadthHoverIdx]
      : null;

  const visibleTrades = useMemo(() => [...strat.trades].reverse(), [strat.trades]);
  const hasKlineFor = (key?: string) => Boolean(klines && key && klines[key] && klines[key].length > 0);

  const activeEntry = useMemo<{ key: string; marker: KlineTradeMarker } | null>(() => {
    if (selectedKlineKey) {
      const h = strat.held_stocks.find((x) => x.kline_key === selectedKlineKey);
      if (h) {
        return {
          key: h.kline_key,
          marker: {
            symbol: h.symbol,
            name: h.name,
            statusLabel: h.sleeve === 'PANIC' ? '冰点接力持仓' : '迟滞趋势持仓',
            entryDate: h.entry_date,
            entryPx: h.entry_px,
            pubDate: h.pub_date,
            holdDays: h.hold_days,
            netRetPct: h.unrealized_ret_pct,
          },
        };
      }
      const q = strat.action.queued_buys.find(
        (x) => `${x.symbol}|${data.meta.latest_trade_date}|CAND` === selectedKlineKey,
      );
      if (q) {
        return {
          key: `${q.symbol}|${data.meta.latest_trade_date}|CAND`,
          marker: {
            symbol: q.symbol,
            name: q.name,
            statusLabel: q.sleeve === 'PANIC' ? '明日冰点买入' : '明日趋势买入',
            entryDate: data.meta.latest_trade_date,
            entryPx: q.close,
            signalDate: q.signal_date,
          },
        };
      }
      const tr = strat.trades.find((x) => x.kline_key === selectedKlineKey);
      if (tr) {
        return {
          key: tr.kline_key,
          marker: {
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
          },
        };
      }
    }
    if (viewMode === 'live' && strat.held_stocks.length > 0) {
      const h = strat.held_stocks[0];
      return {
        key: h.kline_key,
        marker: {
          symbol: h.symbol,
          name: h.name,
          statusLabel: h.sleeve === 'PANIC' ? '冰点接力持仓' : '迟滞趋势持仓',
          entryDate: h.entry_date,
          entryPx: h.entry_px,
          pubDate: h.pub_date,
          holdDays: h.hold_days,
          netRetPct: h.unrealized_ret_pct,
        },
      };
    }
    if (viewMode === 'live' && strat.action.queued_buys.length > 0) {
      const q = strat.action.queued_buys[0];
      return {
        key: `${q.symbol}|${data.meta.latest_trade_date}|CAND`,
        marker: {
          symbol: q.symbol,
          name: q.name,
          statusLabel: q.sleeve === 'PANIC' ? '明日冰点买入' : '明日趋势买入',
          entryDate: data.meta.latest_trade_date,
          entryPx: q.close,
          signalDate: q.signal_date,
        },
      };
    }
    if (visibleTrades.length > 0) {
      const tr = visibleTrades.find((x) => hasKlineFor(x.kline_key)) || visibleTrades[0];
      return {
        key: tr.kline_key,
        marker: {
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
        },
      };
    }
    return null;
  }, [selectedKlineKey, strat, viewMode, visibleTrades, data.meta.latest_trade_date]);

  const activeKlineKey = activeEntry?.key || '';
  const activeMarker = activeEntry?.marker || null;

  const capital = Math.max(0, Number(capitalInput) || 0);
  const orderTickets = useMemo<OrderTicketItem[]>(() => {
    const items: OrderTicketItem[] = [];
    const slot = capital / maxSlots;

    if (strat.action.queued_sells.length > 0) {
      for (const s of strat.action.queued_sells) {
        const h = strat.held_stocks.find((x) => x.symbol === s.symbol);
        const reasonText = REASON_SHORT[s.reason] || s.reason;
        items.push({
          id: `sell-${s.symbol}`,
          title: h?.name || s.symbol,
          code: s.symbol.slice(3),
          legLabel: '明日卖出',
          legTone: 'panic',
          ticketTone: 'sell',
          main: '次日开盘卖出',
          meta: `退出原因：${reasonText}${h ? ` · 持仓 ${h.hold_days} 天` : ''}`,
          guardrail: data.stock_guardrails?.[s.symbol],
          copyLine: `明日卖出 ${h?.name || s.symbol}(${s.symbol.slice(3)}) · ${reasonText}`,
        });
      }
    }

    if (strat.action.queued_buys.length > 0) {
      for (let idx = 0; idx < strat.action.queued_buys.length; idx++) {
        const q = strat.action.queued_buys[idx];
        const hasPx = typeof q.close === 'number' && Number.isFinite(q.close) && q.close > 0;
        const shares = hasPx ? Math.floor(slot / (q.close * 100)) * 100 : 0;
        const slv = q.sleeve === 'PANIC' ? '冰点' : '趋势';
        const isBackup = idx >= maxSlots;
        const rankLabel = isBackup ? `顺延备选 #${idx + 1} · ${slv}` : `主选 #${idx + 1} · ${slv}`;
        const backupNote = isBackup ? ' · 遇主选一字涨停或利空公告时顺延' : '';
        items.push({
          id: `buy-${q.symbol}`,
          title: q.name,
          code: q.symbol.slice(3),
          legLabel: rankLabel,
          legTone: isBackup ? 'hold' : q.sleeve === 'PANIC' ? 'panic' : 'buy',
          ticketTone: isBackup ? 'defensive' : 'buy',
          main: !hasPx ? '暂无有效价格' : shares > 0 ? `买入 ${shares} 股` : '预算不足 1 手',
          meta: !hasPx
            ? `单槽目标 ¥${Math.round(slot).toLocaleString()} · 请以盘中报价整手换算${backupNote}`
            : shares > 0
              ? `昨收 ¥${q.close.toFixed(2)} · 单槽目标 ¥${Math.round(slot).toLocaleString()} · 约 ¥${Math.round(shares * q.close).toLocaleString()}${backupNote}`
              : `1手约 ¥${Math.round(q.close * 100).toLocaleString()} · 单槽目标 ¥${Math.round(slot).toLocaleString()}${backupNote}`,
          guardrail: data.stock_guardrails?.[q.symbol],
          copyLine: !hasPx
            ? `[${rankLabel}] 明日买入 ${q.name}(${q.symbol.slice(3)}) 暂无有效价格 (单槽目标 ¥${Math.round(slot).toLocaleString()})${backupNote}`
            : shares > 0
              ? `[${rankLabel}] 明日买入 ${q.name}(${q.symbol.slice(3)}) ${shares} 股 @≈¥${q.close.toFixed(2)} (单槽目标 ¥${Math.round(slot).toLocaleString()})${backupNote}`
              : `[${rankLabel}] 明日买入 ${q.name}(${q.symbol.slice(3)}) ⚠ 预算不足1手（1手约 ¥${Math.round(q.close * 100).toLocaleString()}）${backupNote}`,
        });
      }
      return items;
    }

    if (strat.held_stocks.length > 0) {
      return strat.held_stocks.map((h) => {
        const hasPx = typeof h.current_px === 'number' && Number.isFinite(h.current_px) && h.current_px > 0;
        const shares = hasPx ? Math.floor(slot / (h.current_px * 100)) * 100 : 0;
        const isSell = Boolean(h.queued_sell_reason);
        const act = isSell ? '明日卖出' : '继续持有';
        return {
          id: `hold-${h.symbol}`,
          title: h.name,
          code: h.symbol.slice(3),
          legLabel: h.sleeve === 'PANIC' ? '冰点持仓' : '迟滞持仓',
          legTone: h.sleeve === 'PANIC' ? 'panic' : 'hold',
          ticketTone: isSell ? 'sell' : undefined,
          main: !hasPx ? `${act}（暂无有效价格）` : shares > 0 ? `${act} ${shares} 股` : `${act}（预算不足1手）`,
          meta: `现价 ${hasPx ? `¥${h.current_px.toFixed(2)}` : '—'} · 持仓 ${h.hold_days} 天 · 浮盈亏 ${fmtSignedPct(h.unrealized_ret_pct)}`,
          guardrail: data.stock_guardrails?.[h.symbol],
          copyLine: !hasPx
            ? `${h.name}(${h.symbol.slice(3)}) ${act} (暂无有效价格)`
            : shares > 0
              ? `${h.name}(${h.symbol.slice(3)}) ${act} ${shares} 股 (现价 ¥${h.current_px.toFixed(2)} · 持${h.hold_days}天)`
              : `${h.name}(${h.symbol.slice(3)}) ${act} (现价 ¥${h.current_px.toFixed(2)} · 预算不足1手)`,
        };
      });
    }

    return buildDefensiveEtfTickets({
      capital,
      targetWeights: strat.target_weights,
      etfLatestPrices: data.etf_latest_prices,
    });
  }, [strat, capital, maxSlots, data.etf_latest_prices, data.stock_guardrails]);

  const handleCopy = () => {
    copyOrderTickets(strat.title, data.meta.latest_trade_date, strat.action.label, capital, orderTickets, () => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  };

  const gateItems: GateTelemetryItem[] = [
    {
      label: 'Schmitt-BH 门控',
      value: macro.gate_bh_schmitt ? '开启持仓' : '关闭避险',
      rule: macro.is_blackout
        ? '财报黑窗避雷强制关闭'
        : `State-A:${macro.gate_state_a ? '开' : '关'} · 交接:${macro.gate_bh_raw ? '开' : '关'}`,
      status: macro.gate_bh_schmitt ? 'ok' : macro.is_blackout ? 'warn' : 'idle',
      statusText: macro.gate_bh_schmitt ? '开启' : macro.is_blackout ? '黑窗' : '关闭',
    },
    {
      label: 'M3 冰点接力',
      value: macro.panic_relay_trig ? '触发接力' : '待机观察',
      rule: '关门且全市场宽度 ≤12% 触发 · ≥60% 收割',
      status: macro.panic_relay_trig ? 'warn' : 'idle',
      statusText: macro.panic_relay_trig ? '触发' : '待机',
    },
    {
      label: '小盘站上 MA20 宽度',
      value: `${(macro.latest_sc_b20 * 100).toFixed(1)}%`,
      rule:
        macro.latest_sc_ew_ma20 !== null
          ? `交接≥50% / 维持≥35% · MA20 ${macro.latest_sc_ew_ma20.toFixed(3)}`
          : '交接≥50% · 迟滞维持≥35%',
      status: macro.latest_sc_b20 >= 0.35 ? 'ok' : 'idle',
      statusText: macro.latest_sc_b20 >= 0.5 ? '交接区' : macro.latest_sc_b20 >= 0.35 ? '维持区' : '偏弱',
    },
    {
      label: '全市场站上 MA20 宽度',
      value: fmtUnitPct(macro.latest_mkt_b20, 1),
      rule: `冰点12% / 收割60% · ρM3=${fmtNum(data.meta.corr_m3_std, 2)}`,
      status: macro.latest_mkt_b20 <= 0.12 ? 'warn' : macro.latest_mkt_b20 >= 0.6 ? 'ok' : 'idle',
      statusText: macro.latest_mkt_b20 <= 0.12 ? '冰点' : macro.latest_mkt_b20 >= 0.6 ? '过热' : '常态',
    },
  ];

  const actionBox = buildActionSummaryText(
    strat.action.queued_sells.length,
    strat.action.queued_buys.length,
    strat.held_stocks.length,
    strat.target_weights,
  );
  const heroTone =
    strat.action.code.startsWith('ENTER_') || strat.action.code === 'ROTATE_P63_BASKET'
      ? 'entry'
      : strat.action.code === 'EXIT_P63_POSITIONS'
        ? 'exit'
        : 'default';

  return (
    <div className="editorial-board" data-accent="p63">
      <BoardHero
        stateTone={heroTone}
        kickerPill="Phase 63 · P63_2 迟滞接力"
        kickerNote={`当前策略 ${stratPosYears.label} · ${allPosSummary} · 因果审计 20 特征 0 差异`}
        kickerMeta={macro.status_text}
        eyebrow={`纯沪深主板 8–70亿 · 等权3因子（真实OCF收益率 + 反量价追高 + 小盘）· ${maxSlots}槽 · 最少持有${strat.min_hold_days}日 · -${stopPctLabel}%熔断 · 发布日 ${releaseDate}`}
        actionLabel={strat.action.label}
        dailyReturn={stratReturns.d1}
        actionDetail={strat.action.detail}
        actionBoxTone={actionBox.tone}
        actionBoxTitle={actionBox.title}
        actionBoxBody={actionBox.body}
        ledgerCells={[
          {
            label: frozenShort ? `冻结年化(至${frozenShort})` : '冻结期年化',
            value: fmtSignedPct(strat.metrics.full?.cagr_pct),
            toneClass: (strat.metrics.full?.cagr_pct ?? 0) >= 0 ? 'up' : 'down',
            sub: `2x滑点 ${fmtSignedPct(strat.metrics.full?.slip_2x_cagr_pct, 1)}`,
          },
          {
            label: frozenShort ? `冻结回撤(至${frozenShort})` : '冻结期回撤',
            value: fmtSignedPct(strat.metrics.full?.mdd_pct),
            toneClass: 'down',
            sub: `Calmar ${fmtNum(strat.metrics.full?.calmar, 2)}`,
          },
          {
            label: 'Sharpe',
            value: fmtNum(strat.metrics.full?.sharpe, 2),
            sub: `PF ${fmtNum(strat.metrics.trades_full?.profit_factor, 2)}`,
          },
          {
            label: '胜率 / 盈亏比',
            value: `${fmtNum(strat.metrics.trades_full?.win_rate_pct, 1)}% / ${fmtNum(strat.metrics.trades_full?.payoff_ratio, 2)}`,
            sub: `累计 ${strat.trades_total_count} 笔`,
          },
        ]}
        periodReturns={stratReturns}
        latestNav={strat.latest_nav}
      />

      <GateTelemetryStrip items={gateItems} />

      <SectionCard
        title="切换资金档位与策略变体"
        desc={`P63_2 零调参权重迟滞接力 · 年化/回撤KPI为冻结期统计（截至 ${data.meta.frozen_backtest_end}），净值与逐年收益已更新至 ${data.meta.latest_trade_date}`}
        withRule
      >
        <TierSelector
          groups={groups}
          activeGroupId={groupId}
          onSelectGroup={handleSelectGroup}
          hint={`当前档位默认 ${activeGroup.max_slots} 槽 · 基准资金 ¥${activeGroup.default_capital.toLocaleString()}`}
        />
        <div className="variant-grid">
          {activeGroup.strategy_ids.map((sid) => {
            const s = data.strategies[sid];
            if (!s) return null;
            const sr = resolveBoardPeriodReturns(s.period_returns, s.curve, s.latest_daily_return);
            return (
              <VariantCard
                key={sid}
                active={s.id === strat.id}
                onClick={() => {
                  setStratId(sid);
                  setSelectedKlineKey('');
                  setViewMode(s.held_stocks.length > 0 || s.action.queued_buys.length > 0 ? 'live' : 'history');
                }}
                title={s.title}
                badge={s.badge}
                dailyReturn={sr.d1}
                cagrPct={s.metrics.full.cagr_pct}
                mddPct={s.metrics.full.mdd_pct}
                pf={s.metrics.trades_full.profit_factor}
                sharpeOrNavLabel="最新净值"
                sharpeOrNavValue={fmtNum(s.latest_nav, 4)}
                periods={sr}
                foot={`Ref ${fmtSignedPct(s.metrics.ref?.cagr_pct, 1)} · 胜率 ${fmtNum(s.metrics.trades_full?.win_rate_pct, 1)}% · ${s.trades_total_count} 笔 · 2x滑点 ${fmtSignedPct(s.metrics.full?.slip_2x_cagr_pct, 1)}`}
              />
            );
          })}
        </div>
      </SectionCard>

      <SectionCard
        title="区间累计收益曲线与基准对照"
        desc="起点归零（0.00%）· 悬停或点击曲线任意位置锁定查看当日涨跌与累计收益"
        withRule
        controls={<RangeSelector rangeKey={rangeKey} onChange={setRangeKey} />}
      >
        <InteractiveEquityChart
          title={strat.title}
          curve={strat.curve}
          cashCurve={strat.cash_baseline_id !== strat.id ? cashCurveSource : undefined}
          cashLabel={cashBaselineLabel}
          benchCurve={bench?.curve}
          benchLabel={bench ? `纯ETF基准（${bench.description}）` : undefined}
          releaseDate={releaseDate}
          rangeKey={rangeKey}
          accentColor="#1F6A6E"
          cashColor="#8C3B2B"
          benchColor="#9C9588"
          forwardFill="rgba(31, 106, 110, 0.065)"
          ariaLabel={`${strat.title} 区间收益率曲线`}
          resetKey={strat.id}
        />

        {macroChartData && (
          <div style={{ marginTop: 18 }}>
            <div className="board-legend-row" style={{ marginBottom: 8 }}>
              <span className="card-desc">
                近 120 交易日小盘宽度（青绿实线）与全市场宽度（灰虚线）：<strong>≥50% 交接开启 · ≥35% 迟滞维持</strong> ｜ <strong>全市场≤12% 冰点接力</strong>（淡青底为财报黑窗）
              </span>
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
                <defs>
                  <linearGradient id={breadthGradId} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#1F6A6E" stopOpacity="0.14" />
                    <stop offset="72%" stopColor="#1F6A6E" stopOpacity="0.025" />
                    <stop offset="100%" stopColor="#1F6A6E" stopOpacity="0" />
                  </linearGradient>
                </defs>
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
                      fill="rgba(31, 106, 110, 0.07)"
                    />
                  );
                })}
                <rect
                  x={macroChartData.padL}
                  y={macroChartData.yAt(0.12)}
                  width={macroChartData.pw}
                  height={macroChartData.yAt(0) - macroChartData.yAt(0.12)}
                  fill="rgba(185, 56, 44, 0.06)"
                />
                {[0, 0.12, 0.35, 0.5, 0.6, 1].map((v) => (
                  <g key={v}>
                    <line
                      x1={macroChartData.padL}
                      x2={macroChartData.w - macroChartData.padR}
                      y1={macroChartData.yAt(v)}
                      y2={macroChartData.yAt(v)}
                      stroke={v === 0.35 ? '#1F6A6E' : v === 0.5 ? '#9A5E18' : v === 0.12 ? '#B9382C' : 'rgba(20,20,19,0.07)'}
                      strokeDasharray={v === 0.12 || v === 0.35 || v === 0.5 ? '4,3' : '2,4'}
                    />
                    <text x={macroChartData.padL - 6} y={macroChartData.yAt(v) + 4} textAnchor="end" fontSize="10" fill="#86847C">
                      {Math.round(v * 100)}%
                    </text>
                  </g>
                ))}
                {macroChartData.scAreaPath && (
                  <path d={macroChartData.scAreaPath} fill={`url(#${breadthGradId})`} stroke="none" />
                )}
                <path d={macroChartData.mktPath} fill="none" stroke="#9C9588" strokeWidth="1.25" strokeDasharray="3,3" />
                <path d={macroChartData.scPath} fill="none" stroke="#1F6A6E" strokeWidth="2.1" />
                {macroChartData.scLast && breadthHoverIdx === null && (
                  <g pointerEvents="none">
                    <circle cx={macroChartData.scLast.x} cy={macroChartData.scLast.y} r="7.5" fill="#1F6A6E" fillOpacity="0.14" />
                    <circle cx={macroChartData.scLast.x} cy={macroChartData.scLast.y} r="4.5" fill="#1F6A6E" fillOpacity="0.22" />
                    <circle cx={macroChartData.scLast.x} cy={macroChartData.scLast.y} r="2.8" fill="#1F6A6E" stroke="#FFFFFF" strokeWidth="1.3" />
                  </g>
                )}
                {breadthHoverIdx !== null && macroChartData.hist[breadthHoverIdx] && (
                  <g>
                    <line
                      x1={macroChartData.xAt(breadthHoverIdx)}
                      x2={macroChartData.xAt(breadthHoverIdx)}
                      y1={macroChartData.padT}
                      y2={macroChartData.padT + macroChartData.ph}
                      stroke="#1F6A6E"
                      strokeDasharray="3,3"
                      strokeOpacity="0.45"
                    />
                    {typeof macroChartData.hist[breadthHoverIdx][1] === 'number' && Number.isFinite(macroChartData.hist[breadthHoverIdx][1]) && (
                      <circle
                        cx={macroChartData.xAt(breadthHoverIdx)}
                        cy={macroChartData.yAt(macroChartData.hist[breadthHoverIdx][1]!)}
                        r="4"
                        fill="#1F6A6E"
                        stroke="#FFFFFF"
                        strokeWidth="1.5"
                      />
                    )}
                  </g>
                )}
                <text x={macroChartData.padL} y={macroChartData.h - 6} fontSize="10" fill="#86847C">
                  {macroChartData.hist[0][0]}
                </text>
                <text x={macroChartData.w - macroChartData.padR} y={macroChartData.h - 6} textAnchor="end" fontSize="10" fill="#86847C">
                  {macroChartData.hist[macroChartData.hist.length - 1][0]}
                </text>
                <rect x={0} y={0} width={macroChartData.w} height={macroChartData.h} fill="transparent" />
              </svg>
              {activeBreadth && (
                <div className={`chart-tooltip tabular ${breadthHoverIdx !== null && breadthHoverIdx > macroChartData.hist.length * 0.55 ? 'dock-left' : ''}`}>
                  <div style={{ fontWeight: 700, marginBottom: 3 }}>{activeBreadth[0]}</div>
                  <div className="chart-tooltip-row">
                    <span>小盘宽度</span>
                    <strong>{fmtUnitPct(activeBreadth[1], 1)}</strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span>全市场宽度</span>
                    <strong>{fmtUnitPct(activeBreadth[2], 1)}</strong>
                  </div>
                  <div className="chart-tooltip-row">
                    <span>Schmitt-BH / 冰点</span>
                    <strong>
                      {activeBreadth[6] ? '开' : '关'} / {activeBreadth[8] ? '触发' : '待机'}
                      {activeBreadth[7] ? ' (黑窗)' : ''}
                    </strong>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </SectionCard>

      <div className="p48-two-col">
        <OrderTicketsCard
          inputId="p63-cap-input"
          capitalInput={capitalInput}
          step={activeGroup.id === 'standard' ? 10000 : 1000}
          onCapitalChange={setCapitalInput}
          tickets={orderTickets}
          copied={copied}
          onCopy={handleCopy}
        />

        <SegmentAndYearsCard
          devCagrPct={strat.metrics.dev.cagr_pct}
          devMddPct={strat.metrics.dev.mdd_pct}
          devExtra={`PF ${fmtNum(strat.metrics.trades_dev?.profit_factor, 2)} · 胜率 ${fmtNum(strat.metrics.trades_dev?.win_rate_pct, 1)}%`}
          refCagrPct={strat.metrics.ref.cagr_pct}
          refMddPct={strat.metrics.ref.mdd_pct}
          refExtra={`PF ${fmtNum(strat.metrics.trades_ref?.profit_factor, 2)} · 胜率 ${fmtNum(strat.metrics.trades_ref?.win_rate_pct, 1)}%`}
          yearlyRetPct={strat.yearly_ret_pct}
        />
      </div>

      <SectionCard
        title="个股 K 线图与买卖点回放"
        desc="点击任意持仓、明日候选或历史交易行，查看 K 线、MA20、成交量与 B/S 买卖点"
        withRule
        controls={
          <div className="m3-explorer-controls">
            <div className="tier-segment">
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
                历史交易 (近 {strat.trades.length} / 共 {strat.trades_total_count})
              </button>
            </div>
          </div>
        }
      >
        {activeMarker && (
          <StockKlineChart
            bars={klines?.[activeKlineKey] || []}
            marker={activeMarker}
            stopPctLabel={stopPctLabel}
          />
        )}

        <div className="table-scroll-hint">← 左右滑动查看完整表格 →</div>
        <div className="table-scroll-wrap">
          {viewMode === 'live' ? (
            strat.held_stocks.length === 0 && strat.action.queued_buys.length === 0 ? (
              <div className="board-empty-state">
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
                    const hasKline = hasKlineFor(kk);
                    return (
                      <tr
                        key={kk}
                        className={!hasKline ? 'm3-row-no-kline' : activeKlineKey === kk ? 'm3-row-selected' : ''}
                        onClick={hasKline ? () => setSelectedKlineKey(kk) : undefined}
                        title={hasKline ? undefined : '暂无缓存 K 线数据，仅保留文字记录'}
                      >
                        <td>
                          <span className={`leg-tag ${q.sleeve === 'PANIC' ? 'is-panic' : 'is-buy'}`}>
                            {q.sleeve === 'PANIC' ? '冰点买入' : '趋势买入'}
                          </span>
                        </td>
                        <td>
                          <strong>{q.name}</strong> <span className="muted">{q.symbol.slice(3)}</span>
                          {!hasKline && <span className="kline-record-pill">仅记录</span>}
                        </td>
                        <td>{q.signal_date}</td>
                        <td>昨收 ¥{q.close.toFixed(2)}</td>
                        <td>{q.pv_corr.toFixed(2)}</td>
                        <td>—</td>
                        <td>—</td>
                        <td>
                          <span>次日开盘整手买入</span>
                          <GuardrailBadges guardrail={data.stock_guardrails?.[q.symbol]} compact />
                        </td>
                      </tr>
                    );
                  })}
                  {strat.held_stocks.map((h) => {
                    const hasKline = hasKlineFor(h.kline_key);
                    return (
                    <tr
                      key={h.kline_key}
                      className={!hasKline ? 'm3-row-no-kline' : activeKlineKey === h.kline_key ? 'm3-row-selected' : ''}
                      onClick={hasKline ? () => setSelectedKlineKey(h.kline_key) : undefined}
                      title={hasKline ? undefined : '暂无缓存 K 线数据，仅保留文字记录'}
                    >
                      <td>
                        <span className={`leg-tag ${h.sleeve === 'PANIC' ? 'is-panic' : 'is-hold'}`}>
                          {h.sleeve === 'PANIC' ? '冰点持仓' : '迟滞持仓'}
                        </span>
                      </td>
                      <td>
                        <strong>{h.name}</strong> <span className="muted">{h.symbol.slice(3)}</span>
                        {!hasKline && <span className="kline-record-pill">仅记录</span>}
                      </td>
                      <td>{h.entry_date}</td>
                      <td>
                        ¥{h.entry_px.toFixed(2)} → ¥{h.current_px.toFixed(2)}
                      </td>
                      <td>{h.entry_pv_corr.toFixed(2)}</td>
                      <td>{h.hold_days}天</td>
                      <td className={h.unrealized_ret_pct >= 0 ? 'up' : 'down'}>
                        <strong>{fmtSignedPct(h.unrealized_ret_pct)}</strong>
                      </td>
                      <td>
                        <span>
                          {h.queued_sell_reason
                            ? `明日卖出(${REASON_SHORT[h.queued_sell_reason] || h.queued_sell_reason})`
                            : h.sleeve === 'PANIC'
                              ? '冰点待宽度60%收割'
                              : '迟滞持有'}
                        </span>
                        <GuardrailBadges guardrail={data.stock_guardrails?.[h.symbol]} compact />
                      </td>
                    </tr>
                    );
                  })}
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
                {visibleTrades.slice(0, 60).map((t) => {
                  const hasKline = hasKlineFor(t.kline_key);
                  return (
                  <tr
                    key={t.kline_key}
                    className={!hasKline ? 'm3-row-no-kline' : activeKlineKey === t.kline_key ? 'm3-row-selected' : ''}
                    onClick={hasKline ? () => setSelectedKlineKey(t.kline_key) : undefined}
                    title={hasKline ? undefined : '暂无缓存 K 线数据，仅保留文字记录'}
                  >
                    <td>
                      <strong>{t.name}</strong> <span className="muted">{t.symbol.slice(3)}</span>
                      {!hasKline && <span className="kline-record-pill">仅记录</span>}
                    </td>
                    <td>{t.entry_date}</td>
                    <td>{t.exit_date}</td>
                    <td>
                      ¥{t.entry_px.toFixed(2)} → ¥{t.exit_px.toFixed(2)}
                    </td>
                    <td>{t.hold_days}天</td>
                    <td className={t.net_ret_pct >= 0 ? 'up' : 'down'}>
                      <strong>{fmtSignedPct(t.net_ret_pct)}</strong>
                    </td>
                    <td>{REASON_SHORT[t.reason] || t.reason}</td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </SectionCard>
    </div>
  );
}
