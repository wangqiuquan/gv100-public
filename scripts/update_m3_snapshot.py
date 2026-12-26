"""Standalone daily cloud updater for the 3 frozen M3 + Defensive ETF strategies.

ZERO imports from the main ETF backend or a_stock package. Runs on GitHub Actions
using only public endpoints:
- Tencent batch quote (qt.gtimg.cn) for ~3,150 active mainboard stocks (~5s)
- Tencent fqkline/get (web.ifzq.gtimg.cn) for 511010/518880/513100 ETFs & catch-up
- Eastmoney datacenter (RPT_LICO_FN_CPD) for incremental quarterly financials (fail-soft)

Outputs:
- public/data/m3-snapshot.json
- public/data/m3-klines.json
- data/m3/m3_rolling_bars.parquet
- data/m3/m3_fundamentals.parquet
- data/m3/m3_forward_state.json
"""

from __future__ import annotations

import argparse
import calendar
import json
import math
import time
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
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
    fetch_a_share_auction_snapshot as hithink_fetch_auction_snapshot,
)
from hithink_client import (
    fetch_a_share_daily_k_10d as hithink_fetch_daily_k_10d,
)
from hithink_client import (
    fetch_fund_historical_batch as hithink_fetch_etf_batch,
)
from hithink_client import (
    fetch_fund_snapshot as hithink_fetch_etf_snapshot,
)
from hithink_client import (
    fetch_stock_notices as hithink_fetch_stock_notices,
)
from hithink_client import (
    fetch_trading_days as hithink_fetch_trading_days,
)
from hithink_client import (
    get_api_key as hithink_get_api_key,
)
from hithink_client import (
    to_thscode as hithink_to_thscode,
)

AUCTION_FLAG_ZH: dict[str, str] = {
    "limit_up_blocked": "一字涨停风险",
    "limit_down_risk": "跌停风险",
    "large_gap_up": "大幅高开",
    "large_gap_down": "大幅低开",
    "zero_auction_vol": "竞价无量",
}

APP_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = APP_ROOT / "data" / "m3"
PUBLIC_DATA_DIR = APP_ROOT / "public" / "data"
SNAPSHOT_OUT = PUBLIC_DATA_DIR / "m3-snapshot.json"
SIGNAL_OUT = PUBLIC_DATA_DIR / "m3-signal.json"
KLINES_OUT = PUBLIC_DATA_DIR / "m3-klines.json"
DASHBOARD_M3_URL = "https://wangqiuquan.github.io/gv100-public/#m3"
DASHBOARD_M3_CF_URL = "https://gv100-public.wangqiuquan.workers.dev/#m3"
M3_CHART_BASE_URL = "https://wangqiuquan.github.io/gv100-public/data/charts/m3-daily-card.png"
BEIJING_TZ = timezone(timedelta(hours=8))

REASON_ZH: dict[str, str] = {
    "BREADTH_NORM": "宽度修复止盈",
    "THESIS_INVALID": "基本面证伪",
    "CATASTROPHIC_STOP": "极端熔断止损",
    "MAX_HOLD": "35日到期退出",
    "DELIST": "退市清算",
}

RELEASE_DATE = "2026-12-20"
S14_RELEASE_DATE = "2026-12-21"
ROLLING_BAR_DAYS = 140
MAX_SLOTS = 10
MIN_HOLD_DAYS = 3
MAX_HOLD_DAYS = 35
CATASTROPHIC_STOP_PCT = 0.25
COOLDOWN_DAYS = 5
SLIP = 0.001
ADV_LIMIT = 0.05
DRIFT_THRESHOLD = 0.05

ETF_META: dict[str, str] = {
    "USHJ511010": "国债ETF",
    "USHJ511220": "城投债ETF",
    "USHJ518880": "黄金ETF",
    "USHJ513100": "纳指ETF",
}

SELECTED_STRATS: tuple[str, ...] = (
    "M3_BOND_100",
    "M3_BOND70_GOLD30",
    "M3_BOND50_GOLD25_NDX25",
)
SMALL_5K_STRATS: tuple[str, ...] = (
    "S14_5K_CASH",
    "S14_5K_CB70_G30",
    "S14_5K_CB50_G25_N25",
)
SMALL_10K_STRATS: tuple[str, ...] = (
    "S14_10K_CASH",
    "S14_10K_CB70_G30",
    "S14_10K_CB50_G25_N25",
)
SMALL_STRATS: tuple[str, ...] = (*SMALL_5K_STRATS, *SMALL_10K_STRATS)
ALL_DISPLAY_STRATS: tuple[str, ...] = (*SELECTED_STRATS, *SMALL_STRATS)
TRACKED_WITH_CASH: tuple[str, ...] = (*SELECTED_STRATS, "M3_CASH_0", *SMALL_STRATS)

STRATEGY_GROUPS: list[dict[str, Any]] = [
    {
        "id": "small_10k",
        "label": "1万 · 2只（3套）",
        "short_label": "1万 2只",
        "default_strategy_id": "S14_10K_CB70_G30",
        "default_capital": 10000,
        "max_slots": 2,
        "strategy_ids": list(SMALL_10K_STRATS),
    },
    {
        "id": "small_5k",
        "label": "5千 · 1只（3套）",
        "short_label": "5千 1只",
        "default_strategy_id": "S14_5K_CB70_G30",
        "default_capital": 5000,
        "max_slots": 1,
        "strategy_ids": list(SMALL_5K_STRATS),
    },
    {
        "id": "standard",
        "label": "标准版 · 10只（3套）",
        "short_label": "标准 10只",
        "default_strategy_id": "M3_BOND70_GOLD30",
        "default_capital": 200000,
        "max_slots": 10,
        "strategy_ids": list(SELECTED_STRATS),
    },
]

