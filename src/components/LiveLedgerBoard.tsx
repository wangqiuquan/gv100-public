import { useEffect, useMemo, useRef, useState } from 'react';
import { fmtPct, retTone } from '../format';
import {
  DEFAULT_LEDGER_SETTINGS,
  clearLedgerStorage,
  computeLedgerMetrics,
  computeRealVsBenchmark,
  createEmptyLedger,
  estimateTradeFee,
  extractAssetCode,
  inferAssetType,
  loadLedger,
  parseLedgerImport,
  round2,
  saveLedger,
  serializeLedger,
  sortLedgerEntries,
  type LedgerAssetType,
  type LedgerEntry,
  type LedgerEntryType,
  type LedgerSettings,
  type LedgerState,
} from '../ledger';
import type { M3SnapshotData } from '../m3Types';
import type { P48SnapshotData } from '../p48Types';
import type { P59SnapshotData } from '../p59Types';
import type { P61SnapshotData } from '../p61Types';
import type { P63SnapshotData } from '../p63Types';
import type { SnapshotData } from '../types';

export interface LiveLedgerBoardProps {
  data: SnapshotData;
  m3Data: M3SnapshotData | null;
  p48Data: P48SnapshotData | null;
  p59Data: P59SnapshotData | null;
  p61Data: P61SnapshotData | null;
  p63Data: P63SnapshotData | null;
  onJumpToStrategy?: (tab: 'gv100' | 'focus' | 'm3' | 'p48' | 'p59' | 'p61' | 'p63', strategyId: string) => void;
  onOpenPlanner?: (strategyId: string) => void;
}

interface BenchmarkOption {
  id: string;
  label: string;
  curve: Array<{ d: string; nav: number }>;
}

interface QuickSignalChip {
  key: string;
  label: string;
  sourceTag: string;
  type: 'BUY' | 'SELL';
  symbol: string;
  name: string;
  assetType: LedgerAssetType;
  price: number;
  shares?: number;
  date: string;
  note: string;
}

const TYPE_LABEL: Record<LedgerEntryType, string> = {
  DEPOSIT: '入金',
  WITHDRAW: '出金',
  BUY: '买入',
  SELL: '卖出',
  DIVIDEND: '分红',
};

