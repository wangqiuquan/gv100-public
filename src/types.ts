export type BasisKey = 'etf_basis' | 'index_basis';
export type GvWindowKey = 'full' | 'post_revision' | 'etf_live';
export type StrategyKey = 'R3_REGRESS_MOM' | 'A3_FAST_EXIT' | 'F5_DYN_DEFENSE' | 'F3_CN_BG' | 'B_5050_M' | 'B_5050_Q' | 'B_GRW' | 'B_VAL';

export interface PeriodReturns {
  d1: number | null;
  m1: number | null;
  m3: number | null;
  y1: number | null;
  all: number | null;
}

export interface Score25d {
  annualized_slope: number;
  r_squared: number;
  score: number;
}

export interface LiveSignal {
  current_side: 'G' | 'V';
  current_code: string;
  current_label: string;
  both_negative_defense: boolean;
  signal_changed_today?: boolean;
  last_switch_date: string;
  next_check_date: string;
  latest_daily_return_growth: number;
  latest_daily_return_value: number;
  growth_25d: Score25d;
  value_25d: Score25d;
  score_gap: number;
}

export interface A3LiveSignal {
  current_side: 'G' | 'V';
  current_code: string;
  current_label: string;
  signal_changed_today?: boolean;
  last_switch_date: string;
  fast_exit_active?: boolean;
}

export interface GvDefenseLiveSignal {
  id: string;
  current_weights: WeightItem[];
  previous_weights: WeightItem[];
  equity_weight: number;
  equity_side: 'G' | 'V';
  vol20_held: number | null;
  brake_tier: 0 | 1 | 2;
  bear_cap_active: boolean;
  signal_changed_today: boolean;
  last_switch_date: string;
  state_summary: string;
  small_cap_bond_note?: string | null;
}

export interface DriftState {
  last_rebal_date: string;
  drifted_growth_weight: number;
  drifted_value_weight: number;
  drift_pct: number;
  growth_since_rebal: number;
  value_since_rebal: number;
  next_rebal_date: string;
}

export interface StrategyMetrics {
  start_date: string;
  end_date: string;
  total_return: number;
  cagr: number;
  mdd: number;
  sharpe: number;
  ann_vol: number;
  calmar: number;
  yearly_returns: Record<string, number>;
}

export interface GvCurvePoint {
  d: string;
  R3: number;
  A3?: number;
  F5?: number;
  F3?: number;
  M50: number;
  Q50: number;
  GRW: number;
  VAL: number;
}

export interface GvWindowPack {
  start_date: string;
  end_date: string;
  curve: GvCurvePoint[];
  metrics: {
    R3_REGRESS_MOM: StrategyMetrics;
    A3_FAST_EXIT?: StrategyMetrics;
    F5_DYN_DEFENSE?: StrategyMetrics;
    F3_CN_BG?: StrategyMetrics;
    B_5050_M: StrategyMetrics;
    B_5050_Q: StrategyMetrics;
    B_GRW: StrategyMetrics;
    B_VAL: StrategyMetrics;
  };
}

export interface R3SwitchEvent {
  date: string;
  signal_date: string;
  direction: string;
  target: string;
  target_code: string;
  holding_days: number;
  segment_return: number;
  prior_nav: number;
  nav: number;
}

export interface RebalEvent {
  date: string;
  signal_date: string;
  pre_g: number;
  target_g: number;
  target_v: number;
  turnover: number;
  nav: number;
}

