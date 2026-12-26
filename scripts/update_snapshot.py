"""Standalone public-data snapshot generator for GV100 + 7 Focus strategies.

Zero imports from the main ETF backend; uses only public endpoints:
- CNIndex official API (480080/480081/980080/980081)
- EastMoney public push2his API (159259/159263 + 19 Focus CN ETFs)
- EastMoney public fund pingzhongdata JS (513100 NAV for V3_3 causal T-2 de-prem)
- Yahoo Finance public chart API (8 US ETFs for B2_5 / B2_4 / PAA)

Fail-closed: never overwrites an existing valid snapshot on fetch or quality failure.
"""

from __future__ import annotations

import calendar
import json
import math
import re
import sys
import time
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import numpy as np
import pandas as pd
from hithink_client import (
    SOURCE_NAME as HITHINK_SOURCE_NAME,
)
from hithink_client import (
    fetch_fund_historical_batch as hithink_fetch_etf_batch,
)
from hithink_client import (
    fetch_fund_nav_snapshot as hithink_fetch_nav_snapshot,
)
from hithink_client import (
    fetch_fund_snapshot as hithink_fetch_etf_snapshot,
)
from hithink_client import (
    fetch_fund_unit_nav as hithink_fetch_unit_nav,
)
from hithink_client import (
    fetch_qdii_quota_summary as hithink_fetch_qdii_quota_summary,
)
from hithink_client import (
    fetch_trading_days as hithink_fetch_trading_days,
)
from hithink_client import (
    get_api_key as hithink_get_api_key,
)
from hithink_client import (
    stitch_recent_series,
)

QDII_MONITOR_ETFS: list[tuple[str, str, str]] = [
    ("USHJ513100", "513100", "纳指ETF国泰"),
    ("USZJ159941", "159941", "纳指ETF广发"),
    ("USHJ513500", "513500", "标普500ETF"),
    ("USHJ513030", "513030", "德国ETF"),
    ("USHJ513520", "513520", "日经ETF"),
]

APP_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
BEIJING_TZ = timezone(timedelta(hours=8))

CNINDEX_URL = (
    "https://hq.cnindex.com.cn/market/market/getIndexDailyDataWithDataFormat"
    "?indexCode={code}&startDate=2012-12-31&endDate={end_date}&frequency=day"
)
EM_KLINE_URL = (
    "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    "?secid={secid}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57"
    "&klt=101&fqt={fqt}&beg={beg}&end={end_date}"
)
EM_NAV_JS_URL = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
TENCENT_KLINE_URL = (
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    "?param={tc_sym},day,{beg},{end},640,{adj}"
)
YAHOO_CHART_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    "?range=10y&interval=1d&events=div%2Csplits"
)
_NET_WORTH_RE = re.compile(r"Data_netWorthTrend\s*=\s*(\[.*?\]);")

ETF_NAMES: dict[str, str] = {
    "USZJ159259": "成长ETF易方达",
    "USZJ159263": "价值ETF易方达",
    "USHJ510050": "上证50ETF",
    "USHJ510300": "沪深300ETF",
    "USHJ511010": "国债ETF",
    "USHJ511220": "城投债ETF",
    "USHJ512400": "有色金属ETF",
    "USHJ512480": "半导体ETF",
    "USHJ512660": "军工ETF",
    "USHJ512690": "酒ETF",
    "USHJ512800": "银行ETF",
    "USHJ513100": "纳指ETF国泰",
    "USHJ515030": "新能源车ETF",
    "USHJ515170": "食品饮料ETF",
    "USHJ515220": "煤炭ETF",
    "USHJ515880": "通信ETF",
    "USHJ518880": "黄金ETF",
    "USHJ588000": "科创50ETF",
    "USZJ159915": "创业板ETF",
    "USZJ159928": "消费ETF",
    "USZJ159949": "创业板50ETF",
    "USZJ159985": "豆粕ETF",
    "BIL": "美短债BIL",
    "DBC": "商品DBC",
    "QQQ": "纳指QQQ",
    "SOXL": "3x半导体SOXL",
    "SOXX": "半导体SOXX",
    "SPY": "标普SPY",
    "TLT": "美长债TLT",
    "TQQQ": "3x纳指TQQQ",
}

FOCUS_CN_SECIDS: dict[str, str] = {
    "USZJ159259": "0.159259",
    "USZJ159263": "0.159263",
    "USHJ510050": "1.510050",
    "USHJ510300": "1.510300",
    "USHJ511010": "1.511010",
    "USHJ512400": "1.512400",
    "USHJ512480": "1.512480",
    "USHJ512660": "1.512660",
    "USHJ512690": "1.512690",
    "USHJ512800": "1.512800",
    "USHJ513100": "1.513100",
    "USHJ515030": "1.515030",
    "USHJ515170": "1.515170",
    "USHJ515220": "1.515220",
    "USHJ515880": "1.515880",
    "USHJ518880": "1.518880",
    "USHJ588000": "1.588000",
    "USZJ159915": "0.159915",
    "USZJ159928": "0.159928",
    "USZJ159949": "0.159949",
    "USZJ159985": "0.159985",
}

SPOT_ONLY_CN_SECIDS: dict[str, str] = {
    "USHJ511220": "1.511220",
}

US_SYMBOLS = ("BIL", "DBC", "QQQ", "SOXL", "SOXX", "SPY", "TLT", "TQQQ")


@dataclass(frozen=True)
class SeriesStats:
    annualized_slope: float
    r_squared: float
    score: float


def validate_ohlc(df: pd.DataFrame, symbol: str, *, max_daily_jump: float = 0.35) -> None:
    if df.empty:
        raise ValueError(f"{symbol}: empty price series")
    if not df["trade_date"].is_monotonic_increasing:
        raise ValueError(f"{symbol}: dates not strictly ascending")
    if df["trade_date"].duplicated().any():
        raise ValueError(f"{symbol}: duplicate dates")
    vals = df[["open", "close"]].to_numpy(dtype=float)
    if not np.all(np.isfinite(vals)) or np.any(vals <= 0.0):
        raise ValueError(f"{symbol}: non-finite or non-positive OHLC")
    if symbol not in {"TQQQ", "SOXL"} and len(df) > 2:
        rets = df["close"].pct_change().dropna().abs()
        # Allow legitimate early listing / extreme macro moves up to 35%
        if float(rets.max()) > max_daily_jump:
            worst_idx = int(rets.idxmax())
            raise ValueError(
                f"{symbol}: abnormal daily jump {float(rets.max()):.2%} on {df.loc[worst_idx, 'trade_date']}"
            )


def _to_us_eastern(now_utc: datetime) -> datetime:
    """Convert a datetime to America/New_York with pure-stdlib DST fallback if tzdata is missing."""
    aware = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
    try:
        return aware.astimezone(ZoneInfo("America/New_York"))
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        # US DST rule (since 2007): 2nd Sunday of March 07:00 UTC -> 1st Sunday of November 06:00 UTC
        y = aware.year
        mar1 = date(y, 3, 1)
        dst_start = datetime(y, 3, 1 + (6 - mar1.weekday()) % 7 + 7, 7, 0, tzinfo=UTC)
        nov1 = date(y, 11, 1)
        dst_end = datetime(y, 11, 1 + (6 - nov1.weekday()) % 7, 6, 0, tzinfo=UTC)
        offset_hours = -4 if dst_start <= aware < dst_end else -5
        return aware.astimezone(timezone(timedelta(hours=offset_hours)))


def _filter_closed_bars(
    df: pd.DataFrame,
    market: str,
    now_utc: datetime | None = None,
) -> pd.DataFrame:
    """Drop partial/intraday bars that have not officially closed for the target market."""
    if df.empty or "trade_date" not in df.columns:
        return df
    ref_utc = datetime.now(UTC) if now_utc is None else (
        now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
    )
    mkt = market.upper()
    if mkt in {"CN", "CNINDEX"}:
        now_bj = ref_utc.astimezone(BEIJING_TZ)
        today_bj = now_bj.strftime("%Y-%m-%d")
        if (now_bj.hour, now_bj.minute) < (15, 5):
            return df[df["trade_date"] < today_bj].reset_index(drop=True)
        return df[df["trade_date"] <= today_bj].reset_index(drop=True)
    if mkt == "US":
        now_et = _to_us_eastern(ref_utc)
        today_et = now_et.strftime("%Y-%m-%d")
        if now_et.weekday() < 5 and (now_et.hour, now_et.minute) < (16, 15):
            return df[df["trade_date"] < today_et].reset_index(drop=True)
        return df[df["trade_date"] <= today_et].reset_index(drop=True)
    raise ValueError(f"Unsupported market for closed-bar filtering: {market}")


def _http_get_with_retry(client: httpx.Client, url: str, retries: int = 4) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = client.get(url)
            resp.raise_for_status()
            time.sleep(0.25)
            return resp
        except Exception as exc:
            last_exc = exc
            if attempt == retries - 1:
                raise
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"GET failed: {url} ({last_exc})")


def fetch_cnindex(client: httpx.Client, code: str, end_date: str) -> pd.DataFrame:
    resp = _http_get_with_retry(client, CNINDEX_URL.format(code=code, end_date=end_date))
    payload = resp.json()
    if payload.get("code") != 200 or not (payload.get("data") or {}).get("data"):
        raise RuntimeError(f"CNIndex API failed for {code}")
    data_obj = payload["data"]
    items = list(data_obj["item"])
    idx = {name: i for i, name in enumerate(items)}
    rows = []
    for row in data_obj["data"]:
        dt = str(row[idx["timestamp"]])[:10]
        c = float(row[idx["close"]])
        o = float(row[idx["open"]]) if row[idx["open"]] is not None else c
        h = float(row[idx["high"]]) if row[idx["high"]] is not None else max(o, c)
        lo = float(row[idx["low"]]) if row[idx["low"]] is not None else min(o, c)
        rows.append({"trade_date": dt, "open": o, "high": h, "low": lo, "close": c})
    df = pd.DataFrame(rows).drop_duplicates(subset=["trade_date"], keep="last").sort_values("trade_date").reset_index(drop=True)
    df = _filter_closed_bars(df, "CNINDEX")
    validate_ohlc(df, f"CNINDEX_{code}", max_daily_jump=0.25)
    return df


def _secid_to_tencent(secid: str) -> str:
    mkt, code = secid.split(".")
    return f"{'sh' if mkt == '1' else 'sz'}{code}"


def fetch_tencent(
    client: httpx.Client,
    symbol: str,
    secid: str,
    *,
    adjusted: bool,
    beg_iso: str,
    end_iso: str,
    qt_info: dict[str, dict[str, Any]] | None = None,
) -> pd.DataFrame:
    """Fetch complete CN ETF daily bars from Tencent fqkline API (hfq backward-adjusted fallback) in 640-bar chunks."""
    tc_sym = _secid_to_tencent(secid)
    adj_param = "hfq" if adjusted else ""
    cur_end = end_iso
    all_rows: dict[str, dict[str, Any]] = {}
    for _ in range(8):
        if cur_end < beg_iso:
            break
        url = TENCENT_KLINE_URL.format(tc_sym=tc_sym, beg=beg_iso, end=cur_end, adj=adj_param)
        resp = _http_get_with_retry(client, url, retries=3)
        data = ((resp.json().get("data") or {}).get(tc_sym)) or {}
        if qt_info is not None and symbol not in qt_info:
            qt_raw = (data.get("qt") or {}).get(tc_sym)
            if isinstance(qt_raw, list) and len(qt_raw) > 30:
                try:
                    prev_c = float(qt_raw[4])
                    ts = str(qt_raw[30])
                    if len(ts) >= 8 and ts[:8].isdigit() and prev_c > 0 and math.isfinite(prev_c):
                        qt_info[symbol] = {
                            "prev_close": prev_c,
                            "qt_date": f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}",
                        }
                except (TypeError, ValueError):
                    pass
        raw = data.get("hfqday") if adjusted else data.get("day")
        if not raw:
            raw = data.get("day") or []
        if not raw:
            break
        earliest = None
        added = 0
        for row in raw:
            dt = str(row[0])[:10]
            if dt < beg_iso or dt > end_iso:
                continue
            if dt not in all_rows:
                all_rows[dt] = {
                    "trade_date": dt,
                    "open": float(row[1]),
                    "close": float(row[2]),
                    "high": float(row[3]),
                    "low": float(row[4]),
                }
                added += 1
            if earliest is None or dt < earliest:
                earliest = dt
        if not earliest or len(raw) < 600 or added == 0 or earliest <= beg_iso:
            break
        prev_day = (date.fromisoformat(earliest) - timedelta(days=1)).isoformat()
        if prev_day >= cur_end:
            break
        cur_end = prev_day

    if not all_rows:
        raise RuntimeError(f"Tencent returned empty klines for {symbol} ({tc_sym})")
    df = pd.DataFrame(sorted(all_rows.values(), key=lambda x: x["trade_date"])).reset_index(drop=True)
    df = _filter_closed_bars(df, "CN")
    validate_ohlc(df, symbol, max_daily_jump=0.95 if not adjusted else 0.35)
    return df


def fetch_cn_etf(
    client: httpx.Client,
    symbol: str,
    secid: str,
    *,
    fqt: int,
    beg_compact: str,
    end_compact: str,
    state: dict[str, Any],
    qt_info: dict[str, dict[str, Any]] | None = None,
) -> pd.DataFrame:
    """Fetch CN ETF from EastMoney push2his first; fall back cleanly to Tencent fqkline on WAF drop."""
    if not state.get("em_down"):
        try:
            df = fetch_eastmoney(client, symbol, secid, fqt=fqt, beg=beg_compact, end_compact=end_compact)
            state["em_fails"] = 0
            return df
        except Exception:  # noqa: BLE001
            fails = int(state.get("em_fails", 0)) + 1
            state["em_fails"] = fails
            if fails >= 2:
                state["em_down"] = True
    beg_iso = f"{beg_compact[:4]}-{beg_compact[4:6]}-{beg_compact[6:8]}"
    end_iso = f"{end_compact[:4]}-{end_compact[4:6]}-{end_compact[6:8]}"
    return fetch_tencent(
        client,
        symbol,
        secid,
        adjusted=(fqt != 0),
        beg_iso=beg_iso,
        end_iso=end_iso,
        qt_info=qt_info,
    )


