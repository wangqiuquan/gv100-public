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
import json
import math
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from math import floor
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

APP_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = APP_ROOT / "data" / "m3"
PUBLIC_DATA_DIR = APP_ROOT / "public" / "data"
SNAPSHOT_OUT = PUBLIC_DATA_DIR / "m3-snapshot.json"
SIGNAL_OUT = PUBLIC_DATA_DIR / "m3-signal.json"
KLINES_OUT = PUBLIC_DATA_DIR / "m3-klines.json"
DASHBOARD_M3_URL = "https://wangqiuquan.github.io/gv100-public/#m3"
BEIJING_TZ = timezone(timedelta(hours=8))

REASON_ZH: dict[str, str] = {
    "BREADTH_NORM": "宽度修复止盈",
    "THESIS_INVALID": "基本面证伪",
    "CATASTROPHIC_STOP": "-25%极端熔断",
    "MAX_HOLD": "35日到期退出",
    "DELIST": "退市清算",
}

RELEASE_DATE = "2026-12-20"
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
    "USHJ518880": "黄金ETF",
    "USHJ513100": "纳指ETF",
}

SELECTED_STRATS: tuple[str, ...] = (
    "M3_BOND_100",
    "M3_BOND70_GOLD30",
    "M3_BOND50_GOLD25_NDX25",
)
TRACKED_WITH_CASH: tuple[str, ...] = (*SELECTED_STRATS, "M3_CASH_0")

SLEEVE_WEIGHTS: dict[str, dict[str, float]] = {
    "M3_BOND_100": {"USHJ511010": 1.00},
    "M3_BOND70_GOLD30": {"USHJ511010": 0.70, "USHJ518880": 0.30},
    "M3_BOND50_GOLD25_NDX25": {"USHJ511010": 0.50, "USHJ518880": 0.25, "USHJ513100": 0.25},
    "M3_CASH_0": {},
}

STRATEGY_TITLES: dict[str, str] = {
    "M3_BOND_100": "M3 冰点狙击 × 国债 100%",
    "M3_BOND70_GOLD30": "M3 冰点狙击 × 70债30金",
    "M3_BOND50_GOLD25_NDX25": "M3 冰点狙击 × 50债25金25纳",
    "M3_CASH_0": "M3 原版（0% 现金对照）",
}

