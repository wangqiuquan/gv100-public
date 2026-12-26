import type { BasisKey, GvBasisPack, GvDefenseLiveSignal, SnapshotData, StrategyKey } from '../types';
import { daysUntil, fmtNum, fmtPct, retTone } from '../format';
import { resolvePeriodReturns } from '../curveUtils';

interface Props {
  activeBasis: BasisKey;
  pack: GvBasisPack;
  otherPack: GvBasisPack;
  spotPrices?: SnapshotData['etf_spot_prices'];
  allSpotPrices?: SnapshotData['spot_prices'];
  aligned: boolean;
  onSwitchBasis: (basis: BasisKey) => void;
  onOpenPlanner?: (strategyId: string) => void;
}

export function HeroSignalCard({
  activeBasis,
  pack,
  otherPack,
  spotPrices,
  allSpotPrices,
  aligned,
  onSwitchBasis,
  onOpenPlanner,
}: Props) {
  const sig = pack.live_signal;
  const a3Sig = pack.a3_live_signal;
  const f5Sig = pack.f5_live_signal;
  const f3Sig = pack.f3_live_signal;
  const isGrowth = sig.current_side === 'G';
  const gScore = sig.growth_25d.score;
  const vScore = sig.value_25d.score;
  const absTotal = Math.max(Math.abs(gScore) + Math.abs(vScore), 0.01);
  const gShare = Math.min(95, Math.max(5, 50 + ((gScore - vScore) / (absTotal * 1.5)) * 50));
  const checkDays = daysUntil(sig.next_check_date, pack.latest_date);
  const otherSig = otherPack.live_signal;
  const isEtfView = activeBasis === 'etf_basis';
  const signalChanged = Boolean(sig.signal_changed_today);
  const fullCurve = pack.windows.full?.curve || [];
  const fullMetrics = pack.windows.full?.metrics;

  const getPeriod = (stratKey: StrategyKey, curveKey: 'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50') =>
    resolvePeriodReturns(
      pack.strategy_returns?.[stratKey],
      fullCurve
        .map((pt) => ({ d: pt.d, nav: pt[curveKey] ?? NaN }))
        .filter((pt) => Number.isFinite(pt.nav) && pt.nav > 0),
    );

  const r3Period = getPeriod('R3_REGRESS_MOM', 'R3');
  const a3Period = a3Sig && fullMetrics?.A3_FAST_EXIT ? getPeriod('A3_FAST_EXIT', 'A3') : null;
  const f5Period = f5Sig && fullMetrics?.F5_DYN_DEFENSE ? getPeriod('F5_DYN_DEFENSE', 'F5') : null;
  const f3Period = f3Sig && fullMetrics?.F3_CN_BG ? getPeriod('F3_CN_BG', 'F3') : null;
  const m50Period = getPeriod('B_5050_M', 'M50');
  const q50Period = getPeriod('B_5050_Q', 'Q50');

  const r3LatestSw = pack.switch_history.R3_REGRESS_MOM?.[0];
  const a3LatestSw = pack.switch_history.A3_FAST_EXIT?.[0];
  const f5LatestSw = pack.switch_history.F5_DYN_DEFENSE?.[0];
  const f3LatestSw = pack.switch_history.F3_CN_BG?.[0];

  const spotOf = (side: 'G' | 'V', code: string) => {
    if (!isEtfView || !spotPrices) return null;
    const item = spotPrices[code as '159259' | '159263'] ?? spotPrices[side === 'G' ? '159259' : '159263'];
    return item && Number.isFinite(item.close) && item.close > 0 ? item.close : null;
  };

  const spotOfSymbol = (sym: string, code: string): number | null => {
    if (!isEtfView) return null;
    const byMap = allSpotPrices?.[sym]?.close;
    if (byMap && Number.isFinite(byMap) && byMap > 0) return byMap;
    if (code === '159259' || code === '159263') {
      const sp = spotPrices?.[code]?.close;
      if (sp && Number.isFinite(sp) && sp > 0) return sp;
    }
    return null;
  };

  const r3Spot = spotOf(sig.current_side, sig.current_code);
  const a3Spot = a3Sig ? spotOf(a3Sig.current_side, a3Sig.current_code) : null;

  const dailyStripItems: Array<{ label: string; stratKey: StrategyKey; d1: number | null }> = [
    { label: 'R3 25日回归动量', stratKey: 'R3_REGRESS_MOM', d1: r3Period.d1 },
    ...(a3Period ? [{ label: 'A3 成长快退', stratKey: 'A3_FAST_EXIT' as StrategyKey, d1: a3Period.d1 }] : []),
    ...(f5Period ? [{ label: 'F5 金纳债防守', stratKey: 'F5_DYN_DEFENSE' as StrategyKey, d1: f5Period.d1 }] : []),
    ...(f3Period ? [{ label: 'F3 纯国内债金', stratKey: 'F3_CN_BG' as StrategyKey, d1: f3Period.d1 }] : []),
    { label: '50/50 月度', stratKey: 'B_5050_M', d1: m50Period.d1 },
    { label: '50/50 季度', stratKey: 'B_5050_Q', d1: q50Period.d1 },
  ];

  const r3Metrics = fullMetrics?.R3_REGRESS_MOM;
  const a3Metrics = fullMetrics?.A3_FAST_EXIT;
  const f5Metrics = fullMetrics?.F5_DYN_DEFENSE;
  const f3Metrics = fullMetrics?.F3_CN_BG;

  const renderDefenseCard = (
    variant: 'f5' | 'f3',
    dSig: GvDefenseLiveSignal,
    dPeriod: ReturnType<typeof getPeriod> | null,
    dMetrics: typeof r3Metrics,
    dLatestSw: typeof r3LatestSw | undefined,
  ) => {
    const isF5 = variant === 'f5';
    const badge = isF5 ? 'F5 双刹车·金纳债 · 综合防守' : 'F3 双刹车·纯国内 · 70债30金';
    const cadence = isF5 ? 'M1A日频滞后 · 黄金518880/纳指513100/国债511010' : 'M1A日频滞后 · 零纳指·无QDII溢价';
    const plannerId = isF5 ? 'GV100_F5' : 'GV100_F3';
    const brakeLabel = dSig.brake_tier === 2 ? '二档清仓(>48%)' : dSig.brake_tier === 1 ? '一档半仓(>35%)' : '正常';
    const bearLabel = dSig.bear_cap_active ? '封顶50%' : '正常';
    const volText = dSig.vol20_held !== null && Number.isFinite(dSig.vol20_held) ? `${(dSig.vol20_held * 100).toFixed(1)}%` : '预热中';
    return (
      <article className={`holding-deck-card is-${variant}`}>
        <div className="holding-deck-head">
          <div className="holding-deck-eyebrow">
            <span className={`holding-deck-badge is-${variant}`}>{badge}</span>
            <span className="holding-deck-cadence">{cadence}</span>
          </div>
          {onOpenPlanner && (
            <button
              type="button"
              className={`holding-deck-cta is-${variant}`}
              onClick={() => onOpenPlanner(plannerId)}
            >
              去加仓/算手数 →
            </button>
          )}
        </div>

        <div className="holding-basket-list">
          {(dSig.current_weights ?? []).map((wt) => {
            const spot = spotOfSymbol(wt.symbol, wt.code);
            return (
              <span key={`${variant}-${wt.code}`} className="holding-basket-chip tabular">
                <strong>{Number.isFinite(wt.weight) ? Math.round(wt.weight * 100) : 0}%</strong>
                <span>{wt.name}</span>
                <span className="code-chip">{wt.code}</span>
                {spot !== null && <span style={{ color: 'var(--ink-secondary)' }}>¥{spot.toFixed(3)}</span>}
              </span>
            );
          })}
        </div>

        <div className="holding-brake-strip tabular">
          <span className={`holding-brake-item ${dSig.equity_weight < 0.99 ? 'is-warn' : ''}`}>
            权益仓位 <strong>{Math.round(dSig.equity_weight * 100)}%</strong>
          </span>
          <span className={`holding-brake-item ${dSig.brake_tier > 0 ? 'is-warn' : ''}`}>
            20日波动 {volText} · <strong>{brakeLabel}</strong>
          </span>
          <span className={`holding-brake-item ${dSig.bear_cap_active ? 'is-warn' : ''}`}>
            双破MA120 · <strong>{bearLabel}</strong>
          </span>
        </div>

        <div className={`holding-deck-action ${dSig.signal_changed_today || dSig.equity_weight < 0.99 ? 'is-alert' : 'is-hold'}`}>
          {dSig.signal_changed_today ? (
            <span>
              <strong>今日触发调仓</strong> · {dSig.state_summary}（下一交易日开盘执行）
            </span>
          ) : (
            <span>
              继续持有 · <strong>{dSig.state_summary}</strong>（日频风控监控）
            </span>
          )}
        </div>

        {dSig.small_cap_bond_note && (
          <div className="holding-deck-note">
            ⓘ {dSig.small_cap_bond_note}
          </div>
        )}

        <div className="holding-deck-ledger tabular">
          <div className="holding-deck-cell">
            <small>上次调仓</small>
            <strong>{dSig.last_switch_date}</strong>
          </div>
          <div className="holding-deck-cell">
            <small>本段已持 / 区间收益</small>
            <strong>
              {dLatestSw ? `${dLatestSw.holding_days}天 · ` : '— · '}
              <span className={dLatestSw ? retTone(dLatestSw.segment_return) : ''}>
                {dLatestSw ? fmtPct(dLatestSw.segment_return, 2, true) : '—'}
              </span>
            </strong>
          </div>
          <div className="holding-deck-cell">
            <small>今日涨跌</small>
            <strong className={retTone(dPeriod?.d1 ?? null)}>{fmtPct(dPeriod?.d1 ?? null, 2, true)}</strong>
          </div>
          <div className="holding-deck-cell">
            <small>全期年化 / 最大回撤</small>
            <strong>
              <span className={dMetrics ? retTone(dMetrics.cagr) : ''}>
                {dMetrics ? fmtPct(dMetrics.cagr, 1, true) : '—'}
              </span>
              {' / '}
              <span className="tone-down">{dMetrics ? fmtPct(dMetrics.mdd, 1) : '—'}</span>
            </strong>
          </div>
        </div>
      </article>
    );
  };

  return (
    <section className={`card hero-card ${isGrowth ? 'is-growth' : ''}`} aria-label="R3与A3正式策略及F5与F3防守升级版持仓与信号">
      <div className="hero-top" style={{ marginBottom: 14 }}>
        <div className="signal-badge-wrap">
          <span className="eyebrow">
            成长100 × 价值100 · 正式策略与防守升级版实时持仓（{isEtfView ? '场内实盘口径 · 默认' : '全收益指数口径 · 14年研究基准'}）
          </span>
        </div>
        <div className="hero-meta-grid">
          <div className="hero-meta-item">
            <span>最新收盘日</span>
            <strong className="tabular">{pack.latest_date}</strong>
          </div>
          <div className="hero-meta-item">
            <span>下次周检（估计）</span>
            <strong className="tabular">
              {sig.next_check_date} ({checkDays}天)
            </strong>
          </div>
        </div>
      </div>

      {/* Group 1: Pure rotation formal strategies (100% G/V) */}
      <div className="holding-deck-group-label">
        <span>现行纯轮动正式策略 · 100% 满仓成长 / 价值（不含债金纳）</span>
        <span className="holding-deck-group-tag">R3 周检 · A3 周进日退</span>
      </div>
      <div className="dual-holdings-grid" aria-label="R3与A3正式策略持仓明细">
        {/* R3 Formal Card */}
        <article className="holding-deck-card is-r3">
          <div className="holding-deck-head">
            <div className="holding-deck-eyebrow">
              <span className="holding-deck-badge is-r3">R3 25日回归动量 · 正式</span>
              <span className="holding-deck-cadence">每周五收盘检查</span>
            </div>
            {onOpenPlanner && (
              <button
                type="button"
                className="holding-deck-cta"
                onClick={() => onOpenPlanner('GV100_R3')}
              >
                去加仓/算手数 →
              </button>
            )}
          </div>

          <div className="holding-deck-target">
            <span className={`holding-weight-tag ${isGrowth ? 'growth' : 'value'}`}>100% 满仓</span>
            <strong className="holding-deck-asset">{sig.current_label}</strong>
            <span className="code-chip">{sig.current_code}</span>
            {r3Spot !== null && <span className="holding-deck-spot tabular">¥{r3Spot.toFixed(3)}</span>}
            {sig.both_negative_defense && (
              <span className="defense-tag">双负防守 → 价值100</span>
            )}
          </div>

          <div className={`holding-deck-action ${signalChanged ? 'is-alert' : 'is-hold'}`}>
            {signalChanged ? (
              <span>
                <strong>今日切换</strong> · 下一交易日开盘买入{' '}
                <strong>{sig.current_label}（{sig.current_code}）</strong>
              </span>
            ) : (
              <span>
                继续持有 · 下次周五周检 <span className="tabular">{sig.next_check_date}</span>（{checkDays}天后）
              </span>
            )}
          </div>

          <div className="holding-deck-ledger tabular">
            <div className="holding-deck-cell">
              <small>上次切换</small>
              <strong>{sig.last_switch_date}</strong>
            </div>
            <div className="holding-deck-cell">
              <small>本段已持 / 区间收益</small>
              <strong>
                {r3LatestSw ? `${r3LatestSw.holding_days}天 · ` : '— · '}
                <span className={r3LatestSw ? retTone(r3LatestSw.segment_return) : ''}>
                  {r3LatestSw ? fmtPct(r3LatestSw.segment_return, 2, true) : '—'}
                </span>
              </strong>
            </div>
            <div className="holding-deck-cell">
              <small>今日涨跌</small>
              <strong className={retTone(r3Period.d1)}>{fmtPct(r3Period.d1, 2, true)}</strong>
            </div>
            <div className="holding-deck-cell">
              <small>全期年化 / 最大回撤</small>
              <strong>
                <span className={r3Metrics ? retTone(r3Metrics.cagr) : ''}>
                  {r3Metrics ? fmtPct(r3Metrics.cagr, 1, true) : '—'}
                </span>
                {' / '}
                <span className="tone-down">{r3Metrics ? fmtPct(r3Metrics.mdd, 1) : '—'}</span>
              </strong>
            </div>
          </div>
        </article>

        {/* A3 Formal Card */}
        {a3Sig && (
          <article className="holding-deck-card is-a3">
            <div className="holding-deck-head">
              <div className="holding-deck-eyebrow">
                <span className="holding-deck-badge is-a3">A3 成长快退 · 正式</span>
                <span className="holding-deck-cadence">周五进成长 · 非周五破位快退价值</span>
              </div>
              {onOpenPlanner && (
                <button
                  type="button"
                  className="holding-deck-cta is-a3"
                  onClick={() => onOpenPlanner('GV100_A3')}
                >
                  去加仓/算手数 →
                </button>
              )}
            </div>

            <div className="holding-deck-target">
              <span className={`holding-weight-tag ${a3Sig.current_side === 'G' ? 'growth' : 'value'}`}>100% 满仓</span>
              <strong className="holding-deck-asset">{a3Sig.current_label}</strong>
              <span className="code-chip">{a3Sig.current_code}</span>
              {a3Spot !== null && <span className="holding-deck-spot tabular">¥{a3Spot.toFixed(3)}</span>}
              <span className={`holding-sync-pill ${a3Sig.fast_exit_active ? 'is-fast' : a3Sig.signal_changed_today ? 'is-alert' : ''}`}>
                {a3Sig.fast_exit_active
                  ? '已周中快退至价值'
                  : a3Sig.signal_changed_today
                    ? '今日触发切换'
                    : '与 R3 同步'}
              </span>
            </div>

            <div className={`holding-deck-action ${a3Sig.signal_changed_today || a3Sig.fast_exit_active ? 'is-teal-alert' : 'is-hold'}`}>
              {a3Sig.signal_changed_today ? (
                <span>
                  <strong>今日触发切换</strong> · 下一交易日开盘买入{' '}
                  <strong>{a3Sig.current_label}（{a3Sig.current_code}）</strong>
                </span>
              ) : (
                <span>
                  继续持有 · 持成长时日频监控，得分转弱即次日切回价值100
                </span>
              )}
            </div>

            <div className="holding-deck-ledger tabular">
              <div className="holding-deck-cell">
                <small>上次切换</small>
                <strong>{a3Sig.last_switch_date}</strong>
              </div>
              <div className="holding-deck-cell">
                <small>本段已持 / 区间收益</small>
                <strong>
                  {a3LatestSw ? `${a3LatestSw.holding_days}天 · ` : '— · '}
                  <span className={a3LatestSw ? retTone(a3LatestSw.segment_return) : ''}>
                    {a3LatestSw ? fmtPct(a3LatestSw.segment_return, 2, true) : '—'}
                  </span>
                </strong>
              </div>
              <div className="holding-deck-cell">
                <small>今日涨跌</small>
                <strong className={retTone(a3Period?.d1 ?? null)}>{fmtPct(a3Period?.d1 ?? null, 2, true)}</strong>
              </div>
              <div className="holding-deck-cell">
                <small>全期年化 / 最大回撤</small>
                <strong>
                  <span className={a3Metrics ? retTone(a3Metrics.cagr) : ''}>
                    {a3Metrics ? fmtPct(a3Metrics.cagr, 1, true) : '—'}
                  </span>
                  {' / '}
                  <span className="tone-down">{a3Metrics ? fmtPct(a3Metrics.mdd, 1) : '—'}</span>
                </strong>
              </div>
            </div>
          </article>
        )}
      </div>

      {/* Group 2: Dual-Brake Defensive Upgrade Strategies (F5 & F3) */}
      {(f5Sig || f3Sig) && (
        <>
          <div className="holding-deck-group-label">
            <span>双刹车防守升级版 · 波动 &gt;35%/48% 刹车 + 双破 MA120 封顶 50%</span>
            <span className="holding-deck-group-tag">F5 动态金纳债 · F3 纯国内70债30金（零纳指）</span>
          </div>
          <div className="dual-holdings-grid" aria-label="F5与F3双刹车防守升级版持仓明细">
            {f5Sig && renderDefenseCard('f5', f5Sig, f5Period, f5Metrics, f5LatestSw)}
            {f3Sig && renderDefenseCard('f3', f3Sig, f3Period, f3Metrics, f3LatestSw)}
          </div>
        </>
      )}

      {/* Shared 25d Score Comparison */}
      <div className="score-grid">
        <div className={`score-box ${isGrowth ? 'winner-g' : ''}`}>
          <div className="score-box-top">
            <span className="score-title">
              {pack.growth_label}
              <span className="code-chip">{pack.growth_code}</span>
            </span>
            <span className={`tabular ${retTone(sig.latest_daily_return_growth)}`} style={{ fontWeight: 700, fontSize: 13 }}>
              日涨跌 {fmtPct(sig.latest_daily_return_growth, 2, true)}
            </span>
          </div>
          <div className={`score-main-val tabular ${retTone(gScore)}`}>
            得分 {fmtNum(gScore, 3)}
          </div>
          <div className="score-sub-row tabular">
            <span>25日年化斜率：{fmtPct(sig.growth_25d.annualized_slope, 1, true)}</span>
            <span>趋势稳定性 R²：{fmtNum(sig.growth_25d.r_squared, 3)}</span>
          </div>
        </div>

        <div className={`score-box ${!isGrowth ? 'winner-v' : ''}`}>
          <div className="score-box-top">
            <span className="score-title">
              {pack.value_label}
              <span className="code-chip">{pack.value_code}</span>
            </span>
            <span className={`tabular ${retTone(sig.latest_daily_return_value)}`} style={{ fontWeight: 700, fontSize: 13 }}>
              日涨跌 {fmtPct(sig.latest_daily_return_value, 2, true)}
            </span>
          </div>
          <div className={`score-main-val tabular ${retTone(vScore)}`}>
            得分 {fmtNum(vScore, 3)}
          </div>
          <div className="score-sub-row tabular">
            <span>25日年化斜率：{fmtPct(sig.value_25d.annualized_slope, 1, true)}</span>
            <span>趋势稳定性 R²：{fmtNum(sig.value_25d.r_squared, 3)}</span>
          </div>
        </div>
      </div>

      <div className="gap-row">
        <div className="gap-labels tabular">
          <span>
            领先方：<strong>{sig.score_gap >= 0 ? pack.growth_label : pack.value_label}</strong>
          </span>
          <span>
            综合得分差（成长 - 价值）：<strong>{sig.score_gap > 0 ? '+' : ''}{fmtNum(sig.score_gap, 3)}</strong>
          </span>
        </div>
        <div className="gap-track" title="得分倾向可视化条">
          <div
            className={sig.score_gap >= 0 ? 'gap-fill-g' : 'gap-fill-v'}
            style={{ width: `${Math.round(sig.score_gap >= 0 ? gShare : 100 - gShare)}%` }}
          />
        </div>
      </div>

      <div className="gv-daily-strip tabular" aria-label={`${dailyStripItems.length}套策略今日涨跌`}>
        <span className="gv-daily-label">今日涨跌</span>
        {dailyStripItems.map((item) => (
          <div key={item.stratKey} className="gv-daily-chip">
            <span>{item.label}</span>
            <strong className={retTone(item.d1)}>{fmtPct(item.d1, 2, true)}</strong>
          </div>
        ))}
      </div>

      <div className={`ref-strip ${aligned ? 'aligned' : 'diverged'}`}>
        <div>
          <strong>
            {isEtfView ? '全收益指数补充参考（480080/480081）' : '场内实盘参考（159259/159263）'}：
          </strong>
          {otherSig.current_label}（{otherSig.current_code}），得分 成长{' '}
          <span className="tabular">{fmtNum(otherSig.growth_25d.score, 3)}</span> vs 价值{' '}
          <span className="tabular">{fmtNum(otherSig.value_25d.score, 3)}</span> ·{' '}
          <strong>{aligned ? '与当前口径一致 ✓' : '存在信号分歧，请注意折溢价与跟踪误差 ⚠'}</strong>
        </div>
        <button
          type="button"
          className="ref-strip-btn"
          onClick={() => onSwitchBasis(isEtfView ? 'index_basis' : 'etf_basis')}
        >
          {isEtfView ? '查看 14 年指数完整数据 →' : '切回场内 ETF 实盘口径 →'}
        </button>
      </div>
    </section>
  );
}
