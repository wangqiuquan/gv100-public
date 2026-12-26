import type { FocusStrategy, SnapshotData, SpotPriceItem } from './types';

export const BOND_ORIGINAL_SYMBOL = 'USHJ511010';
export const BOND_SMALLCAP_SYMBOL = 'USHJ511220';
export const BOND_SMALLCAP_CODE = '511220';
export const BOND_SMALLCAP_NAME = '城投债ETF';
export const SMALLCAP_BOND_HINT_THRESHOLD_CNY = 30000;

const BOND_CAPABLE_STRATEGY_IDS = new Set([
  'GV100_F5',
  'GV100_F3',
  'V3_3',
  'M5_1',
  'B2_6',
  'B2_5',
  'B2_4',
  'PAA',
]);

export interface FallbackCnSpotQuote {
  code: string;
  name: string;
  close: number;
  trade_date?: string;
}

export type PlannerStrategyId =
  | 'GV100_R3'
  | 'GV100_A3'
  | 'GV100_F5'
  | 'GV100_F3'
  | 'GV100_5050_M'
  | 'GV100_5050_Q'
  | string;

export type InflowMode = 'buy_only' | 'rebalance_all';

export interface StrategyTarget {
  symbol: string;
  code: string;
  name: string;
  weight: number;
}

export interface StrategyOption {
  id: PlannerStrategyId;
  group: 'GV100' | 'FOCUS';
  title: string;
  shortLabel: string;
  tag: string;
  marketType: 'CN' | 'US+CN';
  targets: StrategyTarget[];
  /** Previous or alternate symbols commonly held when rotating */
  relatedSymbols: string[];
  latestDate: string;
  releaseDate?: string;
  rebalanceNote: string;
  nextCheckDate?: string;
  bothNegativeDefense?: boolean;
  /** Simple daily curve { d, nav } for monthly DCA XIRR simulation */
  curve: Array<{ d: string; nav: number }>;
  curveLabel: string;
}

export interface InflowPlanRow {
  symbol: string;
  code: string;
  name: string;
  market: 'CN' | 'US';
  currency: 'CNY' | 'USD';
  lotSize: number;
  priceLocal: number;
  priceCny: number;
  priceDate: string;
  priceMissing: boolean;
  adjustedFallback: boolean;
  currentShares: number;
  currentValueCny: number;
  currentWeight: number;
  targetWeight: number;
  action: 'BUY' | 'SELL' | 'HOLD';
  deltaShares: number;
  lotCount: number;
  estAmountCny: number;
  estAmountLocal: number;
  postShares: number;
  postValueCny: number;
  postWeight: number;
  isNonTarget: boolean;
}

export interface InflowPlanResult {
  rows: InflowPlanRow[];
  totalBeforeCny: number;
  totalAfterCny: number;
  availableCashCny: number;
  buyTotalCny: number;
  sellTotalCny: number;
  cashLeftCny: number;
  maxDriftBefore: number;
  maxDriftAfter: number;
  nonTargetHoldings: InflowPlanRow[];
  missingPriceSymbols: string[];
  fxRateUsed: number;
  fxFallback: boolean;
  fxMissing: boolean;
  usesUsd: boolean;
  feeBufferPct: number;
  feeBufferCny: number;
  reservedMissingSleeveCny: number;
}

export interface MonthlyDcaResult {
  initialLumpSum: number;
  monthlyAmount: number;
  monthsCount: number;
  startDate: string;
  endDate: string;
  totalInvested: number;
  finalValue: number;
  totalProfit: number;
  returnOnCost: number;
  xirr: number | null;
  strategyMdd: number;
  maxPaperLossPct: number;
  monthlyPoints: Array<{ d: string; invested: number; value: number }>;
}

export function buildSpotMap(
  data: SnapshotData,
  fallbackCnQuotes?: Record<string, FallbackCnSpotQuote | undefined>,
): Record<string, SpotPriceItem> {
  const map: Record<string, SpotPriceItem> = { ...(data.spot_prices || {}) };
  // Ensure 159259 / 159263 are always available even with an older snapshot schema
  if (!map.USZJ159259 && data.etf_spot_prices?.['159259']) {
    const p = data.etf_spot_prices['159259'];
    map.USZJ159259 = {
      symbol: 'USZJ159259',
      code: '159259',
      name: p.name,
      date: p.date,
      close: p.close,
      currency: 'CNY',
      lot_size: 100,
      market: 'CN',
    };
  }
  if (!map.USZJ159263 && data.etf_spot_prices?.['159263']) {
    const p = data.etf_spot_prices['159263'];
    map.USZJ159263 = {
      symbol: 'USZJ159263',
      code: '159263',
      name: p.name,
      date: p.date,
      close: p.close,
      currency: 'CNY',
      lot_size: 100,
      market: 'CN',
    };
  }
  if (fallbackCnQuotes) {
    for (const [sym, q] of Object.entries(fallbackCnQuotes)) {
      if (!q || map[sym] || !Number.isFinite(q.close) || q.close <= 0) continue;
      map[sym] = {
        symbol: sym,
        code: q.code,
        name: q.name,
        date: q.trade_date || data.meta.latest_trade_date,
        close: q.close,
        currency: 'CNY',
        lot_size: 100,
        market: 'CN',
      };
    }
  }
  return map;
}