STRATEGY_BADGES: dict[str, str] = {
    "M3_BOND_100": "纯境内 · 零溢价最稳",
    "M3_BOND70_GOLD30": "纯境内 · 债金均衡推荐",
    "M3_BOND50_GOLD25_NDX25": "全能最高 · 含25%纳指",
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


def a_share_fee(notional: float, day: date, is_sell: bool) -> float:
    if notional <= 0.0:
        return 0.0
    transfer = 0.00002 if day < date(2022, 4, 29) else 0.00001
    stamp_tax = 0.001 if day < date(2023, 8, 28) else 0.0005
    return max(5.0, 0.00025 * notional) + notional * (transfer + (stamp_tax if is_sell else 0.0))


def etf_fee(notional: float) -> float:
    return max(5.0, 0.0001 * notional) if notional > 0.0 else 0.0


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
    except Exception:
        return 1.0
    if m == 3:
        return 4.0
    if m == 6:
        return 2.0
    if m == 9:
        return 4.0 / 3.0
    return 1.0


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
    if utad_recent and last_close >= tr_mid:
        return True
    return False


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
                except Exception:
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
        except Exception:
            if attempt == 2:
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
            except Exception:
                if attempt == 2:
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


def _fetch_incremental_financials(fund_df: pd.DataFrame, last_fin_date: str) -> tuple[pd.DataFrame, str]:
    """Fail-soft incremental quarterly financial refresh from Eastmoney RPT_LICO_FN_CPD."""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    sym_set = set(fund_df["symbol"].astype(str))
    updates: dict[str, dict[str, Any]] = {}
    max_dt = last_fin_date
    try:
        with httpx.Client(timeout=12.0, headers=headers) as client:
            for page in range(1, 6):
                r = client.get(EM_FIN_URL.format(page=page))
                r.raise_for_status()
                data = ((r.json().get("result") or {}).get("data")) or []
                if not data:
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
                    if nd > max_dt:
                        max_dt = nd
                    if sym not in updates or nd >= updates[sym]["pub_date"]:
                        updates[sym] = {
                            "pub_date": nd,
                            "ann_np_yi": (float(np_raw) * af / 1e8) if np_raw is not None else np.nan,
                            "ann_rev_yi": (float(rev_raw) * af / 1e8) if rev_raw is not None else np.nan,
                            "ocf_per_share": float(ocf_raw) if ocf_raw is not None else np.nan,
                            "roe_avg": float(roe_raw) if roe_raw is not None else np.nan,
                        }
                if stop_early:
                    break
                time.sleep(0.15)
    except Exception as exc:
        print(f"[update_m3] WARN: incremental financials skipped ({exc})", flush=True)
        return fund_df, last_fin_date

    if not updates:
        return fund_df, max_dt

    out = fund_df.copy()
    for idx, row in out.iterrows():
        u = updates.get(str(row["symbol"]))
        if u is None:
            continue
        out.at[idx, "pub_date"] = u["pub_date"]
        for col in ("ann_np_yi", "ann_rev_yi", "ocf_per_share", "roe_avg"):
            if np.isfinite(u[col]):
                out.at[idx, col] = round(u[col], 4)
    print(f"[update_m3] Updated {len(updates)} mainboard financial records through {max_dt}", flush=True)
    return out, max_dt


def _fetch_etf_series(end_str: str) -> dict[str, dict[str, dict[str, float]]]:
    """Fetch backward-adjusted OHLC for 511010/518880/513100 via Tencent (fallback Eastmoney)."""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
    out: dict[str, dict[str, dict[str, float]]] = {}
    with httpx.Client(timeout=15.0, headers=headers) as client:
        for sym in ETF_META:
            tc_sym = _etf_tc_sym(sym)
            series: dict[str, dict[str, float]] = {}
            try:
                r = client.get(TENCENT_KLINE_URL.format(tc_sym=tc_sym, beg="2026-10-01", end=end_str, cnt=120, adj="hfq"))
                r.raise_for_status()
                node = (r.json().get("data") or {}).get(tc_sym) or {}
                rows = node.get("hfqday") or node.get("day") or []
                for row in rows:
                    if len(row) >= 5:
                        series[row[0]] = {"open": float(row[1]), "close": float(row[2])}
            except Exception:
                pass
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
                except Exception:
                    pass
            if not series:
                try:
                    r = client.get(EM_KLINE_URL.format(secid=_etf_secid(sym), beg="20261001", end_date=end_str.replace("-", "")))
                    r.raise_for_status()
                    klines = ((r.json().get("data") or {}).get("klines")) or []
                    for line in klines:
                        parts = line.split(",")
                        if len(parts) >= 3:
                            series[parts[0]] = {"open": float(parts[1]), "close": float(parts[2])}
                except Exception:
                    pass
            if not series:
                raise RuntimeError(f"Failed to fetch ETF series for {sym}")
            out[sym] = series
            time.sleep(0.15)
    return out


def _align_etf_prices(raw_etf: dict[str, dict[str, dict[str, float]]], anchor_marks: dict[str, float], prev_date: str) -> dict[str, dict[str, dict[str, float]]]:
    """Scale fresh ETF HFQ bars to match exact frozen backtest price level on prev_date."""
    aligned: dict[str, dict[str, dict[str, float]]] = {}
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
) -> tuple[float, float, dict[str, list[dict[str, Any]]]]:
    """Advance all 4 M3 strategy states by exactly ONE trading day (strictly causal)."""
    day_obj = date.fromisoformat(day_str)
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

    # Build candidate ranking only if panic_gate fires (saves massive compute on normal days!)
    ranked_candidates: list[dict[str, Any]] = []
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
            ranked_candidates = cdf.to_dict("records")

    actions_today: dict[str, list[dict[str, Any]]] = {}

    for vid in TRACKED_WITH_CASH:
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
                op_px = float(last_bar.at[sym, "open"])
                px = op_px * (1.0 - SLIP)
                fac = float(last_bar.at[sym, "adjust_factor"])
                ratio = fac / pos["entry_fac"] if pos["entry_fac"] > 0 else 1.0
                notional = pos["shares_left"] * px
                fee = a_share_fee(notional, day_obj, is_sell=True)
                proceeds = notional * ratio - fee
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
        etf_tgt = st.get("queued_etf_target_next")
        if etf_tgt is not None:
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
                fee = etf_fee(notional)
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
                    while buy_q > 0 and (buy_q * px_b + etf_fee(buy_q * px_b)) > cash:
                        buy_q -= 100
                    if buy_q <= 0:
                        continue
                    notional = buy_q * px_b
                    fee = etf_fee(notional)
                    cash -= notional + fee
                    etf_held[s] = cur_q + buy_q
                    etf_cost[s] = etf_cost.get(s, 0.0) + notional + fee
                    etf_mark[s] = etf_aligned[s][day_str]["open"]
            st["queued_etf_target_next"] = None

        # 1c. Execute queued stock buys at day_str open
        held_syms = {p_["symbol"] for p_ in held}
        for qb in st.get("queued_buy_next", []):
            sym = qb["symbol"]
            if sym in held_syms or len(held) >= MAX_SLOTS:
                continue
            if sym not in last_bar.index or float(last_bar.at[sym, "volume"]) <= 0:
                continue
            px = float(last_bar.at[sym, "open"]) * (1.0 + SLIP)
            if px <= 0:
                continue
            want = 100 * floor(float(qb["budget"]) / (100.0 * px))
            q = want
            while q > 0 and (q * px + a_share_fee(q * px, day_obj, is_sell=False)) > cash:
                q -= 100
            if q <= 0:
                continue
            notional = q * px
            fee = a_share_fee(notional, day_obj, is_sell=False)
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
        st["forward_nav_points"].append([day_str, round(nav / 1_000_000.0, 5)])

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
            elif pos["mark_hfq"] <= pos["entry_hfq"] * (1.0 - CATASTROPHIC_STOP_PCT):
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
        avail_slots = max(0, MAX_SLOTS - len(held))
        if avail_slots > 0 and not breadth_norm and panic_gate and ranked_candidates:
            picks = []
            for cand in ranked_candidates:
                if len(picks) >= avail_slots:
                    break
                sym = cand["symbol"]
                if sym in held_syms:
                    continue
                le = last_exits.get(sym)
                if le and (day_obj - date.fromisoformat(le)).days < COOLDOWN_DAYS * 1.4:
                    continue
                picks.append(
                    {
                        "symbol": sym,
                        "name": cand["name"],
                        "signal_date": day_str,
                        "budget": round(nav / MAX_SLOTS, 2),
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
                if etf_held:
                    st["queued_etf_target_next"] = {}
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
                    int(round(float(r["volume"]))) if np.isfinite(r["volume"]) else 0,
                    round(float(r["ma20_hfq"]) / entry_fac, 3) if np.isfinite(r["ma20_hfq"]) else None,
                ]
            )
        out[key] = rows
    return out


