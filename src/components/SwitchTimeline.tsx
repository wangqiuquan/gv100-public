import { useState } from 'react';
import type { GvBasisPack } from '../types';
import { fmtNum, fmtPct, retTone } from '../format';

interface Props {
  pack: GvBasisPack;
}

const DIR_LABELS: Record<string, { text: string; cls: string }> = {
  G_TO_V: { text: '成长 → 价值', cls: 'v' },
  V_TO_G: { text: '价值 → 成长', cls: 'g' },
  INIT_G: { text: '初始持有成长', cls: 'g' },
  INIT_V: { text: '初始持有价值', cls: 'v' },
  TO_G: { text: '切换 → 成长', cls: 'g' },
  TO_V: { text: '切换 → 价值', cls: 'v' },
  TO_DEF: { text: '触发风控 → 防守', cls: 'def' },
  REBAL: { text: '仓位/袖套再平衡', cls: 'rebal' },
  INIT: { text: '初始建仓', cls: 'v' },
};

export function SwitchTimeline({ pack }: Props) {
  const [tab, setTab] = useState<'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50'>('R3');
  const r3 = pack.switch_history.R3_REGRESS_MOM ?? [];
  const a3 = pack.switch_history.A3_FAST_EXIT ?? [];
  const f5 = pack.switch_history.F5_DYN_DEFENSE ?? [];
  const f3 = pack.switch_history.F3_CN_BG ?? [];
  const m50 = pack.switch_history.B_5050_M ?? [];
  const q50 = pack.switch_history.B_5050_Q ?? [];
  const effectiveTab: 'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50' =
    (tab === 'A3' && a3.length === 0) ||
    (tab === 'F5' && f5.length === 0) ||
    (tab === 'F3' && f3.length === 0)
      ? 'R3'
      : tab;
  const activeSwitchList =
    effectiveTab === 'A3' ? a3 : effectiveTab === 'F5' ? f5 : effectiveTab === 'F3' ? f3 : r3;
  const isSwitchTab = effectiveTab === 'R3' || effectiveTab === 'A3' || effectiveTab === 'F5' || effectiveTab === 'F3';

  return (
    <section className="card" aria-label="历次切换与调仓流水">
      <div className="card-head">
        <div>
          <h2>历次切换与调仓流水</h2>
          <p className="card-desc">
            口径：{pack.growth_label}({pack.growth_code}) × {pack.value_label}({pack.value_code}) · 收盘出信号、次日开盘成交
          </p>
        </div>
        <div className="segmented">
          <button type="button" className={effectiveTab === 'R3' ? 'active' : ''} onClick={() => setTab('R3')}>
            R3 切换 ({r3.length})
          </button>
          {a3.length > 0 && (
            <button type="button" className={effectiveTab === 'A3' ? 'active' : ''} onClick={() => setTab('A3')}>
              A3 切换 ({a3.length})
            </button>
          )}
          {f5.length > 0 && (
            <button type="button" className={effectiveTab === 'F5' ? 'active' : ''} onClick={() => setTab('F5')}>
              F5 调仓 ({f5.length})
            </button>
          )}
          {f3.length > 0 && (
            <button type="button" className={effectiveTab === 'F3' ? 'active' : ''} onClick={() => setTab('F3')}>
              F3 调仓 ({f3.length})
            </button>
          )}
          <button type="button" className={effectiveTab === 'M50' ? 'active' : ''} onClick={() => setTab('M50')}>
            50/50 月度 ({m50.length})
          </button>
          <button type="button" className={effectiveTab === 'Q50' ? 'active' : ''} onClick={() => setTab('Q50')}>
            50/50 季度 ({q50.length})
          </button>
        </div>
      </div>

      {isSwitchTab ? (
        <div className="table-scroll-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>成交日</th>
                <th>信号日</th>
                <th>切换方向</th>
                <th>调入标的</th>
                <th className="num">持有天数</th>
                <th className="num">该段收益</th>
                <th className="num">累计净值</th>
              </tr>
            </thead>
            <tbody>
              {activeSwitchList.map((ev, i) => {
                const dm = DIR_LABELS[ev.direction] ?? { text: ev.direction, cls: 'v' };
                return (
                  <tr key={`${effectiveTab}-${ev.date}-${i}`}>
                    <td className="tabular">{ev.date}</td>
                    <td className="tabular" style={{ color: 'var(--ink-muted)' }}>{ev.signal_date}</td>
                    <td><span className={`switch-badge ${dm.cls}`}>{dm.text}</span></td>
                    <td>{ev.target} <span className="code-chip">{ev.target_code}</span></td>
                    <td className="num">{ev.holding_days} 天</td>
                    <td className={`num ${retTone(ev.segment_return)}`}><strong>{fmtPct(ev.segment_return, 2, true)}</strong></td>
                    <td className="num">{fmtNum(ev.nav, 3)}</td>
                  </tr>
                );
              })}
              {!activeSwitchList.length && (
                <tr><td colSpan={7} style={{ textAlign: 'center', color: 'var(--ink-muted)' }}>暂无切换记录</td></tr>
              )}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="table-scroll-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>调仓日</th>
                <th>信号日</th>
                <th className="num">调仓前成长占比</th>
                <th className="num">目标占比</th>
                <th className="num">双边换手</th>
                <th className="num">累计净值</th>
              </tr>
            </thead>
            <tbody>
              {(effectiveTab === 'M50' ? m50 : q50).map((ev, i) => (
                <tr key={`${ev.date}-${i}`}>
                  <td className="tabular">{ev.date}</td>
                  <td className="tabular" style={{ color: 'var(--ink-muted)' }}>{ev.signal_date}</td>
                  <td className="num">{fmtPct(ev.pre_g, 2)}</td>
                  <td className="num">50% / 50%</td>
                  <td className="num">{fmtPct(ev.turnover, 2)}</td>
                  <td className="num">{fmtNum(ev.nav, 3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
