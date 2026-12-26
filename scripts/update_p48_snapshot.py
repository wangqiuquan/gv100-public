"""Standalone daily cloud updater for frozen Phase 48 P48_1 (+ S14_1B relay) strategies.

ZERO imports from the main ETF backend or a_stock package. Reuses read-only
`data/m3/m3_rolling_bars.parquet` and `data/m3/m3_fundamentals.parquet`, plus
sibling pure-public helpers from `update_m3_snapshot.py`.

Outputs:
- public/data/p48-snapshot.json
- public/data/p48-klines.json
- public/data/p48-signal.json
- data/p48/p48_forward_state.json
- data/p48/p48_fundamentals_ext.parquet
- data/p48/p48_historical_klines.json
"""

from __future__ import annotations

import json
import math
import time
from datetime import date, datetime
from math import floor
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
from hithink_client import (
    SOURCE_NAME as HITHINK_SOURCE_NAME,
)
from hithink_client import (
    get_api_key as hithink_get_api_key,
)
from update_m3_snapshot import (
    BEIJING_TZ,
    COOLDOWN_DAYS,
    DRIFT_THRESHOLD,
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
    _is_in_cooldown,
    a_share_fee_custom,
    compute_weekly_dist_warn,
    etf_fee_custom,
)

APP_ROOT = Path(__file__).resolve().parents[1]
M3_DATA_DIR = APP_ROOT / "data" / "m3"
DATA_DIR = APP_ROOT / "data" / "p48"
PUBLIC_DATA_DIR = APP_ROOT / "public" / "data"
SNAPSHOT_OUT = PUBLIC_DATA_DIR / "p48-snapshot.json"
SIGNAL_OUT = PUBLIC_DATA_DIR / "p48-signal.json"
KLINES_OUT = PUBLIC_DATA_DIR / "p48-klines.json"

DASHBOARD_P48_URL = "https://wangqiuquan.github.io/gv100-public/#p48"
DASHBOARD_P48_CF_URL = "https://gv100-public.wangqiuquan.workers.dev/#p48"
P48_CHART_BASE_URL = "https://wangqiuquan.github.io/gv100-public/data/charts/p48-daily-card.png"

RELEASE_DATE = "2026-12-25"
P48_MIN_HOLD = 8
P48_MAX_HOLD = 65
P48_STOP_PCT = 0.16
S14_MIN_HOLD = 3
S14_MAX_HOLD = 35
S14_STOP_PCT = 0.20

REASON_ZH: dict[str, str] = {
    "VAL_TARGET_22": "估值修复+22%止盈",
    "B60_WARM_18": "宽度回暖+18%止盈",
    "THESIS_INVALID": "基本面证伪",
    "CATASTROPHIC_STOP": "风控熔断止损",
    "MAX_HOLD": "到期退出",
    "BREADTH_NORM": "冰点宽度修复止盈",
    "DELIST": "退市清算",
}

ALL_DISPLAY_STRATS: tuple[str, ...] = (
    "P48_10K_CB70_G30",
    "P48_10K_RELAY_CB70_G30",
    "P48_10K_CASH",
    "P48_STD_B70_G30",
    "P48_STD_B50_G25_N25",
    "P48_STD_CASH",
)

SMALL_10K_STRATS: tuple[str, ...] = (
    "P48_10K_CB70_G30",
    "P48_10K_RELAY_CB70_G30",
    "P48_10K_CASH",
)

STD_STRATS: tuple[str, ...] = (
    "P48_STD_B70_G30",
    "P48_STD_B50_G25_N25",
    "P48_STD_CASH",
)

STRATEGY_GROUPS: list[dict[str, Any]] = [
    {
        "id": "small_10k",
        "label": "1万 · 2只（3套，含接力版）",
        "short_label": "1万 2只",
        "default_strategy_id": "P48_10K_CB70_G30",
        "default_capital": 10000,
        "max_slots": 2,
        "strategy_ids": list(SMALL_10K_STRATS),
    },
    {
        "id": "standard",
        "label": "标准版 · 8只（3套）",
        "short_label": "标准 8只",
        "default_strategy_id": "P48_STD_B70_G30",
        "default_capital": 200000,
        "max_slots": 8,
        "strategy_ids": list(STD_STRATS),
    },
]

