import { useEffect, useRef, useState } from 'react';
import type { BasisKey, SnapshotData } from './types';
import { HeroSignalCard } from './components/HeroSignalCard';
import { RebalanceHelper } from './components/RebalanceHelper';
import { PerformanceChart } from './components/PerformanceChart';
import { SwitchTimeline } from './components/SwitchTimeline';
import { MarketRegimeStrip } from './components/MarketRegimeStrip';
import { FocusMonitorBoard } from './components/FocusMonitorBoard';
import { CashInflowPlanner } from './components/CashInflowPlanner';
import { M3SniperBoard } from './components/M3SniperBoard';
import { P48FortressBoard } from './components/P48FortressBoard';
import { P59SchmittBoard } from './components/P59SchmittBoard';
import { P61RelayBoard } from './components/P61RelayBoard';
import { P63SchmittRelayBoard } from './components/P63SchmittRelayBoard';
import { DailyOverviewBoard } from './components/DailyOverviewBoard';
import { LiveLedgerBoard } from './components/LiveLedgerBoard';
import { SystemHealthDrawer } from './components/SystemHealthDrawer';
import { DisclaimerFooter } from './components/DisclaimerFooter';
import { ErrorBoundary } from './components/ErrorBoundary';
import type { M3KlineMap, M3SnapshotData } from './m3Types';
import type { P48SnapshotData } from './p48Types';
import type { P59SnapshotData } from './p59Types';
import type { P61SnapshotData } from './p61Types';
import type { P63SnapshotData } from './p63Types';

type MainTab = 'overview' | 'gv100' | 'focus' | 'm3' | 'p48' | 'p59' | 'p61' | 'p63' | 'planner' | 'ledger';

