import type { ReactNode } from 'react';
import type { M3StockGuardrail, PeriodReturns } from '../m3Types';
import { resolvePeriodReturns, type CurveRangeKey } from '../curveUtils';
import { fmtPct as fmtRatioPct, retTone } from '../format';

export type StrategyAccent = 'p63' | 'p61' | 'p59' | 'p48' | 'm3';

export type BoardRangeKey = Extract<CurveRangeKey, '1m' | '3m' | '1y' | '3y' | 'all'>;

export const BOARD_RANGE_OPTIONS: Array<{ id: BoardRangeKey; label: string }> = [
  { id: '1m', label: '近1月' },
  { id: '3m', label: '近3月' },
  { id: '1y', label: '近1年' },
  { id: '3y', label: '近3年' },
  { id: 'all', label: '成立以来' },
];

export const ETF_LABELS: Record<string, string> = {
  USHJ511010: '国债ETF(511010)',
  USHJ511220: '城投债ETF(511220)',
  USHJ518880: '黄金ETF(518880)',
  USHJ513100: '纳指ETF(513100)',
};

export const AUCTION_FLAG_ZH: Record<string, string> = {
  limit_up_blocked: '一字涨停风险',
  limit_down_risk: '跌停风险',
  large_gap_up: '大幅高开',
  large_gap_down: '大幅低开',
  zero_auction_vol: '竞价无量',
};

