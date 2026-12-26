import { useState } from 'react';
import type { GvBasisPack, SnapshotData } from '../types';
import { daysUntil, fmtPct, retTone } from '../format';

interface Props {
  pack: GvBasisPack;
  spotPrices: SnapshotData['etf_spot_prices'];
  onOpenPlanner?: () => void;
}

export function RebalanceHelper({ pack, spotPrices, onOpenPlanner }: Props) {
  const [capital, setCapital] = useState<number>(100000);
  const m = pack.rebalance_assistant.monthly_5050;
  const q = pack.rebalance_assistant.quarterly_5050;
  const gPx = spotPrices['159259']?.close || 0;
  const vPx = spotPrices['159263']?.close || 0;

  const half = Math.max(0, capital) / 2;
  const gLots = gPx > 0 ? Math.floor(half / (gPx * 100)) * 100 : 0;
  const vLots = vPx > 0 ? Math.floor(half / (vPx * 100)) * 100 : 0;
  const used = gLots * gPx + vLots * vPx;
  const cashLeft = Math.max(0, capital - used);

  const renderDrift = (title: string, desc: string, d: typeof m) => {
    const gPct = Number.isFinite(d.drifted_growth_weight) ? Math.max(0, Math.min(100, d.drifted_growth_weight * 100)) : 0;
    const vPct = Number.isFinite(d.drifted_value_weight) ? Math.max(0, Math.min(100, d.drifted_value_weight * 100)) : 0;
    return (
    <div className="drift-card">
      <div className="drift-head">
        <strong>{title}</strong>
        <span>下次：{d.next_rebal_date}（{daysUntil(d.next_rebal_date, pack.latest_date)}天）</span>
      </div>
      <div className="drift-bar" aria-label={`${title}漂移权重`}>
        <div className="drift-bar-g" style={{ width: `${gPct.toFixed(1)}%` }} />
        <div className="drift-bar-v" style={{ width: `${vPct.toFixed(1)}%` }} />
      </div>
      <div className="drift-legend tabular">
        <span style={{ color: 'var(--growth)' }}>
          成长 {fmtPct(d.drifted_growth_weight, 1)}{' '}
          <small className={retTone(d.growth_since_rebal)}>({fmtPct(d.growth_since_rebal, 1, true)})</small>
        </span>
        <span style={{ color: 'var(--value)' }}>
          价值 {fmtPct(d.drifted_value_weight, 1)}{' '}
          <small className={retTone(d.value_since_rebal)}>({fmtPct(d.value_since_rebal, 1, true)})</small>
        </span>
      </div>
      <p className="card-desc" style={{ marginTop: 8 }}>
        {desc} · 上次调仓：{d.last_rebal_date} · 偏离：{fmtPct(Math.abs(d.drift_pct), 2)}
      </p>
    </div>
    );
  };

  return (
    <section className="card" aria-label="50/50再平衡助手">
      <div className="card-head">
        <div>
          <h2>50/50 定期再平衡助手</h2>
          <p className="card-desc">追踪自上次月末 / 季末调仓后的实际权重漂移（严格按收盘价计算）。</p>
        </div>
        {onOpenPlanner && (
          <button type="button" className="btn-ghost" onClick={onOpenPlanner}>
            发工资加仓 / 结合已有持仓计算 →
          </button>
        )}
      </div>

      <div className="grid-2">
        {renderDrift('50/50 月度再平衡', '每月末最后一个交易日收盘检查，次日开盘恢复等权', m)}
        {renderDrift('50/50 季度再平衡', '每季末调仓（更低换手，14年研究年化与月度接近）', q)}
      </div>

      <div className="calc-box">
        <div className="calc-top">
          <div>
            <strong style={{ fontSize: 13.5 }}>纯本地 50/50 建仓试算器（100股整数手）</strong>
            <div className="card-desc">仅在浏览器本地计算，不会上传任何资金信息 · 现价参考 {spotPrices['159259']?.date}</div>
          </div>
          <label className="calc-input-group">
            计划金额（元）：
            <input
              type="number"
              min={1000}
              step={10000}
              value={capital}
              onChange={(e) => setCapital(Math.max(0, Number(e.target.value) || 0))}
            />
          </label>
        </div>
        <div className="calc-grid tabular">
          <div className="calc-stat">
            <small>成长ETF易方达 (159259) · ¥{gPx.toFixed(3)}</small>
            <strong style={{ color: 'var(--growth)' }}>
              {gLots.toLocaleString()} 股（约 ¥{(gLots * gPx).toFixed(0)}）
            </strong>
          </div>
          <div className="calc-stat">
            <small>价值ETF易方达 (159263) · ¥{vPx.toFixed(3)}</small>
            <strong style={{ color: 'var(--value)' }}>
              {vLots.toLocaleString()} 股（约 ¥{(vLots * vPx).toFixed(0)}）
            </strong>
          </div>
          <div className="calc-stat">
            <small>预计剩余零钱（未计佣金）</small>
            <strong>¥{cashLeft.toFixed(0)}</strong>
          </div>
        </div>
      </div>
    </section>
  );
}