function readTabFromHash(): MainTab {
  if (typeof window === 'undefined') return 'gv100';
  const h = window.location.hash.replace(/^#/, '');
  if (
    h === 'overview' ||
    h === 'focus' ||
    h === 'planner' ||
    h === 'ledger' ||
    h === 'gv100' ||
    h === 'm3' ||
    h === 'p48' ||
    h === 'p59' ||
    h === 'p61' ||
    h === 'p63'
  ) {
    return h;
  }
  return 'gv100';
}

export function App() {
  const [data, setData] = useState<SnapshotData | null>(null);
  const [m3Data, setM3Data] = useState<M3SnapshotData | null>(null);
  const [m3Klines, setM3Klines] = useState<M3KlineMap | null>(null);
  const [m3Error, setM3Error] = useState<string>('');
  const [p48Data, setP48Data] = useState<P48SnapshotData | null>(null);
  const [p48Klines, setP48Klines] = useState<M3KlineMap | null>(null);
  const [p48Error, setP48Error] = useState<string>('');
  const [p59Data, setP59Data] = useState<P59SnapshotData | null>(null);
  const [p59Klines, setP59Klines] = useState<M3KlineMap | null>(null);
  const [p59Error, setP59Error] = useState<string>('');
  const [p61Data, setP61Data] = useState<P61SnapshotData | null>(null);
  const [p61Klines, setP61Klines] = useState<M3KlineMap | null>(null);
  const [p61Error, setP61Error] = useState<string>('');
  const [p63Data, setP63Data] = useState<P63SnapshotData | null>(null);
  const [p63Klines, setP63Klines] = useState<M3KlineMap | null>(null);
  const [p63Error, setP63Error] = useState<string>('');
  const [error, setError] = useState<string>('');
  const [healthDrawerOpen, setHealthDrawerOpen] = useState(false);
  const [mainTab, setMainTab] = useState<MainTab>(() => readTabFromHash());
  const [basis, setBasis] = useState<BasisKey>('etf_basis');
  const [plannerStrategyId, setPlannerStrategyId] = useState<string>('GV100_5050_M');
  const [focusStrategyId, setFocusStrategyId] = useState<string>('');
  const [m3StrategyId, setM3StrategyId] = useState<string>('');
  const [p48StrategyId, setP48StrategyId] = useState<string>('');
  const [p59StrategyId, setP59StrategyId] = useState<string>('');
  const [p61StrategyId, setP61StrategyId] = useState<string>('');
  const [p63StrategyId, setP63StrategyId] = useState<string>('');
  const navRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const activeBtn = navRef.current?.querySelector('.nav-tab.active') as HTMLElement | null;
    activeBtn?.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
  }, [mainTab]);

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

  const jumpToStrategy = (tab: 'gv100' | 'focus' | 'm3' | 'p48' | 'p59' | 'p61' | 'p63', strategyId: string) => {
    if (tab === 'focus') {
      setFocusStrategyId(strategyId);
    } else if (tab === 'm3') {
      setM3StrategyId(strategyId);
    } else if (tab === 'p48') {
      setP48StrategyId(strategyId);
    } else if (tab === 'p59') {
      setP59StrategyId(strategyId);
    } else if (tab === 'p61') {
      setP61StrategyId(strategyId);
    } else if (tab === 'p63') {
      setP63StrategyId(strategyId);
    }
    selectMainTab(tab);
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

  const needsM3Snapshot =
    mainTab === 'overview' || mainTab === 'ledger' || mainTab === 'm3' || mainTab === 'planner' || healthDrawerOpen;

  useEffect(() => {
    if (!needsM3Snapshot || m3Data) return;
    let cancelled = false;
    setM3Error('');
    fetch('./data/m3-snapshot.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`M3 snapshot HTTP ${r.status}`);
        return r.json() as Promise<M3SnapshotData>;
      })
      .then((snap) => {
        if (!cancelled) {
          setM3Data(snap);
        }
      })
      .catch((err) => {
        if (!cancelled) setM3Error(err instanceof Error ? err.message : 'M3 数据加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, [needsM3Snapshot, m3Data]);

  useEffect(() => {
    if (mainTab !== 'm3' || m3Klines) return;
    let cancelled = false;
    fetch('./data/m3-klines.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`M3 klines HTTP ${r.status}`);
        return r.json() as Promise<M3KlineMap>;
      })
      .then((kl) => {
        if (!cancelled) {
          setM3Klines(kl);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          console.warn('M3 klines fetch failed:', err);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [mainTab, m3Klines]);

  const needsP48Snapshot = mainTab === 'overview' || mainTab === 'ledger' || mainTab === 'p48' || healthDrawerOpen;

  useEffect(() => {
    if (!needsP48Snapshot || p48Data) return;
    let cancelled = false;
    setP48Error('');
    fetch('./data/p48-snapshot.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P48 snapshot HTTP ${r.status}`);
        return r.json() as Promise<P48SnapshotData>;
      })
      .then((snap) => {
        if (!cancelled) {
          setP48Data(snap);
        }
      })
      .catch((err) => {
        if (!cancelled) setP48Error(err instanceof Error ? err.message : 'P48 数据加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, [needsP48Snapshot, p48Data]);

  useEffect(() => {
    if (mainTab !== 'p48' || p48Klines) return;
    let cancelled = false;
    fetch('./data/p48-klines.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P48 klines HTTP ${r.status}`);
        return r.json() as Promise<M3KlineMap>;
      })
      .then((kl) => {
        if (!cancelled) {
          setP48Klines(kl);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          console.warn('P48 klines fetch failed:', err);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [mainTab, p48Klines]);

  const needsP59Snapshot = mainTab === 'overview' || mainTab === 'ledger' || mainTab === 'p59' || healthDrawerOpen;

  useEffect(() => {
    if (!needsP59Snapshot || p59Data) return;
    let cancelled = false;
    setP59Error('');
    fetch('./data/p59-snapshot.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P59 snapshot HTTP ${r.status}`);
        return r.json() as Promise<P59SnapshotData>;
      })
      .then((snap) => {
        if (!cancelled) {
          setP59Data(snap);
        }
      })
      .catch((err) => {
        if (!cancelled) setP59Error(err instanceof Error ? err.message : 'P59 数据加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, [needsP59Snapshot, p59Data]);

  useEffect(() => {
    if (mainTab !== 'p59' || p59Klines) return;
    let cancelled = false;
    fetch('./data/p59-klines.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P59 klines HTTP ${r.status}`);
        return r.json() as Promise<M3KlineMap>;
      })
      .then((kl) => {
        if (!cancelled) {
          setP59Klines(kl);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          console.warn('P59 klines fetch failed:', err);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [mainTab, p59Klines]);

  const needsP61Snapshot = mainTab === 'overview' || mainTab === 'ledger' || mainTab === 'p61' || healthDrawerOpen;

  useEffect(() => {
    if (!needsP61Snapshot || p61Data) return;
    let cancelled = false;
    setP61Error('');
    fetch('./data/p61-snapshot.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P61 snapshot HTTP ${r.status}`);
        return r.json() as Promise<P61SnapshotData>;
      })
      .then((snap) => {
        if (!cancelled) {
          setP61Data(snap);
        }
      })
      .catch((err) => {
        if (!cancelled) setP61Error(err instanceof Error ? err.message : 'P61 数据加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, [needsP61Snapshot, p61Data]);

  useEffect(() => {
    if (mainTab !== 'p61' || p61Klines) return;
    let cancelled = false;
    fetch('./data/p61-klines.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P61 klines HTTP ${r.status}`);
        return r.json() as Promise<M3KlineMap>;
      })
      .then((kl) => {
        if (!cancelled) {
          setP61Klines(kl);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          console.warn('P61 klines fetch failed:', err);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [mainTab, p61Klines]);

  const needsP63Snapshot = mainTab === 'overview' || mainTab === 'ledger' || mainTab === 'p63' || healthDrawerOpen;

  useEffect(() => {
    if (!needsP63Snapshot || p63Data) return;
    let cancelled = false;
    setP63Error('');
    fetch('./data/p63-snapshot.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P63 snapshot HTTP ${r.status}`);
        return r.json() as Promise<P63SnapshotData>;
      })
      .then((snap) => {
        if (!cancelled) {
          setP63Data(snap);
        }
      })
      .catch((err) => {
        if (!cancelled) setP63Error(err instanceof Error ? err.message : 'P63 数据加载失败');
      });
    return () => {
      cancelled = true;
    };
  }, [needsP63Snapshot, p63Data]);

  useEffect(() => {
    if (mainTab !== 'p63' || p63Klines) return;
    let cancelled = false;
    fetch('./data/p63-klines.json', { cache: 'no-store' })
      .then((r) => {
        if (!r.ok) throw new Error(`P63 klines HTTP ${r.status}`);
        return r.json() as Promise<M3KlineMap>;
      })
      .then((kl) => {
        if (!cancelled) {
          setP63Klines(kl);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          console.warn('P63 klines fetch failed:', err);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [mainTab, p63Klines]);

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
          <div className="masthead-tier1">
            <button
              type="button"
              className="brand"
              onClick={() => selectMainTab('overview')}
              title="返回每日总览"
            >
              <div className="brand-mark">GV</div>
              <div>
                <h1>成长100 × 价值100<span className="hide-mobile"> · 公网轮动看板</span></h1>
                <div className="brand-sub">公开数据 · 零后端 · 交易日自动更新</div>
              </div>
            </button>

            <div className="masthead-actions">
              <SystemHealthDrawer
                data={data}
                m3Data={m3Data}
                p48Data={p48Data}
                p59Data={p59Data}
                p61Data={p61Data}
                p63Data={p63Data}
                errors={{ m3: m3Error, p48: p48Error, p59: p59Error, p61: p61Error, p63: p63Error }}
                onOpenChange={setHealthDrawerOpen}
              />
              <button
                type="button"
                className={`masthead-secondary-btn ${mainTab === 'ledger' ? 'active' : ''}`}
                onClick={() => selectMainTab('ledger')}
              >
                实盘账本
              </button>
              <button
                type="button"
                className={`masthead-cta ${mainTab === 'planner' ? 'active' : ''}`}
                onClick={() => selectMainTab('planner')}
              >
                发工资 / 加仓
              </button>
            </div>
          </div>

          <div className="masthead-tier2">
            <div className="nav-scroll-wrap">
              <nav ref={navRef} className="nav-tabs" aria-label="主视图切换">
                <button
                  type="button"
                  data-nav="overview"
                  className={`nav-tab ${mainTab === 'overview' ? 'active' : ''}`}
                  onClick={() => selectMainTab('overview')}
                >
                  每日总览
                </button>

                <span className="nav-divider" aria-hidden="true" />

                <button
                  type="button"
                  data-nav="gv100"
                  className={`nav-tab ${mainTab === 'gv100' ? 'active' : ''}`}
                  onClick={() => selectMainTab('gv100')}
                >
                  成长×价值
                </button>
                <button
                  type="button"
                  data-nav="focus"
                  className={`nav-tab ${mainTab === 'focus' ? 'active' : ''}`}
                  onClick={() => selectMainTab('focus')}
                >
                  实盘精选
                </button>

                <span className="nav-divider" aria-hidden="true" />

                <button
                  type="button"
                  data-nav="p63"
                  className={`nav-tab ${mainTab === 'p63' ? 'active' : ''}`}
                  onClick={() => selectMainTab('p63')}
                >
                  迟滞接力
                  <span className="nav-tab-code">P63</span>
                  <span className="nav-tab-star" aria-label="主力推荐">★</span>
                </button>
                <button
                  type="button"
                  data-nav="p61"
                  className={`nav-tab ${mainTab === 'p61' ? 'active' : ''}`}
                  onClick={() => selectMainTab('p61')}
                >
                  现金流
                  <span className="nav-tab-code">P61</span>
                </button>
                <button
                  type="button"
                  data-nav="p59"
                  className={`nav-tab ${mainTab === 'p59' ? 'active' : ''}`}
                  onClick={() => selectMainTab('p59')}
                >
                  施密特
                  <span className="nav-tab-code">P59</span>
                </button>
                <button
                  type="button"
                  data-nav="p48"
                  className={`nav-tab ${mainTab === 'p48' ? 'active' : ''}`}
                  onClick={() => selectMainTab('p48')}
                >
                  低波股息
                  <span className="nav-tab-code">P48</span>
                </button>
                <button
                  type="button"
                  data-nav="m3"
                  className={`nav-tab ${mainTab === 'm3' ? 'active' : ''}`}
                  onClick={() => selectMainTab('m3')}
                >
                  冰点狙击
                  <span className="nav-tab-code">M3</span>
                </button>
              </nav>
            </div>
          </div>
        </div>
      </header>

      <main>
        <ErrorBoundary key={mainTab}>
        {mainTab === 'overview' ? (
          <DailyOverviewBoard
            data={data}
            m3Data={m3Data}
            m3Error={m3Error}
            p48Data={p48Data}
            p48Error={p48Error}
            p59Data={p59Data}
            p59Error={p59Error}
            p61Data={p61Data}
            p61Error={p61Error}
            p63Data={p63Data}
            p63Error={p63Error}
            activeBasis={basis}
            onSwitchBasis={setBasis}
            onJumpToStrategy={jumpToStrategy}
          />
        ) : mainTab === 'gv100' ? (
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
                {(() => {
                  const gPx = data.etf_spot_prices?.['159259']?.close;
                  const vPx = data.etf_spot_prices?.['159263']?.close;
                  const gTxt = typeof gPx === 'number' && Number.isFinite(gPx) && gPx > 0 ? `¥${gPx.toFixed(3)}` : '—';
                  const vTxt = typeof vPx === 'number' && Number.isFinite(vPx) && vPx > 0 ? `¥${vPx.toFixed(3)}` : '—';
                  return `实盘价参考：成长 159259 ${gTxt} · 价值 159263 ${vTxt}`;
                })()}
              </span>
            </div>

            <HeroSignalCard
              activeBasis={basis}
              pack={activePack}
              otherPack={otherPack}
              spotPrices={data.etf_spot_prices}
              allSpotPrices={data.spot_prices}
              aligned={data.signal_alignment.aligned}
              onSwitchBasis={setBasis}
              onOpenPlanner={openPlanner}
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
            qdiiMonitor={data.qdii_monitor}
            initialStrategyId={focusStrategyId}
            onOpenPlanner={openPlanner}
          />
        ) : mainTab === 'm3' ? (
          m3Error ? (
            <div className="loading-box">M3 策略快照读取失败：{m3Error}</div>
          ) : m3Data ? (
            <M3SniperBoard data={m3Data} klines={m3Klines} initialStrategyId={m3StrategyId} />
          ) : (
            <div className="loading-box">正在加载主板 M3 狙击策略与个股 K 线…</div>
          )
        ) : mainTab === 'p48' ? (
          p48Error ? (
            <div className="loading-box">P48 低波股息快照读取失败：{p48Error}</div>
          ) : p48Data ? (
            <P48FortressBoard data={p48Data} klines={p48Klines} initialStrategyId={p48StrategyId} />
          ) : (
            <div className="loading-box">正在加载独立 P48_1 低波股息堡垒策略与个股 K 线…</div>
          )
        ) : mainTab === 'p59' ? (
          p59Error ? (
            <div className="loading-box">P59 施密特轮动快照读取失败：{p59Error}</div>
          ) : p59Data ? (
            <P59SchmittBoard data={p59Data} klines={p59Klines} initialStrategyId={p59StrategyId} />
          ) : (
            <div className="loading-box">正在加载 Phase 59 施密特无相位轮动策略与个股 K 线…</div>
          )
        ) : mainTab === 'p61' ? (
          p61Error ? (
            <div className="loading-box">P61 现金流接力快照读取失败：{p61Error}</div>
          ) : p61Data ? (
            <P61RelayBoard data={p61Data} klines={p61Klines} initialStrategyId={p61StrategyId} />
          ) : (
            <div className="loading-box">正在加载 Phase 61 现金流接力策略与个股 K 线…</div>
          )
        ) : mainTab === 'p63' ? (
          p63Error ? (
            <div className="loading-box">P63 迟滞接力快照读取失败：{p63Error}</div>
          ) : p63Data ? (
            <P63SchmittRelayBoard data={p63Data} klines={p63Klines} initialStrategyId={p63StrategyId} />
          ) : (
            <div className="loading-box">正在加载 Phase 63（P63_2）迟滞接力策略与个股 K 线…</div>
          )
        ) : mainTab === 'ledger' ? (
          <LiveLedgerBoard
            data={data}
            m3Data={m3Data}
            p48Data={p48Data}
            p59Data={p59Data}
            p61Data={p61Data}
            p63Data={p63Data}
            onJumpToStrategy={jumpToStrategy}
            onOpenPlanner={openPlanner}
          />
        ) : (
          <CashInflowPlanner
            data={data}
            initialStrategyId={plannerStrategyId}
            onSelectStrategyId={setPlannerStrategyId}
            fallbackCnQuotes={m3Data?.etf_latest_prices?.USHJ511220 ? { USHJ511220: m3Data.etf_latest_prices.USHJ511220 } : undefined}
          />
        )}
        </ErrorBoundary>
      </main>

      <DisclaimerFooter meta={data.meta} />

      <nav className="mobile-bottom-nav" aria-label="移动端快捷导航">
        <button
          type="button"
          className={`mobile-nav-item ${mainTab === 'overview' ? 'active' : ''}`}
          onClick={() => selectMainTab('overview')}
          aria-current={mainTab === 'overview' ? 'page' : undefined}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="3" y="3" width="7" height="7" rx="1.5" />
            <rect x="14" y="3" width="7" height="7" rx="1.5" />
            <rect x="3" y="14" width="7" height="7" rx="1.5" />
            <rect x="14" y="14" width="7" height="7" rx="1.5" />
          </svg>
          <span>总览</span>
        </button>
        <button
          type="button"
          className={`mobile-nav-item ${mainTab === 'p63' ? 'active' : ''}`}
          onClick={() => selectMainTab('p63')}
          aria-current={mainTab === 'p63' ? 'page' : undefined}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <polyline points="22 7 13.5 15.5 8.5 10.5 2 17" />
            <polyline points="16 7 22 7 22 13" />
          </svg>
          <span>P63主攻</span>
        </button>
        <button
          type="button"
          className={`mobile-nav-item ${mainTab === 'ledger' ? 'active' : ''}`}
          onClick={() => selectMainTab('ledger')}
          aria-current={mainTab === 'ledger' ? 'page' : undefined}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
            <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
            <line x1="9" y1="8" x2="15" y2="8" />
            <line x1="9" y1="12" x2="15" y2="12" />
          </svg>
          <span>实盘账本</span>
        </button>
        <button
          type="button"
          className={`mobile-nav-item ${mainTab === 'planner' ? 'active' : ''}`}
          onClick={() => selectMainTab('planner')}
          aria-current={mainTab === 'planner' ? 'page' : undefined}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="4" y="2" width="16" height="20" rx="2" />
            <line x1="8" y1="6" x2="16" y2="6" />
            <line x1="8" y1="11" x2="10" y2="11" />
            <line x1="14" y1="11" x2="16" y2="11" />
            <line x1="8" y1="15" x2="10" y2="15" />
            <line x1="14" y1="15" x2="16" y2="15" />
            <line x1="8" y1="19" x2="16" y2="19" />
          </svg>
          <span>计算器</span>
        </button>
      </nav>
    </div>
  );
}