SLEEVE_WEIGHTS: dict[str, dict[str, float]] = {
    "P48_10K_CB70_G30": {"USHJ511220": 0.70, "USHJ518880": 0.30},
    "P48_10K_RELAY_CB70_G30": {"USHJ511220": 0.70, "USHJ518880": 0.30},
    "P48_10K_CASH": {},
    "P48_STD_B70_G30": {"USHJ511010": 0.70, "USHJ518880": 0.30},
    "P48_STD_B50_G25_N25": {"USHJ511010": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
    "P48_STD_CASH": {},
}

STRATEGY_TITLES: dict[str, str] = {
    "P48_10K_CB70_G30": "P48 1万2槽 × 70城投债30金",
    "P48_10K_RELAY_CB70_G30": "P48×S14 接力1万 × 70城投30金",
    "P48_10K_CASH": "P48 1万2槽 · 纯现金空窗",
    "P48_STD_B70_G30": "P48 标准8槽 × 70国债30金",
    "P48_STD_B50_G25_N25": "P48 标准8槽 × 50债25金25纳",
    "P48_STD_CASH": "P48 标准8槽 · 纯现金空窗",
}

STRATEGY_BADGES: dict[str, str] = {
    "P48_10K_CB70_G30": "1万推荐 · 低波股息错峰",
    "P48_10K_RELAY_CB70_G30": "同账接力 · 冰点+非恐慌",
    "P48_10K_CASH": "1万纯股 · 零溢价基准",
    "P48_STD_B70_G30": "标准推荐 · 债金均衡",
    "P48_STD_B50_G25_N25": "全能配置 · 含25%纳指",
    "P48_STD_CASH": "标准纯股 · 零溢价基准",
}

STRATEGY_CONFIGS: dict[str, dict[str, Any]] = {
    "P48_10K_CB70_G30": {"group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "min_commission": 0.0, "is_relay": False, "cash_baseline_id": "P48_10K_CASH"},
    "P48_10K_RELAY_CB70_G30": {"group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "min_commission": 0.0, "is_relay": True, "cash_baseline_id": "P48_10K_CASH"},
    "P48_10K_CASH": {"group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "min_commission": 0.0, "is_relay": False, "cash_baseline_id": "P48_10K_CASH"},
    "P48_STD_B70_G30": {"group": "standard", "initial_capital": 1_000_000.0, "max_slots": 8, "min_commission": 5.0, "is_relay": False, "cash_baseline_id": "P48_STD_CASH"},
    "P48_STD_B50_G25_N25": {"group": "standard", "initial_capital": 1_000_000.0, "max_slots": 8, "min_commission": 5.0, "is_relay": False, "cash_baseline_id": "P48_STD_CASH"},
    "P48_STD_CASH": {"group": "standard", "initial_capital": 1_000_000.0, "max_slots": 8, "min_commission": 5.0, "is_relay": False, "cash_baseline_id": "P48_STD_CASH"},
}

MAX_EXT_FIN_PAGES = 15
MAX_DIV_PAGES = 20

EM_EXT_FIN_URL = (
    "https://datacenter-web.eastmoney.com/api/data/v1/get"
    "?reportName=RPT_LICO_FN_CPD"
    "&columns=SECURITY_CODE,NOTICE_DATE,TOTALOPERATEREVETZ,BASIC_EPS,MGJYXJJE,PARENT_NETPROFIT"
    "&pageNumber={page}&pageSize=500&sortColumns=NOTICE_DATE,SECURITY_CODE&sortTypes=-1,1"
)
EM_DIV_URL = (
    "https://datacenter-web.eastmoney.com/api/data/v1/get"
    "?reportName=RPT_SHAREBONUS_DET"
    "&columns=SECURITY_CODE,EX_DIVIDEND_DATE,PRETAX_BONUS_RMB"
    "&filter=(EX_DIVIDEND_DATE<='{max_date}')"
    "&pageNumber={page}&pageSize=500&sortColumns=EX_DIVIDEND_DATE,SECURITY_CODE&sortTypes=-1,1"
)


def _fetch_incremental_ext_financials(
    ext_df: pd.DataFrame,
    last_ext_fin_date: str,
    *,
    max_pages: int = MAX_EXT_FIN_PAGES,
) -> tuple[pd.DataFrame, str]:
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    sym_set = set(ext_df["symbol"].astype(str))
    updates: dict[str, dict[str, Any]] = {}
    max_dt = last_ext_fin_date
    reached_end = False
    try:
        with httpx.Client(timeout=12.0, headers=headers) as client:
            for page in range(1, max_pages + 1):
                r = client.get(EM_EXT_FIN_URL.format(page=page))
                r.raise_for_status()
                rows = ((r.json().get("result") or {}).get("data")) or []
                if not rows:
                    reached_end = True
                    break
                stop_early = False
                for row in rows:
                    nd = str(row.get("NOTICE_DATE") or "")[:10]
                    if not nd or len(nd) < 10:
                        continue
                    if nd <= last_ext_fin_date:
                        stop_early = True
                        break
                    code = str(row.get("SECURITY_CODE") or "")
                    sym = f"sh.{code}" if code.startswith("60") else (f"sz.{code}" if code.startswith("00") else "")
                    if not sym or sym not in sym_set:
                        continue
                    yoy_rev = row.get("TOTALOPERATEREVETZ")
                    eps = row.get("BASIC_EPS")
                    ocf = row.get("MGJYXJJE")
                    np_raw = row.get("PARENT_NETPROFIT")
                    ocf_to_np = math.nan
                    if eps is not None and ocf is not None and np_raw is not None:
                        ef, of, nf = float(eps), float(ocf), float(np_raw)
                        if abs(ef) >= 1e-4 and nf > 0:
                            ocf_to_np = max(-10.0, min(20.0, of / ef))
                    max_dt = max(max_dt, nd)
                    if sym not in updates or nd >= updates[sym]["pub_date"]:
                        updates[sym] = {
                            "pub_date": nd,
                            "yoy_rev": float(yoy_rev) if yoy_rev is not None else math.nan,
                            "ocf_to_np": ocf_to_np,
                        }
                if stop_early:
                    reached_end = True
                    break
                time.sleep(0.12)
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[update_p48] WARN: incremental ext financials skipped ({exc})", flush=True)
        return ext_df, last_ext_fin_date
    next_ext_fin_date = max_dt if reached_end else last_ext_fin_date
    if not reached_end:
        print(
            f"[update_p48] WARN: ext financials pagination hit cap ({max_pages} pages) before reaching "
            f"{last_ext_fin_date}; keeping last_ext_fin_date={last_ext_fin_date} to avoid skipping filings.",
            flush=True,
        )
    if not updates:
        return ext_df, next_ext_fin_date
    out = ext_df.copy()
    for idx, r in out.iterrows():
        u = updates.get(str(r["symbol"]))
        if not u:
            continue
        out.at[idx, "last_ext_fin_date"] = u["pub_date"]
        if math.isfinite(u["yoy_rev"]):
            out.at[idx, "yoy_rev"] = round(u["yoy_rev"], 4)
        if math.isfinite(u["ocf_to_np"]):
            out.at[idx, "ocf_to_np"] = round(u["ocf_to_np"], 4)
    print(f"[update_p48] Updated {len(updates)} ext financial records through {max_dt} (watermark={next_ext_fin_date})", flush=True)
    return out, next_ext_fin_date


def _fetch_incremental_dividends(
    ext_df: pd.DataFrame,
    last_div_date: str,
    max_allowed_date: str,
    *,
    events_path: Path | None = None,
    max_pages: int = MAX_DIV_PAGES,
) -> tuple[pd.DataFrame, str]:
    """Fetch incremental ex-div payouts with rolling 365-day TTM expiry and safe pagination."""
    from datetime import timedelta

    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    sym_set = set(ext_df["symbol"].astype(str))
    cutoff_str = (date.fromisoformat(max_allowed_date) - timedelta(days=365)).isoformat()

    events_by_sym: dict[str, list[list[Any]]] = {}
    if events_path is not None and events_path.is_file():
        try:
            raw_ev = json.loads(events_path.read_text(encoding="utf-8"))
            if isinstance(raw_ev, dict):
                events_by_sym = {
                    str(k): [[str(p[0]), float(p[1])] for p in v if isinstance(p, (list, tuple)) and len(p) >= 2]
                    for k, v in raw_ev.items()
                    if isinstance(v, list)
                }
        except (OSError, ValueError, TypeError) as exc:
            print(f"[update_p48] WARN: failed to load dividend events sidecar ({exc})", flush=True)

    new_events: dict[str, list[tuple[str, float]]] = {}
    max_dt = last_div_date
    reached_end = False
    try:
        with httpx.Client(timeout=12.0, headers=headers) as client:
            for page in range(1, max_pages + 1):
                r = client.get(EM_DIV_URL.format(page=page, max_date=max_allowed_date))
                r.raise_for_status()
                rows = ((r.json().get("result") or {}).get("data")) or []
                if not rows:
                    reached_end = True
                    break
                stop_early = False
                for row in rows:
                    exd = str(row.get("EX_DIVIDEND_DATE") or "")[:10]
                    if not exd or len(exd) < 10:
                        continue
                    if exd > max_allowed_date:
                        continue
                    if exd <= last_div_date:
                        stop_early = True
                        break
                    code = str(row.get("SECURITY_CODE") or "")
                    sym = f"sh.{code}" if code.startswith("60") else (f"sz.{code}" if code.startswith("00") else "")
                    bonus = row.get("PRETAX_BONUS_RMB")
                    if not sym or sym not in sym_set or bonus is None:
                        continue
                    bf = float(bonus)
                    if bf > 0:
                        new_events.setdefault(sym, []).append((exd, bf))
                        max_dt = max(max_dt, exd)
                if stop_early:
                    reached_end = True
                    break
                time.sleep(0.12)
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[update_p48] WARN: incremental dividends skipped ({exc})", flush=True)
        return ext_df, last_div_date

    next_div_date = max_dt if reached_end else last_div_date
    if not reached_end:
        print(
            f"[update_p48] WARN: dividend pagination hit cap ({max_pages} pages) before reaching "
            f"{last_div_date}; keeping last_div_date={last_div_date} to avoid skipping payouts.",
            flush=True,
        )

    out = ext_df.copy()
    expired_cnt = 0
    updated_cnt = 0
    for idx, r in out.iterrows():
        sym = str(r["symbol"])
        cur_b = float(r["ttm_bonus_per10"]) if pd.notna(r["ttm_bonus_per10"]) else 0.0
        cur_d = str(r["last_div_date"])[:10] if pd.notna(r["last_div_date"]) and str(r["last_div_date"]) else ""
        if sym in events_by_sym:
            ev_map: dict[tuple[str, float], list[Any]] = {
                (str(d), round(float(b), 6)): [str(d), float(b)] for d, b in events_by_sym[sym] if str(d)
            }
        elif cur_b > 0 and len(cur_d) == 10:
            # Backward-compatible seed for legacy parquet rows without a sidecar history.
            ev_map = {(cur_d, round(cur_b, 6)): [cur_d, cur_b]}
        else:
            ev_map = {}

        had_new = sym in new_events
        if had_new:
            for exd, bf in new_events[sym]:
                ev_map[(exd, round(bf, 6))] = [exd, bf]

        active_evs = sorted(
            (ev for ev in ev_map.values() if cutoff_str < ev[0] <= max_allowed_date),
            key=lambda x: x[0],
        )
        if active_evs or had_new or sym in events_by_sym:
            events_by_sym[sym] = active_evs
        elif cur_d and cur_d <= cutoff_str:
            events_by_sym.pop(sym, None)

        if had_new or sym in events_by_sym or (cur_b > 0 and cur_d and cur_d <= cutoff_str):
            new_ttm = round(sum(ev[1] for ev in active_evs), 4)
            if abs(new_ttm - cur_b) > 1e-6:
                if new_ttm < cur_b:
                    expired_cnt += 1
                out.at[idx, "ttm_bonus_per10"] = new_ttm
            if active_evs:
                latest_active_d = max(ev[0] for ev in active_evs)
                if latest_active_d > cur_d or had_new:
                    out.at[idx, "last_div_date"] = latest_active_d
            if had_new:
                updated_cnt += 1

    if events_path is not None and (updated_cnt > 0 or expired_cnt > 0 or not events_path.is_file()):
        events_path.parent.mkdir(parents=True, exist_ok=True)
        ev_tmp = events_path.with_suffix(".json.tmp")
        ev_tmp.write_text(json.dumps(events_by_sym, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        ev_tmp.replace(events_path)

    if updated_cnt or expired_cnt:
        print(
            f"[update_p48] Dividends updated={updated_cnt}, expired={expired_cnt} "
            f"(window=({cutoff_str}, {max_allowed_date}], watermark={next_div_date})",
            flush=True,
        )
    return out, next_div_date


def _step_forward_day(
    day_str: str,
    bars_up_to_d: pd.DataFrame,
    fund_df: pd.DataFrame,
    ext_df: pd.DataFrame,
    etf_aligned_small: dict[str, dict[str, dict[str, float]]],
    etf_aligned_std: dict[str, dict[str, dict[str, float]]],
    state: dict[str, Any],
    macro_before: list[list[Any]],
    name_map: dict[str, str],
    target_vids: list[str],
    bar_date_idx: dict[str, int],
) -> list[Any]:
    day_obj = date.fromisoformat(day_str)
    tail65 = bars_up_to_d.groupby("symbol", sort=False).tail(65)
    last_bar = tail65.groupby("symbol", sort=False).tail(1).set_index("symbol")
    prev_bar = (
        tail65.groupby("symbol", sort=False).nth(-2).set_index("symbol")
        if len(tail65) > len(last_bar)
        else last_bar.iloc[0:0]
    )

    tail20 = tail65.groupby("symbol", sort=False).tail(20)
    ma20 = tail20.groupby("symbol", sort=False)["hfq_close"].agg(["mean", "count"])
    ma20_s = ma20["mean"].where(ma20["count"] >= 20)
    adv20 = tail20.groupby("symbol", sort=False)["amount"].agg(["mean", "count"])
    adv20_s = adv20["mean"].where(adv20["count"] >= 20)

    tail60 = tail65.groupby("symbol", sort=False).tail(60)
    ma60 = tail60.groupby("symbol", sort=False)["hfq_close"].agg(["mean", "count"])
    ma60_s = ma60["mean"].where(ma60["count"] >= 60)
    lo60 = tail60.groupby("symbol", sort=False)["hfq_low"].agg(["min", "count"])
    hi60 = tail60.groupby("symbol", sort=False)["hfq_high"].agg(["max", "count"])
    lo60_s = lo60["min"].where(lo60["count"] >= 20)
    hi60_s = hi60["max"].where(hi60["count"] >= 20)

    f_idx = fund_df.set_index("symbol")
    e_idx = ext_df.set_index("symbol")
    valid_syms = last_bar.index[(last_bar["trade_date"].astype(str) == day_str) & (last_bar["volume"] > 0)].tolist()

    above20 = tot20 = 0
    above60 = tot60 = 0
    ew_rets: list[float] = []
    for sym in valid_syms:
        age = int(f_idx.at[sym, "bar_index"]) if sym in f_idx.index else 0
        if age < 60:
            continue
        hc = float(last_bar.at[sym, "hfq_close"])
        m20 = float(ma20_s.get(sym, np.nan))
        if np.isfinite(m20) and m20 > 0:
            tot20 += 1
            if hc > m20:
                above20 += 1
        m60 = float(ma60_s.get(sym, np.nan))
        if np.isfinite(m60) and m60 > 0:
            tot60 += 1
            if hc > m60:
                above60 += 1
        if sym in prev_bar.index:
            phc = float(prev_bar.at[sym, "hfq_close"])
            if phc > 0:
                ew_rets.append(max(-0.22, min(0.22, hc / phc - 1.0)))

    pct_ma20 = (above20 / tot20) if tot20 > 0 else 0.5
    pct_ma60 = (above60 / tot60) if tot60 > 0 else 0.5
    ew_ret_1d = float(np.mean(ew_rets)) if ew_rets else 0.0

    b20_win = [float(x[1]) for x in macro_before[-19:] if x[1] is not None] + [pct_ma20]
    min_b20_20d = min(b20_win) if b20_win else pct_ma20
    prev_ew_idx = float(macro_before[-1][4]) if (macro_before and macro_before[-1][4] is not None) else 100.0
    ew_idx = prev_ew_idx * (1.0 + max(-0.22, min(0.22, ew_ret_1d)))
    ew_win = [float(x[4]) for x in macro_before[-119:] if x[4] is not None] + [ew_idx]
    ew_ma120 = (sum(ew_win) / len(ew_win)) if len(ew_win) >= 120 else None

    p48_gate_open = (
        pct_ma20 > 0.15
        and min_b20_20d > 0.12
        and pct_ma60 <= 0.40
        and ew_ma120 is not None
        and ew_idx >= 0.90 * ew_ma120
    )
    b20_last3 = b20_win[-3:]
    s14_panic_open = (pct_ma20 <= 0.12) or (bool(b20_last3) and min(b20_last3) <= 0.10 and ew_ret_1d > 0.0)
    b20_norm = pct_ma20 >= 0.60

    def _compute_vol_and_turn_std(sym: str, cap_yi: float, last_close: float) -> tuple[float, float]:
        sdf = tail20.loc[tail20["symbol"] == sym].sort_values("trade_date")
        if len(sdf) < 15:
            return math.nan, math.nan
        hc_arr = sdf["hfq_close"].to_numpy(dtype=float)
        rets = np.diff(hc_arr) / np.where(hc_arr[:-1] > 0, hc_arr[:-1], np.nan)
        rets = rets[np.isfinite(rets)]
        vol20 = float(np.std(rets, ddof=1)) if len(rets) >= 14 else math.nan
        cl_arr = sdf["close"].to_numpy(dtype=float)
        amt_arr = sdf["amount"].to_numpy(dtype=float)
        if last_close > 0 and cap_yi > 0:
            est_cap = cap_yi * (cl_arr / last_close) * 1e8
            turn = np.where(est_cap > 0, amt_arr / est_cap, np.nan)
            turn = turn[np.isfinite(turn)]
            turn_std = float(np.std(turn, ddof=1)) if len(turn) >= 15 else math.nan
        else:
            turn_std = math.nan
        return vol20, turn_std

    ranked_p48: list[dict[str, Any]] = []
    if p48_gate_open:
        rows = []
        for sym in valid_syms:
            if sym not in f_idx.index or sym not in e_idx.index:
                continue
            fr = f_idx.loc[sym]
            er = e_idx.loc[sym]
            if bool(fr["is_st"]) or int(fr["bar_index"]) < 250:
                continue
            cl = float(last_bar.at[sym, "close"])
            hc = float(last_bar.at[sym, "hfq_close"])
            m20 = float(ma20_s.get(sym, np.nan))
            av = float(adv20_s.get(sym, np.nan))
            l60 = float(lo60_s.get(sym, np.nan))
            h60 = float(hi60_s.get(sym, np.nan))
            if cl <= 3.0 or not all(np.isfinite(v) and v > 0 for v in (m20, av, l60, h60)) or av < 30e6 or h60 <= l60:
                continue
            dist20 = hc / m20 - 1.0
            pos60 = (hc - l60) / (h60 - l60)
            if dist20 > -0.06 or pos60 > 0.25:
                continue
            if sym not in prev_bar.index:
                continue
            phc = float(prev_bar.at[sym, "hfq_close"])
            if phc <= 0 or (hc / phc - 1.0) <= 0.0:
                continue
            cap = float(fr["cap_yi"]) if pd.notna(fr["cap_yi"]) else math.nan
            ann_np = float(fr["ann_np_yi"]) if pd.notna(fr["ann_np_yi"]) else math.nan
            ocf = float(fr["ocf_per_share"]) if pd.notna(fr["ocf_per_share"]) else math.nan
            ep = float(fr["pit_ep"]) if pd.notna(fr["pit_ep"]) else math.nan
            ocf_to_np = float(er["ocf_to_np"]) if pd.notna(er["ocf_to_np"]) else math.nan
            yoy_rev = float(er["yoy_rev"]) if pd.notna(er["yoy_rev"]) else math.nan
            ttm_b = float(er["ttm_bonus_per10"]) if pd.notna(er["ttm_bonus_per10"]) else 0.0
            div_y = max(0.0, min(0.25, ttm_b / (cl * 10.0))) if cl > 0.01 else 0.0
            if not all(np.isfinite(v) for v in (cap, ann_np, ocf, ep, ocf_to_np, yoy_rev)):
                continue
            if cap < 30.0 or ann_np < 2.0 or ocf <= 0.0 or ep < 0.06 or ocf_to_np < 0.80 or yoy_rev < 0.0 or div_y < 0.035:
                continue
            sym_df = bars_up_to_d.loc[bars_up_to_d["symbol"] == sym]
            if compute_weekly_dist_warn(sym_df):
                continue
            vol20, turn_std = _compute_vol_and_turn_std(sym, cap, cl)
            if not (np.isfinite(vol20) and np.isfinite(turn_std)):
                continue
            rows.append(
                {
                    "symbol": sym,
                    "entry_leg": "P48_1",
                    "name": str(fr["name"]),
                    "pub_date": str(fr["pub_date"]),
                    "close": cl,
                    "ep": ep,
                    "div_yield": div_y,
                    "dist_ma20": dist20,
                    "vol_20d": vol20,
                    "turn_std_20d": turn_std,
                }
            )
        if rows:
            cdf = pd.DataFrame(rows)
            cdf["score"] = (
                0.40 * (-cdf["turn_std_20d"]).rank(pct=True)
                + 0.35 * (-cdf["vol_20d"]).rank(pct=True)
                + 0.25 * cdf["ep"].rank(pct=True)
            )
            ranked_p48 = cdf.sort_values(["score", "symbol"], ascending=[False, True]).to_dict("records")

    ranked_s14: list[dict[str, Any]] = []
    if any(STRATEGY_CONFIGS[v]["is_relay"] for v in target_vids) and s14_panic_open and not b20_norm:
        rows = []
        for sym in valid_syms:
            if sym not in f_idx.index:
                continue
            fr = f_idx.loc[sym]
            if bool(fr["is_st"]) or int(fr["bar_index"]) < 250:
                continue
            cl = float(last_bar.at[sym, "close"])
            hc = float(last_bar.at[sym, "hfq_close"])
            m20 = float(ma20_s.get(sym, np.nan))
            av = float(adv20_s.get(sym, np.nan))
            if cl <= 3.0 or not np.isfinite(m20) or m20 <= 0 or not np.isfinite(av) or av < 30e6:
                continue
            dist20 = hc / m20 - 1.0
            if dist20 > -0.08:
                continue
            if sym in prev_bar.index:
                phc = float(prev_bar.at[sym, "hfq_close"])
                if phc > 0 and (hc / phc - 1.0) <= -0.05:
                    continue
            cap = float(fr["cap_yi"]) if pd.notna(fr["cap_yi"]) else math.nan
            ann_np = float(fr["ann_np_yi"]) if pd.notna(fr["ann_np_yi"]) else math.nan
            ann_rev = float(fr["ann_rev_yi"]) if pd.notna(fr["ann_rev_yi"]) else math.nan
            ocf = float(fr["ocf_per_share"]) if pd.notna(fr["ocf_per_share"]) else math.nan
            roe = float(fr["roe_avg"]) if pd.notna(fr["roe_avg"]) else math.nan
            ep = float(fr["pit_ep"]) if pd.notna(fr["pit_ep"]) else math.nan
            if not all(np.isfinite(v) for v in (cap, ann_np, ann_rev, ocf, roe, ep)):
                continue
            if cap < 50.0 or ann_np < 2.0 or ann_rev < 10.0 or ocf <= 0.0 or ep < 0.04:
                continue
            sym_df = bars_up_to_d.loc[bars_up_to_d["symbol"] == sym]
            if compute_weekly_dist_warn(sym_df):
                continue
            rows.append(
                {
                    "symbol": sym,
                    "entry_leg": "S14_1B",
                    "name": str(fr["name"]),
                    "pub_date": str(fr["pub_date"]),
                    "close": cl,
                    "ep": ep,
                    "div_yield": 0.0,
                    "dist_ma20": dist20,
                    "vol_20d": 0.0,
                    "roe": roe,
                }
            )
        if rows:
            cdf = pd.DataFrame(rows)
            cdf["score"] = (
                0.40 * cdf["ep"].rank(pct=True)
                + 0.30 * cdf["roe"].rank(pct=True)
                + 0.30 * (-cdf["dist_ma20"]).rank(pct=True)
            )
            ranked_s14 = cdf.sort_values(["score", "symbol"], ascending=[False, True]).to_dict("records")

    for vid in target_vids:
        cfg = STRATEGY_CONFIGS[vid]
        etf_aligned = etf_aligned_small if cfg["group"] == "small_10k" else etf_aligned_std
        max_slots = int(cfg["max_slots"])
        min_comm = float(cfg["min_commission"])
        init_cap = float(cfg["initial_capital"])
        is_relay = bool(cfg["is_relay"])
        w_tgt = SLEEVE_WEIGHTS[vid]

        st = state["strategies"][vid]
        cash = float(st["cash"])
        held = st["held_stocks"]
        etf_held = st["etf_held"]
        etf_cost = st["etf_cost_basis"]
        etf_mark = st["etf_last_mark"]
        last_exits = st.get("last_exit_dates", {})
        cur_camp = st.get("cur_campaign")

        # 1a. Execute queued sells
        sell_map = {q["symbol"]: q for q in st.get("queued_sell_next", [])}
        still_held = []
        for pos in held:
            sym = pos["symbol"]
            if sym in sell_map and sym in last_bar.index and float(last_bar.at[sym, "volume"]) > 0 and pos["entry_date"] < day_str:
                if _bar_is_limit_move(last_bar, prev_bar, sym, direction="down"):
                    still_held.append(pos)
                    continue
                op_px = float(last_bar.at[sym, "open"])
                px = op_px * (1.0 - SLIP)
                fac = float(last_bar.at[sym, "adjust_factor"])
                ratio = fac / pos["entry_fac"] if pos["entry_fac"] > 0 else 1.0
                gross_notional = pos["shares_left"] * px * ratio
                fee = a_share_fee_custom(gross_notional, day_obj, is_sell=True, min_comm=min_comm)
                proceeds = gross_notional - fee
                cash += proceeds
                net_pnl = pos["received"] + proceeds - pos["cost"]
                net_ret = net_pnl / pos["cost"] if pos["cost"] > 0 else 0.0
                st["forward_closed_trades"].append(
                    {
                        "symbol": sym,
                        "name": name_map.get(sym, sym),
                        "entry_leg": pos.get("entry_leg", "P48_1"),
                        "pub_date": pos["pub_date"],
                        "signal_date": pos["signal_date"],
                        "entry_date": pos["entry_date"],
                        "exit_date": day_str,
                        "entry_px": round(pos["entry_px"], 3),
                        "exit_px": round(px * ratio, 3),
                        "hold_days": int(pos["hold_days"]),
                        "net_ret_pct": round(net_ret * 100.0, 2),
                        "net_pnl": round(net_pnl, 2),
                        "reason": sell_map[sym]["reason"],
                        "kline_key": f"{sym}|{pos['entry_date']}|{day_str}",
                    }
                )
                if cur_camp is not None:
                    cur_camp["n_trades"] = int(cur_camp.get("n_trades", 0)) + 1
                    cur_camp["realized_pnl"] = float(cur_camp.get("realized_pnl", 0.0)) + net_pnl
                last_exits[sym] = day_str
            else:
                still_held.append(pos)
        held = still_held
        st["queued_sell_next"] = [q for q in st.get("queued_sell_next", []) if q["symbol"] in {p["symbol"] for p in held}]

        if cur_camp is not None and len(held) == 0:
            open_etf_v = sum(
                q * (etf_aligned[s][day_str]["open"] if (s in etf_aligned and day_str in etf_aligned[s]) else etf_mark.get(s, 0.0))
                for s, q in etf_held.items()
            )
            c_pnl = float(cur_camp["realized_pnl"]) if w_tgt else ((cash + open_etf_v) - float(cur_camp["start_nav"]))
            st["forward_closed_campaigns"].append(
                {
                    "start_date": cur_camp["start_date"],
                    "end_date": day_str,
                    "holding_bars": int(cur_camp.get("holding_bars", 1)),
                    "n_trades": int(cur_camp.get("n_trades", 0)),
                    "campaign_ret_pct": round(c_pnl / float(cur_camp["start_nav"]) * 100.0, 2) if float(cur_camp["start_nav"]) > 0 else 0.0,
                    "campaign_pnl": round(c_pnl, 2),
                }
            )
            cur_camp = None

        # 1b. Execute queued ETF target transitions
        # Guard defensive ETF entry (`bool(etf_target)`) so it waits until stuck stock sells clear.
        etf_target = st.get("queued_etf_target_next")
        if etf_target is not None and (not etf_target or not held):
            st["queued_etf_target_next"] = None
            open_etf_v = sum(
                q * (etf_aligned[s][day_str]["open"] if (s in etf_aligned and day_str in etf_aligned[s]) else etf_mark.get(s, 0.0))
                for s, q in etf_held.items()
            )
            open_total = cash + open_etf_v
            desired: dict[str, int] = {}
            for s, w in etf_target.items():
                if w > 0 and s in etf_aligned and day_str in etf_aligned[s]:
                    px_b = etf_aligned[s][day_str]["open"] * (1.0 + SLIP)
                    desired[s] = 100 * floor((open_total * w) / (100.0 * px_b)) if px_b > 0 else 0
                elif w > 0:
                    desired[s] = int(etf_held.get(s, 0))
            for s in list(etf_held):
                cur_q = int(etf_held[s])
                sell_q = cur_q - desired.get(s, 0)
                if sell_q <= 0 or s not in etf_aligned or day_str not in etf_aligned[s]:
                    continue
                px_s = etf_aligned[s][day_str]["open"] * (1.0 - SLIP)
                notional = sell_q * px_s
                fee = etf_fee_custom(notional, min_comm=min_comm)
                avg_c = etf_cost.get(s, 0.0) / cur_q if cur_q > 0 else 0.0
                etf_cost[s] = max(0.0, etf_cost.get(s, 0.0) - avg_c * sell_q)
                cash += notional - fee
                if cur_q - sell_q == 0:
                    del etf_held[s]
                    etf_cost[s] = 0.0
                else:
                    etf_held[s] = cur_q - sell_q
            if etf_target:
                for s, tgt_q in desired.items():
                    cur_q = int(etf_held.get(s, 0))
                    buy_q = tgt_q - cur_q
                    if buy_q <= 0 or s not in etf_aligned or day_str not in etf_aligned[s]:
                        continue
                    px_b = etf_aligned[s][day_str]["open"] * (1.0 + SLIP)
                    while buy_q > 0 and (buy_q * px_b + etf_fee_custom(buy_q * px_b, min_comm=min_comm)) > cash:
                        buy_q -= 100
                    if buy_q <= 0:
                        continue
                    notional = buy_q * px_b
                    fee = etf_fee_custom(notional, min_comm=min_comm)
                    cash -= notional + fee
                    etf_held[s] = cur_q + buy_q
                    etf_cost[s] = etf_cost.get(s, 0.0) + notional + fee
                    etf_mark[s] = round(etf_aligned[s][day_str]["open"], 4)

        # 1c. Execute queued buys
        held_syms = {p["symbol"] for p in held}
        for qb in st.get("queued_buy_next", []):
            sym = qb["symbol"]
            if sym in held_syms or len(held) >= max_slots:
                continue
            if sym not in last_bar.index or float(last_bar.at[sym, "volume"]) <= 0:
                continue
            if _bar_is_limit_move(last_bar, prev_bar, sym, direction="up"):
                continue
            op_px = float(last_bar.at[sym, "open"])
            px = op_px * (1.0 + SLIP)
            if px <= 0:
                continue
            use_budget = min(float(qb["budget"]), cash)
            bar_to = _bar_turnover(last_bar, sym)
            if bar_to > 0.0:
                use_budget = min(use_budget, 0.05 * bar_to)
            want = 100 * floor(use_budget / (100.0 * px))
            q = want
            while q > 0 and (q * px + a_share_fee_custom(q * px, day_obj, is_sell=False, min_comm=min_comm)) > cash:
                q -= 100
            if q <= 0:
                continue
            notional = q * px
            fee = a_share_fee_custom(notional, day_obj, is_sell=False, min_comm=min_comm)
            if cur_camp is None:
                open_etf_v = sum(
                    qq * (etf_aligned[s][day_str]["open"] if (s in etf_aligned and day_str in etf_aligned[s]) else etf_mark.get(s, 0.0))
                    for s, qq in etf_held.items()
                )
                cur_camp = {"start_date": day_str, "start_nav": round(cash + open_etf_v, 2), "n_trades": 0, "realized_pnl": 0.0, "holding_bars": 0}
            cash -= notional + fee
            entry_fac = float(last_bar.at[sym, "adjust_factor"])
            entry_hfq = px * entry_fac
            fr = f_idx.loc[sym] if sym in f_idx.index else None
            held.append(
                {
                    "symbol": sym,
                    "entry_leg": qb.get("entry_leg", "P48_1"),
                    "pub_date": str(fr["pub_date"]) if fr is not None else day_str,
                    "signal_date": qb["signal_date"],
                    "entry_date": day_str,
                    "entry_px": round(px, 4),
                    "entry_fac": round(entry_fac, 6),
                    "entry_hfq": round(entry_hfq, 6),
                    "mark_hfq": round(entry_hfq, 6),
                    "mark_raw": round(px, 4),
                    "hold_days": 0,
                    "shares": q,
                    "shares_left": q,
                    "cost": round(notional + fee, 2),
                    "received": 0.0,
                    "entry_ep": round(float(qb.get("ep", 0.0)), 5),
                    "entry_div": round(float(qb.get("div_yield", 0.0)), 5),
                    "entry_dist_ma20": round(float(qb.get("dist_ma20", 0.0)), 5),
                    "entry_vol20": round(float(qb.get("vol_20d", 0.0)), 5),
                }
            )
            held_syms.add(sym)
        st["queued_buy_next"] = []

        # 2. EOD mark-to-market
        stock_val = 0.0
        for pos in held:
            if pos["entry_date"] < day_str:
                pos["hold_days"] = int(pos["hold_days"]) + 1
            sym = pos["symbol"]
            if sym in last_bar.index and float(last_bar.at[sym, "volume"]) > 0:
                hc = float(last_bar.at[sym, "hfq_close"])
                pos["mark_hfq"] = round(hc, 6)
                pos["mark_raw"] = round(hc / pos["entry_fac"], 4) if pos["entry_fac"] > 0 else pos["mark_raw"]
            stock_val += pos["shares_left"] * pos["mark_raw"]
        if cur_camp is not None:
            cur_camp["holding_bars"] = int(cur_camp.get("holding_bars", 0)) + 1

        etf_val = 0.0
        for s, q in etf_held.items():
            if s in etf_aligned and day_str in etf_aligned[s]:
                etf_mark[s] = round(etf_aligned[s][day_str]["close"], 4)
            etf_val += q * etf_mark.get(s, 0.0)

        nav = cash + stock_val + etf_val
        st["forward_nav_points"].append([day_str, round(nav / init_cap, 5)])

        # 3. EOD exit signals strictly by originating leg
        queued_sells = list(st.get("queued_sell_next", []))
        already_selling = {q["symbol"] for q in queued_sells}
        for pos in held:
            sym = pos["symbol"]
            if sym in already_selling:
                continue
            leg = pos.get("entry_leg", "P48_1")
            stop_pct = S14_STOP_PCT if leg == "S14_1B" else P48_STOP_PCT
            min_h = S14_MIN_HOLD if leg == "S14_1B" else P48_MIN_HOLD
            max_h = S14_MAX_HOLD if leg == "S14_1B" else P48_MAX_HOLD
            reason = None
            fr = f_idx.loc[sym] if sym in f_idx.index else None
            if fr is not None and (
                bool(fr["is_st"])
                or (pd.notna(fr["ocf_per_share"]) and float(fr["ocf_per_share"]) <= 0.0)
                or (pd.notna(fr["ann_np_yi"]) and float(fr["ann_np_yi"]) <= 0.0)
            ):
                reason = "THESIS_INVALID"
            elif pos["mark_hfq"] <= pos["entry_hfq"] * (1.0 - stop_pct):
                reason = "CATASTROPHIC_STOP"
            elif pos["hold_days"] >= min_h:
                if leg == "S14_1B":
                    if b20_norm:
                        reason = "BREADTH_NORM"
                else:
                    l60 = float(lo60_s.get(sym, np.nan))
                    h60 = float(hi60_s.get(sym, np.nan))
                    hc = float(last_bar.at[sym, "hfq_close"]) if sym in last_bar.index else np.nan
                    pos60 = ((hc - l60) / (h60 - l60)) if (np.isfinite(l60) and np.isfinite(h60) and h60 > l60 and np.isfinite(hc)) else np.nan
                    if np.isfinite(pos60) and pos60 >= 0.85 and pos["mark_hfq"] >= pos["entry_hfq"] * 1.22:
                        reason = "VAL_TARGET_22"
                    elif pct_ma60 >= 0.72 and pos["mark_hfq"] >= pos["entry_hfq"] * 1.18:
                        reason = "B60_WARM_18"
            if reason is None and pos["hold_days"] >= max_h:
                reason = "MAX_HOLD"
            if reason is not None:
                queued_sells.append({"symbol": sym, "signal_date": day_str, "reason": reason})
                already_selling.add(sym)
        st["queued_sell_next"] = queued_sells

        # 4. EOD entry signals
        entering = False
        avail_slots = max(0, max_slots - len(held))
        chosen_cands = (
            ranked_s14
            if (is_relay and s14_panic_open and not b20_norm and ranked_s14)
            else (ranked_p48 if p48_gate_open else [])
        )
        if avail_slots > 0 and chosen_cands:
            picks = []
            slot_budget = nav / max_slots
            for cand in chosen_cands:
                if len(picks) >= avail_slots:
                    break
                sym = cand["symbol"]
                if sym in held_syms:
                    continue
                if _is_in_cooldown(last_exits.get(sym), day_str, bar_date_idx, cooldown_days=COOLDOWN_DAYS):
                    continue
                if 100.0 * float(cand["close"]) * (1.0 + SLIP) > slot_budget * 0.98:
                    continue
                picks.append(
                    {
                        "symbol": sym,
                        "name": cand["name"],
                        "entry_leg": cand["entry_leg"],
                        "signal_date": day_str,
                        "budget": round(slot_budget, 2),
                        "close": round(float(cand["close"]), 3),
                        "ep": round(float(cand["ep"]), 5),
                        "div_yield": round(float(cand["div_yield"]), 5),
                        "dist_ma20": round(float(cand["dist_ma20"]), 5),
                        "vol_20d": round(float(cand["vol_20d"]), 5),
                    }
                )
            if picks:
                st["queued_buy_next"] = picks
                entering = True

        # 5. Idle defensive ETF sleeve scheduling
        if w_tgt:
            if entering or len(st.get("queued_buy_next", [])) > 0:
                st["queued_etf_target_next"] = {} if etf_held else None
            elif len(held) == 0:
                need = not etf_held or set(etf_held) != set(w_tgt) or any(
                    abs((etf_held.get(s, 0) * etf_mark.get(s, 0.0) / nav) - w) >= DRIFT_THRESHOLD
                    for s, w in w_tgt.items()
                )
                if need:
                    st["queued_etf_target_next"] = dict(w_tgt)

        st["cash"] = round(cash, 2)
        st["held_stocks"] = held
        st["etf_held"] = etf_held
        st["etf_cost_basis"] = etf_cost
        st["etf_last_mark"] = etf_mark
        st["cur_campaign"] = cur_camp
        st["last_exit_dates"] = last_exits
        st["as_of_date"] = day_str

    return [
        day_str,
        round(pct_ma20, 4),
        round(min_b20_20d, 4),
        round(pct_ma60, 4),
        round(ew_idx, 4),
        round(ew_ma120, 4) if ew_ma120 is not None else None,
        round(ew_ret_1d * 100.0, 3),
    ]


def validate_p48_snapshot(snapshot: dict[str, Any]) -> None:
    meta = snapshot.get("meta") or {}
    if meta.get("release_date") != RELEASE_DATE:
        raise ValueError(f"Invalid P48 release_date: {meta.get('release_date')}")
    macro = snapshot.get("macro") or {}
    b20 = macro.get("latest_pct_above_ma20")
    if b20 is None or not (0.0 <= float(b20) <= 1.0):
        raise ValueError(f"Invalid P48 breadth pct_above_ma20: {b20}")
    strats = snapshot.get("strategies") or {}
    for sid in ALL_DISPLAY_STRATS:
        if sid not in strats or not strats[sid].get("curve"):
            raise ValueError(f"Missing or empty P48 strategy curve: {sid}")


def _extend_benchmarks(
    hist_benchmarks: dict[str, Any],
    etf_aligned_small: dict[str, dict[str, dict[str, float]]],
    etf_aligned_std: dict[str, dict[str, dict[str, float]]],
    target_dates: list[str],
) -> dict[str, Any]:
    specs = {
        "BENCH_CB70_G30": (SLEEVE_WEIGHTS["P48_10K_CB70_G30"], etf_aligned_small),
        "BENCH_BOND70_GOLD30": (SLEEVE_WEIGHTS["P48_STD_B70_G30"], etf_aligned_std),
        "BENCH_BOND50_GOLD25_NDX25": (SLEEVE_WEIGHTS["P48_STD_B50_G25_N25"], etf_aligned_std),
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
                curve.append([d_str, round(nav, 5)])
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
            "entry_leg": str(q.get("entry_leg") or "P48_1"),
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
        idle_etfs.append(
            {
                "code": sym[-6:],
                "name": ETF_META.get(sym, sym),
                "weight_pct": round(float(w) * 100.0, 0),
                "lots": lots,
            }
        )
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
                "entry_leg": str(h.get("entry_leg") or "P48_1"),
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
        for b in tier["queued_buys"]:
            tag = "冰点S14" if b["entry_leg"] == "S14_1B" else "低波P48"
            out.append(f"- 明日买入 [{tag}] `{b['code']}` {b['name']} `{b['lots']}`手 @≈¥{b['close']:.2f}")
    elif tier["queued_sells"]:
        for s in tier["queued_sells"]:
            out.append(f"- 明日卖出 `{s['code']}` {s['name']}（{s['reason_zh']}）")
    elif tier["held_summary"]:
        hs = "、".join(f"`{h['code']}`{h['name']}({h['ret_pct']:+.1f}%)" for h in tier["held_summary"])
        out.append(f"- 持有中：{hs}")
    elif tier["idle_etf_lots"]:
        es = " / ".join(f"{e['code']}{e['name']} {e['lots']}手" for e in tier["idle_etf_lots"])
        out.append(f"- 空窗期底仓：{es}")
    else:
        out.append("- 空窗期：持有现金")
    return out


def build_p48_signal_digest(snapshot: dict[str, Any]) -> dict[str, Any]:
    dt = str(snapshot["meta"]["latest_trade_date"])
    macro = snapshot["macro"]
    t_10k = _summarize_tier(snapshot, "P48_10K_CB70_G30", 10_000.0, 2)
    t_relay = _summarize_tier(snapshot, "P48_10K_RELAY_CB70_G30", 10_000.0, 2)
    t_std = _summarize_tier(snapshot, "P48_STD_B70_G30", 200_000.0, 8)
    has_action = any(
        bool(t and (t["queued_buys"] or t["queued_sells"]))
        for t in (t_10k, t_relay, t_std)
    )
    urgency = "action" if has_action else "idle"
    gate_lbl = "开启" if macro["p48_gate_open"] else "关闭"
    title = (
        f"【P48低波股息·{'调仓信号' if has_action else '观察'}】{dt} 门禁{gate_lbl}"
        f"（B20={macro['latest_pct_above_ma20']*100:.1f}% / B60={macro['latest_pct_above_ma60']*100:.1f}%）"
    )
    short_txt = f"P48 {dt} 门禁{gate_lbl} B20={macro['latest_pct_above_ma20']*100:.1f}% B60={macro['latest_pct_above_ma60']*100:.1f}%"
    ver = dt.replace("-", "")
    md_lines = [
        f"![P48低波股息日报]({P48_CHART_BASE_URL}?v={ver})",
        "",
        f"> **{dt}** ｜ 站上MA20 `{macro['latest_pct_above_ma20']*100:.1f}%` ｜ 近20日最低 `{macro['latest_min_b20_20d']*100:.1f}%` ｜ 站上MA60 `{macro['latest_pct_above_ma60']*100:.1f}%` ｜ 等权/MA120 `{macro['latest_ew_ratio']:.3f}`",
        f"> 与线上 M3 冰点狙击错峰关系：{macro['vs_m3_status']}",
        "",
        *_fmt_tier_lines("P48 1万·2槽（70城投债+30金）", t_10k),
        "",
        *_fmt_tier_lines("P48×S14 同账户接力 1万·2槽", t_relay),
        "",
        *_fmt_tier_lines("P48 标准8槽（70国债+30金）", t_std),
        "",
        f"直连看板（免VPN）：{DASHBOARD_P48_URL}  ｜  备用：{DASHBOARD_P48_CF_URL}",
    ]
    return {
        "signal_id": f"P48:{dt}:{urgency}",
        "latest_trade_date": dt,
        "urgency": urgency,
        "has_trade_action": has_action,
        "summary_title": title[:95],
        "summary_short": short_txt[:64],
        "summary_markdown": "\n".join(md_lines),
        "p48_gate_open": bool(macro["p48_gate_open"]),
        "small_capital_10k": t_10k,
        "relay_10k": t_relay,
        "standard_8s": t_std,
    }


def main() -> None:
    t0 = time.monotonic()
    bars_path = M3_DATA_DIR / "m3_rolling_bars.parquet"
    fund_path = M3_DATA_DIR / "m3_fundamentals.parquet"
    ext_path = DATA_DIR / "p48_fundamentals_ext.parquet"
    hist_path = DATA_DIR / "p48_history_frozen.json"
    state_path = DATA_DIR / "p48_forward_state.json"
    hist_kl_path = DATA_DIR / "p48_historical_klines.json"

    for req in (bars_path, fund_path, ext_path, hist_path, state_path, hist_kl_path):
        if not req.is_file():
            raise SystemExit(f"[update_p48] Required file missing: {req}")

    bars_df = pd.read_parquet(bars_path)
    bars_df["trade_date"] = pd.to_datetime(bars_df["trade_date"]).dt.date
    fund_df = pd.read_parquet(fund_path)
    ext_df = pd.read_parquet(ext_path)
    hist = json.loads(hist_path.read_text(encoding="utf-8"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    hist_klines = json.loads(hist_kl_path.read_text(encoding="utf-8"))

    name_map = dict(zip(fund_df["symbol"].astype(str), fund_df["name"].astype(str), strict=False))
    all_bar_dates = sorted(bars_df["trade_date"].unique())
    bar_date_idx = {d.isoformat(): idx for idx, d in enumerate(all_bar_dates)}
    latest_date_str = max(all_bar_dates).isoformat()

    # Incremental extended fundamentals & dividends (fail-soft, strictly <= latest_date_str)
    ext_df, new_ext_fin = _fetch_incremental_ext_financials(ext_df, str(state.get("last_ext_fin_date", "2026-12-07")))
    ext_df, new_div_dt = _fetch_incremental_dividends(
        ext_df,
        str(state.get("last_div_date", "2026-12-07")),
        max_allowed_date=latest_date_str,
        events_path=DATA_DIR / "p48_dividend_events.json",
    )
    state["last_ext_fin_date"] = new_ext_fin
    state["last_div_date"] = new_div_dt

    # Aligned defensive ETF series & spot prices
    raw_etf = _fetch_etf_series(latest_date_str)
    etf_latest_prices = _fetch_etf_raw_latest(latest_date_str)

    small_anchor_marks: dict[str, float] = {}
    small_anchor_dt = str(state["as_of_date"])
    for vid in SMALL_10K_STRATS:
        small_anchor_marks.update(state["strategies"][vid].get("etf_last_mark", {}))
        small_anchor_dt = min(small_anchor_dt, str(state["strategies"][vid]["as_of_date"]))
    etf_aligned_small = _align_etf_prices(raw_etf, small_anchor_marks, small_anchor_dt)

    std_anchor_marks: dict[str, float] = {}
    std_anchor_dt = str(state["as_of_date"])
    for vid in STD_STRATS:
        std_anchor_marks.update(state["strategies"][vid].get("etf_last_mark", {}))
        std_anchor_dt = min(std_anchor_dt, str(state["strategies"][vid]["as_of_date"]))
    etf_aligned_std = _align_etf_prices(raw_etf, std_anchor_marks, std_anchor_dt)

    # Combined macro history
    combined_macro = list(hist["macro_history"])
    for mp in state["strategies"]["P48_10K_CB70_G30"].get("forward_macro_points", []):
        if mp[0] > hist["frozen_backtest_end"] and not any(x[0] == mp[0] for x in combined_macro):
            combined_macro.append(mp)
    combined_macro.sort(key=lambda x: x[0])

    min_as_of = min(str(state["strategies"][v]["as_of_date"]) for v in ALL_DISPLAY_STRATS)
    pending_dates = sorted(d.isoformat() for d in all_bar_dates if d.isoformat() > min_as_of)

    for d_str in pending_dates:
        lagging = [v for v in ALL_DISPLAY_STRATS if str(state["strategies"][v]["as_of_date"]) < d_str]
        if not lagging:
            continue
        d_obj = date.fromisoformat(d_str)
        sub_bars = bars_df.loc[bars_df["trade_date"] <= d_obj]
        macro_before = [pt for pt in combined_macro if pt[0] < d_str]
        mp = _step_forward_day(
            d_str,
            sub_bars,
            fund_df,
            ext_df,
            etf_aligned_small,
            etf_aligned_std,
            state,
            macro_before,
            name_map,
            lagging,
            bar_date_idx,
        )
        if not any(x[0] == d_str for x in combined_macro):
            combined_macro.append(mp)
            state["strategies"]["P48_10K_CB70_G30"].setdefault("forward_macro_points", []).append(mp)
        print(
            f"[update_p48] Advanced {d_str} ({len(lagging)} strats): "
            f"b20={mp[1]*100:.1f}% min20={mp[2]*100:.1f}% b60={mp[3]*100:.1f}%",
            flush=True,
        )
    if pending_dates:
        state["as_of_date"] = max(str(state["strategies"][v]["as_of_date"]) for v in ALL_DISPLAY_STRATS)

    # Build snapshot view
    lm = combined_macro[-1]
    l_b20 = float(lm[1]) if lm[1] is not None else 0.5
    l_min20 = float(lm[2]) if lm[2] is not None else 0.5
    l_b60 = float(lm[3]) if lm[3] is not None else 0.5
    l_ew = float(lm[4]) if lm[4] is not None else 100.0
    l_ew120 = float(lm[5]) if lm[5] is not None else 100.0
    l_ew_ratio = (l_ew / l_ew120) if l_ew120 > 0 else 1.0
    l_ew_r1 = float(lm[6]) if len(lm) > 6 else 0.0

    gate_b20_ok = l_b20 > 0.15
    gate_min_b20_ok = l_min20 > 0.12
    gate_b60_ok = l_b60 <= 0.40
    gate_ew_trend_ok = lm[5] is not None and l_ew >= 0.90 * l_ew120
    p48_gate_open = bool(gate_b20_ok and gate_min_b20_ok and gate_b60_ok and gate_ew_trend_ok)
    recent3_b20 = [float(x[1]) for x in combined_macro[-3:] if x[1] is not None]
    s14_panic_open = bool((l_b20 <= 0.12) or (recent3_b20 and min(recent3_b20) <= 0.10 and l_ew_r1 > 0.0))

    if s14_panic_open:
        vs_m3_status = "当前处于冰点期（M3/S14 窗口），P48 低波股息静默避开"
    elif not gate_min_b20_ok:
        vs_m3_status = f"近20日曾触及冰点（最低 {l_min20*100:.1f}% ≤ 12%），余震保护期暂停 P48 开仓"
    elif p48_gate_open:
        vs_m3_status = "非恐慌中冷窗口已开启（M3 空仓），允许 P48 低波股息选股"
    else:
        vs_m3_status = "非冰点且未满足中冷低波条件，P48 与 M3 均在空窗/持仓防守"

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
        merged_trades = list(h_s["trades"]) + list(f_s.get("forward_closed_trades", []))
        merged_camps = list(h_s["campaigns"])
        next_cid = len(merged_camps) + 1
        for fc in f_s.get("forward_closed_campaigns", []):
            merged_camps.append({"id": next_cid, **fc})
            next_cid += 1

        q_buy = f_s.get("queued_buy_next", [])
        q_sell = f_s.get("queued_sell_next", [])
        held = f_s.get("held_stocks", [])
        etf_held = f_s.get("etf_held", {})
        etf_mark = f_s.get("etf_last_mark", {})
        w_tgt = SLEEVE_WEIGHTS[vid]

        if q_buy:
            if q_buy[0].get("entry_leg") == "S14_1B":
                action_code = "ENTER_S14_RELAY"
                action_label = f"触发接力冰点买入（{len(q_buy)}只）"
                action_detail = f"冰点窗口（B20={l_b20*100:.1f}%）触发同账户 S14_1B 接力腿，次日开盘切换买入。"
            else:
                action_code = "ENTER_P48_FORTRESS"
                action_label = f"触发低波股息买入（{len(q_buy)}只）"
                action_detail = f"非恐慌中冷四条件全亮（B20={l_b20*100:.1f}%, B60={l_b60*100:.1f}%），次日开盘买入低波股息精选。"
        elif q_sell and len(q_sell) >= len(held) and len(held) > 0:
            action_code = "EXIT_P48_POSITIONS"
            action_label = "触发止盈/风控 · 切换离场"
            action_detail = "当前持仓已达止盈、到期或风控线，次日开盘清仓并视信号切回防守 ETF 底仓。"
        elif held:
            action_code = "HOLD_P48_BASKET"
            action_label = f"持有个股（{len(held)}只）"
            action_detail = f"继续持有当前 {len(held)} 只标的，按估值修复+22% / 宽度回暖+18% / -16%风控 / 65日到期执行。"
        else:
            action_code = "HOLD_DEFENSIVE"
            action_label = "空窗期 · 持有防守 ETF 底仓" if w_tgt else "空窗期 · 空仓持有现金"
            action_detail = vs_m3_status

        held_view = []
        for pos in held:
            sym = pos["symbol"]
            ret_pct = ((pos["mark_raw"] * pos["shares_left"] - pos["cost"]) / pos["cost"] * 100.0) if pos["cost"] > 0 else 0.0
            kk = f"{sym}|{pos['entry_date']}|LIVE"
            live_kline_reqs.append((sym, pos["entry_date"], None, kk))
            held_view.append(
                {
                    "symbol": sym,
                    "name": name_map.get(sym, sym),
                    "entry_leg": pos.get("entry_leg", "P48_1"),
                    "entry_date": pos["entry_date"],
                    "entry_px": round(float(pos["entry_px"]), 3),
                    "current_px": round(float(pos["mark_raw"]), 3),
                    "shares": int(pos["shares_left"]),
                    "hold_days": int(pos["hold_days"]),
                    "unrealized_ret_pct": round(ret_pct, 2),
                    "pub_date": pos["pub_date"],
                    "entry_ep": float(pos.get("entry_ep", 0.0)),
                    "entry_div": float(pos.get("entry_div", 0.0)),
                    "entry_dist_ma20": float(pos.get("entry_dist_ma20", 0.0)),
                    "entry_vol20": float(pos.get("entry_vol20", 0.0)),
                    "kline_key": kk,
                    "queued_sell_reason": next((q["reason"] for q in q_sell if q["symbol"] == sym), None),
                }
            )
        for ft in f_s.get("forward_closed_trades", []):
            all_fwd_closed.append(ft)
            kk = str(ft["kline_key"])
            ex_kl = hist_klines.get(kk)
            if ex_kl is None or _count_bars_after_date(ex_kl, str(ft["exit_date"])) < 15:
                live_kline_reqs.append((ft["symbol"], ft["entry_date"], ft["exit_date"], kk))
        for qb in q_buy:
            kk = f"{qb['symbol']}|{f_s['as_of_date']}|CAND"
            live_kline_reqs.append((qb["symbol"], f_s["as_of_date"], None, kk))

        etf_view = []
        nav_cur = merged_curve[-1][1] * float(cfg["initial_capital"])
        for s, w in w_tgt.items():
            q_sh = int(etf_held.get(s, 0))
            px = float(etf_mark.get(s, 0.0))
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

        strategies_view[vid] = {
            "id": vid,
            "group": cfg["group"],
            "title": STRATEGY_TITLES[vid],
            "badge": STRATEGY_BADGES[vid],
            "description": h_s["description"],
            "benchmark_id": h_s["benchmark_id"],
            "target_weights": w_tgt,
            "release_date": RELEASE_DATE,
            "initial_capital": cfg["initial_capital"],
            "max_slots": cfg["max_slots"],
            "min_commission": cfg["min_commission"],
            "catastrophic_stop_pct": P48_STOP_PCT,
            "max_hold_days": P48_MAX_HOLD,
            "is_relay": cfg["is_relay"],
            "cash_baseline_id": cfg["cash_baseline_id"],
            "leg_trade_counts": h_s.get("leg_trade_counts", {}),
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
            "campaigns": merged_camps,
            "trades": merged_trades,
        }

    fresh_klines = _build_live_klines(bars_df, list(dict.fromkeys(live_kline_reqs)))
    hist_klines, archived_cnt = _archive_closed_trade_klines(hist_klines, fresh_klines, all_fwd_closed, min_post_exit_bars=15)
    closed_keys = {str(ft["kline_key"]) for ft in all_fwd_closed if ft.get("kline_key")}
    merged_klines = dict(hist_klines)
    for kk, bars in fresh_klines.items():
        if kk not in closed_keys or kk not in merged_klines:
            merged_klines[kk] = bars

    cash_baselines = {
        cid: list(hist["strategies"][cid]["curve"]) + list(state["strategies"][cid].get("forward_nav_points", []))
        for cid in ("P48_10K_CASH", "P48_STD_CASH")
    }
    fwd_dates = [str(pt[0]) for pt in state["strategies"]["P48_10K_CASH"].get("forward_nav_points", [])]
    merged_benchmarks = _extend_benchmarks(hist["benchmarks"], etf_aligned_small, etf_aligned_std, fwd_dates)
    ths_key = hithink_get_api_key()
    stock_guardrails = _build_stock_guardrails(strategies_view, api_key=ths_key)

    snapshot = {
        "meta": {
            "schema_version": 1,
            "generated_at": datetime.now(BEIJING_TZ).isoformat(timespec="seconds"),
            "latest_trade_date": state["as_of_date"],
            "release_date": RELEASE_DATE,
            "frozen_backtest_end": hist["frozen_backtest_end"],
            "active_stock_count": len(fund_df),
            "last_ext_fin_date": state["last_ext_fin_date"],
            "last_div_date": state["last_div_date"],
            "data_sources": {
                "bars": "m3_rolling_bars_shared_readonly",
                "etfs": HITHINK_SOURCE_NAME if ths_key else "tencent_fqkline",
                "ext_financials": "eastmoney_RPT_LICO_FN_CPD+RPT_SHAREBONUS_DET",
            },
        },
        "macro": {
            "latest_date": lm[0],
            "latest_pct_above_ma20": l_b20,
            "latest_min_b20_20d": l_min20,
            "latest_pct_above_ma60": l_b60,
            "latest_ew_idx": round(l_ew, 4),
            "latest_ew_ma120": round(l_ew120, 4),
            "latest_ew_ratio": round(l_ew_ratio, 4),
            "latest_ew_ret_1d_pct": l_ew_r1,
            "gate_b20_ok": gate_b20_ok,
            "gate_min_b20_ok": gate_min_b20_ok,
            "gate_b60_ok": gate_b60_ok,
            "gate_ew_trend_ok": gate_ew_trend_ok,
            "p48_gate_open": p48_gate_open,
            "s14_panic_open": s14_panic_open,
            "vs_m3_status": vs_m3_status,
            "recent_5": combined_macro[-5:],
            "history": combined_macro,
        },
        "selected_strategies": list(ALL_DISPLAY_STRATS),
        "strategy_groups": STRATEGY_GROUPS,
        "etf_latest_prices": etf_latest_prices,
        "cash_baselines": cash_baselines,
        "stock_guardrails": stock_guardrails,
        "strategies": strategies_view,
        "benchmarks": merged_benchmarks,
    }

    validate_p48_snapshot(snapshot)
    PUBLIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    snap_tmp = SNAPSHOT_OUT.with_suffix(".json.tmp")
    snap_tmp.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    snap_tmp.replace(SNAPSHOT_OUT)

    sig_digest = build_p48_signal_digest(snapshot)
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

    ext_tmp = ext_path.with_suffix(".parquet.tmp")
    ext_df.to_parquet(ext_tmp, index=False, compression="zstd")
    ext_tmp.replace(ext_path)
    state_tmp = state_path.with_suffix(".json.tmp")
    state_tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    state_tmp.replace(state_path)

    print(
        f"[update_p48] Done in {time.monotonic()-t0:.1f}s | latest={state['as_of_date']} | "
        f"p48_gate={p48_gate_open} | snap={SNAPSHOT_OUT.stat().st_size/1e3:.0f}KB | "
        f"sig={SIGNAL_OUT.stat().st_size:.0f}B ({sig_digest['urgency']}) | "
        f"klines={KLINES_OUT.stat().st_size/1e6:.2f}MB ({len(merged_klines)} charts)",
        flush=True,
    )


if __name__ == "__main__":
    main()
