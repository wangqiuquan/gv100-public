"""Additive local seeder exporting frozen Phase 14B S14_1B (5k K=1 & 10k K=2) strategies.

Adds 6 small-capital strategies WITHOUT touching the 3 existing standard 10-slot M3
strategies (or M3_CASH_0) in ``apps/gv100-public/data/m3/``:
- S14_5K_CASH, S14_5K_CB70_G30, S14_5K_CB50_G25_N25
- S14_10K_CASH, S14_10K_CB70_G30, S14_10K_CB50_G25_N25
Plus 2 small-capital pure-ETF benchmarks:
- BENCH_CB70_G30 (70% 511220 + 30% 518880)
- BENCH_CB50_G25_N25 (50% 511220 + 25% 518880 + 25% 513100)
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date
from math import floor
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parents[1]
ASTOCK_SRC = REPO_ROOT / "a_stock" / "src"
if str(ASTOCK_SRC) not in sys.path:
    sys.path.insert(0, str(ASTOCK_SRC))

from astock.strategies.phase11.strategies import _base_ok_row, _cs_pct, _safe, _sort_desc_tiebreak  # noqa: E402
from astock.strategies.phase12.engine import BasketConfig  # noqa: E402
from astock.strategies.phase12.evaluate import (  # noqa: E402
    summarize_campaigns,
    summarize_curve,
    summarize_trades,
)
from astock.strategies.phase12.panel import prepare  # noqa: E402
from astock.strategies.phase12.protocol import DEV_END, DEV_START, PANEL, REF_END, REF_START  # noqa: E402
from astock.strategies.phase12.strategies import BasketStrategySpec  # noqa: E402
from astock.strategies.phase13.fees import make_fee_fn  # noqa: E402
from astock.strategies.phase14.engine import simulate_small_slot  # noqa: E402
from astock.strategies.phase14.idle_small_etf import load_small_etf_panel  # noqa: E402

DATA_DIR = APP_ROOT / "data" / "m3"
RELEASE_DATE = "2026-12-21"
FEE_W25 = make_fee_fn(0.00025, min_commission=0.0)
SLIP = 0.001

SMALL_DEFS: list[dict[str, Any]] = [
    {"id": "S14_5K_CASH", "capital": 5_000.0, "slots": 1, "bench": None, "weights": {}, "desc": "5,000元 1槽冰点防雷弹性版 · 空窗期 0% 现金"},
    {"id": "S14_5K_CB70_G30", "capital": 5_000.0, "slots": 1, "bench": "BENCH_CB70_G30", "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30}, "desc": "5,000元 1槽冰点防雷弹性版 · 空窗期 70%城投债(511220)+30%黄金(518880)"},
    {"id": "S14_5K_CB50_G25_N25", "capital": 5_000.0, "slots": 1, "bench": "BENCH_CB50_G25_N25", "weights": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25}, "desc": "5,000元 1槽冰点防雷弹性版 · 空窗期 50%城投债+25%黄金+25%纳指"},
    {"id": "S14_10K_CASH", "capital": 10_000.0, "slots": 2, "bench": None, "weights": {}, "desc": "10,000元 2槽冰点防雷弹性版 · 空窗期 0% 现金"},
    {"id": "S14_10K_CB70_G30", "capital": 10_000.0, "slots": 2, "bench": "BENCH_CB70_G30", "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30}, "desc": "10,000元 2槽冰点防雷弹性版 · 空窗期 70%城投债(511220)+30%黄金(518880)"},
    {"id": "S14_10K_CB50_G25_N25", "capital": 10_000.0, "slots": 2, "bench": "BENCH_CB50_G25_N25", "weights": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25}, "desc": "10,000元 2槽冰点防雷弹性版 · 空窗期 50%城投债+25%黄金+25%纳指"},
]

BENCH_DEFS: dict[str, tuple[str, dict[str, float]]] = {
    "BENCH_CB70_G30": ("纯 70%城投债(511220) + 30%黄金(518880)", {"511220": 0.70, "518880": 0.30}),
    "BENCH_CB50_G25_N25": ("纯 50%城投债 + 25%黄金 + 25%纳指", {"511220": 0.50, "518880": 0.25, "513100": 0.25}),
}


def _make_s14_1b() -> BasketStrategySpec:
    def gate(p: Any, t: int) -> bool:
        b = float(p.pct_above_ma20[t])
        if np.isfinite(b) and b <= 0.12:
            return True
        lo_t = max(0, t - 2)
        win = p.pct_above_ma20[lo_t : t + 1]
        win_fin = win[np.isfinite(win)]
        if len(win_fin) > 0 and float(np.min(win_fin)) <= 0.10:
            return float(p.ew_ret_1d[t]) > 0.0
        return False

    def block_entry(p: Any, t: int) -> bool:
        b = float(p.pct_above_ma20[t])
        return np.isfinite(b) and b >= 0.60

    def rank(p: Any, t: int) -> tuple[np.ndarray, np.ndarray]:
        m = (
            _base_ok_row(p, t)
            & (p.cap[t] >= 50.0)
            & (p.adv[t] >= 30e6)
            & np.isfinite(p.ann_np[t]) & (p.ann_np[t] >= 2.0)
            & np.isfinite(p.ann_rev[t]) & (p.ann_rev[t] >= 10.0)
            & np.isfinite(p.ocf[t]) & (p.ocf[t] > 0.0)
            & np.isfinite(p.pit_ep[t]) & (p.pit_ep[t] >= 0.04)
            & np.isfinite(p.roe_avg[t])
            & np.isfinite(p.dist_ma20[t]) & (p.dist_ma20[t] <= -0.08)
            & (~p.wyckoff_dist_warn[t])
            & np.isfinite(p.ret_1d[t]) & (p.ret_1d[t] > -0.05)
        )
        idxs = np.flatnonzero(m)
        if len(idxs) == 0:
            return np.empty(0, dtype=np.int32), np.empty(0, dtype=np.float64)
        score = (
            0.40 * _cs_pct(p.pit_ep[t, idxs], True)
            + 0.30 * _cs_pct(p.roe_avg[t, idxs], True)
            + 0.30 * _cs_pct(-p.dist_ma20[t, idxs], True)
        )
        return _sort_desc_tiebreak(p, idxs, score)

    def exit_fn(p: Any, t: int, _j: int, _pos: dict[str, Any]) -> str | None:
        b = float(p.pct_above_ma20[t])
        return "BREADTH_NORM" if (np.isfinite(b) and b >= 0.60) else None

    def cond(p: Any, t: int, j: int) -> dict[str, Any]:
        return {
            "pct_above_ma20": round(float(p.pct_above_ma20[t]), 4) if np.isfinite(p.pct_above_ma20[t]) else None,
            "pit_ep": _safe(p.pit_ep, t, j),
            "roe_avg": _safe(p.roe_avg, t, j),
            "dist_ma20": _safe(p.dist_ma20, t, j),
        }

    return BasketStrategySpec(
        exp_id="S14_1B_FORTRESS_ELASTIC",
        family="S14_1B_FORTRESS_ELASTIC",
        is_core=True,
        parent_id="S14_1B_FORTRESS_ELASTIC",
        description="冰点防雷弹性版（>=50亿/净利>=2亿/营收>=10亿/EP>=4%/-20%熔断）",
        cfg=BasketConfig(max_slots=1, catastrophic_stop_pct=0.20, max_hold_days=35, min_hold_days=3),
        market_gate_fn=gate,
        rank_day_fn=rank,
        thesis_exit_fn=exit_fn,
        block_entry_when_thesis_exit_fn=block_entry,
        condition_fn=cond,
    )


def _fetch_names_missing(symbols: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not symbols:
        return out
    headers = {"User-Agent": "Mozilla/5.0"}
    with httpx.Client(timeout=12.0, headers=headers) as client:
        for i in range(0, len(symbols), 80):
            batch = symbols[i : i + 80]
            q_str = ",".join(s.replace(".", "").lower() for s in batch)
            try:
                r = client.get(f"https://qt.gtimg.cn/q={q_str}")
                r.raise_for_status()
                for line in r.text.splitlines():
                    if '="' not in line:
                        continue
                    lhs, rhs = line.strip().split('="', 1)
                    tc = lhs[2:].lower()
                    sym = f"{tc[:2]}.{tc[2:]}"
                    parts = rhs.rstrip('";').split("~")
                    if len(parts) > 2 and parts[1].strip():
                        out[sym] = parts[1].strip()
            except Exception:
                pass
    return out


def _etf_fee(notional: float) -> float:
    return (notional * 0.0001) if notional > 0.0 else 0.0


def _build_overlay_curve(
    stock_daily: list[dict[str, Any]],
    etfs: dict[str, Any],
    dates: np.ndarray,
    weights_raw: dict[str, float],
    capital: float,
    slip: float = SLIP,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build exact linked daily equity series + ending 2026-12-07 ETF holdings."""
    dt_map = {d: idx for idx, d in enumerate(dates)}
    # Normalize "USHJ511220" -> "511220"
    w_map = {k[-6:]: v for k, v in weights_raw.items()}
    equity = float(capital)
    held: dict[str, int] = {}
    etf_cash = 0.0
    mark: dict[str, float] = {}
    prev_stock_nav = float(capital)
    prev_idle = False
    daily_out: list[dict[str, Any]] = []
    etf_pnl = 0.0

    for rec in stock_daily:
        d = rec["trade_date"]
        idx = dt_map[d]
        is_idle = rec["n_held"] == 0
        if is_idle and not prev_idle:
            etf_cash = equity
            held.clear()
            for code, w in w_map.items():
                if w > 0 and code in etfs["valid"] and etfs["valid"][code][idx]:
                    px_b = etfs["op"][code][idx] * (1.0 + slip)
                    q = 100 * floor((equity * w) / (100.0 * px_b))
                    while q > 0 and (q * px_b + _etf_fee(q * px_b)) > etf_cash:
                        q -= 100
                    if q > 0:
                        notional = q * px_b
                        etf_cash -= notional + _etf_fee(notional)
                        held[code] = q
                        mark[code] = float(etfs["op"][code][idx])
        elif not is_idle and prev_idle:
            proceeds = etf_cash
            for code, q in held.items():
                px_s = (etfs["op"][code][idx] if etfs["valid"][code][idx] else mark.get(code, 0.0)) * (1.0 - slip)
                notional = q * px_s
                proceeds += notional - _etf_fee(notional)
            etf_pnl += proceeds - equity
            equity = proceeds
            held.clear()
            etf_cash = 0.0

        if is_idle:
            eod_etf = 0.0
            for code, q in held.items():
                if np.isfinite(etfs["cl"][code][idx]) and etfs["cl"][code][idx] > 0:
                    mark[code] = float(etfs["cl"][code][idx])
                eod_etf += q * mark.get(code, 0.0)
            equity = etf_cash + eod_etf
        else:
            if prev_stock_nav > 0:
                equity *= rec["nav"] / prev_stock_nav

        daily_out.append({"trade_date": d, "nav": equity, "cash": etf_cash if is_idle else rec["cash"], "n_held": rec["n_held"], "gross_exposure": rec["gross_exposure"]})
        prev_stock_nav = rec["nav"]
        prev_idle = is_idle

    if held:
        # Final mark-to-market unrealized
        eod_val = sum(q * mark.get(c, 0.0) for c, q in held.items())
        etf_held_ushj = {f"USHJ{c}": int(q) for c, q in held.items()}
        etf_mark_ushj = {f"USHJ{c}": round(float(mark.get(c, 0.0)), 4) for c in w_map if c in mark}
        # Fill mark for any target missing from held
        for c in w_map:
            key = f"USHJ{c}"
            if key not in etf_mark_ushj and np.isfinite(etfs["cl"][c][-1]):
                etf_mark_ushj[key] = round(float(etfs["cl"][c][-1]), 4)
        ending_cash = etf_cash
        end_etf_pnl = etf_pnl
    else:
        etf_held_ushj = {}
        etf_mark_ushj = {f"USHJ{c}": round(float(etfs["cl"][c][-1]), 4) for c in w_map if np.isfinite(etfs["cl"][c][-1])}
        ending_cash = float(stock_daily[-1]["cash"])
        end_etf_pnl = etf_pnl

    return daily_out, {"etf_held": etf_held_ushj, "etf_last_mark": etf_mark_ushj, "cash": ending_cash, "etf_pnl": round(end_etf_pnl, 2)}


