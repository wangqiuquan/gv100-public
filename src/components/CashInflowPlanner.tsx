import { useEffect, useMemo, useState } from 'react';
import {
  BOND_ORIGINAL_SYMBOL,
  BOND_SMALLCAP_SYMBOL,
  SMALLCAP_BOND_HINT_THRESHOLD_CNY,
  applySmallCapBondTargets,
  buildSpotMap,
  buildStrategyOptions,
  computeInflowPlan,
  simulateMonthlyDca,
  strategyCanHoldBond511010,
  type FallbackCnSpotQuote,
  type InflowMode,
} from '../allocation';
import { daysUntil, findReleaseMarkerX, fmtPct, retTone } from '../format';
import type { SnapshotData } from '../types';

interface Props {
  data: SnapshotData;
  initialStrategyId: string;
  onSelectStrategyId: (id: string) => void;
  fallbackCnQuotes?: Record<string, FallbackCnSpotQuote | undefined>;
}

const STORAGE_PREFIX = 'gv100_public_holdings_v1:';
const PLANNER_NEW_CASH_KEY = 'gv100_planner_new_cash_v1';
const PLANNER_USE_511220_KEY = 'gv100_planner_use_511220_v1';
const QUICK_AMOUNTS = [3000, 5000, 10000, 20000, 50000];

function loadSavedNewCash(): number {
  try {
    const raw = window.localStorage.getItem(PLANNER_NEW_CASH_KEY);
    if (raw === null) return 10000;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 ? n : 10000;
  } catch {
    return 10000;
  }
}

function loadSavedUseSmallCapBond(): boolean {
  try {
    const raw = window.localStorage.getItem(PLANNER_USE_511220_KEY);
    return raw === 'true' || raw === '1';
  } catch {
    return false;
  }
}
const FEE_BUFFER_OPTIONS = [
  { label: '0%', value: 0 },
  { label: '0.3%（推荐）', value: 0.003 },
  { label: '0.5%', value: 0.005 },
] as const;

interface UndoSnapshot {
  holdings: Record<string, number>;
  newCash: number;
  extraCash: number;
}

function loadSavedHoldings(strategyId: string): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(STORAGE_PREFIX + strategyId);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const clean: Record<string, number> = {};
    for (const [k, v] of Object.entries(parsed)) {
      const n = Math.floor(Number(v) || 0);
      if (n > 0) clean[k] = n;
    }
    return clean;
  } catch {
    return {};
  }
}

function saveHoldings(strategyId: string, shares: Record<string, number>): void {
  try {
    const clean: Record<string, number> = {};
    for (const [k, v] of Object.entries(shares)) {
      const n = Math.floor(Number(v) || 0);
      if (n > 0) clean[k] = n;
    }
    if (Object.keys(clean).length === 0) {
      window.localStorage.removeItem(STORAGE_PREFIX + strategyId);
    } else {
      window.localStorage.setItem(STORAGE_PREFIX + strategyId, JSON.stringify(clean));
    }
  } catch {
    // Ignore storage quota/private mode errors
  }
}

function fmtMoneyCny(v: number): string {
  return `¥${v.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}`;
}

