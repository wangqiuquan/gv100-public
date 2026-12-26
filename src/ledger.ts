export const LEDGER_STORAGE_KEY = 'gv100_live_ledger_v1';

export type LedgerEntryType = 'DEPOSIT' | 'WITHDRAW' | 'BUY' | 'SELL' | 'DIVIDEND';
export type LedgerAssetType = 'STOCK' | 'ETF';

export interface LedgerSettings {
  benchmarkId: string;
  /** Default 0.0001 (万1免五) */
  stockCommissionRate: number;
  /** Default 0.0001 (暂默认万1免五，核对后可随时修改) */
  etfCommissionRate: number;
  /** Default 0.0005 (卖出印花税万5) */
  stockStampDutyRate: number;
  /** Default 0.00001 (沪市股票过户费万0.1，买卖双向) */
  shTransferFeeRate: number;
  /** Minimum commission for stocks (CNY), default 0 (免五) */
  stockMinCommission?: number;
  /** Minimum commission for ETFs (CNY), default 0 (免五) */
  etfMinCommission?: number;
}

export const DEFAULT_LEDGER_SETTINGS: LedgerSettings = {
  benchmarkId: 'P63_2_10K_CB70_G30',
  stockCommissionRate: 0.0001,
  etfCommissionRate: 0.0001,
  stockStampDutyRate: 0.0005,
  shTransferFeeRate: 0.00001,
  stockMinCommission: 0,
  etfMinCommission: 0,
};

export interface LedgerEntry {
  id: string;
  date: string; // YYYY-MM-DD
  type: LedgerEntryType;
  amount: number; // Cash amount for DEPOSIT/WITHDRAW/DIVIDEND; gross trade value for BUY/SELL
  symbol?: string;
  name?: string;
  assetType?: LedgerAssetType;
  shares?: number;
  price?: number;
  fee?: number;
  note?: string;
  seq: number;
}

export interface LedgerState {
  version: 1;
  entries: LedgerEntry[];
  settings: LedgerSettings;
  priceOverrides: Record<string, number>;
  nextSeq: number;
}

export interface TradeFeeBreakdown {
  commission: number;
  stampDuty: number;
  transferFee: number;
  total: number;
}

export interface LedgerHolding {
  key: string;
  symbol: string;
  code: string;
  name: string;
  assetType: LedgerAssetType;
  shares: number;
  avgCost: number;
  costBasis: number;
  lastPrice: number;
  priceSource: 'override' | 'snapshot' | 'trade';
  marketValue: number;
  unrealizedPnl: number;
  unrealizedPct: number;
  weight: number;
}

export interface LedgerDailyPoint {
  d: string;
  equity: number;
  cash: number;
  holdingsValue: number;
  netDeposited: number;
  units: number;
  nav: number;
  totalPnl: number;
  dayFlow: number;
  preFlowNav?: number;
  postFlowNav?: number;
}

export interface LedgerMetricsResult {
  totalEquity: number;
  cash: number;
  holdingsMarketValue: number;
  netDeposited: number;
  realizedPnl: number;
  unrealizedPnl: number;
  totalPnl: number;
  twrNav: number;
  twrReturn: number;
  xirr: number | null;
  maxDrawdown: number;
  totalFees: number;
  holdings: LedgerHolding[];
  dailySeries: LedgerDailyPoint[];
  firstDepositDate: string | null;
  /** Latest flow audit records for cash deposit/withdraw invariance checks */
  flowAudits: Array<{ id: string; date: string; type: 'DEPOSIT' | 'WITHDRAW'; amount: number; preNav: number; postNav: number }>;
}

export interface BenchmarkAlignPoint {
  d: string;
  realNav: number;
  benchNav: number;
  realReturn: number;
  benchReturn: number;
  diffPct: number;
}

export interface RealVsBenchmarkResult {
  startDate: string;
  endDate: string;
  realReturn: number;
  benchReturn: number;
  trackingDiffPct: number;
  points: BenchmarkAlignPoint[];
}

export function round2(v: number): number {
  return Math.round((v + Number.EPSILON) * 100) / 100;
}

export function extractAssetCode(symbol?: string): string {
  if (!symbol) return '';
  const trimmed = symbol.trim();
  const digits = trimmed.match(/(\d{6})/);
  return digits ? digits[1] : trimmed.toUpperCase();
}

