"""Standalone daily cloud updater for frozen Phase 63 (P63_2) Schmitt Breadth-Handoff + M3 Relay.

ZERO imports from the main ETF backend or a_stock package. Reuses read-only
`data/m3/m3_rolling_bars.parquet`, `data/m3/m3_fundamentals.parquet`, and
`data/p48/p48_fundamentals_ext.parquet` (NO `p61_sue_ext.parquet` needed!),
plus sibling pure-public helpers from `update_m3_snapshot.py` and `update_p61_snapshot.py`.

Outputs:
- public/data/p63-snapshot.json
- public/data/p63-klines.json
- public/data/p63-signal.json
- data/p63/p63_forward_state.json
- data/p63/p63_historical_klines.json
"""

from __future__ import annotations

import json
import math
import time
from datetime import date, datetime
from math import floor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from hithink_client import SOURCE_NAME as HITHINK_SOURCE_NAME
from hithink_client import get_api_key as hithink_get_api_key
from update_m3_snapshot import (
    BEIJING_TZ,
    ETF_META,
    SLIP,
    _align_etf_prices,
    _archive_closed_trade_klines,
    _bar_is_limit_move,
    _bar_turnover,
    _build_live_klines,
    _build_stock_guardrails,
    _compute_period_returns,
    _compute_yearly_returns,
    _count_bars_after_date,
    _fetch_etf_raw_latest,
    _fetch_etf_series,
    _pos_years_label,
    a_share_fee_custom,
    etf_fee_custom,
)
from update_p61_snapshot import (
    _rank_m3_panic_candidates,
    _rank_p61_trend_candidates,
    is_csrc_blackout_date,
)

APP_ROOT = Path(__file__).resolve().parents[1]
M3_DATA_DIR = APP_ROOT / "data" / "m3"
P48_DATA_DIR = APP_ROOT / "data" / "p48"
DATA_DIR = APP_ROOT / "data" / "p63"
PUBLIC_DATA_DIR = APP_ROOT / "public" / "data"
SNAPSHOT_OUT = PUBLIC_DATA_DIR / "p63-snapshot.json"
SIGNAL_OUT = PUBLIC_DATA_DIR / "p63-signal.json"
KLINES_OUT = PUBLIC_DATA_DIR / "p63-klines.json"

DASHBOARD_P63_URL = "https://wangqiuquan.github.io/gv100-public/#p63"
DASHBOARD_P63_CF_URL = "https://gv100-public.wangqiuquan.workers.dev/#p63"
P63_CHART_BASE_URL = "https://wangqiuquan.github.io/gv100-public/data/charts/p63-daily-card.png"

RELEASE_DATE = "2026-12-26"
P63_MIN_HOLD = 10
P63_STOP_PCT = 0.18
P63_DRIFT_THRESHOLD = 0.08
P63_AFFORD_MARGIN = 0.98
P63_PANIC_ENTER_B20 = 0.12
P63_PANIC_HARVEST_B20 = 0.60

REASON_ZH: dict[str, str] = {
    "TREND_RANK_ROTATE": "趋势排名轮出",
    "TREND_REGIME_EXIT": "迟滞关门避险",
    "TREND_THESIS_INVALID": "基本面/ST证伪",
    "TREND_CATASTROPHIC_STOP": "极端-18%熔断",
    "PANIC_HARVEST_60": "冰点宽度60%收割",
    "PANIC_THESIS_INVALID": "冰点基本面证伪",
    "PANIC_CATASTROPHIC_STOP": "冰点-18%熔断",
    "HARVEST_60": "冰点宽度60%收割",
    "RANK_ROTATE": "排名轮出",
    "REGIME_EXIT": "迟滞关门避险",
    "THESIS_INVALID": "基本面/ST证伪",
    "CATASTROPHIC_STOP": "极端-18%熔断",
    "DELIST": "退市清算",
}

ALL_DISPLAY_STRATS: tuple[str, ...] = (
    "P63_2_10K_CB70_G30",
    "P63_2_10K_CB50_G25_N25",
    "P63_2_10K_CASH",
    "P63_2_5K_CB70_G30",
    "P63_2_5K_CB50_G25_N25",
    "P63_2_5K_CASH",
    "P63_2_STD8_B70_G30",
    "P63_2_STD4_B70_G30",
    "P63_2_STD8_CASH",
)

SMALL_10K_STRATS: tuple[str, ...] = (
    "P63_2_10K_CB70_G30",
    "P63_2_10K_CB50_G25_N25",
    "P63_2_10K_CASH",
)
SMALL_5K_STRATS: tuple[str, ...] = (
    "P63_2_5K_CB70_G30",
    "P63_2_5K_CB50_G25_N25",
    "P63_2_5K_CASH",
)
STD_STRATS: tuple[str, ...] = (
    "P63_2_STD8_B70_G30",
    "P63_2_STD4_B70_G30",
    "P63_2_STD8_CASH",
)
ALL_SIM_STRATS: tuple[str, ...] = ALL_DISPLAY_STRATS + ("P63_2_STD4_CASH",)

STRATEGY_GROUPS: list[dict[str, Any]] = [
    {
        "id": "small_10k",
        "label": "1万 · 2只（旗舰）",
        "short_label": "1万 2只",
        "default_strategy_id": "P63_2_10K_CB70_G30",
        "default_capital": 10000,
        "max_slots": 2,
        "strategy_ids": list(SMALL_10K_STRATS),
    },
    {
        "id": "small_5k",
        "label": "5千 · 1只（高弹性）",
        "short_label": "5千 1只",
        "default_strategy_id": "P63_2_5K_CB70_G30",
        "default_capital": 5000,
        "max_slots": 1,
        "strategy_ids": list(SMALL_5K_STRATS),
    },
    {
        "id": "standard",
        "label": "标准版 · 4/8只（3套）",
        "short_label": "标准 4/8只",
        "default_strategy_id": "P63_2_STD8_B70_G30",
        "default_capital": 200000,
        "max_slots": 8,
        "strategy_ids": list(STD_STRATS),
    },
]

SLEEVE_WEIGHTS: dict[str, dict[str, float]] = {
    "P63_2_10K_CB70_G30": {"USHJ511220": 0.70, "USHJ518880": 0.30},
    "P63_2_10K_CB50_G25_N25": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
    "P63_2_10K_CASH": {},
    "P63_2_5K_CB70_G30": {"USHJ511220": 0.70, "USHJ518880": 0.30},
    "P63_2_5K_CB50_G25_N25": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
    "P63_2_5K_CASH": {},
    "P63_2_STD8_B70_G30": {"USHJ511010": 0.70, "USHJ518880": 0.30},
    "P63_2_STD4_B70_G30": {"USHJ511010": 0.70, "USHJ518880": 0.30},
    "P63_2_STD8_CASH": {},
    "P63_2_STD4_CASH": {},
}

STRATEGY_TITLES: dict[str, str] = {
    "P63_2_10K_CB70_G30": "P63_2 1万2槽 × 70城投30金",
    "P63_2_10K_CB50_G25_N25": "P63_2 1万2槽 × 50城25金25纳",
    "P63_2_10K_CASH": "P63_2 1万2槽 · 纯现金空窗",
    "P63_2_5K_CB70_G30": "P63_2 5千1槽 × 70城投30金",
    "P63_2_5K_CB50_G25_N25": "P63_2 5千1槽 × 50城25金25纳",
    "P63_2_5K_CASH": "P63_2 5千1槽 · 纯现金空窗",
    "P63_2_STD8_B70_G30": "P63_2 标准8槽 × 70国债30金",
    "P63_2_STD4_B70_G30": "P63_2 集中4槽 × 70国债30金",
    "P63_2_STD8_CASH": "P63_2 标准8槽 · 纯现金空窗",
}

