import type { SnapshotData } from '../types';
import { fmtNum, fmtPct, retTone } from '../format';

interface Props {
  regime: SnapshotData['market_regime'];
}

export function MarketRegimeStrip({ regime }: Props) {
  const tg = regime?.etf_tracking?.['159259'];
  const tv = regime?.etf_tracking?.['159263'];

  return (
    <section className="card" aria-label="风格分化与ETF偏差监控">
      <div className="card-head">
        <div>
          <h2>风格分化与场内 ETF 偏差监控</h2>
          <p className="card-desc">帮助判断是否出现指数与场内偏离，以及成长/价值是否仍处于低相关互补状态。</p>
        </div>
      </div>

      <div className="grid-3">
        <div className="regime-card">
          <small>成长100R ÷ 价值100R 比值</small>
          <strong>{fmtNum(regime.gv_ratio, 3)}</strong>
          <p>
            历史区间 [{fmtNum(regime.gv_ratio_min, 2)}, {fmtNum(regime.gv_ratio_max, 2)}] · 分位{' '}
            <strong>{fmtPct(regime.gv_ratio_percentile, 0)}</strong>
          </p>
        </div>

        <div className="regime-card">
          <small>252日滚动日频相关性</small>
          <strong className={regime.rolling_252d_corr < 0.2 ? 'tone-up' : ''}>
            {fmtNum(regime.rolling_252d_corr, 3)}
          </strong>
          <p>
            14年全期 {fmtNum(regime.daily_corr_14y, 2)} · 2024.10修订后{' '}
            <strong>{fmtNum(regime.daily_corr_post_rev, 3)}</strong>
          </p>
        </div>

        <div className="regime-card">
          <small>场内 ETF 相对全收益指数年化跟踪误差</small>
          <strong>
            {fmtPct(tg?.ann_tracking_error, 2)} / {fmtPct(tv?.ann_tracking_error, 2)}
          </strong>
          <p>
            159259 累计偏差 <span className={retTone(tg?.cum_gap_vs_tr)}>{fmtPct(tg?.cum_gap_vs_tr, 2, true)}</span> · 159263{' '}
            <span className={retTone(tv?.cum_gap_vs_tr)}>{fmtPct(tv?.cum_gap_vs_tr, 2, true)}</span>
          </p>
        </div>
      </div>
    </section>
  );
}
