import { useMemo, useState } from 'react';
import type { BasisKey, PeriodReturns, SnapshotData, StrategyKey } from '../types';
import type { M3SnapshotData } from '../m3Types';
import type { P48SnapshotData } from '../p48Types';
import type { P59SnapshotData } from '../p59Types';
import type { P61SnapshotData } from '../p61Types';
import type { P63SnapshotData } from '../p63Types';
import { resolvePeriodReturns } from '../curveUtils';
import { fmtPct, retTone } from '../format';

interface Props {
  data: SnapshotData;
  m3Data: M3SnapshotData | null;
  m3Error: string;
  p48Data?: P48SnapshotData | null;
  p48Error?: string;
  p59Data?: P59SnapshotData | null;
  p59Error?: string;
  p61Data?: P61SnapshotData | null;
  p61Error?: string;
  p63Data?: P63SnapshotData | null;
  p63Error?: string;
  activeBasis: BasisKey;
  onSwitchBasis: (basis: BasisKey) => void;
  onJumpToStrategy: (tab: 'gv100' | 'focus' | 'm3' | 'p48' | 'p59' | 'p61' | 'p63', strategyId: string) => void;
}

type GroupFilter = 'all' | 'gv100' | 'focus' | 'm3' | 'p48' | 'p59' | 'p61' | 'p63';
type TierFilter = 'all' | 'small' | 'standard';
type SortKey = 'd1' | 'm1' | 'm3' | 'y1' | 'all' | 'mdd';

interface OverviewRow {
  uid: string;
  tab: 'gv100' | 'focus' | 'm3' | 'p48' | 'p59' | 'p61' | 'p63';
  strategyId: string;
  groupLabel: string;
  groupBadgeClass: string;
  tierKind: 'small' | 'standard' | 'etf';
  title: string;
  subtitle: string;
  latestDate: string;
  returns: PeriodReturns;
  mdd: number | null;
  holdingChip: string;
  actionLabel?: string;
  actionTone?: 'entry' | 'exit';
  changedToday: boolean;
}

const GV_META: Array<{
  stratKey: StrategyKey;
  curveKey: 'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50';
  title: string;
  shortTag: string;
}> = [
  { stratKey: 'R3_REGRESS_MOM', curveKey: 'R3', title: 'R3 25日回归动量', shortTag: '周检动量' },
  { stratKey: 'A3_FAST_EXIT', curveKey: 'A3', title: 'A3 成长快退', shortTag: '周进日退' },
  { stratKey: 'F5_DYN_DEFENSE', curveKey: 'F5', title: 'F5 双刹车·金纳债', shortTag: '综合防守·金纳债' },
  { stratKey: 'F3_CN_BG', curveKey: 'F3', title: 'F3 双刹车·纯国内债金', shortTag: '纯国内·70债30金' },
  { stratKey: 'B_5050_M', curveKey: 'M50', title: '50/50 月度再平衡', shortTag: '月度等权' },
  { stratKey: 'B_5050_Q', curveKey: 'Q50', title: '50/50 季度再平衡', shortTag: '季度等权' },
];

const SORT_OPTIONS: Array<{ key: SortKey; label: string }> = [
  { key: 'd1', label: '今日' },
  { key: 'm1', label: '近1月' },
  { key: 'm3', label: '近3月' },
  { key: 'y1', label: '近1年' },
  { key: 'all', label: '成立以来' },
  { key: 'mdd', label: '最大回撤' },
];

function shortM3GroupLabel(group?: string): string {
  if (group === 'small_10k') return '小资1万';
  if (group === 'small_5k') return '小资5千';
  return '标准10只';
}

function getSortValue(row: OverviewRow, key: SortKey): number | null {
  if (key === 'mdd') return row.mdd;
  return row.returns[key];
}

function fmtBreadthPct(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '—';
  // Values in snapshots may be 0..100 (e.g. 62.6) or 0..1 (e.g. 0.626)
  const pct = val <= 1.2 && val >= 0 ? val * 100 : val;
  return `${pct.toFixed(1)}%`;
}