export function fmtSignedPct(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%`;
}

export function fmtUnitPct(v: number | null | undefined, digits = 1): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

export function buildSegmentedPath<T>(
  items: T[],
  getValue: (item: T) => number | null | undefined,
  xAt: (idx: number) => number,
  yAt: (val: number) => number,
): string {
  let started = false;
  const parts: string[] = [];
  for (let i = 0; i < items.length; i++) {
    const v = getValue(items[i]);
    if (typeof v !== 'number' || !Number.isFinite(v)) {
      started = false;
      continue;
    }
    parts.push(`${started ? 'L' : 'M'}${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}`);
    started = true;
  }
  return parts.join(' ');
}

/** Normalize catastrophic stop values whether stored as percentage (18.0) or ratio (0.18). */
export function normalizeStopPct(v: number | undefined | null, fallback = 18): number {
  if (typeof v !== 'number' || !Number.isFinite(v) || v <= 0) return fallback;
  return v > 1 ? Math.round(v) : Math.round(v * 100);
}

/** Compute dynamic positive-year summary (e.g., "9/9 年全正" or "8/9 年正"). */
export function countPositiveYears(yearlyRetPct: Record<string, number> | undefined): {
  pos: number;
  total: number;
  label: string;
} {
  const vals = Object.values(yearlyRetPct || {}).filter((v) => typeof v === 'number' && Number.isFinite(v));
  const total = vals.length;
  const pos = vals.filter((v) => v > 0).length;
  if (total === 0) return { pos: 0, total: 0, label: '—' };
  return { pos, total, label: pos === total ? `${pos}/${total} 年全正` : `${pos}/${total} 年正` };
}

export function resolveBoardPeriodReturns(
  periodReturns: PeriodReturns | undefined,
  curve: Array<[string, number]> | undefined,
  latestDailyReturn: number | null | undefined,
) {
  const mapped = (curve || []).map(([d, nav]) => ({ d, nav }));
  const resolved = resolvePeriodReturns(periodReturns, mapped);
  return {
    ...resolved,
    d1:
      resolved.d1 !== null
        ? resolved.d1
        : typeof latestDailyReturn === 'number' && Number.isFinite(latestDailyReturn)
          ? latestDailyReturn
          : null,
  };
}

export interface LedgerCellItem {
  label: string;
  value: string;
  toneClass?: string;
  sub?: string;
}

export interface BoardHeroProps {
  stateTone?: 'entry' | 'exit' | 'default';
  kickerPill: string;
  kickerNote?: string;
  kickerMeta?: string;
  eyebrow: string;
  actionLabel: string;
  dailyReturn: number | null;
  actionDetail: string;
  actionBoxTone?: 'buy' | 'sell' | 'hold';
  actionBoxTitle: string;
  actionBoxBody: ReactNode;
  ledgerCells: LedgerCellItem[];
  periodReturns: {
    m1: number | null;
    m3: number | null;
    y1: number | null;
    all: number | null;
  };
  latestNav?: number;
}

export function BoardHero({
  stateTone = 'default',
  kickerPill,
  kickerNote,
  kickerMeta,
  eyebrow,
  actionLabel,
  dailyReturn,
  actionDetail,
  actionBoxTone = 'hold',
  actionBoxTitle,
  actionBoxBody,
  ledgerCells,
  periodReturns,
  latestNav,
}: BoardHeroProps) {
  const stateCls = stateTone === 'entry' ? ' is-entry' : stateTone === 'exit' ? ' is-exit' : '';
  const boxCls = actionBoxTone === 'buy' ? ' is-buy' : actionBoxTone === 'sell' ? ' is-sell' : ' is-hold';

  return (
    <section className={`board-hero${stateCls}`}>
      <div className="board-hero-main">
        <div className="board-kicker">
          <span className="board-kicker-pill">{kickerPill}</span>
          {kickerNote && <span className="board-kicker-note">{kickerNote}</span>}
          {kickerMeta && <span className="board-kicker-meta">{kickerMeta}</span>}
        </div>

        <div className="eyebrow">{eyebrow}</div>

        <div className="board-hero-title-row">
          <h2>{actionLabel}</h2>
          <span className={`board-d1-badge tabular ${retTone(dailyReturn)}`}>
            今日涨跌 {fmtRatioPct(dailyReturn, 2, true)}
          </span>
        </div>

        <p className="board-hero-desc">{actionDetail}</p>

        <div className={`board-action-box${boxCls}`}>
          <div className="board-action-box-title">{actionBoxTitle}</div>
          <div className="board-action-box-body tabular">{actionBoxBody}</div>
        </div>
      </div>

      <div className="board-hero-ledger">
        <div className="board-ledger-grid tabular">
          {ledgerCells.map((cell) => (
            <div key={cell.label} className="board-ledger-cell">
              <small>{cell.label}</small>
              <strong className={cell.toneClass}>{cell.value}</strong>
              {cell.sub && <span>{cell.sub}</span>}
            </div>
          ))}
        </div>

        <div className="board-hero-period-row tabular">
          <span>
            近1月 <strong className={retTone(periodReturns.m1)}>{fmtRatioPct(periodReturns.m1, 2, true)}</strong>
          </span>
          <span>
            近3月 <strong className={retTone(periodReturns.m3)}>{fmtRatioPct(periodReturns.m3, 2, true)}</strong>
          </span>
          <span>
            近1年 <strong className={retTone(periodReturns.y1)}>{fmtRatioPct(periodReturns.y1, 2, true)}</strong>
          </span>
          <span>
            成立以来 <strong className={retTone(periodReturns.all)}>{fmtRatioPct(periodReturns.all, 1, true)}</strong>
          </span>
          {typeof latestNav === 'number' && Number.isFinite(latestNav) && (
            <span>
              净值 <strong>{latestNav.toFixed(4)}</strong>
            </span>
          )}
        </div>
      </div>
    </section>
  );
}

export interface GateTelemetryItem {
  label: string;
  value: string;
  rule: string;
  status: 'ok' | 'warn' | 'idle';
  statusText: string;
}

export function GateTelemetryStrip({ items }: { items: GateTelemetryItem[] }) {
  return (
    <div className="gate-telemetry-grid tabular" role="list" aria-label="策略门控与市场状态">
      {items.map((g) => (
        <div key={g.label} className={`gate-telemetry-card is-${g.status}`} role="listitem">
          <div className="gate-telemetry-head">
            <span>{g.label}</span>
            <span className={`gate-status-pill is-${g.status}`}>{g.statusText}</span>
          </div>
          <div className="gate-telemetry-val">{g.value}</div>
          <div className="gate-telemetry-rule">{g.rule}</div>
        </div>
      ))}
    </div>
  );
}

export interface SectionCardProps {
  title: string;
  desc?: ReactNode;
  controls?: ReactNode;
  withRule?: boolean;
  className?: string;
  children: ReactNode;
}

export function SectionCard({
  title,
  desc,
  controls,
  withRule = false,
  className = '',
  children,
}: SectionCardProps) {
  return (
    <section className={`section-card${className ? ` ${className}` : ''}`}>
      <div className={`section-head${withRule ? ' with-rule' : ''}`}>
        <div>
          <h3>{title}</h3>
          {desc && <p>{desc}</p>}
        </div>
        {controls}
      </div>
      {children}
    </section>
  );
}

export interface TierGroupOption {
  id: string;
  label: string;
}

export function TierSelector({
  groups,
  activeGroupId,
  onSelectGroup,
  hint,
  ariaLabel = '资金档位切换',
}: {
  groups: TierGroupOption[];
  activeGroupId: string;
  onSelectGroup: (id: string) => void;
  hint?: ReactNode;
  ariaLabel?: string;
}) {
  return (
    <div className="tier-toolbar">
      <div className="tier-segment" role="group" aria-label={ariaLabel}>
        {groups.map((g) => (
          <button
            key={g.id}
            type="button"
            className={activeGroupId === g.id ? 'active' : ''}
            onClick={() => onSelectGroup(g.id)}
          >
            {g.label}
          </button>
        ))}
      </div>
      {hint && <span className="card-desc tabular">{hint}</span>}
    </div>
  );
}

export function RangeSelector({
  rangeKey,
  onChange,
  ariaLabel = '收益曲线时间区间',
}: {
  rangeKey: BoardRangeKey;
  onChange: (key: BoardRangeKey) => void;
  ariaLabel?: string;
}) {
  return (
    <div className="tier-segment" role="group" aria-label={ariaLabel}>
      {BOARD_RANGE_OPTIONS.map((opt) => (
        <button
          key={opt.id}
          type="button"
          className={rangeKey === opt.id ? 'active' : ''}
          onClick={() => onChange(opt.id)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

export interface VariantCardProps {
  active: boolean;
  onClick: () => void;
  title: string;
  badge: string;
  dailyReturn: number | null;
  cagrPct: number;
  mddPct: number;
  pf: number;
  sharpeOrNavLabel: string;
  sharpeOrNavValue: string;
  periods: { m1: number | null; m3: number | null; y1: number | null };
  foot: ReactNode;
}

export function VariantCard({
  active,
  onClick,
  title,
  badge,
  dailyReturn,
  cagrPct,
  mddPct,
  pf,
  sharpeOrNavLabel,
  sharpeOrNavValue,
  periods,
  foot,
}: VariantCardProps) {
  return (
    <button
      type="button"
      className={`variant-card${active ? ' active' : ''}`}
      onClick={onClick}
    >
      <div className="variant-card-head">
        <div>
          <strong>{title}</strong>
          <span className="variant-badge">{badge}</span>
        </div>
        <span className={`variant-d1 tabular ${retTone(dailyReturn)}`}>
          日 {fmtRatioPct(dailyReturn, 2, true)}
        </span>
      </div>

      <div className="variant-card-kpis tabular">
        <div>
          <small>冻结年化</small>
          <strong className={cagrPct >= 0 ? 'up' : 'down'}>{fmtSignedPct(cagrPct)}</strong>
        </div>
        <div>
          <small>冻结回撤</small>
          <strong className="down">{fmtSignedPct(mddPct)}</strong>
        </div>
        <div>
          <small>盈亏比 PF</small>
          <strong>{Number.isFinite(pf) ? pf.toFixed(2) : '—'}</strong>
        </div>
        <div>
          <small>{sharpeOrNavLabel}</small>
          <strong>{sharpeOrNavValue}</strong>
        </div>
      </div>

      <div className="variant-card-periods tabular">
        <span>
          1月 <strong className={retTone(periods.m1)}>{fmtRatioPct(periods.m1, 1, true)}</strong>
        </span>
        <span>
          3月 <strong className={retTone(periods.m3)}>{fmtRatioPct(periods.m3, 1, true)}</strong>
        </span>
        <span>
          1年 <strong className={retTone(periods.y1)}>{fmtRatioPct(periods.y1, 1, true)}</strong>
        </span>
      </div>

      <div className="variant-card-foot tabular">{foot}</div>
    </button>
  );
}

export function YearlyStrip({ yearlyRetPct }: { yearlyRetPct: Record<string, number> }) {
  const years = Object.keys(yearlyRetPct || {}).sort();
  return (
    <div className="yearly-strip tabular">
      {years.map((yr) => {
        const v = yearlyRetPct[yr];
        const cls = v > 0 ? 'is-pos' : v < 0 ? 'is-neg' : 'is-flat';
        return (
          <div key={yr} className={`yearly-pill ${cls}`}>
            <small>{yr}</small>
            <strong>{fmtSignedPct(v, 1)}</strong>
          </div>
        );
      })}
    </div>
  );
}

export function SegmentAndYearsCard({
  devLabel = 'Dev 2018–2022',
  devCagrPct,
  devMddPct,
  devExtra,
  refLabel = 'Ref 2023–2026（历史参考期）',
  refCagrPct,
  refMddPct,
  refExtra,
  yearlyRetPct,
  desc = 'Dev 开发期 ｜ Ref 历史参考期（非未见样本外）｜ 逐年收益已更新至最新交易日',
}: {
  devLabel?: string;
  devCagrPct: number;
  devMddPct: number;
  devExtra: string;
  refLabel?: string;
  refCagrPct: number;
  refMddPct: number;
  refExtra: string;
  yearlyRetPct: Record<string, number>;
  desc?: string;
}) {
  return (
    <SectionCard title="分段指标与逐年收益" desc={desc} withRule>
      <div className="board-ledger-grid tabular">
        <div className="board-ledger-cell">
          <small>{devLabel}</small>
          <strong className={devCagrPct >= 0 ? 'up' : 'down'}>{fmtSignedPct(devCagrPct)}</strong>
          <span>
            MDD {fmtSignedPct(devMddPct)} · {devExtra}
          </span>
        </div>
        <div className="board-ledger-cell">
          <small>{refLabel}</small>
          <strong className={refCagrPct >= 0 ? 'up' : 'down'}>{fmtSignedPct(refCagrPct)}</strong>
          <span>
            MDD {fmtSignedPct(refMddPct)} · {refExtra}
          </span>
        </div>
      </div>
      <div style={{ marginTop: 12 }}>
        <YearlyStrip yearlyRetPct={yearlyRetPct} />
      </div>
    </SectionCard>
  );
}

export interface OrderTicketItem {
  id: string;
  title: string;
  code?: string;
  legLabel?: string;
  legTone?: 'buy' | 'panic' | 'hold' | 'defensive' | 'trend';
  ticketTone?: 'buy' | 'sell' | 'defensive';
  main: string;
  meta?: string;
  guardrail?: M3StockGuardrail;
  copyLine: string;
}

export function GuardrailBadges({
  guardrail,
  compact = false,
}: {
  guardrail?: M3StockGuardrail;
  compact?: boolean;
}) {
  if (!guardrail) return null;
  const hasAuction =
    guardrail.auction?.auction_pct !== null && guardrail.auction?.auction_pct !== undefined;
  const riskNotice = guardrail.notices?.find(
    (n) => n.risk_keywords && n.risk_keywords.length > 0,
  );
  if (!hasAuction && !guardrail.has_risk && !riskNotice) return null;

  return (
    <span className="board-legend-row" style={{ gap: 6, marginTop: compact ? 2 : 6 }}>
      {hasAuction && (
        <span
          className={`leg-tag ${guardrail.risk_flags.length > 0 ? 'is-panic' : 'is-defensive'}`}
        >
          竞价 {guardrail.auction!.auction_pct! >= 0 ? '+' : ''}
          {guardrail.auction!.auction_pct!.toFixed(2)}%
          {guardrail.risk_flags.length > 0
            ? ` · ${AUCTION_FLAG_ZH[guardrail.risk_flags[0]] || guardrail.risk_flags[0]}`
            : ''}
        </span>
      )}
      {!hasAuction && guardrail.risk_flags.length > 0 && (
        <span className="leg-tag is-panic">
          {AUCTION_FLAG_ZH[guardrail.risk_flags[0]] || guardrail.risk_flags[0]}
        </span>
      )}
      {riskNotice && (
        <a
          href={riskNotice.url || undefined}
          target="_blank"
          rel="noreferrer"
          onClick={(e) => e.stopPropagation()}
          className="leg-tag is-trend"
          title={riskNotice.title}
        >
          公告:{riskNotice.risk_keywords[0]}
        </a>
      )}
    </span>
  );
}

export function OrderTicketsCard({
  title = '资金下单参考（整手 100 股）',
  desc = '输入实际可用资金，生成当前信号对应的整手买卖清单与参考金额',
  inputId,
  capitalInput,
  step = 1000,
  onCapitalChange,
  tickets,
  copied,
  onCopy,
}: {
  title?: string;
  desc?: string;
  inputId: string;
  capitalInput: string;
  step?: number;
  onCapitalChange: (val: string) => void;
  tickets: OrderTicketItem[];
  copied: boolean;
  onCopy: () => void;
}) {
  return (
    <SectionCard
      title={title}
      desc={desc}
      withRule
      controls={
        <div className="board-cap-controls">
          <label htmlFor={inputId}>总资金（元）</label>
          <input
            id={inputId}
            type="number"
            min={1000}
            step={step}
            value={capitalInput}
            onChange={(e) => onCapitalChange(e.target.value)}
            className="planner-input tabular"
          />
          <button type="button" className="btn-secondary" onClick={onCopy}>
            {copied ? '已复制 ✓' : '复制清单'}
          </button>
        </div>
      }
    >
      <div className="order-ticket-grid tabular">
        {tickets.map((t) => (
          <div
            key={t.id}
            className={`order-ticket-card${t.ticketTone ? ` is-${t.ticketTone}` : ''}`}
          >
            <div className="order-ticket-head">
              <div>
                <strong>{t.title}</strong>
                {t.code && <span className="code-chip" style={{ marginLeft: 6 }}>{t.code}</span>}
              </div>
              {t.legLabel && (
                <span className={`order-ticket-leg leg-tag is-${t.legTone || 'hold'}`}>
                  {t.legLabel}
                </span>
              )}
            </div>
            <div className="order-ticket-main">{t.main}</div>
            {t.meta && <div className="order-ticket-meta">{t.meta}</div>}
            <GuardrailBadges guardrail={t.guardrail} />
          </div>
        ))}
      </div>
    </SectionCard>
  );
}

export function buildDefensiveEtfTickets({
  capital,
  targetWeights,
  etfLatestPrices,
}: {
  capital: number;
  targetWeights: Record<string, number>;
  etfLatestPrices?: Record<string, { close: number }>;
}): OrderTicketItem[] {
  const entries = Object.entries(targetWeights || {});
  if (entries.length === 0) {
    const text = `空仓现金保留 ¥${Math.round(capital).toLocaleString()}（无防守 ETF 底仓）`;
    return [
      {
        id: 'cash-only',
        title: '空仓现金保留',
        legLabel: '现金防守',
        legTone: 'defensive',
        ticketTone: 'defensive',
        main: `¥${Math.round(capital).toLocaleString()}`,
        meta: '无防守 ETF 底仓，等待下一信号触发',
        copyLine: text,
      },
    ];
  }

  const spotMap = etfLatestPrices || {};
  let allocated = 0;
  const items: OrderTicketItem[] = entries.map(([sym, w]) => {
    const tgt = capital * w;
    const rawPx = spotMap[sym]?.close;
    const label = ETF_LABELS[sym] || sym;
    const code = sym.startsWith('USHJ') ? sym.slice(4) : sym;
    if (rawPx && rawPx > 0) {
      const lots = Math.floor(tgt / (rawPx * 100));
      const shares = lots * 100;
      const est = shares * rawPx;
      allocated += est;
      if (lots > 0) {
        return {
          id: sym,
          title: label.replace(/\(\d+\)$/, ''),
          code,
          legLabel: `目标 ${(w * 100).toFixed(0)}%`,
          legTone: 'defensive',
          ticketTone: 'defensive',
          main: `买入 ${lots} 手（${shares} 股）`,
          meta: `参考价 ¥${rawPx.toFixed(3)} · 预计 ¥${Math.round(est).toLocaleString()}`,
          copyLine: `${label} 买入 ${lots} 手 (${shares}股) @≈¥${rawPx.toFixed(3)} · 约 ¥${Math.round(est).toLocaleString()} (${(w * 100).toFixed(0)}%)`,
        };
      }
      return {
        id: sym,
        title: label.replace(/\(\d+\)$/, ''),
        code,
        legLabel: `目标 ${(w * 100).toFixed(0)}%`,
        legTone: 'panic',
        ticketTone: 'defensive',
        main: '资金不足 1 手',
        meta: `1手约 ¥${Math.round(rawPx * 100).toLocaleString()} · 目标 ¥${Math.round(tgt).toLocaleString()}`,
        copyLine: `${label} 目标 ${(w * 100).toFixed(0)}% · ⚠ 1手约 ¥${Math.round(rawPx * 100).toLocaleString()}，资金不足1手`,
      };
    }
    return {
      id: sym,
      title: label.replace(/\(\d+\)$/, ''),
      code,
      legLabel: `目标 ${(w * 100).toFixed(0)}%`,
      legTone: 'defensive',
      ticketTone: 'defensive',
      main: `约 ¥${Math.round(tgt).toLocaleString()}`,
      meta: '暂无最新ETF参考价，请以盘中报价整手换算',
      copyLine: `${label} 目标仓位 ${(w * 100).toFixed(0)}% (约 ¥${Math.round(tgt).toLocaleString()})`,
    };
  });

  if (allocated > 0) {
    const remain = Math.max(0, capital - allocated);
    items.push({
      id: 'cash-residual',
      title: '零钱现金结余',
      legLabel: '合计核对',
      legTone: 'hold',
      ticketTone: 'defensive',
      main: `剩余 ≈ ¥${Math.round(remain).toLocaleString()}`,
      meta: `已配 ETF ≈ ¥${Math.round(allocated).toLocaleString()} / 总资金 ¥${Math.round(capital).toLocaleString()}`,
      copyLine: `合计已配 ≈¥${Math.round(allocated).toLocaleString()} · 剩余零钱 ≈¥${Math.round(remain).toLocaleString()}`,
    });
  }

  return items;
}

export function copyOrderTickets(
  title: string,
  latestDate: string,
  actionLabel: string,
  capital: number,
  tickets: OrderTicketItem[],
  onDone: () => void,
) {
  const header = `【${title} · ${latestDate}】${actionLabel}\n总资金 ¥${Math.round(capital).toLocaleString()}\n`;
  const text = header + tickets.map((t) => t.copyLine).join('\n');
  if (navigator.clipboard?.writeText) {
    navigator.clipboard
      .writeText(text)
      .then(onDone)
      .catch(() => {
        window.prompt('复制以下下单清单：', text);
      });
  } else {
    window.prompt('复制以下下单清单：', text);
  }
}

export function buildActionSummaryText(
  queuedSellsCount: number,
  queuedBuysCount: number,
  heldStocksCount: number,
  targetWeights: Record<string, number>,
): { title: string; body: string; tone: 'buy' | 'sell' | 'hold' } {
  if (queuedBuysCount > 0 && queuedSellsCount > 0) {
    return {
      title: '明日执行指令 · 轮动换仓',
      body: `次日开盘卖出 ${queuedSellsCount} 只，同时按单槽目标整手买入 ${queuedBuysCount} 只候选标的。`,
      tone: 'buy',
    };
  }
  if (queuedBuysCount > 0) {
    return {
      title: '明日执行指令 · 分槽建仓',
      body: `次日开盘按等额单槽整手买入 ${queuedBuysCount} 只标的，请结合下方订单票核对 1 手预算与竞价风险。`,
      tone: 'buy',
    };
  }
  if (queuedSellsCount > 0) {
    return {
      title: '明日执行指令 · 卖出退出',
      body: `次日开盘卖出 ${queuedSellsCount} 只触发退出规则的持仓，释放资金回归防守配置或现金。`,
      tone: 'sell',
    };
  }
  if (heldStocksCount > 0) {
    return {
      title: '今日执行指令 · 继续持有',
      body: `当前持有 ${heldStocksCount} 只股票且无明日买卖信号，维持现有仓位并跟踪收盘止损/门控变化。`,
      tone: 'hold',
    };
  }
  const entries = Object.entries(targetWeights || {});
  if (entries.length === 0) {
    return {
      title: '今日执行指令 · 空仓现金防守',
      body: '当前无个股信号与防守 ETF 底仓，保持现金等待门控重新开启或冰点触发。',
      tone: 'hold',
    };
  }
  const desc = entries
    .map(([sym, w]) => `${(ETF_LABELS[sym] || sym).replace(/\(\d+\)$/, '')} ${(w * 100).toFixed(0)}%`)
    .join(' / ');
  return {
    title: '今日执行指令 · 防守底仓持有',
    body: `无个股开仓信号，维持空窗期防守配置：${desc}。`,
    tone: 'hold',
  };
}
