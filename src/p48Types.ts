import type {
  M3Campaign,
  M3CurvePoint,
  M3HeldEtf,
  M3KlineMap,
  M3MetricsBundle,
  M3StockGuardrail,
  PeriodReturns,
} from './m3Types';

export type {
  M3Campaign,
  M3CurvePoint,
  M3HeldEtf,
  M3KlineMap,
  M3MetricsBundle,
  M3StockGuardrail,
  PeriodReturns,
};

// [date, pct_above_ma20, min_b20_20d, pct_above_ma60, ew_idx, ew_ma120, ew_ret_1d_pct]
export type P48MacroPoint = [
  string,
  number | null,
  number | null,
  number | null,
  number | null,
  number | null,
  number,
];

export interface P48TradeRecord {
  symbol: string;
  name: string;
  entry_leg: 'P48_1' | 'S14_1B' | string;
  pub_date: string;
  signal_date: string;
  entry_date: string;
  exit_date: string;
  entry_px: number;
  exit_px: number;
  hold_days: number;
  net_ret_pct: number;
  net_pnl: number;
  reason: string;
  kline_key: string;
}

export interface P48HeldStock {
  symbol: string;
  name: string;
  entry_leg: 'P48_1' | 'S14_1B' | string;
  entry_date: string;
  entry_px: number;
  current_px: number;
  shares: number;
  hold_days: number;
  unrealized_ret_pct: number;
  pub_date: string;
  entry_ep: number;
  entry_div: number;
  entry_dist_ma20: number;
  entry_vol20: number;
  kline_key: string;
  queued_sell_reason: string | null;
}

export interface P48QueuedBuy {
  symbol: string;
  name: string;
  entry_leg: 'P48_1' | 'S14_1B' | string;
  signal_date: string;
  budget: number;
  close: number;
  ep: number;
  div_yield: number;
  dist_ma20: number;
  vol_20d: number;
}

export interface P48StrategyGroup {
  id: 'small_10k' | 'standard';
  label: string;
  short_label: string;
  default_strategy_id: string;
  default_capital: number;
  max_slots: number;
  strategy_ids: string[];
}

export interface P48StrategyView {
  id: string;
  group: 'small_10k' | 'standard';
  title: string;
  badge: string;
  description: string;
  benchmark_id: string | null;
  target_weights: Record<string, number>;
  release_date: string;
  initial_capital: number;
  max_slots: number;
  min_commission: number;
  catastrophic_stop_pct: number;
  max_hold_days: number;
  is_relay: boolean;
  cash_baseline_id: string;
  leg_trade_counts?: Record<string, number>;
  latest_nav: number;
  latest_daily_return?: number | null;
  period_returns?: PeriodReturns;
  metrics: M3MetricsBundle;
  yearly_ret_pct: Record<string, number>;
  action: {
    code:
      | 'ENTER_P48_FORTRESS'
      | 'ENTER_S14_RELAY'
      | 'EXIT_P48_POSITIONS'
      | 'HOLD_P48_BASKET'
      | 'HOLD_DEFENSIVE';
    label: string;
    detail: string;
    queued_buys: P48QueuedBuy[];
    queued_sells: Array<{ symbol: string; signal_date: string; reason: string }>;
  };
  held_stocks: P48HeldStock[];
  held_etfs: M3HeldEtf[];
  curve: M3CurvePoint[];
  campaigns: M3Campaign[];
  trades: P48TradeRecord[];
}

export interface P48MacroState {
  latest_date: string;
  latest_pct_above_ma20: number;
  latest_min_b20_20d: number;
  latest_pct_above_ma60: number;
  latest_ew_idx: number;
  latest_ew_ma120: number;
  latest_ew_ratio: number;
  latest_ew_ret_1d_pct: number;
  gate_b20_ok: boolean;
  gate_min_b20_ok: boolean;
  gate_b60_ok: boolean;
  gate_ew_trend_ok: boolean;
  p48_gate_open: boolean;
  s14_panic_open: boolean;
  vs_m3_status: string;
  recent_5: P48MacroPoint[];
  history: P48MacroPoint[];
}

export interface P48SnapshotData {
  meta: {
    schema_version: number;
    generated_at: string;
    latest_trade_date: string;
    release_date: string;
    frozen_backtest_end: string;
    active_stock_count: number;
    last_ext_fin_date: string;
    last_div_date: string;
    data_sources?: Record<string, string>;
  };
  macro: P48MacroState;
  selected_strategies: string[];
  strategy_groups: P48StrategyGroup[];
  etf_latest_prices?: Record<string, { code: string; name: string; close: number; trade_date?: string }>;
  cash_baselines: Record<string, M3CurvePoint[]>;
  stock_guardrails?: Record<string, M3StockGuardrail>;
  strategies: Record<string, P48StrategyView>;
  benchmarks: Record<
    string,
    {
      id: string;
      description: string;
      metrics: { cagr_pct: number; mdd_pct: number; sharpe: number };
      curve: M3CurvePoint[];
    }
  >;
}