function fmtMoney(v: number, digits = 2): string {
  if (!Number.isFinite(v)) return '—';
  return `¥${v.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

export function LiveLedgerBoard({
  data,
  m3Data,
  p48Data,
  p59Data,
  p61Data,
  p63Data,
  onJumpToStrategy,
  onOpenPlanner,
}: LiveLedgerBoardProps) {
  const [ledger, setLedger] = useState<LedgerState>(() => loadLedger());
  const [formType, setFormType] = useState<LedgerEntryType>('DEPOSIT');
  const [formDate, setFormDate] = useState<string>(() => p63Data?.meta.latest_trade_date || data.meta.latest_trade_date);
  const [formAmount, setFormAmount] = useState<string>('5000');
  const [formSymbol, setFormSymbol] = useState<string>('');
  const [formName, setFormName] = useState<string>('');
  const [formAssetType, setFormAssetType] = useState<LedgerAssetType>('STOCK');
  const [formShares, setFormShares] = useState<string>('100');
  const [formPrice, setFormPrice] = useState<string>('');
  const [formFeeOverride, setFormFeeOverride] = useState<string>('');
  const [formNote, setFormNote] = useState<string>('');
  const [formError, setFormError] = useState<string>('');
  const [notice, setNotice] = useState<string>('');
  const [showSettings, setShowSettings] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const formRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    saveLedger(ledger);
  }, [ledger]);

  useEffect(() => {
    if (!notice) return;
    const t = window.setTimeout(() => setNotice(''), 3500);
    return () => window.clearTimeout(t);
  }, [notice]);

  // Aggregate latest snapshot prices from all loaded packs so holdings & quick fills stay fresh
  const latestSnapshotPrices = useMemo(() => {
    const map: Record<string, number> = {};
    const put = (key: string | undefined, px: number | undefined) => {
      if (!key || typeof px !== 'number' || !Number.isFinite(px) || px <= 0) return;
      map[key] = px;
      const code = extractAssetCode(key);
      if (code) map[code] = px;
    };
    for (const [sym, sp] of Object.entries(data.spot_prices || {})) {
      put(sym, sp.close);
      put(sp.code, sp.close);
    }
    if (data.etf_spot_prices?.['159259']) put('159259', data.etf_spot_prices['159259'].close);
    if (data.etf_spot_prices?.['159263']) put('159263', data.etf_spot_prices['159263'].close);
    for (const snap of [m3Data, p48Data, p59Data, p61Data, p63Data]) {
      if (!snap) continue;
      for (const [sym, sp] of Object.entries(snap.etf_latest_prices || {})) {
        put(sym, sp.close);
      }
      for (const strat of Object.values(snap.strategies || {})) {
        for (const h of strat.held_stocks || []) {
          put(h.symbol, h.current_px);
        }
        for (const qb of strat.action?.queued_buys || []) {
          put(qb.symbol, qb.close);
        }
      }
    }
    return map;
  }, [data, m3Data, p48Data, p59Data, p61Data, p63Data]);

  // Build benchmark curves covering all 8 required benchmark IDs
  const benchmarkOptions = useMemo<BenchmarkOption[]>(() => {
    const gvPack = data.gv100.etf_basis.windows.full ?? data.gv100.index_basis.windows.full;
    const gvCurveOf = (field: 'F3' | 'F5' | 'R3' | 'A3') =>
      (gvPack?.curve ?? [])
        .map((p) => ({ d: p.d, nav: p[field] ?? NaN }))
        .filter((p) => Number.isFinite(p.nav) && p.nav > 0);
    const tupleToCurve = (pts?: Array<[string, number]>) =>
      (pts ?? [])
        .map((p) => ({ d: p[0], nav: p[1] }))
        .filter((p) => Number.isFinite(p.nav) && p.nav > 0);

    const list: BenchmarkOption[] = [
      { id: 'P63_2_10K_CB70_G30', label: 'P63.2 · 1万版 (70债30金)', curve: tupleToCurve(p63Data?.strategies?.P63_2_10K_CB70_G30?.curve) },
      { id: 'P63_2_5K_CB70_G30', label: 'P63.2 · 5千版 (70债30金)', curve: tupleToCurve(p63Data?.strategies?.P63_2_5K_CB70_G30?.curve) },
      { id: 'F3_CN_BG', label: 'GV100 · F3 纯国内债金', curve: gvCurveOf('F3') },
      { id: 'F5_DYN_DEFENSE', label: 'GV100 · F5 动态金纳债', curve: gvCurveOf('F5') },
      { id: 'R3_REGRESS_MOM', label: 'GV100 · R3 25日动量', curve: gvCurveOf('R3') },
      { id: 'A3_FAST_EXIT', label: 'GV100 · A3 成长快退', curve: gvCurveOf('A3') },
      { id: 'P48_10K_CB70_G30', label: 'P48 · 1万版 (70债30金)', curve: tupleToCurve(p48Data?.strategies?.P48_10K_CB70_G30?.curve) },
      { id: 'S14_10K_CB70_G30', label: 'M3/S14 · 1万版 (70债30金)', curve: tupleToCurve(m3Data?.strategies?.S14_10K_CB70_G30?.curve) },
    ];
    return list;
  }, [data, m3Data, p48Data, p63Data]);

  const activeBenchmark =
    benchmarkOptions.find((b) => b.id === ledger.settings.benchmarkId) ?? benchmarkOptions[0];

  const asOfDate = useMemo(() => {
    const dates = [
      data.meta.latest_trade_date,
      p63Data?.meta.latest_trade_date,
      p48Data?.meta.latest_trade_date,
      m3Data?.meta.latest_trade_date,
    ].filter((d): d is string => Boolean(d));
    return dates.length > 0 ? [...dates].sort().pop()! : undefined;
  }, [data, p63Data, p48Data, m3Data]);

  const metrics = useMemo(
    () => computeLedgerMetrics(ledger, { latestPrices: latestSnapshotPrices, asOfDate }),
    [ledger, latestSnapshotPrices, asOfDate],
  );

  const comparison = useMemo(
    () => (activeBenchmark?.curve.length ? computeRealVsBenchmark(metrics.dailySeries, activeBenchmark.curve) : null),
    [metrics.dailySeries, activeBenchmark],
  );

  // Build "从今日信号一键带入" chips from P63 queued buys/sells + defensive ETFs + GV100 F3/F5/R3
  const quickSignals = useMemo<QuickSignalChip[]>(() => {
    const chips: QuickSignalChip[] = [];
    const seen = new Set<string>();
    const addChip = (c: QuickSignalChip) => {
      if (seen.has(c.key)) return;
      seen.add(c.key);
      chips.push(c);
    };

    const p63Date = p63Data?.meta.latest_trade_date || data.meta.latest_trade_date;
    for (const sid of ['P63_2_10K_CB70_G30', 'P63_2_5K_CB70_G30'] as const) {
      const strat = p63Data?.strategies?.[sid];
      if (!strat) continue;
      const shortTag = sid.includes('10K') ? 'P63·1万' : 'P63·5千';
      const heldMap = new Map(strat.held_stocks.map((h) => [h.symbol, h]));
      for (const qs of strat.action.queued_sells || []) {
        const held = heldMap.get(qs.symbol);
        const px = held?.current_px ?? latestSnapshotPrices[qs.symbol] ?? 0;
        addChip({
          key: `SELL_${qs.symbol}`,
          label: `卖出 ${held?.name ?? qs.symbol} (${extractAssetCode(qs.symbol)})`,
          sourceTag: shortTag,
          type: 'SELL',
          symbol: qs.symbol,
          name: held?.name ?? qs.symbol,
          assetType: 'STOCK',
          price: px,
          shares: held?.shares,
          date: p63Date,
          note: `${shortTag} ${qs.reason}`,
        });
      }
      for (const qb of strat.action.queued_buys || []) {
        addChip({
          key: `BUY_${qb.symbol}`,
          label: `买入 ${qb.name} (${extractAssetCode(qb.symbol)})`,
          sourceTag: shortTag,
          type: 'BUY',
          symbol: qb.symbol,
          name: qb.name,
          assetType: 'STOCK',
          price: qb.close,
          shares: 100,
          date: qb.signal_date || p63Date,
          note: `${shortTag} 队列买入`,
        });
      }
    }

    // Defensive ETFs 511220 & 518880 from P63
    const p63EtfPrices = p63Data?.etf_latest_prices;
    for (const [sym, fallbackName] of [
      ['USHJ511220', '城投债ETF'],
      ['USHJ518880', '黄金ETF'],
    ] as const) {
      const px = p63EtfPrices?.[sym]?.close ?? latestSnapshotPrices[sym] ?? 0;
      const code = extractAssetCode(sym);
      const name = p63EtfPrices?.[sym]?.name || fallbackName;
      addChip({
        key: `ETF_DEF_${code}`,
        label: `防守 ${name} (${code})`,
        sourceTag: 'P63防守',
        type: 'BUY',
        symbol: code,
        name,
        assetType: 'ETF',
        price: px,
        shares: 100,
        date: p63Date,
        note: 'P63 防守底仓 ETF',
      });
    }

    // Active GV100 target ETFs from F3 / F5 / R3
    const gvDate = data.gv100.etf_basis.latest_date || data.meta.latest_trade_date;
    const f3W = data.gv100.etf_basis.f3_live_signal?.current_weights ?? [];
    for (const w of f3W) {
      addChip({
        key: `GV_F3_${w.code}`,
        label: `F3 目标 ${w.name} (${w.code})`,
        sourceTag: 'GV100·F3',
        type: 'BUY',
        symbol: w.code,
        name: w.name,
        assetType: 'ETF',
        price: latestSnapshotPrices[w.symbol] ?? latestSnapshotPrices[w.code] ?? 0,
        shares: 100,
        date: gvDate,
        note: `GV100 F3 当前目标 ${Math.round(w.weight * 100)}%`,
      });
    }
    const f5W = data.gv100.etf_basis.f5_live_signal?.current_weights ?? [];
    for (const w of f5W) {
      addChip({
        key: `GV_F5_${w.code}`,
        label: `F5 目标 ${w.name} (${w.code})`,
        sourceTag: 'GV100·F5',
        type: 'BUY',
        symbol: w.code,
        name: w.name,
        assetType: 'ETF',
        price: latestSnapshotPrices[w.symbol] ?? latestSnapshotPrices[w.code] ?? 0,
        shares: 100,
        date: gvDate,
        note: `GV100 F5 当前目标 ${Math.round(w.weight * 100)}%`,
      });
    }
    const r3 = data.gv100.etf_basis.live_signal;
    if (r3?.current_code) {
      addChip({
        key: `GV_R3_${r3.current_code}`,
        label: `R3 目标 ${r3.current_label} (${r3.current_code})`,
        sourceTag: 'GV100·R3',
        type: 'BUY',
        symbol: r3.current_code,
        name: r3.current_label,
        assetType: 'ETF',
        price: latestSnapshotPrices[r3.current_code] ?? 0,
        shares: 100,
        date: gvDate,
        note: 'GV100 R3 当前目标',
      });
    }
    return chips;
  }, [data, p63Data, latestSnapshotPrices]);

  const parsedShares = Number(formShares) || 0;
  const parsedPrice = Number(formPrice) || 0;
  const autoFee = useMemo(() => {
    if (formType !== 'BUY' && formType !== 'SELL') {
      return { commission: 0, stampDuty: 0, transferFee: 0, total: 0 };
    }
    return estimateTradeFee(
      {
        type: formType,
        assetType: formAssetType,
        symbol: formSymbol,
        shares: parsedShares,
        price: parsedPrice,
      },
      ledger.settings,
    );
  }, [formType, formAssetType, formSymbol, parsedShares, parsedPrice, ledger.settings]);

  const effectiveFee =
    formFeeOverride.trim() !== '' && Number.isFinite(Number(formFeeOverride)) && Number(formFeeOverride) >= 0
      ? round2(Number(formFeeOverride))
      : autoFee.total;

  const handlePrefillSignal = (chip: QuickSignalChip) => {
    setFormType(chip.type);
    setFormDate(chip.date);
    setFormSymbol(chip.symbol);
    setFormName(chip.name);
    setFormAssetType(chip.assetType);
    setFormShares(chip.shares && chip.shares > 0 ? String(chip.shares) : '100');
    setFormPrice(chip.price > 0 ? String(chip.price) : '');
    setFormFeeOverride('');
    setFormNote(chip.note);
    setFormError('');
    setNotice(`已带入：${chip.label}（请确认实际成交价与股数后记账）`);
    formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  };

  const handleAddEntry = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError('');
    if (!/^\d{4}-\d{2}-\d{2}$/.test(formDate)) {
      setFormError('请输入有效日期（YYYY-MM-DD）。');
      return;
    }

    let entry: LedgerEntry;
    if (formType === 'DEPOSIT' || formType === 'WITHDRAW' || formType === 'DIVIDEND') {
      const amt = Number(formAmount);
      if (!Number.isFinite(amt) || amt <= 0) {
        setFormError('金额必须大于 0。');
        return;
      }
      const keepSym = formType === 'DIVIDEND';
      entry = {
        id: `led_${Date.now()}_${ledger.nextSeq}`,
        date: formDate,
        type: formType,
        amount: round2(amt),
        symbol: keepSym ? (formSymbol.trim() || undefined) : undefined,
        name: keepSym ? (formName.trim() || undefined) : undefined,
        note: formNote.trim() || undefined,
        seq: ledger.nextSeq,
      };
    } else {
      const sym = formSymbol.trim();
      const shares = Number(formShares);
      const price = Number(formPrice);
      if (!sym) {
        setFormError('请填写标的代码（如 603332 或 511220）。');
        return;
      }
      if (!Number.isFinite(shares) || shares <= 0) {
        setFormError('股数/份额必须大于 0。');
        return;
      }
      if (!Number.isFinite(price) || price <= 0) {
        setFormError('成交价格必须大于 0。');
        return;
      }
      entry = {
        id: `led_${Date.now()}_${ledger.nextSeq}`,
        date: formDate,
        type: formType,
        amount: round2(shares * price),
        symbol: sym,
        name: formName.trim() || sym,
        assetType: formAssetType,
        shares,
        price,
        fee: effectiveFee,
        note: formNote.trim() || undefined,
        seq: ledger.nextSeq,
      };
    }

    setLedger((prev) => ({
      ...prev,
      entries: sortLedgerEntries([...prev.entries, entry]),
      nextSeq: prev.nextSeq + 1,
    }));
    setFormNote('');
    setFormFeeOverride('');
    setNotice(`已记录：${formDate} ${TYPE_LABEL[formType]} ${entry.symbol ? `${entry.name || entry.symbol}` : fmtMoney(entry.amount)}`);
  };

  const handleDeleteEntry = (id: string) => {
    setLedger((prev) => ({
      ...prev,
      entries: prev.entries.filter((item) => item.id !== id),
    }));
  };

  const updateSetting = <K extends keyof LedgerSettings>(key: K, value: LedgerSettings[K]) => {
    setLedger((prev) => ({
      ...prev,
      settings: { ...prev.settings, [key]: value },
    }));
  };

  const handlePriceOverride = (key: string, raw: string) => {
    const trimmed = raw.trim();
    setLedger((prev) => {
      const next = { ...prev.priceOverrides };
      if (!trimmed) {
        delete next[key];
      } else {
        const n = Number(trimmed);
        if (Number.isFinite(n) && n > 0) next[key] = n;
      }
      return { ...prev, priceOverrides: next };
    });
  };

  const handleExportJson = () => {
    const content = serializeLedger(ledger);
    const blob = new Blob([content], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `gv100-live-ledger-${asOfDate || 'export'}.json`;
    a.click();
    URL.revokeObjectURL(url);
    setNotice('已导出本地账本 JSON 备份。');
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = parseLedgerImport(text);
      if (!parsed.ok) {
        setFormError(`导入失败：${parsed.error}`);
        return;
      }
      setLedger(parsed.state);
      setFormError('');
      setNotice(`导入成功：共 ${parsed.state.entries.length} 条流水。`);
    } catch {
      setFormError('读取文件失败，请重试。');
    }
  };

  const handleClearAll = () => {
    if (!confirmClear) {
      setConfirmClear(true);
      window.setTimeout(() => setConfirmClear(false), 5000);
      return;
    }
    clearLedgerStorage();
    setLedger(createEmptyLedger());
    setConfirmClear(false);
    setNotice('已清空本机全部实盘账本记录。');
  };

  const reversedEntries = useMemo(() => [...sortLedgerEntries(ledger.entries)].reverse(), [ledger.entries]);

  return (
    <div className="ledger-board">
      {/* 1. Hero */}
      <section className="ledger-hero card">
        <div className="card-head">
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <h2>实盘账本 &amp; 模拟盘对账</h2>
              <span className="ledger-badge">纯本机存储 · 零上传</span>
            </div>
            <p className="card-desc">
              采用基金份额化 TWR 净值算法：后续追加本金（如 ¥5k → ¥10k）自动按当日净值折算份额，绝不虚增收益率。与所选基准从首笔入金日同起点归一化对比。
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {onOpenPlanner && (
              <button type="button" className="btn-ghost" onClick={() => onOpenPlanner('GV100_F3')}>
                加仓计算器
              </button>
            )}
            {onJumpToStrategy && (
              <button type="button" className="btn-ghost" onClick={() => onJumpToStrategy('p63', 'P63_2_10K_CB70_G30')}>
                查看 P63 信号
              </button>
            )}
          </div>
        </div>
      </section>

      {/* 2. KPI Strip */}
      <section className="ledger-kpi-grid" aria-label="实盘关键指标">
        <div className="ledger-kpi-card">
          <small>总资产（现金 + 持仓）</small>
          <strong className="tabular">{fmtMoney(metrics.totalEquity)}</strong>
          <p className="tabular">现金 {fmtMoney(metrics.cash)} · 持仓 {fmtMoney(metrics.holdingsMarketValue)}</p>
        </div>
        <div className="ledger-kpi-card">
          <small>净投入本金</small>
          <strong className="tabular">{fmtMoney(metrics.netDeposited)}</strong>
          <p className="tabular">{metrics.firstDepositDate ? `首笔入金 ${metrics.firstDepositDate}` : '尚无入金记录'}</p>
        </div>
        <div className="ledger-kpi-card">
          <small>真实净值 (TWR) / 收益率</small>
          <strong className={`tabular ${retTone(metrics.twrReturn)}`}>
            {metrics.twrNav.toFixed(4)}（{fmtPct(metrics.twrReturn, 2, true)}）
          </strong>
          <p className="tabular">XIRR：{metrics.xirr !== null ? fmtPct(metrics.xirr, 2, true) : '待积累'}</p>
        </div>
        <div className="ledger-kpi-card">
          <small>累计盈亏（元）</small>
          <strong className={`tabular ${retTone(metrics.totalPnl)}`}>
            {metrics.totalPnl >= 0 ? '+' : ''}
            {fmtMoney(metrics.totalPnl)}
          </strong>
          <p className="tabular">已实现 {fmtMoney(metrics.realizedPnl)} · 浮动 {fmtMoney(metrics.unrealizedPnl)}</p>
        </div>
        <div className="ledger-kpi-card">
          <small>跟踪偏差（vs 基准）</small>
          <strong className={`tabular ${retTone(comparison?.trackingDiffPct ?? 0)}`}>
            {comparison ? fmtPct(comparison.trackingDiffPct, 2, true) : '—'}
          </strong>
          <p className="tabular">
            基准：{comparison ? fmtPct(comparison.benchReturn, 2, true) : '未对齐'}
          </p>
        </div>
        <div className="ledger-kpi-card">
          <small>累计税费 / 最大回撤</small>
          <strong className="tabular">{fmtMoney(metrics.totalFees)}</strong>
          <p className="tabular tone-down">最大回撤 {fmtPct(metrics.maxDrawdown, 2)}</p>
        </div>
      </section>

      {/* 3. Real vs Benchmark Comparison Chart */}
      <section className="card ledger-chart-wrap" aria-label="实盘与模拟盘对比曲线">
        <div className="card-head">
          <div>
            <h2>真实净值 vs 模拟基准（首笔入金日起归一化为 1.00）</h2>
            <p className="card-desc">
              {comparison
                ? `对比区间 ${comparison.startDate} — ${comparison.endDate} · 实盘 ${fmtPct(comparison.realReturn, 2, true)} · 基准 ${fmtPct(comparison.benchReturn, 2, true)}`
                : '录入首笔入金后自动绘制实盘净值与模拟盘同起点对比曲线。'}
            </p>
          </div>
          <select
            className="planner-select compact"
            value={ledger.settings.benchmarkId}
            onChange={(e) => updateSetting('benchmarkId', e.target.value)}
            aria-label="选择对账基准"
          >
            {benchmarkOptions.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}{opt.curve.length === 0 ? '（未加载）' : ''}
              </option>
            ))}
          </select>
        </div>

        {comparison && comparison.points.length >= 1 ? (() => {
          const pts = comparison.points;
          const cw = 820;
          const ch = 240;
          const padL = 56;
          const padR = 18;
          const padT = 18;
          const padB = 28;
          const vals = pts.flatMap((p) => [p.realNav, p.benchNav]);
          const minRaw = Math.min(...vals, 1);
          const maxRaw = Math.max(...vals, 1);
          const span = Math.max(0.02, maxRaw - minRaw);
          const minV = minRaw - span * 0.12;
          const maxV = maxRaw + span * 0.12;
          const xAt = (i: number) =>
            pts.length === 1 ? (padL + cw - padR) / 2 : padL + (i / (pts.length - 1)) * (cw - padL - padR);
          const yAt = (v: number) => padT + (1 - (v - minV) / (maxV - minV)) * (ch - padT - padB);
          const realPath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(p.realNav).toFixed(1)}`).join(' ');
          const benchPath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(p.benchNav).toFixed(1)}`).join(' ');
          const activePt = hoverIdx !== null && pts[hoverIdx] ? pts[hoverIdx] : null;
          const activeX = hoverIdx !== null ? xAt(hoverIdx) : 0;

          return (
            <div>
              <div className="dca-chart-legend" style={{ marginBottom: 8 }}>
                <span><i className="swatch-val" />实盘 TWR 净值</span>
                <span><i className="swatch-inv" />基准：{activeBenchmark.label}</span>
              </div>
              <div className="svg-wrap" style={{ position: 'relative' }}>
                <svg
                  viewBox={`0 0 ${cw} ${ch}`}
                  role="img"
                  aria-label="实盘净值与基准对比折线图"
                  onMouseLeave={() => setHoverIdx(null)}
                  onMouseMove={(e) => {
                    const rect = e.currentTarget.getBoundingClientRect();
                    const relX = ((e.clientX - rect.left) / rect.width) * cw;
                    const clamped = Math.max(padL, Math.min(cw - padR, relX));
                    const idx = pts.length === 1 ? 0 : Math.round(((clamped - padL) / (cw - padL - padR)) * (pts.length - 1));
                    setHoverIdx(Math.max(0, Math.min(pts.length - 1, idx)));
                  }}
                >
                  {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                    const v = minV + t * (maxV - minV);
                    return (
                      <g key={t}>
                        <line x1={padL} x2={cw - padR} y1={yAt(v)} y2={yAt(v)} stroke="#EAE5D9" strokeWidth={0.85} strokeDasharray="2 3" />
                        <text x={padL - 8} y={yAt(v) + 4} textAnchor="end" fontSize={11} fill="#86847C">
                          {v.toFixed(3)}
                        </text>
                      </g>
                    );
                  })}
                  <line x1={padL} x2={cw - padR} y1={yAt(1)} y2={yAt(1)} stroke="#CFC8B8" strokeWidth={1} />
                  {pts.length >= 2 && (
                    <>
                      <path d={benchPath} fill="none" stroke="#5E707D" strokeWidth={1.8} strokeDasharray="5 3" strokeLinejoin="round" />
                      <path d={realPath} fill="none" stroke="#C96442" strokeWidth={2.4} strokeLinejoin="round" />
                    </>
                  )}
                  {pts.length === 1 && (
                    <>
                      <circle cx={xAt(0)} cy={yAt(pts[0].benchNav)} r={4} fill="#5E707D" />
                      <circle cx={xAt(0)} cy={yAt(pts[0].realNav)} r={4.5} fill="#C96442" />
                    </>
                  )}
                  {activePt && (
                    <g>
                      <line x1={activeX} x2={activeX} y1={padT} y2={ch - padB} stroke="#C96442" strokeWidth={1} strokeDasharray="3 3" opacity={0.6} />
                      <circle cx={activeX} cy={yAt(activePt.benchNav)} r={3.5} fill="#5E707D" />
                      <circle cx={activeX} cy={yAt(activePt.realNav)} r={4.5} fill="#C96442" />
                    </g>
                  )}
                  {[0, 0.5, 1].map((t) => {
                    const idx = Math.round(t * (pts.length - 1));
                    return (
                      <text key={t} x={xAt(idx)} y={ch - 8} textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'} fontSize={11} fill="#86847C">
                        {pts[idx].d}
                      </text>
                    );
                  })}
                </svg>
                {activePt && (
                  <div className="chart-tooltip tabular" style={{ marginTop: 8, display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 12.5 }}>
                    <span><strong>{activePt.d}</strong></span>
                    <span style={{ color: '#C96442' }}>实盘 {activePt.realNav.toFixed(4)}（{fmtPct(activePt.realReturn, 2, true)}）</span>
                    <span style={{ color: '#5E707D' }}>基准 {activePt.benchNav.toFixed(4)}（{fmtPct(activePt.benchReturn, 2, true)}）</span>
                    <span className={retTone(activePt.diffPct)}>跟踪偏差 {fmtPct(activePt.diffPct, 2, true)}</span>
                  </div>
                )}
              </div>
            </div>
          );
        })() : (
          <div className="tip-banner info">
            还没有可展示的对账曲线。先在下方录入第一笔「入金」，或者点击「从今日信号一键带入」开始记录。
          </div>
        )}
      </section>

      {/* 4. Quick Signal Import Bar */}
      <section className="card" aria-label="从今日信号一键带入">
        <div className="card-head">
          <div>
            <h2>从今日信号一键带入</h2>
            <p className="card-desc">
              汇总 P63 队列买卖、防守底仓（511220 / 518880）及 GV100 当前目标 ETF（F3 / F5 / R3），点击预填到下方记账表单。
            </p>
          </div>
        </div>
        <div className="ledger-quick-bar">
          {quickSignals.map((chip) => (
            <button
              key={chip.key}
              type="button"
              className="chip-btn"
              onClick={() => handlePrefillSignal(chip)}
              title={chip.note}
            >
              <span>{chip.sourceTag}</span> · <strong>{chip.label}</strong>
              {chip.price > 0 ? <span className="tabular"> @¥{chip.price.toFixed(chip.assetType === 'ETF' ? 3 : 2)}</span> : null}
            </button>
          ))}
        </div>
      </section>

      {/* 5. Entry Form */}
      <section className="card" ref={formRef} aria-label="录入流水">
        <div className="card-head">
          <div>
            <h2>新增实盘流水</h2>
            <p className="card-desc">
              支持入金、出金、买入、卖出与分红。税费按设置自动估算（可手动覆盖以完全匹配券商交割单）。
            </p>
          </div>
          <div className="segmented" role="group" aria-label="流水类型">
            {(['DEPOSIT', 'WITHDRAW', 'BUY', 'SELL', 'DIVIDEND'] as LedgerEntryType[]).map((t) => (
              <button
                key={t}
                type="button"
                className={formType === t ? 'active' : ''}
                onClick={() => {
                  setFormType(t);
                  setFormError('');
                  if (t === 'DEPOSIT' || t === 'WITHDRAW') {
                    setFormSymbol('');
                    setFormName('');
                  }
                }}
              >
                {TYPE_LABEL[t]}
              </button>
            ))}
          </div>
        </div>

        <form onSubmit={handleAddEntry}>
          <div className="ledger-form-grid">
            <label className="planner-field">
              <span className="planner-label">日期</span>
              <input
                type="date"
                className="planner-input tabular"
                value={formDate}
                onChange={(e) => setFormDate(e.target.value)}
                required
              />
            </label>

            {formType === 'DEPOSIT' || formType === 'WITHDRAW' || formType === 'DIVIDEND' ? (
              <>
                <label className="planner-field">
                  <span className="planner-label">{TYPE_LABEL[formType]}金额（元）</span>
                  <input
                    type="number"
                    min="0.01"
                    step="0.01"
                    className="planner-input tabular"
                    value={formAmount}
                    onChange={(e) => setFormAmount(e.target.value)}
                    placeholder="5000"
                    required
                  />
                </label>
                {formType === 'DIVIDEND' && (
                  <label className="planner-field">
                    <span className="planner-label">分红标的（可选）</span>
                    <input
                      type="text"
                      className="planner-input"
                      value={formSymbol}
                      onChange={(e) => setFormSymbol(e.target.value)}
                      placeholder="如 603332 / 518880"
                    />
                  </label>
                )}
              </>
            ) : (
              <>
                <label className="planner-field">
                  <span className="planner-label">标的代码</span>
                  <input
                    type="text"
                    className="planner-input tabular"
                    value={formSymbol}
                    onChange={(e) => {
                      const val = e.target.value;
                      setFormSymbol(val);
                      setFormAssetType(inferAssetType(val));
                      const px = latestSnapshotPrices[val.trim()] ?? latestSnapshotPrices[extractAssetCode(val)];
                      if (px && !formPrice) setFormPrice(String(px));
                    }}
                    placeholder="如 sh.603332 或 511220"
                    required
                  />
                </label>
                <label className="planner-field">
                  <span className="planner-label">名称（可选）</span>
                  <input
                    type="text"
                    className="planner-input"
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                    placeholder="如 城投债ETF"
                  />
                </label>
                <label className="planner-field">
                  <span className="planner-label">资产类型</span>
                  <select
                    className="planner-select"
                    value={formAssetType}
                    onChange={(e) => setFormAssetType(e.target.value as LedgerAssetType)}
                  >
                    <option value="STOCK">股票</option>
                    <option value="ETF">ETF</option>
                  </select>
                </label>
                <label className="planner-field">
                  <span className="planner-label">股数 / 份额</span>
                  <input
                    type="number"
                    min="1"
                    step="1"
                    className="planner-input tabular"
                    value={formShares}
                    onChange={(e) => setFormShares(e.target.value)}
                    required
                  />
                </label>
                <label className="planner-field">
                  <span className="planner-label">成交单价（元）</span>
                  <input
                    type="number"
                    min="0.001"
                    step="0.001"
                    className="planner-input tabular"
                    value={formPrice}
                    onChange={(e) => setFormPrice(e.target.value)}
                    placeholder="10.00"
                    required
                  />
                </label>
                <label className="planner-field">
                  <span className="planner-label">
                    税费（元 · 自动 {fmtMoney(autoFee.total)}）
                  </span>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      className="planner-input tabular"
                      value={formFeeOverride}
                      onChange={(e) => setFormFeeOverride(e.target.value)}
                      placeholder={autoFee.total.toFixed(2)}
                    />
                    {formFeeOverride && (
                      <button type="button" className="btn-ghost" onClick={() => setFormFeeOverride('')}>
                        恢复
                      </button>
                    )}
                  </div>
                </label>
              </>
            )}

            <label className="planner-field">
              <span className="planner-label">备注（可选）</span>
              <input
                type="text"
                className="planner-input"
                value={formNote}
                onChange={(e) => setFormNote(e.target.value)}
                placeholder="如 发工资入金 / P63 首建"
              />
            </label>
          </div>

          {(formType === 'DEPOSIT' || formType === 'WITHDRAW') && (
            <div className="quick-chips" style={{ marginTop: 10 }}>
              {[5000, 10000, 20000].map((v) => (
                <button key={v} type="button" className="chip-btn tabular" onClick={() => setFormAmount(String(v))}>
                  ¥{v.toLocaleString('zh-CN')}
                </button>
              ))}
            </div>
          )}

          {(formType === 'BUY' || formType === 'SELL') && parsedShares > 0 && parsedPrice > 0 && (
            <div className="cell-sub tabular" style={{ marginTop: 10 }}>
              成交额 {fmtMoney(parsedShares * parsedPrice)} · 预估费用拆解：佣金 {fmtMoney(autoFee.commission)} + 印花税 {fmtMoney(autoFee.stampDuty)} + 过户费 {fmtMoney(autoFee.transferFee)} = <strong>{fmtMoney(effectiveFee)}</strong>
              {formFeeOverride ? '（已手动覆盖）' : ''}
            </div>
          )}

          {formError && <div className="tip-banner warn" style={{ marginTop: 10 }}>{formError}</div>}
          {notice && <div className="tip-banner success" style={{ marginTop: 10 }}>{notice}</div>}

          <div style={{ marginTop: 12, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <button type="submit" className="btn-primary">
              记入本地账本
            </button>
            <button type="button" className="btn-ghost" onClick={() => setShowSettings((v) => !v)}>
              {showSettings ? '收起费率设置' : '费率设置'}
            </button>
          </div>
        </form>

        {showSettings && (
          <div className="ledger-settings-row" aria-label="税费与佣金设置">
            <label className="planner-field">
              <span className="planner-label">股票佣金率（万分比，默认万1）</span>
              <input
                type="number"
                step="0.00001"
                min="0"
                className="planner-input tabular"
                value={ledger.settings.stockCommissionRate}
                onChange={(e) => updateSetting('stockCommissionRate', Math.max(0, Number(e.target.value) || 0))}
              />
            </label>
            <label className="planner-field">
              <span className="planner-label">ETF 佣金率（暂默认万1免五，核对后可随时修改）</span>
              <input
                type="number"
                step="0.00001"
                min="0"
                className="planner-input tabular"
                value={ledger.settings.etfCommissionRate}
                onChange={(e) => updateSetting('etfCommissionRate', Math.max(0, Number(e.target.value) || 0))}
              />
            </label>
            <label className="planner-field">
              <span className="planner-label">股票卖出印花税（默认万5）</span>
              <input
                type="number"
                step="0.00001"
                min="0"
                className="planner-input tabular"
                value={ledger.settings.stockStampDutyRate}
                onChange={(e) => updateSetting('stockStampDutyRate', Math.max(0, Number(e.target.value) || 0))}
              />
            </label>
            <label className="planner-field">
              <span className="planner-label">沪市股票过户费（默认万0.1）</span>
              <input
                type="number"
                step="0.000001"
                min="0"
                className="planner-input tabular"
                value={ledger.settings.shTransferFeeRate}
                onChange={(e) => updateSetting('shTransferFeeRate', Math.max(0, Number(e.target.value) || 0))}
              />
            </label>
            <div style={{ display: 'flex', alignItems: 'flex-end' }}>
              <button
                type="button"
                className="btn-ghost"
                onClick={() =>
                  setLedger((prev) => ({
                    ...prev,
                    settings: { ...DEFAULT_LEDGER_SETTINGS, benchmarkId: prev.settings.benchmarkId },
                  }))
                }
              >
                恢复默认费率
              </button>
            </div>
          </div>
        )}
      </section>

      {/* 6. Live Holdings Table with inline price override */}
      <section className="card" aria-label="当前实盘持仓">
        <div className="card-head">
          <div>
            <h2>当前实盘持仓（{metrics.holdings.length} 只）</h2>
            <p className="card-desc">
              若某只股票不在今日快照内，可直接在「最新价覆盖」列填入手工现价（实时保存在本机 localStorage）。
            </p>
          </div>
        </div>
        {metrics.holdings.length === 0 ? (
          <div className="cell-sub">当前空仓（现金 {fmtMoney(metrics.cash)}）。</div>
        ) : (
          <div className="table-scroll-wrap sticky-first">
            <table className="data-table">
              <thead>
                <tr>
                  <th>标的</th>
                  <th>类型</th>
                  <th className="num">持股</th>
                  <th className="num">成本均价</th>
                  <th className="num">估值现价</th>
                  <th className="num">最新价覆盖</th>
                  <th className="num">市值</th>
                  <th className="num">浮动盈亏</th>
                  <th className="num">占比</th>
                </tr>
              </thead>
              <tbody>
                {metrics.holdings.map((h) => {
                  const overrideVal = ledger.priceOverrides[h.key] ?? ledger.priceOverrides[h.symbol] ?? '';
                  return (
                    <tr key={h.key}>
                      <td>
                        <strong>{h.name}</strong> <span className="code-chip">{h.code}</span>
                      </td>
                      <td>{h.assetType}</td>
                      <td className="num tabular">{h.shares.toLocaleString()}</td>
                      <td className="num tabular">¥{h.avgCost.toFixed(3)}</td>
                      <td className="num tabular">
                        ¥{h.lastPrice.toFixed(3)}
                        <div className="cell-sub">
                          {h.priceSource === 'override' ? '手工覆盖' : h.priceSource === 'snapshot' ? '快照价' : '成交价'}
                        </div>
                      </td>
                      <td className="num">
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          className="fx-input tabular"
                          placeholder={h.lastPrice.toFixed(2)}
                          value={overrideVal}
                          onChange={(e) => handlePriceOverride(h.key, e.target.value)}
                          aria-label={`${h.name} 最新价覆盖`}
                        />
                      </td>
                      <td className="num tabular"><strong>{fmtMoney(h.marketValue)}</strong></td>
                      <td className={`num tabular ${retTone(h.unrealizedPnl)}`}>
                        {h.unrealizedPnl >= 0 ? '+' : ''}{fmtMoney(h.unrealizedPnl)}
                        <div className="cell-sub">{fmtPct(h.unrealizedPct, 2, true)}</div>
                      </td>
                      <td className="num tabular">{fmtPct(h.weight, 1)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 7. History Table + Backup Controls */}
      <section className="card" aria-label="流水明细与备份">
        <div className="card-head">
          <div>
            <h2>流水明细（共 {ledger.entries.length} 条）</h2>
            <p className="card-desc">所有变更自动保存至浏览器 localStorage，建议定期导出 JSON 备份。</p>
          </div>
          <div className="ledger-backup-bar">
            <button type="button" className="btn-ghost" onClick={handleExportJson} disabled={ledger.entries.length === 0}>
              导出 JSON
            </button>
            <button type="button" className="btn-ghost" onClick={() => fileInputRef.current?.click()}>
              导入 JSON
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept="application/json,.json"
              style={{ display: 'none' }}
              onChange={handleImportFile}
            />
            <button type="button" className="btn-ghost" onClick={handleClearAll} disabled={ledger.entries.length === 0 && Object.keys(ledger.priceOverrides).length === 0}>
              {confirmClear ? '再点一次确认清空' : '清空账本'}
            </button>
          </div>
        </div>

        {reversedEntries.length === 0 ? (
          <div className="cell-sub">暂无流水记录。</div>
        ) : (
          <div className="table-scroll-wrap sticky-first">
            <table className="data-table">
              <thead>
                <tr>
                  <th>日期</th>
                  <th>类型</th>
                  <th>标的 / 说明</th>
                  <th className="num">股数 × 价格</th>
                  <th className="num">金额</th>
                  <th className="num">税费</th>
                  <th>备注</th>
                  <th className="num">操作</th>
                </tr>
              </thead>
              <tbody>
                {reversedEntries.map((item) => (
                  <tr key={item.id}>
                    <td className="tabular">{item.date}</td>
                    <td>
                      <span className="action-pill">{TYPE_LABEL[item.type]}</span>
                    </td>
                    <td>
                      {item.symbol ? (
                        <>
                          <strong>{item.name || item.symbol}</strong>{' '}
                          <span className="code-chip">{extractAssetCode(item.symbol)}</span>
                        </>
                      ) : (
                        <span>资金账户</span>
                      )}
                    </td>
                    <td className="num tabular">
                      {item.shares && item.price ? `${item.shares} × ¥${item.price.toFixed(item.assetType === 'ETF' ? 3 : 2)}` : '—'}
                    </td>
                    <td className="num tabular"><strong>{fmtMoney(item.amount)}</strong></td>
                    <td className="num tabular">{item.fee ? fmtMoney(item.fee) : '—'}</td>
                    <td>{item.note || '—'}</td>
                    <td className="num">
                      <button type="button" className="btn-ghost" onClick={() => handleDeleteEntry(item.id)}>
                        删除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
