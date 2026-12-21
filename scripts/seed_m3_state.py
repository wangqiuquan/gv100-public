"""One-time local seeder exporting frozen Phase 12B M3 state, history, and K-lines.

Produces compact cloud-ready files under ``apps/gv100-public/data/m3/``:
- m3_rolling_bars.parquet     (last 140 trading days <= 2026-12-07, zstd float32)
- m3_fundamentals.parquet     (latest verified PIT fundamentals + Tencent Chinese names)
- m3_history_frozen.json      (2018-01-02..2026-12-07 curves, breadth, campaigns, trades)
- m3_forward_state.json       (exact 2026-12-07 ending holdings/cash for seamless continuation)
- m3_historical_klines.json   (candlestick + MA20 windows aligned to entry_px/exit_px scale)

Then invoke ``update_m3_snapshot.py --catchup-local`` (or pass ``--run-catchup``) to
advance from 2026-12-08 through 2026-12-18 using Tencent fqkline & Eastmoney financials.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime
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

from astock.strategies.phase12.evaluate import (
    summarize_campaigns,
    summarize_curve,
    summarize_trades,
)
from astock.strategies.phase12.idle_sleeve import (
    BENCHMARK_VARIANTS,
    SLEEVE_VARIANTS,
    VARIANT_TO_BENCH,
    load_defensive_etfs,
    simulate_m3_with_idle_sleeve,
)
from astock.strategies.phase12.panel import prepare
from astock.strategies.phase12.protocol import DEV_END, DEV_START, PANEL, REF_END, REF_START

DATA_DIR = APP_ROOT / "data" / "m3"
RELEASE_DATE = "2026-12-20"
SELECTED_STRATS = (
    "M3_BOND_100",
    "M3_BOND70_GOLD30",
    "M3_BOND50_GOLD25_NDX25",
)
TRACKED_WITH_CASH = (*SELECTED_STRATS, "M3_CASH_0")
SELECTED_BENCHES = (
    "BENCH_BOND_100",
    "BENCH_BOND70_GOLD30",
    "BENCH_BOND50_GOLD25_NDX25",
)
ROLLING_BAR_DAYS = 140


def _to_tc_sym(sym: str) -> str:
    # "sh.600519" -> "sh600519"
    return sym.replace(".", "").lower()


def _fetch_stock_names(symbols: list[str]) -> dict[str, tuple[str, bool]]:
    """Fetch official Chinese stock names & ST status via Tencent batch quote (~40 reqs)."""
    names: dict[str, tuple[str, bool]] = {}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    batch_size = 80
    with httpx.Client(timeout=15.0, headers=headers) as client:
        for i in range(0, len(symbols), batch_size):
            batch = symbols[i : i + batch_size]
            q_str = ",".join(_to_tc_sym(s) for s in batch)
            url = f"https://qt.gtimg.cn/q={q_str}"
            for attempt in range(3):
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                    text = resp.text
                    break
                except (httpx.HTTPError, OSError) as exc:
                    if attempt == 2:
                        print(f"[seed_m3] WARN: stock name batch failed at {i} ({exc})", flush=True)
                        text = ""
                    time.sleep(0.8 * (attempt + 1))
            for line in text.splitlines():
                line = line.strip()
                if not line.startswith("v_") or '="' not in line:
                    continue
                lhs, rhs = line.split('="', 1)
                tc_key = lhs[2:].lower()
                sym = f"{tc_key[:2]}.{tc_key[2:]}"
                fields = rhs.rstrip('";').split("~")
                if len(fields) > 3:
                    nm = fields[1].strip()
                    is_st = ("ST" in nm.upper()) or ("退" in nm)
                    names[sym] = (nm, is_st)
            time.sleep(0.08)
    return names


def _build_rolling_bars(end: date) -> tuple[pd.DataFrame, list[str]]:
    """Extract last 140 trading days <= end for active mainboard stocks."""
    cols = [
        "symbol", "trade_date", "open", "high", "low", "close",
        "hfq_open", "hfq_high", "hfq_low", "hfq_close",
        "volume", "amount", "tradestatus", "adjust_factor",
    ]
    # First discover distinct dates <= end
    dates_set: set[date] = set()
    pf = pq.ParquetFile(PANEL)
    for b in pf.iter_batches(batch_size=131072, columns=["trade_date"], use_threads=False):
        if b.column("trade_date")[0].as_py() > end:
            break
        col = b.column("trade_date").to_pylist()
        for d in col:
            if d <= end:
                dates_set.add(d)
    all_dates = sorted(dates_set)
    keep_dates = all_dates[-ROLLING_BAR_DAYS:]
    min_keep = keep_dates[0]
    recent_10 = set(all_dates[-10:])

    chunks: list[pd.DataFrame] = []
    pf = pq.ParquetFile(PANEL)
    for b in pf.iter_batches(batch_size=131072, columns=cols, use_threads=False):
        first_d = b.column("trade_date")[0].as_py()
        if first_d > end:
            break
        last_d = b.column("trade_date")[-1].as_py()
        if last_d < min_keep:
            continue
        df = b.to_pandas()
        m = (df["trade_date"] >= min_keep) & (df["trade_date"] <= end)
        if m.any():
            chunks.append(df.loc[m].copy())

    bars = pd.concat(chunks, ignore_index=True)
    # Active mainboard stocks that actually traded in last 10 days
    active_syms = sorted(
        bars.loc[
            bars["trade_date"].isin(recent_10) & (bars["tradestatus"] == 1) & (bars["volume"] > 0),
            "symbol",
        ]
        .astype(str)
        .unique()
        .tolist()
    )
    bars = bars.loc[bars["symbol"].astype(str).isin(set(active_syms))].copy()
    bars["symbol"] = bars["symbol"].astype(str)
    for c in ("open", "high", "low", "close", "hfq_open", "hfq_high", "hfq_low", "hfq_close", "volume", "amount", "adjust_factor"):
        bars[c] = pd.to_numeric(bars[c], errors="coerce").astype(np.float32)
    bars["tradestatus"] = pd.to_numeric(bars["tradestatus"], errors="coerce").fillna(0).astype(np.int8)
    bars = bars.sort_values(["trade_date", "symbol"]).reset_index(drop=True)
    return bars, active_syms


def _build_fundamentals(p: Any, active_syms: list[str], name_map: dict[str, tuple[str, bool]]) -> pd.DataFrame:
    """Export latest verified PIT fundamentals snapshot at p.dates[-1] for active symbols."""
    last_i = len(p.dates) - 1
    sym_to_idx = {str(s): j for j, s in enumerate(p.symbols)}
    rows: list[dict[str, Any]] = []
    for sym in active_syms:
        j = sym_to_idx.get(sym)
        if j is None:
            continue
        # Search backward up to 30 bars for latest valid financial reading & market cap
        pub_dt = ""
        ann_np = np.nan
        ann_rev = np.nan
        ocf = np.nan
        roe = np.nan
        pit_ep = np.nan
        cap_yi = np.nan
        age = 0
        is_st_pit = True
        for ii in range(last_i, max(-1, last_i - 30), -1):
            if p.age[ii, j] > 0 and age == 0:
                age = int(p.age[ii, j])
            if p.pub[ii, j] > 0 and not pub_dt:
                pub_dt = date.fromordinal(int(p.pub[ii, j])).isoformat()
                ann_np = float(p.ann_np[ii, j]) if np.isfinite(p.ann_np[ii, j]) else np.nan
                ann_rev = float(p.ann_rev[ii, j]) if np.isfinite(p.ann_rev[ii, j]) else np.nan
                ocf = float(p.ocf[ii, j]) if np.isfinite(p.ocf[ii, j]) else np.nan
                roe = float(p.roe_avg[ii, j]) if np.isfinite(p.roe_avg[ii, j]) else np.nan
                pit_ep = float(p.pit_ep[ii, j]) if np.isfinite(p.pit_ep[ii, j]) else np.nan
                cap_yi = float(p.cap[ii, j]) if np.isfinite(p.cap[ii, j]) else np.nan
                is_st_pit = bool(p.st[ii, j])
                break
        nm, live_st = name_map.get(sym, (sym, is_st_pit))
        rows.append(
            {
                "symbol": sym,
                "name": nm,
                "pub_date": pub_dt or "2020-01-01",
                "ann_np_yi": round(ann_np, 4) if np.isfinite(ann_np) else np.nan,
                "ann_rev_yi": round(ann_rev, 4) if np.isfinite(ann_rev) else np.nan,
                "ocf_per_share": round(ocf, 4) if np.isfinite(ocf) else np.nan,
                "roe_avg": round(roe, 3) if np.isfinite(roe) else np.nan,
                "pit_ep": round(pit_ep, 6) if np.isfinite(pit_ep) else np.nan,
                "cap_yi": round(cap_yi, 3) if np.isfinite(cap_yi) else np.nan,
                "bar_index": age,
                "is_st": bool(live_st or is_st_pit),
                "last_close": float(p.cl[last_i, j]) if p.valid[last_i, j] else np.nan,
            }
        )
    return pd.DataFrame(rows)


def _extract_trade_klines(
    trades: list[dict[str, Any]],
    live_syms_entries: list[tuple[str, date, float]],
    end: date,
) -> dict[str, list[list[Any]]]:
    """Build exact entry-scaled OHLCV + MA20 K-line windows for every historical & live M3 trade."""
    # Map symbol -> list of (key, start_dt, end_dt, entry_dt, entry_px_ref)
    requests_by_sym: dict[str, list[tuple[str, date, date, date]]] = {}
    all_dates_set: set[date] = set()

    # Use panel date list later via calendar lookup
    needed_syms = {str(t["symbol"]) for t in trades} | {s for s, _, _ in live_syms_entries}
    if not needed_syms:
        return {}

    # Load full HFQ bars ONLY for those ~130 unique M3 symbols (fast single pass!)
    cols = ["symbol", "trade_date", "hfq_open", "hfq_high", "hfq_low", "hfq_close", "volume", "adjust_factor", "tradestatus"]
    sym_chunks: dict[str, list[pd.DataFrame]] = {s: [] for s in needed_syms}
    pf = pq.ParquetFile(PANEL)
    for b in pf.iter_batches(batch_size=131072, columns=cols, use_threads=False):
        if b.column("trade_date")[0].as_py() > end:
            break
        df = b.to_pandas()
        m = (df["trade_date"] <= end) & df["symbol"].astype(str).isin(needed_syms)
        if m.any():
            sub = df.loc[m]
            for s, grp in sub.groupby("symbol", sort=False):
                sym_chunks[str(s)].append(grp)
        all_dates_set.update(df.loc[df["trade_date"] <= end, "trade_date"].unique())

    sym_frames: dict[str, pd.DataFrame] = {}
    for s, parts in sym_chunks.items():
        if not parts:
            continue
        sdf = pd.concat(parts, ignore_index=True).sort_values("trade_date").drop_duplicates("trade_date", keep="last").reset_index(drop=True)
        sdf = sdf.loc[sdf["tradestatus"] == 1].reset_index(drop=True)
        sdf["ma20_hfq"] = pd.to_numeric(sdf["hfq_close"], errors="coerce").rolling(20, min_periods=1).mean()
        sym_frames[s] = sdf

    klines: dict[str, list[list[Any]]] = {}

    def _build_one(sym: str, entry_dt: date, exit_dt: date | None, key: str) -> None:
        sdf = sym_frames.get(sym)
        if sdf is None or sdf.empty:
            return
        dates_arr = sdf["trade_date"].tolist()
        # Find entry index & exit index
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

        rows_out: list[list[Any]] = []
        for idx in range(win_lo, win_hi + 1):
            r = sdf.iloc[idx]
            # Scale HFQ prices by 1/entry_fac so candle open/body matches entry_px & exit_px exactly!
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
        sym = str(t["symbol"])
        e_dt = date.fromisoformat(t["entry_date"])
        x_dt = date.fromisoformat(t["exit_date"])
        key = f"{sym}|{t['entry_date']}|{t['exit_date']}"
        if key not in klines:
            _build_one(sym, e_dt, x_dt, key)

    for sym, e_dt, _ in live_syms_entries:
        key = f"{sym}|{e_dt.isoformat()}|LIVE"
        if key not in klines:
            _build_one(sym, e_dt, None, key)

    del requests_by_sym
    return klines


def _extract_ending_state(
    p: Any,
    etfs: dict[str, Any],
    wfn: Any,
    end_idx: int,
    capital: float = 1_000_000.0,
) -> dict[str, Any]:
    """Re-run simulation with internal state capture at exact end_idx (2026-12-07) for zero-reset continuation."""
    # Lightweight exact replay capturing end-of-day held/etf_held/cash/queued/last_exit/campaign
    from math import floor

    from astock.strategies.phase11.engine import a_share_fee
    from astock.strategies.phase12.idle_sleeve import etf_fee
    from astock.strategies.phase12.strategies import CORE_SPECS

    spec = CORE_SPECS["M3_PANIC_QUALITY_BASKET"]
    cfg = spec.cfg
    slip = 0.001
    adv_limit = 0.05
    drift_threshold = 0.05

    cash = float(capital)
    held: dict[int, dict[str, Any]] = {}
    queued_sell: dict[int, tuple[int, int, str]] = {}
    queued_buy: dict[int, list[tuple[int, int, float]]] = {}
    last_exit_i: dict[int, int] = {}
    etf_held: dict[str, int] = {}
    etf_cost_basis: dict[str, float] = {}
    etf_last_mark: dict[str, float] = {}
    queued_etf_target: dict[int, dict[str, float]] = {}
    cur_campaign: dict[str, Any] | None = None

    for i in range(p.start, end_idx + 1):
        day = p.dates[i]
        for j in list(held):
            pos = held[j]
            is_dead = bool(p.dead[i, j])
            if not is_dead and (j not in queued_sell or queued_sell[j][0] > i):
                continue
            if pos["entry_i"] >= i:
                continue
            vol = float(p.adv[i - 1, j]) if i > 0 else 0.0
            px = 0.0 if (is_dead or not p.valid[i, j]) else float(p.op[i, j]) * (1.0 - slip)
            ratio = (float(p.fac[i, j]) / pos["entry_fac"]) if (px > 0.0 and pos["entry_fac"] > 0.0) else 1.0
            want = int(pos["shares_left"])
            q = want if is_dead else (min(want, 100 * floor(adv_limit * vol / (100.0 * px))) if (p.sell[i, j] and px > 0 and vol > 0) else (want if (p.sell[i, j] and px > 0) else 0))
            if q <= 0:
                continue
            notional = q * px
            fee = a_share_fee(notional, day, is_sell=True) if px > 0 else 0.0
            proceeds = notional * ratio - fee
            cash += proceeds
            pos["received"] += proceeds
            pos["shares_left"] -= q
            if pos["shares_left"] == 0:
                if cur_campaign is not None:
                    cur_campaign["n_trades"] += 1
                    cur_campaign["realized_pnl"] += pos["received"] - pos["cost"]
                del held[j]
                queued_sell.pop(j, None)
                last_exit_i[j] = i

        if cur_campaign is not None and len(held) == 0:
            cur_campaign = None

        etf_target = queued_etf_target.pop(i, None)
        if etf_target is not None:
            open_etf_val = sum(sh * (float(etfs["op"][sym][i]) if etfs["valid"][sym][i] else etf_last_mark.get(sym, 0.0)) for sym, sh in etf_held.items())
            open_total = cash + open_etf_val
            desired = {}
            for sym, w in etf_target.items():
                if w > 0 and etfs["valid"][sym][i]:
                    px_b = float(etfs["op"][sym][i]) * (1.0 + slip)
                    desired[sym] = 100 * floor((open_total * w) / (100.0 * px_b))
                elif w > 0:
                    desired[sym] = etf_held.get(sym, 0)
            for sym in list(etf_held):
                cur_q = etf_held[sym]
                sell_q = cur_q - desired.get(sym, 0)
                if sell_q <= 0 or not etfs["valid"][sym][i]:
                    continue
                px_s = float(etfs["op"][sym][i]) * (1.0 - slip)
                notional = sell_q * px_s
                fee = etf_fee(notional)
                avg_c = etf_cost_basis[sym] / cur_q if cur_q > 0 else 0.0
                etf_cost_basis[sym] -= avg_c * sell_q
                cash += notional - fee
                if cur_q - sell_q == 0:
                    del etf_held[sym]
                    etf_cost_basis[sym] = 0.0
                else:
                    etf_held[sym] = cur_q - sell_q
            if etf_target:
                for sym, tgt_q in desired.items():
                    cur_q = etf_held.get(sym, 0)
                    buy_q = tgt_q - cur_q
                    if buy_q <= 0 or not etfs["valid"][sym][i]:
                        continue
                    px_b = float(etfs["op"][sym][i]) * (1.0 + slip)
                    while buy_q > 0 and (buy_q * px_b + etf_fee(buy_q * px_b)) > cash:
                        buy_q -= 100
                    if buy_q <= 0:
                        continue
                    notional = buy_q * px_b
                    fee = etf_fee(notional)
                    cash -= notional + fee
                    etf_held[sym] = cur_q + buy_q
                    etf_cost_basis[sym] = etf_cost_basis.get(sym, 0.0) + notional + fee
                    etf_last_mark[sym] = float(etfs["op"][sym][i])

        for j, sig_t, budget in queued_buy.pop(i, []):
            if j in held or len(held) >= cfg.max_slots:
                continue
            if j in last_exit_i and (i - last_exit_i[j]) < cfg.cooldown_days:
                continue
            if not p.buy[i, j] or not p.valid[i, j] or p.dead[i, j]:
                continue
            px = float(p.op[i, j]) * (1.0 + slip)
            vol = float(p.adv[sig_t, j])
            want = 100 * floor(budget / (100.0 * px))
            q = min(want, 100 * floor(adv_limit * vol / (100.0 * px))) if vol > 0 else want
            while q > 0 and (q * px + a_share_fee(q * px, day, is_sell=False)) > cash:
                q -= 100
            if q <= 0:
                continue
            notional = q * px
            fee = a_share_fee(notional, day, is_sell=False)
            if cur_campaign is None:
                cur_campaign = {
                    "start_date": day.isoformat(),
                    "start_nav": cash + sum(sh * (float(etfs["op"][sym][i]) if etfs["valid"][sym][i] else etf_last_mark.get(sym, 0.0)) for sym, sh in etf_held.items()),
                    "n_trades": 0,
                    "realized_pnl": 0.0,
                }
            cash -= notional + fee
            entry_fac = float(p.fac[i, j])
            entry_hfq = px * entry_fac
            close_hfq = float(p.hfq[i, j])
            held[j] = {
                "symbol": str(p.symbols[j]),
                "pub_date": date.fromordinal(int(p.pub[sig_t, j])).isoformat(),
                "signal_date": p.dates[sig_t].isoformat(),
                "entry_date": day.isoformat(),
                "entry_i": i,
                "entry_px": px,
                "entry_fac": entry_fac,
                "entry_hfq": entry_hfq,
                "mark_hfq": close_hfq,
                "mark_raw": close_hfq / entry_fac,
                "hold_days": 0,
                "shares": q,
                "shares_left": q,
                "cost": notional + fee,
                "received": 0.0,
                "entry_ep": float(p.pit_ep[sig_t, j]) if np.isfinite(p.pit_ep[sig_t, j]) else 0.0,
                "entry_roe": float(p.roe_avg[sig_t, j]) if np.isfinite(p.roe_avg[sig_t, j]) else 0.0,
                "entry_dist_ma20": float(p.dist_ma20[sig_t, j]) if np.isfinite(p.dist_ma20[sig_t, j]) else 0.0,
            }

        stock_val = 0.0
        for j, pos in held.items():
            if i > pos["entry_i"]:
                pos["hold_days"] += 1
            if p.valid[i, j] and p.fac[i, j] > 0:
                pos["mark_hfq"] = float(p.hfq[i, j])
                pos["mark_raw"] = pos["mark_hfq"] / pos["entry_fac"]
            stock_val += pos["shares_left"] * pos["mark_raw"]
        etf_val = 0.0
        for sym, sh in etf_held.items():
            cl_v = float(etfs["cl"][sym][i])
            if np.isfinite(cl_v) and cl_v > 0:
                etf_last_mark[sym] = cl_v
            etf_val += sh * etf_last_mark.get(sym, 0.0)
        nav = cash + stock_val + etf_val

        for j, pos in held.items():
            if j in queued_sell:
                continue
            reason = None
            if bool(p.st[i, j]) or (p.pub[i, j] > 0 and ((np.isfinite(p.ocf[i, j]) and p.ocf[i, j] <= 0) or (np.isfinite(p.ann_np[i, j]) and p.ann_np[i, j] <= 0))):
                reason = "THESIS_INVALID"
            elif p.valid[i, j] and pos["mark_hfq"] <= pos["entry_hfq"] * (1.0 - cfg.catastrophic_stop_pct):
                reason = "CATASTROPHIC_STOP"
            elif pos["hold_days"] >= cfg.min_hold_days:
                reason = spec.thesis_exit_fn(p, i, j, pos)
            if reason is None and pos["hold_days"] >= cfg.max_hold_days:
                reason = "MAX_HOLD"
            if reason is not None:
                queued_sell[j] = (i + 1, i, reason)

        exec_i = i + 1
        entering = False
        block_entry = bool(spec.block_entry_when_thesis_exit_fn(p, i))
        avail_slots = max(0, cfg.max_slots - len(held) - sum(len(v) for v in queued_buy.values()))
        if avail_slots > 0 and not block_entry and spec.market_gate_fn(p, i):
            idxs, _ = spec.rank_day_fn(p, i)
            already = {x[0] for lst in queued_buy.values() for x in lst}
            picks = []
            for raw_j in idxs:
                if len(picks) >= avail_slots:
                    break
                j = int(raw_j)
                if j in held or j in already:
                    continue
                if j in last_exit_i and (exec_i - last_exit_i[j]) < cfg.cooldown_days:
                    continue
                picks.append((j, i, nav / cfg.max_slots))
            if picks:
                queued_buy.setdefault(exec_i, []).extend(picks)
                entering = True

        if wfn is not None:
            if entering or len(queued_buy.get(exec_i, [])) > 0:
                if etf_held:
                    queued_etf_target[exec_i] = {}
                else:
                    queued_etf_target.pop(exec_i, None)
            elif len(held) == 0:
                tgt_w = wfn(etfs, i)
                need = not etf_held or set(etf_held) != set(tgt_w) or any(
                    abs((etf_held.get(s, 0) * etf_last_mark.get(s, 0.0) / nav) - w) >= drift_threshold
                    for s, w in tgt_w.items()
                )
                if need:
                    queued_etf_target[exec_i] = tgt_w

    end_day = p.dates[end_idx].isoformat()
    next_exec = end_idx + 1
    return {
        "as_of_date": end_day,
        "cash": round(cash, 2),
        "held_stocks": [
            {
                "symbol": pos["symbol"],
                "pub_date": pos["pub_date"],
                "signal_date": pos["signal_date"],
                "entry_date": pos["entry_date"],
                "entry_px": round(pos["entry_px"], 4),
                "entry_fac": round(pos["entry_fac"], 6),
                "entry_hfq": round(pos["entry_hfq"], 6),
                "mark_hfq": round(pos["mark_hfq"], 6),
                "mark_raw": round(pos["mark_raw"], 4),
                "hold_days": int(pos["hold_days"]),
                "shares": int(pos["shares"]),
                "shares_left": int(pos["shares_left"]),
                "cost": round(pos["cost"], 2),
                "received": round(pos["received"], 2),
                "entry_ep": round(pos["entry_ep"], 5),
                "entry_roe": round(pos["entry_roe"], 3),
                "entry_dist_ma20": round(pos["entry_dist_ma20"], 5),
            }
            for pos in held.values()
        ],
        "etf_held": {sym: int(q) for sym, q in etf_held.items()},
        "etf_cost_basis": {sym: round(v, 2) for sym, v in etf_cost_basis.items()},
        "etf_last_mark": {sym: round(v, 4) for sym, v in etf_last_mark.items()},
        "queued_sell_next": [
            {"symbol": str(p.symbols[j]), "signal_date": p.dates[sig_t].isoformat(), "reason": rsn}
            for j, (ex_i, sig_t, rsn) in queued_sell.items()
            if ex_i >= next_exec
        ],
        "queued_buy_next": [
            {"symbol": str(p.symbols[j]), "signal_date": p.dates[sig_t].isoformat(), "budget": round(b, 2)}
            for j, sig_t, b in queued_buy.get(next_exec, [])
        ],
        "queued_etf_target_next": queued_etf_target.get(next_exec),
        "cur_campaign": cur_campaign,
        "forward_nav_points": [],
        "forward_closed_trades": [],
        "forward_closed_campaigns": [],
        "forward_breadth_points": [],
        "etf_realized_pnl": 0.0,
        "last_exit_dates": {str(p.symbols[j]): p.dates[ii].isoformat() for j, ii in last_exit_i.items() if (end_idx - ii) <= 10},
    }


def _yearly_nav_returns(daily: list[dict[str, Any]], years: list[int]) -> dict[str, float]:
    out: dict[str, float] = {}
    if not daily:
        return {str(y): 0.0 for y in years}
    prev_end_nav = float(daily[0]["nav"])
    for y in years:
        y_rows = [r for r in daily if r["trade_date"].year == y]
        if not y_rows:
            out[str(y)] = 0.0
            continue
        end_nav = float(y_rows[-1]["nav"])
        out[str(y)] = round((end_nav / prev_end_nav - 1.0) * 100.0, 2) if prev_end_nav > 0 else 0.0
        prev_end_nav = end_nav
    return out


def main() -> None:
    t0 = time.monotonic()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[seed_m3] Loading clean panel through {REF_END}...", flush=True)
    p = prepare(REF_END)
    etfs = load_defensive_etfs(p.dates, REF_END)

    dev_s, dev_e = p.start, int(p.dates.searchsorted(DEV_END, side="right") - 1)
    ref_s, ref_e = int(p.dates.searchsorted(REF_START)), int(p.dates.searchsorted(REF_END, side="right") - 1)
    full_s, full_e = p.start, ref_e
    full_years = list(range(DEV_START.year, REF_END.year + 1))

    # 1. Rolling bars & Tencent stock names
    print("[seed_m3] Extracting last 140 trading days of active mainboard bars...", flush=True)
    rolling_bars, active_syms = _build_rolling_bars(REF_END)
    bars_path = DATA_DIR / "m3_rolling_bars.parquet"
    rolling_bars.to_parquet(bars_path, index=False, compression="zstd")
    print(f"[seed_m3] Saved {bars_path.name}: {len(rolling_bars)} rows, {len(active_syms)} syms, {bars_path.stat().st_size/1e6:.2f} MB", flush=True)

    print(f"[seed_m3] Fetching Chinese stock names for {len(active_syms)} active stocks...", flush=True)
    name_map = _fetch_stock_names(active_syms)
    print(f"[seed_m3] Fetched {len(name_map)} names.", flush=True)

    fund_df = _build_fundamentals(p, active_syms, name_map)
    fund_path = DATA_DIR / "m3_fundamentals.parquet"
    fund_df.to_parquet(fund_path, index=False, compression="zstd")
    print(f"[seed_m3] Saved {fund_path.name}: {len(fund_df)} rows, {fund_path.stat().st_size/1e3:.1f} KB", flush=True)

    # Helper to format trade names (fall back to code if delisted)
    def _name(sym: str) -> str:
        return name_map.get(sym, (sym, False))[0]

    # 2. Run frozen Phase 12B simulations up to 2026-12-07
    print("[seed_m3] Running frozen Phase 12B backtests (2018-01-02 .. 2026-12-07)...", flush=True)
    strat_histories: dict[str, Any] = {}
    bench_histories: dict[str, Any] = {}
    forward_states: dict[str, Any] = {}
    all_trades_for_kline: list[dict[str, Any]] = []
    all_live_for_kline: list[tuple[str, date, float]] = []

    for vid in TRACKED_WITH_CASH:
        desc, wfn = SLEEVE_VARIANTS[vid]
        r_full = simulate_m3_with_idle_sleeve(p, etfs, wfn, start_idx=full_s, end_idx=full_e, slip=0.001, enable_m3=True)
        r_dev = simulate_m3_with_idle_sleeve(p, etfs, wfn, start_idx=dev_s, end_idx=dev_e, slip=0.001, enable_m3=True)
        r_ref = simulate_m3_with_idle_sleeve(p, etfs, wfn, start_idx=ref_s, end_idx=ref_e, slip=0.001, enable_m3=True)
        r_2x = simulate_m3_with_idle_sleeve(p, etfs, wfn, start_idx=full_s, end_idx=full_e, slip=0.002, enable_m3=True)

        cf = summarize_curve(r_full["daily"], capital=1_000_000.0)
        cd = summarize_curve(r_dev["daily"], capital=1_000_000.0)
        cr = summarize_curve(r_ref["daily"], capital=1_000_000.0)
        c2 = summarize_curve(r_2x["daily"], capital=1_000_000.0)
        mf = summarize_trades(r_full["closed"], capital=1_000_000.0)
        md = summarize_trades(r_dev["closed"], capital=1_000_000.0)
        mr = summarize_trades(r_ref["closed"], capital=1_000_000.0)
        cmf = summarize_campaigns(r_full["campaigns"], capital=1_000_000.0)
        cmd = summarize_campaigns(r_dev["campaigns"], capital=1_000_000.0)
        cmr = summarize_campaigns(r_ref["campaigns"], capital=1_000_000.0)

        trades_fmt = [
            {
                "symbol": t["symbol"],
                "name": _name(t["symbol"]),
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
            "description": desc,
            "benchmark_id": VARIANT_TO_BENCH.get(vid),
            "metrics": {
                "full": {**cf, "calmar": round(cf["cagr_pct"] / abs(cf["mdd_pct"]), 2) if abs(cf["mdd_pct"]) > 0.01 else 0.0, "slip_2x_cagr_pct": c2["cagr_pct"]},
                "dev": cd,
                "ref": cr,
                "trades_full": mf,
                "trades_dev": md,
                "trades_ref": mr,
                "campaigns_full": cmf,
                "campaigns_dev": cmd,
                "campaigns_ref": cmr,
                "stock_leg_pnl": r_full["stock_leg_pnl"],
                "etf_leg_pnl": r_full["etf_leg_pnl"],
            },
            "yearly_ret_pct": _yearly_nav_returns(r_full["daily"], full_years),
            "curve": [
                [r["trade_date"].isoformat(), round(r["nav"] / 1_000_000.0, 5)]
                for r in r_full["daily"]
            ],
            "campaigns": camps_fmt,
            "trades": trades_fmt,
        }
        forward_states[vid] = _extract_ending_state(p, etfs, wfn, full_e)
        if vid == "M3_BOND70_GOLD30":
            all_trades_for_kline = trades_fmt
            for h in forward_states[vid]["held_stocks"]:
                all_live_for_kline.append((h["symbol"], date.fromisoformat(h["entry_date"]), h["entry_px"]))

    for bid in SELECTED_BENCHES:
        desc, wfn = BENCHMARK_VARIANTS[bid]
        r_full = simulate_m3_with_idle_sleeve(p, etfs, wfn, start_idx=full_s, end_idx=full_e, slip=0.001, enable_m3=False)
        cf = summarize_curve(r_full["daily"], capital=1_000_000.0)
        bench_histories[bid] = {
            "id": bid,
            "description": desc,
            "metrics": cf,
            "curve": [
                [r["trade_date"].isoformat(), round(r["nav"] / 1_000_000.0, 5)]
                for r in r_full["daily"]
            ],
        }

    # Breadth series (2018-01-02 .. 2026-12-07)
    breadth_hist = [
        [
            p.dates[i].isoformat(),
            round(float(p.pct_above_ma20[i]), 4) if np.isfinite(p.pct_above_ma20[i]) else None,
            round(float(p.ew_ret_1d[i]) * 100.0, 3) if np.isfinite(p.ew_ret_1d[i]) else 0.0,
        ]
        for i in range(full_s, full_e + 1)
    ]

    history_payload = {
        "schema_version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "release_date": RELEASE_DATE,
        "frozen_backtest_end": REF_END.isoformat(),
        "selected_strategies": list(SELECTED_STRATS),
        "strategies": strat_histories,
        "benchmarks": bench_histories,
        "breadth_history": breadth_hist,
    }
    hist_path = DATA_DIR / "m3_history_frozen.json"
    hist_path.write_text(json.dumps(history_payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[seed_m3] Saved {hist_path.name}: {hist_path.stat().st_size/1e3:.1f} KB", flush=True)

    state_path = DATA_DIR / "m3_forward_state.json"
    state_path.write_text(json.dumps({"as_of_date": REF_END.isoformat(), "last_fin_date": "2026-12-07", "strategies": forward_states}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[seed_m3] Saved {state_path.name}", flush=True)

    # 3. Historical K-line windows aligned to entry_px/exit_px scale
    print(f"[seed_m3] Extracting K-line windows for {len(all_trades_for_kline)} trades + {len(all_live_for_kline)} live...", flush=True)
    klines = _extract_trade_klines(all_trades_for_kline, all_live_for_kline, REF_END)
    kl_path = DATA_DIR / "m3_historical_klines.json"
    kl_path.write_text(json.dumps(klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[seed_m3] Saved {kl_path.name}: {len(klines)} windows, {kl_path.stat().st_size/1e6:.2f} MB (elapsed {time.monotonic()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