def _extend_benchmarks(
    hist_benchmarks: dict[str, Any],
    etf_aligned: dict[str, dict[str, dict[str, float]]],
    target_dates: list[str],
) -> dict[str, Any]:
    """Extend frozen benchmark curves forward through target_dates using aligned ETF closes."""
    bench_weights = {
        "BENCH_BOND_100": SLEEVE_WEIGHTS["M3_BOND_100"],
        "BENCH_BOND70_GOLD30": SLEEVE_WEIGHTS["M3_BOND70_GOLD30"],
        "BENCH_BOND50_GOLD25_NDX25": SLEEVE_WEIGHTS["M3_BOND50_GOLD25_NDX25"],
    }
    out: dict[str, Any] = {}
    for bid, bobj in hist_benchmarks.items():
        curve = [list(pt) for pt in bobj.get("curve", [])]
        w_map = bench_weights.get(bid, {})
        if curve and w_map:
            prev_d = str(curve[-1][0])
            nav = float(curve[-1][1])
            for d_str in target_dates:
                if d_str <= prev_d:
                    continue
                port_ret = 0.0
                for sym, w in w_map.items():
                    s_map = etf_aligned.get(sym, {})
                    p_prev = s_map.get(prev_d, {}).get("close")
                    p_cur = s_map.get(d_str, {}).get("close")
                    if p_prev and p_cur and p_prev > 0:
                        port_ret += w * (p_cur / p_prev - 1.0)
                nav *= 1.0 + port_ret
                curve.append([d_str, round(nav, 5)])
                prev_d = d_str
        out[bid] = {**bobj, "curve": curve}
    return out


