import { useEffect, useMemo, useState } from 'react';
import type { M3KlineMap, P48SnapshotData } from '../p48Types';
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
  data: P48SnapshotData;
  klines: M3KlineMap | null;
  initialStrategyId?: string;
}

const REASON_SHORT: Record<string, string> = {
  VAL_TARGET_22: '估值修复+22%',
  B60_WARM_18: '宽度回暖+18%',
  THESIS_INVALID: '基本面证伪',
  CATASTROPHIC_STOP: '-16%熔断',
  MAX_HOLD: '到期退出',
  BREADTH_NORM: '冰点修复止盈',
  DELIST: '退市清算',
};

export function P48FortressBoard({ data, klines, initialStrategyId }: Props) {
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
  const stopPctLabel = normalizeStopPct(strat.catastrophic_stop_pct, 16);
  const maxSlots = strat.max_slots || activeGroup.max_slots;
  const stratPosYears = countPositiveYears(strat.yearly_ret_pct);
  const cashCurveSource = (strat.cash_baseline_id && data.cash_baselines?.[strat.cash_baseline_id]) || [];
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
    const nextS = data.strategies[nextGrp.default_strategy_id];
    setViewMode(nextS && (nextS.held_stocks.length > 0 || nextS.action.queued_buys.length > 0) ? 'live' : 'history');
  };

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
    const yAt = (v: number) => padT + (1 - v) * ph;
    const b20Path = buildSegmentedPath(hist, (r) => r[1], xAt, yAt);
    const b60Path = buildSegmentedPath(hist, (r) => r[3], xAt, yAt);
    return { w, h, padL, padR, padT, padB, pw, ph, xAt, yAt, hist, b20Path, b60Path };
  }, [macro.history]);

  const visibleTrades = useMemo(() => {
    const rev = [...strat.trades].reverse();
    if (selectedCampaignId === 'all') return rev;
    const camp = strat.campaigns.find((c) => String(c.id) === selectedCampaignId);
    if (!camp) return rev;
    return rev.filter((t) => t.entry_date >= camp.start_date && t.entry_date <= camp.end_date);
  }, [strat, selectedCampaignId]);

  const activeEntry = useMemo<{ key: string; marker: KlineTradeMarker } | null>(() => {
    if (selectedKlineKey) {
      const h = strat.held_stocks.find((x) => x.kline_key === selectedKlineKey);
      if (h) {
        return {
          key: h.kline_key,
          marker: {
            symbol: h.symbol,
            name: h.name,
            statusLabel: h.entry_leg === 'S14_1B' ? '持仓中(S14冰点腿)' : '持仓中(P48低波腿)',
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
            statusLabel: q.entry_leg === 'S14_1B' ? '明日买入(S14)' : '明日买入(P48)',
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
          statusLabel: h.entry_leg === 'S14_1B' ? '持仓中(S14冰点腿)' : '持仓中(P48低波腿)',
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
          statusLabel: q.entry_leg === 'S14_1B' ? '明日买入(S14)' : '明日买入(P48)',
          entryDate: data.meta.latest_trade_date,
          entryPx: q.close,
          signalDate: q.signal_date,
        },
      };
    }
    if (visibleTrades.length > 0) {
      const tr = visibleTrades[0];
      return {
        key: tr.kline_key,
        marker: {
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
      for (const q of strat.action.queued_buys) {
        const hasPx = typeof q.close === 'number' && Number.isFinite(q.close) && q.close > 0;
        const shares = hasPx ? Math.floor(slot / (q.close * 100)) * 100 : 0;
        const isS14 = q.entry_leg === 'S14_1B';
        const tag = isS14 ? '[S14冰点]' : '[P48低波]';
        items.push({
          id: `buy-${q.symbol}`,
          title: q.name,
          code: q.symbol.slice(3),
          legLabel: isS14 ? 'S14冰点' : 'P48低波',
          legTone: isS14 ? 'panic' : 'buy',
          ticketTone: 'buy',
          main: !hasPx ? '暂无有效价格' : shares > 0 ? `买入 ${shares} 股` : '预算不足 1 手',
          meta: !hasPx
            ? `单槽目标 ¥${Math.round(slot).toLocaleString()} · 请以盘中报价整手换算`
            : shares > 0
              ? `昨收 ¥${q.close.toFixed(2)} · 单槽目标 ¥${Math.round(slot).toLocaleString()} · 约 ¥${Math.round(shares * q.close).toLocaleString()}`
              : `1手约 ¥${Math.round(q.close * 100).toLocaleString()} · 单槽目标 ¥${Math.round(slot).toLocaleString()}`,
          guardrail: data.stock_guardrails?.[q.symbol],
          copyLine: !hasPx
            ? `${tag} ${q.name}(${q.symbol.slice(3)}) 暂无有效价格 (单槽目标 ¥${Math.round(slot).toLocaleString()})`
            : shares > 0
              ? `${tag} ${q.name}(${q.symbol.slice(3)}) 买入 ${shares} 股 @≈¥${q.close.toFixed(2)} (单槽目标 ¥${Math.round(slot).toLocaleString()})`
              : `${tag} ${q.name}(${q.symbol.slice(3)}) ⚠ 预算不足1手（1手约 ¥${Math.round(q.close * 100).toLocaleString()}）`,
        });
      }
      return items;
    }

    if (strat.held_stocks.length > 0) {
      return strat.held_stocks.map((h) => {
        const hasPx = typeof h.current_px === 'number' && Number.isFinite(h.current_px) && h.current_px > 0;
        const shares = hasPx ? Math.floor(slot / (h.current_px * 100)) * 100 : 0;
        const isS14 = h.entry_leg === 'S14_1B';
        const isSell = Boolean(h.queued_sell_reason);
        const act = isSell ? '明日卖出' : '继续持有';
        const tag = isS14 ? '[S14]' : '[P48]';
        return {
          id: `hold-${h.symbol}`,
          title: h.name,
          code: h.symbol.slice(3),
          legLabel: isS14 ? 'S14冰点' : 'P48低波',
          legTone: isS14 ? 'panic' : 'hold',
          ticketTone: isSell ? 'sell' : undefined,
          main: !hasPx ? `${act}（暂无有效价格）` : shares > 0 ? `${act} ${shares} 股` : `${act}（预算不足1手）`,
          meta: `现价 ${hasPx ? `¥${h.current_px.toFixed(2)}` : '—'} · 股息率 ${fmtUnitPct(h.entry_div, 2)} · 浮盈亏 ${fmtSignedPct(h.unrealized_ret_pct)}`,
          guardrail: data.stock_guardrails?.[h.symbol],
          copyLine: !hasPx
            ? `${tag} ${h.name}(${h.symbol.slice(3)}) ${act} (暂无有效价格)`
            : shares > 0
              ? `${tag} ${h.name}(${h.symbol.slice(3)}) ${act} ${shares} 股 (现价 ¥${h.current_px.toFixed(2)})`
              : `${tag} ${h.name}(${h.symbol.slice(3)}) ${act} (现价 ¥${h.current_px.toFixed(2)} · 预算不足1手)`,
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
      label: '站上 MA20 宽度',
      value: `${(macro.latest_pct_above_ma20 * 100).toFixed(1)}%`,
      rule: '需 > 15%（避开冰点）',
      status: macro.gate_b20_ok ? 'ok' : 'warn',
      statusText: macro.gate_b20_ok ? '满足' : '冰点',
    },
    {
      label: '近 20 日最低宽度',
      value: `${(macro.latest_min_b20_20d * 100).toFixed(1)}%`,
      rule: '需 > 12%（避开余震）',
      status: macro.gate_min_b20_ok ? 'ok' : 'idle',
      statusText: macro.gate_min_b20_ok ? '满足' : '余震',
    },
    {
      label: '站上 MA60 宽度',
      value: `${(macro.latest_pct_above_ma60 * 100).toFixed(1)}%`,
      rule: '需 ≤ 40%（中期偏冷）',
      status: macro.gate_b60_ok ? 'ok' : 'idle',
      statusText: macro.gate_b60_ok ? '满足' : '偏热',
    },
    {
      label: '等权指数 / MA120',
      value: fmtNum(macro.latest_ew_ratio, 3),
      rule: '需 ≥ 0.90（趋势底线）',
      status: macro.gate_ew_trend_ok ? 'ok' : 'warn',
      statusText: macro.gate_ew_trend_ok ? '满足' : '跌破',
    },
  ];

  const actionBox = buildActionSummaryText(
    strat.action.queued_sells.length,
    strat.action.queued_buys.length,
    strat.held_stocks.length,
    strat.target_weights,
  );
  const heroTone =
    strat.action.code === 'ENTER_P48_FORTRESS' || strat.action.code === 'ENTER_S14_RELAY'
      ? 'entry'
      : strat.action.code === 'EXIT_P48_POSITIONS'
        ? 'exit'
        : 'default';

  return (
    <div className="editorial-board" data-accent="p48">
      <BoardHero
        stateTone={heroTone}
        kickerPill="Phase 48 · P48_1 低波股息堡垒"
        kickerNote={`当前策略 ${stratPosYears.label} · 与 M3 零开仓重叠（min_b20_20d > 12%）`}
        kickerMeta={macro.vs_m3_status}
        eyebrow={`纯沪深主板 · ${maxSlots}槽低波现金流股息 · ${(strat.min_commission ?? 0) === 0 ? '免最低5元佣金' : '标准万2.5最低5元'} · -${stopPctLabel}%止损 / 65日到期 · 发布日 ${releaseDate}`}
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
            sub: `累计 ${strat.metrics.trades_full?.round_trips ?? 0} 笔`,
          },
        ]}
        periodReturns={stratReturns}
        latestNav={strat.latest_nav}
      />

      <GateTelemetryStrip items={gateItems} />

      <SectionCard
        title="切换资金档位与空窗期防守配置"
        desc={
          strat.is_relay
            ? `同账户错峰接力：冰点期切入 S14_1B，非恐慌中冷切入 P48_1，空窗守城投债+黄金（年化/回撤KPI截至冻结日 ${data.meta.frozen_backtest_end}）`
            : `纯 P48_1 低波现金流股息堡垒（零开仓重叠），空窗期自动配置防守 ETF 底仓（年化/回撤KPI截至冻结日 ${data.meta.frozen_backtest_end}）`
        }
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
            const legInfo =
              s.is_relay && s.leg_trade_counts
                ? ` (P48:${s.leg_trade_counts.P48_1 ?? 0} / S14:${s.leg_trade_counts.S14_1B ?? 0})`
                : '';
            return (
              <VariantCard
                key={sid}
                active={s.id === strat.id}
                onClick={() => {
                  setStratId(sid);
                  setSelectedKlineKey('');
                  setSelectedCampaignId('all');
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
                foot={`笔数 ${s.metrics.trades_full?.round_trips ?? 0}${legInfo} · 持仓 ${s.held_stocks.length} 只 · 2x滑点 ${fmtSignedPct(s.metrics.full?.slip_2x_cagr_pct)}`}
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
          accentColor="#36516D"
          cashColor="#C96442"
          benchColor="#9C9588"
          forwardFill="rgba(54, 81, 109, 0.065)"
          ariaLabel={`${strat.title} 区间收益率曲线`}
          resetKey={strat.id}
        />

        {macroChartData && (
          <div style={{ marginTop: 18 }}>
            <div className="board-legend-row" style={{ marginBottom: 8 }}>
              <span className="card-desc">
                近 120 交易日宽度监控：<strong>石板蓝 = 站上 MA60（≤40% 中冷区）</strong>，<strong>陶土 = 站上 MA20（&gt;15% 非冰点）</strong>（悬停查看每日数值）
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
                <rect
                  x={macroChartData.padL}
                  y={macroChartData.yAt(0.4)}
                  width={macroChartData.pw}
                  height={macroChartData.yAt(0) - macroChartData.yAt(0.4)}
                  fill="rgba(54, 81, 109, 0.075)"
                />
                {[0, 0.12, 0.4, 0.72, 1].map((v) => (
                  <g key={v}>
                    <line
                      x1={macroChartData.padL}
                      x2={macroChartData.w - macroChartData.padR}
                      y1={macroChartData.yAt(v)}
                      y2={macroChartData.yAt(v)}
                      stroke={v === 0.4 ? '#36516D' : v === 0.12 ? '#B9382C' : 'rgba(20,20,19,0.07)'}
                      strokeDasharray={v === 0.4 || v === 0.12 ? '4,3' : '2,4'}
                    />
                    <text x={macroChartData.padL - 6} y={macroChartData.yAt(v) + 4} textAnchor="end" fontSize="10" fill="#86847C">
                      {Math.round(v * 100)}%
                    </text>
                  </g>
                ))}
                <path d={macroChartData.b20Path} fill="none" stroke="#C96442" strokeWidth="1.4" strokeOpacity="0.82" />
                <path d={macroChartData.b60Path} fill="none" stroke="#36516D" strokeWidth="2.1" />
                {breadthHoverIdx !== null && macroChartData.hist[breadthHoverIdx] && (
                  <g>
                    <line
                      x1={macroChartData.xAt(breadthHoverIdx)}
                      x2={macroChartData.xAt(breadthHoverIdx)}
                      y1={macroChartData.padT}
                      y2={macroChartData.padT + macroChartData.ph}
                      stroke="#36516D"
                      strokeDasharray="3,3"
                      strokeOpacity="0.45"
                    />
                    {typeof macroChartData.hist[breadthHoverIdx][1] === 'number' && Number.isFinite(macroChartData.hist[breadthHoverIdx][1]) && (
                      <circle
                        cx={macroChartData.xAt(breadthHoverIdx)}
                        cy={macroChartData.yAt(macroChartData.hist[breadthHoverIdx][1]!)}
                        r="3.4"
                        fill="#C96442"
                        stroke="#FFFFFF"
                        strokeWidth="1.3"
                      />
                    )}
                    {typeof macroChartData.hist[breadthHoverIdx][3] === 'number' && Number.isFinite(macroChartData.hist[breadthHoverIdx][3]) && (
                      <circle
                        cx={macroChartData.xAt(breadthHoverIdx)}
                        cy={macroChartData.yAt(macroChartData.hist[breadthHoverIdx][3]!)}
                        r="4"
                        fill="#36516D"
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
              {breadthHoverIdx !== null && macroChartData.hist[breadthHoverIdx] && (() => {
                const row = macroChartData.hist[breadthHoverIdx];
                const b20 = row[1];
                const bMin = row[2];
                const b60 = row[3];
                const dockLeft = breadthHoverIdx > macroChartData.hist.length * 0.55;
                const isCold =
                  typeof b20 === 'number' &&
                  typeof bMin === 'number' &&
                  typeof b60 === 'number' &&
                  b20 > 0.15 &&
                  bMin > 0.12 &&
                  b60 <= 0.4;
                return (
                  <div className={`chart-tooltip tabular ${dockLeft ? 'dock-left' : ''}`}>
                    <div style={{ fontWeight: 700, marginBottom: 3 }}>{row[0]}</div>
                    <div className="chart-tooltip-row">
                      <span>站上 MA60</span>
                      <strong style={{ color: typeof b60 === 'number' && b60 <= 0.4 ? '#9ED8BA' : '#FFF' }}>{fmtUnitPct(b60, 1)}</strong>
                    </div>
                    <div className="chart-tooltip-row">
                      <span>站上 MA20</span>
                      <strong>{fmtUnitPct(b20, 1)}</strong>
                    </div>
                    <div className="chart-tooltip-row">
                      <span>近20日最低</span>
                      <strong>{fmtUnitPct(bMin, 1)}</strong>
                    </div>
                    <div className="chart-tooltip-row">
                      <span>中冷区间</span>
                      <strong>{isCold ? '满足 ✓' : '未满足'}</strong>
                    </div>
                  </div>
                );
              })()}
            </div>
          </div>
        )}
      </SectionCard>

      <div className="p48-two-col">
        <OrderTicketsCard
          inputId="p48-cap-input"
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
        desc="点击任意持仓、明日候选或历史交易行，查看 K 线、MA20、成交量与 B/S 精确买卖点"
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
                    #{c.id} {c.start_date} → {c.end_date} ({fmtSignedPct(c.campaign_ret_pct, 1)})
                  </option>
                ))}
              </select>
            )}
          </div>
        }
      >
        {activeMarker && (
          <StockKlineChart
            bars={klines?.[activeKlineKey] || []}
            marker={activeMarker}
            stopPctLabel={activeMarker.statusLabel.includes('S14') ? 20 : stopPctLabel}
          />
        )}

        <div className="table-scroll-hint">← 左右滑动查看完整表格 →</div>
        <div className="table-scroll-wrap">
          {viewMode === 'live' ? (
            strat.held_stocks.length === 0 && strat.action.queued_buys.length === 0 ? (
              <div className="board-empty-state">
                当前无持仓个股与待买信号，策略正处于空窗期防守。切换「历史战役」可回看全部 {strat.trades.length} 笔历史个股 K 线买卖点。
              </div>
            ) : (
              <table className="data-table m3-trade-table">
                <thead>
                  <tr>
                    <th>来源腿</th>
                    <th>股票</th>
                    <th>日期</th>
                    <th>买价 / 现价</th>
                    <th>股息率</th>
                    <th>持仓</th>
                    <th>浮盈亏</th>
                    <th>状态 / 风控</th>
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
                        <td>
                          <span className={`leg-tag ${q.entry_leg === 'S14_1B' ? 'is-panic' : 'is-buy'}`}>
                            {q.entry_leg === 'S14_1B' ? 'S14冰点' : 'P48低波'}
                          </span>
                        </td>
                        <td>
                          <strong>{q.name}</strong> <span className="muted">{q.symbol.slice(3)}</span>
                        </td>
                        <td>{q.signal_date}</td>
                        <td>昨收 ¥{q.close.toFixed(2)}</td>
                        <td>{(q.div_yield * 100).toFixed(2)}%</td>
                        <td>—</td>
                        <td>—</td>
                        <td>
                          <span>次日开盘整手买入</span>
                          <GuardrailBadges guardrail={data.stock_guardrails?.[q.symbol]} compact />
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
                      <td>
                        <span className={`leg-tag ${h.entry_leg === 'S14_1B' ? 'is-panic' : 'is-hold'}`}>
                          {h.entry_leg === 'S14_1B' ? 'S14冰点' : 'P48低波'}
                        </span>
                      </td>
                      <td>
                        <strong>{h.name}</strong> <span className="muted">{h.symbol.slice(3)}</span>
                      </td>
                      <td>{h.entry_date}</td>
                      <td>
                        ¥{h.entry_px.toFixed(2)} → ¥{h.current_px.toFixed(2)}
                      </td>
                      <td>{(h.entry_div * 100).toFixed(2)}%</td>
                      <td>{h.hold_days}天</td>
                      <td className={h.unrealized_ret_pct >= 0 ? 'up' : 'down'}>
                        <strong>{fmtSignedPct(h.unrealized_ret_pct)}</strong>
                      </td>
                      <td>
                        <span>
                          {h.queued_sell_reason
                            ? `明日卖出(${REASON_SHORT[h.queued_sell_reason] || h.queued_sell_reason})`
                            : '持有待修复'}
                        </span>
                        <GuardrailBadges guardrail={data.stock_guardrails?.[h.symbol]} compact />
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
                      <span className={`leg-tag ${t.entry_leg === 'S14_1B' ? 'is-panic' : 'is-trend'}`}>
                        {t.entry_leg === 'S14_1B' ? 'S14冰点' : 'P48低波'}
                      </span>
                    </td>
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
                      <strong>{fmtSignedPct(t.net_ret_pct)}</strong>
                    </td>
                    <td>{REASON_SHORT[t.reason] || t.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </SectionCard>
    </div>
  );
}
