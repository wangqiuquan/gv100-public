import { useEffect, useMemo, useState } from 'react';
import type { M3KlineMap, M3SnapshotData } from '../m3Types';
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
  copyOrderTickets,
  countPositiveYears,
  fmtSignedPct,
  normalizeStopPct,
  resolveBoardPeriodReturns,
  type BoardRangeKey,
  type GateTelemetryItem,
  type OrderTicketItem,
} from './StrategyBoardPrimitives';

interface Props {
  data: M3SnapshotData;
  klines: M3KlineMap | null;
  initialStrategyId?: string;
}

const REASON_SHORT: Record<string, string> = {
  BREADTH_NORM: '宽度修复',
  THESIS_INVALID: '基本面证伪',
  CATASTROPHIC_STOP: '极端熔断',
  MAX_HOLD: '35日到期',
  DELIST: '退市清算',
};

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
  const [rangeKey, setRangeKey] = useState<BoardRangeKey>('all');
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
  const latestBreadthPct = data.breadth.latest_pct_above_ma20 * 100;
  const buyThresholdPct = Math.round((data.breadth.buy_threshold ?? 0.12) * 100);
  const harvestThresholdPct = Math.round((data.breadth.harvest_threshold ?? 0.6) * 100);
  const releaseDate = strat.release_date || data.meta.release_date;
  const frozenShort = (data.meta.frozen_backtest_end || '').slice(5);
  const maxSlots = strat.max_slots || activeGroup.max_slots || 10;
  const stopPctLabel = normalizeStopPct(
    strat.catastrophic_stop_pct,
    strat.group === 'standard' || !strat.group ? 25 : 20,
  );
  const stratPosYears = countPositiveYears(strat.yearly_ret_pct);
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
    const nextS = data.strategies[nextGrp.default_strategy_id];
    setViewMode(nextS && (nextS.held_stocks.length > 0 || nextS.action.queued_buys.length > 0) ? 'live' : 'history');
  };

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
            statusLabel: '持仓中',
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
            statusLabel: '明日计划买入',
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
          statusLabel: '持仓中',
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
          statusLabel: '明日计划买入',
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
        const reasonText = reasonLabel(s.reason);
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
        items.push({
          id: `buy-${q.symbol}`,
          title: q.name,
          code: q.symbol.slice(3),
          legLabel: '冰点买入',
          legTone: 'panic',
          ticketTone: 'buy',
          main: !hasPx ? '暂无有效价格' : shares > 0 ? `买入 ${shares} 股` : '预算不足 1 手',
          meta: !hasPx
            ? `单槽目标 ¥${Math.round(slot).toLocaleString()} · 请以盘中报价整手换算`
            : shares > 0
              ? `昨收 ¥${q.close.toFixed(2)} · 单槽目标 ¥${Math.round(slot).toLocaleString()} · 约 ¥${Math.round(shares * q.close).toLocaleString()}`
              : `1手约 ¥${Math.round(q.close * 100).toLocaleString()} · 单槽目标 ¥${Math.round(slot).toLocaleString()}`,
          guardrail: data.stock_guardrails?.[q.symbol],
          copyLine: !hasPx
            ? `${q.name}(${q.symbol.slice(3)}) 暂无有效价格 (单槽目标 ¥${Math.round(slot).toLocaleString()})`
            : shares > 0
              ? `${q.name}(${q.symbol.slice(3)}) 买入 ${shares} 股 @≈¥${q.close.toFixed(2)} (单槽目标 ¥${Math.round(slot).toLocaleString()})`
              : `${q.name}(${q.symbol.slice(3)}) ⚠ 预算不足1手（1手约 ¥${Math.round(q.close * 100).toLocaleString()}）`,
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
          legLabel: isSell ? '待卖出' : '持仓中',
          legTone: isSell ? 'panic' : 'hold',
          ticketTone: isSell ? 'sell' : undefined,
          main: !hasPx ? `${act}（暂无有效价格）` : shares > 0 ? `${act} ${shares} 股` : `${act}（预算不足1手）`,
          meta: `现价 ${hasPx ? `¥${h.current_px.toFixed(2)}` : '—'} · 持仓 ${h.hold_days} 天 · 浮盈亏 ${fmtSignedPct(h.unrealized_ret_pct)}`,
          guardrail: data.stock_guardrails?.[h.symbol],
          copyLine: !hasPx
            ? `${h.name}(${h.symbol.slice(3)}) ${act} (暂无有效价格)`
            : shares > 0
              ? `${h.name}(${h.symbol.slice(3)}) ${act} ${shares} 股 (现价 ¥${h.current_px.toFixed(2)})`
              : `${h.name}(${h.symbol.slice(3)}) ${act} (现价 ¥${h.current_px.toFixed(2)} · 预算不足1手)`,
        };
      });
    }

    return buildDefensiveEtfTickets({
      capital,
      targetWeights: strat.target_weights,
      etfLatestPrices: data.etf_latest_prices,
    });
  }, [strat, capital, maxSlots, data.etf_latest_prices, data.stock_guardrails, stopPctLabel]);

  const handleCopy = () => {
    copyOrderTickets(strat.title, data.meta.latest_trade_date, strat.action.label, capital, orderTickets, () => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  };

  const gateItems: GateTelemetryItem[] = [
    {
      label: '全主板站上 MA20 宽度',
      value: `${latestBreadthPct.toFixed(1)}%`,
      rule: `冰点 ≤${buyThresholdPct}% · 修复 ≥${harvestThresholdPct}%`,
      status: latestBreadthPct <= buyThresholdPct ? 'warn' : latestBreadthPct >= harvestThresholdPct ? 'ok' : 'idle',
      statusText:
        latestBreadthPct <= buyThresholdPct ? '冰点' : latestBreadthPct >= harvestThresholdPct ? '修复区' : '常态',
    },
    {
      label: '当日等权涨跌',
      value: fmtSignedPct(data.breadth.latest_ew_ret_1d_pct),
      rule: `活跃主板样本 ${data.meta.active_stock_count} 只`,
      status: data.breadth.latest_ew_ret_1d_pct > 0 ? 'ok' : data.breadth.latest_ew_ret_1d_pct < -2 ? 'warn' : 'idle',
      statusText: data.breadth.latest_ew_ret_1d_pct >= 0 ? '走强' : '回落',
    },
    {
      label: '止损 / 到期规则',
      value: `-${stopPctLabel}% / 35日`,
      rule: `槽位 ${maxSlots} 只 · ${(strat.min_commission ?? 5) === 0 ? '免最低5元佣金' : '标准万2.5最低5元'}`,
      status: 'ok',
      statusText: '已锁定',
    },
    {
      label: '战役胜率（全周期）',
      value: `${fmtNum(strat.metrics.campaigns_full?.campaign_wr_pct, 1)}%`,
      rule: `${strat.metrics.campaigns_full?.campaigns ?? 0} 波战役 · 单股胜率 ${fmtNum(strat.metrics.trades_full?.win_rate_pct, 1)}%`,
      status: (strat.metrics.campaigns_full?.campaign_wr_pct ?? 0) >= 60 ? 'ok' : 'idle',
      statusText: '历史统计',
    },
  ];

  const actionBox = buildActionSummaryText(
    strat.action.queued_sells.length,
    strat.action.queued_buys.length,
    strat.held_stocks.length,
    strat.target_weights,
  );
  const heroTone =
    strat.action.code === 'ENTER_M3_PANIC'
      ? 'entry'
      : strat.action.code === 'EXIT_TO_DEFENSIVE'
        ? 'exit'
        : 'default';

  const tierHint =
    activeGroup.id === 'standard'
      ? '标准版 10 槽（空窗期 511010/518880/513100）'
      : `小资金 ${activeGroup.max_slots} 槽（免最低5元 · 空窗期 511220 城投债一手约 ¥${Math.round((data.etf_latest_prices?.USHJ511220?.close || 10.1) * 100)}）`;

  return (
    <div className="editorial-board" data-accent="m3">
      <BoardHero
        stateTone={heroTone}
        kickerPill="M3 / S14 · 冰点狙击"
        kickerNote={`当前策略 ${stratPosYears.label} · 冰点 ≤${buyThresholdPct}% 介入 · ≥${harvestThresholdPct}% 收割`}
        kickerMeta={`样本 ${data.meta.active_stock_count} 股`}
        eyebrow={`纯沪深主板 · ${maxSlots}槽冰点狙击 · ${(strat.min_commission ?? 5) === 0 ? '免最低5元佣金' : '标准万2.5最低5元'} · -${stopPctLabel}%熔断 · 发布日 ${releaseDate}`}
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
        title="冰点宽度温度计"
        desc={`当前全主板站上 MA20 占比 ${latestBreadthPct.toFixed(1)}%（冰点买入线 ${buyThresholdPct}% · 修复收割线 ${harvestThresholdPct}%）`}
        withRule
      >
        <div className="m3-thermo-wrap" style={{ marginTop: 0 }}>
          <div className="m3-thermo-track">
            <div className="m3-thermo-zone buy" style={{ width: `${buyThresholdPct}%` }} />
            <div
              className="m3-thermo-zone neutral"
              style={{ left: `${buyThresholdPct}%`, width: `${Math.max(0, harvestThresholdPct - buyThresholdPct)}%` }}
            />
            <div
              className="m3-thermo-zone harvest"
              style={{ left: `${harvestThresholdPct}%`, width: `${Math.max(0, 100 - harvestThresholdPct)}%` }}
            />
            <div className="m3-thermo-pin" style={{ left: `${Math.max(1, Math.min(99, latestBreadthPct))}%` }} />
          </div>
          <div className="m3-thermo-ticks tabular">
            <span>0%</span>
            <span className="t-buy">{buyThresholdPct}% 冰点买入线</span>
            <span className="t-harv">{harvestThresholdPct}% 修复收割线</span>
            <span>100%</span>
          </div>
        </div>
      </SectionCard>

      <SectionCard
        title="切换资金档位与防守变体"
        desc={`小资金档采用 S14 免最低 5 元佣金与城投债底仓；标准版采用 10 槽 M3 与多资产防守底仓（年化/回撤KPI截至冻结日 ${data.meta.frozen_backtest_end}）`}
        withRule
      >
        {groups.length > 1 && (
          <TierSelector
            groups={groups}
            activeGroupId={groupId}
            onSelectGroup={handleSelectGroup}
            hint={tierHint}
            ariaLabel="资金体量分组切换"
          />
        )}
        <div className="variant-grid">
          {activeGroup.strategy_ids.map((sid) => {
            const s = data.strategies[sid];
            if (!s) return null;
            const sr = resolveBoardPeriodReturns(s.period_returns, s.curve, s.latest_daily_return);
            return (
              <VariantCard
                key={sid}
                active={sid === strat.id}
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
                foot={`战役WR ${fmtNum(s.metrics.campaigns_full?.campaign_wr_pct, 1)}% · 单股WR ${fmtNum(s.metrics.trades_full?.win_rate_pct, 1)}% · 2x滑点 ${fmtSignedPct(s.metrics.full?.slip_2x_cagr_pct)}`}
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
          benchLabel="纯防守底仓基准"
          releaseDate={releaseDate}
          rangeKey={rangeKey}
          accentColor="#9A642E"
          cashColor="#2D5A46"
          benchColor="#9C9588"
          forwardFill="rgba(154, 100, 46, 0.065)"
          ariaLabel="M3 区间收益率曲线"
          resetKey={strat.id}
        />
      </SectionCard>

      <div className="p48-two-col">
        <OrderTicketsCard
          inputId="m3-cap-input"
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
        desc="点击下方任意持仓、明日候选或历史交易行，查看对应个股 K 线、MA20、成交量与 B/S 精确买卖点"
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
            stopPctLabel={stopPctLabel}
          />
        )}

        <div className="table-scroll-hint">← 左右滑动查看完整表格 →</div>
        <div className="table-scroll-wrap">
          {viewMode === 'live' ? (
            strat.held_stocks.length === 0 && strat.action.queued_buys.length === 0 ? (
              <div className="board-empty-state">
                当前无持仓个股与待买信号，策略正处于空窗期持有防守 ETF 底仓。切换「历史战役」可回看全部 {strat.trades.length} 笔历史个股 K 线买卖点。
              </div>
            ) : (
              <table className="data-table m3-trade-table">
                <thead>
                  <tr>
                    <th>状态</th>
                    <th>股票</th>
                    <th>日期</th>
                    <th>买价 / 现价</th>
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
                        <td>
                          <span className="leg-tag is-panic">明日买入</span>
                        </td>
                        <td>
                          <strong>{q.name}</strong> <span className="muted">{q.symbol.slice(3)}</span>
                        </td>
                        <td>{q.signal_date}</td>
                        <td>昨收 ¥{q.close.toFixed(2)}</td>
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
                        <span className="leg-tag is-hold">持仓中</span>
                      </td>
                      <td>
                        <strong>{h.name}</strong> <span className="muted">{h.symbol.slice(3)}</span>
                      </td>
                      <td>{h.entry_date}</td>
                      <td>
                        ¥{h.entry_px.toFixed(2)} → ¥{h.current_px.toFixed(2)}
                      </td>
                      <td>{h.hold_days} 天</td>
                      <td className={h.unrealized_ret_pct >= 0 ? 'up' : 'down'}>
                        <strong>{fmtSignedPct(h.unrealized_ret_pct)}</strong>
                      </td>
                      <td>
                        <span>
                          {h.queued_sell_reason
                            ? `明日卖出(${reasonLabel(h.queued_sell_reason)})`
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
                      <strong>{fmtSignedPct(t.net_ret_pct)}</strong>
                    </td>
                    <td>{reasonLabel(t.reason)}</td>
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