export function DailyOverviewBoard({
  data,
  m3Data,
  m3Error,
  p48Data,
  p48Error,
  p59Data,
  p59Error,
  p61Data,
  p61Error,
  p63Data,
  p63Error,
  activeBasis,
  onSwitchBasis,
  onJumpToStrategy,
}: Props) {
  const [groupFilter, setGroupFilter] = useState<GroupFilter>('all');
  const [sortKey, setSortKey] = useState<SortKey>('d1');
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [onlyChanged, setOnlyChanged] = useState<boolean>(false);
  const [tierFilter, setTierFilter] = useState<TierFilter>('all');

  const gvPack = activeBasis === 'etf_basis' ? data.gv100.etf_basis : data.gv100.index_basis;

  const allRows = useMemo<OverviewRow[]>(() => {
    const rows: OverviewRow[] = [];

    // 1. GV100 (up to 6 strategies incl. A3, F5, F3)
    const gvCurve = gvPack.windows.full?.curve || [];
    for (const gm of GV_META) {
      if (gm.stratKey === 'A3_FAST_EXIT' && !gvPack.windows.full?.metrics?.A3_FAST_EXIT) continue;
      if (gm.stratKey === 'F5_DYN_DEFENSE' && !gvPack.windows.full?.metrics?.F5_DYN_DEFENSE) continue;
      if (gm.stratKey === 'F3_CN_BG' && !gvPack.windows.full?.metrics?.F3_CN_BG) continue;
      const seriesCurve = gvCurve.map((pt) => ({ d: pt.d, nav: pt[gm.curveKey] ?? NaN }));
      const returns = resolvePeriodReturns(gvPack.strategy_returns?.[gm.stratKey], seriesCurve);
      const mdd = gvPack.windows.full?.metrics?.[gm.stratKey]?.mdd ?? null;
      let holdingChip = '';
      let changedToday = false;
      let actionLabel: string | undefined;
      let actionTone: 'entry' | 'exit' = 'entry';
      if (gm.stratKey === 'R3_REGRESS_MOM') {
        const spot = activeBasis === 'etf_basis' ? data.etf_spot_prices?.[gvPack.live_signal.current_code as '159259' | '159263']?.close : undefined;
        holdingChip = `100% ${gvPack.live_signal.current_label}(${gvPack.live_signal.current_code})${spot ? ` ¥${spot.toFixed(3)}` : ''}`;
        changedToday = Boolean(gvPack.live_signal.signal_changed_today);
        if (changedToday) actionLabel = `切至 ${gvPack.live_signal.current_label}`;
      } else if (gm.stratKey === 'A3_FAST_EXIT' && gvPack.a3_live_signal) {
        const a3 = gvPack.a3_live_signal;
        const spot = activeBasis === 'etf_basis' ? data.etf_spot_prices?.[a3.current_code as '159259' | '159263']?.close : undefined;
        holdingChip = `100% ${a3.current_label}(${a3.current_code})${spot ? ` ¥${spot.toFixed(3)}` : ''}`;
        changedToday = Boolean(a3.signal_changed_today);
        if (changedToday) {
          actionLabel = `切至 ${a3.current_label}`;
          actionTone = a3.current_side === 'V' ? 'exit' : 'entry';
        }
      } else if (gm.stratKey === 'F5_DYN_DEFENSE' && gvPack.f5_live_signal) {
        const fs = gvPack.f5_live_signal;
        const cw = fs.current_weights;
        if (cw.length === 1) {
          const w0 = cw[0];
          const spot = activeBasis === 'etf_basis' ? data.spot_prices?.[w0.symbol]?.close : undefined;
          holdingChip = `100% ${w0.name}(${w0.code})${spot ? ` ¥${spot.toFixed(3)}` : ''}`;
        } else {
          holdingChip = cw.map((w) => `${Math.round(w.weight * 100)}% ${w.name.replace('ETF', '').replace('国泰', '')}(${w.code})`).join(' · ');
        }
        changedToday = Boolean(fs.signal_changed_today);
        if (changedToday) {
          const prevEqWeight = (fs.previous_weights ?? [])
            .filter((w) => ['159259', '159263', '480080', '480081'].includes(w.code))
            .reduce((sum, w) => sum + (Number.isFinite(w.weight) ? w.weight : 0), 0);
          actionLabel =
            fs.equity_weight < 0.99
              ? '触发风控调仓'
              : prevEqWeight >= 0.99
                ? `切至 ${fs.equity_side === 'G' ? '成长100' : '价值100'}`
                : '切回进攻满仓';
          actionTone = fs.equity_weight < 0.99 ? 'exit' : 'entry';
        }
      } else if (gm.stratKey === 'F3_CN_BG' && gvPack.f3_live_signal) {
        const fs = gvPack.f3_live_signal;
        const cw = fs.current_weights;
        if (cw.length === 1) {
          const w0 = cw[0];
          const spot = activeBasis === 'etf_basis' ? data.spot_prices?.[w0.symbol]?.close : undefined;
          holdingChip = `100% ${w0.name}(${w0.code})${spot ? ` ¥${spot.toFixed(3)}` : ''}`;
        } else {
          holdingChip = cw.map((w) => `${Math.round(w.weight * 100)}% ${w.name.replace('ETF', '').replace('国泰', '')}(${w.code})`).join(' · ');
        }
        changedToday = Boolean(fs.signal_changed_today);
        if (changedToday) {
          const prevEqWeight = (fs.previous_weights ?? [])
            .filter((w) => ['159259', '159263', '480080', '480081'].includes(w.code))
            .reduce((sum, w) => sum + (Number.isFinite(w.weight) ? w.weight : 0), 0);
          actionLabel =
            fs.equity_weight < 0.99
              ? '触发风控调仓'
              : prevEqWeight >= 0.99
                ? `切至 ${fs.equity_side === 'G' ? '成长100' : '价值100'}`
                : '切回进攻满仓';
          actionTone = fs.equity_weight < 0.99 ? 'exit' : 'entry';
        }
      } else if (gm.stratKey === 'B_5050_M') {
        holdingChip = `50/50 · 偏离 ${fmtPct(gvPack.rebalance_assistant.monthly_5050.drift_pct, 1)}`;
      } else {
        holdingChip = `50/50 · 偏离 ${fmtPct(gvPack.rebalance_assistant.quarterly_5050.drift_pct, 1)}`;
      }
      rows.push({
        uid: `gv100:${gm.stratKey}`,
        tab: 'gv100',
        strategyId: gm.stratKey,
        groupLabel: '成长×价值',
        groupBadgeClass: 'gv',
        tierKind: 'etf',
        title: gm.title,
        subtitle: `${activeBasis === 'etf_basis' ? 'ETF实盘' : '全收益指数'} · ${gm.shortTag}`,
        latestDate: gvPack.latest_date,
        returns,
        mdd,
        holdingChip,
        actionLabel,
        actionTone,
        changedToday,
      });
    }

    // 2. Focus (7 strategies)
    for (const s of data.focus_strategies) {
      const resolved = resolvePeriodReturns(s.period_returns, s.curve);
      const returns: PeriodReturns = {
        ...resolved,
        d1: resolved.d1 !== null ? resolved.d1 : (Number.isFinite(s.latest_daily_return) ? s.latest_daily_return : null),
      };
      const weightsSummary = s.current_weights
        .map((w) => {
          const pct = w.weight * 100;
          const pctText = Math.abs(pct - Math.round(pct)) < 0.05 ? `${Math.round(pct)}%` : `${pct.toFixed(0)}%`;
          return `${w.name} ${pctText}`;
        })
        .join(' / ');
      rows.push({
        uid: `focus:${s.id}`,
        tab: 'focus',
        strategyId: s.id,
        groupLabel: '实盘精选',
        groupBadgeClass: 'focus',
        tierKind: 'etf',
        title: s.title,
        subtitle: `${s.market_type === 'CN' ? '纯A股' : '中美'} · ${s.tag}`,
        latestDate: s.latest_date,
        returns,
        mdd: Number.isFinite(s.metrics_full?.mdd) ? s.metrics_full.mdd : null,
        holdingChip: weightsSummary || '空仓',
        actionLabel: s.changed_today ? '调仓信号' : undefined,
        actionTone: 'entry',
        changedToday: Boolean(s.changed_today),
      });
    }

    // 3. M3 / S14 (9 strategies)
    if (m3Data) {
      const orderedIds: string[] = [];
      if (m3Data.strategy_groups && m3Data.strategy_groups.length > 0) {
        for (const grp of m3Data.strategy_groups) {
          for (const sid of grp.strategy_ids) {
            if (!orderedIds.includes(sid) && m3Data.strategies[sid]) orderedIds.push(sid);
          }
        }
      }
      for (const sid of m3Data.selected_strategies) {
        if (!orderedIds.includes(sid) && m3Data.strategies[sid]) orderedIds.push(sid);
      }

      for (const sid of orderedIds) {
        const s = m3Data.strategies[sid];
        if (!s) continue;
        const mappedCurve = (s.curve || []).map(([d, nav]) => ({ d, nav }));
        const resolved = resolvePeriodReturns(s.period_returns, mappedCurve);
        const returns: PeriodReturns = {
          ...resolved,
          d1: resolved.d1 !== null ? resolved.d1 : (typeof s.latest_daily_return === 'number' && Number.isFinite(s.latest_daily_return) ? s.latest_daily_return : null),
        };
        const mdd = typeof s.metrics?.full?.mdd_pct === 'number' && Number.isFinite(s.metrics.full.mdd_pct)
          ? s.metrics.full.mdd_pct / 100
          : null;
        let holdingChip = s.action?.label || '持有中';
        if (s.held_stocks.length > 0) {
          holdingChip = `持仓 ${s.held_stocks.length}只`;
        } else if (s.action.queued_buys.length > 0) {
          holdingChip = `明日买 ${s.action.queued_buys.length}只`;
        } else if (Object.keys(s.target_weights || {}).length === 0) {
          holdingChip = '空窗纯现金';
        } else {
          holdingChip = '空窗防守ETF';
        }
        const isExit = s.action.code === 'EXIT_TO_DEFENSIVE';
        const changedToday = s.action.code === 'ENTER_M3_PANIC' || isExit;
        rows.push({
          uid: `m3:${sid}`,
          tab: 'm3',
          strategyId: sid,
          groupLabel: '冰点M3',
          groupBadgeClass: 'm3',
          tierKind: s.group === 'small_5k' || s.group === 'small_10k' ? 'small' : 'standard',
          title: s.title,
          subtitle: `${shortM3GroupLabel(s.group)} · ${s.badge}`,
          latestDate: m3Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
          actionLabel: changedToday ? s.action.label : undefined,
          actionTone: isExit ? 'exit' : 'entry',
          changedToday,
        });
      }
    }

    // 4. P48_1 low-vol dividend fortress (6 strategies)
    if (p48Data) {
      for (const sid of p48Data.selected_strategies) {
        const s = p48Data.strategies[sid];
        if (!s) continue;
        const mappedCurve = (s.curve || []).map(([d, nav]) => ({ d, nav }));
        const resolved = resolvePeriodReturns(s.period_returns, mappedCurve);
        const returns: PeriodReturns = {
          ...resolved,
          d1: resolved.d1 !== null ? resolved.d1 : (typeof s.latest_daily_return === 'number' && Number.isFinite(s.latest_daily_return) ? s.latest_daily_return : null),
        };
        const mdd = typeof s.metrics?.full?.mdd_pct === 'number' && Number.isFinite(s.metrics.full.mdd_pct)
          ? s.metrics.full.mdd_pct / 100
          : null;
        let holdingChip = s.action?.label || '持有中';
        if (s.held_stocks.length > 0) {
          holdingChip = `持仓 ${s.held_stocks.length}只`;
        } else if (s.action.queued_buys.length > 0) {
          holdingChip = `明日买 ${s.action.queued_buys.length}只`;
        } else if (Object.keys(s.target_weights || {}).length === 0) {
          holdingChip = '空窗纯现金';
        } else {
          holdingChip = '空窗防守ETF';
        }
        const isExit = s.action.code === 'EXIT_P48_POSITIONS';
        const changedToday = s.action.code === 'ENTER_P48_FORTRESS' || s.action.code === 'ENTER_S14_RELAY' || isExit;
        rows.push({
          uid: `p48:${sid}`,
          tab: 'p48',
          strategyId: sid,
          groupLabel: '低波P48',
          groupBadgeClass: 'p48',
          tierKind: s.group === 'small_10k' ? 'small' : 'standard',
          title: s.title,
          subtitle: `${s.group === 'small_10k' ? '1万2槽' : '标准8槽'} · ${s.badge}`,
          latestDate: p48Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
          actionLabel: changedToday ? s.action.label : undefined,
          actionTone: isExit ? 'exit' : 'entry',
          changedToday,
        });
      }
    }

    // 5. Phase 59 Schmitt-bridge hysteresis rotation (9 strategies)
    if (p59Data) {
      for (const sid of p59Data.selected_strategies) {
        const s = p59Data.strategies[sid];
        if (!s) continue;
        const mappedCurve = (s.curve || []).map(([d, nav]) => ({ d, nav }));
        const resolved = resolvePeriodReturns(s.period_returns, mappedCurve);
        const returns: PeriodReturns = {
          ...resolved,
          d1: resolved.d1 !== null ? resolved.d1 : (typeof s.latest_daily_return === 'number' && Number.isFinite(s.latest_daily_return) ? s.latest_daily_return : null),
        };
        const mdd = typeof s.metrics?.full?.mdd_pct === 'number' && Number.isFinite(s.metrics.full.mdd_pct)
          ? s.metrics.full.mdd_pct / 100
          : null;
        let holdingChip = s.action?.label || '持有中';
        if (s.held_stocks.length > 0) {
          holdingChip = `持仓 ${s.held_stocks.length}只`;
        } else if (s.action.queued_buys.length > 0) {
          holdingChip = `明日买 ${s.action.queued_buys.length}只`;
        } else if (Object.keys(s.target_weights || {}).length === 0) {
          holdingChip = '空窗纯现金';
        } else {
          holdingChip = '空窗防守ETF';
        }
        const isExit = s.action.code === 'EXIT_P59_POSITIONS';
        const changedToday = s.action.code === 'ENTER_P59_BASKET' || s.action.code === 'ROTATE_P59_BASKET' || isExit;
        const tierTxt = s.group === 'small_5k' ? '5千1槽' : s.group === 'small_10k' ? '1万2槽' : '标准8槽';
        rows.push({
          uid: `p59:${sid}`,
          tab: 'p59',
          strategyId: sid,
          groupLabel: '施密特P59',
          groupBadgeClass: 'p59',
          tierKind: s.group === 'small_5k' || s.group === 'small_10k' ? 'small' : 'standard',
          title: s.title,
          subtitle: `${tierTxt} · ${s.badge}`,
          latestDate: p59Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
          actionLabel: changedToday ? s.action.label : undefined,
          actionTone: isExit ? 'exit' : 'entry',
          changedToday,
        });
      }
    }

    // 6. Phase 61 OCF-Yield/SUE State-A + M3 Relay (9 strategies)
    if (p61Data) {
      for (const sid of p61Data.selected_strategies) {
        const s = p61Data.strategies[sid];
        if (!s) continue;
        const mappedCurve = (s.curve || []).map(([d, nav]) => ({ d, nav }));
        const resolved = resolvePeriodReturns(s.period_returns, mappedCurve);
        const returns: PeriodReturns = {
          ...resolved,
          d1: resolved.d1 !== null ? resolved.d1 : (typeof s.latest_daily_return === 'number' && Number.isFinite(s.latest_daily_return) ? s.latest_daily_return : null),
        };
        const mdd = typeof s.metrics?.full?.mdd_pct === 'number' && Number.isFinite(s.metrics.full.mdd_pct)
          ? s.metrics.full.mdd_pct / 100
          : null;
        let holdingChip = s.action?.label || '持有中';
        if (s.held_stocks.length > 0) {
          holdingChip = `持仓 ${s.held_stocks.length}只`;
        } else if (s.action.queued_buys.length > 0) {
          holdingChip = `明日买 ${s.action.queued_buys.length}只`;
        } else if (Object.keys(s.target_weights || {}).length === 0) {
          holdingChip = '空窗纯现金';
        } else {
          holdingChip = '空窗防守ETF';
        }
        const isExit = s.action.code === 'EXIT_P61_POSITIONS';
        const changedToday =
          s.action.code === 'ENTER_P61_TREND' ||
          s.action.code === 'ENTER_P61_PANIC' ||
          s.action.code === 'ROTATE_P61_BASKET' ||
          isExit;
        const tierTxt = s.group === 'small_5k' ? '5千1槽' : s.group === 'small_10k' ? '1万2槽' : '标准8槽';
        rows.push({
          uid: `p61:${sid}`,
          tab: 'p61',
          strategyId: sid,
          groupLabel: '接力P61',
          groupBadgeClass: 'p61',
          tierKind: s.group === 'small_5k' || s.group === 'small_10k' ? 'small' : 'standard',
          title: s.title,
          subtitle: `${tierTxt} · ${s.badge}`,
          latestDate: p61Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
          actionLabel: changedToday ? s.action.label : undefined,
          actionTone: isExit ? 'exit' : 'entry',
          changedToday,
        });
      }
    }

    // 7. Phase 63 (P63_2) Schmitt Breadth-Handoff + M3 Relay (9 strategies)
    if (p63Data) {
      for (const sid of p63Data.selected_strategies) {
        const s = p63Data.strategies[sid];
        if (!s) continue;
        const mappedCurve = (s.curve || []).map(([d, nav]) => ({ d, nav }));
        const resolved = resolvePeriodReturns(s.period_returns, mappedCurve);
        const returns: PeriodReturns = {
          ...resolved,
          d1: resolved.d1 !== null ? resolved.d1 : (typeof s.latest_daily_return === 'number' && Number.isFinite(s.latest_daily_return) ? s.latest_daily_return : null),
        };
        const mdd = typeof s.metrics?.full?.mdd_pct === 'number' && Number.isFinite(s.metrics.full.mdd_pct)
          ? s.metrics.full.mdd_pct / 100
          : null;
        let holdingChip = s.action?.label || '持有中';
        if (s.held_stocks.length > 0) {
          holdingChip = `持仓 ${s.held_stocks.length}只`;
        } else if (s.action.queued_buys.length > 0) {
          holdingChip = `明日买 ${s.action.queued_buys.length}只`;
        } else if (Object.keys(s.target_weights || {}).length === 0) {
          holdingChip = '空窗纯现金';
        } else {
          holdingChip = '空窗防守ETF';
        }
        const isExit = s.action.code === 'EXIT_P63_POSITIONS';
        const changedToday =
          s.action.code === 'ENTER_P63_TREND' ||
          s.action.code === 'ENTER_P63_PANIC' ||
          s.action.code === 'ROTATE_P63_BASKET' ||
          isExit;
        const tierTxt = s.group === 'small_5k' ? '5千1槽' : s.group === 'small_10k' ? '1万2槽' : (s.max_slots === 4 ? '集中4槽' : '标准8槽');
        rows.push({
          uid: `p63:${sid}`,
          tab: 'p63',
          strategyId: sid,
          groupLabel: '迟滞P63',
          groupBadgeClass: 'p63',
          tierKind: s.group === 'small_5k' || s.group === 'small_10k' ? 'small' : 'standard',
          title: s.title,
          subtitle: `${tierTxt} · ${s.badge}`,
          latestDate: p63Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
          actionLabel: changedToday ? s.action.label : undefined,
          actionTone: isExit ? 'exit' : 'entry',
          changedToday,
        });
      }
    }

    return rows;
  }, [data, gvPack, activeBasis, m3Data, p48Data, p59Data, p61Data, p63Data]);

  const summary = useMemo(() => {
    let up = 0;
    let flat = 0;
    let down = 0;
    let topGain: OverviewRow | null = null;
    let topLoss: OverviewRow | null = null;
    const triggered: OverviewRow[] = [];

    for (const r of allRows) {
      if (r.changedToday) triggered.push(r);
      const d1 = r.returns.d1;
      if (d1 === null || !Number.isFinite(d1)) continue;
      if (Math.abs(d1) < 1e-6) {
        flat += 1;
      } else if (d1 > 0) {
        up += 1;
      } else {
        down += 1;
      }
      if (!topGain || (topGain.returns.d1 !== null && d1 > topGain.returns.d1)) {
        topGain = r;
      }
      if (!topLoss || (topLoss.returns.d1 !== null && d1 < topLoss.returns.d1)) {
        topLoss = r;
      }
    }

    return { up, flat, down, topGain, topLoss, triggered };
  }, [allRows]);

  const breadthPulse = useMemo(() => {
    const mktB20 = p63Data?.macro.latest_mkt_b20 ?? p61Data?.macro.latest_mkt_b20 ?? m3Data?.breadth.latest_pct_above_ma20 ?? null;
    const scB20 = p63Data?.macro.latest_sc_b20 ?? p61Data?.macro.latest_sc_b20 ?? p59Data?.macro.latest_sc_b20 ?? null;
    const isBlackout = Boolean(p63Data?.macro.is_blackout ?? p61Data?.macro.is_blackout ?? p59Data?.macro.is_blackout);
    const panicOn = Boolean(p63Data?.macro.panic_relay_trig ?? p61Data?.macro.panic_relay_trig);
    const p63Gate = p63Data?.macro.gate_bh_schmitt;
    return { mktB20, scB20, isBlackout, panicOn, p63Gate };
  }, [p63Data, p61Data, p59Data, m3Data]);

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortKey(key);
      setSortDir('desc');
    }
  };

  const visibleRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = allRows.filter((r) => {
      if (groupFilter !== 'all' && r.tab !== groupFilter) return false;
      if (onlyChanged && !r.changedToday) return false;
      if (tierFilter === 'small' && r.tierKind !== 'small') return false;
      if (tierFilter === 'standard' && r.tierKind !== 'standard') return false;
      if (q) {
        const hay = `${r.title} ${r.subtitle} ${r.groupLabel} ${r.holdingChip} ${r.strategyId}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    return [...filtered].sort((a, b) => {
      const av = getSortValue(a, sortKey);
      const bv = getSortValue(b, sortKey);
      if (av === null && bv === null) return a.title.localeCompare(b.title);
      if (av === null) return 1;
      if (bv === null) return -1;
      return sortDir === 'desc' ? bv - av : av - bv;
    });
  }, [allRows, groupFilter, onlyChanged, tierFilter, searchQuery, sortKey, sortDir]);

  const maxAbsD1 = useMemo(() => {
    let m = 0.005;
    for (const r of visibleRows) {
      const v = r.returns.d1;
      if (v !== null && Number.isFinite(v)) m = Math.max(m, Math.abs(v));
    }
    return m;
  }, [visibleRows]);

  const gvCount = allRows.filter((r) => r.tab === 'gv100').length;
  const m3Count = m3Data ? allRows.filter((r) => r.tab === 'm3').length : 9;
  const p48Count = p48Data ? allRows.filter((r) => r.tab === 'p48').length : 6;
  const p59Count = p59Data ? allRows.filter((r) => r.tab === 'p59').length : 9;
  const p61Count = p61Data ? allRows.filter((r) => r.tab === 'p61').length : 9;
  const p63Count = p63Data ? allRows.filter((r) => r.tab === 'p63').length : 9;
  const sortArrow = (key: SortKey) => (sortKey === key ? (sortDir === 'desc' ? ' ↓' : ' ↑') : '');
  const totalLabelCount = gvCount + data.focus_strategies.length + m3Count + p48Count + p59Count + p61Count + p63Count;
  const allLoaded = Boolean(m3Data && p48Data && p59Data && p61Data && p63Data);
  const loadedDates = [
    gvPack.latest_date,
    m3Data?.meta.latest_trade_date,
    p48Data?.meta.latest_trade_date,
    p59Data?.meta.latest_trade_date,
    p61Data?.meta.latest_trade_date,
    p63Data?.meta.latest_trade_date,
  ].filter((d): d is string => Boolean(d));
  const uniqueDates = Array.from(new Set(loadedDates)).sort();
  const datesAligned = allLoaded && uniqueDates.length === 1;
  const hasMixedDates = allLoaded && uniqueDates.length > 1;

  return (
    <div className="overview-board">
      <section className="card" aria-label="全策略每日涨跌总览">
        <div className="card-head">
          <div>
            <h2>全策略每日总览（{totalLabelCount} 套）</h2>
            <p className="card-desc">
              汇总成长×价值（{gvCount}）、实盘精选（{data.focus_strategies.length}）、迟滞P63（{p63Count}）、现金流P61（{p61Count}）、施密特P59（{p59Count}）、低波P48（{p48Count}）、冰点M3（{m3Count}），点击任意行直达详情
            </p>
          </div>
          <div className="segmented compact" role="group" aria-label="成长价值口径切换">
            <button
              type="button"
              className={activeBasis === 'etf_basis' ? 'active' : ''}
              onClick={() => onSwitchBasis('etf_basis')}
            >
              GV100: ETF实盘
            </button>
            <button
              type="button"
              className={activeBasis === 'index_basis' ? 'active' : ''}
              onClick={() => onSwitchBasis('index_basis')}
            >
              GV100: 全收益指数
            </button>
          </div>
        </div>

        {/* Executive Signal Radar & Breadth Pulse */}
        <div className="radar-strip" aria-label="今日信号雷达与市场宽度脉搏">
          <div className="radar-top">
            <div className="radar-title-group">
              <span className="dot-live" />
              <span>
                今日信号雷达 ·{' '}
                {summary.triggered.length > 0
                  ? `${summary.triggered.length} 套策略触发调仓 / 进出场`
                  : '全部策略今日继续持有 / 观察'}
              </span>
            </div>

            <div className="radar-pulse-bar tabular">
              <span className="radar-pulse-item">
                <span>全市场宽度</span>
                <strong>{fmtBreadthPct(breadthPulse.mktB20)}</strong>
              </span>
              <span className="radar-pulse-item">
                <span>小盘宽度</span>
                <strong>{fmtBreadthPct(breadthPulse.scB20)}</strong>
              </span>
              {breadthPulse.p63Gate !== undefined && (
                <span className="radar-pulse-item">
                  <span>P63 门控</span>
                  <strong className={breadthPulse.p63Gate ? 'tone-up' : 'tone-flat'}>
                    {breadthPulse.p63Gate ? '已开启' : '防守待机'}
                  </strong>
                </span>
              )}
              {breadthPulse.panicOn && (
                <span className="radar-pulse-item" style={{ borderColor: 'var(--up-border)', background: 'var(--up-soft)' }}>
                  <strong className="tone-up">冰点接力触发</strong>
                </span>
              )}
              {breadthPulse.isBlackout && (
                <span className="radar-pulse-item" style={{ borderColor: 'var(--warn-border)', background: 'var(--warn-soft)' }}>
                  <strong style={{ color: 'var(--warn)' }}>财报静默期</strong>
                </span>
              )}
            </div>
          </div>

          {summary.triggered.length > 0 && (
            <div className="radar-triggers">
              {summary.triggered.slice(0, 12).map((row) => (
                <button
                  key={`radar-${row.uid}`}
                  type="button"
                  className={`radar-chip ${row.actionTone === 'exit' ? 'is-exit' : ''}`}
                  onClick={() => onJumpToStrategy(row.tab, row.strategyId)}
                  title={`跳转查看「${row.title}」`}
                >
                  <span className="radar-chip-dot" />
                  <span className={`overview-grp-badge ${row.groupBadgeClass}`}>{row.groupLabel}</span>
                  <span className="radar-chip-name">{row.title}</span>
                  {row.actionLabel && <strong className={row.actionTone === 'exit' ? 'tone-down' : 'tone-up'}>{row.actionLabel}</strong>}
                </button>
              ))}
              {summary.triggered.length > 12 && (
                <button
                  type="button"
                  className="chip-btn"
                  onClick={() => {
                    setOnlyChanged(true);
                    setGroupFilter('all');
                  }}
                >
                  + 其余 {summary.triggered.length - 12} 条调仓 →
                </button>
              )}
            </div>
          )}
        </div>

        {/* Summary KPI strip */}
        <div className="overview-kpi-grid tabular">
          <div className="regime-card">
            <small>今日涨跌分布（已加载 {allRows.length} 套）</small>
            <div className="overview-breadths">
              <span className="tone-up"><strong>{summary.up}</strong> 涨</span>
              <span className="tone-flat"><strong>{summary.flat}</strong> 平</span>
              <span className="tone-down"><strong>{summary.down}</strong> 跌</span>
            </div>
            <p>
              {datesAligned
                ? '全部 7 大类策略日期已对齐'
                : hasMixedDates
                  ? `快照日期不一致：${uniqueDates.join(' / ')}`
                  : (m3Error || p48Error || p59Error || p61Error || p63Error)
                    ? '部分策略快照加载异常'
                    : '正在同步策略快照…'}
            </p>
          </div>

          <button
            type="button"
            className="regime-card overview-kpi-btn"
            disabled={!summary.topGain}
            onClick={() => summary.topGain && onJumpToStrategy(summary.topGain.tab, summary.topGain.strategyId)}
          >
            <small>今日涨幅 Top 1</small>
            <strong className={retTone(summary.topGain?.returns.d1)}>
              {summary.topGain ? fmtPct(summary.topGain.returns.d1, 2, true) : '—'}
            </strong>
            <p>{summary.topGain ? `${summary.topGain.title} →` : '暂无数据'}</p>
          </button>

          <button
            type="button"
            className="regime-card overview-kpi-btn"
            disabled={!summary.topLoss}
            onClick={() => summary.topLoss && onJumpToStrategy(summary.topLoss.tab, summary.topLoss.strategyId)}
          >
            <small>今日跌幅 Top 1</small>
            <strong className={retTone(summary.topLoss?.returns.d1)}>
              {summary.topLoss ? fmtPct(summary.topLoss.returns.d1, 2, true) : '—'}
            </strong>
            <p>{summary.topLoss ? `${summary.topLoss.title} →` : '暂无数据'}</p>
          </button>

          <div className="regime-card">
            <small>最新行情日</small>
            <strong style={{ fontSize: 19 }}>{data.meta.latest_trade_date}</strong>
            <p>
              {datesAligned
                ? `主板快照：${p63Data?.meta.latest_trade_date || m3Data?.meta.latest_trade_date}`
                : hasMixedDates
                  ? `主板日期差异：${uniqueDates.join(' / ')}`
                  : allLoaded
                    ? `主板快照：${p63Data?.meta.latest_trade_date || m3Data?.meta.latest_trade_date}`
                    : '正在同步主板快照…'}
            </p>
          </div>
        </div>

        {/* Search & Quick Filter Row */}
        <div className="overview-controls-row">
          <input
            type="search"
            className="overview-search"
            placeholder="搜索策略、代码、持仓（如 P63 / 1万 / 纳指）"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            aria-label="搜索策略"
          />
          <div className="overview-quick-filters">
            <button
              type="button"
              className={`chip-btn ${onlyChanged ? 'active' : ''}`}
              onClick={() => setOnlyChanged((v) => !v)}
            >
              仅看今日调仓{summary.triggered.length > 0 ? ` (${summary.triggered.length})` : ''}
            </button>
            <button
              type="button"
              className={`chip-btn ${tierFilter === 'small' ? 'active' : ''}`}
              onClick={() => setTierFilter((prev) => (prev === 'small' ? 'all' : 'small'))}
            >
              小资金 5千/1万
            </button>
            <button
              type="button"
              className={`chip-btn ${tierFilter === 'standard' ? 'active' : ''}`}
              onClick={() => setTierFilter((prev) => (prev === 'standard' ? 'all' : 'standard'))}
            >
              标准版
            </button>
          </div>
        </div>

        {/* Filter & Sort toolbar */}
        <div className="overview-toolbar">
          <div className="quick-chips" role="tablist" aria-label="策略分组筛选">
            {([
              { id: 'all', label: `全部 ${totalLabelCount}` },
              { id: 'gv100', label: `成长×价值 ${gvCount}` },
              { id: 'focus', label: `实盘精选 ${data.focus_strategies.length}` },
              { id: 'p63', label: `迟滞P63 ${p63Count}` },
              { id: 'p61', label: `现金流P61 ${p61Count}` },
              { id: 'p59', label: `施密特P59 ${p59Count}` },
              { id: 'p48', label: `低波P48 ${p48Count}` },
              { id: 'm3', label: `冰点M3 ${m3Count}` },
            ] as Array<{ id: GroupFilter; label: string }>).map((g) => (
              <button
                key={g.id}
                type="button"
                className={`chip-btn ${groupFilter === g.id ? 'active' : ''}`}
                onClick={() => setGroupFilter(g.id)}
              >
                {g.label}
              </button>
            ))}
          </div>

          <div className="overview-sort-pills">
            <span className="muted">排序：</span>
            {SORT_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                className={`chip-btn ${sortKey === opt.key ? 'active' : ''}`}
                onClick={() => handleSort(opt.key)}
              >
                {opt.label}{sortArrow(opt.key)}
              </button>
            ))}
          </div>
        </div>

        {!m3Data && !m3Error && (groupFilter === 'all' || groupFilter === 'm3') && (
          <div className="ref-strip" style={{ marginBottom: 12 }}>
            <span>正在加载主板 M3 / S14 狙击策略（9套）最新收益快照…</span>
          </div>
        )}
        {m3Error && (groupFilter === 'all' || groupFilter === 'm3') && (
          <div className="ref-strip diverged" style={{ marginBottom: 12 }}>
            <span>主板 M3 / S14 快照加载失败：{m3Error}</span>
          </div>
        )}
        {p48Error && (groupFilter === 'all' || groupFilter === 'p48') && (
          <div className="ref-strip diverged" style={{ marginBottom: 12 }}>
            <span>独立 P48_1 低波股息快照加载失败：{p48Error}</span>
          </div>
        )}
        {p59Error && (groupFilter === 'all' || groupFilter === 'p59') && (
          <div className="ref-strip diverged" style={{ marginBottom: 12 }}>
            <span>Phase 59 施密特轮动快照加载失败：{p59Error}</span>
          </div>
        )}
        {p61Error && (groupFilter === 'all' || groupFilter === 'p61') && (
          <div className="ref-strip diverged" style={{ marginBottom: 12 }}>
            <span>Phase 61 现金流接力快照加载失败：{p61Error}</span>
          </div>
        )}
        {p63Error && (groupFilter === 'all' || groupFilter === 'p63') && (
          <div className="ref-strip diverged" style={{ marginBottom: 12 }}>
            <span>Phase 63 迟滞接力快照加载失败：{p63Error}</span>
          </div>
        )}

        <div className="table-scroll-hint">← 左右滑动查看完整收益列（首列策略名已固定） →</div>
        <div className="table-scroll-wrap sticky-first" role="region" aria-label="全部策略涨跌总览表" tabIndex={0}>
          <table className="data-table overview-table">
            <thead>
              <tr>
                <th className="overview-sticky-name">策略名称</th>
                <th>分组</th>
                {SORT_OPTIONS.map((opt) => (
                  <th
                    key={opt.key}
                    className="num sortable-th"
                    aria-sort={sortKey === opt.key ? (sortDir === 'desc' ? 'descending' : 'ascending') : 'none'}
                  >
                    <button
                      type="button"
                      className="sort-th-btn"
                      onClick={() => handleSort(opt.key)}
                    >
                      {opt.key === 'd1' ? '今日涨跌' : opt.label}
                      <span aria-hidden="true">{sortArrow(opt.key)}</span>
                    </button>
                  </th>
                ))}
                <th>当前持仓 / 状态</th>
                <th aria-hidden="true" style={{ width: 24 }} />
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row) => {
                const d1 = row.returns.d1;
                const d1BarPct = d1 !== null && Number.isFinite(d1)
                  ? Math.min(100, Math.round((Math.abs(d1) / maxAbsD1) * 100))
                  : 0;
                const d1PillCls = d1 === null || Math.abs(d1) < 1e-6 ? 'flat' : d1 > 0 ? 'up' : 'down';
                return (
                  <tr
                    key={row.uid}
                    className="clickable"
                    onClick={() => onJumpToStrategy(row.tab, row.strategyId)}
                    title={`点击查看「${row.title}」详情`}
                  >
                    <td className="overview-sticky-name">
                      <div className="overview-name-cell">
                        <strong>
                          {row.title}
                          {row.changedToday && (
                            <span className={`switch-badge ${row.actionTone === 'exit' ? 'g' : 'changed'}`} style={{ marginLeft: 6 }}>
                              {row.actionTone === 'exit' ? '退出' : '新信号'}
                            </span>
                          )}
                        </strong>
                        <span className="cell-sub">{row.subtitle} · {row.latestDate}</span>
                      </div>
                    </td>
                    <td>
                      <span className={`overview-grp-badge ${row.groupBadgeClass}`}>{row.groupLabel}</span>
                    </td>
                    <td className="num">
                      <div className="return-cell-wrap">
                        <span className={`overview-return-pill ${d1PillCls}`}>
                          {fmtPct(d1, 2, true)}
                        </span>
                        {d1BarPct > 0 && (
                          <div className="return-bar-track" aria-hidden="true">
                            <div
                              className={`return-bar-fill ${d1 !== null && d1 > 0 ? 'up' : 'down'}`}
                              style={{ width: `${Math.max(8, d1BarPct)}%` }}
                            />
                          </div>
                        )}
                      </div>
                    </td>
                    <td className={`num ${retTone(row.returns.m1)}`}>
                      {fmtPct(row.returns.m1, 2, true)}
                    </td>
                    <td className={`num ${retTone(row.returns.m3)}`}>
                      {fmtPct(row.returns.m3, 2, true)}
                    </td>
                    <td className={`num ${retTone(row.returns.y1)}`}>
                      {fmtPct(row.returns.y1, 2, true)}
                    </td>
                    <td className={`num ${retTone(row.returns.all)}`}>
                      {fmtPct(row.returns.all, 1, true)}
                    </td>
                    <td className="num tone-down">
                      {fmtPct(row.mdd, 1)}
                    </td>
                    <td>
                      <span className="holding-chip">{row.holdingChip}</span>
                    </td>
                    <td className="num">
                      <span className="overview-row-arrow" aria-hidden="true">→</span>
                    </td>
                  </tr>
                );
              })}
              {!visibleRows.length && (
                <tr>
                  <td colSpan={10} style={{ textAlign: 'center', color: 'var(--ink-muted)', padding: '28px 12px' }}>
                    {groupFilter === 'm3' && !m3Data && !m3Error
                      ? '正在加载主板狙击策略数据…'
                      : '暂无符合筛选条件的策略，可尝试清空搜索词或筛选标签'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
