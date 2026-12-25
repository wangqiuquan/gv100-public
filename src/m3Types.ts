import type { PeriodReturns } from './types';

export type { PeriodReturns };

export type M3CurvePoint = [string, number]; // [date, nav_unit]
export type M3BreadthPoint = [string, number | null, number]; // [date, pct_above_ma20, ew_ret_1d_pct]
export type M3KlineBar = [string, number, number, number, number, number, number | null]; // [date, open, high, low, close, volume, ma20]
export type M3KlineMap = Record<string, M3KlineBar[]>;

export interface M3TradeRecord {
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

export interface M3HeldStock {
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
  entry_roe: number;
  entry_dist_ma20: number;
  kline_key: string;
  queued_sell_reason: string | null;
}

export interface M3HeldEtf {
  symbol: string;
  code: string;
  name: string;
  target_weight: number;
  shares: number;
  value: number;
  actual_weight: number;
}

export interface M3QueuedBuy {
  symbol: string;
  name: string;
  signal_date: string;
  budget: number;
  close: number;
  ep: number;
  roe: number;
  dist_ma20: number;
}

export interface M3Campaign {
  id: number;
  start_date: string;
  end_date: string;
  holding_bars: number;
  n_trades: number;
  campaign_ret_pct: number;
  campaign_pnl: number;
}

export interface M3MetricsBundle {
  full: {
    cagr_pct: number;
    mdd_pct: number;
    sharpe: number;
    calmar: number;
    slip_2x_cagr_pct: number;
    total_ret_pct: number;
    cash_time_pct: number;
  };
  dev: { cagr_pct: number; mdd_pct: number; sharpe: number };
  ref: { cagr_pct: number; mdd_pct: number; sharpe: number };
  trades_full: {
    round_trips: number;
    win_rate_pct: number;
    payoff_ratio: number;
    profit_factor: number;
    mean_trade_ret_pct: number;
  };
  trades_dev: { round_trips: number; win_rate_pct: number; payoff_ratio: number; profit_factor: number };
  trades_ref: { round_trips: number; win_rate_pct: number; payoff_ratio: number; profit_factor: number };
  campaigns_full: {
    campaigns: number;
    campaign_wr_pct: number;
    campaign_pr: number;
    campaign_pf: number;
    mean_campaign_ret_pct: number;
  };
  campaigns_dev: { campaigns: number; campaign_wr_pct: number; campaign_pr: number; campaign_pf: number };
  campaigns_ref: { campaigns: number; campaign_wr_pct: number; campaign_pr: number; campaign_pf: number };
  stock_leg_pnl: number;
  etf_leg_pnl: number;
}

export interface M3StrategyGroup {
  id: 'small_10k' | 'small_5k' | 'standard';
  label: string;
  short_label: string;
  default_strategy_id: string;
  default_capital: number;
  max_slots: number;
  strategy_ids: string[];
}

export interface M3StrategyView {
  id: string;
  group?: 'small_10k' | 'small_5k' | 'standard';
  title: string;
  badge: string;
  description: string;
  benchmark_id: string | null;
  target_weights: Record<string, number>;
  release_date: string;
  initial_capital?: number;
  max_slots?: number;
  min_commission?: number;
  catastrophic_stop_pct?: number;
  cash_baseline_id?: string;
  latest_nav: number;
  latest_daily_return?: number;
  period_returns?: PeriodReturns;
  metrics: M3MetricsBundle;
  yearly_ret_pct: Record<string, number>;
  action: {
    code: 'ENTER_M3_PANIC' | 'EXIT_TO_DEFENSIVE' | 'HOLD_M3_BASKET' | 'HOLD_DEFENSIVE';
    label: string;
    detail: string;
    queued_buys: M3QueuedBuy[];
    queued_sells: Array<{ symbol: string; signal_date: string; reason: string }>;
  };
  held_stocks: M3HeldStock[];
  held_etfs: M3HeldEtf[];
  curve: M3CurvePoint[];
  campaigns: M3Campaign[];
  trades: M3TradeRecord[];
}

export interface M3StockNotice {
  date: string;
  title: string;
  url: string;
  risk_keywords: string[];
}

export interface M3StockAuction {
  code: string;
  name: string;
  auction_phase: string;
  data_status: string;
  auction_price: number | null;
  auction_pct: number | null;
  auction_volume: number | null;
  risk_flags: string[];
}

export interface M3StockGuardrail {
  code: string;
  auction: M3StockAuction | null;
  notices: M3StockNotice[];
  risk_flags: string[];
  notice_risk_keywords?: string[];
  has_risk: boolean;
}

export interface M3SnapshotData {
  meta: {
    schema_version: number;
    generated_at: string;
    latest_trade_date: string;
    release_date: string;
    frozen_backtest_end: string;
    active_stock_count: number;
    last_fin_date: string;
  };
  breadth: {
    latest_date: string;
    latest_pct_above_ma20: number;
    latest_ew_ret_1d_pct: number;
    buy_threshold: number;
    harvest_threshold: number;
    recent_5: M3BreadthPoint[];
    history: M3BreadthPoint[];
  };
  selected_strategies: string[];
  strategy_groups?: M3StrategyGroup[];
  etf_latest_prices?: Record<string, { code: string; name: string; close: number; trade_date?: string }>;
  cash_baselines?: Record<string, M3CurvePoint[]>;
  stock_guardrails?: Record<string, M3StockGuardrail>;
  strategies: Record<string, M3StrategyView>;
  cash_baseline_curve: M3CurvePoint[];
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
