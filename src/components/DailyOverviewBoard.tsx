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
type SortKey = 'd1' | 'm1' | 'm3' | 'y1' | 'all' | 'mdd';

interface OverviewRow {
  uid: string;
  tab: 'gv100' | 'focus' | 'm3' | 'p48' | 'p59' | 'p61' | 'p63';
  strategyId: string;
  groupLabel: string;
  groupBadgeClass: string;
  title: string;
  subtitle: string;
  latestDate: string;
  returns: PeriodReturns;
  mdd: number | null;
  holdingChip: string;
  changedToday: boolean;
}

const GV_META: Array<{
  stratKey: StrategyKey;
  curveKey: 'R3' | 'M50' | 'Q50';
  title: string;
  shortTag: string;
}> = [
  { stratKey: 'R3_REGRESS_MOM', curveKey: 'R3', title: 'R3 25日回归动量', shortTag: '周检动量' },
  { stratKey: 'B_5050_M', curveKey: 'M50', title: '50/50 月度再平衡', shortTag: '月度等权' },
  { stratKey: 'B_5050_Q', curveKey: 'Q50', title: '50/50 季度再平衡', shortTag: '季度等权' },
];

const SORT_OPTIONS: Array<{ key: SortKey; label: string }> = [
  { key: 'd1', label: '今日涨跌' },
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

  const gvPack = activeBasis === 'etf_basis' ? data.gv100.etf_basis : data.gv100.index_basis;

  const allRows = useMemo<OverviewRow[]>(() => {
    const rows: OverviewRow[] = [];

    // 1. GV100 (3 strategies)
    const gvCurve = gvPack.windows.full?.curve || [];
    for (const gm of GV_META) {
      const seriesCurve = gvCurve.map((pt) => ({ d: pt.d, nav: pt[gm.curveKey] }));
      const returns = resolvePeriodReturns(gvPack.strategy_returns?.[gm.stratKey], seriesCurve);
      const mdd = gvPack.windows.full?.metrics?.[gm.stratKey]?.mdd ?? null;
      let holdingChip = '';
      let changedToday = false;
      if (gm.stratKey === 'R3_REGRESS_MOM') {
        holdingChip = `${gvPack.live_signal.current_label}(${gvPack.live_signal.current_code})`;
        changedToday = Boolean(gvPack.live_signal.signal_changed_today);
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
        title: gm.title,
        subtitle: `${activeBasis === 'etf_basis' ? 'ETF实盘' : '全收益指数'} · ${gm.shortTag}`,
        latestDate: gvPack.latest_date,
        returns,
        mdd,
        holdingChip,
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
        title: s.title,
        subtitle: `${s.market_type === 'CN' ? '纯A股' : '中美'} · ${s.tag}`,
        latestDate: s.latest_date,
        returns,
        mdd: Number.isFinite(s.metrics_full?.mdd) ? s.metrics_full.mdd : null,
        holdingChip: weightsSummary || '空仓',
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
        const changedToday = s.action.code === 'ENTER_M3_PANIC' || s.action.code === 'EXIT_TO_DEFENSIVE';
        rows.push({
          uid: `m3:${sid}`,
          tab: 'm3',
          strategyId: sid,
          groupLabel: '主板狙击',
          groupBadgeClass: 'm3',
          title: s.title,
          subtitle: `${shortM3GroupLabel(s.group)} · ${s.badge}`,
          latestDate: m3Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
          changedToday,
        });
      }
    }

    // 4. P48_1 low-vol dividend fortress (6 strategies, distinct from M3)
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
        const changedToday = s.action.code === 'ENTER_P48_FORTRESS' || s.action.code === 'ENTER_S14_RELAY' || s.action.code === 'EXIT_P48_POSITIONS';
        rows.push({
          uid: `p48:${sid}`,
          tab: 'p48',
          strategyId: sid,
          groupLabel: '低波P48',
          groupBadgeClass: 'p48',
          title: s.title,
          subtitle: `${s.group === 'small_10k' ? '1万2槽' : '标准8槽'} · ${s.badge}`,
          latestDate: p48Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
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
        const changedToday = s.action.code === 'ENTER_P59_BASKET' || s.action.code === 'ROTATE_P59_BASKET' || s.action.code === 'EXIT_P59_POSITIONS';
        const tierTxt = s.group === 'small_5k' ? '5千1槽' : s.group === 'small_10k' ? '1万2槽' : '标准8槽';
        rows.push({
          uid: `p59:${sid}`,
          tab: 'p59',
          strategyId: sid,
          groupLabel: '施密特P59',
          groupBadgeClass: 'p59',
          title: s.title,
          subtitle: `${tierTxt} · ${s.badge}`,
          latestDate: p59Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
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
        const changedToday =
          s.action.code === 'ENTER_P61_TREND' ||
          s.action.code === 'ENTER_P61_PANIC' ||
          s.action.code === 'ROTATE_P61_BASKET' ||
          s.action.code === 'EXIT_P61_POSITIONS';
        const tierTxt = s.group === 'small_5k' ? '5千1槽' : s.group === 'small_10k' ? '1万2槽' : '标准8槽';
        rows.push({
          uid: `p61:${sid}`,
          tab: 'p61',
          strategyId: sid,
          groupLabel: '接力P61',
          groupBadgeClass: 'p61',
          title: s.title,
          subtitle: `${tierTxt} · ${s.badge}`,
          latestDate: p61Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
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
        const changedToday =
          s.action.code === 'ENTER_P63_TREND' ||
          s.action.code === 'ENTER_P63_PANIC' ||
          s.action.code === 'ROTATE_P63_BASKET' ||
          s.action.code === 'EXIT_P63_POSITIONS';
        const tierTxt = s.group === 'small_5k' ? '5千1槽' : s.group === 'small_10k' ? '1万2槽' : (s.max_slots === 4 ? '集中4槽' : '标准8槽');
        rows.push({
          uid: `p63:${sid}`,
          tab: 'p63',
          strategyId: sid,
          groupLabel: '迟滞P63',
          groupBadgeClass: 'p63',
          title: s.title,
          subtitle: `${tierTxt} · ${s.badge}`,
          latestDate: p63Data.meta.latest_trade_date,
          returns,
          mdd,
          holdingChip,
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

    for (const r of allRows) {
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

    return { up, flat, down, topGain, topLoss };
  }, [allRows]);

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortKey(key);
      setSortDir('desc');
    }
  };

  const visibleRows = useMemo(() => {
    const filtered = groupFilter === 'all' ? allRows : allRows.filter((r) => r.tab === groupFilter);
    return [...filtered].sort((a, b) => {
      const av = getSortValue(a, sortKey);
      const bv = getSortValue(b, sortKey);
      if (av === null && bv === null) return a.title.localeCompare(b.title);
      if (av === null) return 1;
      if (bv === null) return -1;
      return sortDir === 'desc' ? bv - av : av - bv;
    });
  }, [allRows, groupFilter, sortKey, sortDir]);

  const m3Count = m3Data ? allRows.filter((r) => r.tab === 'm3').length : 9;
  const p48Count = p48Data ? allRows.filter((r) => r.tab === 'p48').length : 6;
  const p59Count = p59Data ? allRows.filter((r) => r.tab === 'p59').length : 9;
  const p61Count = p61Data ? allRows.filter((r) => r.tab === 'p61').length : 9;
  const p63Count = p63Data ? allRows.filter((r) => r.tab === 'p63').length : 9;
  const sortArrow = (key: SortKey) => (sortKey === key ? (sortDir === 'desc' ? ' ↓' : ' ↑') : '');
  const totalLabelCount = 3 + data.focus_strategies.length + m3Count + p48Count + p59Count + p61Count + p63Count;
  const allLoaded = Boolean(m3Data && p48Data && p59Data && p61Data && p63Data);

  return (
    <div className="overview-board">
      <section className="card" aria-label="全策略每日涨跌总览">
        <div className="card-head">
          <div>
            <h2>全策略每日涨跌总览（{totalLabelCount}套）</h2>
            <p className="card-desc">
              汇总成长×价值（3套）、实盘精选（{data.focus_strategies.length}套）、主板狙击M3（{m3Count}套）、低波股息P48（{p48Count}套）、施密特P59（{p59Count}套）、现金流接力P61（{p61Count}套）、迟滞接力P63（{p63Count}套）统一口径收益，点击任意行直达详情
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

        {/* Summary KPI strip */}
        <div className="overview-kpi-grid tabular">
          <div className="regime-card">
            <small>今日涨跌分布（已加载 {allRows.length} 套）</small>
            <div className="overview-breadths">
              <span className="tone-up"><strong>{summary.up}</strong> 涨</span>
              <span className="tone-flat"><strong>{summary.flat}</strong> 平</span>
              <span className="tone-down"><strong>{summary.down}</strong> 跌</span>
            </div>
            <p>{allLoaded ? '全部 7 大类策略已对齐' : (m3Error || p48Error || p59Error || p61Error || p63Error) ? '部分策略快照加载异常' : '正在同步策略快照…'}</p>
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
            <strong style={{ fontSize: 18 }}>{data.meta.latest_trade_date}</strong>
            <p>
              {allLoaded
                ? `M3/P48/P59/P61/P63：${m3Data?.meta.latest_trade_date}`
                : '正在同步主板快照…'}
            </p>
          </div>
        </div>

        {/* Filter & Sort toolbar */}
        <div className="overview-toolbar">
          <div className="quick-chips" role="tablist" aria-label="策略分组筛选">
            {([
              { id: 'all', label: `全部 ${totalLabelCount} 套` },
              { id: 'gv100', label: '成长×价值 3' },
              { id: 'focus', label: `实盘精选 ${data.focus_strategies.length}` },
              { id: 'm3', label: `主板狙击M3 ${m3Count}` },
              { id: 'p48', label: `低波股息P48 ${p48Count}` },
              { id: 'p59', label: `施密特P59 ${p59Count}` },
              { id: 'p61', label: `现金流P61 ${p61Count}` },
              { id: 'p63', label: `迟滞P63 ${p63Count}` },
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
            <span>主板 M3 / S14 快照加载失败：{m3Error}（当前仅展示成长×价值与实盘精选共 {3 + data.focus_strategies.length} 套）</span>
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
        <div className="table-scroll-hint">← 左右滑动查看完整收益列 →</div>
        <div className="table-wrap">
          <table className="data-table overview-table">
            <thead>
              <tr>
                <th>分组</th>
                <th>策略名称</th>
                <th className="num sortable-th" onClick={() => handleSort('d1')}>今日涨跌{sortArrow('d1')}</th>
                <th className="num sortable-th" onClick={() => handleSort('m1')}>近1月{sortArrow('m1')}</th>
                <th className="num sortable-th" onClick={() => handleSort('m3')}>近3月{sortArrow('m3')}</th>
                <th className="num sortable-th" onClick={() => handleSort('y1')}>近1年{sortArrow('y1')}</th>
                <th className="num sortable-th" onClick={() => handleSort('all')}>成立以来{sortArrow('all')}</th>
                <th className="num sortable-th" onClick={() => handleSort('mdd')}>最大回撤{sortArrow('mdd')}</th>
                <th>当前持仓 / 状态</th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row) => (
                <tr
                  key={row.uid}
                  className="clickable"
                  onClick={() => onJumpToStrategy(row.tab, row.strategyId)}
                  title={`点击查看「${row.title}」详情`}
                >
                  <td>
                    <span className={`overview-grp-badge ${row.groupBadgeClass}`}>{row.groupLabel}</span>
                  </td>
                  <td>
                    <div className="overview-name-cell">
                      <strong>
                        {row.title}
                        {row.changedToday && <span className="switch-badge changed" style={{ marginLeft: 6 }}>新信号</span>}
                      </strong>
                      <span className="cell-sub">{row.subtitle} · {row.latestDate}</span>
                    </div>
                  </td>
                  <td className={`num ${retTone(row.returns.d1)}`}>
                    <strong>{fmtPct(row.returns.d1, 2, true)}</strong>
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
                </tr>
              ))}
              {!visibleRows.length && (
                <tr>
                  <td colSpan={9} style={{ textAlign: 'center', color: 'var(--ink-muted)', padding: '24px 12px' }}>
                    {groupFilter === 'm3' && !m3Data && !m3Error ? '正在加载主板狙击策略数据…' : '暂无符合筛选条件的策略'}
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