export function strategyCanHoldBond511010(option: Pick<StrategyOption, 'id' | 'targets' | 'relatedSymbols'>): boolean {
  return (
    BOND_CAPABLE_STRATEGY_IDS.has(option.id)
    || option.targets.some((t) => t.symbol === BOND_ORIGINAL_SYMBOL)
    || option.relatedSymbols.includes(BOND_ORIGINAL_SYMBOL)
  );
}

export function applySmallCapBondTargets(
  targets: StrategyTarget[],
  spotPrices?: Record<string, SpotPriceItem>,
): StrategyTarget[] {
  const merged = new Map<string, StrategyTarget>();
  for (const t of targets) {
    if (t.symbol === BOND_ORIGINAL_SYMBOL) {
      const sp = spotPrices?.[BOND_SMALLCAP_SYMBOL];
      const existing = merged.get(BOND_SMALLCAP_SYMBOL);
      merged.set(BOND_SMALLCAP_SYMBOL, {
        symbol: BOND_SMALLCAP_SYMBOL,
        code: sp?.code ?? BOND_SMALLCAP_CODE,
        name: sp?.name ?? BOND_SMALLCAP_NAME,
        weight: (existing?.weight ?? 0) + t.weight,
      });
    } else {
      const existing = merged.get(t.symbol);
      merged.set(t.symbol, existing ? { ...existing, weight: existing.weight + t.weight } : { ...t });
    }
  }
  return Array.from(merged.values());
}