def _build_bench_curve(etfs: dict[str, Any], dates: np.ndarray, start_idx: int, end_idx: int, weights: dict[str, float]) -> tuple[list[list[Any]], dict[str, Any]]:
    nav = 1.0
    curve: list[list[Any]] = []
    navs: list[float] = []
    prev_i: int | None = None
    for i in range(start_idx, end_idx + 1):
        if prev_i is not None:
            ret = 0.0
            for code, w in weights.items():
                p0 = etfs["cl"][code][prev_i]
                p1 = etfs["cl"][code][i]
                if np.isfinite(p0) and np.isfinite(p1) and p0 > 0 and p1 > 0:
                    ret += w * (p1 / p0 - 1.0)
            nav *= 1.0 + ret
        curve.append([dates[i].isoformat(), round(nav, 5)])
        navs.append(nav)
        prev_i = i
    arr = np.array(navs, dtype=np.float64)
    years = max(1e-6, len(arr) / 243.0)
    cagr = (arr[-1] / arr[0]) ** (1.0 / years) - 1.0
    mdd = float(np.min(arr / np.maximum.accumulate(arr) - 1.0))
    rets = np.diff(arr) / np.maximum(arr[:-1], 1e-8)
    sharpe = float(rets.mean() / rets.std() * np.sqrt(243.0)) if rets.std() > 0 else 0.0
    return curve, {"cagr_pct": round(cagr * 100.0, 2), "mdd_pct": round(mdd * 100.0, 2), "sharpe": round(sharpe, 2)}


