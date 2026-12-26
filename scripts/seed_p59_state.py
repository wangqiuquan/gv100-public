"""One-time local seeder exporting frozen Phase 59 Schmitt-bridge hysteresis rotation states and K-lines.

Produces compact cloud-ready files under ``apps/gv100-public/data/p59/`` WITHOUT
touching ``apps/gv100-public/data/m3/`` or ``apps/gv100-public/data/p48/``:
- p59_history_frozen.json      (2018-01-02..2026-12-07 curves, macro_history, trades, benchmarks, cash_baselines)
- p59_forward_state.json       (exact 2026-12-07 ending holdings/cash/ETF sleeve + Schmitt latch state)
- p59_historical_klines.json   (candlestick + MA20 windows for held + recent 60 closed trades per strategy)
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime, timedelta
from math import floor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parents[1]
ASTOCK_SRC = REPO_ROOT / "a_stock" / "src"
if str(ASTOCK_SRC) not in sys.path:
    sys.path.insert(0, str(ASTOCK_SRC))

from astock.strategies.phase12.evaluate import summarize_curve, summarize_trades
from astock.strategies.phase12.idle_sleeve import load_defensive_etfs
from astock.strategies.phase12.protocol import DEV_END, DEV_START, PANEL, REF_END, REF_START
from astock.strategies.phase14.idle_small_etf import load_small_etf_panel
from astock.strategies.phase17.panel import prepare as prepare_p17
from astock.strategies.phase19.audit import attach_causal_pos60
from astock.strategies.phase59.features import attach_phase59_features
from astock.strategies.phase59.idle_sim import simulate_p59_with_idle_etf
from astock.strategies.phase59.strategies import CORE_SPECS

DATA_DIR = APP_ROOT / "data" / "p59"
M3_DATA_DIR = APP_ROOT / "data" / "m3"
RELEASE_DATE = "2026-12-26"

STRAT_DEFS: list[dict[str, Any]] = [
    # 1万 · 2只 (默认推荐 P59_3 9年全正平滑版)
    {
        "id": "P59_3_10K_CB70_G30",
        "group": "small_10k",
        "spec_id": "P59_3_SMOOTH_MA5_10_PVCORR_EP",
        "panel": "small",
        "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30},
        "capital": 10_000.0,
        "slots": 2,
        "hold_rank": 15,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB70_G30",
        "cash_baseline_id": "P59_3_10K_CASH",
        "desc": "1万·2槽 平滑MA5/10桥接（2018-2026 9/9年全正）· 空窗 70%城投债+30%黄金",
    },
    {
        "id": "P59_1_10K_CB70_G30",
        "group": "small_10k",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "small",
        "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30},
        "capital": 10_000.0,
        "slots": 2,
        "hold_rank": 15,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB70_G30",
        "cash_baseline_id": "P59_1_10K_CASH",
        "desc": "1万·2槽 施密特MA10高复利版 · 空窗 70%城投债+30%黄金",
    },
    {
        "id": "P59_1_10K_CASH",
        "group": "small_10k",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "small",
        "weights": None,
        "capital": 10_000.0,
        "slots": 2,
        "hold_rank": 15,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": None,
        "cash_baseline_id": "P59_1_10K_CASH",
        "desc": "1万·2槽 施密特MA10 · 空窗 0% 纯现金基准",
    },
    # 5千 · 1只
    {
        "id": "P59_1_5K_CB70_G30",
        "group": "small_5k",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "small",
        "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30},
        "capital": 5_000.0,
        "slots": 1,
        "hold_rank": 8,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB70_G30",
        "cash_baseline_id": "P59_1_5K_CASH",
        "desc": "5千·1槽 施密特MA10 · 空窗 70%城投债+30%黄金",
    },
    {
        "id": "P59_1_5K_CB50_G25_N25",
        "group": "small_5k",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "small",
        "weights": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
        "capital": 5_000.0,
        "slots": 1,
        "hold_rank": 8,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB50_G25_N25",
        "cash_baseline_id": "P59_1_5K_CASH",
        "desc": "5千·1槽 施密特MA10 · 空窗 50%城投债+25%黄金+25%纳指",
    },
    {
        "id": "P59_1_5K_CASH",
        "group": "small_5k",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "small",
        "weights": None,
        "capital": 5_000.0,
        "slots": 1,
        "hold_rank": 8,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": None,
        "cash_baseline_id": "P59_1_5K_CASH",
        "desc": "5千·1槽 施密特MA10 · 空窗 0% 纯现金基准",
    },
    # 标准版 · 8只
    {
        "id": "P59_1_STD_B70_G30",
        "group": "standard",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "std",
        "weights": {"USHJ511010": 0.70, "USHJ518880": 0.30},
        "capital": 1_000_000.0,
        "slots": 8,
        "hold_rank": 35,
        "min_comm": 5.0,
        "afford_filter": False,
        "bench": "BENCH_BOND70_GOLD30",
        "cash_baseline_id": "P59_1_STD_CASH",
        "desc": "标准8槽 施密特MA10旗舰 · 空窗 70%国债+30%黄金",
    },
    {
        "id": "P59_1_STD_B50_G25_N25",
        "group": "standard",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "std",
        "weights": {"USHJ511010": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
        "capital": 1_000_000.0,
        "slots": 8,
        "hold_rank": 35,
        "min_comm": 5.0,
        "afford_filter": False,
        "bench": "BENCH_BOND50_GOLD25_NDX25",
        "cash_baseline_id": "P59_1_STD_CASH",
        "desc": "标准8槽 施密特MA10旗舰 · 空窗 50%国债+25%黄金+25%纳指",
    },
    {
        "id": "P59_1_STD_CASH",
        "group": "standard",
        "spec_id": "P59_1_SCHMITT_MA10_PVCORR_EP",
        "panel": "std",
        "weights": None,
        "capital": 1_000_000.0,
        "slots": 8,
        "hold_rank": 35,
        "min_comm": 5.0,
        "afford_filter": False,
        "bench": None,
        "cash_baseline_id": "P59_1_STD_CASH",
        "desc": "标准8槽 施密特MA10旗舰 · 空窗 0% 纯现金基准",
    },
]

BENCH_DEFS: dict[str, tuple[str, str, dict[str, float], float]] = {
    "BENCH_CB70_G30": ("纯 70%城投债(511220) + 30%黄金(518880)", "small", {"511220": 0.70, "518880": 0.30}, 0.0),
    "BENCH_CB50_G25_N25": ("纯 50%城投债 + 25%黄金 + 25%纳指", "small", {"511220": 0.50, "518880": 0.25, "513100": 0.25}, 0.0),
    "BENCH_BOND70_GOLD30": ("纯 70%国债(511010) + 30%黄金(518880)", "std", {"USHJ511010": 0.70, "USHJ518880": 0.30}, 5.0),
    "BENCH_BOND50_GOLD25_NDX25": ("纯 50%国债 + 25%黄金 + 25%纳指", "std", {"USHJ511010": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25}, 5.0),
}


def _build_bench_curve(
    etfs: dict[str, Any],
    dates: np.ndarray,
    i_start: int,
    i_end: int,
    weights: dict[str, float],
    capital: float,
    min_comm: float,
    slip: float = 0.001,
) -> tuple[list[list[Any]], dict[str, Any]]:
    cash = float(capital)
    held: dict[str, int] = {}
    mark: dict[str, float] = {}
    daily: list[dict[str, Any]] = []
    for i in range(i_start, i_end + 1):
        d = dates[i]
        if i == i_start:
            for sym, w in weights.items():
                if etfs["valid"][sym][i]:
                    px_b = float(etfs["op"][sym][i]) * (1.0 + slip)
                    q = 100 * floor((capital * w) / (100.0 * px_b))
                    while q > 0 and (q * px_b + max(min_comm, 0.0001 * q * px_b)) > cash:
                        q -= 100
                    if q > 0:
                        n = q * px_b
                        cash -= n + max(min_comm, 0.0001 * n)
                        held[sym] = q
                        mark[sym] = float(etfs["op"][sym][i])
        nav = cash
        for sym, q in held.items():
            cl = float(etfs["cl"][sym][i])
            if np.isfinite(cl) and cl > 0:
                mark[sym] = cl
            nav += q * mark.get(sym, 0.0)
        daily.append({"trade_date": d, "nav": nav, "n_held": len(held), "gross_exposure": 1.0})
    curve = [[r["trade_date"].isoformat(), round(r["nav"] / capital, 6)] for r in daily]
    end_state = {
        "cash": round(cash, 4),
        "held": {s: {"shares": int(q), "last_mark": round(float(mark.get(s, 0.0)), 6)} for s, q in held.items()},
    }
    return curve, end_state


def _yearly_nav_returns(daily: list[dict[str, Any]], years: list[int]) -> dict[str, float]:
    out: dict[str, float] = {}
    if not daily:
        return {str(y): 0.0 for y in years}
    prev = float(daily[0]["nav"])
    for y in years:
        y_rows = [r for r in daily if r["trade_date"].year == y]
        if not y_rows:
            out[str(y)] = 0.0
            continue
        end_nav = float(y_rows[-1]["nav"])
        out[str(y)] = round((end_nav / prev - 1.0) * 100.0, 2) if prev > 0 else 0.0
        prev = end_nav
    return out


def _compute_schmitt_latches(p: Any, end_idx: int) -> dict[str, bool]:
    """Replay the exact 1-bit Schmitt state machine latches through end_idx."""
    blk = np.asarray(p.is_csrc_blackout, dtype=bool)
    idx = np.asarray(p.sc_ew_idx, dtype=np.float64)
    m5 = np.asarray(p.sc_ew_ma5, dtype=np.float64)
    m10 = np.asarray(p.sc_ew_ma10, dtype=np.float64)
    m20 = np.asarray(p.sc_ew_ma20, dtype=np.float64)
    m60 = np.asarray(p.sc_ew_ma60, dtype=np.float64)
    b20 = np.asarray(p.sc_b20, dtype=np.float64)
    bmin = np.asarray(p.sc_b20_min20, dtype=np.float64)

    h1_b_on = False
    h5_b_on = False
    for t in range(end_idx + 1):
        if blk[t]:
            h1_b_on = False
            h5_b_on = False
            continue
        sa = np.isfinite(m20[t]) and np.isfinite(m60[t]) and (m20[t] >= m60[t])
        if sa:
            h1_b_on = False
            h5_b_on = False
            continue
        if h1_b_on:
            h1_b_on = bool(
                (np.isfinite(m10[t]) and np.isfinite(idx[t]) and idx[t] >= m10[t])
                or (np.isfinite(b20[t]) and b20[t] >= 0.35)
            )
        else:
            if (
                np.isfinite(bmin[t])
                and np.isfinite(b20[t])
                and np.isfinite(m5[t])
                and np.isfinite(idx[t])
                and bmin[t] <= 0.18
                and b20[t] >= 0.25
                and idx[t] >= m5[t]
            ):
                h1_b_on = True
        if h5_b_on:
            h5_b_on = bool(
                (np.isfinite(m5[t]) and np.isfinite(m10[t]) and m5[t] >= m10[t])
                or (np.isfinite(m20[t]) and np.isfinite(idx[t]) and idx[t] >= m20[t])
            )
        else:
            if (
                np.isfinite(bmin[t])
                and np.isfinite(b20[t])
                and np.isfinite(m5[t])
                and np.isfinite(m10[t])
                and bmin[t] <= 0.18
                and b20[t] >= 0.30
                and m5[t] >= m10[t]
            ):
                h5_b_on = True
    return {"h1_b_on": bool(h1_b_on), "h5_b_on": bool(h5_b_on)}


def _build_historical_klines(
    trades_for_kline: list[dict[str, Any]],
    live_entries: list[tuple[str, date]],
) -> dict[str, list[list[Any]]]:
    syms = sorted({str(t["symbol"]) for t in trades_for_kline} | {s for s, _ in live_entries})
    if not syms:
        return {}
    min_dt = min(
        [date.fromisoformat(t["entry_date"]) for t in trades_for_kline] + [d for _, d in live_entries]
    ) - timedelta(days=95)
    max_dt = REF_END + timedelta(days=5)

    panel = pd.read_parquet(
        PANEL,
        columns=["symbol", "trade_date", "hfq_open", "hfq_high", "hfq_low", "hfq_close", "volume", "tradestatus", "adjust_factor"],
        filters=[("symbol", "in", syms), ("trade_date", ">=", min_dt), ("trade_date", "<=", max_dt)],
    )
    panel["trade_date"] = pd.to_datetime(panel["trade_date"]).dt.date
    sym_frames: dict[str, pd.DataFrame] = {}
    for sym, grp in panel.groupby("symbol", sort=False):
        sdf = grp.sort_values("trade_date").loc[grp["tradestatus"] == 1].reset_index(drop=True)
        sdf["ma20_hfq"] = pd.to_numeric(sdf["hfq_close"], errors="coerce").rolling(20, min_periods=1).mean()
        sym_frames[str(sym)] = sdf

    klines: dict[str, list[list[Any]]] = {}

    def _build_one(sym: str, entry_dt: date, exit_dt: date | None, key: str) -> None:
        sdf = sym_frames.get(sym)
        if sdf is None or sdf.empty:
            return
        dates_arr = sdf["trade_date"].tolist()
        e_idx = next((idx for idx, d in enumerate(dates_arr) if d >= entry_dt), None)
        if e_idx is None:
            return
        if exit_dt is not None:
            x_idx = next((idx for idx, d in enumerate(dates_arr) if d >= exit_dt), len(dates_arr) - 1)
            win_lo = max(0, e_idx - 20)
            win_hi = min(len(dates_arr) - 1, x_idx + 12)
        else:
            win_lo = max(0, e_idx - 25)
            win_hi = len(dates_arr) - 1
        entry_fac = float(sdf.loc[e_idx, "adjust_factor"])
        if not np.isfinite(entry_fac) or entry_fac <= 0.0:
            entry_fac = 1.0
        rows_out = []
        for idx in range(win_lo, win_hi + 1):
            r = sdf.iloc[idx]
            rows_out.append(
                [
                    r["trade_date"].isoformat(),
                    round(float(r["hfq_open"]) / entry_fac, 3),
                    round(float(r["hfq_high"]) / entry_fac, 3),
                    round(float(r["hfq_low"]) / entry_fac, 3),
                    round(float(r["hfq_close"]) / entry_fac, 3),
                    round(float(r["volume"])) if np.isfinite(r["volume"]) else 0,
                    round(float(r["ma20_hfq"]) / entry_fac, 3) if np.isfinite(r["ma20_hfq"]) else None,
                ]
            )
        klines[key] = rows_out

    for t in trades_for_kline:
        kk = t["kline_key"]
        if kk not in klines:
            _build_one(str(t["symbol"]), date.fromisoformat(t["entry_date"]), date.fromisoformat(t["exit_date"]), kk)
    for sym, e_dt in live_entries:
        kk = f"{sym}|{e_dt.isoformat()}|LIVE"
        if kk not in klines:
            _build_one(sym, e_dt, None, kk)
    return klines


def _normalize_etf_sym(sym: str) -> str:
    s = str(sym).strip()
    return s if s.startswith("USHJ") else f"USHJ{s[-6:]}"


def _normalize_end_state_etf_held(end_state: dict[str, Any]) -> dict[str, Any]:
    eh = end_state.get("etf_held")
    if isinstance(eh, dict) and eh:
        end_state["etf_held"] = {_normalize_etf_sym(k): v for k, v in eh.items()}
    qe = end_state.get("queued_etf_target")
    if isinstance(qe, dict) and qe:
        end_state["queued_etf_target"] = {_normalize_etf_sym(k): v for k, v in qe.items()}
    return end_state


def main() -> None:
    t0 = time.monotonic()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    m3_fund = pd.read_parquet(M3_DATA_DIR / "m3_fundamentals.parquet", columns=["symbol", "name"])
    name_map = dict(zip(m3_fund["symbol"].astype(str), m3_fund["name"].astype(str), strict=False))

    print(f"[seed_p59] Loading panel through {REF_END}...", flush=True)
    p = prepare_p17(REF_END)
    attach_causal_pos60(p)
    attach_phase59_features(p)

    small_etfs, _ = load_small_etf_panel(p.dates, REF_END)
    std_etfs = load_defensive_etfs(p.dates, REF_END)
    panels = {"small": small_etfs, "std": std_etfs}

    dev_s, dev_e = p.start, int(p.dates.searchsorted(DEV_END, side="right") - 1)
    ref_s, ref_e = int(p.dates.searchsorted(REF_START)), int(p.dates.searchsorted(REF_END, side="right") - 1)
    full_s, full_e = p.start, ref_e
    full_years = list(range(DEV_START.year, REF_END.year + 1))

    # Build rank cache once per spec_id (shared across variants & tiers)
    rank_cache: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}

    def _cached_rank(spec_id: str) -> Any:
        spec = CORE_SPECS[spec_id]

        def fn(panel_obj: Any, t: int) -> tuple[np.ndarray, np.ndarray]:
            k = (spec_id, t)
            if k not in rank_cache:
                rank_cache[k] = spec.rank_day_fn(panel_obj, t)
            return rank_cache[k]

        return fn

    def _format_trade(t: dict[str, Any]) -> dict[str, Any]:
        sym = str(t["symbol"])
        return {
            "symbol": sym,
            "name": name_map.get(sym, sym),
            "pub_date": str(t.get("pub_date") or ""),
            "signal_date": t["signal_date"].isoformat(),
            "entry_date": t["entry_date"].isoformat(),
            "exit_date": t["exit_date"].isoformat(),
            "entry_px": round(float(t["entry_px"]), 3),
            "exit_px": round(float(t["exit_px"]), 3),
            "hold_days": int(t["hold_days"]),
            "net_ret_pct": round(float(t["net_ret"]) * 100.0, 2),
            "net_pnl": round(float(t["net_pnl"]), 2),
            "reason": str(t["reason"]),
            "kline_key": f"{sym}|{t['entry_date'].isoformat()}|{t['exit_date'].isoformat()}",
        }

    def _run_suite(spec_id: str, etf_p: Any, weights: dict[str, float] | None, cap: float, slots: int, hold_rank: int, min_comm: float, afford: bool) -> dict[str, Any]:
        spec = CORE_SPECS[spec_id]
        r_fn = _cached_rank(spec_id)
        common = {
            "market_gate_fn": spec.market_gate_fn,
            "rank_day_fn": r_fn,
            "min_hold_days": spec.min_hold_days,
            "hold_rank": hold_rank,
            "win_keep_ma20": spec.win_keep_ma20,
            "capital": cap,
            "max_slots": slots,
            "min_commission": min_comm,
            "afford_filter": afford,
            "stop_pct": spec.stop_pct,
        }
        r_full = simulate_p59_with_idle_etf(p, etf_p, weights, slip=0.001, start_idx=full_s, end_idx=full_e, capture_end_state=True, **common)
        r_dev = simulate_p59_with_idle_etf(p, etf_p, weights, slip=0.001, start_idx=dev_s, end_idx=dev_e, **common)
        r_ref = simulate_p59_with_idle_etf(p, etf_p, weights, slip=0.001, start_idx=ref_s, end_idx=ref_e, **common)
        r_2x = simulate_p59_with_idle_etf(p, etf_p, weights, slip=0.002, start_idx=full_s, end_idx=full_e, **common)
        return {"full": r_full, "dev": r_dev, "ref": r_ref, "2x": r_2x}

    strat_histories: dict[str, Any] = {}
    forward_states: dict[str, Any] = {}
    cash_baselines: dict[str, list[list[Any]]] = {}
    all_trades_for_kline: list[dict[str, Any]] = []
    all_live_for_kline: list[tuple[str, date]] = []

    for v in STRAT_DEFS:
        vid = v["id"]
        etf_p = panels[v["panel"]] if v["weights"] is not None else None
        cap = float(v["capital"])
        res = _run_suite(v["spec_id"], etf_p, v["weights"], cap, v["slots"], v["hold_rank"], v["min_comm"], v["afford_filter"])
        r_full, r_dev, r_ref, r_2x = res["full"], res["dev"], res["ref"], res["2x"]

        cf = summarize_curve(r_full["daily"], capital=cap)
        cd = summarize_curve(r_dev["daily"], capital=cap)
        cr = summarize_curve(r_ref["daily"], capital=cap)
        c2 = summarize_curve(r_2x["daily"], capital=cap)
        mf = summarize_trades(r_full["closed"], capital=cap)
        md = summarize_trades(r_dev["closed"], capital=cap)
        mr = summarize_trades(r_ref["closed"], capital=cap)

        trades_fmt = [_format_trade(t) for t in r_full["closed"]]
        trades_kept = trades_fmt[-150:]
        all_trades_for_kline.extend(trades_kept[-60:])
        for hs in r_full["end_state"]["held"]:
            all_live_for_kline.append((hs["symbol"], date.fromisoformat(hs["entry_date"])))

        curve_pts = [[r["trade_date"].isoformat(), round(r["nav"] / cap, 6)] for r in r_full["daily"]]
        if v["weights"] is None:
            cash_baselines[vid] = curve_pts

        strat_histories[vid] = {
            "id": vid,
            "group": v["group"],
            "spec_id": v["spec_id"],
            "description": v["desc"],
            "benchmark_id": v["bench"],
            "cash_baseline_id": v["cash_baseline_id"],
            "target_weights": v["weights"] or {},
            "release_date": RELEASE_DATE,
            "initial_capital": cap,
            "max_slots": v["slots"],
            "hold_rank": v["hold_rank"],
            "min_commission": v["min_comm"],
            "catastrophic_stop_pct": 0.18,
            "min_hold_days": 10,
            "curve": curve_pts,
            "trades_total_count": len(trades_fmt),
            "trades": trades_kept,
            "yearly_ret_pct": _yearly_nav_returns(r_full["daily"], full_years),
            "metrics": {
                "full": {
                    "cagr_pct": round(float(cf["cagr_pct"]), 2),
                    "mdd_pct": round(float(cf["mdd_pct"]), 2),
                    "sharpe": round(float(cf["sharpe"]), 2),
                    "calmar": round(float(cf.get("calmar", 0.0)), 2),
                    "slip_2x_cagr_pct": round(float(c2["cagr_pct"]), 2),
                    "idle_ratio_pct": round(sum(1 for r in r_full["daily"] if r["n_held"] == 0) / max(1, len(r_full["daily"])) * 100.0, 1),
                },
                "dev": {
                    "cagr_pct": round(float(cd["cagr_pct"]), 2),
                    "mdd_pct": round(float(cd["mdd_pct"]), 2),
                    "sharpe": round(float(cd["sharpe"]), 2),
                },
                "ref": {
                    "cagr_pct": round(float(cr["cagr_pct"]), 2),
                    "mdd_pct": round(float(cr["mdd_pct"]), 2),
                    "sharpe": round(float(cr["sharpe"]), 2),
                },
                "trades_full": {
                    "round_trips": int(mf["round_trips"]),
                    "win_rate_pct": round(float(mf["win_rate_pct"]), 2),
                    "payoff_ratio": round(float(mf["payoff_ratio"]), 2),
                    "profit_factor": round(float(mf["profit_factor"]), 2),
                    "mean_ret_pct": round(float(mf["mean_trade_ret_pct"]), 2),
                },
                "trades_dev": {
                    "round_trips": int(md["round_trips"]),
                    "win_rate_pct": round(float(md["win_rate_pct"]), 2),
                    "payoff_ratio": round(float(md["payoff_ratio"]), 2),
                    "profit_factor": round(float(md["profit_factor"]), 2),
                },
                "trades_ref": {
                    "round_trips": int(mr["round_trips"]),
                    "win_rate_pct": round(float(mr["win_rate_pct"]), 2),
                    "payoff_ratio": round(float(mr["payoff_ratio"]), 2),
                    "profit_factor": round(float(mr["profit_factor"]), 2),
                },
            },
        }
        forward_states[vid] = _normalize_end_state_etf_held(r_full["end_state"])
        print(
            f"[seed_p59] {vid:24s} FULL {cf['cagr_pct']:+6.2f}% / MDD {cf['mdd_pct']:6.2f}% / Sh {cf['sharpe']:.2f} "
            f"| REF {cr['cagr_pct']:+6.2f}% | DEV {cd['cagr_pct']:+6.2f}% | N={mf['round_trips']} WR={mf['win_rate_pct']:.1f}% PF={mf['profit_factor']:.2f} "
            f"| held={len(r_full['end_state']['held'])} etf={len(r_full['end_state']['etf_held'])}",
            flush=True,
        )

    # Extra pure-cash baseline for P59_3_10K_CB70_G30 (not a separate displayed card)
    r_p59_3_cash = simulate_p59_with_idle_etf(
        p,
        None,
        None,
        market_gate_fn=CORE_SPECS["P59_3_SMOOTH_MA5_10_PVCORR_EP"].market_gate_fn,
        rank_day_fn=_cached_rank("P59_3_SMOOTH_MA5_10_PVCORR_EP"),
        min_hold_days=10,
        hold_rank=15,
        win_keep_ma20=True,
        capital=10_000.0,
        max_slots=2,
        min_commission=0.0,
        afford_filter=True,
        stop_pct=0.18,
        slip=0.001,
        start_idx=full_s,
        end_idx=full_e,
        capture_end_state=True,
    )
    cf_3c = summarize_curve(r_p59_3_cash["daily"], capital=10_000.0)
    cash_baselines["P59_3_10K_CASH"] = [[r["trade_date"].isoformat(), round(r["nav"] / 10_000.0, 6)] for r in r_p59_3_cash["daily"]]
    forward_states["P59_3_10K_CASH"] = _normalize_end_state_etf_held(r_p59_3_cash["end_state"])
    print(f"[seed_p59] {'P59_3_10K_CASH':24s} FULL {cf_3c['cagr_pct']:+6.2f}% / MDD {cf_3c['mdd_pct']:6.2f}% / Sh {cf_3c['sharpe']:.2f} (cash baseline)", flush=True)

    # Benchmarks
    benchmarks: dict[str, Any] = {}
    bench_end_states: dict[str, Any] = {}
    for bid, (desc, pan_k, bw, bmin) in BENCH_DEFS.items():
        b_cap = 10_000.0 if pan_k == "small" else 1_000_000.0
        b_curve, b_end = _build_bench_curve(panels[pan_k], p.dates, full_s, full_e, bw, b_cap, bmin)
        benchmarks[bid] = {"id": bid, "description": desc, "weights": bw, "initial_capital": b_cap, "curve": b_curve}
        bench_end_states[bid] = b_end

    # Macro history (compact from full_s..full_e)
    sc_idx = np.asarray(p.sc_ew_idx, dtype=np.float64)
    sc_ret = np.zeros(len(sc_idx), dtype=np.float64)
    sc_ret[1:] = np.where(sc_idx[:-1] > 0, (sc_idx[1:] / sc_idx[:-1] - 1.0) * 100.0, 0.0)
    macro_history: list[list[Any]] = []
    def _r(arr: Any, idx_i: int, digits: int = 4) -> float | None:
        v = float(arr[idx_i])
        return round(v, digits) if np.isfinite(v) else None

    for i in range(full_s, full_e + 1):
        macro_history.append(
            [
                p.dates[i].isoformat(),
                _r(p.sc_b20, i, 4),
                _r(p.sc_b20_min20, i, 4),
                _r(p.sc_ew_idx, i, 5),
                _r(p.sc_ew_ma5, i, 5),
                _r(p.sc_ew_ma10, i, 5),
                _r(p.sc_ew_ma20, i, 5),
                _r(p.sc_ew_ma60, i, 5),
                1 if bool(p.gate_h1_schmitt_ma10[i]) else 0,
                1 if bool(p.gate_h5_smooth_ma5_10[i]) else 0,
                1 if bool(p.is_csrc_blackout[i]) else 0,
                round(float(sc_ret[i]), 3),
            ]
        )

    schmitt_state = _compute_schmitt_latches(p, full_e)

    # Save frozen history
    hist_obj = {
        "meta": {
            "frozen_end_date": p.dates[full_e].isoformat(),
            "release_date": RELEASE_DATE,
            "seeded_at": datetime.now().isoformat(timespec="seconds"),
            "dev_range": [DEV_START.isoformat(), DEV_END.isoformat()],
            "ref_range": [REF_START.isoformat(), REF_END.isoformat()],
            "corr_m3_std": 0.08,
            "corr_p48_std": 0.31,
            "phase_invariant": True,
        },
        "macro_history": macro_history,
        "cash_baselines": cash_baselines,
        "benchmarks": benchmarks,
        "strategies": strat_histories,
    }
    hist_path = DATA_DIR / "p59_history_frozen.json"
    hist_path.write_text(json.dumps(hist_obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Save forward state
    fwd_obj = {
        "as_of_date": p.dates[full_e].isoformat(),
        "release_date": RELEASE_DATE,
        "schmitt_state": schmitt_state,
        "strategies": forward_states,
        "benchmarks": bench_end_states,
    }
    fwd_path = DATA_DIR / "p59_forward_state.json"
    fwd_path.write_text(json.dumps(fwd_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    # Build historical K-lines
    print(f"[seed_p59] Building historical K-lines ({len(all_trades_for_kline)} trade refs, {len(all_live_for_kline)} live)...", flush=True)
    klines = _build_historical_klines(all_trades_for_kline, all_live_for_kline)
    kl_path = DATA_DIR / "p59_historical_klines.json"
    kl_path.write_text(json.dumps(klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    print(
        f"[seed_p59] DONE in {time.monotonic() - t0:.1f}s | "
        f"history={hist_path.stat().st_size/1e6:.2f}MB | "
        f"state={fwd_path.stat().st_size/1e3:.1f}KB | "
        f"klines={kl_path.stat().st_size/1e6:.2f}MB ({len(klines)} keys) | "
        f"schmitt_state={schmitt_state}",
        flush=True,
    )


if __name__ == "__main__":
    main()