export function buildStrategyOptions(data: SnapshotData): StrategyOption[] {
  const etfPack = data.gv100.etf_basis;
  const idxPack = data.gv100.index_basis;
  const live = etfPack.live_signal;
  const a3Live = etfPack.a3_live_signal;
  const isGrowth = live.current_side === 'G';
  const isA3Growth = (a3Live?.current_side ?? live.current_side) === 'G';

  const gvEtfCurve = (key: 'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50') => {
    const win = etfPack.windows.etf_live ?? etfPack.windows.full;
    return (win?.curve ?? [])
      .map((p) => ({ d: p.d, nav: p[key] ?? NaN }))
      .filter((p) => Number.isFinite(p.nav) && p.nav > 0);
  };
  const gvIdxCurve = (key: 'R3' | 'A3' | 'F5' | 'F3' | 'M50' | 'Q50') => {
    const win = idxPack.windows.full;
    return (win?.curve ?? [])
      .map((p) => ({ d: p.d, nav: p[key] ?? NaN }))
      .filter((p) => Number.isFinite(p.nav) && p.nav > 0);
  };
  const f5Live = etfPack.f5_live_signal;
  const f3Live = etfPack.f3_live_signal;

  const options: StrategyOption[] = [
    {
      id: 'GV100_R3',
      group: 'GV100',
      title: '成长100/价值100 · R3 25日回归动量轮动',
      shortLabel: 'GV100 · R3 轮动',
      tag: '场内ETF实盘',
      marketType: 'CN',
      targets: [
        isGrowth
          ? { symbol: 'USZJ159259', code: '159259', name: '成长ETF易方达', weight: 1 }
          : { symbol: 'USZJ159263', code: '159263', name: '价值ETF易方达', weight: 1 },
      ],
      relatedSymbols: [isGrowth ? 'USZJ159263' : 'USZJ159259'],
      latestDate: etfPack.latest_date,
      releaseDate: etfPack.release_date,
      rebalanceNote: '每周五收盘检查 25 日回归动量，双负时切价值100防守',
      nextCheckDate: live.next_check_date,
      bothNegativeDefense: live.both_negative_defense,
      curve: gvIdxCurve('R3').length > 20 ? gvIdxCurve('R3') : gvEtfCurve('R3'),
      curveLabel: gvIdxCurve('R3').length > 20 ? '全收益指数14年口径（480080/480081）' : '场内ETF口径',
    },
    ...(a3Live
      ? [
          {
            id: 'GV100_A3',
            group: 'GV100' as const,
            title: '成长100/价值100 · A3 成长快退（正式）',
            shortLabel: 'GV100 · A3 成长快退',
            tag: '周进日退正式',
            marketType: 'CN' as const,
            targets: [
              isA3Growth
                ? { symbol: 'USZJ159259', code: '159259', name: '成长ETF易方达', weight: 1 }
                : { symbol: 'USZJ159263', code: '159263', name: '价值ETF易方达', weight: 1 },
            ],
            relatedSymbols: [isA3Growth ? 'USZJ159263' : 'USZJ159259'],
            latestDate: etfPack.latest_date,
            releaseDate: etfPack.release_date,
            rebalanceNote: '周五收盘决定成长/价值；非周五持成长时得分转弱即次日切回价值100（双负留价值）',
            nextCheckDate: live.next_check_date,
            bothNegativeDefense: live.both_negative_defense,
            curve: gvIdxCurve('A3').length > 20 ? gvIdxCurve('A3') : gvEtfCurve('A3'),
            curveLabel: gvIdxCurve('A3').length > 20 ? '全收益指数14年口径（480080/480081）' : '场内ETF口径',
          },
        ]
      : []),
    ...(f5Live
      ? [
          {
            id: 'GV100_F5',
            group: 'GV100' as const,
            title: '成长100/价值100 · F5 双刹车×动态金纳债（综合防守）',
            shortLabel: 'GV100 · F5 金纳债防守',
            tag: '双刹车·金纳债',
            marketType: 'CN' as const,
            targets: f5Live.current_weights.map((w) => ({
              symbol: w.symbol,
              code: w.code,
              name: w.name,
              weight: w.weight,
            })),
            relatedSymbols: ['USZJ159259', 'USZJ159263', 'USHJ518880', 'USHJ513100', 'USHJ511010', 'USHJ511220'],
            latestDate: etfPack.latest_date,
            releaseDate: etfPack.release_date,
            rebalanceNote: 'M1A日频滞后 + 波动>35%/48%刹车 + 双破MA120封顶50% → 动态黄金/纳指/国债（1万小资金国债腿可换511220）',
            nextCheckDate: live.next_check_date,
            bothNegativeDefense: f5Live.bear_cap_active,
            curve: gvIdxCurve('F5').length > 20 ? gvIdxCurve('F5') : gvEtfCurve('F5'),
            curveLabel: gvIdxCurve('F5').length > 20 ? '全收益指数14年口径（480080/480081）' : '场内ETF口径',
          },
        ]
      : []),
    ...(f3Live
      ? [
          {
            id: 'GV100_F3',
            group: 'GV100' as const,
            title: '成长100/价值100 · F3 双刹车×纯国内债金（70债30金）',
            shortLabel: 'GV100 · F3 纯国内债金',
            tag: '双刹车·纯国内',
            marketType: 'CN' as const,
            targets: f3Live.current_weights.map((w) => ({
              symbol: w.symbol,
              code: w.code,
              name: w.name,
              weight: w.weight,
            })),
            relatedSymbols: ['USZJ159259', 'USZJ159263', 'USHJ511010', 'USHJ511220', 'USHJ518880'],
            latestDate: etfPack.latest_date,
            releaseDate: etfPack.release_date,
            rebalanceNote: 'M1A日频滞后 + 波动>35%/48%刹车 + 双破MA120封顶50% → 纯国内70债30金·零QDII溢价（1万小资金国债腿可换511220）',
            nextCheckDate: live.next_check_date,
            bothNegativeDefense: f3Live.bear_cap_active,
            curve: gvIdxCurve('F3').length > 20 ? gvIdxCurve('F3') : gvEtfCurve('F3'),
            curveLabel: gvIdxCurve('F3').length > 20 ? '全收益指数14年口径（480080/480081）' : '场内ETF口径',
          },
        ]
      : []),
    {
      id: 'GV100_5050_M',
      group: 'GV100',
      title: '成长100/价值100 · 50/50 月度再平衡',
      shortLabel: 'GV100 · 50/50月度',
      tag: '等权低换手',
      marketType: 'CN',
      targets: [
        { symbol: 'USZJ159259', code: '159259', name: '成长ETF易方达', weight: 0.5 },
        { symbol: 'USZJ159263', code: '159263', name: '价值ETF易方达', weight: 0.5 },
      ],
      relatedSymbols: [],
      latestDate: etfPack.latest_date,
      releaseDate: etfPack.release_date,
      rebalanceNote: `每月末检查；上次 ${etfPack.rebalance_assistant.monthly_5050.last_rebal_date}，下次 ${etfPack.rebalance_assistant.monthly_5050.next_rebal_date}`,
      nextCheckDate: etfPack.rebalance_assistant.monthly_5050.next_rebal_date,
      curve: gvIdxCurve('M50').length > 20 ? gvIdxCurve('M50') : gvEtfCurve('M50'),
      curveLabel: gvIdxCurve('M50').length > 20 ? '全收益指数14年口径（480080/480081）' : '场内ETF口径',
    },
    {
      id: 'GV100_5050_Q',
      group: 'GV100',
      title: '成长100/价值100 · 50/50 季度再平衡',
      shortLabel: 'GV100 · 50/50季度',
      tag: '等权极低换手',
      marketType: 'CN',
      targets: [
        { symbol: 'USZJ159259', code: '159259', name: '成长ETF易方达', weight: 0.5 },
        { symbol: 'USZJ159263', code: '159263', name: '价值ETF易方达', weight: 0.5 },
      ],
      relatedSymbols: [],
      latestDate: etfPack.latest_date,
      releaseDate: etfPack.release_date,
      rebalanceNote: `每季末检查；上次 ${etfPack.rebalance_assistant.quarterly_5050.last_rebal_date}，下次 ${etfPack.rebalance_assistant.quarterly_5050.next_rebal_date}`,
      nextCheckDate: etfPack.rebalance_assistant.quarterly_5050.next_rebal_date,
      curve: gvIdxCurve('Q50').length > 20 ? gvIdxCurve('Q50') : gvEtfCurve('Q50'),
      curveLabel: gvIdxCurve('Q50').length > 20 ? '全收益指数14年口径（480080/480081）' : '场内ETF口径',
    },
  ];

  for (const fs of data.focus_strategies as FocusStrategy[]) {
    const targetSet = new Set(fs.current_weights.map((w) => w.symbol));
    const related = new Set<string>();
    for (const pw of fs.previous_weights || []) {
      if (!targetSet.has(pw.symbol)) related.add(pw.symbol);
    }
    for (const sw of (fs.recent_switches || []).slice(0, 3)) {
      for (const item of sw.from || []) {
        if (!targetSet.has(item.symbol)) related.add(item.symbol);
      }
    }
    if (BOND_CAPABLE_STRATEGY_IDS.has(fs.id) || targetSet.has(BOND_ORIGINAL_SYMBOL) || related.has(BOND_ORIGINAL_SYMBOL)) {
      related.add(BOND_SMALLCAP_SYMBOL);
    }
    options.push({
      id: fs.id,
      group: 'FOCUS',
      title: `${fs.title} (${fs.id})`,
      shortLabel: `${fs.id} · ${fs.tag}`,
      tag: fs.tag,
      marketType: fs.market_type,
      targets: fs.current_weights.map((w) => ({
        symbol: w.symbol,
        code: w.code,
        name: w.name,
        weight: w.weight,
      })),
      relatedSymbols: Array.from(related),
      latestDate: fs.latest_date,
      releaseDate: fs.release_date,
      rebalanceNote: `${fs.summary} · 上次调仓 ${fs.last_switch_date}`,
      curve: fs.curve,
      curveLabel: `策略历史净值（起始 ${fs.metrics_full.start_date}）`,
    });
  }

  return options;
}