export function inferMarket(symbol?: string): 'SH' | 'SZ' | 'BJ' | 'OTHER' {
  if (!symbol) return 'OTHER';
  const s = symbol.trim().toUpperCase();
  if (s.startsWith('SH.') || s.startsWith('SH') || s.startsWith('USHJ')) return 'SH';
  if (s.startsWith('SZ.') || s.startsWith('SZ') || s.startsWith('USZJ')) return 'SZ';
  if (s.startsWith('BJ.') || s.startsWith('BJ')) return 'BJ';
  const code = extractAssetCode(s);
  if (/^(60|68|50|51|56|58|90)/.test(code)) return 'SH';
  if (/^(00|30|15|16|18|20)/.test(code)) return 'SZ';
  if (/^(43|83|87|92)/.test(code)) return 'BJ';
  return 'OTHER';
}

export function inferAssetType(symbol?: string): LedgerAssetType {
  const code = extractAssetCode(symbol);
  if (/^(50|51|56|58|15|16|18)/.test(code)) return 'ETF';
  return 'STOCK';
}

export function holdingKeyOf(symbol?: string): string {
  const code = extractAssetCode(symbol);
  if (code) return code;
  return (symbol ?? '').trim().toUpperCase();
}

export function createEmptyLedger(settings?: Partial<LedgerSettings>): LedgerState {
  return {
    version: 1,
    entries: [],
    settings: { ...DEFAULT_LEDGER_SETTINGS, ...settings },
    priceOverrides: {},
    nextSeq: 1,
  };
}

export function estimateTradeFee(
  params: {
    type: 'BUY' | 'SELL';
    assetType: LedgerAssetType;
    symbol?: string;
    shares: number;
    price: number;
  },
  settings: LedgerSettings = DEFAULT_LEDGER_SETTINGS,
): TradeFeeBreakdown {
  const shares = Math.max(0, Number(params.shares) || 0);
  const price = Math.max(0, Number(params.price) || 0);
  const gross = shares * price;
  if (gross <= 0) {
    return { commission: 0, stampDuty: 0, transferFee: 0, total: 0 };
  }

  const isEtf = params.assetType === 'ETF';
  const commRate = Math.max(0, isEtf ? settings.etfCommissionRate : settings.stockCommissionRate);
  const minComm = Math.max(0, (isEtf ? settings.etfMinCommission : settings.stockMinCommission) ?? 0);
  const commission = round2(Math.max(minComm, gross * commRate));

  const stampDuty =
    !isEtf && params.type === 'SELL'
      ? round2(gross * Math.max(0, settings.stockStampDutyRate))
      : 0;

  const isShStock = !isEtf && inferMarket(params.symbol) === 'SH';
  const transferFee = isShStock
    ? round2(gross * Math.max(0, settings.shTransferFeeRate))
    : 0;

  return {
    commission,
    stampDuty,
    transferFee,
    total: round2(commission + stampDuty + transferFee),
  };
}

/**
 * Mirrors src/allocation.ts solveXirr (not exported there) so this module stays
 * self-contained for Node 24 `--experimental-strip-types` verification.
 */