export function CashInflowPlanner({ data, initialStrategyId, onSelectStrategyId, fallbackCnQuotes }: Props) {
  const spotMap = useMemo(() => buildSpotMap(data, fallbackCnQuotes), [data, fallbackCnQuotes]);
  const options = useMemo(() => buildStrategyOptions(data), [data]);
  const selected = useMemo(
    () =>
      options.find((o) => o.id === initialStrategyId) ??
      options.find((o) => o.id === 'GV100_5050_M') ??
      options[0],
    [options, initialStrategyId],
  );

  const [newCash, setNewCash] = useState<number>(() => loadSavedNewCash());
  const [extraCash, setExtraCash] = useState<number>(0);
  const [feeBufferPct, setFeeBufferPct] = useState<number>(0.003);
  const [manualFx, setManualFx] = useState<string>('');
  const [mode, setMode] = useState<InflowMode>('buy_only');
  const [useSmallCapBond, setUseSmallCapBond] = useState<boolean>(() => loadSavedUseSmallCapBond());

  useEffect(() => {
    try {
      window.localStorage.setItem(PLANNER_NEW_CASH_KEY, String(Math.max(0, Number(newCash) || 0)));
    } catch {
      // Ignore storage quota/private mode errors
    }
  }, [newCash]);

  useEffect(() => {
    try {
      window.localStorage.setItem(PLANNER_USE_511220_KEY, useSmallCapBond ? '1' : '0');
    } catch {
      // Ignore storage quota/private mode errors
    }
  }, [useSmallCapBond]);
  const [holdings, setHoldings] = useState<Record<string, number>>(() => loadSavedHoldings(selected.id));
  const [extraSymbolInput, setExtraSymbolInput] = useState<string>('');
  const [appliedNotice, setAppliedNotice] = useState<string>('');
  const [undoSnapshot, setUndoSnapshot] = useState<UndoSnapshot | null>(null);
  const [copiedNotice, setCopiedNotice] = useState<string>('');

  const canUseSmallCapBond = useMemo(() => strategyCanHoldBond511010(selected), [selected]);
  const effectiveTargets = useMemo(
    () => (canUseSmallCapBond && useSmallCapBond ? applySmallCapBondTargets(selected.targets, spotMap) : selected.targets),
    [selected.targets, canUseSmallCapBond, useSmallCapBond, spotMap],
  );
  const bond511010LotCost = useMemo(() => {
    const px = spotMap[BOND_ORIGINAL_SYMBOL]?.close;
    return typeof px === 'number' && Number.isFinite(px) && px > 0 ? px * 100 : 14070;
  }, [spotMap]);
  const bond511220LotCost = useMemo(() => {
    const px = spotMap[BOND_SMALLCAP_SYMBOL]?.close;
    return typeof px === 'number' && Number.isFinite(px) && px > 0 ? px * 100 : 1012;
  }, [spotMap]);
  const bond511010Unaffordable = useMemo(() => {
    const budget = Math.max(0, newCash) + Math.max(0, extraCash);
    if (!canUseSmallCapBond || budget >= SMALLCAP_BOND_HINT_THRESHOLD_CNY) return false;
    const bondTgt = selected.targets.find((t) => t.symbol === BOND_ORIGINAL_SYMBOL);
    if (bondTgt) {
      return budget * bondTgt.weight < bond511010LotCost || budget < bond511010LotCost;
    }
    return budget < bond511010LotCost;
  }, [canUseSmallCapBond, newCash, extraCash, selected.targets, bond511010LotCost]);

  // DCA simulation inputs
  const [dcaInitial, setDcaInitial] = useState<number>(0);
  const [dcaMonthly, setDcaMonthly] = useState<number>(5000);

  useEffect(() => {
    setHoldings(loadSavedHoldings(selected.id));
    setExtraSymbolInput('');
    setAppliedNotice('');
    setUndoSnapshot(null);
    setCopiedNotice('');
  }, [selected.id]);

  const updateHolding = (symbol: string, rawVal: string) => {
    const val = Math.max(0, Math.floor(Number(rawVal) || 0));
    setHoldings((prev) => {
      const next = { ...prev };
      if (val > 0) next[symbol] = val;
      else delete next[symbol];
      saveHoldings(selected.id, next);
      return next;
    });
    setAppliedNotice('');
  };

  const holdingSymbols = useMemo(() => {
    const list: string[] = effectiveTargets.map((t) => t.symbol);
    const seen = new Set(list);
    for (const s of selected.relatedSymbols) {
      if (!seen.has(s)) {
        seen.add(s);
        list.push(s);
      }
    }
    if (canUseSmallCapBond && useSmallCapBond && !seen.has(BOND_SMALLCAP_SYMBOL)) {
      seen.add(BOND_SMALLCAP_SYMBOL);
      list.push(BOND_SMALLCAP_SYMBOL);
    }
    for (const s of Object.keys(holdings)) {
      if (!seen.has(s) && holdings[s] > 0) {
        seen.add(s);
        list.push(s);
      }
    }
    return list;
  }, [selected, effectiveTargets, canUseSmallCapBond, useSmallCapBond, holdings]);

  const addableSymbols = useMemo(() => {
    const existing = new Set(holdingSymbols);
    return Object.values(spotMap).filter((s) => !existing.has(s.symbol));
  }, [holdingSymbols, spotMap]);

  const parsedManualFx = Number(manualFx);
  const effectiveFxRate =
    Number.isFinite(parsedManualFx) && parsedManualFx > 0
      ? parsedManualFx
      : (data.fx_usdcny?.rate ?? null);

  const plan = useMemo(
    () =>
      computeInflowPlan({
        targets: selected.targets,
        spotPrices: spotMap,
        fxRate: effectiveFxRate,
        newCashCny: newCash,
        extraCashCny: extraCash,
        existingShares: holdings,
        mode,
        feeBufferPct,
        substituteBond511220: canUseSmallCapBond && useSmallCapBond,
      }),
    [selected, spotMap, effectiveFxRate, newCash, extraCash, holdings, mode, feeBufferPct, canUseSmallCapBond, useSmallCapBond],
  );

  const dcaMain = useMemo(
    () =>
      simulateMonthlyDca({
        curve: selected.curve,
        initialLumpSum: dcaInitial,
        monthlyAmount: dcaMonthly,
      }),
    [selected.curve, dcaInitial, dcaMonthly],
  );

  const gvDcaCompare = useMemo(() => {
    if (selected.group !== 'GV100') return [];
    return options
      .filter((o) => o.group === 'GV100')
      .map((o) => ({
        option: o,
        res: simulateMonthlyDca({ curve: o.curve, initialLumpSum: dcaInitial, monthlyAmount: dcaMonthly }),
      }))
      .filter((item) => item.res !== null);
  }, [selected.group, options, dcaInitial, dcaMonthly]);

  const r3CheckDays =
    selected.id === 'GV100_R3' && selected.nextCheckDate
      ? daysUntil(selected.nextCheckDate, selected.latestDate)
      : null;

  const handleApplyPlan = () => {
    setUndoSnapshot({
      holdings: { ...holdings },
      newCash,
      extraCash,
    });
    const next: Record<string, number> = {};
    for (const r of plan.rows) {
      if (r.postShares > 0) next[r.symbol] = r.postShares;
    }
    setHoldings(next);
    saveHoldings(selected.id, next);
    setNewCash(0);
    setExtraCash(Math.round(plan.cashLeftCny));
    setAppliedNotice('已将本次计划执行后的持仓写入本机缓存，并将本月新资金归零以避免重复加仓（可点击「撤销」还原）。');
  };

  const handleUndoApply = () => {
    if (!undoSnapshot) return;
    setHoldings(undoSnapshot.holdings);
    saveHoldings(selected.id, undoSnapshot.holdings);
    setNewCash(undoSnapshot.newCash);
    setExtraCash(undoSnapshot.extraCash);
    setUndoSnapshot(null);
    setAppliedNotice('已撤销上次持仓记录并恢复修改前金额。');
  };

  const handleCopyOrders = async () => {
    const actionable = plan.rows.filter((r) => r.action !== 'HOLD');
    const lines = [
      `【${selected.shortLabel}】参考下单清单（行情 ${selected.latestDate}）`,
      `模式：${mode === 'buy_only' ? '只买不卖' : '全额再平衡'} · 手续费缓冲 ${(feeBufferPct * 100).toFixed(1)}%`,
      `可用资金：¥${Math.round(plan.availableCashCny)} · 预计买入：¥${Math.round(plan.buyTotalCny)} · 预计卖出：¥${Math.round(plan.sellTotalCny)} · 预计剩余：¥${Math.round(plan.cashLeftCny)}`,
      ...(actionable.length
        ? actionable.map((r) => {
            const act = r.action === 'BUY' ? '买入' : '卖出';
            const lotText = r.lotSize === 100 ? `${r.lotCount}手/${Math.abs(r.deltaShares)}股` : `${Math.abs(r.deltaShares)}股`;
            const px = `${r.currency === 'USD' ? '$' : '¥'}${r.priceLocal.toFixed(r.currency === 'USD' ? 2 : 3)}`;
            return `- ${act} ${r.name}(${r.code}) ${lotText}，参考价 ${px}，约 ¥${Math.round(r.estAmountCny)}`;
          })
        : ['- 当前无需买卖操作']),
    ];
    const text = lines.join('\n');
    try {
      await navigator.clipboard.writeText(text);
      setCopiedNotice('已复制');
    } catch {
      window.prompt('复制以下下单清单：', text);
      setCopiedNotice('已打开复制框');
    }
    window.setTimeout(() => setCopiedNotice(''), 2500);
  };

  const handleClearHoldings = () => {
    setHoldings({});
    saveHoldings(selected.id, {});
    setAppliedNotice('已清空该策略的本地持仓记录。');
  };

  const gvOptions = options.filter((o) => o.group === 'GV100');
  const focusOptions = options.filter((o) => o.group === 'FOCUS');

  return (
    <div className="planner-stack">
      {/* 1. Strategy & Cash Input */}
      <section className="card" aria-label="发工资新增资金买入计算器">
        <div className="card-head">
          <div>
            <h2>发工资 / 新增资金买入计算器</h2>
            <p className="card-desc">
              结合你<strong>当前已有持仓</strong>和<strong>每月新发工资</strong>，算出今天具体该买哪只、买多少股（所有数据仅存本机浏览器，零上传）。
            </p>
          </div>
          <span className={`market-badge ${selected.marketType === 'CN' ? 'cn' : 'uscn'}`}>
            {selected.marketType === 'CN' ? '纯A股 · 100股/手' : '中美跨境 · A股100股/美股1股'}
          </span>
        </div>

        <div className="planner-controls">
          <div className="planner-field">
            <label htmlFor="planner-strategy-select" className="planner-label">选择目标策略（全部 {options.length} 套）</label>
            <select
              id="planner-strategy-select"
              className="planner-select"
              value={selected.id}
              onChange={(e) => onSelectStrategyId(e.target.value)}
            >
              <optgroup label={`成长 × 价值（${gvOptions.length} 套）`}>
                {gvOptions.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.shortLabel}
                  </option>
                ))}
              </optgroup>
              <optgroup label={`实盘精选（${focusOptions.length} 只）`}>
                {focusOptions.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.shortLabel}
                  </option>
                ))}
              </optgroup>
            </select>
            <div className="planner-hint">
              当前目标：
              {effectiveTargets.map((t) => `${t.name}(${t.code}) ${Math.round(t.weight * 100)}%`).join(' + ')}
              {' · '}
              <span className="nowrap">行情 {selected.latestDate}</span>
            </div>
          </div>

          <div className="planner-field">
            <label htmlFor="planner-new-cash" className="planner-label">本月新增资金 / 工资（元）</label>
            <div className="planner-input-row">
              <input
                id="planner-new-cash"
                type="number"
                min={0}
                step={500}
                className="planner-input tabular"
                value={newCash}
                onChange={(e) => setNewCash(Math.max(0, Number(e.target.value) || 0))}
              />
              <div className="quick-chips">
                {QUICK_AMOUNTS.map((amt) => (
                  <button
                    key={amt}
                    type="button"
                    className={`chip-btn tabular ${newCash === amt ? 'active' : ''}`}
                    onClick={() => setNewCash(amt)}
                  >
                    ¥{(amt / 1000).toFixed(0)}k
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="planner-field">
            <label htmlFor="planner-extra-cash" className="planner-label">账户已有闲置零钱（元，可选）</label>
            <input
              id="planner-extra-cash"
              type="number"
              min={0}
              step={100}
              className="planner-input tabular"
              value={extraCash}
              onChange={(e) => setExtraCash(Math.max(0, Number(e.target.value) || 0))}
            />
          </div>
        </div>

        <div className="planner-mode-row">
          <div className="segmented" role="group" aria-label="加仓模式切换">
            <button
              type="button"
              className={mode === 'buy_only' ? 'active' : ''}
              onClick={() => setMode('buy_only')}
            >
              只买不卖 · 优先补低配（推荐）
            </button>
            <button
              type="button"
              className={mode === 'rebalance_all' ? 'active' : ''}
              onClick={() => setMode('rebalance_all')}
            >
              全额再平衡（含卖出旧持仓）
            </button>
          </div>
          <div className="fee-buffer-row">
            <span className="planner-label">手续费/滑点缓冲：</span>
            <div className="quick-chips">
              {FEE_BUFFER_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  className={`chip-btn tabular ${feeBufferPct === opt.value ? 'active' : ''}`}
                  onClick={() => setFeeBufferPct(opt.value)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>
          {canUseSmallCapBond && (
            <label
              className="chip-btn tabular"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                cursor: 'pointer',
                userSelect: 'none',
                borderColor: useSmallCapBond ? 'var(--accent-border)' : undefined,
                background: useSmallCapBond ? 'var(--accent-soft)' : undefined,
                color: useSmallCapBond ? 'var(--accent-hover)' : undefined,
                fontWeight: useSmallCapBond ? 600 : 500,
              }}
            >
              <input
                type="checkbox"
                checked={useSmallCapBond}
                onChange={(e) => setUseSmallCapBond(e.target.checked)}
                style={{ accentColor: 'var(--accent)', margin: 0 }}
              />
              <span>
                小资金债基替代：国债 511010 → 城投债 511220（约 ¥{Math.round(bond511220LotCost).toLocaleString('zh-CN')}/手）
              </span>
            </label>
          )}
          {plan.usesUsd && (
            <div className="fx-inline-row card-desc tabular">
              <span>
                USD/CNY：
                {plan.fxMissing ? (
                  <strong className="tone-up">缺少实时汇率，请手动填写</strong>
                ) : (
                  <>
                    <strong>{plan.fxRateUsed.toFixed(4)}</strong>
                    {manualFx.trim() ? '（手动覆盖）' : data.fx_usdcny?.date ? `（${data.fx_usdcny.date}）` : ''}
                  </>
                )}
              </span>
              <input
                type="number"
                step="0.01"
                min="1"
                max="20"
                className="fx-input tabular"
                placeholder={data.fx_usdcny?.rate ? String(data.fx_usdcny.rate) : '如 6.70'}
                value={manualFx}
                onChange={(e) => setManualFx(e.target.value)}
                aria-label="手动USD/CNY汇率"
              />
            </div>
          )}
        </div>

        {/* Strategy-specific practical reminders */}
        <div className="planner-tips">
          {selected.id === 'GV100_R3' && (
            <div className={`tip-banner ${r3CheckDays !== null && r3CheckDays <= 2 ? 'warn' : 'info'}`}>
              <strong>R3 周检提示：</strong>
              下次周五收盘检查为 <strong>{selected.nextCheckDate}</strong>
              {r3CheckDays !== null ? `（约 ${r3CheckDays} 天后）` : ''}。
              {r3CheckDays !== null && r3CheckDays <= 2
                ? ' 距离下次周检很近，如果你担心刚买就切换，也可以等周五收盘信号确认后再下单，省一次双边手续费。'
                : ' 常规做法是把新工资直接加仓到当前持有腿，周五收盘若发生切换再一次性换仓。'}
              {selected.bothNegativeDefense && ' 当前两只 25 日动量均为负，处于价值100防守状态。'}
            </div>
          )}
          {(selected.id === 'GV100_5050_M' || selected.id === 'GV100_5050_Q') && (
            <div className="tip-banner info">
              <strong>50/50 工资补齐法：</strong>
              每次发工资先用「只买不卖」模式全部补进目前偏低的那一腿，往往不需要卖出就能把比例拉回 50/50，省手续费也避免卖飞。
            </div>
          )}
          {selected.marketType === 'US+CN' && (
            <div className="tip-banner warn">
              <strong>跨境账户提醒：</strong>
              该策略含美股 ETF（按 1 股起算、美元计价），需通过本人美股账户换汇买入；下方已同时换算人民币与美元估算金额。
            </div>
          )}
          {mode === 'buy_only' && plan.nonTargetHoldings.length > 0 && (
            <div className="tip-banner warn">
              <strong>检测到非当前目标持仓：</strong>
              你填报的{' '}
              {plan.nonTargetHoldings.map((r) => `${r.name}(${r.code}) ${r.currentShares.toLocaleString()}股`).join('、')}{' '}
              已不在最新信号目标内。「只买不卖」模式不会动它；如需同步切换，请切到「<strong>全额再平衡（含卖出旧持仓）</strong>」。
            </div>
          )}
          {plan.fxMissing && (
            <div className="tip-banner warn">
              <strong>汇率缺失拦截：</strong>
              未获取到最新 USD/CNY 参考汇率，已暂停美股标的下单计算（不再使用过期兜底汇率）。请在上方输入当前券商参考汇率后再算。
            </div>
          )}
          {canUseSmallCapBond && useSmallCapBond && (
            <div className="tip-banner info">
              <strong>已启用小资金债基替代（511010 → 511220）：</strong>
              计算目标中的国债ETF(511010，约 ¥{Math.round(bond511010LotCost).toLocaleString('zh-CN')}/手)已按 1:1 权重映射为城投债ETF(511220，约 ¥{Math.round(bond511220LotCost).toLocaleString('zh-CN')}/手)；只买不卖模式下保留已有 511010 并将其市值计入债券仓位（不重复加买）；全额再平衡模式下会将已有 511010 卖出并统一换为 511220。注：511220 为中短久期信用债，不等价于主权国债，小资金建议确认券商免五。
            </div>
          )}
          {canUseSmallCapBond && !useSmallCapBond && bond511010Unaffordable && (
            <div className="tip-banner warn" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
              <span>
                <strong>小资金提醒：</strong>
                国债ETF(511010) 单手约 ¥{Math.round(bond511010LotCost).toLocaleString('zh-CN')}，当前预算不足 ¥30,000 时防守债腿可能无法整手建仓。
              </span>
              <button
                type="button"
                className="chip-btn active"
                onClick={() => setUseSmallCapBond(true)}
              >
                一键切换 511010 → 511220（约 ¥{Math.round(bond511220LotCost).toLocaleString('zh-CN')}/手）
              </button>
            </div>
          )}
          {selected.id === 'GV100_F5' && data.gv100.etf_basis.f5_live_signal?.small_cap_bond_note && (
            <div className="tip-banner info">
              <strong>F5 小资金提示：</strong>
              {data.gv100.etf_basis.f5_live_signal.small_cap_bond_note}
            </div>
          )}
          {selected.id === 'GV100_F3' && data.gv100.etf_basis.f3_live_signal?.small_cap_bond_note && (
            <div className="tip-banner info">
              <strong>F3 小资金提示：</strong>
              {data.gv100.etf_basis.f3_live_signal.small_cap_bond_note}
            </div>
          )}
          {plan.missingPriceSymbols.length > 0 && (
            <div className="tip-banner warn">
              <strong>价格缺失保护：</strong>
              {plan.missingPriceSymbols.join(', ')} 缺少最新参考价或汇率，已按目标权重保留对应现金（约 {fmtMoneyCny(plan.reservedMissingSleeveCny)}），不会把资金误分配到其他标的。
            </div>
          )}
        </div>
      </section>

      {/* 2. Optional Existing Holdings (localStorage only) */}
      <section className="card" aria-label="现有持仓录入">
        <div className="card-head">
          <div>
            <h2>当前已有持仓（可选 · 仅存本机浏览器）</h2>
            <p className="card-desc">
              如果是第一次建仓，保持全部为 0 即可；如果以前买过，填入现有股数就能算出最优补仓方案。
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button type="button" className="btn-ghost" onClick={handleClearHoldings}>
              清空持仓
            </button>
          </div>
        </div>

        <div className="holdings-input-grid">
          {holdingSymbols.map((sym) => {
            const isCash = sym === 'CASH';
            const sp = spotMap[sym];
            const tgt = effectiveTargets.find((t) => t.symbol === sym);
            const code = isCash ? 'CASH' : (sp?.code ?? tgt?.code ?? sym.replace(/^(USHJ|USZJ)/, ''));
            const name = isCash ? (tgt?.name ?? '人民币现金') : (sp?.name ?? tgt?.name ?? sym);
            const curSh = holdings[sym] ?? 0;
            const hasValidPx = Boolean(sp && Number.isFinite(sp.close) && sp.close > 0);
            const pxText = isCash
              ? '¥1.000（现金）'
              : hasValidPx
                ? `${sp.currency === 'USD' ? '$' : '¥'}${sp.close.toFixed(sp.currency === 'USD' ? 2 : 3)}`
                : '待更新';
            return (
              <div className={`holding-input-card ${tgt ? '' : 'non-target'}`} key={sym}>
                <div className="holding-input-meta">
                  <strong>
                    {name} <span className="code-chip">{code}</span>
                  </strong>
                  <small className="tabular">
                    {tgt ? `目标 ${(tgt.weight * 100).toFixed(0)}%` : '旧持仓/非目标'} · 现价 {pxText}
                  </small>
                </div>
                <label className="holding-input-box tabular">
                  <input
                    type="number"
                    min={0}
                    step={isCash ? 1 : (sp?.lot_size ?? 100)}
                    value={curSh || ''}
                    placeholder="0"
                    onChange={(e) => updateHolding(sym, e.target.value)}
                  />
                  <span>{isCash ? '元' : '股'}</span>
                </label>
              </div>
            );
          })}
        </div>

        {addableSymbols.length > 0 && (
          <div className="add-symbol-row">
            <select
              className="planner-select compact"
              value={extraSymbolInput}
              onChange={(e) => setExtraSymbolInput(e.target.value)}
            >
              <option value="">+ 添加其他已持有标的（如之前轮动残留）</option>
              {addableSymbols.map((s) => (
                <option key={s.symbol} value={s.symbol}>
                  {s.name} ({s.code}) · {s.currency}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn-ghost"
              disabled={!extraSymbolInput}
              onClick={() => {
                if (!extraSymbolInput) return;
                updateHolding(extraSymbolInput, String(spotMap[extraSymbolInput]?.lot_size ?? 100));
                setExtraSymbolInput('');
              }}
            >
              添加
            </button>
          </div>
        )}
      </section>

      {/* 3. Actionable Order List */}
      <section className="card" aria-label="本次建议买卖清单">
        <div className="card-head">
          <div>
            <h2>本次建议买卖清单（按整数手取整）</h2>
            <p className="card-desc">
              未计入券商佣金与滑点（ETF 单边通常万 0.5–万 1）；实际成交价格以盘中挂单为准。
            </p>
          </div>
          <div className="action-btn-group">
            <button
              type="button"
              className="btn-ghost"
              onClick={handleCopyOrders}
              disabled={plan.buyTotalCny <= 0 && plan.sellTotalCny <= 0}
            >
              {copiedNotice || '复制下单清单'}
            </button>
            {undoSnapshot && (
              <button
                type="button"
                className="btn-ghost"
                onClick={handleUndoApply}
              >
                撤销上次记录
              </button>
            )}
            <button
              type="button"
              className="btn-primary"
              onClick={handleApplyPlan}
              disabled={plan.buyTotalCny <= 0 && plan.sellTotalCny <= 0}
            >
              将本次结果记为我的持仓
            </button>
          </div>
        </div>

        {appliedNotice && <div className="tip-banner success" style={{ marginBottom: 12 }}>{appliedNotice}</div>}

        <div className="plan-kpi-grid tabular">
          <div className="regime-card">
            <small>执行前总资产（含新资金）</small>
            <strong>{fmtMoneyCny(plan.totalBeforeCny)}</strong>
            <p>可用资金 {fmtMoneyCny(plan.availableCashCny)}</p>
          </div>
          <div className="regime-card">
            <small>建议买入 / 卖出金额</small>
            <strong className={plan.buyTotalCny > 0 ? 'tone-up' : ''}>
              {fmtMoneyCny(plan.buyTotalCny)}
            </strong>
            <p>预计卖出 {fmtMoneyCny(plan.sellTotalCny)}</p>
          </div>
          <div className="regime-card">
            <small>预计剩余零钱</small>
            <strong>{fmtMoneyCny(plan.cashLeftCny)}</strong>
            <p>
              {plan.feeBufferCny > 0 ? `含缓冲约 ${fmtMoneyCny(plan.feeBufferCny)} · ` : ''}
              不足 1 手留待下月累加
            </p>
          </div>
          <div className="regime-card">
            <small>最大权重偏离（前 → 后）</small>
            <strong className={plan.maxDriftAfter <= plan.maxDriftBefore ? 'tone-down' : ''}>
              {fmtPct(plan.maxDriftBefore, 1)} → {fmtPct(plan.maxDriftAfter, 1)}
            </strong>
            <p>{plan.maxDriftAfter <= 0.02 ? '非常贴合目标比例' : '下月继续补齐更接近目标'}</p>
          </div>
        </div>

        <div className="table-scroll-hint">提示：小屏可左右滑动查看完整下单列</div>
        <div className="table-scroll-wrap sticky-first" style={{ marginTop: 8 }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>标的</th>
                <th className="num">参考价</th>
                <th className="num">现有股数 / 占比</th>
                <th className="num">目标占比</th>
                <th>建议操作</th>
                <th className="num">买卖股数（手数）</th>
                <th className="num">预计金额</th>
                <th className="num">执行后占比</th>
              </tr>
            </thead>
            <tbody>
              {plan.rows.map((r) => (
                <tr key={r.symbol}>
                  <td>
                    <strong>{r.name}</strong>{' '}
                    <span className="code-chip">{r.code}</span>
                    {r.adjustedFallback && <span className="mini-warn"> 复权价估算</span>}
                    {r.isNonTarget && <span className="mini-warn"> 非目标</span>}
                  </td>
                  <td className="num tabular">
                    {r.priceMissing ? (
                      '缺失'
                    ) : (
                      <>
                        {r.currency === 'USD' ? '$' : '¥'}
                        {r.priceLocal.toFixed(r.currency === 'USD' ? 2 : 3)}
                        <div className="cell-sub">{r.priceDate}</div>
                      </>
                    )}
                  </td>
                  <td className="num tabular">
                    {r.currentShares.toLocaleString()} 股
                    <div className="cell-sub">{fmtPct(r.currentWeight, 1)}</div>
                  </td>
                  <td className="num tabular">{fmtPct(r.targetWeight, 1)}</td>
                  <td>
                    <span className={`action-pill ${r.action.toLowerCase()}`}>
                      {r.code === 'CASH'
                        ? '保留现金'
                        : r.action === 'BUY'
                          ? '买入'
                          : r.action === 'SELL'
                            ? '卖出'
                            : '持有'}
                    </span>
                  </td>
                  <td className="num tabular">
                    {r.action === 'HOLD' ? (
                      '—'
                    ) : (
                      <>
                        <strong>
                          {r.action === 'BUY' ? '+' : '-'}
                          {Math.abs(r.deltaShares).toLocaleString()} 股
                        </strong>
                        <div className="cell-sub">
                          {r.lotSize === 100 ? `${r.lotCount} 手` : `${r.lotCount} 股`}
                        </div>
                      </>
                    )}
                  </td>
                  <td className="num tabular">
                    {r.action === 'HOLD' ? (
                      '—'
                    ) : (
                      <>
                        <strong>{fmtMoneyCny(r.estAmountCny)}</strong>
                        {r.currency === 'USD' && (
                          <div className="cell-sub">${r.estAmountLocal.toFixed(2)}</div>
                        )}
                      </>
                    )}
                  </td>
                  <td className="num tabular">
                    {fmtPct(r.postWeight, 1)}
                    <div className="cell-sub">{r.postShares.toLocaleString()} 股</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 4. Monthly Salary DCA Historical Simulator (XIRR, principal separated from profit) */}
      <section className="card" aria-label="月度发工资定投历史回测">
        <div className="card-head">
          <div>
            <h2>如果每月发工资定投：历史表现（XIRR 资金加权年化）</h2>
            <p className="card-desc">
              严格分离「本金」与「投资收益」，基于历史采样净值点模拟每月投入（{selected.curveLabel}）
            </p>
          </div>
          <div className="dca-inputs tabular">
            <label>
              初始本金（元）
              <input
                type="number"
                min={0}
                step={5000}
                value={dcaInitial}
                onChange={(e) => setDcaInitial(Math.max(0, Number(e.target.value) || 0))}
              />
            </label>
            <label>
              每月定投（元）
              <input
                type="number"
                min={0}
                step={1000}
                value={dcaMonthly}
                onChange={(e) => setDcaMonthly(Math.max(0, Number(e.target.value) || 0))}
              />
            </label>
          </div>
        </div>

        {dcaMain ? (
          <>
            <div className="plan-kpi-grid tabular">
              <div className="regime-card">
                <small>
                  累计投入本金（{dcaMain.monthsCount > 0 ? `${dcaMain.monthsCount} 个月` : '一次性投入'}）
                </small>
                <strong>{fmtMoneyCny(dcaMain.totalInvested)}</strong>
                <p>{dcaMain.startDate} — {dcaMain.endDate}</p>
              </div>
              <div className="regime-card">
                <small>期末总市值 / 净收益</small>
                <strong className={retTone(dcaMain.totalProfit)}>{fmtMoneyCny(dcaMain.finalValue)}</strong>
                <p className={retTone(dcaMain.totalProfit)}>
                  {dcaMain.totalProfit >= 0 ? '+' : ''}
                  {fmtMoneyCny(dcaMain.totalProfit)}（{fmtPct(dcaMain.returnOnCost, 1, true)}）
                </p>
              </div>
              <div className="regime-card">
                <small>资金加权年化（XIRR）</small>
                <strong className={retTone(dcaMain.xirr ?? 0)}>
                  {dcaMain.xirr !== null ? fmtPct(dcaMain.xirr, 2, true) : '—'}
                </strong>
                <p>考虑每笔工资投入时间差异</p>
              </div>
              <div className="regime-card">
                <small>最大浮亏（定投口径）/ 净值回撤</small>
                <strong className="tone-down">{fmtPct(dcaMain.maxPaperLossPct, 1)}</strong>
                <p>底层策略净值最大回撤 {fmtPct(dcaMain.strategyMdd, 1)}</p>
              </div>
            </div>

            {dcaMain.monthlyPoints.length >= 2 && (() => {
              const pts = dcaMain.monthlyPoints;
              const cw = 820;
              const ch = 220;
              const padL = 62;
              const padR = 16;
              const padT = 14;
              const padB = 26;
              const maxV = Math.max(...pts.map((p) => Math.max(p.invested, p.value)), 1);
              const xAt = (i: number) => padL + (i / Math.max(pts.length - 1, 1)) * (cw - padL - padR);
              const yAt = (v: number) => padT + (1 - v / maxV) * (ch - padT - padB);
              const investedPath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(p.invested).toFixed(1)}`).join(' ');
              const valuePath = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(p.value).toFixed(1)}`).join(' ');
              const dcaReleaseMarker = findReleaseMarkerX(pts.map((p) => p.d), selected.releaseDate, xAt, { padL, w: cw, padR });
              return (
                <div className="dca-chart-box">
                  <div className="dca-chart-legend">
                    <span><i className="swatch-val" />期末总市值</span>
                    <span><i className="swatch-inv" />累计投入本金</span>
                    {dcaReleaseMarker && <span style={{ color: '#A85B26' }}>┊ 发布日 {dcaReleaseMarker.date}</span>}
                  </div>
                  <div className="svg-wrap">
                    <svg viewBox={`0 0 ${cw} ${ch}`} role="img" aria-label="定投本金与总市值对比曲线">
                      {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                        const tv = maxV * t;
                        return (
                          <g key={t}>
                            <line x1={padL} x2={cw - padR} y1={yAt(tv)} y2={yAt(tv)} stroke="#EAE5D9" strokeWidth={0.85} strokeDasharray="2 3" />
                            <text x={padL - 8} y={yAt(tv) + 4} textAnchor="end" fontSize={11} fill="#86847C">
                              {tv >= 10000 ? `${(tv / 10000).toFixed(1)}万` : Math.round(tv)}
                            </text>
                          </g>
                        );
                      })}
                      {dcaReleaseMarker && (
                        <g className="release-marker">
                          {dcaReleaseMarker.hasForwardPoints && (
                            <rect
                              x={dcaReleaseMarker.x}
                              y={padT}
                              width={Math.max(0, cw - padR - dcaReleaseMarker.x)}
                              height={ch - padT - padB}
                              fill="rgba(201, 100, 66, 0.06)"
                            />
                          )}
                          <line
                            x1={dcaReleaseMarker.x}
                            x2={dcaReleaseMarker.x}
                            y1={padT}
                            y2={ch - padB}
                            stroke="#C96442"
                            strokeWidth={1.6}
                            strokeDasharray="4 3"
                          />
                          <text
                            x={
                              dcaReleaseMarker.labelAnchor === 'end'
                                ? dcaReleaseMarker.x - 4
                                : dcaReleaseMarker.labelAnchor === 'start'
                                  ? dcaReleaseMarker.x + 4
                                  : dcaReleaseMarker.x
                            }
                            y={padT + 11}
                            textAnchor={dcaReleaseMarker.labelAnchor}
                            fontSize={10.5}
                            fontWeight={600}
                            fill="#B45332"
                          >
                            {`发布日 ${dcaReleaseMarker.date}`}
                          </text>
                        </g>
                      )}
                      <path d={investedPath} fill="none" stroke="#8B8477" strokeWidth={1.8} strokeDasharray="5 3" strokeLinejoin="round" />
                      <path d={valuePath} fill="none" stroke="#C96442" strokeWidth={2.2} strokeLinejoin="round" />
                      {[0, 0.5, 1].map((t) => {
                        const idx = Math.round(t * (pts.length - 1));
                        return (
                          <text key={t} x={xAt(idx)} y={ch - 6} textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'} fontSize={11} fill="#86847C">
                            {pts[idx].d}
                          </text>
                        );
                      })}
                    </svg>
                  </div>
                </div>
              );
            })()}

            {gvDcaCompare.length > 0 && (
              <>
                <div className="table-scroll-hint">提示：小屏可左右滑动查看完整对比列</div>
                <div className="table-scroll-wrap sticky-first" style={{ marginTop: 8 }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>GV100 同口径定投对比</th>
                      <th className="num">累计投入</th>
                      <th className="num">期末市值</th>
                      <th className="num">累计收益率</th>
                      <th className="num">XIRR 年化</th>
                      <th className="num">最大浮亏</th>
                    </tr>
                  </thead>
                  <tbody>
                    {gvDcaCompare.map(({ option, res }) => {
                      if (!res) return null;
                      return (
                        <tr key={option.id} className={option.id === selected.id ? 'highlight-row' : ''}>
                          <td><strong>{option.shortLabel}</strong></td>
                          <td className="num tabular">{fmtMoneyCny(res.totalInvested)}</td>
                          <td className="num tabular"><strong>{fmtMoneyCny(res.finalValue)}</strong></td>
                          <td className={`num tabular ${retTone(res.returnOnCost)}`}>
                            {fmtPct(res.returnOnCost, 1, true)}
                          </td>
                          <td className={`num tabular ${retTone(res.xirr ?? 0)}`}>
                            <strong>{res.xirr !== null ? fmtPct(res.xirr, 2, true) : '—'}</strong>
                          </td>
                          <td className="num tabular tone-down">{fmtPct(res.maxPaperLossPct, 1)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                </div>
              </>
            )}
            <p className="card-desc" style={{ marginTop: 10 }}>
              注：历史定投回测基于降采样连续净值点（约 6–9 个交易日一点，非严格每月首个交易日收盘；底层净值最大回撤可能较全量日线略低估），未计入单月 100 股碎股留存差异与个人换汇费率，仅作机制对比参考，不构成未来收益保证。
            </p>
          </>
        ) : (
          <div className="tip-banner info">请输入大于 0 的初始本金或每月定投金额以查看模拟结果。</div>
        )}
      </section>
    </div>
  );
}