export function computeInflowPlan(params: {
  targets: StrategyTarget[];
  spotPrices: Record<string, SpotPriceItem>;
  fxRate: number | null;
  newCashCny: number;
  extraCashCny: number;
  existingShares: Record<string, number>;
  mode: InflowMode;
  feeBufferPct?: number;
  substituteBond511220?: boolean;
}): InflowPlanResult {
  const { spotPrices, mode, substituteBond511220 } = params;
  const targets = substituteBond511220
    ? applySmallCapBondTargets(params.targets, spotPrices)
    : params.targets;
  const hasValidFx = Boolean(params.fxRate && Number.isFinite(params.fxRate) && Number(params.fxRate) > 0);
  const availableCashCny = Math.max(0, Number(params.newCashCny) || 0) + Math.max(0, Number(params.extraCashCny) || 0);
  const feeBufferPct = Math.max(0, Math.min(0.05, Number(params.feeBufferPct) || 0));
  const feeBufferCny = availableCashCny * feeBufferPct;

  // Normalize target weights defensively
  const weightSum = targets.reduce((acc, t) => acc + Math.max(0, t.weight), 0);
  const normTargets = targets.map((t) => ({
    ...t,
    weight: weightSum > 0 ? Math.max(0, t.weight) / weightSum : 0,
  }));
  const targetMap = new Map<string, StrategyTarget>();
  for (const t of normTargets) targetMap.set(t.symbol, t);

  // Collect all symbols: targets + any positive existing holdings
  const allSymbols: string[] = normTargets.map((t) => t.symbol);
  for (const [sym, sh] of Object.entries(params.existingShares)) {
    if (sh > 0 && !targetMap.has(sym)) allSymbols.push(sym);
  }

  const isCashSymbol = (sym: string, code?: string) => sym === 'CASH' || code === 'CASH';

  // Detect USD exposure first so we never silently invent an FX rate.
  let usesUsd = false;
  for (const sym of allSymbols) {
    if (isCashSymbol(sym, targetMap.get(sym)?.code)) continue;
    const sp = spotPrices[sym];
    const market: 'CN' | 'US' = sp?.market ?? (/^(USHJ|USZJ)/.test(sym) ? 'CN' : 'US');
    const currency: 'CNY' | 'USD' = sp?.currency ?? (market === 'CN' ? 'CNY' : 'USD');
    if (currency === 'USD') usesUsd = true;
  }
  const fxMissing = usesUsd && !hasValidFx;
  const fxFallback = fxMissing;
  const fxRateUsed = hasValidFx ? Number(params.fxRate) : 0;

  const missingPriceSymbols: string[] = [];

  const metaOf = (sym: string) => {
    const sp = spotPrices[sym];
    const t = targetMap.get(sym);
    if (isCashSymbol(sym, t?.code)) {
      return {
        symbol: sym,
        code: 'CASH',
        name: t?.name ?? '人民币现金',
        market: 'CN' as const,
        currency: 'CNY' as const,
        lotSize: 1,
        priceLocal: 1,
        priceCny: 1,
        priceDate: '',
        priceMissing: false,
        adjustedFallback: false,
        targetWeight: t?.weight ?? 0,
        isNonTarget: !t,
        isCash: true,
      };
    }
    const market: 'CN' | 'US' = sp?.market ?? (/^(USHJ|USZJ)/.test(sym) ? 'CN' : 'US');
    const currency: 'CNY' | 'USD' = sp?.currency ?? (market === 'CN' ? 'CNY' : 'USD');
    const lotSize = sp?.lot_size ?? (market === 'CN' ? 100 : 1);
    const priceLocal = sp && Number.isFinite(sp.close) && sp.close > 0 ? sp.close : 0;
    const priceMissing = priceLocal <= 0 || (currency === 'USD' && fxMissing);
    if (priceMissing) missingPriceSymbols.push(sym);
    const priceCny = currency === 'USD' ? (fxMissing ? 0 : priceLocal * fxRateUsed) : priceLocal;
    return {
      symbol: sym,
      code: sp?.code ?? t?.code ?? sym.replace(/^(USHJ|USZJ)/, ''),
      name: sp?.name ?? t?.name ?? sym,
      market,
      currency,
      lotSize,
      priceLocal,
      priceCny,
      priceDate: sp?.date ?? '',
      priceMissing,
      adjustedFallback: Boolean(sp?.adjusted_fallback),
      targetWeight: t?.weight ?? 0,
      isNonTarget: !t,
      isCash: false,
    };
  };

  const metas = allSymbols.map(metaOf);
  const currentSharesMap: Record<string, number> = {};
  const deltaSharesMap: Record<string, number> = {};
  let existingValueCny = 0;

  for (const m of metas) {
    const sh = Math.max(0, Math.floor(Number(params.existingShares[m.symbol]) || 0));
    currentSharesMap[m.symbol] = sh;
    deltaSharesMap[m.symbol] = 0;
    existingValueCny += sh * m.priceCny;
  }

  const totalBeforeCny = existingValueCny + availableCashCny;
  const targetMetas = metas.filter((m) => !m.isNonTarget && !m.isCash && !m.priceMissing && m.priceCny > 0);
  const missingWeightSum = metas
    .filter((m) => !m.isNonTarget && !m.isCash && (m.priceMissing || m.priceCny <= 0))
    .reduce((acc, m) => acc + m.targetWeight, 0);
  const cashAfterBufferCny = Math.max(0, availableCashCny - feeBufferCny);
  const reservedMissingSleeveCny = cashAfterBufferCny * Math.min(1, Math.max(0, missingWeightSum));
  const targetPortfolioBaseForCash = Math.max(0, totalBeforeCny - feeBufferCny);
  const cashTargetReserveCny = metas
    .filter((m) => !m.isNonTarget && m.isCash)
    .reduce((acc, m) => acc + Math.max(0, targetPortfolioBaseForCash * m.targetWeight - currentSharesMap[m.symbol] * m.priceCny), 0);
  const effectiveCashTargetReserveCny = Math.min(
    Math.max(0, cashAfterBufferCny - reservedMissingSleeveCny),
    cashTargetReserveCny,
  );
  const investableCashCny = Math.max(0, cashAfterBufferCny - reservedMissingSleeveCny - effectiveCashTargetReserveCny);

  if (mode === 'buy_only') {
    let remainingCash = investableCashCny;
    const validTargetWeight = targetMetas.reduce((a, m) => a + m.targetWeight, 0);
    const targetPortfolioBase = Math.max(0, totalBeforeCny - feeBufferCny);
    const existing511010Meta = substituteBond511220
      ? metas.find((m) => m.symbol === BOND_ORIGINAL_SYMBOL && m.isNonTarget && !m.priceMissing && m.priceCny > 0)
      : undefined;
    const creditedBondValue = (symbol: string) =>
      symbol === BOND_SMALLCAP_SYMBOL && existing511010Meta
        ? (currentSharesMap[BOND_ORIGINAL_SYMBOL] ?? 0) * existing511010Meta.priceCny
        : 0;
    const deficits = targetMetas.map((m) => {
      const curVal = currentSharesMap[m.symbol] * m.priceCny + creditedBondValue(m.symbol);
      return Math.max(0, targetPortfolioBase * m.targetWeight - curVal);
    });
    const totalDeficit = deficits.reduce((a, b) => a + b, 0);

    // Phase 1: proportional floor allocation to lotSize (missing & cash sleeves remain held in cash)
    targetMetas.forEach((m, idx) => {
      const shareRatio =
        totalDeficit > 0
          ? deficits[idx] / totalDeficit
          : validTargetWeight > 0
            ? m.targetWeight / validTargetWeight
            : 0;
      const budget = investableCashCny * shareRatio;
      const lotCost = m.priceCny * m.lotSize;
      if (lotCost <= 0) return;
      const lots = Math.floor(budget / lotCost);
      const buySh = lots * m.lotSize;
      if (buySh > 0 && lots * lotCost <= remainingCash + 1e-6) {
        deltaSharesMap[m.symbol] += buySh;
        remainingCash -= lots * lotCost;
      }
    });

    // Phase 2: greedy 1-lot remainder allocation only when buying moves closer to target (|afterGap| < |gap|)
    for (let guard = 0; guard < 500; guard++) {
      let best: { symbol: string; lotSize: number; lotCost: number; gap: number } | null = null;
      for (const m of targetMetas) {
        const lotCost = m.priceCny * m.lotSize;
        if (lotCost <= 0 || lotCost > remainingCash + 1e-6) continue;
        const projectedVal =
          (currentSharesMap[m.symbol] + deltaSharesMap[m.symbol]) * m.priceCny + creditedBondValue(m.symbol);
        const gap = targetPortfolioBase * m.targetWeight - projectedVal;
        if (gap <= lotCost / 2) continue;
        if (!best || gap > best.gap) {
          best = { symbol: m.symbol, lotSize: m.lotSize, lotCost, gap };
        }
      }
      if (!best) break;
      deltaSharesMap[best.symbol] += best.lotSize;
      remainingCash -= best.lotCost;
    }
  } else {
    // rebalance_all: sell 100% of priced non-target holdings + align valid targets while preserving fee buffer, missing-sleeve & cash-target reserves
    for (const m of metas) {
      if (m.isNonTarget && !m.isCash && !m.priceMissing && m.priceCny > 0 && currentSharesMap[m.symbol] > 0) {
        deltaSharesMap[m.symbol] = -currentSharesMap[m.symbol];
      }
    }

    const targetPortfolioBase = Math.max(0, totalBeforeCny - feeBufferCny);

    // First handle valid target assets: compute lot-rounded target shares
    for (const m of targetMetas) {
      const lotCost = m.priceCny * m.lotSize;
      if (lotCost <= 0) continue;
      const desiredLots = Math.round((targetPortfolioBase * m.targetWeight) / lotCost);
      const desiredShares = desiredLots * m.lotSize;
      const delta = desiredShares - currentSharesMap[m.symbol];
      if (delta < 0) {
        const sellSh = Math.min(currentSharesMap[m.symbol], Math.abs(delta));
        deltaSharesMap[m.symbol] = -sellSh;
      } else {
        deltaSharesMap[m.symbol] = delta;
      }
    }

    // Recompute exact budget after target trims (respecting turnoverBuffer + missing-sleeve reserve + cash target reserve)
    let actualSell = 0;
    let actualBuy = 0;
    for (const m of metas) {
      const d = deltaSharesMap[m.symbol];
      if (d < 0) actualSell += Math.abs(d) * m.priceCny;
      if (d > 0) actualBuy += d * m.priceCny;
    }
    const turnoverBufferCny = Math.max(feeBufferCny, (actualSell + actualBuy) * feeBufferPct);
    const rebalCashReserveCny = metas
      .filter((m) => !m.isNonTarget && m.isCash)
      .reduce((acc, m) => acc + Math.max(0, targetPortfolioBase * m.targetWeight - currentSharesMap[m.symbol] * m.priceCny), 0);
    let remainingCash =
      availableCashCny + actualSell - actualBuy - (turnoverBufferCny + reservedMissingSleeveCny + rebalCashReserveCny);

    // Trim buy lots if rounding or fee buffer overspent cash
    for (let guard = 0; guard < 500 && remainingCash < -1e-6; guard++) {
      let worst: { symbol: string; lotSize: number; lotCost: number; over: number } | null = null;
      for (const m of targetMetas) {
        if (deltaSharesMap[m.symbol] < m.lotSize) continue;
        const lotCost = m.priceCny * m.lotSize;
        const postVal = (currentSharesMap[m.symbol] + deltaSharesMap[m.symbol]) * m.priceCny;
        const over = postVal - targetPortfolioBase * m.targetWeight;
        if (!worst || over > worst.over) {
          worst = { symbol: m.symbol, lotSize: m.lotSize, lotCost, over };
        }
      }
      if (!worst) break;
      deltaSharesMap[worst.symbol] -= worst.lotSize;
      remainingCash += worst.lotCost;
    }

    // Spend spare cash on most underweight target lot only when buying moves closer to target
    for (let guard = 0; guard < 500; guard++) {
      let best: { symbol: string; lotSize: number; lotCost: number; gap: number } | null = null;
      for (const m of targetMetas) {
        const lotCost = m.priceCny * m.lotSize;
        if (lotCost <= 0 || lotCost > remainingCash + 1e-6) continue;
        const projectedVal = (currentSharesMap[m.symbol] + deltaSharesMap[m.symbol]) * m.priceCny;
        const gap = targetPortfolioBase * m.targetWeight - projectedVal;
        if (gap <= lotCost / 2) continue;
        if (!best || gap > best.gap) {
          best = { symbol: m.symbol, lotSize: m.lotSize, lotCost, gap };
        }
      }
      if (!best) break;
      deltaSharesMap[best.symbol] += best.lotSize;
      remainingCash -= best.lotCost;
    }
  }

  let buyTotalCny = 0;
  let sellTotalCny = 0;
  for (const m of metas) {
    const d = deltaSharesMap[m.symbol];
    if (d > 0) buyTotalCny += d * m.priceCny;
    if (d < 0) sellTotalCny += Math.abs(d) * m.priceCny;
  }
  const cashLeftCny = Math.max(0, availableCashCny + sellTotalCny - buyTotalCny);
  const postHoldingsValCny = metas.reduce(
    (acc, m) => acc + (currentSharesMap[m.symbol] + deltaSharesMap[m.symbol]) * m.priceCny,
    0,
  );
  const totalAfterCny = postHoldingsValCny + cashLeftCny;

  const rows: InflowPlanRow[] = metas.map((m) => {
    const curSh = currentSharesMap[m.symbol];
    const delta = deltaSharesMap[m.symbol];
    const postSh = curSh + delta;
    const curVal = curSh * m.priceCny;
    const postVal = postSh * m.priceCny;
    const curW = existingValueCny > 0 ? curVal / existingValueCny : 0;
    const postW = postHoldingsValCny > 0 ? postVal / postHoldingsValCny : 0;
    const absDelta = Math.abs(delta);
    return {
      symbol: m.symbol,
      code: m.code,
      name: m.name,
      market: m.market,
      currency: m.currency,
      lotSize: m.lotSize,
      priceLocal: m.priceLocal,
      priceCny: m.priceCny,
      priceDate: m.priceDate,
      priceMissing: m.priceMissing,
      adjustedFallback: m.adjustedFallback,
      currentShares: curSh,
      currentValueCny: curVal,
      currentWeight: curW,
      targetWeight: m.targetWeight,
      action: delta > 0 ? 'BUY' : delta < 0 ? 'SELL' : 'HOLD',
      deltaShares: delta,
      lotCount: m.lotSize > 0 ? absDelta / m.lotSize : absDelta,
      estAmountCny: absDelta * m.priceCny,
      estAmountLocal: absDelta * m.priceLocal,
      postShares: postSh,
      postValueCny: postVal,
      postWeight: postW,
      isNonTarget: m.isNonTarget,
    };
  });

  const targetRows = rows.filter((r) => !r.isNonTarget);
  const maxDriftBefore =
    existingValueCny > 0 && targetRows.length
      ? Math.max(...rows.map((r) => Math.abs(r.currentWeight - r.targetWeight)))
      : 0;
  const maxDriftAfter =
    postHoldingsValCny > 0 && targetRows.length
      ? Math.max(...rows.map((r) => Math.abs(r.postWeight - r.targetWeight)))
      : 0;

  return {
    rows,
    totalBeforeCny,
    totalAfterCny,
    availableCashCny,
    buyTotalCny,
    sellTotalCny,
    cashLeftCny,
    maxDriftBefore,
    maxDriftAfter,
    nonTargetHoldings: rows.filter((r) => r.isNonTarget && r.currentShares > 0),
    missingPriceSymbols,
    fxRateUsed,
    fxFallback,
    fxMissing,
    usesUsd,
    feeBufferPct,
    feeBufferCny,
    reservedMissingSleeveCny,
  };
}

