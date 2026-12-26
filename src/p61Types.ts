import type {
  M3CurvePoint,
  M3HeldEtf,
  M3KlineMap,
  M3StockGuardrail,
  PeriodReturns,
} from './m3Types';

export type { M3CurvePoint, M3HeldEtf, M3KlineMap, M3StockGuardrail, PeriodReturns };

// [date, sc_b20, mkt_b20, sc_ew_idx, sc_ew_ma20, sc_ew_ma60, gate_state_a, is_blackout, panic_on, sc_ew_ret_1d_pct]
export type P61MacroPoint = [
  string,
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

export interface P61TradeRecord {
  symbol: string;
  name: string;
  sleeve?: string;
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

export interface P61HeldStock {
  symbol: string;
  name: string;
  sleeve: string;
  entry_date: string;
  entry_px: number;
  current_px: number;
  shares: number;
  hold_days: number;
  unrealized_ret_pct: number;
  pub_date: string;
  entry_ep: number;
  entry_ocf_yield: number;
  entry_sue: number;
  entry_pv_corr: number;
  kline_key: string;
  queued_sell_reason: string | null;
}

export interface P61QueuedBuy {
  symbol: string;
  name: string;
  sleeve: string;
  signal_date: string;
  budget: number;
  close: number;
  ep: number;
  ocf_yield: number;
  sue: number;
  pv_corr: number;
}

export interface P61QueuedSell {
  symbol: string;
  reason: string;
}

export interface P61StrategyGroup {
  id: 'small_10k' | 'small_5k' | 'standard';
  label: string;
  short_label: string;
  default_strategy_id: string;
  default_capital: number;
  max_slots: number;
  strategy_ids: string[];
}

export interface P61MetricsBundle {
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

export interface P61StrategyView {
  id: string;
  group: 'small_10k' | 'small_5k' | 'standard';
  factor_type: 'ocf_yield' | 'sue';
  is_relay: boolean;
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
  metrics: P61MetricsBundle;
  yearly_ret_pct: Record<string, number>;
  action: {
    code:
      | 'ROTATE_P61_BASKET'
      | 'ENTER_P61_TREND'
      | 'ENTER_P61_PANIC'
      | 'EXIT_P61_POSITIONS'
      | 'HOLD_P61_BASKET'
      | 'HOLD_DEFENSIVE';
    label: string;
    detail: string;
    queued_buys: P61QueuedBuy[];
    queued_sells: P61QueuedSell[];
  };
  held_stocks: P61HeldStock[];
  held_etfs: M3HeldEtf[];
  curve: M3CurvePoint[];
  trades_total_count: number;
  trades: P61TradeRecord[];
}

export interface P61SnapshotData {
  meta: {
    schema_version: number;
    generated_at: string;
    latest_trade_date: string;
    release_date: string;
    frozen_backtest_end: string;
    active_stock_count: number;
    corr_m3_std: number;
    corr_p48_std: number;
    corr_p59_std: number;
    corr_m3_p61_2: number;
    phase_invariant: boolean;
    data_sources: Record<string, string>;
  };
  macro: {
    latest_date: string;
    latest_sc_b20: number;
    latest_mkt_b20: number;
    latest_sc_ew_idx: number;
    latest_sc_ew_ma20: number | null;
    latest_sc_ew_ma60: number | null;
    latest_sc_ew_ret_1d_pct: number;
    is_blackout: boolean;
    gate_state_a: boolean;
    panic_relay_trig: boolean;
    status_text: string;
    history: P61MacroPoint[];
  };
  selected_strategies: string[];
  strategy_groups: P61StrategyGroup[];
  etf_latest_prices?: Record<string, { close: number; date: string; name?: string }>;
  cash_baselines?: Record<string, M3CurvePoint[]>;
  stock_guardrails?: Record<string, M3StockGuardrail>;
  strategies: Record<string, P61StrategyView>;
  benchmarks: Record<
    string,
    { id: string; description: string; weights: Record<string, number>; initial_capital: number; curve: M3CurvePoint[] }
  >;
}
