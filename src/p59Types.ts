import type {
  M3CurvePoint,
  M3HeldEtf,
  M3KlineMap,
  M3StockGuardrail,
  PeriodReturns,
} from './m3Types';

export type { M3CurvePoint, M3HeldEtf, M3KlineMap, M3StockGuardrail, PeriodReturns };

// [date, sc_b20, sc_b20_min20, sc_ew_idx, sc_ew_ma5, sc_ew_ma10, sc_ew_ma20, sc_ew_ma60, gate_h1_int, gate_h5_int, is_blackout_int, sc_ew_ret_1d_pct]
export type P59MacroPoint = [
  string,
  number | null,
  number | null,
  number | null,
  number | null,
  number | null,
  number | null,
  number | null,
  number,
  number,
  number,
  number,
];

export interface P59TradeRecord {
  symbol: string;
  name: string;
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

export interface P59HeldStock {
  symbol: string;
  name: string;
  entry_date: string;
  entry_px: number;
  current_px: number;
  shares: number;
  hold_days: number;
  unrealized_ret_pct: number;
  pub_date: string;
  entry_ep: number;
  entry_pv_corr: number;
  entry_turn_std: number;
  kline_key: string;
  queued_sell_reason: string | null;
}

export interface P59QueuedBuy {
  symbol: string;
  name: string;
  signal_date: string;
  budget: number;
  close: number;
  ep: number;
  pv_corr: number;
  turn_std: number;
}

export interface P59QueuedSell {
  symbol: string;
  reason: string;
}

export interface P59StrategyGroup {
  id: 'small_10k' | 'small_5k' | 'standard';
  label: string;
  short_label: string;
  default_strategy_id: string;
  default_capital: number;
  max_slots: number;
  strategy_ids: string[];
}

export interface P59MetricsBundle {
  full: {
    cagr_pct: number;
    mdd_pct: number;
    sharpe: number;
    calmar: number;
    slip_2x_cagr_pct: number;
    idle_ratio_pct: number;
  };
  dev: { cagr_pct: number; mdd_pct: number; sharpe: number };
  ref: { cagr_pct: number; mdd_pct: number; sharpe: number };
  trades_full: {
    round_trips: number;
    win_rate_pct: number;
    payoff_ratio: number;
    profit_factor: number;
    mean_ret_pct: number;
  };
  trades_dev: { round_trips: number; win_rate_pct: number; payoff_ratio: number; profit_factor: number };
  trades_ref: { round_trips: number; win_rate_pct: number; payoff_ratio: number; profit_factor: number };
}

export interface P59StrategyView {
  id: string;
  group: 'small_10k' | 'small_5k' | 'standard';
  gate_type: 'h1' | 'h5';
  title: string;
  badge: string;
  description: string;
  benchmark_id: string | null;
  cash_baseline_id: string;
  target_weights: Record<string, number>;
  release_date: string;
  initial_capital: number;
  max_slots: number;
  hold_rank: number;
  min_hold_days: number;
  min_commission: number;
  catastrophic_stop_pct: number;
  gate_open: boolean;
  latest_nav: number;
  latest_daily_return?: number | null;
  period_returns?: PeriodReturns;
  metrics: P59MetricsBundle;
  yearly_ret_pct: Record<string, number>;
  action: {
    code:
      | 'ROTATE_P59_BASKET'
      | 'ENTER_P59_BASKET'
      | 'EXIT_P59_POSITIONS'
      | 'HOLD_P59_BASKET'
      | 'HOLD_DEFENSIVE';
    label: string;
    detail: string;
    queued_buys: P59QueuedBuy[];
    queued_sells: P59QueuedSell[];
  };
  held_stocks: P59HeldStock[];
  held_etfs: M3HeldEtf[];
  curve: M3CurvePoint[];
  trades_total_count: number;
  trades: P59TradeRecord[];
}

export interface P59SnapshotData {
  meta: {
    schema_version: number;
    generated_at: string;
    latest_trade_date: string;
    release_date: string;
    frozen_backtest_end: string;
    active_stock_count: number;
    corr_m3_std: number;
    corr_p48_std: number;
    phase_invariant: boolean;
    data_sources: Record<string, string>;
  };
  macro: {
    latest_date: string;
    latest_sc_b20: number;
    latest_sc_b20_min20: number;
    latest_sc_ew_idx: number;
    latest_sc_ew_ma5: number | null;
    latest_sc_ew_ma10: number | null;
    latest_sc_ew_ma20: number | null;
    latest_sc_ew_ma60: number | null;
    latest_sc_ew_ret_1d_pct: number;
    is_blackout: boolean;
    trend_bull: boolean;
    gate_h1_open: boolean;
    gate_h5_open: boolean;
    h1_b_on: boolean;
    h5_b_on: boolean;
    status_text: string;
    history: P59MacroPoint[];
  };
  selected_strategies: string[];
  strategy_groups: P59StrategyGroup[];
  etf_latest_prices?: Record<string, { close: number; date: string; name?: string }>;
  cash_baselines?: Record<string, M3CurvePoint[]>;
  stock_guardrails?: Record<string, M3StockGuardrail>;
  strategies: Record<string, P59StrategyView>;
  benchmarks: Record<
    string,
    { id: string; description: string; weights: Record<string, number>; initial_capital: number; curve: M3CurvePoint[] }
  >;
}