function solveXirr(flows: Array<{ date: string; amount: number }>): number | null {
  if (flows.length < 2) return null;
  const hasNeg = flows.some((f) => f.amount < 0);
  const hasPos = flows.some((f) => f.amount > 0);
  if (!hasNeg || !hasPos) return null;

  const t0 = Date.parse(`${flows[0].date}T00:00:00Z`);
  if (!Number.isFinite(t0)) return null;
  const parsed: Array<{ years: number; amount: number }> = [];
  for (const f of flows) {
    const ts = Date.parse(`${f.date}T00:00:00Z`);
    if (!Number.isFinite(ts) || !Number.isFinite(f.amount)) return null;
    parsed.push({ years: (ts - t0) / (365 * 86_400_000), amount: f.amount });
  }
  const maxY = Math.max(...parsed.map((p) => p.years));
  if (!Number.isFinite(maxY) || maxY <= 1e-6) return null;

  const npv = (rate: number) => {
    let s = 0;
    for (const p of parsed) {
      s += p.amount / Math.pow(1 + rate, p.years);
    }
    return s;
  };

  let lo = -0.99;
  let hi = 2.0;
  let fLo = npv(lo);
  let fHi = npv(hi);
  if (!Number.isFinite(fLo) || !Number.isFinite(fHi)) return null;
  for (let i = 0; i < 20 && fLo * fHi > 0; i++) {
    hi *= 2;
    fHi = npv(hi);
    if (!Number.isFinite(fHi) || hi > 1000) return null;
  }
  if (!Number.isFinite(fLo) || !Number.isFinite(fHi) || fLo * fHi > 0) return null;

  for (let i = 0; i < 90; i++) {
    const mid = (lo + hi) / 2;
    const fMid = npv(mid);
    if (!Number.isFinite(fMid)) return null;
    if (Math.abs(fMid) < 1e-6 || (hi - lo) < 1e-7) return mid;
    if (fLo * fMid <= 0) {
      hi = mid;
      fHi = fMid;
    } else {
      lo = mid;
      fLo = fMid;
    }
  }
  return (lo + hi) / 2;
}