export function solveXirr(flows: Array<{ date: string; amount: number }>): number | null {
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
    if (Math.abs(fMid) < 1e-6 || hi - lo < 1e-7) return mid;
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

function buildNormalizedPriceMap(raw?: Record<string, number>): Record<string, number> {
  const out: Record<string, number> = {};
  if (!raw) return out;
  for (const [k, v] of Object.entries(raw)) {
    if (typeof v !== 'number' || !Number.isFinite(v) || v <= 0) continue;
    out[k.trim().toUpperCase()] = v;
    const code = extractAssetCode(k);
    if (code && !(code in out)) out[code] = v;
  }
  return out;
}

interface InternalPosition {
  key: string;
  symbol: string;
  code: string;
  name: string;
  assetType: LedgerAssetType;
  shares: number;
  costBasis: number;
  lastTradePrice: number;
}

export function sortLedgerEntries(entries: LedgerEntry[]): LedgerEntry[] {
  return [...entries].sort((a, b) => {
    if (a.date !== b.date) return a.date < b.date ? -1 : 1;
    if (a.seq !== b.seq) return a.seq - b.seq;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
}

export function computeLedgerMetrics(
  state: LedgerState,
  options?: {
    latestPrices?: Record<string, number>;
    asOfDate?: string;
  },
): LedgerMetricsResult {
  const sorted = sortLedgerEntries(state.entries);
  const overrideMap = buildNormalizedPriceMap(state.priceOverrides);
  const snapshotMap = buildNormalizedPriceMap(options?.latestPrices);

  const positions = new Map<string, InternalPosition>();
  const resolveEvalPrice = (pos: InternalPosition): { price: number; source: 'override' | 'snapshot' | 'trade' } => {
    const symKey = pos.symbol.trim().toUpperCase();
    const ov = overrideMap[symKey] ?? overrideMap[pos.code] ?? overrideMap[pos.key];
    if (ov && ov > 0) return { price: ov, source: 'override' };
    const sp = snapshotMap[symKey] ?? snapshotMap[pos.code] ?? snapshotMap[pos.key];
    if (sp && sp > 0) return { price: sp, source: 'snapshot' };
    return { price: pos.lastTradePrice, source: 'trade' };
  };

  const computeHoldingsValue = (): number => {
    let total = 0;
    for (const pos of positions.values()) {
      if (pos.shares <= 0) continue;
      total += pos.shares * resolveEvalPrice(pos).price;
    }
    return total;
  };

  let cash = 0;
  let units = 0;
  let lastNav = 1.0;
  let netDeposited = 0;
  let realizedPnl = 0;
  let totalFees = 0;
  let firstDepositDate: string | null = null;

  const dailyMap = new Map<string, LedgerDailyPoint>();
  const cashFlows: Array<{ date: string; amount: number }> = [];
  const flowAudits: LedgerMetricsResult['flowAudits'] = [];

  for (const entry of sorted) {
    let dayFlow = 0;
    let preFlowNav: number | undefined;
    let postFlowNav: number | undefined;

    if (entry.type === 'DEPOSIT') {
      const amt = Math.max(0, Number(entry.amount) || 0);
      if (amt > 0) {
        if (!firstDepositDate) firstDepositDate = entry.date;
        if (units <= 1e-9) {
          preFlowNav = lastNav;
          cash += amt;
          units += amt / lastNav;
          netDeposited += amt;
          postFlowNav = (cash + computeHoldingsValue()) / units;
          lastNav = postFlowNav;
        } else {
          const preEquity = cash + computeHoldingsValue();
          const preNav = preEquity / units;
          preFlowNav = preNav;
          const deltaUnits = preNav > 0 ? amt / preNav : amt;
          cash += amt;
          units += deltaUnits;
          netDeposited += amt;
          const postEquity = cash + computeHoldingsValue();
          postFlowNav = units > 0 ? postEquity / units : preNav;
          lastNav = postFlowNav;
        }
        flowAudits.push({
          id: entry.id,
          date: entry.date,
          type: 'DEPOSIT',
          amount: amt,
          preNav: preFlowNav,
          postNav: postFlowNav,
        });
        dayFlow += amt;
        cashFlows.push({ date: entry.date, amount: -amt });
      }
    } else if (entry.type === 'WITHDRAW') {
      const amt = Math.max(0, Number(entry.amount) || 0);
      if (amt > 0) {
        const preEquity = cash + computeHoldingsValue();
        const preNav = units > 1e-9 ? preEquity / units : lastNav;
        preFlowNav = preNav;
        const deltaUnits = preNav > 0 ? amt / preNav : amt;
        cash -= amt;
        units = Math.max(0, units - deltaUnits);
        netDeposited -= amt;
        if (units > 1e-9) {
          const postEquity = cash + computeHoldingsValue();
          postFlowNav = postEquity / units;
          lastNav = postFlowNav;
        } else {
          postFlowNav = preNav;
          lastNav = preNav;
        }
        flowAudits.push({
          id: entry.id,
          date: entry.date,
          type: 'WITHDRAW',
          amount: amt,
          preNav: preFlowNav,
          postNav: postFlowNav,
        });
        dayFlow -= amt;
        cashFlows.push({ date: entry.date, amount: amt });
      }
    } else if (entry.type === 'DIVIDEND') {
      const amt = Math.max(0, Number(entry.amount) || 0);
      if (amt > 0) {
        cash += amt;
        realizedPnl += amt;
        if (units > 1e-9) {
          lastNav = (cash + computeHoldingsValue()) / units;
        }
      }
    } else if (entry.type === 'BUY') {
      const shares = Math.max(0, Number(entry.shares) || 0);
      const price = Math.max(0, Number(entry.price) || 0);
      const gross = shares * price;
      const sym = (entry.symbol ?? '').trim();
      const assetType: LedgerAssetType = entry.assetType ?? inferAssetType(sym);
      const fee =
        typeof entry.fee === 'number' && Number.isFinite(entry.fee) && entry.fee >= 0
          ? entry.fee
          : estimateTradeFee({ type: 'BUY', assetType, symbol: sym, shares, price }, state.settings).total;
      if (shares > 0 && price > 0 && sym) {
        const key = holdingKeyOf(sym);
        const existing = positions.get(key);
        const totalCost = gross + fee;
        if (existing) {
          existing.shares += shares;
          existing.costBasis += totalCost;
          existing.lastTradePrice = price;
          if (entry.name) existing.name = entry.name;
        } else {
          positions.set(key, {
            key,
            symbol: sym,
            code: extractAssetCode(sym),
            name: entry.name?.trim() || sym,
            assetType,
            shares,
            costBasis: totalCost,
            lastTradePrice: price,
          });
        }
        cash -= totalCost;
        totalFees += fee;
        if (units > 1e-9) {
          lastNav = (cash + computeHoldingsValue()) / units;
        }
      }
    } else if (entry.type === 'SELL') {
      const shares = Math.max(0, Number(entry.shares) || 0);
      const price = Math.max(0, Number(entry.price) || 0);
      const gross = shares * price;
      const sym = (entry.symbol ?? '').trim();
      const assetType: LedgerAssetType = entry.assetType ?? inferAssetType(sym);
      const fee =
        typeof entry.fee === 'number' && Number.isFinite(entry.fee) && entry.fee >= 0
          ? entry.fee
          : estimateTradeFee({ type: 'SELL', assetType, symbol: sym, shares, price }, state.settings).total;
      if (shares > 0 && price > 0 && sym) {
        const key = holdingKeyOf(sym);
        const existing = positions.get(key);
        const netProceeds = gross - fee;
        if (existing && existing.shares > 0) {
          const soldShares = Math.min(shares, existing.shares);
          const avgCost = existing.costBasis / existing.shares;
          const soldCost = soldShares * avgCost;
          existing.shares -= soldShares;
          existing.costBasis = Math.max(0, existing.costBasis - soldCost);
          existing.lastTradePrice = price;
          realizedPnl += netProceeds - soldCost;
          if (existing.shares <= 1e-9) {
            existing.shares = 0;
            existing.costBasis = 0;
          }
        } else {
          realizedPnl += netProceeds;
        }
        cash += netProceeds;
        totalFees += fee;
        if (units > 1e-9) {
          lastNav = (cash + computeHoldingsValue()) / units;
        }
      }
    }

    const holdingsValue = computeHoldingsValue();
    const equity = cash + holdingsValue;
    const nav = units > 1e-9 ? equity / units : lastNav;
    if (units > 1e-9) lastNav = nav;

    const prev = dailyMap.get(entry.date);
    dailyMap.set(entry.date, {
      d: entry.date,
      equity: round2(equity),
      cash: round2(cash),
      holdingsValue: round2(holdingsValue),
      netDeposited: round2(netDeposited),
      units,
      nav,
      totalPnl: round2(equity - netDeposited),
      dayFlow: round2((prev?.dayFlow ?? 0) + dayFlow),
      preFlowNav: preFlowNav ?? prev?.preFlowNav,
      postFlowNav: postFlowNav ?? prev?.postFlowNav,
    });
  }

  const holdingsValue = computeHoldingsValue();
  const totalEquity = cash + holdingsValue;
  const twrNav = units > 1e-9 ? totalEquity / units : sorted.length > 0 ? lastNav : 1.0;

  const lastEntryDate = sorted.length > 0 ? sorted[sorted.length - 1].date : null;
  if (firstDepositDate && options?.asOfDate && lastEntryDate && options.asOfDate > lastEntryDate) {
    dailyMap.set(options.asOfDate, {
      d: options.asOfDate,
      equity: round2(totalEquity),
      cash: round2(cash),
      holdingsValue: round2(holdingsValue),
      netDeposited: round2(netDeposited),
      units,
      nav: twrNav,
      totalPnl: round2(totalEquity - netDeposited),
      dayFlow: 0,
    });
  }

  const dailySeries = Array.from(dailyMap.values()).sort((a, b) => (a.d < b.d ? -1 : a.d > b.d ? 1 : 0));

  let peak = -Infinity;
  let maxDrawdown = 0;
  for (const pt of dailySeries) {
    if (pt.nav > peak) peak = pt.nav;
    if (peak > 0) {
      const dd = pt.nav / peak - 1;
      if (dd < maxDrawdown) maxDrawdown = dd;
    }
  }

  const holdings: LedgerHolding[] = [];
  let unrealizedPnl = 0;
  for (const pos of positions.values()) {
    if (pos.shares <= 0) continue;
    const { price, source } = resolveEvalPrice(pos);
    const mv = pos.shares * price;
    const avgCost = pos.shares > 0 ? pos.costBasis / pos.shares : 0;
    const uPnl = mv - pos.costBasis;
    unrealizedPnl += uPnl;
    holdings.push({
      key: pos.key,
      symbol: pos.symbol,
      code: pos.code,
      name: pos.name,
      assetType: pos.assetType,
      shares: pos.shares,
      avgCost,
      costBasis: round2(pos.costBasis),
      lastPrice: price,
      priceSource: source,
      marketValue: round2(mv),
      unrealizedPnl: round2(uPnl),
      unrealizedPct: pos.costBasis > 0 ? uPnl / pos.costBasis : 0,
      weight: totalEquity > 0 ? mv / totalEquity : 0,
    });
  }
  holdings.sort((a, b) => b.marketValue - a.marketValue);

  const endDate = dailySeries.length > 0 ? dailySeries[dailySeries.length - 1].d : options?.asOfDate ?? null;
  let xirr: number | null = null;
  if (cashFlows.length > 0 && endDate && totalEquity >= 0) {
    xirr = solveXirr([...cashFlows, { date: endDate, amount: totalEquity }]);
  }

  const totalPnl = totalEquity - netDeposited;
  return {
    totalEquity: round2(totalEquity),
    cash: round2(cash),
    holdingsMarketValue: round2(holdingsValue),
    netDeposited: round2(netDeposited),
    realizedPnl: round2(realizedPnl),
    unrealizedPnl: round2(unrealizedPnl),
    totalPnl: round2(totalPnl),
    twrNav,
    twrReturn: twrNav - 1,
    xirr,
    maxDrawdown,
    totalFees: round2(totalFees),
    holdings,
    dailySeries,
    firstDepositDate,
    flowAudits,
  };
}

export function computeRealVsBenchmark(
  dailySeries: LedgerDailyPoint[],
  benchmarkCurve: Array<{ d: string; nav: number } | [string, number]>,
): RealVsBenchmarkResult | null {
  if (!dailySeries || dailySeries.length === 0) return null;
  const startDate = dailySeries[0].d;

  const benchNormPoints = benchmarkCurve
    .map((pt) => (Array.isArray(pt) ? { d: pt[0], nav: pt[1] } : { d: pt.d, nav: pt.nav }))
    .filter((pt) => pt.d && typeof pt.nav === 'number' && Number.isFinite(pt.nav) && pt.nav > 0)
    .sort((a, b) => (a.d < b.d ? -1 : a.d > b.d ? 1 : 0));

  if (benchNormPoints.length === 0) return null;

  const lastBenchBeforeOrAt = (date: string): number | null => {
    let val: number | null = null;
    for (const p of benchNormPoints) {
      if (p.d <= date) val = p.nav;
      else break;
    }
    return val;
  };

  const baseBenchNav = lastBenchBeforeOrAt(startDate) ?? benchNormPoints[0].nav;
  const baseRealNav = dailySeries[0].nav;
  if (!(baseBenchNav > 0) || !(baseRealNav > 0)) return null;

  const dateSet = new Set<string>();
  for (const p of dailySeries) dateSet.add(p.d);
  for (const p of benchNormPoints) {
    if (p.d >= startDate) dateSet.add(p.d);
  }
  const allDates = Array.from(dateSet).sort();

  const realByDate = new Map<string, number>();
  for (const p of dailySeries) realByDate.set(p.d, p.nav);

  const points: BenchmarkAlignPoint[] = [];
  let curReal = baseRealNav;
  let curBench = baseBenchNav;
  let benchIdx = 0;
  while (benchIdx < benchNormPoints.length && benchNormPoints[benchIdx].d < startDate) {
    curBench = benchNormPoints[benchIdx].nav;
    benchIdx += 1;
  }

  for (const d of allDates) {
    const r = realByDate.get(d);
    if (r !== undefined && Number.isFinite(r) && r > 0) curReal = r;
    while (benchIdx < benchNormPoints.length && benchNormPoints[benchIdx].d <= d) {
      curBench = benchNormPoints[benchIdx].nav;
      benchIdx += 1;
    }
    const realNav = curReal / baseRealNav;
    const benchNav = curBench / baseBenchNav;
    points.push({
      d,
      realNav,
      benchNav,
      realReturn: realNav - 1,
      benchReturn: benchNav - 1,
      diffPct: realNav - benchNav,
    });
  }

  if (points.length === 0) return null;
  const last = points[points.length - 1];
  return {
    startDate: points[0].d,
    endDate: last.d,
    realReturn: last.realReturn,
    benchReturn: last.benchReturn,
    trackingDiffPct: last.realReturn - last.benchReturn,
    points,
  };
}

function isValidDateStr(d: unknown): d is string {
  return typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d);
}

const VALID_TYPES = new Set<LedgerEntryType>(['DEPOSIT', 'WITHDRAW', 'BUY', 'SELL', 'DIVIDEND']);

function sanitizeNumber(v: unknown, fallback: number, min = 0): number {
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) && n >= min ? n : fallback;
}

export function serializeLedger(state: LedgerState): string {
  return JSON.stringify(
    {
      schema: 'gv100_live_ledger',
      version: 1,
      exportedAt: new Date().toISOString(),
      settings: state.settings,
      priceOverrides: state.priceOverrides,
      entries: sortLedgerEntries(state.entries),
      nextSeq: state.nextSeq,
    },
    null,
    2,
  );
}

export function parseLedgerImport(raw: string): { ok: true; state: LedgerState } | { ok: false; error: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { ok: false, error: 'JSON 格式无法解析，请确认文件内容完整。' };
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { ok: false, error: '账本文件顶层必须是 JSON 对象。' };
  }
  const obj = parsed as Record<string, unknown>;
  if (!Array.isArray(obj.entries)) {
    return { ok: false, error: '缺少 entries 流水数组。' };
  }

  const rawSettings = (obj.settings && typeof obj.settings === 'object' ? obj.settings : {}) as Record<string, unknown>;
  const settings: LedgerSettings = {
    benchmarkId:
      typeof rawSettings.benchmarkId === 'string' && rawSettings.benchmarkId.trim()
        ? rawSettings.benchmarkId.trim()
        : DEFAULT_LEDGER_SETTINGS.benchmarkId,
    stockCommissionRate: sanitizeNumber(rawSettings.stockCommissionRate, DEFAULT_LEDGER_SETTINGS.stockCommissionRate, 0),
    etfCommissionRate: sanitizeNumber(rawSettings.etfCommissionRate, DEFAULT_LEDGER_SETTINGS.etfCommissionRate, 0),
    stockStampDutyRate: sanitizeNumber(rawSettings.stockStampDutyRate, DEFAULT_LEDGER_SETTINGS.stockStampDutyRate, 0),
    shTransferFeeRate: sanitizeNumber(rawSettings.shTransferFeeRate, DEFAULT_LEDGER_SETTINGS.shTransferFeeRate, 0),
    stockMinCommission: sanitizeNumber(rawSettings.stockMinCommission, 0, 0),
    etfMinCommission: sanitizeNumber(rawSettings.etfMinCommission, 0, 0),
  };

  const priceOverrides: Record<string, number> = {};
  if (obj.priceOverrides && typeof obj.priceOverrides === 'object' && !Array.isArray(obj.priceOverrides)) {
    for (const [k, v] of Object.entries(obj.priceOverrides as Record<string, unknown>)) {
      const n = Number(v);
      if (k.trim() && Number.isFinite(n) && n > 0) {
        priceOverrides[k.trim()] = n;
      }
    }
  }

  const entries: LedgerEntry[] = [];
  let maxSeq = 0;
  for (let i = 0; i < obj.entries.length; i++) {
    const item = obj.entries[i];
    if (!item || typeof item !== 'object' || Array.isArray(item)) {
      return { ok: false, error: `第 ${i + 1} 条记录不是有效对象。` };
    }
    const r = item as Record<string, unknown>;
    if (!isValidDateStr(r.date)) {
      return { ok: false, error: `第 ${i + 1} 条记录日期无效（需 YYYY-MM-DD）。` };
    }
    if (typeof r.type !== 'string' || !VALID_TYPES.has(r.type as LedgerEntryType)) {
      return { ok: false, error: `第 ${i + 1} 条记录类型无效：${String(r.type)}。` };
    }
    const type = r.type as LedgerEntryType;
    const seq = Number.isInteger(r.seq) && (r.seq as number) > 0 ? (r.seq as number) : i + 1;
    if (seq > maxSeq) maxSeq = seq;
    const id = typeof r.id === 'string' && r.id.trim() ? r.id.trim() : `imp_${Date.now()}_${i}_${seq}`;
    const note = typeof r.note === 'string' ? r.note : undefined;

    if (type === 'DEPOSIT' || type === 'WITHDRAW' || type === 'DIVIDEND') {
      const amount = Number(r.amount);
      if (!Number.isFinite(amount) || amount <= 0) {
        return { ok: false, error: `第 ${i + 1} 条${type}金额必须大于 0。` };
      }
      entries.push({
        id,
        date: r.date,
        type,
        amount: round2(amount),
        symbol: typeof r.symbol === 'string' && r.symbol.trim() ? r.symbol.trim() : undefined,
        name: typeof r.name === 'string' && r.name.trim() ? r.name.trim() : undefined,
        note,
        seq,
      });
    } else {
      const symbol = typeof r.symbol === 'string' ? r.symbol.trim() : '';
      const shares = Number(r.shares);
      const price = Number(r.price);
      if (!symbol || !Number.isFinite(shares) || shares <= 0 || !Number.isFinite(price) || price <= 0) {
        return { ok: false, error: `第 ${i + 1} 条${type}记录缺少有效代码/股数/成交价。` };
      }
      const assetType: LedgerAssetType =
        r.assetType === 'ETF' || r.assetType === 'STOCK' ? r.assetType : inferAssetType(symbol);
      const fee =
        r.fee !== undefined && r.fee !== null && Number.isFinite(Number(r.fee)) && Number(r.fee) >= 0
          ? round2(Number(r.fee))
          : undefined;
      entries.push({
        id,
        date: r.date,
        type,
        amount: round2(shares * price),
        symbol,
        name: typeof r.name === 'string' && r.name.trim() ? r.name.trim() : symbol,
        assetType,
        shares,
        price,
        fee,
        note,
        seq,
      });
    }
  }

  const rawNextSeq = Number(obj.nextSeq);
  const nextSeq = Number.isInteger(rawNextSeq) && rawNextSeq > maxSeq ? rawNextSeq : maxSeq + 1;
  return {
    ok: true,
    state: {
      version: 1,
      entries: sortLedgerEntries(entries),
      settings,
      priceOverrides,
      nextSeq,
    },
  };
}

export function loadLedger(): LedgerState {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return createEmptyLedger();
    const raw = window.localStorage.getItem(LEDGER_STORAGE_KEY);
    if (!raw) return createEmptyLedger();
    const parsed = parseLedgerImport(raw);
    return parsed.ok ? parsed.state : createEmptyLedger();
  } catch {
    return createEmptyLedger();
  }
}

export function saveLedger(state: LedgerState): boolean {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return false;
    window.localStorage.setItem(LEDGER_STORAGE_KEY, serializeLedger(state));
    return true;
  } catch {
    return false;
  }
}

export function clearLedgerStorage(): void {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.removeItem(LEDGER_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors in private mode
  }
}