def _yearly_ret_pct(daily: list[dict[str, Any]], capital: float) -> dict[str, float]:
    out: dict[str, float] = {}
    prev_nav = float(capital)
    by_yr: dict[int, float] = {}
    for rec in daily:
        by_yr[rec["trade_date"].year] = float(rec["nav"])
    for yr in sorted(by_yr):
        end_nav = by_yr[yr]
        out[str(yr)] = round((end_nav / prev_nav - 1.0) * 100.0, 2) if prev_nav > 0 else 0.0
        prev_nav = end_nav
    return out


def _extract_missing_klines(reqs: list[tuple[str, str, str, str]], existing: dict[str, Any]) -> dict[str, list[list[Any]]]:
    needed = [r for r in reqs if r[3] not in existing]
    if not needed:
        return {}
    sym_set = {r[0] for r in needed}
    cols = ["symbol", "trade_date", "hfq_open", "hfq_high", "hfq_low", "hfq_close", "volume", "adjust_factor"]
    frames: dict[str, list[pd.DataFrame]] = {s: [] for s in sym_set}
    pf = pq.ParquetFile(PANEL)
    for b in pf.iter_batches(batch_size=131072, columns=cols, use_threads=False):
        df = b.to_pandas()
        sub = df.loc[df["symbol"].astype(str).isin(sym_set)]
        if not sub.empty:
            for sym, g in sub.groupby("symbol", sort=False):
                frames[str(sym)].append(g)

    sym_dfs: dict[str, pd.DataFrame] = {}
    for sym, parts in frames.items():
        if not parts:
            continue
        sdf = pd.concat(parts, ignore_index=True)
        sdf["trade_date"] = pd.to_datetime(sdf["trade_date"]).dt.date
        sdf = sdf.sort_values("trade_date").drop_duplicates("trade_date", keep="last").reset_index(drop=True)
        sdf["ma20_hfq"] = pd.to_numeric(sdf["hfq_close"], errors="coerce").rolling(20, min_periods=1).mean()
        sym_dfs[sym] = sdf

    out: dict[str, list[list[Any]]] = {}
    for sym, entry_dt, exit_dt, key in needed:
        sdf = sym_dfs.get(sym)
        if sdf is None or sdf.empty:
            continue
        dates_s = [d.isoformat() for d in sdf["trade_date"]]
        e_idx = next((i for i, d in enumerate(dates_s) if d >= entry_dt), None)
        x_idx = next((i for i, d in enumerate(dates_s) if d >= exit_dt), len(dates_s) - 1)
        if e_idx is None:
            continue
        win_lo = max(0, e_idx - 25)
        win_hi = min(len(dates_s) - 1, x_idx + 15)
        efac = float(sdf.loc[e_idx, "adjust_factor"])
        if not np.isfinite(efac) or efac <= 0:
            efac = 1.0
        rows = []
        for idx in range(win_lo, win_hi + 1):
            r = sdf.iloc[idx]
            rows.append([
                str(r["trade_date"]),
                round(float(r["hfq_open"]) / efac, 3),
                round(float(r["hfq_high"]) / efac, 3),
                round(float(r["hfq_low"]) / efac, 3),
                round(float(r["hfq_close"]) / efac, 3),
                int(round(float(r["volume"]))) if np.isfinite(r["volume"]) else 0,
                round(float(r["ma20_hfq"]) / efac, 3) if np.isfinite(r["ma20_hfq"]) else None,
            ])
        out[key] = rows
    return out