export function simulateMonthlyDca(params: {
  curve: Array<{ d: string; nav: number }>;
  initialLumpSum: number;
  monthlyAmount: number;
}): MonthlyDcaResult | null {
  const { curve } = params;
  if (!curve || curve.length < 2) return null;
  const initAmt = Math.max(0, Number(params.initialLumpSum) || 0);
  const monAmt = Math.max(0, Number(params.monthlyAmount) || 0);
  if (initAmt <= 0 && monAmt <= 0) return null;

  const validCurve = curve.filter((pt) => Number.isFinite(pt.nav) && pt.nav > 0);
  if (validCurve.length < 2) return null;

  let units = 0;
  let totalInvested = 0;
  let monthsCount = 0;
  let lastMonth = '';
  let peakNav = -Infinity;
  let strategyMdd = 0;
  let maxPaperLossPct = 0;
  const cashFlows: Array<{ date: string; amount: number }> = [];
  const monthlyPoints: Array<{ d: string; invested: number; value: number }> = [];

  for (let i = 0; i < validCurve.length; i++) {
    const pt = validCurve[i];
    if (pt.nav > peakNav) peakNav = pt.nav;
    if (peakNav > 0) {
      const dd = pt.nav / peakNav - 1;
      if (dd < strategyMdd) strategyMdd = dd;
    }

    const ym = pt.d.slice(0, 7);
    let contributedToday = 0;
    if (i === 0 && initAmt > 0) {
      units += initAmt / pt.nav;
      totalInvested += initAmt;
      contributedToday += initAmt;
      lastMonth = ym;
    }
    if (monAmt > 0 && ym !== lastMonth) {
      units += monAmt / pt.nav;
      totalInvested += monAmt;
      contributedToday += monAmt;
      monthsCount += 1;
      lastMonth = ym;
    }
    if (contributedToday > 0) {
      cashFlows.push({ date: pt.d, amount: -contributedToday });
    }

    if (totalInvested > 0) {
      const curVal = units * pt.nav;
      const lossPct = curVal / totalInvested - 1;
      if (lossPct < maxPaperLossPct) maxPaperLossPct = lossPct;
      if (contributedToday > 0 || i === validCurve.length - 1) {
        monthlyPoints.push({ d: pt.d, invested: totalInvested, value: curVal });
      }
    }
  }

  const startPt = validCurve[0];
  const endPt = validCurve[validCurve.length - 1];
  const finalValue = units * endPt.nav;
  if (totalInvested <= 0) return null;

  cashFlows.push({ date: endPt.d, amount: finalValue });
  const totalProfit = finalValue - totalInvested;
  const returnOnCost = totalProfit / totalInvested;
  const xirr = solveXirr(cashFlows);

  return {
    initialLumpSum: initAmt,
    monthlyAmount: monAmt,
    monthsCount,
    startDate: startPt.d,
    endDate: endPt.d,
    totalInvested,
    finalValue,
    totalProfit,
    returnOnCost,
    xirr,
    strategyMdd,
    maxPaperLossPct,
    monthlyPoints,
  };
}
