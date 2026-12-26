import type {
  M3CurvePoint,
  M3HeldEtf,
  M3KlineMap,
  M3StockGuardrail,
  PeriodReturns,
} from './m3Types';

export type { M3CurvePoint, M3HeldEtf, M3KlineMap, M3StockGuardrail, PeriodReturns };

// [date, sc_b20, mkt_b20, sc_ew_idx, sc_ew_ma20, sc_ew_ma60, gate_bh_schmitt, is_blackout, panic_on, sc_ew_ret_1d_pct, gate_state_a?, gate_bh_raw?]
export type P63MacroPoint = [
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
  number?,
  number?,
];

export interface P63TradeRecord {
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

export interface P63HeldStock {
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
  entry_pv_corr: number;
  kline_key: string;
  queued_sell_reason: string | null;
}

export interface P63QueuedBuy {
  symbol: string;
  name: string;
  sleeve: string;
  signal_date: string;
  budget: number;
  close: number;
  ep: number;
  ocf_yield: number;
  pv_corr: number;
}

export interface P63QueuedSell {
  symbol: string;
  reason: string;
}

export interface P63StrategyGroup {
  id: 'small_10k' | 'small_5k' | 'standard';
  label: string;
  short_label: string;
  default_strategy_id: string;
  default_capital: number;
  max_slots: number;
  strategy_ids: string[];
}

export interface P63MetricsBundle {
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

export interface P63StrategyView {
  id: string;
  group: 'small_10k' | 'small_5k' | 'standard';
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
  metrics: P63MetricsBundle;
  yearly_ret_pct: Record<string, number>;
  action: {
    code:
      | 'ROTATE_P63_BASKET'
      | 'ENTER_P63_TREND'
      | 'ENTER_P63_PANIC'
      | 'EXIT_P63_POSITIONS'
      | 'HOLD_P63_BASKET'
      | 'HOLD_DEFENSIVE';
    label: string;
    detail: string;
    queued_buys: P63QueuedBuy[];
    queued_sells: P63QueuedSell[];
  };
  held_stocks: P63HeldStock[];
  held_etfs: M3HeldEtf[];
  curve: M3CurvePoint[];
  trades_total_count: number;
  trades: P63TradeRecord[];
}

export interface P63SnapshotData {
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
    corr_p61_std: number;
    corr_p62_std: number;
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
    gate_bh_schmitt: boolean;
    gate_state_a: boolean;
    gate_bh_raw: boolean;
    panic_relay_trig: boolean;
    status_text: string;
    history: P63MacroPoint[];
  };
  selected_strategies: string[];
  strategy_groups: P63StrategyGroup[];
  etf_latest_prices?: Record<string, { close: number; date: string; name?: string }>;
  cash_baselines?: Record<string, M3CurvePoint[]>;
  stock_guardrails?: Record<string, M3StockGuardrail>;
  strategies: Record<string, P63StrategyView>;
  benchmarks: Record<
    string,
    { id: string; description: string; weights: Record<string, number>; initial_capital: number; curve: M3CurvePoint[] }
  >;
}