SLEEVE_WEIGHTS: dict[str, dict[str, float]] = {
    "M3_BOND_100": {"USHJ511010": 1.00},
    "M3_BOND70_GOLD30": {"USHJ511010": 0.70, "USHJ518880": 0.30},
    "M3_BOND50_GOLD25_NDX25": {"USHJ511010": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
    "M3_CASH_0": {},
    "S14_5K_CASH": {},
    "S14_5K_CB70_G30": {"USHJ511220": 0.70, "USHJ518880": 0.30},
    "S14_5K_CB50_G25_N25": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
    "S14_10K_CASH": {},
    "S14_10K_CB70_G30": {"USHJ511220": 0.70, "USHJ518880": 0.30},
    "S14_10K_CB50_G25_N25": {"USHJ511220": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
}

STRATEGY_TITLES: dict[str, str] = {
    "M3_BOND_100": "M3 冰点狙击 × 国债 100%",
    "M3_BOND70_GOLD30": "M3 冰点狙击 × 70债30金",
    "M3_BOND50_GOLD25_NDX25": "M3 冰点狙击 × 50债25金25纳",
    "M3_CASH_0": "M3 原版（0% 现金对照）",
    "S14_5K_CASH": "S14 5千1槽 · 纯现金空窗",
    "S14_5K_CB70_G30": "S14 5千1槽 × 70城投债30金",
    "S14_5K_CB50_G25_N25": "S14 5千1槽 × 50城投债25金25纳",
    "S14_10K_CASH": "S14 1万2槽 · 纯现金空窗",
    "S14_10K_CB70_G30": "S14 1万2槽 × 70城投债30金",
    "S14_10K_CB50_G25_N25": "S14 1万2槽 × 50城投债25金25纳",
}

STRATEGY_BADGES: dict[str, str] = {
    "M3_BOND_100": "纯境内 · 零溢价最稳",
    "M3_BOND70_GOLD30": "纯境内 · 债金均衡推荐",
    "M3_BOND50_GOLD25_NDX25": "全能最高 · 含25%纳指",
    "S14_5K_CASH": "5千纯股 · 零溢价基准",
    "S14_5K_CB70_G30": "5千推荐 · 境内城投债+金",
    "S14_5K_CB50_G25_N25": "5千最高 · 含25%纳指",
    "S14_10K_CASH": "1万纯股 · 零溢价基准",
    "S14_10K_CB70_G30": "1万推荐 · 境内城投债+金",
    "S14_10K_CB50_G25_N25": "1万最高 · 含25%纳指",
}

STRATEGY_CONFIGS: dict[str, dict[str, Any]] = {
    "M3_BOND_100": {"family": "M3", "group": "standard", "initial_capital": 1_000_000.0, "max_slots": 10, "catastrophic_stop_pct": 0.25, "min_commission": 5.0, "release_date": RELEASE_DATE, "cash_baseline_id": "M3_CASH_0"},
    "M3_BOND70_GOLD30": {"family": "M3", "group": "standard", "initial_capital": 1_000_000.0, "max_slots": 10, "catastrophic_stop_pct": 0.25, "min_commission": 5.0, "release_date": RELEASE_DATE, "cash_baseline_id": "M3_CASH_0"},
    "M3_BOND50_GOLD25_NDX25": {"family": "M3", "group": "standard", "initial_capital": 1_000_000.0, "max_slots": 10, "catastrophic_stop_pct": 0.25, "min_commission": 5.0, "release_date": RELEASE_DATE, "cash_baseline_id": "M3_CASH_0"},
    "M3_CASH_0": {"family": "M3", "group": "standard", "initial_capital": 1_000_000.0, "max_slots": 10, "catastrophic_stop_pct": 0.25, "min_commission": 5.0, "release_date": RELEASE_DATE, "cash_baseline_id": "M3_CASH_0"},
    "S14_5K_CASH": {"family": "S14_1B", "group": "small_5k", "initial_capital": 5_000.0, "max_slots": 1, "catastrophic_stop_pct": 0.20, "min_commission": 0.0, "release_date": S14_RELEASE_DATE, "cash_baseline_id": "S14_5K_CASH"},
    "S14_5K_CB70_G30": {"family": "S14_1B", "group": "small_5k", "initial_capital": 5_000.0, "max_slots": 1, "catastrophic_stop_pct": 0.20, "min_commission": 0.0, "release_date": S14_RELEASE_DATE, "cash_baseline_id": "S14_5K_CASH"},
    "S14_5K_CB50_G25_N25": {"family": "S14_1B", "group": "small_5k", "initial_capital": 5_000.0, "max_slots": 1, "catastrophic_stop_pct": 0.20, "min_commission": 0.0, "release_date": S14_RELEASE_DATE, "cash_baseline_id": "S14_5K_CASH"},
    "S14_10K_CASH": {"family": "S14_1B", "group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "catastrophic_stop_pct": 0.20, "min_commission": 0.0, "release_date": S14_RELEASE_DATE, "cash_baseline_id": "S14_10K_CASH"},
    "S14_10K_CB70_G30": {"family": "S14_1B", "group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "catastrophic_stop_pct": 0.20, "min_commission": 0.0, "release_date": S14_RELEASE_DATE, "cash_baseline_id": "S14_10K_CASH"},
    "S14_10K_CB50_G25_N25": {"family": "S14_1B", "group": "small_10k", "initial_capital": 10_000.0, "max_slots": 2, "catastrophic_stop_pct": 0.20, "min_commission": 0.0, "release_date": S14_RELEASE_DATE, "cash_baseline_id": "S14_10K_CASH"},
}

TENCENT_KLINE_URL = (
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    "?param={tc_sym},day,{beg},{end},{cnt},{adj}"
)
EM_KLINE_URL = (
    "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    "?secid={secid}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57"
    "&klt=101&fqt=2&beg={beg}&end={end_date}"
)
EM_FIN_URL = (
    "https://datacenter-web.eastmoney.com/api/data/v1/get"
    "?reportName=RPT_LICO_FN_CPD"
    "&columns=SECURITY_CODE,NOTICE_DATE,REPORTDATE,PARENT_NETPROFIT,TOTAL_OPERATE_INCOME,WEIGHTAVG_ROE,MGJYXJJE"
    "&pageNumber={page}&pageSize=500&sortColumns=NOTICE_DATE,SECURITY_CODE&sortTypes=-1,1"
)


def a_share_fee_custom(notional: float, day: date, is_sell: bool, min_comm: float = 5.0) -> float:
    if notional <= 0.0:
        return 0.0
    transfer = 0.00002 if day < date(2022, 4, 29) else 0.00001
    stamp_tax = 0.001 if day < date(2023, 8, 28) else 0.0005
    return max(min_comm, 0.00025 * notional) + notional * (transfer + (stamp_tax if is_sell else 0.0))


def etf_fee_custom(notional: float, min_comm: float = 5.0) -> float:
    return max(min_comm, 0.0001 * notional) if notional > 0.0 else 0.0


def a_share_fee(notional: float, day: date, is_sell: bool) -> float:
    return a_share_fee_custom(notional, day, is_sell=is_sell, min_comm=5.0)


def etf_fee(notional: float) -> float:
    return etf_fee_custom(notional, min_comm=5.0)


def _to_tc_sym(sym: str) -> str:
    return sym.replace(".", "").lower()


def _etf_tc_sym(sym: str) -> str:
    # "USHJ511010" -> "sh511010"
    return f"sh{sym[-6:]}"


def _etf_secid(sym: str) -> str:
    return f"1.{sym[-6:]}"


def _annualize_factor(report_date_str: str) -> float:
    try:
        m = int(report_date_str[5:7])
    except (ValueError, IndexError):
        return 1.0
    if m == 3:
        return 4.0
    if m == 6:
        return 2.0
    if m == 9:
        return 4.0 / 3.0
    return 1.0


def _subtract_calendar_months(d: date, months: int) -> date:
    total = (d.year * 12 + (d.month - 1)) - months
    year, month_idx = divmod(total, 12)
    month = month_idx + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def _compute_period_returns(curve: list[list[Any]]) -> dict[str, float | None]:
    """Compute exact calendar-anchored period returns as decimal ratios."""
    if not curve:
        return {"d1": None, "m1": None, "m3": None, "y1": None, "all": None}
    dates = [str(pt[0]) for pt in curve]
    navs = [float(pt[1]) for pt in curve]
    last_nav = navs[-1]
    first_nav = navs[0]
    last_dt = date.fromisoformat(dates[-1])

    def _ret_from_nav(base_nav: float) -> float | None:
        if not math.isfinite(base_nav) or base_nav <= 0.0 or not math.isfinite(last_nav):
            return None
        return round(last_nav / base_nav - 1.0, 6)

    def _anchor_ret(months: int) -> float | None:
        cutoff_str = _subtract_calendar_months(last_dt, months).isoformat()
        idx = bisect_right(dates, cutoff_str) - 1
        if idx < 0:
            return None
        return _ret_from_nav(navs[idx])

    d1 = _ret_from_nav(navs[-2]) if len(navs) >= 2 else None
    all_ret = _ret_from_nav(first_nav)
    return {
        "d1": d1,
        "m1": _anchor_ret(1),
        "m3": _anchor_ret(3),
        "y1": _anchor_ret(12),
        "all": all_ret,
    }


def _compute_yearly_returns(curve: list[list[Any]], *, initial_nav: float = 1.0) -> dict[str, float]:
    """Compute calendar-year percentage returns dynamically from a unit NAV curve."""
    out: dict[str, float] = {}
    if not curve:
        return out
    by_yr: dict[str, float] = {}
    for d_str, nav in curve:
        by_yr[str(d_str)[:4]] = float(nav)
    prev_nav = float(initial_nav)
    for yr in sorted(by_yr):
        end_nav = by_yr[yr]
        out[yr] = round((end_nav / prev_nav - 1.0) * 100.0, 2) if prev_nav > 0.0 else 0.0
        prev_nav = end_nav
    return out


def _is_in_cooldown(
    last_exit_date: str | None,
    day_str: str,
    bar_date_idx: dict[str, int],
    *,
    cooldown_days: int = COOLDOWN_DAYS,
) -> bool:
    """Return True if a symbol exited within ``cooldown_days`` trading days of next open."""
    if not last_exit_date:
        return False
    cur_idx = bar_date_idx.get(day_str)
    exit_idx = bar_date_idx.get(last_exit_date)
    if cur_idx is not None and exit_idx is not None:
        return ((cur_idx + 1) - exit_idx) < cooldown_days
    if cur_idx is not None and bar_date_idx:
        earliest_known = min(bar_date_idx, key=bar_date_idx.__getitem__)
        if last_exit_date < earliest_known:
            return False
    return (date.fromisoformat(day_str) - date.fromisoformat(last_exit_date)).days < cooldown_days * 1.4


def _count_bars_after_date(bars: list[list[Any]], exit_date: str) -> int:
    return sum(1 for row in bars if str(row[0]) > exit_date)


def _archive_closed_trade_klines(
    hist_klines: dict[str, list[list[Any]]],
    fresh_klines: dict[str, list[list[Any]]],
    closed_trades: list[dict[str, Any]],
    *,
    min_post_exit_bars: int = 15,
) -> tuple[dict[str, list[list[Any]]], int]:
    """Permanently archive closed forward-trade K-line windows without losing old keys.

    Refreshes an archived closed-trade window until it has at least
    ``min_post_exit_bars`` trading bars after ``exit_date``.
    """
    updated = dict(hist_klines)
    changed = 0
    seen: set[str] = set()
    for tr in closed_trades:
        kk = str(tr.get("kline_key") or "")
        exit_dt = str(tr.get("exit_date") or "")
        if not kk or not exit_dt or kk in seen:
            continue
        seen.add(kk)
        fresh = fresh_klines.get(kk)
        if not fresh:
            continue
        existing = updated.get(kk)
        if existing is None:
            updated[kk] = fresh
            changed += 1
            continue
        old_post = _count_bars_after_date(existing, exit_dt)
        new_post = _count_bars_after_date(fresh, exit_dt)
        if old_post < min_post_exit_bars and (new_post > old_post or len(fresh) > len(existing)):
            updated[kk] = fresh
            changed += 1
    return updated, changed


def compute_weekly_dist_warn(df_sym: pd.DataFrame) -> bool:
    """Strictly causal weekly Wyckoff distribution warning matching astock.indicators.wyckoff."""
    if df_sym is None or len(df_sym) < 35:
        return False
    work = df_sym.sort_values("trade_date")
    dt_idx = pd.to_datetime(work["trade_date"])
    iso = dt_idx.dt.isocalendar()
    yw = (iso["year"].astype(int) * 100 + iso["week"].astype(int)).to_numpy()
    tmp = pd.DataFrame(
        {
            "yw": yw,
            "open": work["hfq_open"].to_numpy(dtype=float),
            "high": work["hfq_high"].to_numpy(dtype=float),
            "low": work["hfq_low"].to_numpy(dtype=float),
            "close": work["hfq_close"].to_numpy(dtype=float),
            "volume": work["volume"].to_numpy(dtype=float),
        }
    )
    w = tmp.groupby("yw", sort=False).agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
    )
    n = len(w)
    if n < 12:
        return False
    opens = w["open"].to_numpy(dtype=float)
    highs = w["high"].to_numpy(dtype=float)
    lows = w["low"].to_numpy(dtype=float)
    closes = w["close"].to_numpy(dtype=float)
    vols = w["volume"].to_numpy(dtype=float)
    ma20 = float(np.mean(closes[-min(20, n) :]))
    vol_ma10 = max(float(np.mean(vols[-min(10, n) :])), 1.0)
    tr_lookback = 24
    end_box = max(6, n - 2)
    start_box = max(0, end_box - tr_lookback)
    tr_low = float(np.min(lows[start_box:end_box]))
    tr_high = float(np.max(highs[start_box:end_box]))
    tr_mid = 0.5 * (tr_low + tr_high)
    utad_recent = False
    sow_recent = False
    scan_from = max(start_box + 2, n - 6)
    for k in range(scan_from, n):
        bar_range = max(float(highs[k] - lows[k]), 1e-6)
        close_pos = (float(closes[k]) - float(lows[k])) / bar_range
        p_start = max(0, k - tr_lookback)
        prior_low = float(np.min(lows[p_start:k]))
        prior_high = float(np.max(highs[p_start:k]))
        if highs[k] > prior_high * 1.005 and closes[k] <= prior_high * 1.002 and close_pos <= 0.45:
            utad_recent = True
        if closes[k] < prior_low * 0.995 and closes[k] < opens[k] and close_pos <= 0.40 and vols[k] >= 1.10 * vol_ma10:
            sow_recent = True
    last_close = float(closes[-1])
    if sow_recent and last_close < ma20:
        return True
    return bool(utad_recent and last_close >= tr_mid)


def _fetch_tencent_batch_snapshot(symbols: list[str]) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Fetch latest daily OHLCV/name/mktcap/PE snapshot via Tencent batch quotes."""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    out: dict[str, dict[str, Any]] = {}
    date_counter: Counter[str] = Counter()
    batch_size = 80
    with httpx.Client(timeout=15.0, headers=headers) as client:
        for i in range(0, len(symbols), batch_size):
            batch = symbols[i : i + batch_size]
            url = f"https://qt.gtimg.cn/q={','.join(_to_tc_sym(s) for s in batch)}"
            text = ""
            for attempt in range(4):
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                    text = resp.text
                    break
                except (httpx.HTTPError, OSError) as exc:
                    if attempt == 3:
                        print(f"[update_m3] WARN: Tencent batch quote failed at offset {i} ({exc})", flush=True)
                    time.sleep(0.8 * (attempt + 1))
            for line in text.splitlines():
                line = line.strip()
                if not line.startswith("v_") or '="' not in line:
                    continue
                lhs, rhs = line.split('="', 1)
                tc_key = lhs[2:].lower()
                sym = f"{tc_key[:2]}.{tc_key[2:]}"
                f = rhs.rstrip('";').split("~")
                if len(f) < 46:
                    continue
                ts = f[30].strip()
                if len(ts) < 8 or not ts[:8].isdigit():
                    continue
                td_str = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
                try:
                    nm = f[1].strip()
                    close = float(f[3])
                    pre_close = float(f[4])
                    op = float(f[5])
                    vol = float(f[6]) * 100.0  # lots -> shares
                    high = float(f[33])
                    low = float(f[34])
                    amt = float(f[37]) * 10000.0 if f[37] else 0.0  # 万元 -> 元
                    pe_ttm = float(f[39]) if f[39] else math.nan
                    mktcap_yi = float(f[45]) if f[45] else math.nan
                except ValueError:
                    continue
                if close <= 0.0 or pre_close <= 0.0:
                    continue
                date_counter[td_str] += 1
                out[sym] = {
                    "symbol": sym,
                    "name": nm,
                    "is_st": ("ST" in nm.upper()) or ("退" in nm),
                    "trade_date": td_str,
                    "open": op if op > 0 else close,
                    "high": high if high > 0 else close,
                    "low": low if low > 0 else close,
                    "close": close,
                    "pre_close": pre_close,
                    "volume": vol,
                    "amount": amt,
                    "pe_ttm": pe_ttm,
                    "mktcap_yi": mktcap_yi,
                }
            time.sleep(0.06)
    if not date_counter:
        return out, None
    top_dt, top_cnt = date_counter.most_common(1)[0]
    if top_cnt < len(out) * 0.70:
        raise RuntimeError(f"Tencent consensus trade_date too weak: {top_dt}={top_cnt}/{len(out)}")
    return out, top_dt


def _fetch_tencent_kline_one(sym: str, beg: str, end: str, *, adj: str = "qfq", cnt: int = 20) -> list[list[Any]]:
    tc_sym = _to_tc_sym(sym)
    url = TENCENT_KLINE_URL.format(tc_sym=tc_sym, beg=beg, end=end, cnt=cnt, adj=adj)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    for attempt in range(3):
        try:
            with httpx.Client(timeout=12.0, headers=headers) as client:
                r = client.get(url)
                r.raise_for_status()
                payload = r.json()
            node = (payload.get("data") or {}).get(tc_sym) or {}
            rows = node.get(f"{adj}day") or node.get("day") or []
            return rows
        except (httpx.HTTPError, OSError, ValueError) as exc:
            if attempt == 2:
                print(f"[update_m3] WARN: Tencent kline failed for {sym} ({exc})", flush=True)
                return []
            time.sleep(0.4 * (attempt + 1))
    return []


def _fetch_catchup_bars(
    symbols: list[str],
    after_date: date,
    existing_last_hfq: dict[str, tuple[date, float]],
    end_date_str: str,
) -> tuple[pd.DataFrame, str]:
    """Fetch recent missing trading days locally using pooled Sina K-line API (~25s for 3,184 stocks)."""
    import threading

    tls = threading.local()
    sina_url = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={tc}&scale=240&ma=no&datalen=20"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://finance.sina.com.cn/"}

    def _client() -> httpx.Client:
        if not hasattr(tls, "client"):
            tls.client = httpx.Client(timeout=12.0, headers=headers)
        return tls.client

    new_rows: list[dict[str, Any]] = []
    seen_dates: Counter[str] = Counter()

    def _worker(sym: str) -> list[dict[str, Any]]:
        tc = _to_tc_sym(sym)
        rows = []
        for attempt in range(3):
            try:
                r = _client().get(sina_url.format(tc=tc))
                r.raise_for_status()
                rows = r.json()
                break
            except (httpx.HTTPError, OSError, ValueError) as exc:
                if attempt == 2:
                    print(f"[update_m3] WARN: Sina catch-up failed for {sym} ({exc})", flush=True)
                    return []
                time.sleep(0.3 * (attempt + 1))
        if not isinstance(rows, list) or not rows:
            return []
        # Compute HFQ scale anchored on existing_last_hfq (last date <= after_date)
        anchor = existing_last_hfq.get(sym)
        hfq_scale = 1.0
        if anchor is not None:
            a_dt = anchor[0].isoformat()
            for r in rows:
                if r.get("day") == a_dt:
                    rc = float(r["close"])
                    if rc > 0:
                        hfq_scale = anchor[1] / rc
                    break
        out = []
        for r in rows:
            d_str = str(r.get("day") or "")
            if not d_str or d_str > end_date_str:
                continue
            try:
                d_obj = date.fromisoformat(d_str)
            except ValueError:
                continue
            if d_obj <= after_date:
                continue
            ro = float(r["open"])
            rh = float(r["high"])
            rl = float(r["low"])
            rc = float(r["close"])
            vol = float(r["volume"])
            if rc <= 0 or ro <= 0:
                continue
            out.append(
                {
                    "symbol": sym,
                    "trade_date": d_obj,
                    "open": ro,
                    "high": rh,
                    "low": rl,
                    "close": rc,
                    "hfq_open": ro * hfq_scale,
                    "hfq_high": rh * hfq_scale,
                    "hfq_low": rl * hfq_scale,
                    "hfq_close": rc * hfq_scale,
                    "volume": vol,
                    "amount": vol * rc,
                    "tradestatus": 1 if vol > 0 else 0,
                    "adjust_factor": hfq_scale,
                }
            )
        return out

    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_worker, s) for s in symbols]
        for idx, fut in enumerate(as_completed(futs), 1):
            items = fut.result()
            for it in items:
                new_rows.append(it)
                seen_dates[it["trade_date"].isoformat()] += 1
            if idx % 500 == 0:
                print(f"[m3_catchup] {idx}/{len(symbols)} stocks fetched, {len(new_rows)} new bars", flush=True)

    if not new_rows:
        return pd.DataFrame(), after_date.isoformat()
    latest = max(seen_dates.keys())
    return pd.DataFrame(new_rows), latest


MAX_FIN_PAGES = 15


def _pit_ep_from_pe_ttm(pe_ttm: float) -> float:
    """Convert quote pe_ttm into pit_ep (negative for loss-makers, NaN for zero)."""
    val = float(pe_ttm)
    return round(1.0 / val, 6) if val != 0.0 else float("nan")


def validate_new_bars_ohlc_and_hfq(
    existing_bars_df: pd.DataFrame,
    new_bars_df: pd.DataFrame,
    *,
    max_ret_gap: float = 0.005,
    max_ret_gap_frac: float = 0.05,
    max_bad_ohlc_frac: float = 0.02,
    tol: float = 1e-3,
) -> None:
    """Fail-closed OHLC & HFQ/raw return consistency guard on newly fetched daily bars."""
    if new_bars_df is None or new_bars_df.empty:
        return
    work = new_bars_df.copy()
    work["trade_date"] = pd.to_datetime(work["trade_date"]).dt.date
    new_dates = sorted(work["trade_date"].unique())
    if not new_dates:
        return

    prev_by_sym = pd.DataFrame(columns=["symbol", "close", "hfq_close"]).set_index("symbol")
    if existing_bars_df is not None and not existing_bars_df.empty:
        ex = existing_bars_df.copy()
        ex["trade_date"] = pd.to_datetime(ex["trade_date"]).dt.date
        ex = ex.loc[ex["trade_date"] < new_dates[0]]
        if not ex.empty:
            prev_by_sym = (
                ex.sort_values("trade_date")
                .groupby("symbol", sort=False)
                .tail(1)[["symbol", "close", "hfq_close"]]
                .set_index("symbol")
            )

    for d_obj in new_dates:
        day_df = work.loc[work["trade_date"] == d_obj]
        n_rows = len(day_df)
        if n_rows == 0:
            continue
        op = pd.to_numeric(day_df["open"], errors="coerce")
        hi = pd.to_numeric(day_df["high"], errors="coerce")
        lo = pd.to_numeric(day_df["low"], errors="coerce")
        bad_ohlc = int(((op < lo - tol) | (op > hi + tol) | (lo > hi + tol)).sum())
        if bad_ohlc / n_rows > max_bad_ohlc_frac:
            raise ValueError(
                f"[update_m3] Fail-closed: {d_obj} bad_ohlc={bad_ohlc}/{n_rows} "
                f"({bad_ohlc / n_rows * 100:.2f}% > {max_bad_ohlc_frac * 100:.1f}%)"
            )

        cur_px = day_df[["symbol", "close", "hfq_close"]].copy()
        cur_px["close"] = pd.to_numeric(cur_px["close"], errors="coerce")
        cur_px["hfq_close"] = pd.to_numeric(cur_px["hfq_close"], errors="coerce")
        cur_px = cur_px.drop_duplicates("symbol", keep="last").set_index("symbol")

        if not prev_by_sym.empty:
            joined = cur_px.join(prev_by_sym, suffixes=("", "_prev"), how="inner")
            joined["close_prev"] = pd.to_numeric(joined["close_prev"], errors="coerce")
            joined["hfq_close_prev"] = pd.to_numeric(joined["hfq_close_prev"], errors="coerce")
            valid = joined.loc[
                (joined["close"] > 0)
                & (joined["hfq_close"] > 0)
                & (joined["close_prev"] > 0)
                & (joined["hfq_close_prev"] > 0)
            ]
            n_cmp = len(valid)
            if n_cmp > 0:
                raw_ret = valid["close"] / valid["close_prev"] - 1.0
                hfq_ret = valid["hfq_close"] / valid["hfq_close_prev"] - 1.0
                n_gap = int((hfq_ret - raw_ret).abs().gt(max_ret_gap).sum())
                if n_gap / n_cmp > max_ret_gap_frac:
                    raise ValueError(
                        f"[update_m3] Fail-closed: {d_obj} |hfq_ret - raw_ret|>{max_ret_gap * 100:.2f}% "
                        f"on {n_gap}/{n_cmp} ({n_gap / n_cmp * 100:.2f}% > {max_ret_gap_frac * 100:.1f}%)"
                    )

        upd_valid = cur_px.loc[(cur_px["close"] > 0) & (cur_px["hfq_close"] > 0)]
        if not upd_valid.empty:
            if prev_by_sym.empty:
                prev_by_sym = upd_valid.copy()
            else:
                prev_by_sym = pd.concat([prev_by_sym, upd_valid], axis=0)
                prev_by_sym = prev_by_sym.loc[~prev_by_sym.index.duplicated(keep="last")]


def _fetch_incremental_financials(
    fund_df: pd.DataFrame,
    last_fin_date: str,
    *,
    max_pages: int = MAX_FIN_PAGES,
) -> tuple[pd.DataFrame, str]:
    """Fail-soft incremental quarterly financial refresh from Eastmoney RPT_LICO_FN_CPD."""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    sym_set = set(fund_df["symbol"].astype(str))
    updates: dict[str, dict[str, Any]] = {}
    max_dt = last_fin_date
    reached_end = False
    try:
        with httpx.Client(timeout=12.0, headers=headers) as client:
            for page in range(1, max_pages + 1):
                r = client.get(EM_FIN_URL.format(page=page))
                r.raise_for_status()
                data = ((r.json().get("result") or {}).get("data")) or []
                if not data:
                    reached_end = True
                    break
                stop_early = False
                for row in data:
                    nd = str(row.get("NOTICE_DATE") or "")[:10]
                    if not nd or len(nd) < 10:
                        continue
                    if nd <= last_fin_date:
                        stop_early = True
                        break
                    code = str(row.get("SECURITY_CODE") or "")
                    sym = f"sh.{code}" if code.startswith("60") else (f"sz.{code}" if code.startswith("00") else "")
                    if not sym or sym not in sym_set:
                        continue
                    rep = str(row.get("REPORTDATE") or "")[:10]
                    af = _annualize_factor(rep)
                    np_raw = row.get("PARENT_NETPROFIT")
                    rev_raw = row.get("TOTAL_OPERATE_INCOME")
                    ocf_raw = row.get("MGJYXJJE")
                    roe_raw = row.get("WEIGHTAVG_ROE")
                    max_dt = max(max_dt, nd)
                    if sym not in updates or nd >= updates[sym]["pub_date"]:
                        updates[sym] = {
                            "pub_date": nd,
                            "ann_np_yi": (float(np_raw) * af / 1e8) if np_raw is not None else np.nan,
                            "ann_rev_yi": (float(rev_raw) * af / 1e8) if rev_raw is not None else np.nan,
                            "ocf_per_share": float(ocf_raw) if ocf_raw is not None else np.nan,
                            "roe_avg": float(roe_raw) if roe_raw is not None else np.nan,
                        }
                if stop_early:
                    reached_end = True
                    break
                time.sleep(0.15)
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[update_m3] WARN: incremental financials skipped ({exc})", flush=True)
        return fund_df, last_fin_date

    next_fin_date = max_dt if reached_end else last_fin_date
    if not reached_end:
        print(
            f"[update_m3] WARN: financials pagination hit cap ({max_pages} pages) before reaching "
            f"{last_fin_date}; keeping last_fin_date={last_fin_date} to avoid skipping filings.",
            flush=True,
        )

    if not updates:
        return fund_df, next_fin_date

    out = fund_df.copy()
    for idx, row in out.iterrows():
        u = updates.get(str(row["symbol"]))
        if u is None:
            continue
        out.at[idx, "pub_date"] = u["pub_date"]
        for col in ("ann_np_yi", "ann_rev_yi", "ocf_per_share", "roe_avg"):
            if np.isfinite(u[col]):
                out.at[idx, col] = round(u[col], 4)
    print(f"[update_m3] Updated {len(updates)} mainboard financial records through {max_dt} (watermark={next_fin_date})", flush=True)
    return out, next_fin_date


def _fetch_etf_series(end_str: str) -> dict[str, dict[str, dict[str, float]]]:
    """Fetch adjusted OHLC for 511010/511220/518880/513100 via Hithink Financial-API first, fallback Tencent/Sina/EM."""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    out: dict[str, dict[str, dict[str, float]]] = {}
    ths_key = hithink_get_api_key()
    with httpx.Client(timeout=15.0, headers=headers) as client:
        if ths_key:
            try:
                end_dt = date.fromisoformat(end_str)
                start_dt = date(2026, 10, 1)
                ths_dfs = hithink_fetch_etf_batch(client, list(ETF_META.keys()), start=start_dt, end=end_dt, api_key=ths_key)
                ths_snaps = hithink_fetch_etf_snapshot(client, list(ETF_META.keys()), api_key=ths_key)
                now_bj = datetime.now(BEIJING_TZ)
                for sym, tdf in ths_dfs.items():
                    if tdf is None or tdf.empty:
                        continue
                    series: dict[str, dict[str, float]] = {}
                    for r in tdf.itertuples(index=False):
                        if str(r.trade_date) <= end_str:
                            series[str(r.trade_date)] = {"open": float(r.open), "close": float(r.close)}
                    snap = ths_snaps.get(sym)
                    if snap and (now_bj.hour, now_bj.minute) >= (15, 5):
                        sdt = str(snap.get("trade_date") or "")
                        if sdt and sdt <= end_str and sdt not in series:
                            series[sdt] = {"open": float(snap["open"]), "close": float(snap["close"])}
                    if series:
                        out[sym] = series
                if out:
                    print(f"[update_m3] Hithink Financial-API fetched ETF series for {len(out)}/{len(ETF_META)} symbols", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[update_m3] WARN: Hithink ETF series failed, falling back ({exc})", flush=True)

        for sym in ETF_META:
            if sym in out:
                continue
            tc_sym = _etf_tc_sym(sym)
            series = {}
            try:
                r = client.get(TENCENT_KLINE_URL.format(tc_sym=tc_sym, beg="2026-10-01", end=end_str, cnt=120, adj="hfq"))
                r.raise_for_status()
                node = (r.json().get("data") or {}).get(tc_sym) or {}
                rows = node.get("hfqday") or node.get("day") or []
                for row in rows:
                    if len(row) >= 5 and str(row[0]) <= end_str:
                        series[row[0]] = {"open": float(row[1]), "close": float(row[2])}
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                print(f"[update_m3] WARN: Tencent ETF series failed for {sym} ({exc})", flush=True)
            if not series:
                try:
                    sina_u = f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={tc_sym}&scale=240&ma=no&datalen=60"
                    r = client.get(sina_u, headers={"Referer": "https://finance.sina.com.cn/"})
                    r.raise_for_status()
                    srows = r.json()
                    if isinstance(srows, list):
                        for row in srows:
                            if row.get("day") and row["day"] <= end_str:
                                series[row["day"]] = {"open": float(row["open"]), "close": float(row["close"])}
                except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                    print(f"[update_m3] WARN: Sina ETF series fallback failed for {sym} ({exc})", flush=True)
            if not series:
                try:
                    r = client.get(EM_KLINE_URL.format(secid=_etf_secid(sym), beg="20261001", end_date=end_str.replace("-", "")))
                    r.raise_for_status()
                    klines = ((r.json().get("data") or {}).get("klines")) or []
                    for line in klines:
                        parts = line.split(",")
                        if len(parts) >= 3:
                            series[parts[0]] = {"open": float(parts[1]), "close": float(parts[2])}
                except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                    print(f"[update_m3] WARN: Eastmoney ETF series fallback failed for {sym} ({exc})", flush=True)
            if not series:
                raise RuntimeError(f"Failed to fetch ETF series for {sym}")
            out[sym] = series
            time.sleep(0.15)
    return out


def _fetch_etf_raw_latest(fallback_date: str) -> dict[str, dict[str, Any]]:
    """Fetch real unadjusted latest prices for 511010/511220/518880/513100 (Hithink first, fallback Tencent/Sina)."""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    out: dict[str, dict[str, Any]] = {}
    ths_key = hithink_get_api_key()
    q_syms = ",".join(_etf_tc_sym(s) for s in ETF_META)
    with httpx.Client(timeout=12.0, headers=headers) as client:
        if ths_key:
            try:
                snaps = hithink_fetch_etf_snapshot(client, list(ETF_META.keys()), api_key=ths_key)
                now_bj = datetime.now(BEIJING_TZ)
                for sym, s in snaps.items():
                    px = float(s["close"])
                    pre_close = float(s.get("prev_close") or px)
                    td_str = str(s.get("trade_date") or fallback_date)
                    if td_str == now_bj.date().isoformat() and (now_bj.hour < 15 or (now_bj.hour == 15 and now_bj.minute < 5)):
                        px = pre_close if pre_close > 0 else px
                        td_str = fallback_date
                    if px > 0:
                        out[sym] = {
                            "code": str(s["code"]),
                            "name": ETF_META[sym],
                            "close": round(px, 3),
                            "trade_date": td_str,
                        }
            except Exception as exc:  # noqa: BLE001
                print(f"[update_m3] WARN: Hithink raw ETF latest failed ({exc})", flush=True)
        try:
            r = client.get(f"https://qt.gtimg.cn/q={q_syms}")
            r.raise_for_status()
            for line in r.text.splitlines():
                line = line.strip()
                if not line.startswith("v_") or '="' not in line:
                    continue
                lhs, rhs = line.split('="', 1)
                tc_key = lhs[2:].lower()
                code = tc_key[2:]
                ushj = f"USHJ{code}"
                if ushj not in ETF_META or ushj in out:
                    continue
                f = rhs.rstrip('";').split("~")
                if len(f) < 31:
                    continue
                px = float(f[3]) if f[3] else 0.0
                pre_close = float(f[4]) if len(f) > 4 and f[4] else px
                ts = f[30].strip()
                td_str = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}" if len(ts) >= 8 and ts[:8].isdigit() else fallback_date
                now_bj = datetime.now(BEIJING_TZ)
                if td_str == now_bj.date().isoformat() and (now_bj.hour < 15 or (now_bj.hour == 15 and now_bj.minute < 5)):
                    px = pre_close if pre_close > 0 else px
                    td_str = fallback_date
                if px > 0:
                    out[ushj] = {
                        "code": code,
                        "name": ETF_META[ushj],
                        "close": round(px, 3),
                        "trade_date": td_str,
                    }
        except (httpx.HTTPError, OSError, ValueError) as exc:
            print(f"[update_m3] WARN: qt.gtimg raw ETF latest failed ({exc})", flush=True)
        # Fail-soft Sina fallback for any missing ETF
        for sym, meta_name in ETF_META.items():
            if sym in out:
                continue
            tc_sym = _etf_tc_sym(sym)
            try:
                su = f"https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol={tc_sym}&scale=240&ma=no&datalen=5"
                r = client.get(su, headers={"Referer": "https://finance.sina.com.cn/"})
                r.raise_for_status()
                rows = r.json()
                if isinstance(rows, list) and rows:
                    now_bj = datetime.now(BEIJING_TZ)
                    is_before_close = (now_bj.hour, now_bj.minute) < (15, 5)
                    today_bj_str = now_bj.date().isoformat()
                    valid_rows = [
                        row
                        for row in rows
                        if isinstance(row, dict)
                        and str(row.get("day") or "")
                        and str(row.get("day")) <= fallback_date
                        and not (is_before_close and str(row.get("day")) >= today_bj_str)
                    ]
                    if valid_rows:
                        last = valid_rows[-1]
                        px = float(last["close"])
                        if px > 0:
                            out[sym] = {
                                "code": sym[-6:],
                                "name": meta_name,
                                "close": round(px, 3),
                                "trade_date": str(last.get("day") or fallback_date),
                            }
            except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
                print(f"[update_m3] WARN: Sina raw ETF latest fallback failed for {sym} ({exc})", flush=True)
    return out


def _prev_close_adj(prev_bar: pd.DataFrame, last_bar: pd.DataFrame, sym: str) -> float:
    if prev_bar is None or prev_bar.empty or sym not in prev_bar.index or sym not in last_bar.index:
        return 0.0
    if "close" not in prev_bar.columns or pd.isna(prev_bar.at[sym, "close"]):
        return 0.0
    prev_cl = float(prev_bar.at[sym, "close"])
    if prev_cl <= 0.0:
        return 0.0
    if "adjust_factor" in prev_bar.columns and "adjust_factor" in last_bar.columns:
        pf = prev_bar.at[sym, "adjust_factor"]
        cf = last_bar.at[sym, "adjust_factor"]
        if pd.notna(pf) and pd.notna(cf) and float(cf) > 0.0 and float(pf) > 0.0:
            return prev_cl * (float(pf) / float(cf))
    return prev_cl


def _is_one_word_limit_up(op: float, hi: float, lo: float, prev_cl: float) -> bool:
    return op > 0.0 and prev_cl > 0.0 and hi > 0.0 and lo > 0.0 and abs(hi - lo) <= 1e-6 and (op / prev_cl - 1.0) >= 0.095


def _is_one_word_limit_down(op: float, hi: float, lo: float, prev_cl: float) -> bool:
    return op > 0.0 and prev_cl > 0.0 and hi > 0.0 and lo > 0.0 and abs(hi - lo) <= 1e-6 and (op / prev_cl - 1.0) <= -0.095


def _bar_is_limit_move(last_bar: pd.DataFrame, prev_bar: pd.DataFrame, sym: str, *, direction: str) -> bool:
    if sym not in last_bar.index or "open" not in last_bar.columns:
        return False
    if "high" not in last_bar.columns or "low" not in last_bar.columns:
        return False
    op_v, hi_v, lo_v = last_bar.at[sym, "open"], last_bar.at[sym, "high"], last_bar.at[sym, "low"]
    if pd.isna(op_v) or pd.isna(hi_v) or pd.isna(lo_v):
        return False
    prev_cl = _prev_close_adj(prev_bar, last_bar, sym)
    if direction == "up":
        return _is_one_word_limit_up(float(op_v), float(hi_v), float(lo_v), prev_cl)
    return _is_one_word_limit_down(float(op_v), float(hi_v), float(lo_v), prev_cl)


def _bar_turnover(last_bar: pd.DataFrame, sym: str) -> float:
    if sym not in last_bar.index:
        return 0.0
    if "amount" in last_bar.columns and pd.notna(last_bar.at[sym, "amount"]):
        amt = float(last_bar.at[sym, "amount"])
        if amt > 0.0:
            return amt
    if "volume" in last_bar.columns and "close" in last_bar.columns:
        vol_v, cl_v = last_bar.at[sym, "volume"], last_bar.at[sym, "close"]
        if pd.notna(vol_v) and pd.notna(cl_v) and float(vol_v) > 0.0 and float(cl_v) > 0.0:
            return float(vol_v) * float(cl_v)
    return 0.0


def _pos_years_label(snapshot: dict[str, Any], sid: str) -> str:
    yrs = ((snapshot.get("strategies") or {}).get(sid) or {}).get("yearly_ret_pct") or {}
    vals = [v for v in yrs.values() if isinstance(v, (int, float))] if isinstance(yrs, dict) else []
    if not vals:
        return ""
    pos = sum(1 for v in vals if v > 0)
    tot = len(vals)
    return f"{pos}/{tot}全正" if pos == tot else f"{pos}/{tot}正"


def _align_etf_prices(
    raw_etf: dict[str, dict[str, dict[str, float]]],
    anchor_marks: dict[str, float],
    prev_date: str,
    fallback_latest_prices: dict[str, float] | None = None,
) -> dict[str, dict[str, dict[str, float]]]:
    """Scale fresh ETF HFQ bars to match exact frozen backtest price level on prev_date.

    When a symbol has no positive anchor mark yet, optionally scale to its real
    latest unadjusted market price so future 100-share lot sizing is realistic.
    """
    aligned: dict[str, dict[str, dict[str, float]]] = {}
    fb_map = fallback_latest_prices or {}
    for sym, series in raw_etf.items():
        scale = 1.0
        anchor = anchor_marks.get(sym)
        if anchor and anchor > 0 and prev_date in series and series[prev_date]["close"] > 0:
            scale = anchor / series[prev_date]["close"]
        elif anchor and anchor > 0:
            # Find nearest prior date <= prev_date
            prior = sorted(d for d in series if d <= prev_date)
            if prior and series[prior[-1]]["close"] > 0:
                scale = anchor / series[prior[-1]]["close"]
        elif series and fb_map:
            fb_raw = fb_map.get(sym) if sym in fb_map else fb_map.get(sym[-6:])
            fb_px = float(fb_raw.get("close") or 0.0) if isinstance(fb_raw, dict) else (float(fb_raw) if fb_raw is not None else 0.0)
            latest_dt = max(series)
            latest_cl = float(series[latest_dt]["close"]) if series[latest_dt].get("close") else 0.0
            if fb_px > 0.0 and latest_cl > 0.0:
                scale = fb_px / latest_cl
        aligned[sym] = {
            d: {"open": v["open"] * scale, "close": v["close"] * scale}
            for d, v in series.items()
        }
    return aligned


def _step_forward_day(
    day_str: str,
    bars_up_to_d: pd.DataFrame,
    fund_df: pd.DataFrame,
    etf_aligned: dict[str, dict[str, dict[str, float]]],
    state: dict[str, Any],
    recent_breadth: list[list[Any]],
    name_map: dict[str, str],
    target_vids: list[str] | None = None,
    bar_date_idx: dict[str, int] | None = None,
) -> tuple[float, float, dict[str, list[dict[str, Any]]]]:
    """Advance selected M3/S14 strategy states by exactly ONE trading day (strictly causal)."""
    active_vids = list(target_vids) if target_vids is not None else list(TRACKED_WITH_CASH)
    day_obj = date.fromisoformat(day_str)
    if bar_date_idx is None:
        bar_date_idx = {str(d): idx for idx, d in enumerate(sorted(bars_up_to_d["trade_date"].unique()))}
    # Compute cross-sectional stats as of day_str
    g = bars_up_to_d.groupby("symbol", sort=False)
    # Pre-filter last 25 bars for MA20, ADV20, ret_1d
    tail25 = bars_up_to_d.groupby("symbol", sort=False).tail(25)
    last_bar = tail25.groupby("symbol", sort=False).tail(1).set_index("symbol")
    prev_bar = tail25.groupby("symbol", sort=False).nth(-2).set_index("symbol") if len(tail25) > len(last_bar) else last_bar.iloc[0:0]
    ma20 = tail25.groupby("symbol", sort=False)["hfq_close"].apply(lambda s: s.tail(20).mean() if len(s) >= 20 else np.nan)
    adv20 = tail25.groupby("symbol", sort=False)["amount"].apply(lambda s: s.tail(20).mean() if len(s) >= 20 else np.nan)

    f_idx = fund_df.set_index("symbol")
    valid_syms = last_bar.index[(last_bar["trade_date"].astype(str) == day_str) & (last_bar["volume"] > 0)].tolist()

    # Broad mainboard breadth (age >= 60) & EW daily return
    above_cnt = 0
    tot_b = 0
    ew_rets = []
    for sym in valid_syms:
        age = int(f_idx.at[sym, "bar_index"]) if sym in f_idx.index else 0
        if age < 60:
            continue
        hc = float(last_bar.at[sym, "hfq_close"])
        mv = float(ma20.get(sym, np.nan))
        if np.isfinite(mv) and mv > 0:
            tot_b += 1
            if hc > mv:
                above_cnt += 1
        if sym in prev_bar.index:
            phc = float(prev_bar.at[sym, "hfq_close"])
            if phc > 0:
                ew_rets.append(max(-0.22, min(0.22, hc / phc - 1.0)))

    pct_ma20 = (above_cnt / tot_b) if tot_b > 0 else 0.5
    ew_ret_1d = float(np.mean(ew_rets)) if ew_rets else 0.0
    del g

    # Determine if day_str triggers M3 panic gate
    recent_b_vals = [x[1] for x in recent_breadth[-2:] if x[1] is not None] + [pct_ma20]
    panic_gate = (pct_ma20 <= 0.12) or (min(recent_b_vals) <= 0.10 and ew_ret_1d > 0.0)
    breadth_norm = pct_ma20 >= 0.60

    # Build candidate rankings only if panic_gate fires (saves massive compute on normal days!)
    ranked_m3_candidates: list[dict[str, Any]] = []
    ranked_s14_candidates: list[dict[str, Any]] = []
    if panic_gate:
        cand_rows = []
        for sym in valid_syms:
            if sym not in f_idx.index:
                continue
            fr = f_idx.loc[sym]
            if bool(fr["is_st"]) or int(fr["bar_index"]) < 250:
                continue
            cl = float(last_bar.at[sym, "close"])
            hc = float(last_bar.at[sym, "hfq_close"])
            mv = float(ma20.get(sym, np.nan))
            av = float(adv20.get(sym, np.nan))
            if cl <= 3.0 or not np.isfinite(mv) or mv <= 0 or not np.isfinite(av) or av < 30e6:
                continue
            dist20 = hc / mv - 1.0
            if dist20 > -0.08:
                continue
            if sym in prev_bar.index:
                phc = float(prev_bar.at[sym, "hfq_close"])
                r1 = (hc / phc - 1.0) if phc > 0 else 0.0
                if r1 <= -0.05:
                    continue
            ann_np = float(fr["ann_np_yi"]) if pd.notna(fr["ann_np_yi"]) else np.nan
            ann_rev = float(fr["ann_rev_yi"]) if pd.notna(fr["ann_rev_yi"]) else np.nan
            ocf = float(fr["ocf_per_share"]) if pd.notna(fr["ocf_per_share"]) else np.nan
            roe = float(fr["roe_avg"]) if pd.notna(fr["roe_avg"]) else np.nan
            cap = float(fr["cap_yi"]) if pd.notna(fr["cap_yi"]) else np.nan
            ep = float(fr["pit_ep"]) if pd.notna(fr["pit_ep"]) else np.nan
            if not all(np.isfinite(v) for v in (ann_np, ann_rev, ocf, roe, cap, ep)):
                continue
            if cap < 20.0 or ann_np < 1.0 or ann_rev < 5.0 or ocf <= 0.0 or ep < 0.03:
                continue
            # Check causal weekly Wyckoff distribution warning on candidate only
            sym_df = bars_up_to_d.loc[bars_up_to_d["symbol"] == sym]
            if compute_weekly_dist_warn(sym_df):
                continue
            cand_rows.append(
                {
                    "symbol": sym,
                    "name": str(fr["name"]),
                    "pub_date": str(fr["pub_date"]),
                    "close": cl,
                    "ep": ep,
                    "roe": roe,
                    "dist_ma20": dist20,
                    "adv20": av,
                    "cap_yi": cap,
                    "ann_np_yi": ann_np,
                    "ann_rev_yi": ann_rev,
                }
            )
        if cand_rows:
            cdf = pd.DataFrame(cand_rows)
            cdf["score"] = (
                0.40 * cdf["ep"].rank(pct=True)
                + 0.30 * cdf["roe"].rank(pct=True)
                + 0.30 * (-cdf["dist_ma20"]).rank(pct=True)
            )
            cdf = cdf.sort_values(["score", "symbol"], ascending=[False, True])
            ranked_m3_candidates = cdf.to_dict("records")

            sdf = cdf.loc[(cdf["cap_yi"] >= 50.0) & (cdf["ann_np_yi"] >= 2.0) & (cdf["ann_rev_yi"] >= 10.0) & (cdf["ep"] >= 0.04)].copy()
            if not sdf.empty:
                sdf["score"] = (
                    0.40 * sdf["ep"].rank(pct=True)
                    + 0.30 * sdf["roe"].rank(pct=True)
                    + 0.30 * (-sdf["dist_ma20"]).rank(pct=True)
                )
                sdf = sdf.sort_values(["score", "symbol"], ascending=[False, True])
                ranked_s14_candidates = sdf.to_dict("records")

    actions_today: dict[str, list[dict[str, Any]]] = {}

    for vid in active_vids:
        cfg = STRATEGY_CONFIGS[vid]
        is_s14 = cfg["family"] == "S14_1B"
        max_slots = int(cfg["max_slots"])
        stop_pct = float(cfg["catastrophic_stop_pct"])
        min_comm = float(cfg["min_commission"])
        init_cap = float(cfg["initial_capital"])
        ranked_candidates = ranked_s14_candidates if is_s14 else ranked_m3_candidates

        st = state["strategies"][vid]
        w_tgt = SLEEVE_WEIGHTS[vid]
        cash = float(st["cash"])
        held = st["held_stocks"]
        etf_held = st["etf_held"]
        etf_cost = st["etf_cost_basis"]
        etf_mark = st["etf_last_mark"]
        last_exits = st.get("last_exit_dates", {})
        cur_camp = st.get("cur_campaign")

        # 1a. Execute queued stock sells at day_str open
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
                    cur_camp["n_trades"] += 1
                    cur_camp["realized_pnl"] += net_pnl
                last_exits[sym] = day_str
                sell_map.pop(sym, None)
            else:
                still_held.append(pos)
        held = still_held
        st["queued_sell_next"] = list(sell_map.values())

        if cur_camp is not None and len(held) == 0:
            c_pnl = float(cur_camp["realized_pnl"])
            st["forward_closed_campaigns"].append(
                {
                    "start_date": cur_camp["start_date"],
                    "end_date": day_str,
                    "holding_bars": int(cur_camp.get("holding_bars", 0)),
                    "n_trades": int(cur_camp["n_trades"]),
                    "campaign_ret_pct": round(c_pnl / cur_camp["start_nav"] * 100.0, 2) if cur_camp["start_nav"] > 0 else 0.0,
                    "campaign_pnl": round(c_pnl, 2),
                }
            )
            cur_camp = None

        # 1b. Execute queued ETF target transition at day_str open
        # Guard defensive ETF entry (`bool(etf_tgt)`) so it waits until stuck stock sells clear.
        etf_tgt = st.get("queued_etf_target_next")
        if etf_tgt is not None and (not etf_tgt or not held):
            open_etf_val = sum(
                q * (etf_aligned[s][day_str]["open"] if (s in etf_aligned and day_str in etf_aligned[s]) else etf_mark.get(s, 0.0))
                for s, q in etf_held.items()
            )
            open_total = cash + open_etf_val
            desired = {}
            for s, w in etf_tgt.items():
                if w > 0 and s in etf_aligned and day_str in etf_aligned[s]:
                    px_b = etf_aligned[s][day_str]["open"] * (1.0 + SLIP)
                    desired[s] = 100 * floor((open_total * w) / (100.0 * px_b))
            for s in list(etf_held):
                cur_q = etf_held[s]
                sell_q = cur_q - desired.get(s, 0)
                if sell_q <= 0 or s not in etf_aligned or day_str not in etf_aligned[s]:
                    continue
                px_s = etf_aligned[s][day_str]["open"] * (1.0 - SLIP)
                notional = sell_q * px_s
                fee = etf_fee_custom(notional, min_comm=min_comm)
                avg_c = etf_cost.get(s, 0.0) / cur_q if cur_q > 0 else 0.0
                etf_cost[s] = etf_cost.get(s, 0.0) - avg_c * sell_q
                st["etf_realized_pnl"] = round(st.get("etf_realized_pnl", 0.0) + (notional - fee) - avg_c * sell_q, 2)
                cash += notional - fee
                if cur_q - sell_q == 0:
                    del etf_held[s]
                    etf_cost[s] = 0.0
                else:
                    etf_held[s] = cur_q - sell_q
            if etf_tgt:
                for s, tgt_q in desired.items():
                    cur_q = etf_held.get(s, 0)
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
                    etf_mark[s] = etf_aligned[s][day_str]["open"]
            st["queued_etf_target_next"] = None

        # 1c. Execute queued stock buys at day_str open
        held_syms = {p_["symbol"] for p_ in held}
        for qb in st.get("queued_buy_next", []):
            sym = qb["symbol"]
            if sym in held_syms or len(held) >= max_slots:
                continue
            if sym not in last_bar.index or float(last_bar.at[sym, "volume"]) <= 0:
                continue
            if _bar_is_limit_move(last_bar, prev_bar, sym, direction="up"):
                continue
            px = float(last_bar.at[sym, "open"]) * (1.0 + SLIP)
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
                cur_camp = {
                    "start_date": day_str,
                    "start_nav": cash + sum(e_q * etf_mark.get(s, 0.0) for s, e_q in etf_held.items()),
                    "n_trades": 0,
                    "realized_pnl": 0.0,
                    "holding_bars": 0,
                }
            cash -= notional + fee
            fac = float(last_bar.at[sym, "adjust_factor"])
            hc = float(last_bar.at[sym, "hfq_close"])
            fr = f_idx.loc[sym] if sym in f_idx.index else None
            held.append(
                {
                    "symbol": sym,
                    "pub_date": str(fr["pub_date"]) if fr is not None else "",
                    "signal_date": qb["signal_date"],
                    "entry_date": day_str,
                    "entry_px": round(px, 4),
                    "entry_fac": round(fac, 6),
                    "entry_hfq": round(px * fac, 6),
                    "mark_hfq": round(hc, 6),
                    "mark_raw": round(hc / fac, 4) if fac > 0 else round(px, 4),
                    "hold_days": 0,
                    "shares": int(q),
                    "shares_left": int(q),
                    "cost": round(notional + fee, 2),
                    "received": 0.0,
                    "entry_ep": round(float(fr["pit_ep"]), 5) if (fr is not None and pd.notna(fr["pit_ep"])) else 0.0,
                    "entry_roe": round(float(fr["roe_avg"]), 3) if (fr is not None and pd.notna(fr["roe_avg"])) else 0.0,
                    "entry_dist_ma20": round(float(qb.get("dist_ma20", 0.0)), 5),
                }
            )
            held_syms.add(sym)
        st["queued_buy_next"] = []

        # 2. End-of-day mark-to-market
        stock_val = 0.0
        for pos in held:
            sym = pos["symbol"]
            if pos["entry_date"] < day_str:
                pos["hold_days"] += 1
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

        # 3. End-of-day exit signal generation for next open
        queued_sells = list(st.get("queued_sell_next", []))
        already_selling = {q["symbol"] for q in queued_sells}
        for pos in held:
            sym = pos["symbol"]
            if sym in already_selling:
                continue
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
            elif pos["hold_days"] >= MIN_HOLD_DAYS and breadth_norm:
                reason = "BREADTH_NORM"
            elif pos["hold_days"] >= MAX_HOLD_DAYS:
                reason = "MAX_HOLD"
            if reason is not None:
                queued_sells.append({"symbol": sym, "signal_date": day_str, "reason": reason})
                already_selling.add(sym)
        st["queued_sell_next"] = queued_sells

        # 4. End-of-day entry signal generation for next open
        entering = False
        avail_slots = max(0, max_slots - len(held))
        if avail_slots > 0 and not breadth_norm and panic_gate and ranked_candidates:
            picks = []
            slot_budget = nav / max_slots
            for cand in ranked_candidates:
                if len(picks) >= avail_slots:
                    break
                sym = cand["symbol"]
                if sym in held_syms:
                    continue
                le = last_exits.get(sym)
                if _is_in_cooldown(le, day_str, bar_date_idx, cooldown_days=COOLDOWN_DAYS):
                    continue
                if is_s14 and (100.0 * float(cand["close"]) * (1.0 + SLIP) > slot_budget * 0.98):
                    continue
                picks.append(
                    {
                        "symbol": sym,
                        "name": cand["name"],
                        "signal_date": day_str,
                        "budget": round(slot_budget, 2),
                        "close": round(cand["close"], 3),
                        "ep": round(cand["ep"], 5),
                        "roe": round(cand["roe"], 3),
                        "dist_ma20": round(cand["dist_ma20"], 5),
                    }
                )
            if picks:
                st["queued_buy_next"] = picks
                entering = True
                actions_today[vid] = picks

        # 5. Defensive ETF sleeve scheduling for next open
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

    return pct_ma20, ew_ret_1d, actions_today


def _build_live_klines(
    bars_df: pd.DataFrame,
    needed_entries: list[tuple[str, str, str | None, str]],
) -> dict[str, list[list[Any]]]:
    """Build OHLCV + MA20 K-line windows from rolling bars scaled to entry_px."""
    out: dict[str, list[list[Any]]] = {}
    for sym, entry_dt, exit_dt, key in needed_entries:
        sdf = bars_df.loc[bars_df["symbol"] == sym].sort_values("trade_date").reset_index(drop=True)
        if sdf.empty:
            continue
        sdf["ma20_hfq"] = pd.to_numeric(sdf["hfq_close"], errors="coerce").rolling(20, min_periods=1).mean()
        dates_s = sdf["trade_date"].astype(str).tolist()
        e_idx = next((idx for idx, d in enumerate(dates_s) if d >= entry_dt), None)
        if e_idx is None:
            e_idx = max(0, len(dates_s) - 1)
            win_lo = max(0, len(dates_s) - 70)
            win_hi = len(dates_s) - 1
        elif exit_dt is not None:
            x_idx = next((idx for idx, d in enumerate(dates_s) if d >= exit_dt), len(dates_s) - 1)
            win_lo = max(0, e_idx - 25)
            win_hi = min(len(dates_s) - 1, x_idx + 15)
        else:
            win_lo = max(0, e_idx - 25)
            win_hi = len(dates_s) - 1
        entry_fac = float(sdf.loc[e_idx, "adjust_factor"])
        if not np.isfinite(entry_fac) or entry_fac <= 0.0:
            entry_fac = 1.0
        rows = []
        for idx in range(win_lo, win_hi + 1):
            r = sdf.iloc[idx]
            rows.append(
                [
                    str(r["trade_date"]),
                    round(float(r["hfq_open"]) / entry_fac, 3),
                    round(float(r["hfq_high"]) / entry_fac, 3),
                    round(float(r["hfq_low"]) / entry_fac, 3),
                    round(float(r["hfq_close"]) / entry_fac, 3),
                    round(float(r["volume"])) if np.isfinite(r["volume"]) else 0,
                    round(float(r["ma20_hfq"]) / entry_fac, 3) if np.isfinite(r["ma20_hfq"]) else None,
                ]
            )
        out[key] = rows
    return out


def _extend_benchmarks(
    hist_benchmarks: dict[str, Any],
    etf_aligned_m3: dict[str, dict[str, dict[str, float]]],
    etf_aligned_s14: dict[str, dict[str, dict[str, float]]],
    target_dates: list[str],
) -> dict[str, Any]:
    """Extend frozen benchmark curves forward through target_dates using aligned ETF closes."""
    bench_specs: dict[str, tuple[dict[str, float], dict[str, dict[str, dict[str, float]]]]] = {
        "BENCH_BOND_100": (SLEEVE_WEIGHTS["M3_BOND_100"], etf_aligned_m3),
        "BENCH_BOND70_GOLD30": (SLEEVE_WEIGHTS["M3_BOND70_GOLD30"], etf_aligned_m3),
        "BENCH_BOND50_GOLD25_NDX25": (SLEEVE_WEIGHTS["M3_BOND50_GOLD25_NDX25"], etf_aligned_m3),
        "BENCH_CB70_G30": (SLEEVE_WEIGHTS["S14_5K_CB70_G30"], etf_aligned_s14),
        "BENCH_CB50_G25_N25": (SLEEVE_WEIGHTS["S14_5K_CB50_G25_N25"], etf_aligned_s14),
    }
    out: dict[str, Any] = {}
    for bid, bobj in hist_benchmarks.items():
        curve = [list(pt) for pt in bobj.get("curve", [])]
        w_map, e_map = bench_specs.get(bid, ({}, etf_aligned_m3))
        if curve and w_map:
            prev_d = str(curve[-1][0])
            nav = float(curve[-1][1])
            for d_str in target_dates:
                if d_str <= prev_d:
                    continue
                port_ret = 0.0
                for sym, w in w_map.items():
                    s_map = e_map.get(sym, {})
                    p_prev = s_map.get(prev_d, {}).get("close")
                    p_cur = s_map.get(d_str, {}).get("close")
                    if p_prev and p_cur and p_prev > 0:
                        port_ret += w * (p_cur / p_prev - 1.0)
                nav *= 1.0 + port_ret
                curve.append([d_str, round(nav, 5)])
                prev_d = d_str
        out[bid] = {**bobj, "curve": curve}
    return out


def _summarize_tier_for_signal(
    snapshot: dict[str, Any],
    state: dict[str, Any] | None,
    ref_id: str,
    tier_strats: tuple[str, ...],
    capital: float,
    max_slots: int,
) -> dict[str, Any] | None:
    if ref_id not in snapshot["strategies"]:
        return None
    ref = snapshot["strategies"][ref_id]
    act = ref["action"]
    held_raw = ref.get("held_stocks", [])
    held_name_map = {str(h["symbol"]): str(h.get("name") or h["symbol"]) for h in held_raw}
    spot_map = snapshot.get("etf_latest_prices") or {}
    buys = [
        {
            "code": str(q["symbol"])[-6:],
            "name": str(q.get("name") or q["symbol"]),
            "close": round(float(q["close"]), 3),
            "lots": floor((capital / max_slots) / (float(q["close"]) * 100.0)) if float(q["close"]) > 0 else 0,
        }
        for q in act.get("queued_buys", [])
    ]
    sells = [
        {
            "code": str(q["symbol"])[-6:],
            "name": held_name_map.get(str(q["symbol"]), str(q["symbol"])),
            "reason_zh": REASON_ZH.get(str(q.get("reason", "")), str(q.get("reason", ""))),
        }
        for q in act.get("queued_sells", [])
    ]
    rebal_ids: list[str] = []
    if state is not None:
        for sid in tier_strats:
            qt = (state.get("strategies", {}).get(sid) or {}).get("queued_etf_target_next")
            if qt is not None and not buys and len(held_raw) == 0:
                rebal_ids.append(sid)
    idle_etf_lots = []
    for sym, w in ref.get("target_weights", {}).items():
        px = float((spot_map.get(sym) or {}).get("close") or 0.0)
        lots = floor((capital * float(w)) / (px * 100.0)) if px > 0 else 0
        idle_etf_lots.append(
            {
                "code": sym[-6:],
                "name": ETF_META.get(sym, sym),
                "weight_pct": round(float(w) * 100.0, 0),
                "lots": lots,
                "shares": lots * 100,
                "est_cny": round(lots * 100 * px, 0) if px > 0 else 0,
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
        "held_count": len(held_raw),
        "held_summary": [
            {"code": str(h["symbol"])[-6:], "name": str(h.get("name") or h["symbol"]), "ret_pct": round(float(h["unrealized_ret_pct"]), 2)}
            for h in held_raw[:3]
        ],
        "rebalance_ids": rebal_ids,
        "idle_etf_lots": idle_etf_lots,
    }


def _format_tier_md(label: str, tier: dict[str, Any]) -> list[str]:
    out = [f"**{label}**（净值 `{tier['latest_nav']:.4f}`）"]
    if tier["queued_buys"]:
        for b in tier["queued_buys"]:
            out.append(f"- 明日买入 `{b['code']}` {b['name']} `{b['lots']}`手 ({b['lots']*100}股) @≈¥{b['close']:.2f}")
    elif tier["queued_sells"]:
        for s in tier["queued_sells"]:
            out.append(f"- 明日卖出 `{s['code']}` {s['name']}（{s['reason_zh']}）")
    elif tier["held_summary"]:
        hs = "、".join(f"`{h['code']}`{h['name']}({h['ret_pct']:+.1f}%)" for h in tier["held_summary"])
        out.append(f"- 持有中：{hs}")
    else:
        if tier["idle_etf_lots"]:
            etf_str = " / ".join(
                f"{e['code']}{e['name']} {e['lots']}手" if e["lots"] > 0 else f"{e['code']}不足1手"
                for e in tier["idle_etf_lots"]
            )
            out.append(f"- 空窗期底仓参考：{etf_str}")
        else:
            out.append("- 空窗期：持有现金")
    if tier["rebalance_ids"]:
        out.append(f"- 防守ETF触发漂移再平衡：{', '.join(tier['rebalance_ids'])}")
    return out


def _build_stock_guardrails(
    strategies_view: dict[str, Any],
    *,
    api_key: str,
    max_symbols: int = 20,
) -> dict[str, dict[str, Any]]:
    """Fetch 9:25 auction snapshot & recent notices for queued/held M3/S14 stocks (fail-soft)."""
    if not api_key:
        return {}
    syms: list[str] = []
    seen: set[str] = set()
    for sv in strategies_view.values():
        act = sv.get("action") or {}
        for row in list(act.get("queued_buys") or []) + list(act.get("queued_sells") or []) + list(sv.get("held_stocks") or []):
            s = str(row.get("symbol") or "").strip()
            if s and s not in seen:
                seen.add(s)
                syms.append(s)
            if len(syms) >= max_symbols:
                break
        if len(syms) >= max_symbols:
            break
    if not syms:
        return {}

    guardrails: dict[str, dict[str, Any]] = {}
    try:
        with httpx.Client(timeout=20.0) as client:
            try:
                auction_map = hithink_fetch_auction_snapshot(client, syms, stage="final", api_key=api_key)
            except Exception as exc:  # noqa: BLE001
                print(f"[update_m3] WARN: auction guardrail skipped ({type(exc).__name__})", flush=True)
                auction_map = {}
            for sym in syms:
                notices: list[dict[str, Any]] = []
                try:
                    notices = hithink_fetch_stock_notices(client, sym, limit=3, lookback_days=14, api_key=api_key)
                    time.sleep(0.08)
                except Exception as exc:  # noqa: BLE001
                    print(f"[update_m3] WARN: notices skipped for {sym} ({type(exc).__name__})", flush=True)
                auc = auction_map.get(sym)
                flags = list((auc or {}).get("risk_flags") or [])
                notice_kws = list(dict.fromkeys(kw for n in notices for kw in (n.get("risk_keywords") or [])))
                has_risk = bool(flags or notice_kws)
                guardrails[sym] = {
                    "code": sym[-6:],
                    "auction": auc,
                    "notices": notices,
                    "risk_flags": flags,
                    "notice_risk_keywords": notice_kws,
                    "has_risk": has_risk,
                }
    except Exception as exc:  # noqa: BLE001
        print(f"[update_m3] WARN: stock guardrails skipped ({type(exc).__name__})", flush=True)
        return {}
    return guardrails


def _format_guardrail_note(symbol: str, guardrails: dict[str, dict[str, Any]]) -> str:
    gr = guardrails.get(symbol)
    if not isinstance(gr, dict) or not gr.get("has_risk"):
        return ""
    parts: list[str] = []
    auc = gr.get("auction") or {}
    if auc.get("auction_pct") is not None and gr.get("risk_flags"):
        lbls = "/".join(AUCTION_FLAG_ZH.get(f, f) for f in gr["risk_flags"])
        parts.append(f"竞价 {float(auc['auction_pct']):+.2f}%（{lbls}）")
    kws = gr.get("notice_risk_keywords") or []
    if kws:
        top_n = next((n for n in (gr.get("notices") or []) if n.get("risk_keywords")), None)
        title_short = f"：{str(top_n['title'])[:26]}" if top_n else ""
        parts.append(f"近期公告含[{','.join(kws[:3])}]{title_short}")
    return "｜".join(parts)


def build_m3_signal_digest(
    snapshot: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact (~1.5-2.5 KB) signal feed for ClawBot & Server酱 covering all 9 strategies."""
    meta = snapshot["meta"]
    breadth = snapshot["breadth"]
    latest_date = str(meta["latest_trade_date"])
    pct_b = float(breadth["latest_pct_above_ma20"])
    pct_b_100 = round(pct_b * 100.0, 2)
    ew_ret_1d = float(breadth["latest_ew_ret_1d_pct"])
    buy_th = float(breadth.get("buy_threshold", 0.12)) * 100.0
    harvest_th = float(breadth.get("harvest_threshold", 0.60)) * 100.0

    ref_id = "M3_BOND70_GOLD30" if "M3_BOND70_GOLD30" in snapshot["strategies"] else snapshot["selected_strategies"][0]
    ref = snapshot["strategies"][ref_id]
    action = ref["action"]
    action_code = str(action["code"])
    held_raw = ref.get("held_stocks", [])
    held_name_map = {str(h["symbol"]): str(h.get("name") or h["symbol"]) for h in held_raw}

    queued_buys = [
        {
            "symbol": str(q["symbol"]),
            "code": str(q["symbol"])[-6:],
            "name": str(q.get("name") or q["symbol"]),
            "close": round(float(q["close"]), 3),
            "ep": round(float(q["ep"]), 4),
            "roe": round(float(q["roe"]), 2),
            "dist_ma20_pct": round(float(q["dist_ma20"]) * 100.0, 2),
        }
        for q in action.get("queued_buys", [])
    ]
    queued_sells = [
        {
            "symbol": str(q["symbol"]),
            "code": str(q["symbol"])[-6:],
            "name": held_name_map.get(str(q["symbol"]), str(q["symbol"])),
            "reason": str(q.get("reason", "")),
            "reason_zh": REASON_ZH.get(str(q.get("reason", "")), str(q.get("reason", ""))),
        }
        for q in action.get("queued_sells", [])
    ]
    held_stocks = [
        {
            "symbol": str(h["symbol"]),
            "code": str(h["symbol"])[-6:],
            "name": str(h.get("name") or h["symbol"]),
            "entry_date": str(h["entry_date"]),
            "entry_px": round(float(h["entry_px"]), 3),
            "current_px": round(float(h["current_px"]), 3),
            "hold_days": int(h["hold_days"]),
            "unrealized_ret_pct": round(float(h["unrealized_ret_pct"]), 2),
            "queued_sell_reason": h.get("queued_sell_reason"),
        }
        for h in held_raw
    ]

    strategies_compact: list[dict[str, Any]] = []
    rebalance_ids: list[str] = []
    for sid in snapshot["selected_strategies"]:
        sv = snapshot["strategies"][sid]
        queued_etf_tgt = None
        if state is not None:
            queued_etf_tgt = (state.get("strategies", {}).get(sid) or {}).get("queued_etf_target_next")
        etf_rebal = queued_etf_tgt is not None and not sv["action"].get("queued_buys") and len(sv.get("held_stocks", [])) == 0
        if etf_rebal:
            rebalance_ids.append(sid)
        daily_ret = sv.get("latest_daily_return")
        if daily_ret is None:
            daily_ret = (sv.get("period_returns") or {}).get("d1")
        if daily_ret is None:
            curve = sv.get("curve") or []
            if len(curve) >= 2 and float(curve[-2][1]) > 0:
                daily_ret = float(curve[-1][1]) / float(curve[-2][1]) - 1.0
        daily_ret_val = round(float(daily_ret), 6) if daily_ret is not None and math.isfinite(float(daily_ret)) else None
        daily_ret_pct = round(daily_ret_val * 100.0, 2) if daily_ret_val is not None else None
        strategies_compact.append(
            {
                "id": sid,
                "group": sv.get("group", "standard"),
                "title": sv["title"],
                "latest_nav": round(float(sv["latest_nav"]), 5),
                "latest_daily_return": daily_ret_val,
                "latest_daily_return_pct": daily_ret_pct,
                "action_code": str(sv["action"]["code"]),
                "defensive_weights": {
                    ETF_META.get(k, k) + f"({k[-6:]})": round(float(v) * 100.0, 1)
                    for k, v in sv.get("target_weights", {}).items()
                },
                "queued_etf_rebalance": etf_rebal,
                "queued_etf_target": queued_etf_tgt if isinstance(queued_etf_tgt, dict) else None,
            }
        )

    tier_10k = _summarize_tier_for_signal(snapshot, state, "S14_10K_CB70_G30", SMALL_10K_STRATS, 10000.0, 2)
    tier_5k = _summarize_tier_for_signal(snapshot, state, "S14_5K_CB70_G30", SMALL_5K_STRATS, 5000.0, 1)

    s14_has_action = bool(
        (tier_10k and (tier_10k["queued_buys"] or tier_10k["queued_sells"] or tier_10k["rebalance_ids"]))
        or (tier_5k and (tier_5k["queued_buys"] or tier_5k["queued_sells"] or tier_5k["rebalance_ids"]))
    )
    has_trade_action = bool(queued_buys or queued_sells or rebalance_ids or s14_has_action)
    if has_trade_action:
        urgency = "ACTION_REQUIRED"
    elif held_stocks or (tier_10k and tier_10k["held_count"]) or (tier_5k and tier_5k["held_count"]):
        urgency = "HOLD_BASKET"
    else:
        urgency = "HOLD_IDLE"

    buy_codes = ",".join(sorted(x["code"] for x in queued_buys))
    sell_codes = ",".join(sorted(x["code"] for x in queued_sells))
    rebal_str = ",".join(sorted(rebalance_ids))
    s10_tag = f"{tier_10k['action_code']}:{','.join(sorted(x['code'] for x in tier_10k['queued_buys']))}" if tier_10k else ""
    s5_tag = f"{tier_5k['action_code']}:{','.join(sorted(x['code'] for x in tier_5k['queued_buys']))}" if tier_5k else ""
    signal_id = f"{latest_date}|{action_code}|B:{buy_codes}|S:{sell_codes}|R:{rebal_str}|S10:{s10_tag}|S5:{s5_tag}"

    if queued_buys or (tier_10k and tier_10k["queued_buys"]) or (tier_5k and tier_5k["queued_buys"]):
        n_b = len(queued_buys) or len((tier_10k or {}).get("queued_buys") or [])
        summary_title = f"【冰点买入提醒】{latest_date} 宽度 {pct_b_100:.1f}% · 触发 {n_b} 只"
        summary_short = f"冰点买入触发 {n_b} 只 · 宽度{pct_b_100:.1f}% · 次日开盘执行"
    elif queued_sells or (tier_10k and tier_10k["queued_sells"]) or (tier_5k and tier_5k["queued_sells"]):
        n_s = len(queued_sells) or len((tier_10k or {}).get("queued_sells") or [])
        summary_title = f"【卖出提醒】{latest_date} 次日开盘卖出 {n_s} 只"
        summary_short = f"卖出提醒 {n_s} 只 · 宽度{pct_b_100:.1f}% · 次日开盘执行"
    elif rebalance_ids:
        summary_title = f"【底仓调仓】{latest_date} 防守ETF触发再平衡"
        summary_short = f"防守ETF触发再平衡 · 宽度{pct_b_100:.1f}%"
    elif urgency == "HOLD_BASKET":
        summary_title = f"【M3/S14持有中】{latest_date} 宽度 {pct_b_100:.1f}%"
        summary_short = f"个股篮子持有中 · 宽度{pct_b_100:.1f}% · 等权{ew_ret_1d:+.2f}%"
    else:
        summary_title = f"【M3/S14空窗期】{latest_date} 宽度 {pct_b_100:.1f}% · 持有防守ETF"
        summary_short = f"空窗期防守 · 宽度{pct_b_100:.1f}% · 等权{ew_ret_1d:+.2f}%"
    summary_short = summary_short[:60]

    lines = [
        f"![主板狙击日报]({M3_CHART_BASE_URL}?v={latest_date})",
        "",
        f"> `{latest_date}` ｜ MA20宽度 **{pct_b_100:.1f}%**（冰点 `{buy_th:.0f}%` / 收割 `{harvest_th:.0f}%`）｜ 等权 `{ew_ret_1d:+.2f}%`",
        f"> {action['detail']}",
    ]

    if tier_10k:
        lines.append("")
        lines.extend(_format_tier_md("1万·2槽推荐（S14_1B 70城投债+30金）", tier_10k))
    if tier_5k:
        lines.append("")
        lines.extend(_format_tier_md("5千·1槽推荐（S14_1B 70城投债+30金）", tier_5k))

    lines.append("")
    lines.append("### 标准版 10 槽 M3 动作")
    guardrails = snapshot.get("stock_guardrails") if isinstance(snapshot.get("stock_guardrails"), dict) else {}
    if queued_buys:
        lines.append("> 🔔 次日开盘卖出防守ETF，按总资金÷10等权买入：")
        for b in queued_buys:
            lines.append(
                f"> - `{b['code']}` {b['name']}（收 ¥{b['close']:.2f}｜超跌 {b['dist_ma20_pct']:+.1f}%｜EP {b['ep']*100:.1f}%｜ROE {b['roe']:.1f}%）"
            )
            gnote = _format_guardrail_note(b["symbol"], guardrails)
            if gnote:
                lines.append(f">   - ⚠️ 排雷提示：{gnote}")
    elif queued_sells:
        for s in queued_sells:
            lines.append(f"- 次日卖出 `{s['code']}` {s['name']}（{s['reason_zh']}）")
            gnote = _format_guardrail_note(s["symbol"], guardrails)
            if gnote:
                lines.append(f"  - ⚠️ 排雷提示：{gnote}")
        if len(queued_sells) >= len(held_stocks) and held_stocks:
            lines.append("- 清仓后切回所选防守 ETF 底仓。")
    elif held_stocks:
        for h in held_stocks[:10]:
            lines.append(f"- `{h['code']}` {h['name']}｜浮盈 `{h['unrealized_ret_pct']:+.2f}%`｜{h['hold_days']}天")
            gnote = _format_guardrail_note(h["symbol"], guardrails)
            if gnote:
                lines.append(f"  - ⚠️ 排雷提示：{gnote}")
    else:
        lines.append("- 空窗期持有 `511010` · `518880` · `513100` 防守底仓。")

    lines.append("")
    lines.append("**9套策略最新净值一览：**")
    lines.append("")
    lines.append("| 策略 | 今日 | 最新净值 |")
    lines.append("| :--- | :---: | :---: |")
    for sc in strategies_compact:
        dr_pct = sc.get("latest_daily_return_pct")
        dr_str = f"`{dr_pct:+.2f}%`" if dr_pct is not None else "--"
        lines.append(f"| {sc['title']} | {dr_str} | `{sc['latest_nav']:.4f}` |")

    lines.append("")
    lines.append("---")
    lines.append(f"[打开网页看板（免VPN直连）]({DASHBOARD_M3_URL}) ｜ [Cloudflare 备用]({DASHBOARD_M3_CF_URL})")
    lines.append("")
    lines.append("> 仅作策略信号参考，未启用自动实盘交易。")

    return {
        "schema_version": 2,
        "signal_id": signal_id,
        "generated_at": str(meta["generated_at"]),
        "latest_trade_date": latest_date,
        "release_date": str(meta["release_date"]),
        "dashboard_url": DASHBOARD_M3_URL,
        "urgency": urgency,
        "has_trade_action": has_trade_action,
        "action_code": action_code,
        "action_label": str(action["label"]),
        "action_detail": str(action["detail"]),
        "breadth": {
            "pct_above_ma20": pct_b,
            "pct_above_ma20_100": pct_b_100,
            "buy_threshold_100": buy_th,
            "harvest_threshold_100": harvest_th,
            "ew_ret_1d_pct": ew_ret_1d,
        },
        "queued_buys": queued_buys,
        "queued_sells": queued_sells,
        "held_stocks": held_stocks,
        "small_capital_10k": tier_10k,
        "small_capital_5k": tier_5k,
        "stock_guardrails": guardrails,
        "rebalance_strategy_ids": rebalance_ids,
        "strategies": strategies_compact,
        "summary_title": summary_title,
        "summary_short": summary_short,
        "summary_markdown": "\n".join(lines),
    }


def validate_m3_snapshot(snapshot: dict[str, Any]) -> None:
    if snapshot["meta"]["release_date"] != RELEASE_DATE:
        raise ValueError("Invalid release_date")
    if len(snapshot["strategies"]) != len(ALL_DISPLAY_STRATS):
        raise ValueError(f"Expected {len(ALL_DISPLAY_STRATS)} M3/S14 strategies, got {len(snapshot['strategies'])}")
    b = snapshot["breadth"]["latest_pct_above_ma20"]
    if not (0.0 <= b <= 1.0):
        raise ValueError(f"Invalid breadth pct_above_ma20={b}")
    for vid, sv in snapshot["strategies"].items():
        if not sv["curve"]:
            raise ValueError(f"{vid}: empty curve")
        prev_d = ""
        for d_str, nav in sv["curve"]:
            if not math.isfinite(nav) or nav <= 0:
                raise ValueError(f"{vid}: invalid nav {nav} on {d_str}")
            if prev_d and d_str <= prev_d:
                raise ValueError(f"{vid}: non-ascending date {d_str} <= {prev_d}")
            prev_d = d_str


def write_m3_snapshot_atomic(snapshot: dict[str, Any], target: Path = SNAPSHOT_OUT) -> None:
    validate_m3_snapshot(snapshot)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(target)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catchup-local", action="store_true", help="Backfill multi-day gap via Tencent fqkline")
    args = parser.parse_args()

    t0 = time.monotonic()
    bars_path = DATA_DIR / "m3_rolling_bars.parquet"
    fund_path = DATA_DIR / "m3_fundamentals.parquet"
    hist_path = DATA_DIR / "m3_history_frozen.json"
    state_path = DATA_DIR / "m3_forward_state.json"
    hist_kl_path = DATA_DIR / "m3_historical_klines.json"

    bars_df = pd.read_parquet(bars_path)
    bars_df["trade_date"] = pd.to_datetime(bars_df["trade_date"]).dt.date
    fund_df = pd.read_parquet(fund_path)
    hist = json.loads(hist_path.read_text(encoding="utf-8"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    hist_klines = json.loads(hist_kl_path.read_text(encoding="utf-8"))

    active_syms = sorted(fund_df["symbol"].astype(str).unique().tolist())
    name_map = {str(r.symbol): str(r.name) for r in fund_df.itertuples(index=False)}
    last_bar_date: date = bars_df["trade_date"].max()
    last_fwd_date = str(state["as_of_date"])
    today_bj = datetime.now(BEIJING_TZ).date()
    ths_key = hithink_get_api_key()
    trading_days: list[str] = []
    if ths_key:
        try:
            with httpx.Client(timeout=20.0) as cal_http:
                trading_days = hithink_fetch_trading_days(
                    cal_http,
                    start=today_bj - timedelta(days=30),
                    end=today_bj + timedelta(days=60),
                    api_key=ths_key,
                )
        except Exception as exc:  # noqa: BLE001
            print(f"[update_m3] WARN: Hithink trading calendar fallback ({type(exc).__name__})", flush=True)

    # 1. Fetch new stock bars (multi-day catchup OR daily Tencent batch quote)
    if args.catchup_local:
        print(f"[update_m3] Local catch-up from > {last_bar_date} through {today_bj}...", flush=True)
        last_rows = bars_df.sort_values("trade_date").groupby("symbol", sort=False).tail(1)
        last_hfq_map = {
            str(r.symbol): (r.trade_date, float(r.hfq_close))
            for r in last_rows.itertuples(index=False)
            if np.isfinite(r.hfq_close) and r.hfq_close > 0
        }
        new_df, _ = _fetch_catchup_bars(active_syms, last_bar_date, last_hfq_map, today_bj.isoformat())
        if not new_df.empty:
            for c in ("open", "high", "low", "close", "hfq_open", "hfq_high", "hfq_low", "hfq_close", "volume", "amount", "adjust_factor"):
                new_df[c] = new_df[c].astype(np.float32)
            new_df["tradestatus"] = new_df["tradestatus"].astype(np.int8)
            validate_new_bars_ohlc_and_hfq(bars_df, new_df)
            bars_df = pd.concat([bars_df, new_df], ignore_index=True)
            bars_df = bars_df.drop_duplicates(["trade_date", "symbol"], keep="last").sort_values(["trade_date", "symbol"]).reset_index(drop=True)
    else:
        print(f"[update_m3] Fetching Tencent batch quote for {len(active_syms)} stocks...", flush=True)
        snap, consensus_dt = _fetch_tencent_batch_snapshot(active_syms)
        stock_source_tag = "tencent_qt"
        ths_key = hithink_get_api_key()
        if ths_key and consensus_dt and consensus_dt > last_bar_date.isoformat():
            try:
                with httpx.Client(timeout=25.0) as ths_http:
                    dump_df, dump_max_dt = hithink_fetch_daily_k_10d(ths_http, api_key=ths_key)
                if not dump_df.empty and dump_max_dt >= consensus_dt:
                    day_df = dump_df[dump_df["trade_date"] == consensus_dt]
                    tc_to_sym = {hithink_to_thscode(s): s for s in active_syms}
                    overlay_cnt = 0
                    for row in day_df.itertuples(index=False):
                        orig_sym = tc_to_sym.get(str(row.thscode).upper())
                        if not orig_sym or orig_sym not in snap:
                            continue
                        cl = float(row.close_price or 0.0)
                        if cl <= 0.0:
                            continue
                        snap[orig_sym]["open"] = float(row.open_price or cl)
                        snap[orig_sym]["high"] = float(row.high_price or cl)
                        snap[orig_sym]["low"] = float(row.low_price or cl)
                        snap[orig_sym]["close"] = cl
                        snap[orig_sym]["volume"] = float(row.volume or 0.0)
                        snap[orig_sym]["amount"] = float(row.turnover or 0.0)
                        overlay_cnt += 1
                    if overlay_cnt > len(active_syms) * 0.85:
                        stock_source_tag = f"{HITHINK_SOURCE_NAME}_daily_k_10d+tencent_meta"
                        print(f"[update_m3] Overlaid {overlay_cnt} official Hithink OHLCV bars for {consensus_dt}", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[update_m3] WARN: Hithink daily-k-10d overlay skipped ({exc})", flush=True)
        now_bj = datetime.now(BEIJING_TZ)
        is_intraday_today = (
            consensus_dt == now_bj.date().isoformat()
            and (now_bj.hour < 15 or (now_bj.hour == 15 and now_bj.minute < 5))
        )
        if (
            consensus_dt == now_bj.date().isoformat()
            and trading_days
            and consensus_dt not in trading_days
        ):
            print(
                f"[update_m3] Skipping non-trading day {consensus_dt} per official Hithink calendar.",
                flush=True,
            )
            consensus_dt = None
        if is_intraday_today:
            print(
                f"[update_m3] Skipping intraday bar for {consensus_dt} "
                f"(current Beijing time {now_bj.strftime('%H:%M')} < 15:05 EOD).",
                flush=True,
            )
            consensus_dt = None
        if consensus_dt and consensus_dt > last_bar_date.isoformat():
            print(f"[update_m3] New trading day detected: {consensus_dt} (prev={last_bar_date})", flush=True)
            last_rows = bars_df.sort_values("trade_date").groupby("symbol", sort=False).tail(1).set_index("symbol")
            app_rows = []
            c_dt_obj = date.fromisoformat(consensus_dt)
            for sym, q in snap.items():
                if q["trade_date"] != consensus_dt:
                    continue
                if sym in last_rows.index:
                    prev_hc = float(last_rows.at[sym, "hfq_close"])
                    scale = prev_hc / q["pre_close"] if q["pre_close"] > 0 else 1.0
                else:
                    scale = 1.0
                if sym in name_map:
                    name_map[sym] = q["name"]
                app_rows.append(
                    {
                        "symbol": sym,
                        "trade_date": c_dt_obj,
                        "open": np.float32(q["open"]),
                        "high": np.float32(q["high"]),
                        "low": np.float32(q["low"]),
                        "close": np.float32(q["close"]),
                        "hfq_open": np.float32(q["open"] * scale),
                        "hfq_high": np.float32(q["high"] * scale),
                        "hfq_low": np.float32(q["low"] * scale),
                        "hfq_close": np.float32(q["close"] * scale),
                        "volume": np.float32(q["volume"]),
                        "amount": np.float32(q["amount"]),
                        "tradestatus": np.int8(1 if q["volume"] > 0 else 0),
                        "adjust_factor": np.float32(scale),
                    }
                )
            if app_rows:
                new_day_df = pd.DataFrame(app_rows)
                validate_new_bars_ohlc_and_hfq(bars_df, new_day_df)
            # Update live names, ST flag, market cap, EP & bar_index
            f_upd = fund_df.copy()
            for idx, fr in f_upd.iterrows():
                sym = str(fr["symbol"])
                q = snap.get(sym)
                if q is None or q["trade_date"] != consensus_dt:
                    continue
                f_upd.at[idx, "name"] = q["name"]
                f_upd.at[idx, "is_st"] = bool(q["is_st"])
                f_upd.at[idx, "last_close"] = q["close"]
                if q["volume"] > 0:
                    f_upd.at[idx, "bar_index"] = int(fr["bar_index"]) + 1
                if np.isfinite(q["mktcap_yi"]) and q["mktcap_yi"] > 0:
                    f_upd.at[idx, "cap_yi"] = round(q["mktcap_yi"], 3)
                if np.isfinite(q["pe_ttm"]):
                    f_upd.at[idx, "pit_ep"] = _pit_ep_from_pe_ttm(q["pe_ttm"])
            fund_df = f_upd
            if app_rows:
                bars_df = pd.concat([bars_df, new_day_df], ignore_index=True)
                bars_df = bars_df.drop_duplicates(["trade_date", "symbol"], keep="last").sort_values(["trade_date", "symbol"]).reset_index(drop=True)
        else:
            print(f"[update_m3] No new trading day beyond {last_bar_date} (consensus={consensus_dt}).", flush=True)

    # Trim rolling bars to last 140 trading days
    all_bar_dates = sorted(bars_df["trade_date"].unique())
    if len(all_bar_dates) > ROLLING_BAR_DAYS:
        keep_from = all_bar_dates[-ROLLING_BAR_DAYS]
        bars_df = bars_df.loc[bars_df["trade_date"] >= keep_from].reset_index(drop=True)
        all_bar_dates = sorted(bars_df["trade_date"].unique())
    bar_date_idx = {d.isoformat(): idx for idx, d in enumerate(all_bar_dates)}

    # 2. Incremental quarterly financials (fail-soft)
    fund_df, new_fin_dt = _fetch_incremental_financials(fund_df, str(state.get("last_fin_date", "2026-12-07")))
    state["last_fin_date"] = new_fin_dt

    # 3. Defensive ETF quotes & per-strategy forward advancement
    latest_date_str = max(all_bar_dates).isoformat()
    raw_etf = _fetch_etf_series(latest_date_str)
    etf_latest_prices = _fetch_etf_raw_latest(latest_date_str)

    m3_anchor_marks: dict[str, float] = {}
    for vid in SELECTED_STRATS:
        m3_anchor_marks.update(state["strategies"][vid].get("etf_last_mark", {}))
    m3_anchor_dt = str(state["strategies"]["M3_BOND50_GOLD25_NDX25"]["as_of_date"])
    etf_aligned_m3 = _align_etf_prices(raw_etf, m3_anchor_marks, m3_anchor_dt)

    s14_anchor_marks: dict[str, float] = {}
    s14_anchor_dt = last_fwd_date
    for vid in SMALL_STRATS:
        if vid in state["strategies"]:
            s14_anchor_marks.update(state["strategies"][vid].get("etf_last_mark", {}))
            s14_anchor_dt = min(s14_anchor_dt, str(state["strategies"][vid]["as_of_date"]))
    etf_aligned_s14 = _align_etf_prices(raw_etf, s14_anchor_marks, s14_anchor_dt)

    combined_breadth = list(hist["breadth_history"])
    for st_pts in state["strategies"]["M3_BOND70_GOLD30"].get("forward_breadth_points", []):
        if st_pts[0] > hist["frozen_backtest_end"] and not any(x[0] == st_pts[0] for x in combined_breadth):
            combined_breadth.append(st_pts)
    combined_breadth.sort(key=lambda x: x[0])

    # Per-strategy catch-up: step ONLY lagging strategies (never re-step existing M3 forward days!)
    active_tracked = [v for v in TRACKED_WITH_CASH if v in state["strategies"]]
    min_as_of = min(str(state["strategies"][v]["as_of_date"]) for v in active_tracked)
    pending_dates = sorted(d.isoformat() for d in all_bar_dates if d.isoformat() > min_as_of)

    if pending_dates:
        for d_str in pending_dates:
            lagging = [v for v in active_tracked if str(state["strategies"][v]["as_of_date"]) < d_str]
            if not lagging:
                continue
            d_obj = date.fromisoformat(d_str)
            sub_bars = bars_df.loc[bars_df["trade_date"] <= d_obj]
            b_before = [pt for pt in combined_breadth if pt[0] < d_str]
            lag_m3 = [v for v in lagging if STRATEGY_CONFIGS[v]["family"] == "M3"]
            lag_s14 = [v for v in lagging if STRATEGY_CONFIGS[v]["family"] == "S14_1B"]
            pct_b_log = 0.0
            ew_r_log = 0.0
            if lag_m3:
                pct_b_log, ew_r_log, _ = _step_forward_day(
                    d_str, sub_bars, fund_df, etf_aligned_m3, state, b_before, name_map, target_vids=lag_m3, bar_date_idx=bar_date_idx
                )
                b_pt = [d_str, round(pct_b_log, 4), round(ew_r_log * 100.0, 3)]
                if not any(x[0] == d_str for x in combined_breadth):
                    combined_breadth.append(b_pt)
                    state["strategies"]["M3_BOND70_GOLD30"].setdefault("forward_breadth_points", []).append(b_pt)
            if lag_s14:
                pct_b_s, ew_r_s, _ = _step_forward_day(
                    d_str, sub_bars, fund_df, etf_aligned_s14, state, b_before, name_map, target_vids=lag_s14, bar_date_idx=bar_date_idx
                )
                if not lag_m3:
                    pct_b_log, ew_r_log = pct_b_s, ew_r_s
            if args.catchup_local and lag_m3:
                traded_today = set(sub_bars.loc[(sub_bars["trade_date"] == d_obj) & (sub_bars["volume"] > 0), "symbol"].astype(str))
                fund_df.loc[fund_df["symbol"].isin(traded_today), "bar_index"] += 1
            print(f"[update_m3] Advanced {d_str} ({len(lagging)} strats): pct_above_ma20={pct_b_log*100:.2f}% ew_ret={ew_r_log*100:+.2f}%", flush=True)
        state["as_of_date"] = max(str(state["strategies"][v]["as_of_date"]) for v in active_tracked)

    # 4. Build merged snapshot JSON for frontend
    latest_b = combined_breadth[-1]
    latest_pct_b = float(latest_b[1]) if latest_b[1] is not None else 0.5
    latest_ew_r = float(latest_b[2]) if len(latest_b) > 2 else 0.0

    # Assemble live K-line windows (merge historical + live held + newly closed forward + tomorrow candidates)
    live_kline_reqs: list[tuple[str, str, str | None, str]] = []
    all_forward_closed: list[dict[str, Any]] = []
    strategies_view: dict[str, Any] = {}
    display_ids = [v for v in ALL_DISPLAY_STRATS if v in hist["strategies"] and v in state["strategies"]]
    for vid in display_ids:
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

        # Determine tomorrow actionable signal
        q_buy = f_s.get("queued_buy_next", [])
        q_sell = f_s.get("queued_sell_next", [])
        held = f_s.get("held_stocks", [])
        etf_held = f_s.get("etf_held", {})
        etf_mark = f_s.get("etf_last_mark", {})
        w_tgt = SLEEVE_WEIGHTS[vid]

        if q_buy:
            action_code = "ENTER_M3_PANIC"
            action_label = f"触发冰点买入（{len(q_buy)}只）"
            action_detail = f"全主板跌破20日线比例达 {(1-latest_pct_b)*100:.1f}%，次日开盘卖出防守底仓并等权买入以下 {len(q_buy)} 只质优股。"
        elif q_sell and len(q_sell) >= len(held) and len(held) > 0:
            action_code = "EXIT_TO_DEFENSIVE"
            action_label = "触发宽度修复 · 整篮子止盈切换"
            action_detail = "市场情绪已修复或达退出条件，次日开盘清仓个股并切回防守 ETF 底仓。"
        elif held:
            action_code = "HOLD_M3_BASKET"
            action_label = f"持有个股篮子（{len(held)}只）"
            gap_pp = max(0.0, (0.60 - latest_pct_b) * 100.0)
            action_detail = f"继续持有当前 {len(held)} 只个股，等待全市场宽度回到 60%（还差 {gap_pp:.1f}pp）整篮子收割。"
        else:
            action_code = "HOLD_DEFENSIVE"
            action_label = "空窗期 · 持有防守 ETF 底仓" if w_tgt else "空窗期 · 空仓持有现金"
            gap_pp = max(0.0, (latest_pct_b - 0.12) * 100.0)
            action_detail = f"暂未达到冰点（当前宽度 {latest_pct_b*100:.1f}%，距 12% 触发线还高 {gap_pp:.1f}pp），继续{'持有防守底仓' if w_tgt else '空仓待机'}。"

        # Live holdings with unrealized PnL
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
                    "entry_date": pos["entry_date"],
                    "entry_px": round(pos["entry_px"], 3),
                    "current_px": round(pos["mark_raw"], 3),
                    "shares": pos["shares_left"],
                    "hold_days": pos["hold_days"],
                    "unrealized_ret_pct": round(ret_pct, 2),
                    "pub_date": pos["pub_date"],
                    "entry_ep": pos["entry_ep"],
                    "entry_roe": pos["entry_roe"],
                    "entry_dist_ma20": pos["entry_dist_ma20"],
                    "kline_key": kk,
                    "queued_sell_reason": next((q["reason"] for q in q_sell if q["symbol"] == sym), None),
                }
            )
        for ft in f_s.get("forward_closed_trades", []):
            all_forward_closed.append(ft)
            kk = str(ft["kline_key"])
            existing_kl = hist_klines.get(kk)
            if existing_kl is None or _count_bars_after_date(existing_kl, str(ft["exit_date"])) < 15:
                live_kline_reqs.append((ft["symbol"], ft["entry_date"], ft["exit_date"], kk))
        for qb in q_buy:
            kk = f"{qb['symbol']}|{f_s['as_of_date']}|CAND"
            live_kline_reqs.append((qb["symbol"], f_s["as_of_date"], None, kk))

        # ETF holdings view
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
            "release_date": cfg["release_date"],
            "initial_capital": cfg["initial_capital"],
            "max_slots": cfg["max_slots"],
            "min_commission": cfg["min_commission"],
            "catastrophic_stop_pct": cfg["catastrophic_stop_pct"],
            "cash_baseline_id": cfg["cash_baseline_id"],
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

    # Build fresh K-line file & permanently archive closed forward-trade windows
    fresh_klines = _build_live_klines(bars_df, list(dict.fromkeys(live_kline_reqs)))
    hist_klines, archived_kline_updates = _archive_closed_trade_klines(
        hist_klines,
        fresh_klines,
        all_forward_closed,
        min_post_exit_bars=15,
    )
    closed_kline_keys = {str(ft["kline_key"]) for ft in all_forward_closed if ft.get("kline_key")}
    merged_klines = dict(hist_klines)
    for kk, bars in fresh_klines.items():
        if kk not in closed_kline_keys or kk not in merged_klines:
            merged_klines[kk] = bars

    # Cash-only reference curves for all 3 capital tiers
    cash_baselines: dict[str, list[list[Any]]] = {}
    for cid in ("M3_CASH_0", "S14_5K_CASH", "S14_10K_CASH"):
        if cid in hist["strategies"] and cid in state["strategies"]:
            cash_baselines[cid] = list(hist["strategies"][cid]["curve"]) + list(
                state["strategies"][cid].get("forward_nav_points", [])
            )
    merged_cash_curve = cash_baselines.get("M3_CASH_0", [])
    fwd_dates = [str(pt[0]) for pt in state["strategies"]["M3_CASH_0"].get("forward_nav_points", [])]
    merged_benchmarks = _extend_benchmarks(hist["benchmarks"], etf_aligned_m3, etf_aligned_s14, fwd_dates)
    stock_guardrails = _build_stock_guardrails(strategies_view, api_key=ths_key)

    snapshot = {
        "meta": {
            "schema_version": 2,
            "generated_at": datetime.now(BEIJING_TZ).isoformat(timespec="seconds"),
            "latest_trade_date": state["as_of_date"],
            "release_date": RELEASE_DATE,
            "frozen_backtest_end": hist["frozen_backtest_end"],
            "active_stock_count": len(active_syms),
            "last_fin_date": state["last_fin_date"],
            "data_sources": {
                "stocks": locals().get("stock_source_tag", "catchup_sina"),
                "etfs": HITHINK_SOURCE_NAME if ths_key else "tencent_fqkline",
                "calendar_source": HITHINK_SOURCE_NAME if trading_days else "weekday_heuristic",
            },
        },
        "breadth": {
            "latest_date": latest_b[0],
            "latest_pct_above_ma20": latest_pct_b,
            "latest_ew_ret_1d_pct": latest_ew_r,
            "buy_threshold": 0.12,
            "harvest_threshold": 0.60,
            "recent_5": combined_breadth[-5:],
            "history": combined_breadth,
        },
        "selected_strategies": display_ids,
        "strategy_groups": STRATEGY_GROUPS,
        "etf_latest_prices": etf_latest_prices,
        "cash_baselines": cash_baselines,
        "stock_guardrails": stock_guardrails,
        "strategies": strategies_view,
        "cash_baseline_curve": merged_cash_curve,
        "benchmarks": merged_benchmarks,
    }

    # Atomic fail-closed writes
    write_m3_snapshot_atomic(snapshot, SNAPSHOT_OUT)
    signal_digest = build_m3_signal_digest(snapshot, state)
    sig_tmp = SIGNAL_OUT.with_suffix(".json.tmp")
    sig_tmp.write_text(json.dumps(signal_digest, ensure_ascii=False, indent=2), encoding="utf-8")
    sig_tmp.replace(SIGNAL_OUT)
    kl_tmp = KLINES_OUT.with_suffix(".json.tmp")
    kl_tmp.write_text(json.dumps(merged_klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    kl_tmp.replace(KLINES_OUT)
    if archived_kline_updates > 0:
        hkl_tmp = hist_kl_path.with_suffix(".json.tmp")
        hkl_tmp.write_text(json.dumps(hist_klines, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        hkl_tmp.replace(hist_kl_path)
        print(f"[update_m3] Archived {archived_kline_updates} closed-trade K-line windows into {hist_kl_path.name}", flush=True)

    bars_tmp = bars_path.with_suffix(".parquet.tmp")
    bars_df.to_parquet(bars_tmp, index=False, compression="zstd")
    bars_tmp.replace(bars_path)
    fund_tmp = fund_path.with_suffix(".parquet.tmp")
    fund_df.to_parquet(fund_tmp, index=False, compression="zstd")
    fund_tmp.replace(fund_path)
    state_tmp = state_path.with_suffix(".json.tmp")
    state_tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    state_tmp.replace(state_path)

    print(
        f"[update_m3] Done in {time.monotonic()-t0:.1f}s | latest={state['as_of_date']} | "
        f"breadth={latest_pct_b*100:.1f}% | snap={SNAPSHOT_OUT.stat().st_size/1e3:.0f}KB | "
        f"sig={SIGNAL_OUT.stat().st_size:.0f}B ({signal_digest['urgency']}) | "
        f"klines={KLINES_OUT.stat().st_size/1e6:.2f}MB ({len(merged_klines)} charts)",
        flush=True,
    )


if __name__ == "__main__":
    main()