STRATEGY_BADGES: dict[str, str] = {
    "P63_2_10K_CB70_G30": "新旗舰 · 1万2槽",
    "P63_2_10K_CB50_G25_N25": "全球配置 · 含25%纳指",
    "P63_2_10K_CASH": "1万纯股 · 零溢价基准",
    "P63_2_5K_CB70_G30": "5千旗舰 · 1槽",
    "P63_2_5K_CB50_G25_N25": "全球配置 · 含25%纳指",
    "P63_2_5K_CASH": "5千纯股 · 零溢价基准",
    "P63_2_STD8_B70_G30": "标准旗舰 · 8槽",
    "P63_2_STD4_B70_G30": "集中4槽 · 高弹性",
    "P63_2_STD8_CASH": "标准纯股 · 零溢价基准",
}

STRATEGY_CONFIGS: dict[str, dict[str, Any]] = {
    "P63_2_10K_CB70_G30": {"group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "hold_rank": 15, "min_commission": 0.0, "afford_filter": True, "cash_baseline_id": "P63_2_10K_CASH"},
    "P63_2_10K_CB50_G25_N25": {"group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "hold_rank": 15, "min_commission": 0.0, "afford_filter": True, "cash_baseline_id": "P63_2_10K_CASH"},
    "P63_2_10K_CASH": {"group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "hold_rank": 15, "min_commission": 0.0, "afford_filter": True, "cash_baseline_id": "P63_2_10K_CASH"},
    "P63_2_5K_CB70_G30": {"group": "small_5k", "initial_capital": 5_000.0, "max_slots": 1, "hold_rank": 8, "min_commission": 0.0, "afford_filter": True, "cash_baseline_id": "P63_2_5K_CASH"},
    "P63_2_5K_CB50_G25_N25": {"group": "small_5k", "initial_capital": 5_000.0, "max_slots": 1, "hold_rank": 8, "min_commission": 0.0, "afford_filter": True, "cash_baseline_id": "P63_2_5K_CASH"},
    "P63_2_5K_CASH": {"group": "small_5k", "initial_capital": 5_000.0, "max_slots": 1, "hold_rank": 8, "min_commission": 0.0, "afford_filter": True, "cash_baseline_id": "P63_2_5K_CASH"},
    "P63_2_STD8_B70_G30": {"group": "standard", "initial_capital": 1_000_000.0, "max_slots": 8, "hold_rank": 35, "min_commission": 5.0, "afford_filter": False, "cash_baseline_id": "P63_2_STD8_CASH"},
    "P63_2_STD4_B70_G30": {"group": "standard", "initial_capital": 1_000_000.0, "max_slots": 4, "hold_rank": 20, "min_commission": 5.0, "afford_filter": False, "cash_baseline_id": "P63_2_STD4_CASH"},
    "P63_2_STD8_CASH": {"group": "standard", "initial_capital": 1_000_000.0, "max_slots": 8, "hold_rank": 35, "min_commission": 5.0, "afford_filter": False, "cash_baseline_id": "P63_2_STD8_CASH"},
    "P63_2_STD4_CASH": {"group": "standard", "initial_capital": 1_000_000.0, "max_slots": 4, "hold_rank": 20, "min_commission": 5.0, "afford_filter": False, "cash_baseline_id": "P63_2_STD4_CASH"},
}


def advance_schmitt_gate(
    prev_on: bool,
    *,
    is_blackout: bool,
    state_a: bool,
    sc_b20: float,
    sc_idx: float,
    sc_m20: float | None,
    idx_ratio: float = 0.985,
    b20_hold: float = 0.35,
) -> tuple[bool, bool]:
    """Exact stateful causal Schmitt Breadth-Handoff transition matching phase63.features.

    Returns ``(new_on, gate_bh_raw)``.
    """
    bh_raw = (not is_blackout) and (
        state_a or (np.isfinite(sc_b20) and sc_b20 >= 0.50 and sc_m20 is not None and np.isfinite(sc_m20) and sc_idx >= sc_m20)
    )
    if is_blackout:
        return False, bh_raw
    if not prev_on:
        return bh_raw, bh_raw
    stay = (
        state_a
        or (sc_m20 is not None and np.isfinite(sc_m20) and sc_idx >= sc_m20 * idx_ratio)
        or (np.isfinite(sc_b20) and sc_b20 >= b20_hold)
    )
    return bool(stay), bh_raw


def _step_forward_day(
    day_str: str,
    bars_up_to_d: pd.DataFrame,
    fund_df: pd.DataFrame,
    ext_map: dict[str, float],
    etf_aligned_small: dict[str, dict[str, dict[str, float]]],
    etf_aligned_std: dict[str, dict[str, dict[str, float]]],
    state: dict[str, Any],
    macro_before: list[list[Any]],
    name_map: dict[str, str],
    target_vids: list[str],
) -> list[Any]:
    day_obj = date.fromisoformat(day_str)
    tail25 = bars_up_to_d.groupby("symbol", sort=False).tail(25)
    last_bar = tail25.groupby("symbol", sort=False).tail(1).set_index("symbol")
    prev_bar = (
        tail25.groupby("symbol", sort=False).nth(-2).set_index("symbol")
        if len(tail25) > len(last_bar)
        else last_bar.iloc[0:0]
    )
    tail20 = tail25.groupby("symbol", sort=False).tail(20)
    ma20 = tail20.groupby("symbol", sort=False)["hfq_close"].agg(["mean", "count"])
    ma20_s = ma20["mean"].where(ma20["count"] >= 15)
    adv20 = tail20.groupby("symbol", sort=False)["amount"].agg(["mean", "count"])
    adv20_s = adv20["mean"].where(adv20["count"] >= 15)

    f_idx = fund_df.set_index("symbol")
    valid_syms = last_bar.index[(last_bar["trade_date"].astype(str) == day_str) & (last_bar["volume"] > 0)].tolist()

    sc_above = sc_tot = 0
    mkt_above = mkt_tot = 0
    ew_rets: list[float] = []
    for sym in valid_syms:
        if sym not in f_idx.index:
            continue
        fr = f_idx.loc[sym]
        if bool(fr["is_st"]):
            continue
        cl = float(last_bar.at[sym, "close"])
        hc = float(last_bar.at[sym, "hfq_close"])
        m20 = float(ma20_s.get(sym, np.nan))
        if np.isfinite(m20) and m20 > 0.0:
            mkt_tot += 1
            if hc > m20:
                mkt_above += 1
        ref_cl = float(fr["last_close"]) if pd.notna(fr["last_close"]) and float(fr["last_close"]) > 0 else cl
        cap_base = float(fr["cap_yi"]) if pd.notna(fr["cap_yi"]) else math.nan
        if not np.isfinite(cap_base):
            continue
        cap_today = cap_base * (cl / ref_cl) if ref_cl > 0 else cap_base
        if 8.0 <= cap_today <= 80.0:
            if np.isfinite(m20) and m20 > 0.0:
                sc_tot += 1
                if hc > m20:
                    sc_above += 1
            if sym in prev_bar.index:
                phc = float(prev_bar.at[sym, "hfq_close"])
                if phc > 0.0:
                    ew_rets.append(max(-0.22, min(0.22, hc / phc - 1.0)))

    sc_b20 = (sc_above / sc_tot) if sc_tot > 0 else 0.5
    mkt_b20 = (mkt_above / mkt_tot) if mkt_tot > 0 else 0.5
    ew_ret_1d = float(np.mean(ew_rets)) if ew_rets else 0.0
    prev_idx = float(macro_before[-1][3]) if (macro_before and macro_before[-1][3] is not None) else 1.0
    sc_ew_idx = prev_idx * (1.0 + ew_ret_1d)

    def _roll_ma(k: int) -> float | None:
        win = [float(x[3]) for x in macro_before[-(k - 1) :] if x[3] is not None] + [sc_ew_idx]
        return (sum(win) / len(win)) if len(win) >= k else None

    sc_ew_ma20 = _roll_ma(20)
    sc_ew_ma60 = _roll_ma(60)
    blk = is_csrc_blackout_date(day_str)
    state_a = (sc_ew_ma20 is not None and sc_ew_ma60 is not None and sc_ew_ma20 >= sc_ew_ma60)
    prev_schmitt = bool(state.get("bh_schmitt_on", False))
    gate_bh_schmitt, gate_bh_raw = advance_schmitt_gate(
        prev_schmitt,
        is_blackout=blk,
        state_a=state_a,
        sc_b20=sc_b20,
        sc_idx=sc_ew_idx,
        sc_m20=sc_ew_ma20,
    )
    state["bh_schmitt_on"] = gate_bh_schmitt
    panic_trig = (not gate_bh_schmitt) and (mkt_b20 <= P63_PANIC_ENTER_B20)

    ranked_ocf: list[dict[str, Any]] = []
    ranked_panic: list[dict[str, Any]] = []
    if gate_bh_schmitt:
        ranked_ocf = _rank_p61_trend_candidates(
            day_str, bars_up_to_d, fund_df, ext_map, {}, valid_syms, last_bar, ma20_s, adv20_s, factor_mode="ocf_yield"
        )
    elif panic_trig:
        ranked_panic = _rank_m3_panic_candidates(day_str, bars_up_to_d, fund_df, valid_syms, last_bar, prev_bar, ma20_s, adv20_s)

    rank_map_ocf = {r["symbol"]: idx for idx, r in enumerate(ranked_ocf)}

    for vid in target_vids:
        cfg = STRATEGY_CONFIGS[vid]
        st = state["strategies"][vid]
        if str(st.get("as_of_date", "")) >= day_str:
            continue
        etf_map = etf_aligned_std if cfg["group"] == "standard" else etf_aligned_small
        w_tgt = SLEEVE_WEIGHTS[vid]
        min_comm = float(cfg["min_commission"])
        max_slots = int(cfg["max_slots"])
        hold_rank = int(cfg["hold_rank"])

        cash = float(st["cash"])
        held: list[dict[str, Any]] = list(st.get("held", []))
        etf_held: dict[str, dict[str, Any]] = dict(st.get("etf_held", {}))
        q_sells: dict[str, str] = {str(h["symbol"]): str(h["queued_sell_reason"]) for h in held if h.get("queued_sell_reason")}
        q_buys: list[dict[str, Any]] = list(st.get("queued_buys", []))
        q_etf: dict[str, float] | None = st.get("queued_etf_target")

        # 1a. Execute queued sells at open
        new_held: list[dict[str, Any]] = []
        for pos in held:
            sym = str(pos["symbol"])
            reason = q_sells.get(sym)
            if (
                not reason
                or sym not in last_bar.index
                or str(last_bar.at[sym, "trade_date"]) != day_str
                or not (float(last_bar.at[sym, "volume"]) > 0.0)
            ):
                new_held.append(pos)
                continue
            if _bar_is_limit_move(last_bar, prev_bar, sym, direction="down"):
                new_held.append(pos)
                continue
            op_px = float(last_bar.at[sym, "open"])
            if op_px <= 0.0:
                new_held.append(pos)
                continue
            px_sell = op_px * (1.0 - SLIP)
            entry_fac = float(pos.get("entry_fac") or 1.0)
            fac = (
                float(last_bar.at[sym, "adjust_factor"])
                if "adjust_factor" in last_bar.columns and pd.notna(last_bar.at[sym, "adjust_factor"])
                else entry_fac
            )
            ratio = (fac / entry_fac) if entry_fac > 0 else 1.0
            q = int(pos["shares"])
            gross_notional = q * px_sell * ratio
            fee = a_share_fee_custom(gross_notional, day_obj, is_sell=True, min_comm=min_comm)
            proceeds = gross_notional - fee
            cash += proceeds
            cost = float(pos["cost"])
            net_pnl = float(pos.get("received", 0.0)) + proceeds - cost
            net_ret = (net_pnl / cost) if cost > 0 else 0.0
            slv = str(pos.get("sleeve") or "TREND")
            full_reason = reason if reason.startswith(("TREND_", "PANIC_")) else f"{slv}_{reason}"
            st.setdefault("forward_closed_trades", []).append(
                {
                    "symbol": sym,
                    "name": name_map.get(sym, sym),
                    "sleeve": slv,
                    "pub_date": str(pos.get("pub_date") or ""),
                    "signal_date": str(pos.get("signal_date") or pos["entry_date"]),
                    "entry_date": pos["entry_date"],
                    "exit_date": day_str,
                    "entry_px": round(float(pos["entry_px"]), 3),
                    "exit_px": round(px_sell * ratio, 3),
                    "hold_days": int(pos["hold_days"]),
                    "net_ret_pct": round(net_ret * 100.0, 2),
                    "net_pnl": round(net_pnl, 2),
                    "reason": full_reason,
                    "kline_key": f"{sym}|{pos['entry_date']}|{day_str}",
                }
            )
        held = new_held

        # 1b. Execute queued defensive ETF transitions at open
        # Guard defensive ETF entry (`bool(q_etf)`) so it waits until stuck stock sells clear.
        if q_etf is not None and w_tgt and (not q_etf or not held):
            open_etf_val = sum(
                int(info["shares"]) * float(etf_map.get(s, {}).get(day_str, {}).get("open") or info.get("last_mark") or 0.0)
                for s, info in etf_held.items()
            )
            open_total = cash + open_etf_val
            desired: dict[str, int] = {}
            for s, w in q_etf.items():
                if w > 0:
                    op_e = float(etf_map.get(s, {}).get(day_str, {}).get("open") or 0.0)
                    if op_e > 0:
                        px_b = op_e * (1.0 + SLIP)
                        desired[s] = 100 * floor((open_total * w) / (100.0 * px_b))
            for s in list(etf_held):
                cur_q = int(etf_held[s]["shares"])
                sell_q = cur_q - desired.get(s, 0)
                op_e = float(etf_map.get(s, {}).get(day_str, {}).get("open") or 0.0)
                if sell_q <= 0 or op_e <= 0:
                    continue
                px_s = op_e * (1.0 - SLIP)
                notional = sell_q * px_s
                fee = etf_fee_custom(notional, min_comm=min_comm)
                cash += notional - fee
                avg_c = float(etf_held[s]["cost_basis"]) / cur_q if cur_q > 0 else 0.0
                left = cur_q - sell_q
                if left <= 0:
                    del etf_held[s]
                else:
                    etf_held[s]["shares"] = left
                    etf_held[s]["cost_basis"] = round(avg_c * left, 4)
            for s, tgt_q in desired.items():
                cur_q = int(etf_held.get(s, {}).get("shares", 0))
                buy_q = tgt_q - cur_q
                op_e = float(etf_map.get(s, {}).get(day_str, {}).get("open") or 0.0)
                if buy_q < 100 or op_e <= 0:
                    continue
                px_b = op_e * (1.0 + SLIP)
                while buy_q >= 100:
                    notional = buy_q * px_b
                    fee = etf_fee_custom(notional, min_comm=min_comm)
                    if notional + fee <= cash + 1e-9:
                        break
                    buy_q -= 100
                if buy_q >= 100:
                    notional = buy_q * px_b
                    fee = etf_fee_custom(notional, min_comm=min_comm)
                    cash -= notional + fee
                    prev_cb = float(etf_held.get(s, {}).get("cost_basis", 0.0))
                    etf_held[s] = {
                        "shares": cur_q + buy_q,
                        "last_mark": round(op_e, 6),
                        "cost_basis": round(prev_cb + notional + fee, 4),
                    }

        # 2. Execute queued stock buys at open
        held_syms = {str(h["symbol"]) for h in held}
        for qb in q_buys:
            sym = str(qb["symbol"])
            if sym in held_syms or len(held) >= max_slots:
                continue
            if (
                sym not in last_bar.index
                or str(last_bar.at[sym, "trade_date"]) != day_str
                or not (float(last_bar.at[sym, "volume"]) > 0.0)
            ):
                continue
            if _bar_is_limit_move(last_bar, prev_bar, sym, direction="up"):
                continue
            op_px = float(last_bar.at[sym, "open"])
            if op_px <= 0.0:
                continue
            px_b = op_px * (1.0 + SLIP)
            use_budget = min(float(qb["budget"]), cash)
            bar_to = _bar_turnover(last_bar, sym)
            if bar_to > 0.0:
                use_budget = min(use_budget, 0.05 * bar_to)
            q = 100 * floor(use_budget / (100.0 * px_b))
            while q >= 100:
                notional = q * px_b
                fee = a_share_fee_custom(notional, day_obj, is_sell=False, min_comm=min_comm)
                if notional + fee <= cash + 1e-9:
                    break
                q -= 100
            if q < 100:
                continue
            notional = q * px_b
            fee = a_share_fee_custom(notional, day_obj, is_sell=False, min_comm=min_comm)
            cost = notional + fee
            cash -= cost
            fac_i = float(last_bar.at[sym, "adjust_factor"]) if pd.notna(last_bar.at[sym, "adjust_factor"]) else 1.0
            fr_pub = str(f_idx.at[sym, "pub_date"]) if sym in f_idx.index else ""
            held.append(
                {
                    "symbol": sym,
                    "sleeve": str(qb.get("sleeve") or "TREND"),
                    "entry_date": day_str,
                    "signal_date": str(qb.get("signal_date") or day_str),
                    "pub_date": fr_pub,
                    "entry_px": round(px_b, 4),
                    "entry_fac": round(fac_i, 8),
                    "current_px": round(px_b, 4),
                    "shares": int(q),
                    "cost": round(cost, 4),
                    "received": 0.0,
                    "hold_days": 0,
                    "entry_ep": float(qb.get("ep", 0.0)),
                    "entry_ocf_yield": float(qb.get("ocf_yield", 0.0)),
                    "entry_pv_corr": float(qb.get("pv_corr", 0.0)),
                    "queued_sell_reason": None,
                }
            )
            held_syms.add(sym)

        # 3. End-of-day mark-to-market
        mv_eq = 0.0
        for pos in held:
            sym = str(pos["symbol"])
            if sym in last_bar.index and str(last_bar.at[sym, "trade_date"]) == day_str:
                cl = float(last_bar.at[sym, "close"])
                if cl > 0:
                    entry_fac = float(pos.get("entry_fac") or 1.0)
                    fac = (
                        float(last_bar.at[sym, "adjust_factor"])
                        if "adjust_factor" in last_bar.columns and pd.notna(last_bar.at[sym, "adjust_factor"])
                        else entry_fac
                    )
                    ratio = (fac / entry_fac) if entry_fac > 0 else 1.0
                    pos["current_px"] = round(cl * ratio, 4)
            pos["hold_days"] = int(pos["hold_days"]) + 1  # matches phase61/idle_sim.py (entry bar counts as day 1)
            mv_eq += int(pos["shares"]) * float(pos["current_px"])

        mv_etf = 0.0
        for s, info in etf_held.items():
            cl_e = etf_map.get(s, {}).get(day_str, {}).get("close")
            if cl_e and cl_e > 0:
                info["last_mark"] = round(float(cl_e), 6)
            mv_etf += int(info["shares"]) * float(info.get("last_mark", 0.0))

        nav = cash + mv_eq + mv_etf
        norm_nav = round(nav / float(cfg["initial_capital"]), 6)
        st["last_nav"] = round(nav, 4)
        st.setdefault("forward_nav_points", []).append([day_str, norm_nav])

        # 4. Close-of-day signals for next open
        next_sells: dict[str, str] = {}
        for pos in held:
            sym = str(pos["symbol"])
            bad_st = bool(f_idx.at[sym, "is_st"]) if sym in f_idx.index else False
            bad_ocf = sym in f_idx.index and pd.notna(f_idx.at[sym, "ocf_per_share"]) and float(f_idx.at[sym, "ocf_per_share"]) <= 0.0
            bad_np = sym in f_idx.index and pd.notna(f_idx.at[sym, "ann_np_yi"]) and float(f_idx.at[sym, "ann_np_yi"]) <= 0.0
            if bad_st or bad_ocf or bad_np:
                next_sells[sym] = "THESIS_INVALID"
                continue
            if float(pos["entry_px"]) > 0 and float(pos["current_px"]) <= float(pos["entry_px"]) * (1.0 - P63_STOP_PCT):
                next_sells[sym] = "CATASTROPHIC_STOP"

        has_panic_held = any(str(pos.get("sleeve")) == "PANIC" for pos in held)
        next_buys: list[dict[str, Any]] = []
        next_etf: dict[str, float] | None = None

        if has_panic_held:
            if mkt_b20 >= P63_PANIC_HARVEST_B20:
                for pos in held:
                    if str(pos.get("sleeve")) == "PANIC":
                        next_sells.setdefault(str(pos["symbol"]), "HARVEST_60")
        elif gate_bh_schmitt:
            for pos in held:
                sym = str(pos["symbol"])
                if sym in next_sells or int(pos["hold_days"]) < P63_MIN_HOLD:
                    continue
                eff_hold = hold_rank
                hc_cur = float(last_bar.at[sym, "hfq_close"]) if sym in last_bar.index else math.nan
                m20_cur = float(ma20_s.get(sym, np.nan))
                if (
                    float(pos["current_px"]) > float(pos["entry_px"])
                    and np.isfinite(hc_cur)
                    and np.isfinite(m20_cur)
                    and hc_cur > m20_cur
                ):
                    eff_hold = hold_rank * 2
                rk = rank_map_ocf.get(sym)
                if rk is None or rk >= eff_hold:
                    next_sells[sym] = "RANK_ROTATE"
            surv = [pos for pos in held if str(pos["symbol"]) not in next_sells and not pos.get("queued_sell_reason")]
            free = max_slots - len(surv)
            if free > 0 and ranked_ocf:
                b_slot = nav / float(max_slots)
                for cand in ranked_ocf:
                    sym = str(cand["symbol"])
                    if sym in held_syms:
                        continue
                    cl = float(cand["close"])
                    if cfg["afford_filter"] and cl * 100.0 > b_slot * P63_AFFORD_MARGIN:
                        continue
                    next_buys.append(
                        {
                            "symbol": sym,
                            "name": cand["name"],
                            "sleeve": "TREND",
                            "signal_date": day_str,
                            "budget": round(b_slot, 2),
                            "close": round(cl, 4),
                            "ep": round(float(cand["ep"]), 6),
                            "ocf_yield": round(float(cand["ocf_yield"]), 6),
                            "pv_corr": round(float(cand["pv_corr"]), 6),
                        }
                    )
                    if len(next_buys) >= free:
                        break
                if next_buys and w_tgt and etf_held:
                    next_etf = {}
        else:
            for pos in held:
                if str(pos.get("sleeve")) == "TREND":
                    next_sells.setdefault(str(pos["symbol"]), "REGIME_EXIT")
            surv = [pos for pos in held if str(pos["symbol"]) not in next_sells and not pos.get("queued_sell_reason")]
            if not surv and panic_trig and ranked_panic:
                b_slot = nav / float(max_slots)
                for cand in ranked_panic:
                    sym = str(cand["symbol"])
                    if sym in held_syms:
                        continue
                    cl = float(cand["close"])
                    if cfg["afford_filter"] and cl * 100.0 > b_slot * P63_AFFORD_MARGIN:
                        continue
                    next_buys.append(
                        {
                            "symbol": sym,
                            "name": cand["name"],
                            "sleeve": "PANIC",
                            "signal_date": day_str,
                            "budget": round(b_slot, 2),
                            "close": round(cl, 4),
                            "ep": round(float(cand["ep"]), 6),
                            "ocf_yield": 0.0,
                            "pv_corr": 0.0,
                        }
                    )
                    if len(next_buys) >= max_slots:
                        break
                if next_buys and w_tgt and etf_held:
                    next_etf = {}
            elif w_tgt and not surv and not next_buys:
                if not etf_held:
                    next_etf = dict(w_tgt)
                elif nav > 0:
                    max_drift = max(
                        abs((int(etf_held.get(s, {}).get("shares", 0)) * float(etf_held.get(s, {}).get("last_mark", 0.0))) / nav - w)
                        for s, w in w_tgt.items()
                    )
                    if max_drift > P63_DRIFT_THRESHOLD:
                        next_etf = dict(w_tgt)

        for pos in held:
            sym = str(pos["symbol"])
            if not pos.get("queued_sell_reason"):
                pos["queued_sell_reason"] = next_sells.get(sym)

        st["cash"] = round(cash, 4)
        st["held"] = held
        st["etf_held"] = etf_held
        st["queued_buys"] = next_buys
        st["queued_etf_target"] = next_etf
        st["as_of_date"] = day_str

    return [
        day_str,
        round(sc_b20, 4),
        round(mkt_b20, 4),
        round(sc_ew_idx, 5),
        round(sc_ew_ma20, 5) if sc_ew_ma20 is not None else None,
        round(sc_ew_ma60, 5) if sc_ew_ma60 is not None else None,
        1 if gate_bh_schmitt else 0,
        1 if blk else 0,
        1 if panic_trig else 0,
        round(ew_ret_1d * 100.0, 3),
        1 if state_a else 0,
        1 if gate_bh_raw else 0,
    ]


def validate_p63_snapshot(snapshot: dict[str, Any]) -> None:
    meta = snapshot.get("meta") or {}
    if meta.get("release_date") != RELEASE_DATE:
        raise ValueError(f"Invalid P63 release_date: {meta.get('release_date')}")
    macro = snapshot.get("macro") or {}
    b20 = macro.get("latest_sc_b20")
    if b20 is None or not (0.0 <= float(b20) <= 1.0):
        raise ValueError(f"Invalid P63 breadth sc_b20: {b20}")
    mb20 = macro.get("latest_mkt_b20")
    if mb20 is None or not (0.0 <= float(mb20) <= 1.0):
        raise ValueError(f"Invalid P63 breadth mkt_b20: {mb20}")
    strats = snapshot.get("strategies") or {}
    for sid in ALL_DISPLAY_STRATS:
        curve = (strats.get(sid) or {}).get("curve") or []
        if not curve:
            raise ValueError(f"Missing or empty P63 strategy curve: {sid}")
        if curve[-1][0] != meta.get("latest_trade_date"):
            raise ValueError(f"P63 curve end date mismatch for {sid}: {curve[-1][0]} != {meta.get('latest_trade_date')}")
        for _, v in curve[-30:]:
            if not math.isfinite(float(v)):
                raise ValueError(f"Non-finite NAV in P63 curve: {sid}")


def _extend_benchmarks(
    hist_benchmarks: dict[str, Any],
    etf_aligned_small: dict[str, dict[str, dict[str, float]]],
    etf_aligned_std: dict[str, dict[str, dict[str, float]]],
    target_dates: list[str],
) -> dict[str, Any]:
    specs = {
        "BENCH_CB70_G30": (SLEEVE_WEIGHTS["P63_2_10K_CB70_G30"], etf_aligned_small),
        "BENCH_CB50_G25_N25": (SLEEVE_WEIGHTS["P63_2_5K_CB50_G25_N25"], etf_aligned_small),
        "BENCH_BOND70_GOLD30": (SLEEVE_WEIGHTS["P63_2_STD8_B70_G30"], etf_aligned_std),
    }
    out: dict[str, Any] = {}
    for bid, bobj in hist_benchmarks.items():
        curve = [list(pt) for pt in bobj.get("curve", [])]
        w_map, e_map = specs.get(bid, ({}, etf_aligned_std))
        if curve and w_map:
            prev_d = str(curve[-1][0])
            nav = float(curve[-1][1])
            for d_str in target_dates:
                if d_str <= prev_d:
                    continue
                ret = 0.0
                for sym, w in w_map.items():
                    sm = e_map.get(sym, {})
                    pp = sm.get(prev_d, {}).get("close")
                    pc = sm.get(d_str, {}).get("close")
                    if pp and pc and pp > 0:
                        ret += w * (pc / pp - 1.0)
                nav *= 1.0 + ret
                curve.append([d_str, round(nav, 6)])
                prev_d = d_str
        out[bid] = {**bobj, "curve": curve}
    return out


def _summarize_tier(snapshot: dict[str, Any], ref_id: str, capital: float, max_slots: int) -> dict[str, Any] | None:
    if ref_id not in snapshot["strategies"]:
        return None
    ref = snapshot["strategies"][ref_id]
    act = ref["action"]
    held_raw = ref.get("held_stocks", [])
    held_names = {str(h["symbol"]): str(h.get("name") or h["symbol"]) for h in held_raw}
    spot_map = snapshot.get("etf_latest_prices") or {}
    buys = [
        {
            "symbol": str(q["symbol"]),
            "code": str(q["symbol"])[-6:],
            "name": str(q.get("name") or q["symbol"]),
            "sleeve": str(q.get("sleeve") or "TREND"),
            "close": round(float(q["close"]), 3),
            "lots": floor((capital / max_slots) / (float(q["close"]) * 100.0)) if float(q["close"]) > 0 else 0,
        }
        for q in act.get("queued_buys", [])
    ]
    sells = [
        {
            "symbol": str(q["symbol"]),
            "code": str(q["symbol"])[-6:],
            "name": held_names.get(str(q["symbol"]), str(q["symbol"])),
            "reason_zh": REASON_ZH.get(str(q.get("reason", "")), str(q.get("reason", ""))),
        }
        for q in act.get("queued_sells", [])
    ]
    idle_etfs = []
    for sym, w in ref.get("target_weights", {}).items():
        px = float((spot_map.get(sym) or {}).get("close") or 0.0)
        lots = floor((capital * float(w)) / (px * 100.0)) if px > 0 else 0
        idle_etfs.append({"code": sym[-6:], "name": ETF_META.get(sym, sym), "weight_pct": round(float(w) * 100.0, 0), "lots": lots})
    return {
        "ref_id": ref_id,
        "capital": capital,
        "max_slots": max_slots,
        "action_code": str(act["code"]),
        "latest_nav": round(float(ref["latest_nav"]), 4),
        "queued_buys": buys,
        "queued_sells": sells,
        "held_summary": [
            {
                "code": str(h["symbol"])[-6:],
                "name": str(h.get("name") or h["symbol"]),
                "sleeve": str(h.get("sleeve") or "TREND"),
                "ret_pct": round(float(h["unrealized_ret_pct"]), 2),
            }
            for h in held_raw[:4]
        ],
        "idle_etf_lots": idle_etfs,
    }


def _fmt_tier_lines(label: str, tier: dict[str, Any] | None) -> list[str]:
    if not tier:
        return []
    out = [f"**{label}**（净值 `{tier['latest_nav']:.4f}`）"]
    if tier["queued_buys"]:
        for b in tier["queued_buys"][:4]:
            slv_tag = "冰点" if b.get("sleeve") == "PANIC" else "趋势"
            out.append(f"- 明日买入({slv_tag}) `{b['code']}` {b['name']} `{b['lots']}`手 @≈¥{b['close']:.2f}")
    if tier["queued_sells"]:
        for s in tier["queued_sells"][:4]:
            out.append(f"- 明日卖出 `{s['code']}` {s['name']}（{s['reason_zh']}）")
    if not tier["queued_buys"] and not tier["queued_sells"]:
        if tier["held_summary"]:
            hs = "、".join(f"`{h['code']}`{h['name']}({h['ret_pct']:+.1f}%)" for h in tier["held_summary"])
            out.append(f"- 持有中：{hs}")
        elif tier["idle_etf_lots"]:
            es = " / ".join(f"{e['code']}{e['name']} {e['lots']}手" for e in tier["idle_etf_lots"])
            out.append(f"- 空窗期底仓：{es}")
        else:
            out.append("- 空窗期：持有现金")
    return out


def build_p63_signal_digest(snapshot: dict[str, Any]) -> dict[str, Any]:
    dt = str(snapshot["meta"]["latest_trade_date"])
    macro = snapshot["macro"]
    t_10k = _summarize_tier(snapshot, "P63_2_10K_CB70_G30", 10_000.0, 2)
    t_5k = _summarize_tier(snapshot, "P63_2_5K_CB70_G30", 5_000.0, 1)
    t_std8 = _summarize_tier(snapshot, "P63_2_STD8_B70_G30", 200_000.0, 8)
    t_std4 = _summarize_tier(snapshot, "P63_2_STD4_B70_G30", 200_000.0, 4)
    tiers = (t_10k, t_5k, t_std8, t_std4)
    has_action = any(bool(t and (t["queued_buys"] or t["queued_sells"])) for t in tiers)
    urgency = "action" if has_action else "idle"
    sch_lbl = "开" if macro["gate_bh_schmitt"] else "关"
    pn_lbl = "触发" if macro["panic_relay_trig"] else "待机"
    title = (
        f"【P63迟滞接力·{'信号' if has_action else '观察'}】{dt} Schmitt-BH:{sch_lbl}"
        f"（全市场宽度 {macro['latest_mkt_b20']*100:.1f}%）"
    )
    short_txt = f"P63 {dt} Schmitt-BH:{sch_lbl} 冰点:{pn_lbl} b20={macro['latest_mkt_b20']*100:.1f}%"
    ver = dt.replace("-", "")
    md_lines = [
        f"![P63迟滞接力日报]({P63_CHART_BASE_URL}?v={ver})",
        "",
        f"> **{dt}** ｜ Schmitt-BH:`{sch_lbl}` ｜ 冰点接力:`{pn_lbl}` ｜ 小盘宽度 `{macro['latest_sc_b20']*100:.1f}%` ｜ 全市场宽度 `{macro['latest_mkt_b20']*100:.1f}%`",
        "",
        *_fmt_tier_lines(f"P63_2 1万·2槽（{_pos_years_label(snapshot, 'P63_2_10K_CB70_G30')}）", t_10k),
        "",
        *_fmt_tier_lines(f"P63_2 5千·1槽（{_pos_years_label(snapshot, 'P63_2_5K_CB70_G30')}）", t_5k),
        "",
        *_fmt_tier_lines(f"P63_2 标准8槽（{_pos_years_label(snapshot, 'P63_2_STD8_B70_G30')}）", t_std8),
        "",
        *_fmt_tier_lines(f"P63_2 集中4槽（{_pos_years_label(snapshot, 'P63_2_STD4_B70_G30')}）", t_std4),
        "",
        f"直连看板（免VPN）：{DASHBOARD_P63_URL}  ｜  备用：{DASHBOARD_P63_CF_URL}",
    ]
    return {
        "signal_id": f"P63:{dt}:{urgency}",
        "latest_trade_date": dt,
        "urgency": urgency,
        "has_trade_action": has_action,
        "summary_title": title[:95],
        "summary_short": short_txt[:64],
        "summary_markdown": "\n".join(md_lines),
        "gate_bh_schmitt": bool(macro["gate_bh_schmitt"]),
        "gate_state_a": bool(macro["gate_state_a"]),
        "gate_bh_raw": bool(macro["gate_bh_raw"]),
        "panic_relay_trig": bool(macro["panic_relay_trig"]),
        "is_blackout": bool(macro["is_blackout"]),
        "mkt_b20": float(macro["latest_mkt_b20"]),
        "sc_b20": float(macro["latest_sc_b20"]),
        "small_10k_p63_2": t_10k,
        "small_5k_p63_2": t_5k,
        "standard_8s_p63_2": t_std8,
        "standard_4s_p63_2": t_std4,
    }


def main() -> None:
    t0 = time.monotonic()
    bars_path = M3_DATA_DIR / "m3_rolling_bars.parquet"
    fund_path = M3_DATA_DIR / "m3_fundamentals.parquet"
    ext_path = P48_DATA_DIR / "p48_fundamentals_ext.parquet"
    hist_path = DATA_DIR / "p63_history_frozen.json"
    state_path = DATA_DIR / "p63_forward_state.json"
    hist_kl_path = DATA_DIR / "p63_historical_klines.json"

    for req in (bars_path, fund_path, ext_path, hist_path, state_path, hist_kl_path):
        if not req.is_file():
            raise SystemExit(f"[update_p63] Required file missing: {req}")

    bars_df = pd.read_parquet(bars_path)
    bars_df["trade_date"] = pd.to_datetime(bars_df["trade_date"]).dt.date
    fund_df = pd.read_parquet(fund_path)
    ext_df = pd.read_parquet(ext_path)

    ext_map = {
        str(r.symbol): float(r.ocf_to_np)
        for r in ext_df.itertuples(index=False)
        if pd.notna(r.ocf_to_np) and np.isfinite(float(r.ocf_to_np))
    }

    hist = json.loads(hist_path.read_text(encoding="utf-8"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    hist_klines = json.loads(hist_kl_path.read_text(encoding="utf-8"))

    for _vid_st in (state.get("strategies") or {}).values():
        if isinstance(_vid_st.get("etf_held"), dict) and _vid_st["etf_held"]:
            _norm_eh: dict[str, dict[str, Any]] = {}
            for _k, _v in _vid_st["etf_held"].items():
                _nk = str(_k).strip()
                if not _nk.startswith("USHJ"):
                    _nk = f"USHJ{_nk[-6:]}"
                if _nk not in _norm_eh:
                    _norm_eh[_nk] = _v
                else:
                    print(
                        f"[update_p63] WARN: duplicate ETF key {_k} collides with {_nk} in state load; keeping {_nk}",
                        flush=True,
                    )
            _vid_st["etf_held"] = _norm_eh
        if isinstance(_vid_st.get("queued_etf_target"), dict) and _vid_st["queued_etf_target"]:
            _vid_st["queued_etf_target"] = {
                (str(_k).strip() if str(_k).strip().startswith("USHJ") else f"USHJ{str(_k).strip()[-6:]}"): _v
                for _k, _v in _vid_st["queued_etf_target"].items()
            }

    name_map = dict(zip(fund_df["symbol"].astype(str), fund_df["name"].astype(str), strict=False))
    all_bar_dates = sorted(bars_df["trade_date"].unique())
    latest_date_str = max(all_bar_dates).isoformat()

    raw_etf = _fetch_etf_series(latest_date_str)
    etf_latest_prices = _fetch_etf_raw_latest(latest_date_str)

    small_anchor_marks: dict[str, float] = {}
    small_anchor_dt = str(state["as_of_date"])
    for vid in SMALL_10K_STRATS + SMALL_5K_STRATS:
        for s, info in (state["strategies"][vid].get("etf_held") or {}).items():
            ns = str(s).strip()
            ns = ns if ns.startswith("USHJ") else f"USHJ{ns[-6:]}"
            small_anchor_marks[ns] = float(info["last_mark"])
        small_anchor_dt = min(small_anchor_dt, str(state["strategies"][vid]["as_of_date"]))
    etf_aligned_small = _align_etf_prices(raw_etf, small_anchor_marks, small_anchor_dt, fallback_latest_prices=etf_latest_prices)

    std_anchor_marks: dict[str, float] = {}
    std_anchor_dt = str(state["as_of_date"])
    for vid in STD_STRATS + ("P63_2_STD4_CASH",):
        for s, info in (state["strategies"][vid].get("etf_held") or {}).items():
            ns = str(s).strip()
            ns = ns if ns.startswith("USHJ") else f"USHJ{ns[-6:]}"
            std_anchor_marks[ns] = float(info["last_mark"])
        std_anchor_dt = min(std_anchor_dt, str(state["strategies"][vid]["as_of_date"]))
    etf_aligned_std = _align_etf_prices(raw_etf, std_anchor_marks, std_anchor_dt, fallback_latest_prices=etf_latest_prices)

    frozen_end = str(hist["meta"]["frozen_end_date"])
    combined_macro = list(hist["macro_history"])
    for mp in state.get("forward_macro_points", []):
        if mp[0] > frozen_end and not any(x[0] == mp[0] for x in combined_macro):
            combined_macro.append(mp)
    combined_macro.sort(key=lambda x: x[0])

    min_as_of = min(str(state["strategies"][v]["as_of_date"]) for v in ALL_SIM_STRATS)
    pending_dates = sorted(d.isoformat() for d in all_bar_dates if d.isoformat() > min_as_of)

    for d_str in pending_dates:
        lagging = [v for v in ALL_SIM_STRATS if str(state["strategies"][v]["as_of_date"]) < d_str]
        if not lagging:
            continue
        d_obj = date.fromisoformat(d_str)
        sub_bars = bars_df.loc[bars_df["trade_date"] <= d_obj]
        macro_before = [pt for pt in combined_macro if pt[0] < d_str]
        mp = _step_forward_day(
            d_str,
            sub_bars,
            fund_df,
            ext_map,
            etf_aligned_small,
            etf_aligned_std,
            state,
            macro_before,
            name_map,
            lagging,
        )
        if not any(x[0] == d_str for x in combined_macro):
            combined_macro.append(mp)
            state.setdefault("forward_macro_points", []).append(mp)
        print(
            f"[update_p63] Advanced {d_str} ({len(lagging)} strats): sc_b20={mp[1]*100:.1f}% mkt_b20={mp[2]*100:.1f}% schmitt={mp[6]} sa={mp[10]} bh={mp[11]} blk={mp[7]} panic={mp[8]}",
            flush=True,
        )
    if pending_dates:
        state["as_of_date"] = max(str(state["strategies"][v]["as_of_date"]) for v in ALL_SIM_STRATS)

    lm = combined_macro[-1]
    l_sc_b20 = float(lm[1]) if lm[1] is not None else 0.5
    l_mkt_b20 = float(lm[2]) if lm[2] is not None else 0.5
    l_idx = float(lm[3]) if lm[3] is not None else 1.0
    l_m20 = float(lm[4]) if lm[4] is not None else None
    l_m60 = float(lm[5]) if lm[5] is not None else None
    l_sch = bool(lm[6])
    l_blk = bool(lm[7])
    l_panic = bool(lm[8])
    l_ret = float(lm[9]) if len(lm) > 9 else 0.0
    l_sa = bool(lm[10]) if len(lm) > 10 else False
    l_bh = bool(lm[11]) if len(lm) > 11 else False

    if l_blk:
        status_text = "财报黑窗避雷期（1/15–31 或 4月），趋势腿强制空仓；冰点腿独立判断"
    elif l_sch:
        reason_tag = "State-A 多头" if l_sa else ("宽度交接 ≥50%" if l_bh else "Schmitt 迟滞维持")
        status_text = f"Schmitt-BH 趋势门控开启（{reason_tag}），OCF收益率×反追高×小盘持仓轮动"
    elif l_panic:
        status_text = f"趋势关闭且全市场宽度跌破 12%（{l_mkt_b20*100:.1f}%），单账户无缝接力 M3 冰点狙击"
    else:
        status_text = f"Schmitt-BH 关闭且未达 12% 冰点线（当前 {l_mkt_b20*100:.1f}%），空窗持有防守 ETF 底仓"

    live_kline_reqs: list[tuple[str, str, str | None, str]] = []
    all_fwd_closed: list[dict[str, Any]] = []
    strategies_view: dict[str, Any] = {}

    for vid in ALL_DISPLAY_STRATS:
        cfg = STRATEGY_CONFIGS[vid]
        h_s = hist["strategies"][vid]
        f_s = state["strategies"][vid]
        merged_curve = list(h_s["curve"]) + list(f_s.get("forward_nav_points", []))
        period_rets = _compute_period_returns(merged_curve)
        yearly_rets = _compute_yearly_returns(merged_curve)
        merged_trades = (list(h_s["trades"]) + list(f_s.get("forward_closed_trades", [])))[-150:]

        held = f_s.get("held", [])
        q_buy = f_s.get("queued_buys", [])
        q_sell = [{"symbol": str(h["symbol"]), "reason": str(h["queued_sell_reason"])} for h in held if h.get("queued_sell_reason")]
        etf_held = f_s.get("etf_held", {})
        w_tgt = SLEEVE_WEIGHTS[vid]
        has_panic_held = any(str(h.get("sleeve")) == "PANIC" for h in held)
        has_panic_buy = any(str(b.get("sleeve")) == "PANIC" for b in q_buy)

        if q_buy and q_sell:
            action_code = "ROTATE_P63_BASKET"
            action_label = f"触发换仓（卖 {len(q_sell)} / 买 {len(q_buy)}）"
            action_detail = "Schmitt-BH 趋势满足轮出与补位条件，次日开盘先卖后买整手轮动。"
        elif q_buy and has_panic_buy:
            action_code = "ENTER_P63_PANIC"
            action_label = f"触发 M3 冰点接力买入（{len(q_buy)}只）"
            action_detail = "全市场宽度 ≤12%，单账户无缝切入 M3 冰点狙击，待宽度 ≥60% 收割。"
        elif q_buy:
            action_code = "ENTER_P63_TREND"
            action_label = f"触发 Schmitt-BH 趋势买入（{len(q_buy)}只）"
            action_detail = f"迟滞宽度交接开启且存在空槽位，次日开盘按等权三因子整手买入（最少持有 {P63_MIN_HOLD} 日）。"
        elif q_sell and len(q_sell) >= len(held) and len(held) > 0:
            action_code = "EXIT_P63_POSITIONS"
            action_label = "触发清仓 · 切回防守"
            action_detail = "迟滞关门 / 冰点60%收割 / 止损证伪，次日开盘清仓并切回防守 ETF 底仓。"
        elif held:
            action_code = "HOLD_P63_BASKET"
            action_label = f"持有{'冰点接力' if has_panic_held else '趋势个股'}（{len(held)}只）"
            action_detail = (
                "冰点接力持仓中（不轮换，待全市场宽度 ≥60% 或 -18% 熔断退出）。"
                if has_panic_held
                else f"Schmitt-BH 趋势持有中（最小持有 {P63_MIN_HOLD} 日，盈利且站上 MA20 放宽 2x 排名缓冲，-18% 熔断）。"
            )
        else:
            action_code = "HOLD_DEFENSIVE"
            action_label = "空窗期 · 持有防守 ETF 底仓" if w_tgt else "空窗期 · 空仓持有现金"
            action_detail = status_text

        held_view = []
        for pos in held:
            sym = str(pos["symbol"])
            cur_px = float(pos.get("current_px") or pos["entry_px"])
            cost = float(pos.get("cost") or 0.0)
            sh = int(pos["shares"])
            ret_pct = ((cur_px * sh - cost) / cost * 100.0) if cost > 0 else 0.0
            kk = f"{sym}|{pos['entry_date']}|LIVE"
            live_kline_reqs.append((sym, pos["entry_date"], None, kk))
            held_view.append(
                {
                    "symbol": sym,
                    "name": name_map.get(sym, sym),
                    "sleeve": str(pos.get("sleeve") or "TREND"),
                    "entry_date": pos["entry_date"],
                    "entry_px": round(float(pos["entry_px"]), 3),
                    "current_px": round(cur_px, 3),
                    "shares": sh,
                    "hold_days": int(pos["hold_days"]),
                    "unrealized_ret_pct": round(ret_pct, 2),
                    "pub_date": str(pos.get("pub_date") or ""),
                    "entry_ep": float(pos.get("entry_ep", 0.0)),
                    "entry_ocf_yield": float(pos.get("entry_ocf_yield", 0.0)),
                    "entry_pv_corr": float(pos.get("entry_pv_corr", 0.0)),
                    "kline_key": kk,
                    "queued_sell_reason": pos.get("queued_sell_reason"),
                }
            )
        for ft in f_s.get("forward_closed_trades", []):
            all_fwd_closed.append(ft)
            kk = str(ft["kline_key"])
            ex_kl = hist_klines.get(kk)
            if ex_kl is None or _count_bars_after_date(ex_kl, str(ft["exit_date"])) < 12:
                live_kline_reqs.append((ft["symbol"], ft["entry_date"], ft["exit_date"], kk))
        for qb in q_buy:
            kk = f"{qb['symbol']}|{f_s['as_of_date']}|CAND"
            live_kline_reqs.append((qb["symbol"], f_s["as_of_date"], None, kk))

        etf_view = []
        nav_cur = merged_curve[-1][1] * float(cfg["initial_capital"])
        for s, w in w_tgt.items():
            info = etf_held.get(s) or {}
            q_sh = int(info.get("shares", 0))
            px = float(info.get("last_mark", 0.0))
            val = q_sh * px
            etf_view.append(
                {
                    "symbol": s,
                    "code": s[-6:],
                    "name": ETF_META.get(s, s),
                    "target_weight": w,
                    "shares": q_sh,
                    "value": round(val, 2),
                    "actual_weight": round(val / nav_cur, 4) if nav_cur > 0 else 0.0,
                }
            )

        yr_vals = list(yearly_rets.values())
        pos_yrs = sum(1 for v in yr_vals if v > 0)
        tot_yrs = len(yr_vals)
        yr_tag = f"{pos_yrs}/{tot_yrs}全正" if tot_yrs > 0 and pos_yrs == tot_yrs else f"{pos_yrs}/{tot_yrs}正"
        ref_cagr = (h_s.get("metrics") or {}).get("ref", {}).get("cagr_pct")
        badge_parts = [STRATEGY_BADGES[vid]]
        if tot_yrs > 0:
            badge_parts.append(yr_tag)
        if ref_cagr is not None:
            badge_parts.append(f"冻结Ref {float(ref_cagr):+.1f}%")

        strategies_view[vid] = {
            "id": vid,
            "group": cfg["group"],
            "is_relay": True,
            "title": STRATEGY_TITLES[vid],
            "badge": " · ".join(badge_parts),
            "description": h_s["description"],
            "benchmark_id": h_s["benchmark_id"],
            "cash_baseline_id": cfg["cash_baseline_id"],
            "target_weights": w_tgt,
            "release_date": RELEASE_DATE,
            "initial_capital": cfg["initial_capital"],
            "max_slots": cfg["max_slots"],
            "hold_rank": cfg["hold_rank"],
            "min_hold_days": P63_MIN_HOLD,
            "min_commission": cfg["min_commission"],
            "catastrophic_stop_pct": P63_STOP_PCT,
            "gate_open": l_sch or l_panic,
            "latest_nav": merged_curve[-1][1],
            "latest_daily_return": period_rets["d1"],
            "period_returns": period_rets,
            "metrics": h_s["metrics"],
            "yearly_ret_pct": yearly_rets,
            "action": {
                "code": action_code,
                "label": action_label,
                "detail": action_detail,
                "queued_buys": q_buy,
                "queued_sells": q_sell,
            },
            "held_stocks": held_view,
            "held_etfs": etf_view,
            "curve": merged_curve,
            "trades_total_count": int(h_s.get("trades_total_count", len(h_s["trades"]))) + len(f_s.get("forward_closed_trades", [])),
            "trades": merged_trades,
        }

    fresh_klines = _build_live_klines(bars_df, list(dict.fromkeys(live_kline_reqs)))
    hist_klines, archived_cnt = _archive_closed_trade_klines(hist_klines, fresh_klines, all_fwd_closed, min_post_exit_bars=12)
    closed_keys = {str(ft["kline_key"]) for ft in all_fwd_closed if ft.get("kline_key")}
    merged_klines = dict(hist_klines)
    for kk, bars in fresh_klines.items():
        if kk not in closed_keys or kk not in merged_klines:
            merged_klines[kk] = bars

    cash_baselines = {
        cid: list(hist["cash_baselines"][cid]) + list(state["strategies"][cid].get("forward_nav_points", []))
        for cid in ("P63_2_10K_CASH", "P63_2_5K_CASH", "P63_2_STD8_CASH", "P63_2_STD4_CASH")
    }
    fwd_dates = [str(pt[0]) for pt in state["strategies"]["P63_2_STD8_CASH"].get("forward_nav_points", [])]
    merged_benchmarks = _extend_benchmarks(hist["benchmarks"], etf_aligned_small, etf_aligned_std, fwd_dates)
    ths_key = hithink_get_api_key()
    stock_guardrails = _build_stock_guardrails(strategies_view, api_key=ths_key)

    snapshot = {
        "meta": {
            "schema_version": 1,
            "generated_at": datetime.now(BEIJING_TZ).isoformat(timespec="seconds"),
            "latest_trade_date": state["as_of_date"],
            "release_date": RELEASE_DATE,
            "frozen_backtest_end": frozen_end,
            "active_stock_count": len(fund_df),
            "corr_m3_std": float(hist["meta"].get("corr_m3_std", 0.42)),
            "corr_p48_std": float(hist["meta"].get("corr_p48_std", 0.34)),
            "corr_p59_std": float(hist["meta"].get("corr_p59_std", 0.74)),
            "corr_p61_std": float(hist["meta"].get("corr_p61_std", 0.86)),
            "corr_p62_std": float(hist["meta"].get("corr_p62_std", 0.95)),
            "phase_invariant": True,
            "data_sources": {
                "bars": "m3_rolling_bars_shared_readonly",
                "ext": "p48_fundamentals_ext_shared_readonly",
                "etfs": HITHINK_SOURCE_NAME if ths_key else "tencent_fqkline",
            },
        },
        "macro": {
            "latest_date": lm[0],
            "latest_sc_b20": l_sc_b20,
            "latest_mkt_b20": l_mkt_b20,
            "latest_sc_ew_idx": l_idx,
            "latest_sc_ew_ma20": l_m20,
            "latest_sc_ew_ma60": l_m60,
            "latest_sc_ew_ret_1d_pct": l_ret,
            "is_blackout": l_blk,
            "gate_bh_schmitt": l_sch,
            "gate_state_a": l_sa,
            "gate_bh_raw": l_bh,
            "panic_relay_trig": l_panic,
            "status_text": status_text,
            "history": combined_macro[-180:],
        },
        "selected_strategies": list(ALL_DISPLAY_STRATS),
        "strategy_groups": STRATEGY_GROUPS,
        "etf_latest_prices": etf_latest_prices,
        "cash_baselines": cash_baselines,
        "stock_guardrails": stock_guardrails,
        "strategies": strategies_view,
        "benchmarks": merged_benchmarks,
    }

    validate_p63_snapshot(snapshot)
    PUBLIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    snap_tmp = SNAPSHOT_OUT.with_suffix(".json.tmp")
    snap_tmp.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    snap_tmp.replace(SNAPSHOT_OUT)

    sig_digest = build_p63_signal_digest(snapshot)
    sig_tmp = SIGNAL_OUT.with_suffix(".json.tmp")
    sig_tmp.write_text(json.dumps(sig_digest, ensure_ascii=False, indent=2), encoding="utf-8")
    sig_tmp.replace(SIGNAL_OUT)

    kl_tmp = KLINES_OUT.with_suffix(".json.tmp")
    kl_tmp.write_text(json.dumps(merged_klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    kl_tmp.replace(KLINES_OUT)

    if archived_cnt > 0:
        hkl_tmp = hist_kl_path.with_suffix(".json.tmp")
        hkl_tmp.write_text(json.dumps(hist_klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        hkl_tmp.replace(hist_kl_path)

    state_tmp = state_path.with_suffix(".json.tmp")
    state_tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    state_tmp.replace(state_path)

    print(
        f"[update_p63] Done in {time.monotonic()-t0:.1f}s | latest={state['as_of_date']} | "
        f"schmitt={l_sch} sa={l_sa} bh={l_bh} panic={l_panic} blk={l_blk} | "
        f"snap={SNAPSHOT_OUT.stat().st_size/1e3:.0f}KB | "
        f"sig={SIGNAL_OUT.stat().st_size:.0f}B ({sig_digest['urgency']}) | "
        f"klines={KLINES_OUT.stat().st_size/1e6:.2f}MB ({len(merged_klines)} charts)",
        flush=True,
    )


if __name__ == "__main__":
    main()
