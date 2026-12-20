import { useEffect, useState } from 'react';
import type { BasisKey, SnapshotData } from './types';
import { fmtDateTime } from './format';
import { HeroSignalCard } from './components/HeroSignalCard';
import { RebalanceHelper } from './components/RebalanceHelper';
import { PerformanceChart } from './components/PerformanceChart';
import { SwitchTimeline } from './components/SwitchTimeline';
import { MarketRegimeStrip } from './components/MarketRegimeStrip';
import { FocusMonitorBoard } from './components/FocusMonitorBoard';
import { CashInflowPlanner } from './components/CashInflowPlanner';
import { M3SniperBoard } from './components/M3SniperBoard';
import { DisclaimerFooter } from './components/DisclaimerFooter';
import type { M3KlineMap, M3SnapshotData } from './m3Types';

type MainTab = 'gv100' | 'focus' | 'm3' | 'planner';

function readTabFromHash(): MainTab {
  if (typeof window === 'undefined') return 'gv100';
  const h = window.location.hash.replace(/^#/, '');
  if (h === 'focus' || h === 'planner' || h === 'gv100' || h === 'm3') return h;
  return 'gv100';
}

export function App() {
  const [data, setData] = useState<SnapshotData | null>(null);
  const [m3Data, setM3Data] = useState<M3SnapshotData | null>(null);
  const [m3Klines, setM3Klines] = useState<M3KlineMap | null>(null);
  const [m3Error, setM3Error] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [mainTab, setMainTab] = useState<MainTab>(() => readTabFromHash());
  const [basis, setBasis] = useState<BasisKey>('etf_basis');
  const [plannerStrategyId, setPlannerStrategyId] = useState<string>('GV100_5050_M');

  const selectMainTab = (tab: MainTab) => {
    setMainTab(tab);
    if (typeof window !== 'undefined' && window.location.hash !== `#${tab}`) {
      window.history.replaceState(null, '', `#${tab}`);
    }
  };

  const openPlanner = (strategyId: string) => {
    setPlannerStrategyId(strategyId);
    selectMainTab('planner');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  useEffect(() => {
    const onHashChange = () => setMainTab(readTabFromHash());
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetch('./data/gv100-snapshot.json', { cache: 'no-store' })
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<SnapshotData>;
      })
      .then((json) => {
        if (!cancelled) {
          setData(json);
          setBasis(json.meta.default_basis || 'etf_basis');
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : '数据加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (mainTab !== 'm3' || m3Data) return;
    let cancelled = false;
    Promise.all([
      fetch('./data/m3-snapshot.json', { cache: 'no-store' }).then((r) => {
        if (!r.ok) throw new Error(`M3 snapshot HTTP ${r.status}`);
        return r.json() as Promise<M3SnapshotData>;
      }),
      fetch('./data/m3-klines.json', { cache: 'no-store' }).then((r) => {
        if (!r.ok) throw new Error(`M3 klines HTTP ${r.status}`);
        return r.json() as Promise<M3KlineMap>;
      }),
    ])
      .then(([snap, kl]) => {
        if (!cancelled) {
          setM3Data(snap);
          setM3Klines(kl);
        }
      })
      .catch((err) => {
        if (!cancelled) setM3Error(err instanceof Error ? err.message : 'M3 数据加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, [mainTab, m3Data]);

  if (error) {
    return (
      <div className="page-shell">
        <div className="loading-box">快照数据读取失败：{error}</div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="page-shell">
        <div className="loading-box">正在加载最新轮动快照…</div>
      </div>
    );
  }

  const activePack = basis === 'etf_basis' ? data.gv100.etf_basis : data.gv100.index_basis;
  const otherPack = basis === 'etf_basis' ? data.gv100.index_basis : data.gv100.etf_basis;

  return (
    <div className="page-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-mark">GV</div>
            <div>
              <h1>成长100 × 价值100 · 公网轮动看板</h1>
              <div className="brand-sub">公开数据 · 零后端 · 交易日自动更新</div>
            </div>
          </div>

          <nav className="nav-tabs" aria-label="主视图切换">
            <button
              type="button"
              className={`nav-tab ${mainTab === 'gv100' ? 'active' : ''}`}
              onClick={() => selectMainTab('gv100')}
            >
              成长 × 价值（3套）
            </button>
            <button
              type="button"
              className={`nav-tab ${mainTab === 'focus' ? 'active' : ''}`}
              onClick={() => selectMainTab('focus')}
            >
              实盘精选（{data.focus_strategies.length}只）
            </button>
            <button
              type="button"
              className={`nav-tab ${mainTab === 'm3' ? 'active' : ''}`}
              onClick={() => selectMainTab('m3')}
            >
              主板 M3 狙击（3套）
            </button>
            <button
              type="button"
              className={`nav-tab ${mainTab === 'planner' ? 'active' : ''}`}
              onClick={() => selectMainTab('planner')}
            >
              发工资 / 加仓计算
            </button>
          </nav>

          <div className="freshness-pill tabular">
            <span className="dot-live" />
            最新：{data.meta.latest_trade_date} · 更新于 {fmtDateTime(data.meta.generated_at).replace(' 北京时间', '')}
          </div>
        </div>
      </header>

      <main>
        {mainTab === 'gv100' ? (
          <>
            <div className="basis-bar">
              <div className="segmented" role="group" aria-label="信号口径切换">
                <button
                  type="button"
                  className={basis === 'etf_basis' ? 'active' : ''}
                  onClick={() => setBasis('etf_basis')}
                >
                  场内 ETF 实盘口径（159259/159263 · 默认）
                </button>
                <button
                  type="button"
                  className={basis === 'index_basis' ? 'active' : ''}
                  onClick={() => setBasis('index_basis')}
                >
                  全收益指数参考（480080/480081 · 14年）
                </button>
              </div>
              <span className="card-desc tabular">
                实盘价参考：成长 159259 ¥{data.etf_spot_prices['159259'].close.toFixed(3)} · 价值 159263 ¥{data.etf_spot_prices['159263'].close.toFixed(3)}
              </span>
            </div>

            <HeroSignalCard
              activeBasis={basis}
              pack={activePack}
              otherPack={otherPack}
              aligned={data.signal_alignment.aligned}
              onSwitchBasis={setBasis}
            />

            <RebalanceHelper
              pack={activePack}
              spotPrices={data.etf_spot_prices}
              onOpenPlanner={() => openPlanner('GV100_5050_M')}
            />

            <PerformanceChart
              activeBasis={basis}
              etfPack={data.gv100.etf_basis}
              indexPack={data.gv100.index_basis}
            />

            <SwitchTimeline pack={activePack} />

            <MarketRegimeStrip regime={data.market_regime} />
          </>
        ) : mainTab === 'focus' ? (
          <FocusMonitorBoard
            strategies={data.focus_strategies}
            usFetchErrors={data.meta.us_fetch_errors}
            onOpenPlanner={openPlanner}
          />
        ) : mainTab === 'm3' ? (
          m3Error ? (
            <div className="loading-box">M3 策略快照读取失败：{m3Error}</div>
          ) : m3Data ? (
            <M3SniperBoard data={m3Data} klines={m3Klines} />
          ) : (
            <div className="loading-box">正在加载主板 M3 狙击策略与个股 K 线…</div>
          )
        ) : (
          <CashInflowPlanner
            data={data}
            initialStrategyId={plannerStrategyId}
            onSelectStrategyId={setPlannerStrategyId}
          />
        )}
      </main>

      <DisclaimerFooter meta={data.meta} />
    </div>
  );
}