def main() -> None:
    t0 = time.monotonic()
    hist_path = DATA_DIR / "m3_history_frozen.json"
    state_path = DATA_DIR / "m3_forward_state.json"
    kl_path = DATA_DIR / "m3_historical_klines.json"
    fund_path = DATA_DIR / "m3_fundamentals.parquet"

    hist = json.loads(hist_path.read_text(encoding="utf-8"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    hist_klines = json.loads(kl_path.read_text(encoding="utf-8"))
    fund_df = pd.read_parquet(fund_path)
    name_map = {str(r.symbol): str(r.name) for r in fund_df.itertuples(index=False)}

    print("[seed_s14] Loading full clean panel through 2026-12-07...", flush=True)
    p = prepare(REF_END)
    si_full = int(p.dates.searchsorted(DEV_START))
    ei_dev = int(p.dates.searchsorted(DEV_END, side="right") - 1)
    si_ref = int(p.dates.searchsorted(REF_START))
    ei_full = int(p.dates.searchsorted(REF_END, side="right") - 1)
    etfs, _ = load_small_etf_panel(p.dates, REF_END)

    sp = _make_s14_1b()

    # Run pure-stock S14_1B once for (5k, K=1) and once for (10k, K=2)
    base_runs: dict[tuple[float, int], dict[str, Any]] = {}
    base_2x_runs: dict[tuple[float, int], dict[str, Any]] = {}
    missing_name_syms: set[str] = set()
    for cap, slots in ((5_000.0, 1), (10_000.0, 2)):
        r = simulate_small_slot(
            p, sp.cfg,
            market_gate_fn=sp.market_gate_fn, rank_day_fn=sp.rank_day_fn,
            thesis_exit_fn=sp.thesis_exit_fn, block_entry_when_thesis_exit_fn=sp.block_entry_when_thesis_exit_fn,
            condition_fn=sp.condition_fn,
            capital=cap, max_slots_override=slots, afford_filter=True,
            slip=SLIP, delay=1, fee_fn=FEE_W25, start_idx=si_full, end_idx=ei_full,
        )
        r2x = simulate_small_slot(
            p, sp.cfg,
            market_gate_fn=sp.market_gate_fn, rank_day_fn=sp.rank_day_fn,
            thesis_exit_fn=sp.thesis_exit_fn, block_entry_when_thesis_exit_fn=sp.block_entry_when_thesis_exit_fn,
            condition_fn=sp.condition_fn,
            capital=cap, max_slots_override=slots, afford_filter=True,
            slip=0.002, delay=1, fee_fn=FEE_W25, start_idx=si_full, end_idx=ei_full,
        )
        base_runs[(cap, slots)] = r
        base_2x_runs[(cap, slots)] = r2x
        for tr in r["closed"]:
            if tr["symbol"] not in name_map:
                missing_name_syms.add(tr["symbol"])
        print(f"[seed_s14] Pure S14_1B ({int(cap)}, K={slots}): N={len(r['closed'])}, live={len(r['live'])}, end_nav={r['daily'][-1]['nav']:.2f}", flush=True)

    if missing_name_syms:
        fetched = _fetch_names_missing(sorted(missing_name_syms))
        name_map.update(fetched)
        print(f"[seed_s14] Fetched {len(fetched)}/{len(missing_name_syms)} missing Chinese names", flush=True)

    # Add 2 small-capital benchmarks (preserve existing 3!)
    for bid, (desc, w) in BENCH_DEFS.items():
        b_curve, b_metrics = _build_bench_curve(etfs, p.dates, si_full, ei_full, w)
        hist["benchmarks"][bid] = {"id": bid, "description": desc, "metrics": b_metrics, "curve": b_curve}
        print(f"[seed_s14] Benchmark {bid}: {b_metrics}", flush=True)

    # Add 6 S14_1B strategy entries (NEVER overwrite existing M3 entries!)
    kline_reqs: list[tuple[str, str, str, str]] = []
    for sd in SMALL_DEFS:
        sid = sd["id"]
        cap = float(sd["capital"])
        slots = int(sd["slots"])
        w_ushj = sd["weights"]
        r = base_runs[(cap, slots)]
        r2x = base_2x_runs[(cap, slots)]

        if w_ushj:
            daily_full, end_etf = _build_overlay_curve(r["daily"], etfs, p.dates, w_ushj, cap, slip=SLIP)
            daily_2x, _ = _build_overlay_curve(r2x["daily"], etfs, p.dates, w_ushj, cap, slip=0.002)
        else:
            daily_full = list(r["daily"])
            daily_2x = list(r2x["daily"])
            end_etf = {"etf_held": {}, "etf_last_mark": {}, "cash": float(r["daily"][-1]["cash"]), "etf_pnl": 0.0}

        # Dev/Ref curve splits
        d_dev = [x for x in daily_full if x["trade_date"] <= DEV_END]
        d_ref = [x for x in daily_full if x["trade_date"] >= REF_START]
        c_full = summarize_curve(daily_full, capital=cap)
        c_dev = summarize_curve(d_dev, capital=cap)
        c_ref = summarize_curve(d_ref, capital=cap)
        c_2x = summarize_curve(daily_2x, capital=cap)
        calmar = round(c_full["cagr_pct"] / abs(c_full["mdd_pct"]), 2) if c_full["mdd_pct"] < 0 else 0.0
        c_full["calmar"] = calmar
        c_full["slip_2x_cagr_pct"] = c_2x["cagr_pct"]

        tr_dev = [t for t in r["closed"] if t["exit_date"] <= DEV_END]
        tr_ref = [t for t in r["closed"] if t["entry_date"] >= REF_START]
        cm_dev = [c for c in r["campaigns"] if c["end_date"] <= DEV_END]
        cm_ref = [c for c in r["campaigns"] if c["start_date"] >= REF_START]

        trades_view = []
        for t in r["closed"]:
            e_s = t["entry_date"].isoformat()
            x_s = t["exit_date"].isoformat()
            kk = f"{t['symbol']}|{e_s}|{x_s}"
            kline_reqs.append((t["symbol"], e_s, x_s, kk))
            trades_view.append({
                "symbol": t["symbol"],
                "name": name_map.get(t["symbol"], t["symbol"]),
                "pub_date": t["pub_date"].isoformat(),
                "signal_date": t["signal_date"].isoformat(),
                "entry_date": e_s,
                "exit_date": x_s,
                "entry_px": round(float(t["entry_px"]), 3),
                "exit_px": round(float(t["exit_px"]), 3),
                "hold_days": int(t["hold_days"]),
                "net_ret_pct": round(float(t["net_ret"]) * 100.0, 2),
                "net_pnl": round(float(t["net_pnl"]), 2),
                "reason": str(t["reason"]),
                "kline_key": kk,
            })

        camps_view = []
        for cid, cm in enumerate(r["campaigns"], 1):
            camps_view.append({
                "id": cid,
                "start_date": cm["start_date"].isoformat(),
                "end_date": cm["end_date"].isoformat(),
                "holding_bars": int(cm["holding_bars"]),
                "n_trades": int(cm["n_trades"]),
                "campaign_ret_pct": round(float(cm["campaign_ret"]) * 100.0, 2),
                "campaign_pnl": round(float(cm["campaign_pnl"]), 2),
            })

        unit_curve = [[x["trade_date"].isoformat(), round(float(x["nav"]) / cap, 5)] for x in daily_full]
        yearly_ret = _yearly_ret_pct(daily_full, cap)
        metrics_bundle = {
            "full": c_full,
            "dev": c_dev,
            "ref": c_ref,
            "trades_full": summarize_trades(r["closed"], capital=cap),
            "trades_dev": summarize_trades(tr_dev, capital=cap),
            "trades_ref": summarize_trades(tr_ref, capital=cap),
            "campaigns_full": summarize_campaigns(r["campaigns"], capital=cap),
            "campaigns_dev": summarize_campaigns(cm_dev, capital=cap),
            "campaigns_ref": summarize_campaigns(cm_ref, capital=cap),
            "stock_leg_pnl": round(sum(float(t["net_pnl"]) for t in r["closed"]), 2),
            "etf_leg_pnl": end_etf["etf_pnl"],
        }

        hist["strategies"][sid] = {
            "id": sid,
            "description": sd["desc"],
            "benchmark_id": sd["bench"],
            "release_date": RELEASE_DATE,
            "initial_capital": cap,
            "max_slots": slots,
            "metrics": metrics_bundle,
            "yearly_ret_pct": yearly_ret,
            "curve": unit_curve,
            "campaigns": camps_view,
            "trades": trades_view,
        }

        # Seed forward state at 2026-12-07 (supports open live campaign positions cleanly!)
        sym_to_j = {str(s): idx for idx, s in enumerate(p.symbols)}
        pure_end_nav = float(r["daily"][-1]["nav"])
        overlay_end_nav = float(daily_full[-1]["nav"])
        scale_f = (overlay_end_nav / pure_end_nav) if pure_end_nav > 0 else 1.0
        held_seed: list[dict[str, Any]] = []
        stock_val_seed = 0.0
        for lp in r["live"]:
            sym = str(lp["symbol"])
            j = sym_to_j[sym]
            e_dt = lp["entry_date"]
            e_i = int(p.dates.searchsorted(e_dt))
            sig_i = max(0, e_i - 1)
            entry_fac = float(p.fac[e_i, j])
            if not np.isfinite(entry_fac) or entry_fac <= 0:
                entry_fac = 1.0
            entry_px = float(lp["entry_px"])
            entry_hfq = entry_px * entry_fac
            mark_hfq = float(p.hfq[ei_full, j]) if p.valid[ei_full, j] else entry_hfq
            mark_raw = mark_hfq / entry_fac
            raw_sh = int(lp["shares_left"])
            sh_scaled = max(100, int(round((raw_sh * scale_f) / 100.0)) * 100)
            orig_cost = raw_sh * float(lp["mark_raw"]) - float(lp["unrealized_pnl"])
            cost_scaled = orig_cost * (sh_scaled / raw_sh) if raw_sh > 0 else orig_cost
            pub_ord = int(p.pub[sig_i, j])
            pub_dt = date.fromordinal(pub_ord).isoformat() if pub_ord > 0 else ""
            ep_v = float(p.pit_ep[sig_i, j]) if np.isfinite(p.pit_ep[sig_i, j]) else 0.0
            roe_v = float(p.roe_avg[sig_i, j]) if np.isfinite(p.roe_avg[sig_i, j]) else 0.0
            d20_v = float(p.dist_ma20[sig_i, j]) if np.isfinite(p.dist_ma20[sig_i, j]) else 0.0
            stock_val_seed += sh_scaled * mark_raw
            held_seed.append(
                {
                    "symbol": sym,
                    "pub_date": pub_dt,
                    "signal_date": p.dates[sig_i].isoformat(),
                    "entry_date": e_dt.isoformat(),
                    "entry_px": round(entry_px, 4),
                    "entry_fac": round(entry_fac, 6),
                    "entry_hfq": round(entry_hfq, 6),
                    "mark_hfq": round(mark_hfq, 6),
                    "mark_raw": round(mark_raw, 4),
                    "hold_days": int(lp["hold_days"]),
                    "shares": sh_scaled,
                    "shares_left": sh_scaled,
                    "cost": round(cost_scaled, 2),
                    "received": 0.0,
                    "entry_ep": round(ep_v, 5),
                    "entry_roe": round(roe_v, 3),
                    "entry_dist_ma20": round(d20_v, 5),
                }
            )
        if held_seed:
            seed_cash = round(overlay_end_nav - stock_val_seed, 2)
            cur_camp_seed: dict[str, Any] | None = {
                "start_date": min(x["entry_date"] for x in held_seed),
                "start_nav": round(sum(x["cost"] for x in held_seed) + seed_cash, 2),
                "n_trades": 0,
                "realized_pnl": 0.0,
                "holding_bars": max(int(x["hold_days"]) for x in held_seed),
            }
            seed_etf_mark = {f"USHJ{c}": round(float(etfs["cl"][c][-1]), 4) for c in (w_ushj and {k[-6:]: v for k, v in w_ushj.items()} or {}) if np.isfinite(etfs["cl"][c][-1])}
        else:
            seed_cash = round(float(end_etf["cash"]), 2)
            cur_camp_seed = None
            seed_etf_mark = end_etf["etf_last_mark"]
        state["strategies"][sid] = {
            "as_of_date": REF_END.isoformat(),
            "cash": seed_cash,
            "held_stocks": held_seed,
            "etf_held": {} if held_seed else end_etf["etf_held"],
            "etf_cost_basis": {} if held_seed else {k: round(v * end_etf["etf_last_mark"].get(k, 0.0), 2) for k, v in end_etf["etf_held"].items()},
            "etf_last_mark": seed_etf_mark,
            "queued_sell_next": [],
            "queued_buy_next": [],
            "queued_etf_target_next": None,
            "cur_campaign": cur_camp_seed,
            "forward_nav_points": [],
            "forward_closed_trades": [],
            "forward_closed_campaigns": [],
            "forward_breadth_points": [],
            "etf_realized_pnl": end_etf["etf_pnl"],
            "last_exit_dates": {},
        }
        print(f"[seed_s14] Seeded {sid:20s}: Full {c_full['cagr_pct']:+5.2f}% / MDD {c_full['mdd_pct']:5.2f}% | live={len(held_seed)} cash={seed_cash:.1f} nav={overlay_end_nav:.1f}", flush=True)

    # Extract any missing K-line windows for S14 historical trades
    new_klines = _extract_missing_klines(list(dict.fromkeys(kline_reqs)), hist_klines)
    if new_klines:
        hist_klines.update(new_klines)
        print(f"[seed_s14] Added {len(new_klines)} new historical K-line windows (total {len(hist_klines)})", flush=True)

    # Atomic writes
    for path, obj, indent in (
        (hist_path, hist, None),
        (state_path, state, 2),
        (kl_path, hist_klines, None),
    ):
        tmp = path.with_suffix(".json.tmp")
        kw = {"separators": (",", ":")} if indent is None else {"indent": indent}
        tmp.write_text(json.dumps(obj, ensure_ascii=False, **kw), encoding="utf-8")
        tmp.replace(path)

    print(f"[seed_s14] Done in {time.monotonic()-t0:.1f}s!", flush=True)


if __name__ == "__main__":
    main()
