"""One-time local seeder exporting frozen Phase 63 (P63_2) Schmitt Breadth-Handoff + M3 Relay states and K-lines.

Produces compact cloud-ready files under ``apps/gv100-public/data/p63/`` WITHOUT
touching ``data/m3/``, ``data/p48/``, ``data/p59/``, or ``data/p61/``:
- p63_history_frozen.json
- p63_forward_state.json
- p63_historical_klines.json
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
from astock.strategies.phase12.strategies import CORE_SPECS as P12_CORE_SPECS
from astock.strategies.phase14.idle_small_etf import load_small_etf_panel
from astock.strategies.phase17.panel import prepare as prepare_p17
from astock.strategies.phase19.audit import attach_causal_pos60
from astock.strategies.phase61.idle_sim import simulate_p61_with_idle_etf
from astock.strategies.phase63.features import attach_phase63_features
from astock.strategies.phase63.strategies import CORE_SPECS as P63_CORE_SPECS

DATA_DIR = APP_ROOT / "data" / "p63"
M3_DATA_DIR = APP_ROOT / "data" / "m3"
RELEASE_DATE = "2026-12-26"
SPEC_ID = "P63_2_OCFY_PVCORR_SCHMITT_M3"

STRAT_DEFS: list[dict[str, Any]] = [
    # 1万 · 2只
    {
        "id": "P63_2_10K_CB70_G30",
        "group": "small_10k",
        "spec_id": SPEC_ID,
        "panel": "small",
        "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30},
        "capital": 10_000.0,
        "slots": 2,
        "hold_rank": 15,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB70_G30",
        "cash_baseline_id": "P63_2_10K_CASH",
        "desc": "1万·2槽 OCF收益率×反追高 Schmitt迟滞接力（9/9年全正）· 空窗 70%城投债+30%黄金",
    },
    {
        "id": "P63_2_10K_CB50_G25_N25",
        "group": "small_10k",
        "spec_id": SPEC_ID,
        "panel": "small",
        "weights": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
        "capital": 10_000.0,
        "slots": 2,
        "hold_rank": 15,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB50_G25_N25",
        "cash_baseline_id": "P63_2_10K_CASH",
        "desc": "1万·2槽 OCF收益率×反追高 Schmitt迟滞接力 · 空窗 50%城投债+25%黄金+25%纳指",
    },
    {
        "id": "P63_2_10K_CASH",
        "group": "small_10k",
        "spec_id": SPEC_ID,
        "panel": "small",
        "weights": None,
        "capital": 10_000.0,
        "slots": 2,
        "hold_rank": 15,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": None,
        "cash_baseline_id": "P63_2_10K_CASH",
        "desc": "1万·2槽 OCF收益率×反追高 Schmitt迟滞接力 · 空窗 0% 纯现金基准",
    },
    # 5千 · 1只
    {
        "id": "P63_2_5K_CB70_G30",
        "group": "small_5k",
        "spec_id": SPEC_ID,
        "panel": "small",
        "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30},
        "capital": 5_000.0,
        "slots": 1,
        "hold_rank": 8,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB70_G30",
        "cash_baseline_id": "P63_2_5K_CASH",
        "desc": "5千·1槽 OCF收益率×反追高 Schmitt迟滞接力（9/9年全正）· 空窗 70%城投债+30%黄金",
    },
    {
        "id": "P63_2_5K_CB50_G25_N25",
        "group": "small_5k",
        "spec_id": SPEC_ID,
        "panel": "small",
        "weights": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
        "capital": 5_000.0,
        "slots": 1,
        "hold_rank": 8,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": "BENCH_CB50_G25_N25",
        "cash_baseline_id": "P63_2_5K_CASH",
        "desc": "5千·1槽 OCF收益率×反追高 Schmitt迟滞接力 · 空窗 50%城投债+25%黄金+25%纳指",
    },
    {
        "id": "P63_2_5K_CASH",
        "group": "small_5k",
        "spec_id": SPEC_ID,
        "panel": "small",
        "weights": None,
        "capital": 5_000.0,
        "slots": 1,
        "hold_rank": 8,
        "min_comm": 0.0,
        "afford_filter": True,
        "bench": None,
        "cash_baseline_id": "P63_2_5K_CASH",
        "desc": "5千·1槽 OCF收益率×反追高 Schmitt迟滞接力 · 空窗 0% 纯现金基准",
    },
    # 标准版 · 8只 & 集中4只
    {
        "id": "P63_2_STD8_B70_G30",
        "group": "standard",
        "spec_id": SPEC_ID,
        "panel": "std",
        "weights": {"USHJ511010": 0.70, "USHJ518880": 0.30},
        "capital": 1_000_000.0,
        "slots": 8,
        "hold_rank": 35,
        "min_comm": 5.0,
        "afford_filter": False,
        "bench": "BENCH_BOND70_GOLD30",
        "cash_baseline_id": "P63_2_STD8_CASH",
        "desc": "标准8槽 Schmitt迟滞接力（9/9年全正）· 空窗 70%国债+30%黄金",
    },
    {
        "id": "P63_2_STD4_B70_G30",
        "group": "standard",
        "spec_id": SPEC_ID,
        "panel": "std",
        "weights": {"USHJ511010": 0.70, "USHJ518880": 0.30},
        "capital": 1_000_000.0,
        "slots": 4,
        "hold_rank": 20,
        "min_comm": 5.0,
        "afford_filter": False,
        "bench": "BENCH_BOND70_GOLD30",
        "cash_baseline_id": "P63_2_STD4_CASH",
        "desc": "标准集中4槽 Schmitt迟滞接力（9/9年全正）· 空窗 70%国债+30%黄金",
    },
    {
        "id": "P63_2_STD8_CASH",
        "group": "standard",
        "spec_id": SPEC_ID,
        "panel": "std",
        "weights": None,
        "capital": 1_000_000.0,
        "slots": 8,
        "hold_rank": 35,
        "min_comm": 5.0,
        "afford_filter": False,
        "bench": None,
        "cash_baseline_id": "P63_2_STD8_CASH",
        "desc": "标准8槽 Schmitt迟滞接力 · 空窗 0% 纯现金基准",
    },
]

BENCH_DEFS: dict[str, tuple[str, str, dict[str, float], float]] = {
    "BENCH_CB70_G30": ("纯 70%城投债(511220) + 30%黄金(518880)", "small", {"511220": 0.70, "518880": 0.30}, 0.0),
    "BENCH_CB50_G25_N25": ("纯 50%城投债 + 25%黄金 + 25%纳指", "small", {"511220": 0.50, "518880": 0.25, "513100": 0.25}, 0.0),
    "BENCH_BOND70_GOLD30": ("纯 70%国债(511010) + 30%黄金(518880)", "std", {"USHJ511010": 0.70, "USHJ518880": 0.30}, 5.0),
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
        avail_keys = list(etfs["op"].keys())
        by_code = {k[-6:]: k for k in avail_keys}
        if i == i_start:
            for raw_sym, w in weights.items():
                sym = raw_sym if raw_sym in etfs["op"] else by_code.get(raw_sym[-6:], raw_sym)
                if sym in etfs["valid"] and etfs["valid"][sym][i]:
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


def _build_historical_klines(
    trades_for_kline: list[dict[str, Any]],
    live_for_kline: list[tuple[str, str]],
) -> dict[str, list[list[Any]]]:
    if not trades_for_kline and not live_for_kline:
        return {}
    df = pd.read_parquet(
        PANEL,
        columns=["symbol", "trade_date", "open", "high", "low", "close", "volume", "hfq_close"],
    )
    df["symbol"] = df["symbol"].astype(str)
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
    needed_syms = {t["symbol"] for t in trades_for_kline} | {s for s, _ in live_for_kline}
    df = df.loc[df["symbol"].isin(needed_syms)].sort_values(["symbol", "trade_date"])

    by_sym: dict[str, pd.DataFrame] = {}
    for sym, grp in df.groupby("symbol", sort=False):
        g = grp.reset_index(drop=True)
        g["ma20"] = g["close"].rolling(20, min_periods=5).mean()
        by_sym[str(sym)] = g

    out: dict[str, list[list[Any]]] = {}
    for t in trades_for_kline:
        sym = t["symbol"]
        kkey = t["kline_key"]
        if kkey in out or sym not in by_sym:
            continue
        g = by_sym[sym]
        d0 = date.fromisoformat(t["entry_date"]) - timedelta(days=90)
        d1 = date.fromisoformat(t["exit_date"]) + timedelta(days=30)
        sub = g.loc[(g["trade_date"] >= d0) & (g["trade_date"] <= d1)]
        if sub.empty:
            continue
        out[kkey] = [
            [
                r.trade_date.isoformat(),
                round(float(r.open), 3),
                round(float(r.high), 3),
                round(float(r.low), 3),
                round(float(r.close), 3),
                round(float(r.volume), 1),
                round(float(r.ma20), 3) if np.isfinite(r.ma20) else None,
            ]
            for r in sub.itertuples(index=False)
        ]

    for sym, entry_d in live_for_kline:
        kkey = f"LIVE:{sym}:{entry_d}"
        if kkey in out or sym not in by_sym:
            continue
        g = by_sym[sym]
        d0 = date.fromisoformat(entry_d) - timedelta(days=120)
        sub = g.loc[g["trade_date"] >= d0]
        if sub.empty:
            continue
        out[kkey] = [
            [
                r.trade_date.isoformat(),
                round(float(r.open), 3),
                round(float(r.high), 3),
                round(float(r.low), 3),
                round(float(r.close), 3),
                round(float(r.volume), 1),
                round(float(r.ma20), 3) if np.isfinite(r.ma20) else None,
            ]
            for r in sub.itertuples(index=False)
        ]
    return out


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


def _load_symbol_names() -> dict[str, str]:
    fp = M3_DATA_DIR / "m3_fundamentals.parquet"
    if not fp.is_file():
        return {}
    df = pd.read_parquet(fp, columns=["symbol", "name"])
    return {str(r.symbol): str(r.name) for r in df.itertuples(index=False)}


def main() -> None:
    t0 = time.monotonic()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[seed_p63] Loading Phase 17 panel through {REF_END}...", flush=True)
    p = prepare_p17(REF_END)
    attach_causal_pos60(p)
    attach_phase63_features(p)

    full_s = int(p.start)
    full_e = len(p.dates) - 1
    dev_e = int(p.dates.searchsorted(DEV_END, side="right") - 1)
    ref_s = int(p.dates.searchsorted(REF_START))
    years = list(range(DEV_START.year, REF_END.year + 1))

    print("[seed_p63] Loading defensive ETF panels (std + small)...", flush=True)
    etfs_std = load_defensive_etfs(p.dates, REF_END)
    etfs_small, _ = load_small_etf_panel(p.dates, REF_END)
    panels = {"std": etfs_std, "small": etfs_small}

    names = _load_symbol_names()
    rank_cache: dict[tuple[str, int], tuple[np.ndarray, np.ndarray]] = {}

    def _cached_rank(key: str, fn: Any) -> Any:
        def _w(pnl: Any, t: int) -> tuple[np.ndarray, np.ndarray]:
            ck = (key, t)
            hit = rank_cache.get(ck)
            if hit is not None:
                return hit
            val = fn(pnl, t)
            rank_cache[ck] = val
            return val

        return _w

    m3_panic_fn = _cached_rank("M3_PANIC", P12_CORE_SPECS["M3_PANIC_QUALITY_BASKET"].rank_day_fn)
    spec_main = P63_CORE_SPECS[SPEC_ID]
    tr_fn_cached = _cached_rank(spec_main.exp_id, spec_main.trend_rank_fn)

    strat_histories: dict[str, Any] = {}
    forward_states: dict[str, Any] = {}
    cash_baselines: dict[str, list[list[Any]]] = {}
    all_trades_for_kline: list[dict[str, Any]] = []
    all_live_for_kline: list[tuple[str, str]] = []

    def _run_one(sdef: dict[str, Any], *, slip: float = 0.001, capture: bool = False) -> dict[str, Any]:
        return simulate_p61_with_idle_etf(
            p,
            panels[sdef["panel"]] if sdef["weights"] else None,
            sdef["weights"],
            trend_gate_arr=p.gate_bh_schmitt,
            trend_rank_fn=tr_fn_cached,
            panic_rank_fn=m3_panic_fn,
            enable_panic_relay=True,
            panic_enter_b20=spec_main.panic_enter_b20,
            panic_harvest_b20=spec_main.panic_harvest_b20,
            min_hold_days=spec_main.min_hold_days,
            hold_rank=int(sdef["hold_rank"]),
            win_keep_ma20=spec_main.win_keep_ma20,
            capital=float(sdef["capital"]),
            max_slots=int(sdef["slots"]),
            min_commission=float(sdef["min_comm"]),
            afford_filter=bool(sdef["afford_filter"]),
            stop_pct=spec_main.stop_pct,
            slip=slip,
            start_idx=full_s,
            end_idx=full_e,
            capture_end_state=capture,
        )

    for sdef in STRAT_DEFS:
        vid = sdef["id"]
        cap = float(sdef["capital"])
        r_full = _run_one(sdef, slip=0.001, capture=True)
        r_2x = _run_one(sdef, slip=0.002, capture=False)

        daily_full = r_full["daily"]
        daily_dev = [r for r in daily_full if r["trade_date"] <= p.dates[dev_e]]
        daily_ref = [r for r in daily_full if r["trade_date"] >= p.dates[ref_s]]
        closed_full = r_full["closed"]
        closed_dev = [t for t in closed_full if t["exit_date"] <= p.dates[dev_e]]
        closed_ref = [t for t in closed_full if t["exit_date"] >= p.dates[ref_s]]

        cf = summarize_curve(daily_full, capital=cap)
        c2x = summarize_curve(r_2x["daily"], capital=cap)
        cd = summarize_curve(daily_dev, capital=cap)
        cr = summarize_curve(daily_ref, capital=float(daily_ref[0]["nav"])) if daily_ref else {"cagr_pct": 0.0, "mdd_pct": 0.0, "sharpe": 0.0}
        mf = summarize_trades(closed_full, capital=cap)
        md = summarize_trades(closed_dev, capital=cap)
        mr = summarize_trades(closed_ref, capital=float(daily_ref[0]["nav"]) if daily_ref else cap)

        curve = [[r["trade_date"].isoformat(), round(r["nav"] / cap, 6)] for r in daily_full]
        if sdef["weights"] is None:
            cash_baselines[vid] = [[r[0], r[1]] for r in curve]

        trades_compact = []
        for tr in closed_full:
            ed = tr["entry_date"].isoformat()
            xd = tr["exit_date"].isoformat()
            kkey = f"{tr['symbol']}:{ed}:{xd}"
            trades_compact.append(
                {
                    "symbol": tr["symbol"],
                    "name": names.get(tr["symbol"], tr["symbol"]),
                    "sleeve": tr.get("sleeve", "TREND"),
                    "pub_date": str(tr.get("pub_date", "")),
                    "signal_date": tr["signal_date"].isoformat() if hasattr(tr.get("signal_date"), "isoformat") else str(tr.get("signal_date", "")),
                    "entry_date": ed,
                    "exit_date": xd,
                    "entry_px": round(float(tr["entry_px"]), 4),
                    "exit_px": round(float(tr["exit_px"]), 4),
                    "hold_days": int(tr["hold_days"]),
                    "net_ret_pct": round(float(tr["net_ret"]) * 100.0, 2),
                    "net_pnl": round(float(tr["net_pnl"]), 2),
                    "reason": str(tr["reason"]),
                    "kline_key": kkey,
                }
            )

        all_trades_for_kline.extend(trades_compact[-60:])
        for h in r_full["end_state"]["held"]:
            all_live_for_kline.append((h["symbol"], h["entry_date"]))

        calmar = (float(cf["cagr_pct"]) / abs(float(cf["mdd_pct"]))) if float(cf["mdd_pct"]) < -0.01 else 0.0
        strat_histories[vid] = {
            "id": vid,
            "group": sdef["group"],
            "spec_id": sdef["spec_id"],
            "is_relay": True,
            "description": sdef["desc"],
            "benchmark_id": sdef["bench"],
            "cash_baseline_id": sdef["cash_baseline_id"],
            "target_weights": sdef["weights"] or {},
            "initial_capital": cap,
            "max_slots": int(sdef["slots"]),
            "hold_rank": int(sdef["hold_rank"]),
            "min_hold_days": int(spec_main.min_hold_days),
            "min_commission": float(sdef["min_comm"]),
            "catastrophic_stop_pct": float(spec_main.stop_pct * 100.0),
            "curve": curve,
            "trades_total_count": len(trades_compact),
            "trades": trades_compact[-150:],
            "yearly_ret_pct": _yearly_nav_returns(daily_full, years),
            "metrics": {
                "full": {
                    "cagr_pct": round(float(cf["cagr_pct"]), 2),
                    "mdd_pct": round(float(cf["mdd_pct"]), 2),
                    "sharpe": round(float(cf["sharpe"]), 2),
                    "calmar": round(calmar, 2),
                    "slip_2x_cagr_pct": round(float(c2x["cagr_pct"]), 2),
                    "idle_ratio_pct": round(sum(1 for r in daily_full if r["n_held"] == 0) / max(1, len(daily_full)) * 100.0, 1),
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
            f"[seed_p63] {vid:24s} FULL {cf['cagr_pct']:+6.2f}% / MDD {cf['mdd_pct']:6.2f}% / Sh {cf['sharpe']:.2f} "
            f"| REF {cr['cagr_pct']:+6.2f}% | DEV {cd['cagr_pct']:+6.2f}% | N={mf['round_trips']} WR={mf['win_rate_pct']:.1f}% PF={mf['profit_factor']:.2f} "
            f"| held={len(r_full['end_state']['held'])} etf={len(r_full['end_state']['etf_held'])}",
            flush=True,
        )

    # Hidden pure-cash baseline for STD_4S
    r_ex = simulate_p61_with_idle_etf(
        p,
        None,
        None,
        trend_gate_arr=p.gate_bh_schmitt,
        trend_rank_fn=tr_fn_cached,
        panic_rank_fn=m3_panic_fn,
        enable_panic_relay=True,
        panic_enter_b20=spec_main.panic_enter_b20,
        panic_harvest_b20=spec_main.panic_harvest_b20,
        min_hold_days=spec_main.min_hold_days,
        hold_rank=20,
        win_keep_ma20=spec_main.win_keep_ma20,
        capital=1_000_000.0,
        max_slots=4,
        min_commission=5.0,
        afford_filter=False,
        stop_pct=spec_main.stop_pct,
        slip=0.001,
        start_idx=full_s,
        end_idx=full_e,
        capture_end_state=True,
    )
    cf_e = summarize_curve(r_ex["daily"], capital=1_000_000.0)
    cash_baselines["P63_2_STD4_CASH"] = [[r["trade_date"].isoformat(), round(r["nav"] / 1_000_000.0, 6)] for r in r_ex["daily"]]
    forward_states["P63_2_STD4_CASH"] = _normalize_end_state_etf_held(r_ex["end_state"])
    print(f"[seed_p63] {'P63_2_STD4_CASH':24s} FULL {cf_e['cagr_pct']:+6.2f}% / MDD {cf_e['mdd_pct']:6.2f}% / Sh {cf_e['sharpe']:.2f} (cash baseline)", flush=True)

    # Benchmarks
    benchmarks: dict[str, Any] = {}
    bench_end_states: dict[str, Any] = {}
    for bid, (desc, pan_k, bw, bmin) in BENCH_DEFS.items():
        b_cap = 10_000.0 if pan_k == "small" else 1_000_000.0
        b_curve, b_end = _build_bench_curve(panels[pan_k], p.dates, full_s, full_e, bw, b_cap, bmin)
        benchmarks[bid] = {"id": bid, "description": desc, "weights": bw, "initial_capital": b_cap, "curve": b_curve}
        bench_end_states[bid] = b_end

    # Macro history:
    # [date, sc_b20, mkt_b20, sc_ew_idx, sc_ew_ma20, sc_ew_ma60, gate_bh_schmitt, is_blackout, panic_on, sc_ew_ret_1d_pct, gate_state_a, gate_bh_raw]
    sc_idx = np.asarray(p.sc_ew_idx, dtype=np.float64)
    sc_ret = np.zeros(len(sc_idx), dtype=np.float64)
    sc_ret[1:] = np.where(sc_idx[:-1] > 0, (sc_idx[1:] / sc_idx[:-1] - 1.0) * 100.0, 0.0)
    mkt_b20_arr = np.asarray(p.pct_above_ma20, dtype=np.float64)

    def _r(arr: Any, idx_i: int, digits: int = 4) -> float | None:
        v = float(arr[idx_i])
        return round(v, digits) if np.isfinite(v) else None

    macro_history: list[list[Any]] = []
    for i in range(full_s, full_e + 1):
        g_sch = bool(p.gate_bh_schmitt[i])
        g_sa = bool(p.gate_state_a[i])
        g_bh = bool(p.gate_breadth_handoff[i])
        mb = float(mkt_b20_arr[i])
        panic_trig = 1 if (not g_sch and np.isfinite(mb) and mb <= 0.12) else 0
        macro_history.append(
            [
                p.dates[i].isoformat(),
                _r(p.sc_b20, i, 4),
                _r(mkt_b20_arr, i, 4),
                _r(p.sc_ew_idx, i, 5),
                _r(p.sc_ew_ma20, i, 5),
                _r(p.sc_ew_ma60, i, 5),
                1 if g_sch else 0,
                1 if bool(p.is_csrc_blackout[i]) else 0,
                panic_trig,
                round(float(sc_ret[i]), 3),
                1 if g_sa else 0,
                1 if g_bh else 0,
            ]
        )

    end_bh_schmitt_on = bool(p.gate_bh_schmitt[full_e])
    hist_obj = {
        "meta": {
            "frozen_end_date": p.dates[full_e].isoformat(),
            "release_date": RELEASE_DATE,
            "seeded_at": datetime.now().isoformat(timespec="seconds"),
            "dev_range": [DEV_START.isoformat(), DEV_END.isoformat()],
            "ref_range": [REF_START.isoformat(), REF_END.isoformat()],
            "corr_m3_std": 0.42,
            "corr_p48_std": 0.34,
            "corr_p59_std": 0.74,
            "corr_p61_std": 0.86,
            "corr_p62_std": 0.95,
            "phase_invariant": True,
        },
        "macro_history": macro_history,
        "cash_baselines": cash_baselines,
        "benchmarks": benchmarks,
        "strategies": strat_histories,
    }
    hist_path = DATA_DIR / "p63_history_frozen.json"
    hist_path.write_text(json.dumps(hist_obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    fwd_obj = {
        "as_of_date": p.dates[full_e].isoformat(),
        "release_date": RELEASE_DATE,
        "bh_schmitt_on": end_bh_schmitt_on,
        "strategies": forward_states,
        "benchmarks": bench_end_states,
    }
    fwd_path = DATA_DIR / "p63_forward_state.json"
    fwd_path.write_text(json.dumps(fwd_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[seed_p63] Building historical K-lines ({len(all_trades_for_kline)} trade refs, {len(all_live_for_kline)} live)...", flush=True)
    klines = _build_historical_klines(all_trades_for_kline, all_live_for_kline)
    kl_path = DATA_DIR / "p63_historical_klines.json"
    kl_path.write_text(json.dumps(klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    print(
        f"[seed_p63] DONE in {time.monotonic() - t0:.1f}s | bh_schmitt_on={end_bh_schmitt_on} | "
        f"history={hist_path.stat().st_size/1e6:.2f}MB | "
        f"state={fwd_path.stat().st_size/1e3:.1f}KB | "
        f"klines={kl_path.stat().st_size/1e6:.2f}MB ({len(klines)} keys)",
        flush=True,
    )


if __name__ == "__main__":
    main()