def align_cn_hfq_completeness(
    cn_dfs: dict[str, pd.DataFrame],
    cn_unadj_dfs: dict[str, pd.DataFrame],
    *,
    qt_info: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, pd.DataFrame], str, list[str]]:
    """Safely bridge 1-day Tencent hfqday lag using verified unadjusted bars and lock all CN ETFs to one date.

    If a symbol's adjusted series lags the common unadjusted latest date by exactly one bar,
    extend that tail bar by the exact previous-day ratio ONLY when:
      1. The unadjusted move is within +/-15% (no split/abnormal jump), and
      2. If Tencent qt metadata is present for that date, qt prev_close matches the unadjusted
         previous close within 0.2% (confirming no overnight ex-dividend / split adjustment).

    Finally, truncate EVERY CN ETF adjusted DataFrame to the global minimum latest date so no
    mixed-date cross-sectional momentum comparison can ever fire premature switch signals.
    """
    if not cn_dfs:
        return {}, "", []

    unadj_common_date = ""
    if all(sym in cn_unadj_dfs and not cn_unadj_dfs[sym].empty for sym in cn_dfs):
        unadj_common_date = min(str(cn_unadj_dfs[sym]["trade_date"].iloc[-1]) for sym in cn_dfs)

    extended_syms: list[str] = []
    aligned: dict[str, pd.DataFrame] = {}

    for sym, hfq_df in cn_dfs.items():
        df = hfq_df.copy()
        hfq_last = str(df["trade_date"].iloc[-1])
        if unadj_common_date and hfq_last < unadj_common_date and sym in cn_unadj_dfs:
            udf = cn_unadj_dfs[sym]
            u_dates = udf["trade_date"].astype(str).tolist()
            if hfq_last in u_dates and unadj_common_date in u_dates:
                p_idx = u_dates.index(hfq_last)
                c_idx = u_dates.index(unadj_common_date)
                if c_idx == p_idx + 1:
                    u_prev = udf.iloc[p_idx]
                    u_curr = udf.iloc[c_idx]
                    u_prev_c = float(u_prev["close"])
                    u_curr_c = float(u_curr["close"])
                    jump_ok = u_prev_c > 0.0 and u_curr_c > 0.0 and abs(u_curr_c / u_prev_c - 1.0) <= 0.15

                    qt_ok = True
                    q_meta = (qt_info or {}).get(sym)
                    if q_meta and q_meta.get("qt_date") == unadj_common_date:
                        qt_prev_c = float(q_meta.get("prev_close") or 0.0)
                        if qt_prev_c <= 0.0 or abs(qt_prev_c / u_prev_c - 1.0) >= 0.002:
                            qt_ok = False

                    if jump_ok and qt_ok:
                        hfq_prev_c = float(df["close"].iloc[-1])
                        scale = hfq_prev_c / u_prev_c
                        new_row = pd.DataFrame(
                            [
                                {
                                    "trade_date": unadj_common_date,
                                    "open": round(float(u_curr["open"]) * scale, 6),
                                    "close": round(u_curr_c * scale, 6),
                                    "high": round(float(u_curr["high"]) * scale, 6),
                                    "low": round(float(u_curr["low"]) * scale, 6),
                                }
                            ]
                        )
                        df = pd.concat([df, new_row], ignore_index=True)
                        extended_syms.append(sym)
        aligned[sym] = df

    common_cn_date = min(str(df["trade_date"].iloc[-1]) for df in aligned.values())
    for sym, df in aligned.items():
        if str(df["trade_date"].iloc[-1]) > common_cn_date:
            aligned[sym] = df[df["trade_date"] <= common_cn_date].reset_index(drop=True)

    return aligned, common_cn_date, sorted(extended_syms)


def fetch_eastmoney(client: httpx.Client, symbol: str, secid: str, fqt: int, beg: str, end_compact: str) -> pd.DataFrame:
    url = EM_KLINE_URL.format(secid=secid, fqt=fqt, beg=beg, end_date=end_compact)
    resp = _http_get_with_retry(client, url, retries=2)
    klines = ((resp.json().get("data") or {}).get("klines")) or []
    if not klines:
        raise RuntimeError(f"EastMoney returned empty klines for {symbol}")
    rows = []
    for line in klines:
        p = line.split(",")
        rows.append(
            {
                "trade_date": p[0],
                "open": float(p[1]),
                "close": float(p[2]),
                "high": float(p[3]),
                "low": float(p[4]),
            }
        )
    df = pd.DataFrame(rows).drop_duplicates(subset=["trade_date"], keep="last").sort_values("trade_date").reset_index(drop=True)
    df = _filter_closed_bars(df, "CN")
    # Unadjusted (fqt=0) series legitimately contain fund-split price drops (e.g. 513100 5:1 split 2022-01-14)
    validate_ohlc(df, symbol, max_daily_jump=0.95 if fqt == 0 else 0.35)
    return df


def fetch_513100_nav_map(client: httpx.Client) -> dict[str, float]:
    """Fetch official unit NAV series for 513100 from EastMoney public pingzhongdata JS."""
    try:
        resp = _http_get_with_retry(client, EM_NAV_JS_URL.format(code="513100"), retries=2)
        m = _NET_WORTH_RE.search(resp.text)
        if not m:
            return {}
        arr = json.loads(m.group(1))
        out: dict[str, float] = {}
        for item in arr:
            ts = item.get("x")
            val = item.get("y")
            if ts is None or val is None or float(val) <= 0:
                continue
            dt = datetime.fromtimestamp(float(ts) / 1000.0, tz=BEIJING_TZ).strftime("%Y-%m-%d")
            out[dt] = float(val)
        return out
    except Exception:  # noqa: BLE001
        return {}


def fetch_yahoo(client: httpx.Client, symbol: str) -> pd.DataFrame:
    resp = _http_get_with_retry(client, YAHOO_CHART_URL.format(symbol=symbol), retries=3)
    res_list = ((resp.json().get("chart") or {}).get("result")) or []
    if not res_list:
        raise RuntimeError(f"Yahoo returned empty result for {symbol}")
    item = res_list[0]
    timestamps = item.get("timestamp") or []
    quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]
    adj = (((item.get("indicators") or {}).get("adjclose") or [{}])[0]).get("adjclose") or []
    opens = quote.get("open") or []
    closes = quote.get("close") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    rows = []
    for i, ts in enumerate(timestamps):
        c = closes[i] if i < len(closes) else None
        o = opens[i] if i < len(opens) else None
        a = adj[i] if i < len(adj) else None
        if c is None or a is None or c <= 0 or a <= 0:
            continue
        scale = float(a) / float(c)
        o_val = float(o) * scale if (o is not None and o > 0) else float(a)
        h_val = float(highs[i]) * scale if (i < len(highs) and highs[i] is not None and highs[i] > 0) else max(o_val, float(a))
        lo_val = float(lows[i]) * scale if (i < len(lows) and lows[i] is not None and lows[i] > 0) else min(o_val, float(a))
        dt = datetime.fromtimestamp(float(ts), tz=UTC).strftime("%Y-%m-%d")
        rows.append({"trade_date": dt, "open": o_val, "high": h_val, "low": lo_val, "close": float(a), "raw_close": float(c)})
    df = pd.DataFrame(rows).drop_duplicates(subset=["trade_date"], keep="last").sort_values("trade_date").reset_index(drop=True)
    df = _filter_closed_bars(df, "US")
    validate_ohlc(df, symbol, max_daily_jump=0.50 if symbol in {"TQQQ", "SOXL"} else 0.35)
    return df


def _pick_usdcny_from_chart(
    timestamps: list[Any],
    closes: list[Any],
    *,
    max_date: str | None = None,
) -> dict[str, Any] | None:
    """Select the latest valid weekday USD/CNY rate <= max_date from Yahoo chart arrays."""
    candidates: list[tuple[str, float, bool]] = []
    for ts, c in zip(timestamps, closes):
        if c is None:
            continue
        fv = float(c)
        if fv <= 0 or not math.isfinite(fv):
            continue
        dt = datetime.fromtimestamp(float(ts), tz=UTC).strftime("%Y-%m-%d")
        is_weekday = date.fromisoformat(dt).weekday() < 5
        candidates.append((dt, round(fv, 4), is_weekday))
    if not candidates:
        return None
    # Prefer weekday quotes <= max_date so Sunday synthetic bars do not override Friday close.
    preferred = [
        (dt, rate)
        for dt, rate, is_wd in candidates
        if is_wd and (max_date is None or dt <= max_date)
    ]
    if preferred:
        dt, rate = max(preferred, key=lambda x: x[0])
        return {"date": dt, "rate": rate}
    weekdays = [(dt, rate) for dt, rate, is_wd in candidates if is_wd]
    if weekdays:
        dt, rate = max(weekdays, key=lambda x: x[0])
        return {"date": dt, "rate": rate}
    dt, rate, _ = max(candidates, key=lambda x: x[0])
    return {"date": dt, "rate": rate}


