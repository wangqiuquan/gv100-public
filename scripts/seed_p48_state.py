"""One-time local seeder exporting frozen Phase 48 P48_1 (+ S14_1B relay) state, extended fundamentals, and K-lines.

Produces compact cloud-ready files under ``apps/gv100-public/data/p48/`` WITHOUT
touching ``apps/gv100-public/data/m3/`` or ``public/data/m3-*``:
- p48_fundamentals_ext.parquet (ocf_to_np, yoy_rev, ttm_bonus_per10, div_ttm_yield, last_div_date, last_ext_fin_date)
- p48_history_frozen.json      (2018-01-02..2026-12-07 curves, macro_history, campaigns, trades, benchmarks)
- p48_forward_state.json       (exact 2026-12-07 ending holdings/cash/ETF sleeve for seamless continuation)
- p48_historical_klines.json   (candlestick + MA20 windows aligned to entry_px/exit_px scale)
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
import pyarrow.parquet as pq

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parents[1]
ASTOCK_SRC = REPO_ROOT / "a_stock" / "src"
if str(ASTOCK_SRC) not in sys.path:
    sys.path.insert(0, str(ASTOCK_SRC))

from astock.data.remediation_sources import load_merged_clean_dividends
from astock.strategies.phase12.evaluate import (
    summarize_campaigns,
    summarize_curve,
    summarize_trades,
)
from astock.strategies.phase12.idle_sleeve import load_defensive_etfs
from astock.strategies.phase12.protocol import ALT, DEV_END, DEV_START, PANEL, REF_END, REF_START
from astock.strategies.phase14.idle_small_etf import load_small_etf_panel
from astock.strategies.phase17.panel import prepare as prepare_p17
from astock.strategies.phase19.audit import attach_causal_pos60
from astock.strategies.phase48.features import attach_phase48_features
from astock.strategies.phase48.relay import simulate_relay_with_idle_etf

DATA_DIR = APP_ROOT / "data" / "p48"
M3_DATA_DIR = APP_ROOT / "data" / "m3"
RELEASE_DATE = "2026-12-25"

STRAT_DEFS: list[dict[str, Any]] = [
    {
        "id": "P48_10K_CB70_G30",
        "group": "small_10k",
        "panel": "small",
        "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30},
        "relay": False,
        "capital": 10_000.0,
        "slots": 2,
        "min_comm": 0.0,
        "bench": "BENCH_CB70_G30",
        "desc": "10,000元 2槽 非恐慌低波股息堡垒 · 空窗期 70%城投债(511220)+30%黄金(518880)",
    },
    {
        "id": "P48_10K_RELAY_CB70_G30",
        "group": "small_10k",
        "panel": "small",
        "weights": {"USHJ511220": 0.70, "USHJ518880": 0.30},
        "relay": True,
        "capital": 10_000.0,
        "slots": 2,
        "min_comm": 0.0,
        "bench": "BENCH_CB70_G30",
        "desc": "10,000元 2槽 同账户错峰接力版 (冰点S14_1B + 非恐慌P48_1) · 空窗期 70%城投债+30%黄金",
    },
    {
        "id": "P48_10K_CASH",
        "group": "small_10k",
        "panel": "small",
        "weights": None,
        "relay": False,
        "capital": 10_000.0,
        "slots": 2,
        "min_comm": 0.0,
        "bench": None,
        "desc": "10,000元 2槽 非恐慌低波股息堡垒 · 空窗期 0% 现金基准",
    },
    {
        "id": "P48_STD_B70_G30",
        "group": "standard",
        "panel": "std",
        "weights": {"USHJ511010": 0.70, "USHJ518880": 0.30},
        "relay": False,
        "capital": 1_000_000.0,
        "slots": 8,
        "min_comm": 5.0,
        "bench": "BENCH_BOND70_GOLD30",
        "desc": "标准 8槽 非恐慌低波股息堡垒 · 空窗期 70%国债(511010)+30%黄金(518880)",
    },
    {
        "id": "P48_STD_B50_G25_N25",
        "group": "standard",
        "panel": "std",
        "weights": {"USHJ511010": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
        "relay": False,
        "capital": 1_000_000.0,
        "slots": 8,
        "min_comm": 5.0,
        "bench": "BENCH_BOND50_GOLD25_NDX25",
        "desc": "标准 8槽 非恐慌低波股息堡垒 · 空窗期 50%国债+25%黄金+25%纳指",
    },
    {
        "id": "P48_STD_CASH",
        "group": "standard",
        "panel": "std",
        "weights": None,
        "relay": False,
        "capital": 1_000_000.0,
        "slots": 8,
        "min_comm": 5.0,
        "bench": None,
        "desc": "标准 8槽 非恐慌低波股息堡垒 · 空窗期 0% 现金基准",
    },
]

BENCH_DEFS: dict[str, tuple[str, str, dict[str, float], float]] = {
    "BENCH_CB70_G30": ("纯 70%城投债(511220) + 30%黄金(518880)", "small", {"511220": 0.70, "518880": 0.30}, 0.0),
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
        daily.append({"trade_date": d, "nav": nav, "cash": cash, "n_held": 0, "gross_exposure": 0.0})
    curve = [[r["trade_date"].isoformat(), round(r["nav"] / capital, 5)] for r in daily]
    metrics = summarize_curve(daily, capital=capital)
    return curve, metrics


def _build_ext_fundamentals(p: Any, active_syms: list[str], end: date) -> pd.DataFrame:
    last_i = len(p.dates) - 1
    sym_to_idx = {str(s): j for j, s in enumerate(p.symbols)}

    merged_div = load_merged_clean_dividends(ALT)
    ttm_cutoff = end - timedelta(days=365)
    bonus_ttm_map: dict[str, float] = {}
    last_div_map: dict[str, str] = {}
    if not merged_div.empty:
        sub = merged_div.loc[merged_div["ex_dividend_date"].notna()].copy()
        sub["ex_dividend_date"] = pd.to_datetime(sub["ex_dividend_date"], errors="coerce").dt.date
        sub["pretax_bonus_rmb"] = pd.to_numeric(sub["pretax_bonus_rmb"], errors="coerce").fillna(0.0)
        sub = sub.loc[(sub["ex_dividend_date"] <= end) & (sub["pretax_bonus_rmb"] > 0.0)]
        for sym, grp in sub.groupby("symbol", sort=False):
            s = str(sym)
            max_ex = grp["ex_dividend_date"].max()
            if pd.notna(max_ex):
                last_div_map[s] = max_ex.isoformat()
            recent = grp.loc[grp["ex_dividend_date"] > ttm_cutoff]
            if not recent.empty:
                bonus_ttm_map[s] = float(recent["pretax_bonus_rmb"].sum())

    rows: list[dict[str, Any]] = []
    for sym in active_syms:
        j = sym_to_idx.get(sym)
        ocf_to_np = np.nan
        yoy_rev = np.nan
        div_y = 0.0
        pub_dt = ""
        if j is not None:
            for ii in range(last_i, max(-1, last_i - 30), -1):
                if p.pub[ii, j] > 0:
                    pub_dt = date.fromordinal(int(p.pub[ii, j])).isoformat()
                    if np.isfinite(p.ocf_to_np[ii, j]):
                        ocf_to_np = float(p.ocf_to_np[ii, j])
                    if np.isfinite(p.yoy_rev[ii, j]):
                        yoy_rev = float(p.yoy_rev[ii, j])
                    if np.isfinite(p.div_ttm_yield[ii, j]):
                        div_y = float(p.div_ttm_yield[ii, j])
                    break
        rows.append(
            {
                "symbol": sym,
                "ocf_to_np": round(ocf_to_np, 4) if np.isfinite(ocf_to_np) else np.nan,
                "yoy_rev": round(yoy_rev, 4) if np.isfinite(yoy_rev) else np.nan,
                "ttm_bonus_per10": round(bonus_ttm_map.get(sym, 0.0), 4),
                "div_ttm_yield": round(div_y, 6),
                "last_div_date": last_div_map.get(sym, ""),
                "last_ext_fin_date": pub_dt or "2026-12-07",
            }
        )
    return pd.DataFrame(rows)


def _extract_trade_klines(
    trades: list[dict[str, Any]],
    live_entries: list[tuple[str, date]],
    end: date,
) -> dict[str, list[list[Any]]]:
    needed_syms = {str(t["symbol"]) for t in trades} | {s for s, _ in live_entries}
    if not needed_syms:
        return {}
    cols = ["symbol", "trade_date", "hfq_open", "hfq_high", "hfq_low", "hfq_close", "volume", "adjust_factor", "tradestatus"]
    sym_chunks: dict[str, list[pd.DataFrame]] = {s: [] for s in needed_syms}
    pf = pq.ParquetFile(PANEL)
    for b in pf.iter_batches(batch_size=131072, columns=cols, use_threads=False):
        if b.column("trade_date")[0].as_py() > end:
            break
        df = b.to_pandas()
        m = (df["trade_date"] <= end) & df["symbol"].astype(str).isin(needed_syms)
        if m.any():
            for s, grp in df.loc[m].groupby("symbol", sort=False):
                sym_chunks[str(s)].append(grp)

    sym_frames: dict[str, pd.DataFrame] = {}
    for s, parts in sym_chunks.items():
        if not parts:
            continue
        sdf = (
            pd.concat(parts, ignore_index=True)
            .sort_values("trade_date")
            .drop_duplicates("trade_date", keep="last")
            .reset_index(drop=True)
        )
        sdf = sdf.loc[sdf["tradestatus"] == 1].reset_index(drop=True)
        sdf["ma20_hfq"] = pd.to_numeric(sdf["hfq_close"], errors="coerce").rolling(20, min_periods=1).mean()
        sym_frames[s] = sdf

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
            win_lo = max(0, e_idx - 22)
            win_hi = min(len(dates_arr) - 1, x_idx + 15)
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

    for t in trades:
        kk = t["kline_key"]
        if kk not in klines:
            _build_one(str(t["symbol"]), date.fromisoformat(t["entry_date"]), date.fromisoformat(t["exit_date"]), kk)
    for sym, e_dt in live_entries:
        kk = f"{sym}|{e_dt.isoformat()}|LIVE"
        if kk not in klines:
            _build_one(sym, e_dt, None, kk)
    return klines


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


def main() -> None:
    t0 = time.monotonic()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    m3_fund_path = M3_DATA_DIR / "m3_fundamentals.parquet"
    m3_fund = pd.read_parquet(m3_fund_path, columns=["symbol", "name"])
    active_syms = sorted(m3_fund["symbol"].astype(str).unique().tolist())
    name_map = dict(zip(m3_fund["symbol"].astype(str), m3_fund["name"].astype(str), strict=False))

    print(f"[seed_p48] Loading panel through {REF_END}...", flush=True)
    p = prepare_p17(REF_END)
    attach_causal_pos60(p)
    attach_phase48_features(p)

    small_etfs, _ = load_small_etf_panel(p.dates, REF_END)
    std_etfs = load_defensive_etfs(p.dates, REF_END)
    panels = {"small": small_etfs, "std": std_etfs}

    dev_s, dev_e = p.start, int(p.dates.searchsorted(DEV_END, side="right") - 1)
    ref_s, ref_e = int(p.dates.searchsorted(REF_START)), int(p.dates.searchsorted(REF_END, side="right") - 1)
    full_s, full_e = p.start, ref_e
    full_years = list(range(DEV_START.year, REF_END.year + 1))

    # 1. Extended fundamentals (read-only from clean PIT + merged dividends)
    print(f"[seed_p48] Building p48_fundamentals_ext.parquet for {len(active_syms)} symbols...", flush=True)
    ext_df = _build_ext_fundamentals(p, active_syms, REF_END)
    ext_path = DATA_DIR / "p48_fundamentals_ext.parquet"
    ext_df.to_parquet(ext_path, index=False, compression="zstd")
    print(f"[seed_p48] Saved {ext_path.name}: {len(ext_df)} rows, {ext_path.stat().st_size/1e3:.1f} KB", flush=True)

    # 2. Run frozen backtests & capture ending states
    strat_histories: dict[str, Any] = {}
    forward_states: dict[str, Any] = {}
    all_trades_for_kline: list[dict[str, Any]] = []
    all_live_for_kline: list[tuple[str, date]] = []

    for v in STRAT_DEFS:
        vid = v["id"]
        etf_p = panels[v["panel"]] if v["weights"] is not None else None
        cap = float(v["capital"])
        r_full = simulate_relay_with_idle_etf(
            p,
            etf_p,
            v["weights"],
            enable_s14_relay=v["relay"],
            capital=cap,
            max_slots=v["slots"],
            min_commission=v["min_comm"],
            slip=0.001,
            start_idx=full_s,
            end_idx=full_e,
            capture_end_state=True,
        )
        r_dev = simulate_relay_with_idle_etf(
            p,
            etf_p,
            v["weights"],
            enable_s14_relay=v["relay"],
            capital=cap,
            max_slots=v["slots"],
            min_commission=v["min_comm"],
            slip=0.001,
            start_idx=dev_s,
            end_idx=dev_e,
        )
        r_ref = simulate_relay_with_idle_etf(
            p,
            etf_p,
            v["weights"],
            enable_s14_relay=v["relay"],
            capital=cap,
            max_slots=v["slots"],
            min_commission=v["min_comm"],
            slip=0.001,
            start_idx=ref_s,
            end_idx=ref_e,
        )
        r_2x = simulate_relay_with_idle_etf(
            p,
            etf_p,
            v["weights"],
            enable_s14_relay=v["relay"],
            capital=cap,
            max_slots=v["slots"],
            min_commission=v["min_comm"],
            slip=0.002,
            start_idx=full_s,
            end_idx=full_e,
        )

        cf = summarize_curve(r_full["daily"], capital=cap)
        cd = summarize_curve(r_dev["daily"], capital=cap)
        cr = summarize_curve(r_ref["daily"], capital=cap)
        c2 = summarize_curve(r_2x["daily"], capital=cap)
        mf = summarize_trades(r_full["closed"], capital=cap)
        md = summarize_trades(r_dev["closed"], capital=cap)
        mr = summarize_trades(r_ref["closed"], capital=cap)
        cmf = summarize_campaigns(r_full["campaigns"], capital=cap)
        cmd = summarize_campaigns(r_dev["campaigns"], capital=cap)
        cmr = summarize_campaigns(r_ref["campaigns"], capital=cap)

        trades_fmt = [
            {
                "symbol": t["symbol"],
                "name": name_map.get(t["symbol"], t["symbol"]),
                "entry_leg": t["entry_leg"],
                "pub_date": t["pub_date"].isoformat(),
                "signal_date": t["signal_date"].isoformat(),
                "entry_date": t["entry_date"].isoformat(),
                "exit_date": t["exit_date"].isoformat(),
                "entry_px": round(float(t["entry_px"]), 3),
                "exit_px": round(float(t["exit_px"]), 3),
                "hold_days": int(t["hold_days"]),
                "net_ret_pct": round(float(t["net_ret"]) * 100.0, 2),
                "net_pnl": round(float(t["net_pnl"]), 2),
                "reason": t["reason"],
                "kline_key": f"{t['symbol']}|{t['entry_date'].isoformat()}|{t['exit_date'].isoformat()}",
            }
            for t in r_full["closed"]
        ]
        camps_fmt = [
            {
                "id": idx + 1,
                "start_date": c["start_date"].isoformat(),
                "end_date": c["end_date"].isoformat(),
                "holding_bars": int(c["holding_bars"]),
                "n_trades": int(c["n_trades"]),
                "campaign_ret_pct": round(float(c["campaign_ret"]) * 100.0, 2),
                "campaign_pnl": round(float(c["campaign_pnl"]), 2),
            }
            for idx, c in enumerate(r_full["campaigns"])
        ]

        strat_histories[vid] = {
            "id": vid,
            "group": v["group"],
            "description": v["desc"],
            "benchmark_id": v["bench"],
            "leg_trade_counts": r_full["leg_trade_counts"],
            "metrics": {
                "full": {
                    **cf,
                    "calmar": round(cf["cagr_pct"] / abs(cf["mdd_pct"]), 2) if abs(cf["mdd_pct"]) > 0.01 else 0.0,
                    "slip_2x_cagr_pct": c2["cagr_pct"],
                    "cash_time_pct": r_full["diagnostics"]["idle_stock_days_pct"],
                },
                "dev": cd,
                "ref": cr,
                "trades_full": mf,
                "trades_dev": md,
                "trades_ref": mr,
                "campaigns_full": cmf,
                "campaigns_dev": cmd,
                "campaigns_ref": cmr,
                "stock_leg_pnl": round(sum(t["net_pnl"] for t in r_full["closed"]), 2),
                "etf_leg_pnl": r_full["etf_realized_pnl"],
            },
            "yearly_ret_pct": _yearly_nav_returns(r_full["daily"], full_years),
            "curve": [[r["trade_date"].isoformat(), round(r["nav"] / cap, 5)] for r in r_full["daily"]],
            "campaigns": camps_fmt,
            "trades": trades_fmt,
        }
        forward_states[vid] = r_full["end_state"]
        all_trades_for_kline.extend(trades_fmt)
        for h in r_full["end_state"]["held_stocks"]:
            all_live_for_kline.append((h["symbol"], date.fromisoformat(h["entry_date"])))
        print(
            f"[seed_p48] {vid:24s} | Full {cf['cagr_pct']:+6.2f}% / {cf['mdd_pct']:6.2f}% / Sh {cf['sharpe']:.2f} "
            f"| N={len(trades_fmt):3d} | live={len(r_full['end_state']['held_stocks'])} | etf={r_full['end_state']['etf_held']}",
            flush=True,
        )

    bench_histories: dict[str, Any] = {}
    for bid, (blbl, bpnl, bwt, bmc) in BENCH_DEFS.items():
        b_cap = 1_000_000.0 if bpnl == "std" else 10_000.0
        b_curve, b_met = _build_bench_curve(panels[bpnl], p.dates, full_s, full_e, bwt, b_cap, bmc)
        bench_histories[bid] = {"id": bid, "description": blbl, "metrics": b_met, "curve": b_curve}

    # Macro history for exact forward min_b20_20d & ew_ma120 continuity
    macro_hist = [
        [
            p.dates[i].isoformat(),
            round(float(p.pct_above_ma20[i]), 4) if np.isfinite(p.pct_above_ma20[i]) else None,
            round(float(p.min_b20_20d[i]), 4) if np.isfinite(p.min_b20_20d[i]) else None,
            round(float(p.pct_above_ma60[i]), 4) if np.isfinite(p.pct_above_ma60[i]) else None,
            round(float(p.ew_idx[i]), 4) if np.isfinite(p.ew_idx[i]) else None,
            round(float(p.ew_ma120[i]), 4) if np.isfinite(p.ew_ma120[i]) else None,
            round(float(p.ew_ret_1d[i]) * 100.0, 3) if np.isfinite(p.ew_ret_1d[i]) else 0.0,
        ]
        for i in range(full_s, full_e + 1)
    ]

    history_payload = {
        "schema_version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "release_date": RELEASE_DATE,
        "frozen_backtest_end": REF_END.isoformat(),
        "selected_strategies": [v["id"] for v in STRAT_DEFS],
        "strategies": strat_histories,
        "benchmarks": bench_histories,
        "macro_history": macro_hist,
    }
    hist_path = DATA_DIR / "p48_history_frozen.json"
    hist_path.write_text(json.dumps(history_payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[seed_p48] Saved {hist_path.name}: {hist_path.stat().st_size/1e3:.1f} KB", flush=True)

    state_path = DATA_DIR / "p48_forward_state.json"
    state_payload = {
        "as_of_date": REF_END.isoformat(),
        "last_ext_fin_date": "2026-12-07",
        "last_div_date": "2026-12-07",
        "strategies": forward_states,
    }
    state_path.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[seed_p48] Saved {state_path.name}", flush=True)

    # Deduplicate K-line requests
    dedup_trades = list({t["kline_key"]: t for t in all_trades_for_kline}.values())
    dedup_live = list(dict.fromkeys(all_live_for_kline))
    print(f"[seed_p48] Extracting K-line windows for {len(dedup_trades)} unique trades + {len(dedup_live)} live...", flush=True)
    klines = _extract_trade_klines(dedup_trades, dedup_live, REF_END)
    kl_path = DATA_DIR / "p48_historical_klines.json"
    kl_path.write_text(json.dumps(klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[seed_p48] Saved {kl_path.name}: {len(klines)} windows, {kl_path.stat().st_size/1e6:.2f} MB (elapsed {time.monotonic()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
