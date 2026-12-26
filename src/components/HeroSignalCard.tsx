import type { BasisKey, GvBasisPack, StrategyKey } from '../types';
import { daysUntil, fmtNum, fmtPct, retTone } from '../format';
import { resolvePeriodReturns } from '../curveUtils';

interface Props {
  activeBasis: BasisKey;
  pack: GvBasisPack;
  otherPack: GvBasisPack;
  aligned: boolean;
  onSwitchBasis: (basis: BasisKey) => void;
}

export function HeroSignalCard({
  activeBasis,
  pack,
  otherPack,
  aligned,
  onSwitchBasis,
}: Props) {
  const sig = pack.live_signal;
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
  const a3Sig = pack.a3_live_signal;
  const dailyStripItems: Array<{ label: string; stratKey: StrategyKey; d1: number | null }> = (
    [
      { label: 'R3 25日回归动量', stratKey: 'R3_REGRESS_MOM' as StrategyKey, curveKey: 'R3' as const },
      ...(pack.windows.full?.metrics?.A3_FAST_EXIT
        ? [{ label: 'A3 成长快退', stratKey: 'A3_FAST_EXIT' as StrategyKey, curveKey: 'A3' as const }]
        : []),
      { label: '50/50 月度', stratKey: 'B_5050_M' as StrategyKey, curveKey: 'M50' as const },
      { label: '50/50 季度', stratKey: 'B_5050_Q' as StrategyKey, curveKey: 'Q50' as const },
    ]
  ).map((item) => {
    const resolved = resolvePeriodReturns(
      pack.strategy_returns?.[item.stratKey],
      fullCurve.map((pt) => ({ d: pt.d, nav: pt[item.curveKey] ?? 1 })),
    );
    return { label: item.label, stratKey: item.stratKey, d1: resolved.d1 };
  });

  return (
    <section className={`card hero-card ${isGrowth ? 'is-growth' : ''}`} aria-label="R3当前信号">
      <div className={`board-action-box ${signalChanged ? 'is-buy' : 'is-hold'}`} role="status" style={{ marginBottom: 18 }}>
        <div className="board-action-box-title">今日操作结论</div>
        <div className="board-action-box-body">
          {signalChanged ? (
            <span>
              今日信号已切换 · 下一交易日开盘切换至{' '}
              <strong>{sig.current_label}（{sig.current_code}）</strong>
            </span>
          ) : (
            <span>
              今日无需操作 · 继续持有{' '}
              <strong>{sig.current_label}（{sig.current_code}）</strong>，下次周五周检{' '}
              <span className="tabular">{sig.next_check_date}</span>（{checkDays}天后）
            </span>
          )}
        </div>
      </div>

      <div className="hero-top">
        <div className="signal-badge-wrap">
          <span className="eyebrow">
            R3 · 25日回归动量周检信号（{isEtfView ? '场内实盘口径 · 默认' : '全收益指数口径 · 14年研究基准'}）
          </span>
          <div className="hero-holding">
            <span className={`holding-pill ${isGrowth ? 'growth' : 'value'}`}>
              当前持有：{sig.current_label}
              <span className="code-chip">{sig.current_code}</span>
            </span>
            {sig.both_negative_defense && (
              <span className="defense-tag">双负防守触发 → 切价值100</span>
            )}
          </div>
        </div>
        <div className="hero-meta-grid">
          <div className="hero-meta-item">
            <span>最新收盘日</span>
            <strong className="tabular">{pack.latest_date}</strong>
          </div>
          <div className="hero-meta-item">
            <span>上次切换日</span>
            <strong className="tabular">{sig.last_switch_date}</strong>
          </div>
          <div className="hero-meta-item">
            <span>下次周检（估计）</span>
            <strong className="tabular">
              {sig.next_check_date} ({checkDays}天)
            </strong>
          </div>
        </div>
      </div>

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

      <div className="gv-daily-strip tabular" aria-label="三套策略今日涨跌">
        <span className="gv-daily-label">今日涨跌</span>
        {dailyStripItems.map((item) => (
          <div key={item.stratKey} className="gv-daily-chip">
            <span>{item.label}</span>
            <strong className={retTone(item.d1)}>{fmtPct(item.d1, 2, true)}</strong>
          </div>
        ))}
      </div>

      {a3Sig && (
        <div
          className={`ref-strip ${a3Sig.fast_exit_active ? 'diverged' : 'aligned'}`}
          style={{ marginTop: 10, borderColor: 'rgba(31, 106, 110, 0.28)', background: '#eef6f6', color: '#154c4f' }}
        >
          <div>
            <strong>A3 成长快退（并行前向观察 · 周五进 / 非周五破位快退）：</strong>
            当前持有 <strong>{a3Sig.current_label}（{a3Sig.current_code}）</strong> · 上次切换{' '}
            <span className="tabular">{a3Sig.last_switch_date}</span> ·{' '}
            <strong>
              {a3Sig.fast_exit_active
                ? '已触发周中快退 → 价值100'
                : a3Sig.signal_changed_today
                  ? '今日触发切换'
                  : '与 R3 同步'}
            </strong>
          </div>
        </div>
      )}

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