def fetch_usdcny_spot(client: httpx.Client, *, max_date: str | None = None) -> dict[str, Any] | None:
    """Fetch latest weekday USD/CNY reference rate from Yahoo public chart endpoint."""
    try:
        url = (
            "https://query1.finance.yahoo.com/v8/finance/chart/USDCNY=X"
            "?range=1mo&interval=1d"
        )
        resp = _http_get_with_retry(client, url, retries=2)
        res_list = ((resp.json().get("chart") or {}).get("result")) or []
        if not res_list:
            return None
        item = res_list[0]
        timestamps = item.get("timestamp") or []
        closes = (((item.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
        return _pick_usdcny_from_chart(timestamps, closes, max_date=max_date)
    except Exception:  # noqa: BLE001
        return None


def build_spot_prices(
    cn_unadj_dfs: dict[str, pd.DataFrame],
    cn_adj_dfs: dict[str, pd.DataFrame],
    us_dfs: dict[str, pd.DataFrame],
    *,
    adjusted_fallback_symbols: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build unadjusted spot quote map for order/lot calculation (CN: 100-lot CNY, US: 1-share USD)."""
    fallback = adjusted_fallback_symbols or set()
    spot_prices: dict[str, dict[str, Any]] = {}
    for sym in dict.fromkeys((*FOCUS_CN_SECIDS, *SPOT_ONLY_CN_SECIDS)):
        src_df = cn_unadj_dfs.get(sym)
        used_fallback = False
        if src_df is None or src_df.empty:
            src_df = cn_adj_dfs.get(sym)
            used_fallback = True
        if src_df is None or src_df.empty:
            continue
        code = sym[4:] if sym.startswith(("USHJ", "USZJ")) else sym
        item: dict[str, Any] = {
            "symbol": sym,
            "code": code,
            "name": ETF_NAMES.get(sym, sym),
            "date": str(src_df["trade_date"].iloc[-1]),
            "close": round(float(src_df["close"].iloc[-1]), 4),
            "currency": "CNY",
            "lot_size": 100,
            "market": "CN",
        }
        if used_fallback or sym in fallback:
            item["adjusted_fallback"] = True
        spot_prices[sym] = item

    for sym, df in us_dfs.items():
        if df is None or df.empty:
            continue
        px_col = "raw_close" if "raw_close" in df.columns else "close"
        spot_prices[sym] = {
            "symbol": sym,
            "code": sym,
            "name": ETF_NAMES.get(sym, sym),
            "date": str(df["trade_date"].iloc[-1]),
            "close": round(float(df[px_col].iloc[-1]), 4),
            "currency": "USD",
            "lot_size": 1,
            "market": "US",
        }
    return spot_prices


# ---------------------------------------------------------------------------
# Scoring helpers (strictly causal)
# ---------------------------------------------------------------------------

def regression_r2_stats(closes: np.ndarray, window: int = 25, *, time_weighted: bool = False) -> SeriesStats | None:
    if len(closes) < window:
        return None
    sub = np.asarray(closes[-window:], dtype=float)
    if not np.all(np.isfinite(sub)) or np.any(sub <= 0.0):
        return None
    y = np.log(sub)
    x = np.arange(window, dtype=float)
    if time_weighted:
        w = np.linspace(1.0, 2.0, window, dtype=float)
        ws = float(np.sum(w))
        xb = float(np.sum(w * x) / ws)
        yb = float(np.sum(w * y) / ws)
        dx = x - xb
        dy = y - yb
        sxx = float(np.sum(w * dx * dx))
        if sxx <= 1e-12:
            return None
        slope = float(np.sum(w * dx * dy) / sxx)
        yh = yb + slope * dx
        ss_res = float(np.sum(w * (y - yh) ** 2))
        ss_tot = float(np.sum(w * dy * dy))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 0.0
    else:
        xm = float(np.mean(x))
        ym = float(np.mean(y))
        dx = x - xm
        dy = y - ym
        sxx = float(np.dot(dx, dx))
        if sxx <= 1e-12:
            return None
        slope = float(np.dot(dx, dy) / sxx)
        syy = float(np.dot(dy, dy))
        if syy <= 1e-12:
            r2 = 0.0
        else:
            r = float(np.dot(dx, dy) / math.sqrt(sxx * syy))
            r2 = r * r
    r2 = max(0.0, min(1.0, r2))
    ann = math.exp(max(-5.0, min(5.0, slope * 252.0))) - 1.0
    return SeriesStats(annualized_slope=ann, r_squared=r2, score=ann * r2)


def _period_end_indices(dates: list[str], freq: str) -> set[int]:
    """Return indices that end a completed ISO week / month / quarter (including final bar when period ended)."""
    n = len(dates)
    if n == 0:
        return set()
    ts = [date.fromisoformat(d) for d in dates]
    out: set[int] = set()
    for i in range(n - 1):
        a, b = ts[i], ts[i + 1]
        if (
            (freq == "weekly" and a.isocalendar()[:2] != b.isocalendar()[:2])
            or (freq == "monthly" and (a.year, a.month) != (b.year, b.month))
            or (freq == "quarterly" and (a.year, (a.month - 1) // 3) != (b.year, (b.month - 1) // 3))
        ):
            out.add(i)
    # Also mark the final bar if it completes the current week / month / quarter.
    last = ts[-1]
    next_weekday = last + timedelta(days=1)
    while next_weekday.weekday() >= 5:
        next_weekday += timedelta(days=1)
    if (
        (freq == "weekly" and last.weekday() == 4)
        or (freq == "monthly" and (last.year, last.month) != (next_weekday.year, next_weekday.month))
        or (
            freq == "quarterly"
            and (last.year, (last.month - 1) // 3) != (next_weekday.year, (next_weekday.month - 1) // 3)
        )
    ):
        out.add(n - 1)
    return out


def _next_rebalance_date_estimate(
    last_trade_date: str,
    freq: str,
    trading_days: list[str] | tuple[str, ...] | None = None,
) -> str:
    d = date.fromisoformat(last_trade_date)
    if trading_days:
        td_list = sorted({str(x)[:10] for x in trading_days if len(str(x)) >= 10})
        if freq == "weekly":
            iso_yr, iso_wk, _ = d.isocalendar()
            same_wk = [x for x in td_list if date.fromisoformat(x).isocalendar()[:2] == (iso_yr, iso_wk)]
            if same_wk and same_wk[-1] > last_trade_date:
                return same_wk[-1]
            # Next ISO week containing trading days beyond last_trade_date
            after_wk = [x for x in td_list if date.fromisoformat(x).isocalendar()[:2] > (iso_yr, iso_wk)]
            if after_wk:
                nxt_iso = date.fromisoformat(after_wk[0]).isocalendar()[:2]
                nxt_wk_days = [x for x in after_wk if date.fromisoformat(x).isocalendar()[:2] == nxt_iso]
                if nxt_wk_days:
                    return nxt_wk_days[-1]
        elif freq == "monthly":
            cur_ym = (d.year, d.month)
            same_m = [x for x in td_list if (date.fromisoformat(x).year, date.fromisoformat(x).month) == cur_ym]
            if same_m and same_m[-1] > last_trade_date:
                return same_m[-1]
            nxt_m_start = date(d.year + (1 if d.month == 12 else 0), 1 if d.month == 12 else d.month + 1, 1)
            nxt_ym = (nxt_m_start.year, nxt_m_start.month)
            nxt_m = [x for x in td_list if (date.fromisoformat(x).year, date.fromisoformat(x).month) == nxt_ym]
            if nxt_m:
                return nxt_m[-1]
        elif freq == "quarterly":
            cur_q = (d.year, (d.month - 1) // 3)
            same_q = [x for x in td_list if (date.fromisoformat(x).year, (date.fromisoformat(x).month - 1) // 3) == cur_q]
            if same_q and same_q[-1] > last_trade_date:
                return same_q[-1]
            nq_val = cur_q[1] + 1
            nxt_q = (d.year + nq_val // 4, nq_val % 4)
            nxt_q_days = [x for x in td_list if (date.fromisoformat(x).year, (date.fromisoformat(x).month - 1) // 3) == nxt_q]
            if nxt_q_days:
                return nxt_q_days[-1]

    if freq == "weekly":
        days_to_fri = 4 - d.weekday()
        if days_to_fri <= 0:
            days_to_fri += 7
        return (d + timedelta(days=days_to_fri)).isoformat()
    if freq == "monthly":
        if d.month == 12:
            nxt = date(d.year + 1, 1, 1) - timedelta(days=1)
        else:
            nxt = date(d.year, d.month + 1, 1) - timedelta(days=1)
        if nxt <= d:
            if d.month == 11:
                nxt = date(d.year + 1, 12, 31)
            else:
                nm = d.month + 2
                ny = d.year + (nm - 1) // 12
                nm = (nm - 1) % 12 + 1
                nxt = date(ny, nm, 1) - timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt -= timedelta(days=1)
        return nxt.isoformat()
    if freq == "quarterly":
        q_end_m = ((d.month - 1) // 3 + 1) * 3
        if q_end_m == 12:
            nxt = date(d.year, 12, 31)
        else:
            nxt = date(d.year, q_end_m + 1, 1) - timedelta(days=1)
        if nxt <= d:
            nq = (d.month - 1) // 3 + 2
            ny = d.year + (nq - 1) // 4
            nm = ((nq - 1) % 4 + 1) * 3
            nxt = date(ny, 12, 31) if nm == 12 else date(ny, nm + 1, 1) - timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt -= timedelta(days=1)
        return nxt.isoformat()
    return last_trade_date


def _metrics_from_nav(nav: pd.Series) -> dict[str, Any]:
    s = nav.dropna()
    if len(s) < 2:
        return {"total_return": 0.0, "cagr": 0.0, "mdd": 0.0, "sharpe": 0.0, "ann_vol": 0.0, "calmar": 0.0, "yearly_returns": {}}
    rets = s.pct_change().dropna()
    d0 = pd.to_datetime(s.index[0])
    d1 = pd.to_datetime(s.index[-1])
    years = max((d1 - d0).days / 365.25, 1.0 / 365.25)
    tot = float(s.iloc[-1] / s.iloc[0] - 1.0)
    cagr = float((s.iloc[-1] / s.iloc[0]) ** (1.0 / years) - 1.0)
    mdd = float((s / s.cummax() - 1.0).min())
    vol = float(rets.std(ddof=1) * math.sqrt(252)) if len(rets) > 1 else 0.0
    sharpe = float((rets.mean() * 252) / vol) if vol > 1e-12 else 0.0
    calmar = float(cagr / abs(mdd)) if abs(mdd) > 1e-12 else 0.0

    dt_s = s.copy()
    dt_s.index = pd.to_datetime(dt_s.index)
    yr_rets: dict[str, float] = {}
    prev = float(dt_s.iloc[0])
    for yr in sorted(dt_s.index.year.unique()):
        sl = dt_s[dt_s.index.year == yr]
        if sl.empty:
            continue
        ev = float(sl.iloc[-1])
        yr_rets[str(yr)] = round(ev / prev - 1.0, 5)
        prev = ev

    return {
        "start_date": str(s.index[0]),
        "end_date": str(s.index[-1]),
        "total_return": round(tot, 5),
        "cagr": round(cagr, 5),
        "mdd": round(mdd, 5),
        "sharpe": round(sharpe, 3),
        "ann_vol": round(vol, 5),
        "calmar": round(calmar, 3),
        "yearly_returns": yr_rets,
    }


def _shift_calendar_months(d: date, months: int) -> date:
    """Shift a date by exact calendar months, clamping day to the target month's end."""
    total_months = d.year * 12 + (d.month - 1) + months
    year = total_months // 12
    month = total_months % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _compute_period_returns(dates: list[str], values: np.ndarray) -> dict[str, float | None]:
    """Compute exact calendar-anchored period returns (decimal ratios; None if insufficient history)."""
    n = len(dates)
    if n < 2 or len(values) != n:
        return {"d1": None, "m1": None, "m3": None, "y1": None, "all": None}
    last_val = float(values[-1])
    if not math.isfinite(last_val) or last_val <= 0.0:
        return {"d1": None, "m1": None, "m3": None, "y1": None, "all": None}

    def _ret_from(base_val: float) -> float | None:
        if not math.isfinite(base_val) or base_val <= 0.0:
            return None
        return round(float(last_val / base_val - 1.0), 5)

    end_d = date.fromisoformat(dates[-1])

    def _lookback(months: int) -> float | None:
        cutoff = _shift_calendar_months(end_d, -months).isoformat()
        pos = bisect_right(dates, cutoff) - 1
        if pos < 0:
            return None
        return _ret_from(float(values[pos]))

    return {
        "d1": _ret_from(float(values[-2])),
        "m1": _lookback(1),
        "m3": _lookback(3),
        "y1": _lookback(12),
        "all": _ret_from(float(values[0])),
    }


def _downsample_curve(
    dates: list[str],
    series_map: dict[str, np.ndarray],
    *,
    max_points: int = 360,
    dense_tail_points: int = 260,
    keep_dates: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Downsample older history while keeping the last `dense_tail_points` trading days 100% daily."""
    n = len(dates)
    if n == 0:
        return []
    if n <= max_points:
        idxs = list(range(n))
    else:
        tail_len = max(0, min(dense_tail_points, n))
        head_end = n - tail_len
        if head_end <= 0:
            idxs = list(range(n))
        else:
            head_budget = max(2, max_points - tail_len)
            if head_end <= head_budget:
                head_idxs = list(range(head_end))
            else:
                step = max(1, (head_end - 1) // max(1, head_budget - 1))
                head_idxs = list(range(0, head_end, step))
                if head_idxs[-1] != head_end - 1:
                    head_idxs.append(head_end - 1)
            extra: list[int] = []
            for kd in keep_dates or ():
                if not kd:
                    continue
                pos = bisect_right(dates, kd)
                if 0 <= pos - 1 < head_end:
                    extra.append(pos - 1)
                if 0 <= pos < head_end:
                    extra.append(pos)
            idxs = sorted(set(head_idxs + extra)) + list(range(head_end, n))
    out = []
    for i in idxs:
        row: dict[str, Any] = {"d": dates[i]}
        for k, arr in series_map.items():
            row[k] = round(float(arr[i]), 4)
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# GV100 Dual-Basis Engine (R3 weekly + 50/50 monthly + 50/50 quarterly + B&H)
# ---------------------------------------------------------------------------

def run_gv100_basis(
    g_df: pd.DataFrame,
    v_df: pd.DataFrame,
    *,
    basis_id: str,
    g_code: str,
    v_code: str,
    g_label: str,
    v_label: str,
    cost_bps: float = 8.0,
    release_date: str = "2026-12-20",
    trading_days: list[str] | None = None,
    bond_df: pd.DataFrame | None = None,
    gold_df: pd.DataFrame | None = None,
    ndx_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    panel = (
        g_df[["trade_date", "open", "close"]]
        .rename(columns={"open": "Go", "close": "Gc"})
        .merge(
            v_df[["trade_date", "open", "close"]].rename(columns={"open": "Vo", "close": "Vc"}),
            on="trade_date",
            how="inner",
        )
        .sort_values("trade_date")
        .reset_index(drop=True)
    )
    dates = panel["trade_date"].tolist()
    n = len(dates)
    go = panel["Go"].to_numpy(dtype=float)
    gc = panel["Gc"].to_numpy(dtype=float)
    vo = panel["Vo"].to_numpy(dtype=float)
    vc = panel["Vc"].to_numpy(dtype=float)

    # Precompute causal weekly/monthly/quarterly rebalance indices
    week_ends = _period_end_indices(dates, "weekly")
    month_ends = _period_end_indices(dates, "monthly")
    qtr_ends = _period_end_indices(dates, "quarterly")

    # R3 weekly 25d regression R^2 signal (strictly causal)
    r3_targets = np.zeros((n, 2), dtype=float)
    r3_rebal = np.zeros(n, dtype=bool)
    r3_hold_hist: list[str] = []
    cur_hold = "V"  # warmup default 50/50 until idx >= 24
    last_g_stats: SeriesStats | None = None
    last_v_stats: SeriesStats | None = None
    warmup_done = False

    # A3 asymmetric fast G->V exit (strictly causal, zero new indicators)
    a3_targets = np.zeros((n, 2), dtype=float)
    a3_rebal = np.zeros(n, dtype=bool)
    a3_cur_hold = "V"
    a3_warmup_done = False

    for i in range(n):
        if i >= 24:
            gs = regression_r2_stats(gc[: i + 1], window=25, time_weighted=False)
            vs = regression_r2_stats(vc[: i + 1], window=25, time_weighted=False)
            last_g_stats, last_v_stats = gs, vs
            if gs is not None and vs is not None:
                want_g = (gs.score > 0.0) and (gs.score >= vs.score)
                desired = "G" if want_g else "V"

                should_eval = (not warmup_done) or (i in week_ends)
                if should_eval:
                    warmup_done = True
                    if i == 24 or desired != cur_hold:
                        cur_hold = desired
                        r3_rebal[i] = True

                a3_eval = (not a3_warmup_done) or (i in week_ends)
                if a3_eval:
                    a3_warmup_done = True
                    if i == 24 or desired != a3_cur_hold:
                        a3_cur_hold = desired
                        a3_rebal[i] = True
                elif a3_cur_hold == "G" and not want_g:
                    a3_cur_hold = "V"
                    a3_rebal[i] = True

            r3_targets[i] = [1.0, 0.0] if cur_hold == "G" else [0.0, 1.0]
            a3_targets[i] = [1.0, 0.0] if a3_cur_hold == "G" else [0.0, 1.0]
            r3_hold_hist.append(cur_hold)
        else:
            r3_targets[i] = [0.5, 0.5]
            a3_targets[i] = [0.5, 0.5]
            r3_hold_hist.append("MIX")

    def _sim(targets: np.ndarray, rebal_mask: np.ndarray, start_date: str | None = None) -> tuple[pd.Series, list[dict[str, Any]]]:
        s_idx = 0 if start_date is None else int(np.searchsorted(dates, start_date, side="left"))
        if s_idx >= n - 1:
            s_idx = 0
        cost = cost_bps / 10000.0
        eq = 1.0
        w = targets[max(0, s_idx - 1)].copy()
        eq *= 1.0 - float(np.sum(np.abs(w))) * cost
        id_gf = np.array([gc[s_idx] / go[s_idx], vc[s_idx] / vo[s_idx]])
        eq *= float(np.dot(w, id_gf))
        w = (w * id_gf) / float(np.dot(w, id_gf))
        nav = [eq]
        events: list[dict[str, Any]] = []
        pend_idx = -1
        pend_tgt: np.ndarray | None = None

        for i in range(s_idx + 1, n):
            if pend_idx == i and pend_tgt is not None:
                ov_gf = np.array([go[i] / gc[i - 1], vo[i] / vc[i - 1]])
                eq *= float(np.dot(w, ov_gf))
                pre_w = (w * ov_gf) / float(np.dot(w, ov_gf))
                to = float(np.sum(np.abs(pend_tgt - pre_w)))
                if to > 1e-6:
                    eq *= 1.0 - to * cost
                    events.append(
                        {
                            "date": dates[i],
                            "signal_date": dates[i - 1],
                            "pre_g": round(float(pre_w[0]), 4),
                            "target_g": round(float(pend_tgt[0]), 4),
                            "target_v": round(float(pend_tgt[1]), 4),
                            "turnover": round(to, 4),
                            "nav": round(eq, 4),
                        }
                    )
                w = pend_tgt.copy()
                id_gf = np.array([gc[i] / go[i], vc[i] / vo[i]])
                eq *= float(np.dot(w, id_gf))
                w = (w * id_gf) / float(np.dot(w, id_gf))
                pend_idx = -1
                pend_tgt = None
            else:
                gf = np.array([gc[i] / gc[i - 1], vc[i] / vc[i - 1]])
                eq *= float(np.dot(w, gf))
                w = (w * gf) / float(np.dot(w, gf))
            nav.append(eq)
            if rebal_mask[i] and i + 1 < n:
                pend_idx = i + 1
                pend_tgt = targets[i].copy()
        return pd.Series(nav, index=dates[s_idx:n]), events

    eq_5050 = np.tile(np.array([0.5, 0.5]), (n, 1))
    m_mask = np.zeros(n, dtype=bool)
    for i in month_ends:
        m_mask[i] = True
    q_mask = np.zeros(n, dtype=bool)
    for i in qtr_ends:
        q_mask[i] = True
    grw_t = np.tile(np.array([1.0, 0.0]), (n, 1))
    val_t = np.tile(np.array([0.0, 1.0]), (n, 1))
    no_mask = np.zeros(n, dtype=bool)

    nav_r3, ev_r3 = _sim(r3_targets, r3_rebal)
    nav_a3, ev_a3 = _sim(a3_targets, a3_rebal)
    nav_m, ev_m = _sim(eq_5050, m_mask)
    nav_q, ev_q = _sim(eq_5050, q_mask)
    nav_g, _ = _sim(grw_t, no_mask)
    nav_v, _ = _sim(val_t, no_mask)

    # Enrich switch history with holding days & period return
    def _enrich_switches(ev_list: list[dict[str, Any]], nav_s: pd.Series) -> list[dict[str, Any]]:
        out_sw: list[dict[str, Any]] = []
        for k, ev in enumerate(ev_list):
            prev_nav = ev_list[k - 1]["nav"] if k > 0 else 1.0
            next_date = ev_list[k + 1]["date"] if k + 1 < len(ev_list) else dates[-1]
            next_nav = ev_list[k + 1]["nav"] if k + 1 < len(ev_list) else float(nav_s.iloc[-1])
            hd = (date.fromisoformat(next_date) - date.fromisoformat(ev["date"])).days
            seg_ret = next_nav / ev["nav"] - 1.0 if ev["nav"] > 0 else 0.0
            direction = (
                "G_TO_V"
                if ev["target_v"] > 0.5 and ev["pre_g"] > 0.5
                else "V_TO_G"
                if ev["target_g"] > 0.5 and ev["pre_g"] < 0.5
                else ("INIT_G" if ev["target_g"] > 0.5 else "INIT_V")
            )
            out_sw.append(
                {
                    "date": ev["date"],
                    "signal_date": ev["signal_date"],
                    "direction": direction,
                    "target": g_label if ev["target_g"] > 0.5 else v_label,
                    "target_code": g_code if ev["target_g"] > 0.5 else v_code,
                    "holding_days": hd,
                    "segment_return": round(seg_ret, 5),
                    "prior_nav": round(prev_nav, 4),
                    "nav": ev["nav"],
                }
            )
        return out_sw

    r3_switches = _enrich_switches(ev_r3, nav_r3)
    a3_switches = _enrich_switches(ev_a3, nav_a3)

    # Drift calculator for 50/50 monthly & quarterly
    def _drift(end_set: set[int]) -> dict[str, Any]:
        last_idx = max((i for i in end_set if i < n - 1), default=0)
        g_mult = gc[-1] / gc[last_idx]
        v_mult = vc[-1] / vc[last_idx]
        wg = g_mult / (g_mult + v_mult)
        wv = v_mult / (g_mult + v_mult)
        return {
            "last_rebal_date": dates[last_idx],
            "drifted_growth_weight": round(float(wg), 4),
            "drifted_value_weight": round(float(wv), 4),
            "drift_pct": round(float(wg - 0.5), 4),
            "growth_since_rebal": round(float(g_mult - 1.0), 5),
            "value_since_rebal": round(float(v_mult - 1.0), 5),
        }

    # Latest 25d live stats (even on non-Friday)
    live_gs = regression_r2_stats(gc, window=25, time_weighted=False) or last_g_stats
    live_vs = regression_r2_stats(vc, window=25, time_weighted=False) or last_v_stats
    both_neg = bool(live_gs and live_vs and live_gs.score <= 0.0 and live_vs.score <= 0.0)
    last_sw = r3_switches[-1]["date"] if r3_switches else dates[0]

    # Optional 6-asset causal defensive strategies: F5_DYN_DEFENSE & F3_CN_BG
    # Uses left join onto panel["trade_date"] so R3/A3/50-50 dates & values stay bit-for-bit unchanged.
    has_def = (
        bond_df is not None and not bond_df.empty
        and gold_df is not None and not gold_df.empty
        and ndx_df is not None and not ndx_df.empty
    )
    nav_f5: pd.Series | None = None
    nav_f3: pd.Series | None = None
    ev_f5_raw: list[dict[str, Any]] = []
    ev_f3_raw: list[dict[str, Any]] = []
    f5_switches: list[dict[str, Any]] = []
    f3_switches: list[dict[str, Any]] = []
    f5_live_signal: dict[str, Any] | None = None
    f3_live_signal: dict[str, Any] | None = None

    if has_def and bond_df is not None and gold_df is not None and ndx_df is not None:
        dp = panel[["trade_date"]].copy()
        for prefix, src_df in (("B", bond_df), ("X", gold_df), ("N", ndx_df)):
            dp = dp.merge(
                src_df[["trade_date", "open", "close"]].rename(
                    columns={"open": f"{prefix}o", "close": f"{prefix}c"}
                ),
                on="trade_date",
                how="left",
            )
            av = np.isfinite(dp[f"{prefix}c"].to_numpy(dtype=float)) & (dp[f"{prefix}c"].to_numpy(dtype=float) > 0.0)
            first_v = dp[f"{prefix}c"].first_valid_index()
            if first_v is not None:
                dp.loc[first_v:, f"{prefix}o"] = dp.loc[first_v:, f"{prefix}o"].ffill()
                dp.loc[first_v:, f"{prefix}c"] = dp.loc[first_v:, f"{prefix}c"].ffill()
                av[first_v:] = True
            dp[f"{prefix}_avail"] = av
            dp[f"{prefix}o"] = dp[f"{prefix}o"].fillna(1.0)
            dp[f"{prefix}c"] = dp[f"{prefix}c"].fillna(1.0)

        bo = dp["Bo"].to_numpy(dtype=float)
        bc = dp["Bc"].to_numpy(dtype=float)
        xo = dp["Xo"].to_numpy(dtype=float)
        xc = dp["Xc"].to_numpy(dtype=float)
        no = dp["No"].to_numpy(dtype=float)
        nc = dp["Nc"].to_numpy(dtype=float)
        b_av = dp["B_avail"].to_numpy(dtype=bool)
        x_av = dp["X_avail"].to_numpy(dtype=bool)
        n_av = dp["N_avail"].to_numpy(dtype=bool)

        def _r2_arr(arr: np.ndarray, av: np.ndarray | None = None) -> np.ndarray:
            sc = np.full(n, np.nan, dtype=float)
            for idx_k in range(24, n):
                if av is not None and not bool(np.all(av[idx_k - 24 : idx_k + 1])):
                    continue
                st = regression_r2_stats(arr[: idx_k + 1], window=25, time_weighted=False)
                if st is not None:
                    sc[idx_k] = st.score
            return sc

        s25_g_a = _r2_arr(gc)
        s25_v_a = _r2_arr(vc)
        s25_b_a = _r2_arr(bc, b_av)
        s25_x_a = _r2_arr(xc, x_av)
        s25_n_a = _r2_arr(nc, n_av)

        vol20_g = (pd.Series(gc).pct_change().rolling(20, min_periods=20).std(ddof=1) * math.sqrt(252.0)).to_numpy(dtype=float)
        vol20_v = (pd.Series(vc).pct_change().rolling(20, min_periods=20).std(ddof=1) * math.sqrt(252.0)).to_numpy(dtype=float)
        ma120_g = pd.Series(gc).rolling(120, min_periods=120).mean().to_numpy(dtype=float)
        ma120_v = pd.Series(vc).rolling(120, min_periods=120).mean().to_numpy(dtype=float)

        # Core M1A: daily R^2 entry with +0.20 hysteresis, daily exit on <= 0 or < value
        m1a_targets = np.zeros((n, 6), dtype=float)
        m1a_rebal = np.zeros(n, dtype=bool)
        m1a_cur = 1  # 0=G, 1=V
        m1a_init = False
        for i in range(n):
            if i < 24:
                m1a_targets[i, 0] = 0.5
                m1a_targets[i, 1] = 0.5
                continue
            gs_v, vs_v = s25_g_a[i], s25_v_a[i]
            if np.isfinite(gs_v) and np.isfinite(vs_v):
                want_g_enter = (gs_v > 0.0) and (gs_v > vs_v + 0.20)
                want_g_exit = (gs_v <= 0.0) or (gs_v < vs_v)
                if not m1a_init:
                    m1a_init = True
                    m1a_cur = 0 if want_g_enter else 1
                    m1a_rebal[i] = True
                elif m1a_cur == 1 and want_g_enter:
                    m1a_cur = 0
                    m1a_rebal[i] = True
                elif m1a_cur == 0 and want_g_exit:
                    m1a_cur = 1
                    m1a_rebal[i] = True
            m1a_targets[i, m1a_cur] = 1.0

        def _def_vec_6(mode: str, i_bar: int) -> np.ndarray:
            bk = bool(b_av[i_bar])
            xk = bool(x_av[i_bar])
            nk = bool(n_av[i_bar])
            w6 = np.zeros(6, dtype=float)
            if mode == "BG70_30":
                w6[2] = 0.70
                w6[3] = 0.30
            else:  # DYN_GXN_TOP2
                sb_v = float(s25_b_a[i_bar]) if np.isfinite(s25_b_a[i_bar]) else 0.0
                sx_v = s25_x_a[i_bar]
                sn_v = s25_n_a[i_bar]
                pos: list[tuple[float, int]] = []
                if xk and np.isfinite(sx_v) and sx_v > 0.0 and sx_v > sb_v:
                    pos.append((float(sx_v), 3))
                if nk and np.isfinite(sn_v) and sn_v > 0.0 and sn_v > sb_v:
                    pos.append((float(sn_v), 4))
                pos.sort(key=lambda pair: pair[0], reverse=True)
                if not pos:
                    w6[2] = 1.0
                elif len(pos) >= 2:
                    w6[3] = 0.50
                    w6[4] = 0.50
                else:
                    w6[pos[0][1]] = 0.60
                    w6[2] = 0.40
            # Strictly causal pre-listing fallback: GOLD/NDX -> BOND; BOND -> CASH
            if not xk and w6[3] > 0.0:
                w6[2] += w6[3]
                w6[3] = 0.0
            if not nk and w6[4] > 0.0:
                w6[2] += w6[4]
                w6[4] = 0.0
            if not bk and w6[2] > 0.0:
                w6[5] += w6[2]
                w6[2] = 0.0
            sm = float(np.sum(w6))
            if sm > 0.0:
                w6 /= sm
            else:
                w6[5] = 1.0
            return w6

        def _build_def_strategy(def_mode: str) -> tuple[np.ndarray, np.ndarray, list[int], list[bool], list[float]]:
            tgts = np.zeros((n, 6), dtype=float)
            reb = np.zeros(n, dtype=bool)
            tiers: list[int] = []
            bears: list[bool] = []
            eq_ws: list[float] = []
            bt = 0
            last_weq = 1.0
            last_dv = np.zeros(6, dtype=float)
            for i in range(n):
                base_w = m1a_targets[i]
                held_g = base_w[0] >= base_w[1]
                h_vol = vol20_g[i] if held_g else vol20_v[i]
                if np.isfinite(h_vol):
                    if bt == 0:
                        if h_vol > 0.48:
                            bt = 2
                        elif h_vol > 0.35:
                            bt = 1
                    elif bt == 1:
                        if h_vol > 0.48:
                            bt = 2
                        elif h_vol < 0.30:
                            bt = 0
                    else:
                        if h_vol < 0.30:
                            bt = 0
                        elif h_vol < 0.43:
                            bt = 1
                w_eq = 1.0 if bt == 0 else (0.50 if bt == 1 else 0.0)
                bear_on = bool(
                    np.isfinite(ma120_g[i]) and np.isfinite(ma120_v[i])
                    and gc[i] < ma120_g[i] and vc[i] < ma120_v[i]
                )
                if bear_on:
                    w_eq = min(w_eq, 0.50)

                if w_eq < 0.9999:
                    dv = _def_vec_6(def_mode, i)
                    tgts[i] = w_eq * base_w + (1.0 - w_eq) * dv
                    dv_chg = float(np.max(np.abs(dv - last_dv))) > 1e-6
                    last_dv = dv
                else:
                    tgts[i] = base_w
                    dv_chg = False

                w_changed = (i == 0) or (float(np.sum(np.abs(tgts[i] - tgts[i - 1]))) > 1e-6)
                if w_changed and (m1a_rebal[i] or abs(w_eq - last_weq) > 1e-6 or (w_eq < 0.9999 and dv_chg)):
                    reb[i] = True
                last_weq = w_eq
                tiers.append(bt)
                bears.append(bear_on)
                eq_ws.append(w_eq)
            return tgts, reb, tiers, bears, eq_ws

        op6 = np.column_stack([go, vo, bo, xo, no, np.ones(n, dtype=float)])
        cl6 = np.column_stack([gc, vc, bc, xc, nc, np.ones(n, dtype=float)])

        def _sim6(tgts: np.ndarray, reb_mask: np.ndarray) -> tuple[pd.Series, list[dict[str, Any]], np.ndarray]:
            cost = cost_bps / 10000.0
            eq = 1.0
            w = tgts[0].copy()
            eq *= 1.0 - float(np.sum(np.abs(w))) * cost
            id_gf = cl6[0] / op6[0]
            eq *= float(np.dot(w, id_gf))
            w = (w * id_gf) / float(np.dot(w, id_gf))
            nav_list = [eq]
            evs: list[dict[str, Any]] = []
            pend_idx = -1
            pend_tgt: np.ndarray | None = None
            for i in range(1, n):
                if pend_idx == i and pend_tgt is not None:
                    ov_gf = op6[i] / cl6[i - 1]
                    eq *= float(np.dot(w, ov_gf))
                    pre_w = (w * ov_gf) / float(np.dot(w, ov_gf))
                    to = float(np.sum(np.abs(pend_tgt - pre_w)))
                    if to > 1e-6:
                        eq *= 1.0 - to * cost
                        evs.append(
                            {
                                "date": dates[i],
                                "signal_date": dates[i - 1],
                                "pre_w": pre_w.copy(),
                                "tgt_w": pend_tgt.copy(),
                                "turnover": round(to, 4),
                                "nav": round(eq, 4),
                            }
                        )
                    w = pend_tgt.copy()
                    id_gf = cl6[i] / op6[i]
                    eq *= float(np.dot(w, id_gf))
                    w = (w * id_gf) / float(np.dot(w, id_gf))
                    pend_idx = -1
                    pend_tgt = None
                else:
                    gf = cl6[i] / cl6[i - 1]
                    eq *= float(np.dot(w, gf))
                    w = (w * gf) / float(np.dot(w, gf))
                nav_list.append(eq)
                if reb_mask[i] and i + 1 < n:
                    pend_idx = i + 1
                    pend_tgt = tgts[i].copy()
            return pd.Series(nav_list, index=dates), evs, w.copy()

        g_sym = "USZJ159259" if basis_id == "etf_basis" else "480080"
        v_sym = "USZJ159263" if basis_id == "etf_basis" else "480081"
        asset_meta6 = [
            (g_sym, g_code, g_label.replace(" ETF", "")),
            (v_sym, v_code, v_label.replace(" ETF", "")),
            ("USHJ511010", "511010", "国债ETF"),
            ("USHJ518880", "518880", "黄金ETF"),
            ("USHJ513100", "513100", "纳指ETF国泰"),
            ("CASH", "CASH", "现金"),
        ]

        def _vec_to_items(vec: np.ndarray) -> list[dict[str, Any]]:
            items: list[dict[str, Any]] = []
            for k in range(6):
                wk = float(vec[k])
                if wk >= 0.005:
                    sym_k, code_k, name_k = asset_meta6[k]
                    items.append({"symbol": sym_k, "code": code_k, "name": name_k, "weight": round(wk, 4)})
            return items

        def _compact_basket(vec: np.ndarray) -> tuple[str, str]:
            parts: list[str] = []
            codes: list[str] = []
            for k in range(6):
                wk = float(vec[k])
                if wk >= 0.005:
                    _, code_k, name_k = asset_meta6[k]
                    short_n = name_k.replace("ETF", "").replace("国泰", "").replace("指数", "").strip()
                    pct = round(wk * 100.0)
                    parts.append(f"{short_n} {pct}%" if pct < 100 else short_n)
                    codes.append(code_k)
            return " + ".join(parts) if parts else "现金", "/".join(codes) if codes else "CASH"

        def _enrich_6(evs: list[dict[str, Any]], nav_s: pd.Series) -> list[dict[str, Any]]:
            out_sw: list[dict[str, Any]] = []
            for k, ev in enumerate(evs):
                prev_nav = evs[k - 1]["nav"] if k > 0 else 1.0
                next_date = evs[k + 1]["date"] if k + 1 < len(evs) else dates[-1]
                next_nav = evs[k + 1]["nav"] if k + 1 < len(evs) else float(nav_s.iloc[-1])
                hd = (date.fromisoformat(next_date) - date.fromisoformat(ev["date"])).days
                seg_ret = next_nav / ev["nav"] - 1.0 if ev["nav"] > 0 else 0.0
                pw, tw = ev["pre_w"], ev["tgt_w"]
                eq_p = float(pw[0] + pw[1])
                eq_t = float(tw[0] + tw[1])
                if eq_t < eq_p - 0.10:
                    direction = "TO_DEF"
                elif tw[0] > 0.45 and pw[0] < 0.25:
                    direction = "TO_G"
                elif tw[1] > 0.45 and pw[1] < 0.25:
                    direction = "TO_V"
                else:
                    direction = "REBAL"
                tgt_txt, tgt_code = _compact_basket(tw)
                out_sw.append(
                    {
                        "date": ev["date"],
                        "signal_date": ev["signal_date"],
                        "direction": direction,
                        "target": tgt_txt,
                        "target_code": tgt_code,
                        "holding_days": hd,
                        "segment_return": round(seg_ret, 5),
                        "prior_nav": round(prev_nav, 4),
                        "nav": ev["nav"],
                    }
                )
            return out_sw

        def _build_live_sig(
            sid_lbl: str,
            tgts: np.ndarray,
            reb_mask: np.ndarray,
            tiers: list[int],
            bears: list[bool],
            eq_ws: list[float],
            sw_list: list[dict[str, Any]],
            evs: list[dict[str, Any]],
            eod_w: np.ndarray,
        ) -> dict[str, Any]:
            w_now = tgts[-1]
            sig_chg = bool(reb_mask[-1]) if n > 0 else False
            if sig_chg and n >= 2:
                prev_w = tgts[-2]
            else:
                prev_w = eod_w
            last_exec_pre_w = evs[-1]["pre_w"] if evs else w_now
            held_g = bool(m1a_targets[-1, 0] >= m1a_targets[-1, 1])
            hv = vol20_g[-1] if held_g else vol20_v[-1]
            weq = eq_ws[-1]
            bt_now = tiers[-1]
            br_now = bears[-1]
            b_txt, _ = _compact_basket(w_now)
            if weq >= 0.999:
                state_sum = f"满仓{b_txt}"
            elif weq <= 0.001:
                state_sum = f"避险清仓 · {b_txt}"
            else:
                state_sum = f"风控{round(weq * 100)}% · {b_txt}"
            has_bond = bool(w_now[2] >= 0.005)
            return {
                "id": sid_lbl,
                "current_weights": _vec_to_items(w_now),
                "previous_weights": _vec_to_items(prev_w),
                "last_executed_pre_weights": _vec_to_items(last_exec_pre_w),
                "equity_weight": round(float(weq), 4),
                "equity_side": "G" if held_g else "V",
                "vol20_held": round(float(hv), 4) if np.isfinite(hv) else None,
                "brake_tier": int(bt_now),
                "bear_cap_active": bool(br_now),
                "signal_changed_today": sig_chg,
                "last_switch_date": sw_list[-1]["date"] if sw_list else dates[0],
                "state_summary": state_sum,
                "small_cap_bond_note": "1万小资金国债511010单手超1万，实盘可用城投债511220替代" if has_bond else None,
            }

        t_f5, r_f5, tiers_f5, bears_f5, eqw_f5 = _build_def_strategy("DYN_GXN_TOP2")
        t_f3, r_f3, tiers_f3, bears_f3, eqw_f3 = _build_def_strategy("BG70_30")
        nav_f5, ev_f5_raw, eod_f5 = _sim6(t_f5, r_f5)
        nav_f3, ev_f3_raw, eod_f3 = _sim6(t_f3, r_f3)
        f5_switches = _enrich_6(ev_f5_raw, nav_f5)
        f3_switches = _enrich_6(ev_f3_raw, nav_f3)
        f5_live_signal = _build_live_sig("F5_DYN_DEFENSE", t_f5, r_f5, tiers_f5, bears_f5, eqw_f5, f5_switches, ev_f5_raw, eod_f5)
        f3_live_signal = _build_live_sig("F3_CN_BG", t_f3, r_f3, tiers_f3, bears_f3, eqw_f3, f3_switches, ev_f3_raw, eod_f3)

    _event_dates = {
        str(e["date"])
        for e in (list(r3_switches) + list(a3_switches) + list(f5_switches) + list(f3_switches) + list(ev_m) + list(ev_q))
        if e.get("date")
    }

    # Build period windows
    def _window_pack(start_dt: str | None, max_pts: int = 360) -> dict[str, Any]:
        idx_dates = dates if start_dt is None else [d for d in dates if d >= start_dt]
        if len(idx_dates) < 2:
            idx_dates = dates
        def _reb(s: pd.Series) -> np.ndarray:
            sub = s.reindex(idx_dates).to_numpy(dtype=float)
            return sub / sub[0]
        arrs = {
            "R3": _reb(nav_r3),
            "A3": _reb(nav_a3),
            "M50": _reb(nav_m),
            "Q50": _reb(nav_q),
            "GRW": _reb(nav_g),
            "VAL": _reb(nav_v),
        }
        metrics_d: dict[str, Any] = {
            "R3_REGRESS_MOM": _metrics_from_nav(pd.Series(arrs["R3"], index=idx_dates)),
            "A3_FAST_EXIT": _metrics_from_nav(pd.Series(arrs["A3"], index=idx_dates)),
            "B_5050_M": _metrics_from_nav(pd.Series(arrs["M50"], index=idx_dates)),
            "B_5050_Q": _metrics_from_nav(pd.Series(arrs["Q50"], index=idx_dates)),
            "B_GRW": _metrics_from_nav(pd.Series(arrs["GRW"], index=idx_dates)),
            "B_VAL": _metrics_from_nav(pd.Series(arrs["VAL"], index=idx_dates)),
        }
        if nav_f5 is not None and nav_f3 is not None:
            arrs["F5"] = _reb(nav_f5)
            arrs["F3"] = _reb(nav_f3)
            metrics_d["F5_DYN_DEFENSE"] = _metrics_from_nav(pd.Series(arrs["F5"], index=idx_dates))
            metrics_d["F3_CN_BG"] = _metrics_from_nav(pd.Series(arrs["F3"], index=idx_dates))
        return {
            "start_date": idx_dates[0],
            "end_date": idx_dates[-1],
            "curve": _downsample_curve(
                idx_dates,
                arrs,
                max_points=max_pts,
                dense_tail_points=260,
                keep_dates=(({release_date} if release_date else set()) | _event_dates),
            ),
            "metrics": metrics_d,
        }

    strategy_returns: dict[str, Any] = {
        "R3_REGRESS_MOM": _compute_period_returns(dates, nav_r3.to_numpy(dtype=float)),
        "A3_FAST_EXIT": _compute_period_returns(dates, nav_a3.to_numpy(dtype=float)),
        "B_5050_M": _compute_period_returns(dates, nav_m.to_numpy(dtype=float)),
        "B_5050_Q": _compute_period_returns(dates, nav_q.to_numpy(dtype=float)),
        "B_GRW": _compute_period_returns(dates, nav_g.to_numpy(dtype=float)),
        "B_VAL": _compute_period_returns(dates, nav_v.to_numpy(dtype=float)),
    }
    if nav_f5 is not None and nav_f3 is not None:
        strategy_returns["F5_DYN_DEFENSE"] = _compute_period_returns(dates, nav_f5.to_numpy(dtype=float))
        strategy_returns["F3_CN_BG"] = _compute_period_returns(dates, nav_f3.to_numpy(dtype=float))

    windows: dict[str, Any] = {"full": _window_pack(None)}
    if basis_id == "index_basis":
        windows["post_revision"] = _window_pack("2024-10-29")
        windows["etf_live"] = _window_pack("2025-08-28")

    return {
        "basis_id": basis_id,
        "growth_code": g_code,
        "value_code": v_code,
        "growth_label": g_label,
        "value_label": v_label,
        "latest_date": dates[-1],
        "start_date": dates[0],
        "release_date": release_date,
        "days": n,
        "live_signal": {
            "current_side": "G" if cur_hold == "G" else "V",
            "current_code": g_code if cur_hold == "G" else v_code,
            "current_label": g_label if cur_hold == "G" else v_label,
            "both_negative_defense": both_neg,
            "signal_changed_today": bool(r3_rebal[-1]) if n > 0 else False,
            "last_switch_date": last_sw,
            "next_check_date": _next_rebalance_date_estimate(dates[-1], "weekly", trading_days),
            "latest_daily_return_growth": round(float(gc[-1] / gc[-2] - 1.0), 5) if n >= 2 else 0.0,
            "latest_daily_return_value": round(float(vc[-1] / vc[-2] - 1.0), 5) if n >= 2 else 0.0,
            "growth_25d": {
                "annualized_slope": round(live_gs.annualized_slope, 5) if live_gs else 0.0,
                "r_squared": round(live_gs.r_squared, 4) if live_gs else 0.0,
                "score": round(live_gs.score, 5) if live_gs else 0.0,
            },
            "value_25d": {
                "annualized_slope": round(live_vs.annualized_slope, 5) if live_vs else 0.0,
                "r_squared": round(live_vs.r_squared, 4) if live_vs else 0.0,
                "score": round(live_vs.score, 5) if live_vs else 0.0,
            },
            "score_gap": round((live_gs.score - live_vs.score), 5) if (live_gs and live_vs) else 0.0,
        },
        "a3_live_signal": {
            "current_side": "G" if a3_cur_hold == "G" else "V",
            "current_code": g_code if a3_cur_hold == "G" else v_code,
            "current_label": g_label if a3_cur_hold == "G" else v_label,
            "signal_changed_today": bool(a3_rebal[-1]) if n > 0 else False,
            "last_switch_date": a3_switches[-1]["date"] if a3_switches else dates[0],
            "fast_exit_active": bool(a3_cur_hold == "V" and cur_hold == "G"),
        },
        **(
            {
                "f5_live_signal": f5_live_signal,
                "f3_live_signal": f3_live_signal,
            }
            if f5_live_signal is not None and f3_live_signal is not None
            else {}
        ),
        "rebalance_assistant": {
            "monthly_5050": {
                **_drift(month_ends),
                "next_rebal_date": _next_rebalance_date_estimate(dates[-1], "monthly", trading_days),
            },
            "quarterly_5050": {
                **_drift(qtr_ends),
                "next_rebal_date": _next_rebalance_date_estimate(dates[-1], "quarterly", trading_days),
            },
        },
        "windows": windows,
        "strategy_returns": strategy_returns,
        "switch_history": {
            "R3_REGRESS_MOM": list(reversed(r3_switches[-40:])),
            "A3_FAST_EXIT": list(reversed(a3_switches[-40:])),
            **(
                {
                    "F5_DYN_DEFENSE": list(reversed(f5_switches[-40:])),
                    "F3_CN_BG": list(reversed(f3_switches[-40:])),
                }
                if f5_live_signal is not None and f3_live_signal is not None
                else {}
            ),
            "B_5050_M": list(reversed(ev_m[-24:])),
            "B_5050_Q": list(reversed(ev_q[-24:])),
        },
    }


# ---------------------------------------------------------------------------
# Focus 7 Strategies (exact causal rules matching live platform)
# ---------------------------------------------------------------------------

def _to_bars_dict(dfs: dict[str, pd.DataFrame]) -> dict[str, tuple[list[str], np.ndarray, np.ndarray]]:
    out: dict[str, tuple[list[str], np.ndarray, np.ndarray]] = {}
    for sym, df in dfs.items():
        if df is None or df.empty:
            continue
        out[sym] = (
            df["trade_date"].tolist(),
            df["open"].to_numpy(dtype=float),
            df["close"].to_numpy(dtype=float),
        )
    return out


def _causal_t2_prem_map(raw_513100: pd.DataFrame | None, nav_map: dict[str, float]) -> dict[str, float]:
    if raw_513100 is None or raw_513100.empty or not nav_map:
        return {}
    dates = raw_513100["trade_date"].tolist()
    closes = raw_513100["close"].to_numpy(dtype=float)
    nav_dates = sorted(nav_map.keys())
    raw_prem: dict[str, float] = {}
    for dt, c in zip(dates, closes, strict=True):
        if dt in nav_map and nav_map[dt] > 0:
            raw_prem[dt] = c / nav_map[dt] - 1.0
        else:
            pos = bisect_right(nav_dates, dt) - 1
            if pos >= 0 and nav_map[nav_dates[pos]] > 0:
                raw_prem[dt] = c / nav_map[nav_dates[pos]] - 1.0
    # Strict T-2 shift
    out: dict[str, float] = {}
    for i, dt in enumerate(dates):
        if i >= 2 and dates[i - 2] in raw_prem:
            out[dt] = raw_prem[dates[i - 2]]
    return out


def _simulate_focus(
    strategy_id: str,
    meta: dict[str, Any],
    bars: dict[str, tuple[list[str], np.ndarray, np.ndarray]],
    universe: list[str],
    signal_fn: Callable[[dict[str, tuple[list[str], np.ndarray, np.ndarray]], list[str]], list[dict[str, float]]],
    *,
    start_date: str = "2020-01-02",
    cost_bps: float = 4.0,
    rebalance_threshold: float = 0.01,
) -> dict[str, Any]:
    date_sets = [set(bars[s][0]) for s in universe if s in bars]
    if not date_sets:
        raise ValueError(f"{strategy_id}: missing all data")
    # Build aligned union calendar from start_date using active symbols that have bars on that day
    union_dates = sorted(set.union(*date_sets))
    # Require the benchmark/defensive core dates to exist
    core_start = max(start_date, min(union_dates))
    cal = [d for d in union_dates if d >= core_start]
    # Use full universe intersection tail if available, else ffill prices per symbol on union dates
    idx_maps = {s: {d: i for i, d in enumerate(bars[s][0])} for s in universe if s in bars}

    # Build dense close/open arrays aligned to full union_dates (forward-filled only for non-trading holidays)
    full_cal = union_dates
    opens_m: dict[str, np.ndarray] = {}
    closes_m: dict[str, np.ndarray] = {}
    for s in universe:
        if s not in bars:
            continue
        _sd, so, sc = bars[s]
        o_arr = np.full(len(full_cal), np.nan, dtype=float)
        c_arr = np.full(len(full_cal), np.nan, dtype=float)
        smap = idx_maps[s]
        last_c = np.nan
        for i, dt in enumerate(full_cal):
            if dt in smap:
                j = smap[dt]
                o_arr[i] = so[j]
                c_arr[i] = sc[j]
                last_c = sc[j]
            elif math.isfinite(last_c):
                o_arr[i] = last_c
                c_arr[i] = last_c
        opens_m[s] = o_arr
        closes_m[s] = c_arr

    # Call signal generator on raw bars (each strategy respects actual per-symbol listing dates)
    raw_weights = signal_fn(bars, full_cal)
    # Trim to start_date
    s_idx = int(np.searchsorted(full_cal, cal[0], side="left"))
    cost = cost_bps / 10000.0
    eq = 1.0
    cur_w: dict[str, float] = {}
    last_target_w: dict[str, float] = {}
    nav_list: list[float] = []
    out_dates: list[str] = []
    switches: list[dict[str, Any]] = []
    pend_idx = -1
    pend_w: dict[str, float] | None = None

    for i in range(s_idx, len(full_cal)):
        dt = full_cal[i]
        if i == s_idx:
            tgt = raw_weights[max(0, i - 1)]
            if tgt:
                eq *= 1.0 - sum(tgt.values()) * cost
                cur_w = dict(tgt)
                last_target_w = dict(tgt)
        elif pend_idx == i and pend_w is not None:
            # Overnight mark-to-market
            ov_factors = {s: (opens_m[s][i] / closes_m[s][i - 1]) if (s in closes_m and math.isfinite(closes_m[s][i - 1]) and closes_m[s][i - 1] > 0) else 1.0 for s in cur_w}
            ov_mult = sum(cur_w[s] * ov_factors[s] for s in cur_w) + max(0.0, 1.0 - sum(cur_w.values()))
            eq *= ov_mult
            pre_w = {s: cur_w[s] * ov_factors[s] / ov_mult for s in cur_w} if ov_mult > 0 else {}
            all_k = set(pre_w) | set(pend_w)
            to = sum(abs(pend_w.get(k, 0.0) - pre_w.get(k, 0.0)) for k in all_k)
            if to > 1e-6:
                eq *= 1.0 - to * cost
                switches.append(
                    {
                        "date": dt,
                        "signal_date": full_cal[i - 1],
                        "from": _fmt_weights_list(pre_w),
                        "to": _fmt_weights_list(pend_w),
                        "turnover": round(to, 4),
                    }
                )
                cur_w = dict(pend_w)
            else:
                cur_w = pre_w
            last_target_w = dict(pend_w)
            id_mult = sum(cur_w[s] * (closes_m[s][i] / opens_m[s][i] if opens_m[s][i] > 0 else 1.0) for s in cur_w) + max(0.0, 1.0 - sum(cur_w.values()))
            eq *= id_mult
            cur_w = {s: cur_w[s] * (closes_m[s][i] / opens_m[s][i] if opens_m[s][i] > 0 else 1.0) / id_mult for s in cur_w} if id_mult > 0 else {}
            pend_idx = -1
            pend_w = None
        else:
            d_mult = sum(cur_w[s] * (closes_m[s][i] / closes_m[s][i - 1] if (math.isfinite(closes_m[s][i - 1]) and closes_m[s][i - 1] > 0) else 1.0) for s in cur_w) + max(0.0, 1.0 - sum(cur_w.values()))
            eq *= d_mult
            cur_w = {s: cur_w[s] * (closes_m[s][i] / closes_m[s][i - 1] if (math.isfinite(closes_m[s][i - 1]) and closes_m[s][i - 1] > 0) else 1.0) / d_mult for s in cur_w} if d_mult > 0 else {}

        nav_list.append(eq)
        out_dates.append(dt)

        # Only rebalance when the confirmed signal target changes, never due to natural drift.
        tgt = raw_weights[i]
        diff = sum(abs(tgt.get(k, 0.0) - last_target_w.get(k, 0.0)) for k in (set(tgt) | set(last_target_w)))
        if diff > rebalance_threshold and i + 1 < len(full_cal):
            pend_idx = i + 1
            pend_w = dict(tgt)

    nav_s = pd.Series(nav_list, index=out_dates)
    metrics_all = _metrics_from_nav(nav_s)
    # 1y window
    d_end = date.fromisoformat(out_dates[-1])
    d_1y = (d_end - timedelta(days=365)).isoformat()
    sub_1y = nav_s[nav_s.index >= d_1y]
    metrics_1y = _metrics_from_nav(sub_1y / sub_1y.iloc[0]) if len(sub_1y) >= 2 else metrics_all
    period_returns = _compute_period_returns(out_dates, nav_s.to_numpy(dtype=float))

    latest_tgt = raw_weights[-1]
    prev_tgt = raw_weights[-2] if len(raw_weights) >= 2 else latest_tgt
    changed_today = any(abs(latest_tgt.get(k, 0.0) - prev_tgt.get(k, 0.0)) > 0.01 for k in (set(latest_tgt) | set(prev_tgt)))
    daily_ret = float(nav_s.iloc[-1] / nav_s.iloc[-2] - 1.0) if len(nav_s) >= 2 else 0.0

    # Last actual symbol switch date
    last_sw_date = switches[-1]["date"] if switches else out_dates[0]

    return {
        **meta,
        "id": strategy_id,
        "latest_date": out_dates[-1],
        "latest_daily_return": round(daily_ret, 5),
        "changed_today": changed_today,
        "last_switch_date": last_sw_date,
        "current_weights": _fmt_weights_list(latest_tgt),
        "previous_weights": _fmt_weights_list(prev_tgt),
        "metrics_full": metrics_all,
        "metrics_1y": metrics_1y,
        "period_returns": period_returns,
        "recent_switches": list(reversed(switches[-80:])),
        "switch_total": len(switches),
        "curve": _downsample_curve(
            out_dates,
            {"nav": nav_s.to_numpy(dtype=float)},
            max_points=360,
            dense_tail_points=260,
            keep_dates=(({str(meta["release_date"])} if meta.get("release_date") else set()) | {str(s["date"]) for s in switches if s.get("date")}),
        ),
    }


def _fmt_weights_list(w: dict[str, float]) -> list[dict[str, Any]]:
    items = [
        {"symbol": sym, "code": sym[-6:] if len(sym) >= 6 and sym[-6:].isdigit() else sym, "name": ETF_NAMES.get(sym, sym), "weight": round(float(val), 4)}
        for sym, val in sorted(w.items(), key=lambda x: -x[1])
        if val >= 0.005
    ]
    return items


def _causal_bar_index(dates: list[str], dt: str) -> int:
    """Return latest bar index with trade_date <= dt, or -1 if no closed bar exists yet."""
    return bisect_right(dates, dt) - 1


def _make_hierarchical_fn(deprem_map: dict[str, float] | None) -> Callable:
    upper = ["USZJ159915", "USHJ518880", "USHJ513100", "USZJ159985"]
    lower = [
        "USZJ159915", "USZJ159949", "USHJ588000", "USHJ512480", "USHJ515880",
        "USHJ512690", "USHJ515030", "USHJ515220", "USHJ512800", "USZJ159928",
    ]
    def_sym = "USHJ511010"

    def _fn(bars, full_cal):
        sc: dict[str, np.ndarray] = {}
        for s in set(upper) | set(lower) | {def_sym}:
            if s not in bars:
                continue
            sd, _, closes = bars[s]
            if deprem_map and s == "USHJ513100":
                sc[s] = np.array([c / max(0.1, 1.0 + deprem_map.get(d, 0.0)) for d, c in zip(sd, closes, strict=True)], dtype=float)
            else:
                sc[s] = closes
        out = []
        last_w = {def_sym: 1.0}
        for dt in full_cal:
            up_scores: dict[str, float] = {}
            for s in upper:
                if s not in bars:
                    continue
                idx = _causal_bar_index(bars[s][0], dt)
                if idx < 25:
                    continue
                st = regression_r2_stats(sc[s][: idx + 1], window=25, time_weighted=True)
                if st is not None:
                    up_scores[s] = st.score
            if len(up_scores) < 3:
                out.append(dict(last_w))
                continue
            top_u, top_u_sc = max(up_scores.items(), key=lambda x: x[1])
            if top_u_sc <= 0.0:
                last_w = {def_sym: 1.0}
            elif top_u == "USZJ159915":
                lo_scores: dict[str, float] = {}
                for s in lower:
                    if s not in bars:
                        continue
                    idx = _causal_bar_index(bars[s][0], dt)
                    if idx < 25:
                        continue
                    raw_c = bars[s][2]
                    if raw_c[idx] / raw_c[idx - 5] - 1.0 >= 0.14:
                        continue
                    st = regression_r2_stats(sc[s][: idx + 1], window=20, time_weighted=True)
                    if st is not None and st.score > 0.0:
                        lo_scores[s] = st.score
                pick = max(lo_scores, key=lo_scores.get) if lo_scores else "USZJ159915"
                last_w = {pick: 1.0}
            else:
                last_w = {top_u: 1.0}
            out.append(dict(last_w))
        return out
    return _fn


def _make_r2_momentum_fn(pool: list[str], lookback: int, freq: str, abs_mom: bool, def_sym: str | None) -> Callable:
    def _fn(bars, full_cal):
        ends = _period_end_indices(full_cal, freq) if freq != "daily" else set(range(len(full_cal)))
        out = []
        last_w: dict[str, float] = {def_sym: 1.0} if def_sym else {}
        for i, dt in enumerate(full_cal):
            if i in ends or not last_w:
                scores: dict[str, float] = {}
                for s in pool:
                    if s not in bars:
                        continue
                    idx = _causal_bar_index(bars[s][0], dt)
                    if idx < lookback:
                        continue
                    st = regression_r2_stats(bars[s][2][: idx + 1], window=lookback, time_weighted=False)
                    if st is not None and (not abs_mom or st.score > 0.0):
                        scores[s] = st.score
                if scores:
                    pick = max(scores, key=scores.get)
                    last_w = {pick: 1.0}
                elif def_sym:
                    last_w = {def_sym: 1.0}
            out.append(dict(last_w))
        return out
    return _fn


def _make_b2_6_fn(pool: list[str], def_sym: str = "USHJ511010") -> Callable:
    fast = _make_r2_momentum_fn(pool, 25, "daily", True, def_sym)
    slow = _make_r2_momentum_fn(pool, 60, "weekly", True, def_sym)
    def _fn(bars, full_cal):
        wf = fast(bars, full_cal)
        ws = slow(bars, full_cal)
        out = []
        for a, b in zip(wf, ws, strict=True):
            comb: dict[str, float] = {}
            for k, v in a.items():
                comb[k] = comb.get(k, 0.0) + 0.5 * v
            for k, v in b.items():
                comb[k] = comb.get(k, 0.0) + 0.5 * v
            out.append(comb)
        return out
    return _fn


def _make_b2_5_fn() -> Callable:
    cn_pool = ["USZJ159915", "USHJ510300", "USHJ518880", "USHJ512800"]
    cn_core = _make_b2_6_fn(cn_pool, "USHJ511010")
    pairs = [("QQQ", "TQQQ", 0.25), ("SOXX", "SOXL", 0.32)]
    us_def = ["TLT", "BIL"]

    def _fn(bars, full_cal):
        wc = cn_core(bars, full_cal)
        ends = _period_end_indices(full_cal, "weekly")
        us_pick = "TLT"
        out = []
        for i, dt in enumerate(full_cal):
            if i in ends:
                passed: list[tuple[float, str]] = []
                for native, lev, vol_cap in pairs:
                    if native not in bars or lev not in bars:
                        continue
                    idx = _causal_bar_index(bars[native][0], dt)
                    if idx < 200 or _causal_bar_index(bars[lev][0], dt) < 0:
                        continue
                    c = bars[native][2]
                    sma200 = float(np.mean(c[idx - 199 : idx + 1]))
                    rets = c[idx - 19 : idx + 1] / c[idx - 20 : idx] - 1.0
                    vol20 = float(np.std(rets, ddof=1) * math.sqrt(252))
                    if c[idx] > sma200 and vol20 < vol_cap:
                        r63 = float(c[idx] / c[idx - 63] - 1.0)
                        passed.append((r63, lev))
                if passed:
                    passed.sort(reverse=True)
                    us_pick = passed[0][1]
                else:
                    best_d = (-1e9, "BIL")
                    for ds in us_def:
                        if ds in bars:
                            idx = _causal_bar_index(bars[ds][0], dt)
                            if idx >= 60:
                                r60 = float(bars[ds][2][idx] / bars[ds][2][idx - 60] - 1.0)
                                if r60 > best_d[0]:
                                    best_d = (r60, ds)
                    us_pick = best_d[1]
            comb = {k: 0.65 * v for k, v in wc[i].items()}
            comb[us_pick] = comb.get(us_pick, 0.0) + 0.35
            out.append(comb)
        return out
    return _fn


def _make_paa_fn() -> Callable:
    off = ["USHJ510050", "USHJ510300", "USZJ159915", "USHJ513100", "SPY", "QQQ", "USHJ512400", "USHJ515030", "USHJ512660", "USHJ515170"]
    defn = ["USHJ511010", "USHJ518880"]
    threshold = 5
    top_n = 6

    def _fn(bars, full_cal):
        ends = _period_end_indices(full_cal, "monthly")
        last_w: dict[str, float] = {"USHJ511010": 1.0}
        out = []
        for i, dt in enumerate(full_cal):
            if i in ends:
                off_sc: dict[str, float] = {}
                for s in off:
                    if s in bars:
                        idx = _causal_bar_index(bars[s][0], dt)
                        if idx >= 251:
                            c = bars[s][2]
                            sma = float(np.mean(c[idx - 251 : idx + 1]))
                            if sma > 0:
                                off_sc[s] = float(c[idx] / sma - 1.0)
                def_sc: dict[str, float] = {}
                for s in defn:
                    if s in bars:
                        idx = _causal_bar_index(bars[s][0], dt)
                        if idx >= 251:
                            c = bars[s][2]
                            sma = float(np.mean(c[idx - 251 : idx + 1]))
                            if sma > 0:
                                def_sc[s] = float(c[idx] / sma - 1.0)
                if off_sc:
                    bad = sum(v <= 0.0 for v in off_sc.values())
                    cash_frac = min(1.0, bad / threshold)
                    risk_slots = max(0, top_n - round(cash_frac * top_n))
                    sel = [k for k, v in sorted(off_sc.items(), key=lambda x: -x[1]) if v > 0.0][:risk_slots]
                    w: dict[str, float] = {s: 1.0 / top_n for s in sel}
                    used_frac = sum(w.values())
                    def_frac = max(0.0, 1.0 - used_frac)
                    if def_frac > 0 and def_sc:
                        bd = max(def_sc, key=def_sc.get)
                        w[bd] = w.get(bd, 0.0) + def_frac
                    last_w = w
            out.append(dict(last_w))
        return out
    return _fn


def build_qdii_monitor(
    client: httpx.Client,
    ths_cn_snaps: dict[str, dict[str, Any]],
    *,
    now_bj: datetime,
    api_key: str,
) -> dict[str, Any] | None:
    """Build live QDII ETF premium & subscription quota monitor (fail-soft)."""
    if not api_key:
        return None
    symbols = [s for s, _, _ in QDII_MONITOR_ETFS]
    try:
        nav_snaps = hithink_fetch_nav_snapshot(client, symbols, api_key=api_key)
    except Exception as exc:  # noqa: BLE001
        print(f"[update_snapshot] WARN: QDII nav-snapshot skipped ({type(exc).__name__})", flush=True)
        return None

    missing_px_syms = [s for s in symbols if s not in ths_cn_snaps]
    extra_snaps: dict[str, dict[str, Any]] = {}
    if missing_px_syms:
        try:
            extra_snaps = hithink_fetch_etf_snapshot(client, missing_px_syms, api_key=api_key)
        except Exception as exc:  # noqa: BLE001
            print(f"[update_snapshot] WARN: QDII price snapshot skipped ({type(exc).__name__})", flush=True)

    quota_summary: list[dict[str, Any]] = []
    try:
        quota_summary = hithink_fetch_qdii_quota_summary(client, ("nazhi100",), api_key=api_key)
    except Exception as exc:  # noqa: BLE001
        print(f"[update_snapshot] WARN: QDII quota summary skipped ({type(exc).__name__})", flush=True)

    items: list[dict[str, Any]] = []
    for sym, code, name in QDII_MONITOR_ETFS:
        px_info = ths_cn_snaps.get(sym) or extra_snaps.get(sym)
        nav_info = nav_snaps.get(sym)
        if not px_info or not nav_info:
            continue
        close_px = float(px_info.get("close") or 0.0)
        unit_nav = float(nav_info.get("unit_nav") or 0.0)
        if close_px <= 0.0 or unit_nav <= 0.0:
            continue
        prem = round(close_px / unit_nav - 1.0, 5)
        status = "high" if prem >= 0.05 else ("warn" if prem >= 0.03 else "normal")
        items.append(
            {
                "symbol": sym,
                "code": code,
                "name": name,
                "trade_date": str(px_info.get("trade_date") or ""),
                "close": round(close_px, 4),
                "nav_date": str(nav_info.get("nav_date") or ""),
                "unit_nav": round(unit_nav, 4),
                "premium_pct": prem,
                "status": status,
            }
        )
    if not items:
        return None
    return {
        "as_of": now_bj.date().isoformat(),
        "source": HITHINK_SOURCE_NAME,
        "items": items,
        "quota_summary": quota_summary,
    }


def _can_append_ths_snapshot(tdf: pd.DataFrame, snap: dict[str, Any]) -> tuple[bool, str]:
    """Validate post-close THS snapshot before appending onto adjusted history."""
    if tdf.empty:
        return False, "empty_history"
    s_dt = str(snap.get("trade_date") or "")
    last_dt = str(tdf["trade_date"].iloc[-1])
    if not s_dt or s_dt <= last_dt:
        return False, "not_newer"
    try:
        op = float(snap.get("open") or 0.0)
        cl = float(snap.get("close") or 0.0)
        hi = float(snap.get("high") or 0.0)
        lo = float(snap.get("low") or 0.0)
        prev_c = float(snap.get("prev_close") or 0.0)
        vol = float(snap.get("volume") or 0.0)
        last_c = float(tdf["close"].iloc[-1])
    except (TypeError, ValueError):
        return False, "invalid_numeric"
    if not all(math.isfinite(x) for x in (op, cl, hi, lo, prev_c, vol, last_c)):
        return False, "non_finite"
    if op <= 0.0 or cl <= 0.0 or hi <= 0.0 or lo <= 0.0 or last_c <= 0.0:
        return False, "non_positive_price"
    if vol <= 0.0:
        return False, "zero_volume"
    if prev_c <= 0.0 or abs(prev_c / last_c - 1.0) > 0.002:
        return False, "prev_close_mismatch"
    if abs(cl / last_c - 1.0) > 0.15:
        return False, "move_exceeds_15pct"
    return True, "ok"


def build_snapshot(client: httpx.Client) -> dict[str, Any]:
    now_bj = datetime.now(UTC).astimezone(BEIJING_TZ)
    end_iso = now_bj.strftime("%Y-%m-%d")
    end_compact = now_bj.strftime("%Y%m%d")

    # 1. Official CNIndex total-return + price indices
    idx_g_tr = fetch_cnindex(client, "480080", end_iso)
    idx_v_tr = fetch_cnindex(client, "480081", end_iso)
    idx_g_px = fetch_cnindex(client, "980080", end_iso)
    idx_v_px = fetch_cnindex(client, "980081", end_iso)

    # 2. CN ETFs: Official Tonghuashun Financial-API primary when HITHINK_FINANCE_API_KEY is set,
    #    with automatic EastMoney/Tencent fallback and pre-5y history stitching.
    fetch_state: dict[str, Any] = {"em_down": False, "em_fails": 0}
    qt_info: dict[str, dict[str, Any]] = {}
    cn_dfs: dict[str, pd.DataFrame] = {}
    cn_unadj_dfs: dict[str, pd.DataFrame] = {}
    cn_unadj_fallback: set[str] = set()
    ths_key = hithink_get_api_key()
    ths_cn_dfs: dict[str, pd.DataFrame] = {}
    ths_cn_snaps: dict[str, dict[str, Any]] = {}
    ths_nav_513100: dict[str, float] = {}
    trading_days: list[str] = []
    ths_error = ""
    ths_snap_error = ""
    ths_snap_skipped: dict[str, str] = {}
    cn_etf_fallbacks: list[str] = []
    pre5y_backfill_failures: dict[str, str] = {}
    pre5y_stitch_warnings: dict[str, str] = {}
    t2_prem_513100_skipped: str | None = None

    if ths_key:
        try:
            trading_days = hithink_fetch_trading_days(
                client,
                start=now_bj.date() - timedelta(days=30),
                end=now_bj.date() + timedelta(days=120),
                api_key=ths_key,
            )
            print(f"[update_snapshot] Hithink official trading calendar: {len(trading_days)} days", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[update_snapshot] WARN: Hithink trading calendar fallback ({type(exc).__name__})", flush=True)
        try:
            ths_start = now_bj.date() - timedelta(days=365 * 5 - 5)
            ths_cn_dfs = hithink_fetch_etf_batch(client, list(FOCUS_CN_SECIDS.keys()), start=ths_start, end=now_bj.date(), api_key=ths_key)
            print(f"[update_snapshot] Hithink Financial-API fetched {len(ths_cn_dfs)}/{len(FOCUS_CN_SECIDS)} CN ETFs", flush=True)
        except Exception as exc:  # noqa: BLE001
            ths_error = str(exc)[:180]
            print(f"[update_snapshot] WARN: Hithink Financial-API batch failed, falling back ({ths_error})", flush=True)
            ths_cn_dfs = {}
        try:
            ths_cn_snaps = hithink_fetch_etf_snapshot(
                client,
                list(dict.fromkeys((*FOCUS_CN_SECIDS.keys(), *SPOT_ONLY_CN_SECIDS.keys()))),
                api_key=ths_key,
            )
        except Exception as exc:  # noqa: BLE001
            ths_snap_error = str(exc)[:180]
            print(f"[update_snapshot] WARN: Hithink snapshot failed ({ths_snap_error}); keeping batch histories", flush=True)
            ths_cn_snaps = {}
        # Only append/verify snapshot bar after CN market close (15:05 CST).
        if ths_cn_snaps and (now_bj.hour, now_bj.minute) >= (15, 5):
            for sym, snap in ths_cn_snaps.items():
                if sym not in ths_cn_dfs:
                    continue
                tdf = ths_cn_dfs[sym]
                s_dt = str(snap.get("trade_date") or "")
                last_dt = str(tdf["trade_date"].iloc[-1]) if not tdf.empty else ""
                if not s_dt or s_dt <= last_dt:
                    continue
                ok, reason = _can_append_ths_snapshot(tdf, snap)
                if not ok:
                    ths_snap_skipped[sym] = reason
                    print(f"[update_snapshot] WARN: skipping THS snapshot append for {sym} ({reason})", flush=True)
                    continue
                new_row = pd.DataFrame([{
                    "trade_date": s_dt,
                    "open": float(snap["open"]),
                    "close": float(snap["close"]),
                    "high": float(snap["high"]),
                    "low": float(snap["low"]),
                }])
                ths_cn_dfs[sym] = pd.concat([tdf, new_row], ignore_index=True)
        try:
            ths_nav_513100 = hithink_fetch_unit_nav(client, "USHJ513100", range_="fyear", api_key=ths_key)
        except Exception as exc:  # noqa: BLE001
            print(f"[update_snapshot] WARN: Hithink 513100 NAV fallback ({type(exc).__name__})", flush=True)

    for sym, secid in FOCUS_CN_SECIDS.items():
        if sym in {"USZJ159259", "USZJ159263"}:
            beg = "20250101"
        elif sym in {"USHJ511010", "USHJ518880", "USHJ513100"}:
            beg = "20130101"
        else:
            beg = "20180101"
        tdf = ths_cn_dfs.get(sym)
        if tdf is not None and not tdf.empty:
            tdf = _filter_closed_bars(tdf, "CN")
            # For newer ETFs (159259/159263), THS already covers 100% of listing history.
            # For defensive legs (511010/518880/513100), require history back to 2013 for 14y index_basis.
            full_enough = (
                sym in {"USZJ159259", "USZJ159263"}
                or (
                    str(tdf["trade_date"].iloc[0]) <= "2013-08-01"
                    if sym in {"USHJ511010", "USHJ518880", "USHJ513100"}
                    else str(tdf["trade_date"].iloc[0]) <= "2020-01-10"
                )
            )
            if full_enough:
                cn_dfs[sym] = tdf
            else:
                try:
                    fb_df = fetch_cn_etf(client, sym, secid, fqt=2, beg_compact=beg, end_compact=end_compact, state=fetch_state, qt_info=qt_info)
                    s_diag: dict[str, str] = {}
                    stitched = stitch_recent_series(fb_df, tdf, diag=s_diag)
                    st_status = s_diag.get("status", "")
                    if st_status and st_status != "stitched":
                        pre5y_stitch_warnings[sym] = st_status
                        print(f"[update_snapshot] WARN: pre-5y stitch for {sym} returned {st_status}", flush=True)
                    cn_dfs[sym] = stitched
                except Exception as exc:  # noqa: BLE001
                    pre5y_backfill_failures[sym] = type(exc).__name__
                    print(f"[update_snapshot] WARN: pre-5y backfill failed for {sym} ({type(exc).__name__})", flush=True)
                    cn_dfs[sym] = tdf
            validate_ohlc(cn_dfs[sym], sym)
        else:
            cn_etf_fallbacks.append(sym)
            cn_dfs[sym] = fetch_cn_etf(
                client,
                sym,
                secid,
                fqt=2,
                beg_compact=beg,
                end_compact=end_compact,
                state=fetch_state,
                qt_info=qt_info,
            )

    # Unadjusted quotes for 159259 / 159263 (local 100-lot calculator) & 513100 (V3_3 T-2 de-prem)
    def _unadj_from_snap_or_fetch(sym_u: str, secid_u: str, beg_u: str, *, prefer_snap: bool = False) -> pd.DataFrame:
        snap_u = ths_cn_snaps.get(sym_u)
        if prefer_snap and snap_u and snap_u.get("trade_date") and float(snap_u.get("close") or 0.0) > 0.0:
            return pd.DataFrame([{
                "trade_date": str(snap_u["trade_date"]),
                "open": float(snap_u["open"]),
                "close": float(snap_u["close"]),
                "high": float(snap_u["high"]),
                "low": float(snap_u["low"]),
            }])
        try:
            return fetch_cn_etf(
                client, sym_u, secid_u, fqt=0, beg_compact=beg_u, end_compact=end_compact, state=fetch_state, qt_info=qt_info
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[update_snapshot] WARN: unadjusted fetch failed for {sym_u} ({type(exc).__name__}); using THS fallback", flush=True)
            cn_unadj_fallback.add(sym_u)
            if snap_u and snap_u.get("trade_date") and float(snap_u.get("close") or 0.0) > 0.0 and prefer_snap:
                return pd.DataFrame([{
                    "trade_date": str(snap_u["trade_date"]),
                    "open": float(snap_u["open"]),
                    "close": float(snap_u["close"]),
                    "high": float(snap_u["high"]),
                    "low": float(snap_u["low"]),
                }])
            return cn_dfs[sym_u].copy()

    etf_g_unadj = _unadj_from_snap_or_fetch("USZJ159259", "0.159259", "20250101", prefer_snap=(now_bj.hour, now_bj.minute) >= (15, 5))
    etf_v_unadj = _unadj_from_snap_or_fetch("USZJ159263", "0.159263", "20250101", prefer_snap=(now_bj.hour, now_bj.minute) >= (15, 5))
    etf_513100_unadj = _unadj_from_snap_or_fetch("USHJ513100", "1.513100", "20180101", prefer_snap=False)
    # Apply latest official THS snapshot price to unadjusted spot series when newer post-close.
    if (now_bj.hour, now_bj.minute) >= (15, 5):
        for sym_u, df_u in (("USZJ159259", etf_g_unadj), ("USZJ159263", etf_v_unadj), ("USHJ513100", etf_513100_unadj)):
            snap = ths_cn_snaps.get(sym_u)
            if snap and str(snap.get("trade_date") or "") == str(df_u["trade_date"].iloc[-1]):
                df_u.loc[df_u.index[-1], "close"] = float(snap["close"])
            elif snap and str(snap.get("trade_date") or "") > str(df_u["trade_date"].iloc[-1]):
                df_u.loc[len(df_u)] = {
                    "trade_date": str(snap["trade_date"]),
                    "open": float(snap["open"]),
                    "close": float(snap["close"]),
                    "high": float(snap["high"]),
                    "low": float(snap["low"]),
                }
                df_u.reset_index(drop=True, inplace=True)

    # Recent unadjusted quotes (last 45 days) for all remaining CN ETFs (order/lot calculator)
    cn_unadj_dfs = {
        "USZJ159259": etf_g_unadj,
        "USZJ159263": etf_v_unadj,
        "USHJ513100": etf_513100_unadj,
    }
    beg_spot = (now_bj - timedelta(days=45)).strftime("%Y%m%d")
    for sym, secid in FOCUS_CN_SECIDS.items():
        if sym in cn_unadj_dfs:
            continue
        snap = ths_cn_snaps.get(sym)
        if snap and (now_bj.hour, now_bj.minute) >= (15, 5) and snap.get("trade_date"):
            cn_unadj_dfs[sym] = pd.DataFrame([{
                "trade_date": str(snap["trade_date"]),
                "open": float(snap["open"]),
                "close": float(snap["close"]),
                "high": float(snap["high"]),
                "low": float(snap["low"]),
            }])
            continue
        try:
            cn_unadj_dfs[sym] = fetch_cn_etf(
                client,
                sym,
                secid,
                fqt=0,
                beg_compact=beg_spot,
                end_compact=end_compact,
                state=fetch_state,
                qt_info=qt_info,
            )
        except Exception:  # noqa: BLE001
            cn_unadj_dfs[sym] = cn_dfs[sym]
            cn_unadj_fallback.add(sym)

    # Best-effort unadjusted spot quotes ONLY (never enter cn_dfs or align_cn_hfq_completeness)
    spot_fetch_state = dict(fetch_state)
    for sym, secid in SPOT_ONLY_CN_SECIDS.items():
        if sym in cn_unadj_dfs:
            continue
        snap = ths_cn_snaps.get(sym)
        if snap and (now_bj.hour, now_bj.minute) >= (15, 5) and snap.get("trade_date") and float(snap.get("close") or 0.0) > 0.0:
            cn_unadj_dfs[sym] = pd.DataFrame([{
                "trade_date": str(snap["trade_date"]),
                "open": float(snap["open"]),
                "close": float(snap["close"]),
                "high": float(snap["high"]),
                "low": float(snap["low"]),
            }])
            continue
        try:
            cn_unadj_dfs[sym] = fetch_cn_etf(
                client,
                sym,
                secid,
                fqt=0,
                beg_compact=beg_spot,
                end_compact=end_compact,
                state=spot_fetch_state,
                qt_info=None,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[update_snapshot] WARN: spot-only fetch failed for {sym} ({type(exc).__name__}); skipping", flush=True)

    # Atomic completeness gate: bridge safe 1-day hfqday lag and lock ALL 21 CN ETFs to one date.
    cn_dfs, common_cn_date, hfq_tail_extended = align_cn_hfq_completeness(cn_dfs, cn_unadj_dfs, qt_info=qt_info)
    nav_513100 = fetch_513100_nav_map(client)
    nav_513100_source = "eastmoney_pingzhongdata"
    if ths_nav_513100:
        # Merge official THS unit NAV on top of historical EastMoney NAV (covering pre-5y dates).
        nav_513100 = {**nav_513100, **ths_nav_513100}
        nav_513100_source = f"{HITHINK_SOURCE_NAME}+eastmoney_pingzhongdata"
    if "USHJ513100" in cn_unadj_fallback:
        t2_prem_513100_skipped = "unadj_fallback"
        print("[update_snapshot] WARN: skipping V3_3 T-2 de-prem because USHJ513100 fell back to adjusted bars", flush=True)
        t2_prem_513100 = {}
    else:
        t2_prem_513100 = _causal_t2_prem_map(etf_513100_unadj, nav_513100)
    qdii_monitor = build_qdii_monitor(client, ths_cn_snaps, now_bj=now_bj, api_key=ths_key)

    # 3. Public Yahoo Finance US ETFs (for B2_5 / B2_4 / PAA) + USD/CNY reference rate
    us_dfs: dict[str, pd.DataFrame] = {}
    us_errors: dict[str, str] = {}
    for sym in US_SYMBOLS:
        try:
            us_dfs[sym] = fetch_yahoo(client, sym)
        except Exception as exc:  # noqa: BLE001
            us_errors[sym] = type(exc).__name__
    fx_max_date = max(
        (str(df["trade_date"].iloc[-1]) for df in us_dfs.values() if df is not None and not df.empty),
        default=end_iso,
    )
    fx_usdcny = fetch_usdcny_spot(client, max_date=fx_max_date)
    spot_prices = build_spot_prices(cn_unadj_dfs, cn_dfs, us_dfs, adjusted_fallback_symbols=cn_unadj_fallback)

    # 4. Run GV100 on BOTH ETF basis (primary default) & Index basis (supplementary ref)
    etf_basis = run_gv100_basis(
        cn_dfs["USZJ159259"],
        cn_dfs["USZJ159263"],
        basis_id="etf_basis",
        g_code="159259",
        v_code="159263",
        g_label="成长100 ETF",
        v_label="价值100 ETF",
        cost_bps=8.0,
        trading_days=trading_days,
        bond_df=cn_dfs["USHJ511010"],
        gold_df=cn_dfs["USHJ518880"],
        ndx_df=cn_dfs["USHJ513100"],
    )
    index_basis = run_gv100_basis(
        idx_g_tr,
        idx_v_tr,
        basis_id="index_basis",
        g_code="480080",
        v_code="480081",
        g_label="成长100R 指数",
        v_label="价值100R 指数",
        cost_bps=8.0,
        trading_days=trading_days,
        bond_df=cn_dfs["USHJ511010"],
        gold_df=cn_dfs["USHJ518880"],
        ndx_df=cn_dfs["USHJ513100"],
    )

    # 5. Market regime & tracking diagnostics
    merged_idx = idx_g_tr[["trade_date", "close"]].merge(
        idx_v_tr[["trade_date", "close"]], on="trade_date", suffixes=("_g", "_v")
    ).sort_values("trade_date").reset_index(drop=True)
    ratio_s = merged_idx["close_g"] / merged_idx["close_v"]
    cur_ratio = float(ratio_s.iloc[-1])
    ratio_pctile = float((ratio_s <= cur_ratio).mean())
    rg = merged_idx["close_g"].pct_change()
    rv = merged_idx["close_v"].pct_change()
    roll252 = rg.rolling(252).corr(rv).dropna()
    post_mask = merged_idx["trade_date"] >= "2024-10-29"
    post_corr = float(rg[post_mask].corr(rv[post_mask])) if post_mask.sum() > 10 else 0.0

    def _track(etf_df: pd.DataFrame, tr_df: pd.DataFrame, px_df: pd.DataFrame, code: str) -> dict[str, Any]:
        m = etf_df[["trade_date", "close"]].merge(
            tr_df[["trade_date", "close"]].rename(columns={"close": "tr"}), on="trade_date"
        ).merge(px_df[["trade_date", "close"]].rename(columns={"close": "px"}), on="trade_date").sort_values("trade_date")
        re_ = m["close"].pct_change().dropna()
        rt_ = m["tr"].pct_change().dropna()
        te = float((re_ - rt_).std(ddof=1) * math.sqrt(252)) if len(re_) > 2 else 0.0
        return {
            "code": code,
            "start_date": str(m["trade_date"].iloc[0]),
            "end_date": str(m["trade_date"].iloc[-1]),
            "etf_cum": round(float(m["close"].iloc[-1] / m["close"].iloc[0] - 1.0), 5),
            "tr_cum": round(float(m["tr"].iloc[-1] / m["tr"].iloc[0] - 1.0), 5),
            "px_cum": round(float(m["px"].iloc[-1] / m["px"].iloc[0] - 1.0), 5),
            "cum_gap_vs_tr": round(float((m["close"].iloc[-1] / m["close"].iloc[0]) - (m["tr"].iloc[-1] / m["tr"].iloc[0])), 5),
            "ann_tracking_error": round(te, 5),
            "daily_corr": round(float(re_.corr(rt_)), 4) if len(re_) > 2 else 0.0,
        }

    # 6. Focus 7 strategies
    all_bars = _to_bars_dict({**cn_dfs, **us_dfs})
    focus_specs = [
        ("V3_3", {"priority": 1, "tag": "纯境内主攻冠军", "title": "境内宏观与行业轮动·T-2去溢价版", "summary": "两层轮动（25日宏观选强+20日科技行业），纳指513100严格T-2因果去溢价", "market_type": "CN", "release_date": "2026-12-11"},
         ["USZJ159915", "USHJ518880", "USHJ513100", "USZJ159985", "USZJ159949", "USHJ588000", "USHJ512480", "USHJ515880", "USHJ512690", "USHJ515030", "USHJ515220", "USHJ512800", "USZJ159928", "USHJ511010"],
         _make_hierarchical_fn(t2_prem_513100), True),
        ("M5_1", {"priority": 2, "tag": "纯境内两层轮动", "title": "境内宏观与高弹性行业两层轮动", "summary": "与V3_3同构两层轮动（未启用纳指T-2去溢价），用于实盘对照", "market_type": "CN", "release_date": "2026-12-11"},
         ["USZJ159915", "USHJ518880", "USHJ513100", "USZJ159985", "USZJ159949", "USHJ588000", "USHJ512480", "USHJ515880", "USHJ512690", "USHJ515030", "USHJ515220", "USHJ512800", "USZJ159928", "USHJ511010"],
         _make_hierarchical_fn(None), True),
        ("B2_6", {"priority": 3, "tag": "A股双周期稳健", "title": "纯A股五资产双周期分散轮动", "summary": "50%快25日+50%慢60日回归动量，零汇率滞后、弱市切国债", "market_type": "CN", "release_date": "2026-12-05"},
         ["USZJ159915", "USHJ510300", "USHJ518880", "USHJ512800", "USHJ511010"],
         _make_b2_6_fn(["USZJ159915", "USHJ510300", "USHJ518880", "USHJ512800", "USHJ511010"]), True),
        ("B2_5", {"priority": 4, "tag": "跨境高收益主攻", "title": "200日趋势控波双引擎（35%美股+65%A股）", "summary": "65%纯A股核心+35%美股200日均线控波卫星（含TQQQ/SOXL条件切换）", "market_type": "US+CN", "release_date": "2026-12-05"},
         ["QQQ", "TQQQ", "SOXX", "SOXL", "TLT", "BIL", "USZJ159915", "USHJ510300", "USHJ518880", "USHJ512800", "USHJ511010"],
         _make_b2_5_fn(), False),
        ("B2_4", {"priority": 5, "tag": "无杠杆宏观参照", "title": "全球六大类无杠杆宏观轮动", "summary": "创业板/标普500/黄金/商品/美债/国债每日25日回归轮动，弱市切国债", "market_type": "US+CN", "release_date": "2026-12-05"},
         ["USZJ159915", "SPY", "USHJ518880", "DBC", "TLT", "USHJ511010"],
         _make_r2_momentum_fn(["USZJ159915", "SPY", "USHJ518880", "DBC", "TLT", "USHJ511010"], 25, "daily", True, "USHJ511010"), False),
        ("PAA", {"priority": 6, "tag": "熊市防守底仓", "title": "半数下跌避险轮动（PAA）", "summary": "10只进攻资产跌破252日均线过半即切国债/黄金防守（月度）", "market_type": "US+CN", "release_date": "2026-08-30"},
         ["USHJ510050", "USHJ510300", "USZJ159915", "USHJ513100", "SPY", "QQQ", "USHJ512400", "USHJ515030", "USHJ512660", "USHJ515170", "USHJ511010", "USHJ518880"],
         _make_paa_fn(), False),
        ("REF25", {"priority": 7, "tag": "A股日频对照", "title": "四大类25日强势轮动（严格版）", "summary": "沪深300/创业板/纳指/黄金，每日25日回归斜率×R²选最强Top1", "market_type": "CN", "release_date": "2026-09-15"},
         ["USZJ159915", "USHJ518880", "USHJ510300", "USHJ513100"],
         _make_r2_momentum_fn(["USZJ159915", "USHJ518880", "USHJ510300", "USHJ513100"], 25, "daily", False, None), True),
    ]

    focus_results: list[dict[str, Any]] = []
    for fid, meta, uni, fn, required in focus_specs:
        if any(s not in all_bars for s in uni):
            if required:
                raise RuntimeError(f"Required CN Focus strategy {fid} missing symbols: {[s for s in uni if s not in all_bars]}")
            continue
        focus_results.append(_simulate_focus(fid, meta, all_bars, uni, fn, start_date="2020-01-02"))

    # Agreement badge between ETF live basis & TR index reference
    signals_match = etf_basis["live_signal"]["current_side"] == index_basis["live_signal"]["current_side"]

    cn_etf_source = (
        HITHINK_SOURCE_NAME
        if (ths_cn_dfs and not cn_etf_fallbacks)
        else (
            f"{HITHINK_SOURCE_NAME}+{'tencent_fqkline' if fetch_state['em_down'] else 'eastmoney_push2his'}"
            if ths_cn_dfs
            else ("tencent_fqkline" if fetch_state["em_down"] else "eastmoney_push2his")
        )
    )
    snapshot: dict[str, Any] = {
        "meta": {
            "generated_at": now_bj.isoformat(),
            "latest_trade_date": etf_basis["latest_date"],
            "index_latest_date": index_basis["latest_date"],
            "common_cn_date": common_cn_date,
            "hfq_tail_extended": hfq_tail_extended,
            "sources": ["cnindex_official", cn_etf_source, "yahoo_finance"],
            "data_sources": {
                "cn_etf": cn_etf_source,
                "cn_etf_ths_count": len(ths_cn_dfs),
                "cn_etf_fallbacks": sorted(cn_etf_fallbacks),
                "cn_etf_ths_error": ths_error or None,
                "cn_etf_ths_snap_error": ths_snap_error or None,
                "cn_etf_ths_snap_skipped": ths_snap_skipped or None,
                "cn_etf_backfill_failures": pre5y_backfill_failures or None,
                "cn_etf_stitch_warnings": pre5y_stitch_warnings or None,
                "defensive_start_dates": {
                    sym: (str(cn_dfs[sym]["trade_date"].iloc[0]) if sym in cn_dfs and not cn_dfs[sym].empty else "")
                    for sym in ("USHJ511010", "USHJ518880", "USHJ513100")
                },
                "t2_prem_513100_skipped": t2_prem_513100_skipped,
                "cn_index": "cnindex_official",
                "us_etf": "yahoo_finance",
                "nav_513100": nav_513100_source,
                "calendar_source": HITHINK_SOURCE_NAME if trading_days else "weekday_heuristic",
            },
            "signal_rule_version": "gv100-public-v1",
            "default_basis": "etf_basis",
            "qdii_deprem_days": len(t2_prem_513100),
            "us_fetch_errors": us_errors,
            "focus_count": len(focus_results),
        },
        "signal_alignment": {
            "etf_side": etf_basis["live_signal"]["current_side"],
            "index_side": index_basis["live_signal"]["current_side"],
            "aligned": signals_match,
        },
        "etf_spot_prices": {
            "159259": {"date": str(etf_g_unadj["trade_date"].iloc[-1]), "close": round(float(etf_g_unadj["close"].iloc[-1]), 4), "name": "成长ETF易方达"},
            "159263": {"date": str(etf_v_unadj["trade_date"].iloc[-1]), "close": round(float(etf_v_unadj["close"].iloc[-1]), 4), "name": "价值ETF易方达"},
        },
        "spot_prices": spot_prices,
        "fx_usdcny": fx_usdcny,
        "qdii_monitor": qdii_monitor,
        "gv100": {
            "etf_basis": etf_basis,
            "index_basis": index_basis,
        },
        "market_regime": {
            "gv_ratio": round(cur_ratio, 4),
            "gv_ratio_min": round(float(ratio_s.min()), 4),
            "gv_ratio_max": round(float(ratio_s.max()), 4),
            "gv_ratio_percentile": round(ratio_pctile, 4),
            "rolling_252d_corr": round(float(roll252.iloc[-1]), 4) if len(roll252) else 0.0,
            "daily_corr_14y": round(float(rg.corr(rv)), 4),
            "daily_corr_post_rev": round(post_corr, 4),
            "etf_tracking": {
                "159259": _track(cn_dfs["USZJ159259"], idx_g_tr, idx_g_px, "159259"),
                "159263": _track(cn_dfs["USZJ159263"], idx_v_tr, idx_v_px, "159263"),
            },
        },
        "focus_strategies": focus_results,
    }
    return snapshot


def _validate_signal_weights(sig: dict[str, Any], label: str) -> None:
    for wk in ("current_weights", "previous_weights"):
        items = sig.get(wk)
        if not isinstance(items, list) or not items:
            raise RuntimeError(f"Refusing to write snapshot: {label}.{wk} missing or empty")
        total = 0.0
        for it in items:
            if not isinstance(it, dict) or "weight" not in it:
                raise RuntimeError(f"Refusing to write snapshot: {label}.{wk} contains invalid entry")
            w = float(it.get("weight"))
            if not math.isfinite(w) or w < 0.0:
                raise RuntimeError(f"Refusing to write snapshot: {label}.{wk} has invalid weight {w!r}")
            total += w
        if abs(total - 1.0) > 0.02:
            raise RuntimeError(f"Refusing to write snapshot: {label}.{wk} weights sum to {total:.4f} (expected ~1.0)")


def write_snapshot_atomic(snapshot: dict[str, Any], target_path: Path = OUTPUT_PATH) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    new_meta = snapshot.get("meta") or {}
    new_dt = str(new_meta.get("latest_trade_date") or "").strip()
    if not new_dt:
        raise RuntimeError("Refusing to write snapshot with empty meta.latest_trade_date")

    if "focus_strategies" in snapshot or "focus_count" in new_meta:
        focus_list = snapshot.get("focus_strategies")
        if not isinstance(focus_list, list):
            raise RuntimeError("Refusing to write snapshot: focus_strategies must be a list")
        if "focus_count" in new_meta and len(focus_list) != int(new_meta["focus_count"]):
            raise RuntimeError(
                f"Refusing to write snapshot: len(focus_strategies)={len(focus_list)} != meta.focus_count={new_meta['focus_count']}"
            )

    gv100 = snapshot.get("gv100")
    if isinstance(gv100, dict):
        new_idx_dt = str(new_meta.get("index_latest_date") or "").strip()
        new_cn_dt = str(new_meta.get("common_cn_date") or "").strip()
        if not new_idx_dt or not new_cn_dt:
            raise RuntimeError("Refusing to write snapshot with empty index_latest_date or common_cn_date")
        for basis_name in ("etf_basis", "index_basis"):
            basis = gv100.get(basis_name)
            if not isinstance(basis, dict) or not basis:
                raise RuntimeError(f"Refusing to write snapshot: missing gv100.{basis_name}")
            for sig_key in ("live_signal", "a3_live_signal", "f5_live_signal", "f3_live_signal"):
                sig_obj = basis.get(sig_key)
                if not isinstance(sig_obj, dict) or not sig_obj:
                    raise RuntimeError(f"Refusing to write snapshot: missing gv100.{basis_name}.{sig_key}")
            _validate_signal_weights(basis["f5_live_signal"], f"{basis_name}.f5_live_signal")
            _validate_signal_weights(basis["f3_live_signal"], f"{basis_name}.f3_live_signal")
        idx_start = str(((gv100["index_basis"].get("windows") or {}).get("full") or {}).get("start_date") or "")
        def_starts = (new_meta.get("data_sources") or {}).get("defensive_start_dates")
        if idx_start and idx_start <= "2013-08-01" and isinstance(def_starts, dict):
            for sym in ("USHJ511010", "USHJ518880", "USHJ513100"):
                s_dt = str(def_starts.get(sym) or "")
                if not s_dt or s_dt > "2013-08-01":
                    raise RuntimeError(
                        f"Refusing to write snapshot: defensive ETF {sym} start_date={s_dt!r} > 2013-08-01 for index_basis starting {idx_start}"
                    )

    # Fail-closed guards: never regress date or overwrite a healthy snapshot with a degraded partial fetch.
    if target_path.exists():
        try:
            old = json.loads(target_path.read_text(encoding="utf-8"))
            old_meta = old.get("meta") or {}
            old_dt = str(old_meta.get("latest_trade_date") or "").strip()
            if old_dt and new_dt < old_dt:
                raise RuntimeError(f"Refusing to regress snapshot date from {old_dt} to {new_dt}")

            for dt_key in ("index_latest_date", "common_cn_date"):
                old_v = str(old_meta.get(dt_key) or "").strip()
                new_v = str(new_meta.get(dt_key) or "").strip()
                if old_v and (not new_v or new_v < old_v):
                    raise RuntimeError(f"Refusing to regress {dt_key} from {old_v} to {new_v!r}")

            old_focus_cnt = int(old_meta.get("focus_count", len(old.get("focus_strategies") or [])))
            new_focus_cnt = int(new_meta.get("focus_count", len(snapshot.get("focus_strategies") or [])))
            if old_focus_cnt > 0 and new_focus_cnt < old_focus_cnt:
                raise RuntimeError(
                    f"Refusing to overwrite snapshot with fewer focus strategies ({new_focus_cnt} < {old_focus_cnt})"
                )

            old_us_err = old_meta.get("us_fetch_errors") or {}
            new_us_err = new_meta.get("us_fetch_errors") or {}
            if not old_us_err and new_us_err:
                raise RuntimeError(
                    f"Refusing to overwrite healthy snapshot with US fetch errors: {sorted(new_us_err.keys())}"
                )
        except json.JSONDecodeError:
            pass
    payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    tmp = target_path.with_suffix(".json.tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(target_path)


def main() -> int:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Referer": "https://quote.eastmoney.com/",
        "Connection": "close",
    }
    with httpx.Client(timeout=25.0, headers=headers) as client:
        snapshot = build_snapshot(client)
    write_snapshot_atomic(snapshot, OUTPUT_PATH)
    size_kb = OUTPUT_PATH.stat().st_size / 1024.0
    etf_sig = snapshot["gv100"]["etf_basis"]["live_signal"]
    idx_sig = snapshot["gv100"]["index_basis"]["live_signal"]
    print(f"[OK] Wrote {OUTPUT_PATH} ({size_kb:.1f} KB) latest={snapshot['meta']['latest_trade_date']}")
    print(f"[GV100 ETF BASIS] hold={etf_sig['current_label']} ({etf_sig['current_code']}) G={etf_sig['growth_25d']['score']:.4f} V={etf_sig['value_25d']['score']:.4f}")
    print(f"[GV100 IDX BASIS] hold={idx_sig['current_label']} ({idx_sig['current_code']}) G={idx_sig['growth_25d']['score']:.4f} V={idx_sig['value_25d']['score']:.4f} aligned={snapshot['signal_alignment']['aligned']}")
    print(f"[FOCUS] count={len(snapshot['focus_strategies'])} us_errors={snapshot['meta']['us_fetch_errors']}")
    for fs in snapshot["focus_strategies"]:
        ws = ", ".join(f"{w['name']} {w['weight']*100:.0f}%" for w in fs["current_weights"])
        print(f"  - {fs['id']:5s} ({fs['latest_date']}) hold=[{ws}] 1d={fs['latest_daily_return']*100:+.2f}% 1y={fs['metrics_1y']['cagr']*100:+.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