export interface GvBasisPack {
  basis_id: BasisKey;
  growth_code: string;
  value_code: string;
  growth_label: string;
  value_label: string;
  latest_date: string;
  start_date: string;
  release_date?: string;
  days: number;
  strategy_returns?: Partial<Record<StrategyKey, PeriodReturns>>;
  live_signal: LiveSignal;
  a3_live_signal?: A3LiveSignal;
  f5_live_signal?: GvDefenseLiveSignal;
  f3_live_signal?: GvDefenseLiveSignal;
  rebalance_assistant: {
    monthly_5050: DriftState;
    quarterly_5050: DriftState;
  };
  windows: Partial<Record<GvWindowKey, GvWindowPack>>;
  switch_history: {
    R3_REGRESS_MOM: R3SwitchEvent[];
    A3_FAST_EXIT?: R3SwitchEvent[];
    F5_DYN_DEFENSE?: R3SwitchEvent[];
    F3_CN_BG?: R3SwitchEvent[];
    B_5050_M: RebalEvent[];
    B_5050_Q: RebalEvent[];
  };
}

export interface TrackingInfo {
  code: string;
  start_date: string;
  end_date: string;
  etf_cum: number;
  tr_cum: number;
  px_cum: number;
  cum_gap_vs_tr: number;
  ann_tracking_error: number;
  daily_corr: number;
}

export interface WeightItem {
  symbol: string;
  code: string;
  name: string;
  weight: number;
}

export interface FocusSwitch {
  date: string;
  signal_date: string;
  from: WeightItem[];
  to: WeightItem[];
  turnover: number;
}

export interface FocusStrategy {
  id: string;
  priority: number;
  tag: string;
  title: string;
  summary: string;
  market_type: 'CN' | 'US+CN';
  latest_date: string;
  release_date?: string;
  latest_daily_return: number;
  period_returns?: PeriodReturns;
  changed_today: boolean;
  last_switch_date: string;
  current_weights: WeightItem[];
  previous_weights: WeightItem[];
  metrics_full: StrategyMetrics;
  metrics_1y: StrategyMetrics;
  recent_switches: FocusSwitch[];
  switch_total?: number;
  curve: Array<{ d: string; nav: number }>;
}

export interface SpotPriceItem {
  symbol: string;
  code: string;
  name: string;
  date: string;
  close: number;
  currency: 'CNY' | 'USD';
  lot_size: number;
  market: 'CN' | 'US';
  adjusted_fallback?: boolean;
}

export interface FxSpot {
  date: string;
  rate: number;
}

export interface QdiiMonitorItem {
  symbol: string;
  code: string;
  name: string;
  trade_date: string;
  close: number;
  nav_date: string;
  unit_nav: number;
  premium_pct: number;
  status: 'normal' | 'warn' | 'high';
}

export interface QdiiQuotaSummary {
  name: string;
  total: number | null;
  buy: number | null;
  unlimited: number | null;
  total_limit: number | null;
}

export interface QdiiMonitor {
  as_of: string;
  source: string;
  items: QdiiMonitorItem[];
  quota_summary: QdiiQuotaSummary[];
}

export interface SnapshotData {
  meta: {
    generated_at: string;
    latest_trade_date: string;
    index_latest_date: string;
    sources: string[];
    signal_rule_version: string;
    default_basis: BasisKey;
    qdii_deprem_days: number;
    us_fetch_errors: Record<string, string>;
    focus_count: number;
  };
  signal_alignment: {
    etf_side: 'G' | 'V';
    index_side: 'G' | 'V';
    aligned: boolean;
  };
  etf_spot_prices: Record<'159259' | '159263', { date: string; close: number; name: string }>;
  spot_prices?: Record<string, SpotPriceItem>;
  fx_usdcny?: FxSpot | null;
  qdii_monitor?: QdiiMonitor | null;
  gv100: {
    etf_basis: GvBasisPack;
    index_basis: GvBasisPack;
  };
  market_regime: {
    gv_ratio: number;
    gv_ratio_min: number;
    gv_ratio_max: number;
    gv_ratio_percentile: number;
    rolling_252d_corr: number;
    daily_corr_14y: number;
    daily_corr_post_rev: number;
    etf_tracking: Record<'159259' | '159263', TrackingInfo>;
  };
  focus_strategies: FocusStrategy[];
}