def build_m3_signal_digest(
    snapshot: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact (~1.5-2.5 KB) signal feed for ClawBot & push notifiers."""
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
        etf_rebal = queued_etf_tgt is not None and not queued_buys and len(held_raw) == 0
        if etf_rebal:
            rebalance_ids.append(sid)
        strategies_compact.append(
            {
                "id": sid,
                "title": sv["title"],
                "latest_nav": round(float(sv["latest_nav"]), 5),
                "action_code": str(sv["action"]["code"]),
                "defensive_weights": {
                    ETF_META.get(k, k) + f"({k[-6:]})": round(float(v) * 100.0, 1)
                    for k, v in sv.get("target_weights", {}).items()
                },
                "queued_etf_rebalance": etf_rebal,
                "queued_etf_target": queued_etf_tgt if isinstance(queued_etf_tgt, dict) else None,
            }
        )

    has_trade_action = bool(queued_buys or queued_sells or rebalance_ids)
    if has_trade_action:
        urgency = "ACTION_REQUIRED"
    elif held_stocks:
        urgency = "HOLD_BASKET"
    else:
        urgency = "HOLD_IDLE"

    buy_codes = ",".join(sorted(x["code"] for x in queued_buys))
    sell_codes = ",".join(sorted(x["code"] for x in queued_sells))
    rebal_str = ",".join(sorted(rebalance_ids))
    signal_id = f"{latest_date}|{action_code}|B:{buy_codes}|S:{sell_codes}|R:{rebal_str}"

    if queued_buys:
        summary_title = f"【M3买入提醒】{latest_date} 触发冰点买入 {len(queued_buys)} 只"
    elif queued_sells:
        summary_title = f"【M3卖出提醒】{latest_date} 次日开盘卖出 {len(queued_sells)} 只"
    elif rebalance_ids:
        summary_title = f"【M3底仓调仓】{latest_date} 防守ETF触发再平衡"
    elif held_stocks:
        summary_title = f"【M3持有中】{latest_date} 宽度 {pct_b_100:.1f}% · 持有 {len(held_stocks)} 只"
    else:
        summary_title = f"【M3空窗期】{latest_date} 宽度 {pct_b_100:.1f}% · 持有防守ETF"

    lines = [
        f"**{summary_title}**",
        f"- 交易日：`{latest_date}`｜站上MA20宽度：**{pct_b_100:.2f}%**（冰点线 `{buy_th:.0f}%` / 收割线 `{harvest_th:.0f}%`）｜当日等权：`{ew_ret_1d:+.2f}%`",
        f"- 动作说明：{action['detail']}",
    ]

    if queued_buys:
        lines.append("")
        lines.append("**次一交易日（T+1）开盘执行：** 先卖出防守ETF，再按总资金÷10等权（100股整手）买入：")
        for b in queued_buys:
            lines.append(
                f"- 买入 `{b['code']}` {b['name']}（参考收 ¥{b['close']:.2f}｜超跌 {b['dist_ma20_pct']:+.1f}%｜EP {b['ep']*100:.1f}%｜ROE {b['roe']:.1f}%）"
            )
    if queued_sells:
        lines.append("")
        lines.append("**次一交易日（T+1）开盘卖出：**")
        for s in queued_sells:
            lines.append(f"- 卖出 `{s['code']}` {s['name']}（{s['reason_zh']}）")
        if len(queued_sells) >= len(held_stocks) and held_stocks:
            lines.append("- 个股清仓后，按所选方案比例切回防守 ETF 底仓。")
    if rebalance_ids:
        lines.append("")
        lines.append(f"**防守ETF漂移再平衡：** {', '.join(rebalance_ids)} 权重偏离 ≥5%，次日开盘再平衡至目标比例。")
    if held_stocks and not queued_sells:
        lines.append("")
        lines.append(f"**当前持仓（{len(held_stocks)}只）：**")
        for h in held_stocks[:10]:
            lines.append(f"- `{h['code']}` {h['name']}｜浮盈 `{h['unrealized_ret_pct']:+.2f}%`｜持仓 `{h['hold_days']}` 天")

    lines.append("")
    lines.append("**三套策略最新净值与底仓配置：**")
    for sc in strategies_compact:
        w_str = " / ".join(f"{k} {v:g}%" for k, v in sc["defensive_weights"].items())
        lines.append(f"- {sc['title']}：净值 `{sc['latest_nav']:.4f}`（{w_str}）")

    lines.append("")
    lines.append(f"查看K线与买卖点：{DASHBOARD_M3_URL}")
    lines.append("（仅作信号参考，未启用自动实盘交易）")

    return {
        "schema_version": 1,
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
        "rebalance_strategy_ids": rebalance_ids,
        "strategies": strategies_compact,
        "summary_title": summary_title,
        "summary_markdown": "\n".join(lines),
    }


def validate_m3_snapshot(snapshot: dict[str, Any]) -> None:
    if snapshot["meta"]["release_date"] != RELEASE_DATE:
        raise ValueError("Invalid release_date")
    if len(snapshot["strategies"]) != 3:
        raise ValueError(f"Expected 3 M3 strategies, got {len(snapshot['strategies'])}")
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

    # 1. Fetch new stock bars (multi-day catchup OR daily Tencent batch quote)
    new_dates: list[str] = []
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
            bars_df = pd.concat([bars_df, new_df], ignore_index=True)
            bars_df = bars_df.drop_duplicates(["trade_date", "symbol"], keep="last").sort_values(["trade_date", "symbol"]).reset_index(drop=True)
            new_dates = sorted(d.isoformat() for d in new_df["trade_date"].unique() if d.isoformat() > last_fwd_date)
    else:
        print(f"[update_m3] Fetching Tencent batch quote for {len(active_syms)} stocks...", flush=True)
        snap, consensus_dt = _fetch_tencent_batch_snapshot(active_syms)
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
                if np.isfinite(q["pe_ttm"]) and q["pe_ttm"] > 0:
                    f_upd.at[idx, "pit_ep"] = round(1.0 / q["pe_ttm"], 6)
            fund_df = f_upd
            if app_rows:
                bars_df = pd.concat([bars_df, pd.DataFrame(app_rows)], ignore_index=True)
                bars_df = bars_df.drop_duplicates(["trade_date", "symbol"], keep="last").sort_values(["trade_date", "symbol"]).reset_index(drop=True)
                new_dates = [consensus_dt]
        else:
            print(f"[update_m3] No new trading day beyond {last_bar_date} (consensus={consensus_dt}).", flush=True)

    # Trim rolling bars to last 140 trading days
    all_bar_dates = sorted(bars_df["trade_date"].unique())
    if len(all_bar_dates) > ROLLING_BAR_DAYS:
        keep_from = all_bar_dates[-ROLLING_BAR_DAYS]
        bars_df = bars_df.loc[bars_df["trade_date"] >= keep_from].reset_index(drop=True)

    # Always catch up any bar dates strictly newer than last_fwd_date (idempotent!)
    new_dates = sorted(d.isoformat() for d in all_bar_dates if d.isoformat() > last_fwd_date)

    # 2. Incremental quarterly financials (fail-soft)
    fund_df, new_fin_dt = _fetch_incremental_financials(fund_df, str(state.get("last_fin_date", "2026-12-07")))
    state["last_fin_date"] = new_fin_dt

    # 3. Defensive ETF quotes & forward advancement
    latest_date_str = max(all_bar_dates).isoformat()
    raw_etf = _fetch_etf_series(latest_date_str)
    anchor_marks = {}
    for vid in SELECTED_STRATS:
        anchor_marks.update(state["strategies"][vid].get("etf_last_mark", {}))
    # Fill any missing anchors from raw series
    etf_aligned = _align_etf_prices(raw_etf, anchor_marks, last_fwd_date)

    combined_breadth = list(hist["breadth_history"])
    for st_pts in state["strategies"]["M3_BOND70_GOLD30"].get("forward_breadth_points", []):
        if st_pts[0] > hist["frozen_backtest_end"]:
            combined_breadth.append(st_pts)

    if new_dates:
        for d_str in new_dates:
            d_obj = date.fromisoformat(d_str)
            sub_bars = bars_df.loc[bars_df["trade_date"] <= d_obj]
            pct_b, ew_r, _ = _step_forward_day(d_str, sub_bars, fund_df, etf_aligned, state, combined_breadth, name_map)
            b_pt = [d_str, round(pct_b, 4), round(ew_r * 100.0, 3)]
            combined_breadth.append(b_pt)
            state["strategies"]["M3_BOND70_GOLD30"].setdefault("forward_breadth_points", []).append(b_pt)
            if args.catchup_local:
                # Increment bar_index by 1 per trading day during catch-up
                traded_today = set(sub_bars.loc[(sub_bars["trade_date"] == d_obj) & (sub_bars["volume"] > 0), "symbol"].astype(str))
                fund_df.loc[fund_df["symbol"].isin(traded_today), "bar_index"] += 1
            print(f"[update_m3] Advanced {d_str}: pct_above_ma20={pct_b*100:.2f}% ew_ret={ew_r*100:+.2f}%", flush=True)
        state["as_of_date"] = new_dates[-1]

    # 4. Build merged snapshot JSON for frontend
    latest_b = combined_breadth[-1]
    latest_pct_b = float(latest_b[1]) if latest_b[1] is not None else 0.5
    latest_ew_r = float(latest_b[2]) if len(latest_b) > 2 else 0.0

    # Assemble live K-line windows (merge historical + live held + newly closed forward + tomorrow candidates)
    live_kline_reqs: list[tuple[str, str, str | None, str]] = []
    strategies_view: dict[str, Any] = {}
    for vid in SELECTED_STRATS:
        h_s = hist["strategies"][vid]
        f_s = state["strategies"][vid]
        merged_curve = list(h_s["curve"]) + list(f_s.get("forward_nav_points", []))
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
            action_label = f"持有 M3 个股篮子（{len(held)}只）"
            gap_pp = max(0.0, (0.60 - latest_pct_b) * 100.0)
            action_detail = f"继续持有当前 {len(held)} 只个股，等待全市场宽度回到 60%（还差 {gap_pp:.1f}pp）整篮子收割。"
        else:
            action_code = "HOLD_DEFENSIVE"
            action_label = "空窗期 · 持有防守 ETF 底仓"
            gap_pp = max(0.0, (latest_pct_b - 0.12) * 100.0)
            action_detail = f"暂未达到冰点（当前宽度 {latest_pct_b*100:.1f}%，距 12% 触发线还高 {gap_pp:.1f}pp），继续持有防守底仓。"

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
            live_kline_reqs.append((ft["symbol"], ft["entry_date"], ft["exit_date"], ft["kline_key"]))
        for qb in q_buy:
            kk = f"{qb['symbol']}|{state['as_of_date']}|CAND"
            live_kline_reqs.append((qb["symbol"], state["as_of_date"], None, kk))

        # ETF holdings view
        etf_view = []
        nav_cur = merged_curve[-1][1] * 1_000_000.0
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
            "title": STRATEGY_TITLES[vid],
            "badge": STRATEGY_BADGES[vid],
            "description": h_s["description"],
            "benchmark_id": h_s["benchmark_id"],
            "target_weights": w_tgt,
            "release_date": RELEASE_DATE,
            "latest_nav": merged_curve[-1][1],
            "metrics": h_s["metrics"],
            "yearly_ret_pct": h_s["yearly_ret_pct"],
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

    # Build fresh K-line file (merge historical + live)
    fresh_klines = _build_live_klines(bars_df, list(dict.fromkeys(live_kline_reqs)))
    merged_klines = {**hist_klines, **fresh_klines}

    # Cash-only reference curve for comparison
    cash_hist = hist["strategies"]["M3_CASH_0"]
    cash_fwd = state["strategies"]["M3_CASH_0"].get("forward_nav_points", [])
    merged_cash_curve = list(cash_hist["curve"]) + list(cash_fwd)
    fwd_dates = [str(pt[0]) for pt in cash_fwd]
    merged_benchmarks = _extend_benchmarks(hist["benchmarks"], etf_aligned, fwd_dates)

    snapshot = {
        "meta": {
            "schema_version": 1,
            "generated_at": datetime.now(BEIJING_TZ).isoformat(timespec="seconds"),
            "latest_trade_date": state["as_of_date"],
            "release_date": RELEASE_DATE,
            "frozen_backtest_end": hist["frozen_backtest_end"],
            "active_stock_count": len(active_syms),
            "last_fin_date": state["last_fin_date"],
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
        "selected_strategies": list(SELECTED_STRATS),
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

    bars_df.to_parquet(bars_path, index=False, compression="zstd")
    fund_df.to_parquet(fund_path, index=False, compression="zstd")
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
