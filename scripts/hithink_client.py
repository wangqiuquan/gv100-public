"""Standalone official Tonghuashun Financial-API (https://fuyao.aicubes.cn) client.

Zero imports from the main ETF backend so GitHub Actions workflows stay
self-contained. Reads ``HITHINK_FINANCE_API_KEY`` from environment; never logs
the API key or short-lived presigned dump URLs.
"""

from __future__ import annotations

import io
import os
import re
import time
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
import pandas as pd

SOURCE_NAME = "tonghuashun_fuyao"
DEFAULT_BASE_URL = "https://fuyao.aicubes.cn"
CST = timezone(timedelta(hours=8))

_THSCODE_RE = re.compile(r"^(\d{6})\.(SH|SZ|BJ)$", re.IGNORECASE)
_ETF_PREFIX_RE = re.compile(r"^(USHJ|USHA|USZJ|USZA)(\d{6})$", re.IGNORECASE)
_DOT_PREFIX_RE = re.compile(r"^(sh|sz|bj)\.(\d{6})$", re.IGNORECASE)
_COMPACT_PREFIX_RE = re.compile(r"^(sh|sz|bj)(\d{6})$", re.IGNORECASE)


def get_api_key(explicit: str | None = None) -> str:
    return (explicit if explicit is not None else os.getenv("HITHINK_FINANCE_API_KEY", "")).strip()


def to_thscode(symbol: str) -> str:
    raw = symbol.strip()
    m = _THSCODE_RE.match(raw)
    if m:
        return f"{m.group(1)}.{m.group(2).upper()}"
    m = _ETF_PREFIX_RE.match(raw)
    if m:
        ex = "SH" if m.group(1).upper() in {"USHJ", "USHA"} else "SZ"
        return f"{m.group(2)}.{ex}"
    m = _DOT_PREFIX_RE.match(raw) or _COMPACT_PREFIX_RE.match(raw)
    if m:
        return f"{m.group(2)}.{m.group(1).upper()}"
    raise ValueError(f"unsupported symbol for Hithink Financial-API: {raw}")


def _date_to_ms_cst(d: date, *, end_of_day: bool = False) -> int:
    if end_of_day:
        dt = datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=CST)
    else:
        dt = datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=CST)
    return int(dt.timestamp() * 1000)


def _ms_to_date_str(ms: int | float) -> str:
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=CST).strftime("%Y-%m-%d")


def _chunked(seq: Sequence[str], size: int) -> list[list[str]]:
    return [list(seq[i : i + size]) for i in range(0, len(seq), size)]


def _get_json(
    client: httpx.Client,
    api_key: str,
    path: str,
    params: dict[str, Any] | None = None,
    *,
    base_url: str = DEFAULT_BASE_URL,
    max_retries: int = 3,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}{path}"
    headers = {"X-api-key": api_key}
    for attempt in range(max_retries):
        resp = client.get(url, params=params, headers=headers, timeout=25.0)
        try:
            body = resp.json()
        except ValueError:
            body = {}
        code = body.get("code") if isinstance(body, dict) else None
        msg = str(body.get("message") or "") if isinstance(body, dict) else ""
        if resp.status_code == 429 or code == 4001:
            if "daily_limited" in msg.lower():
                raise RuntimeError(f"hithink daily_limited on {path}")
            if attempt + 1 < max_retries:
                time.sleep(0.8 * (2**attempt))
                continue
            raise RuntimeError(f"hithink rate_limited on {path}")
        if resp.status_code != 200 or code != 0:
            safe_msg = msg.replace(api_key, "***") if msg else f"HTTP {resp.status_code}"
            raise RuntimeError(f"hithink error on {path}: code={code} msg={safe_msg}")
        return body
    raise RuntimeError(f"hithink request failed on {path}")


def fetch_fund_historical_batch(
    client: httpx.Client,
    symbols: Iterable[str],
    *,
    start: date,
    end: date,
    api_key: str | None = None,
) -> dict[str, pd.DataFrame]:
    """Fetch forward-adjusted 1d ETF history (max 5 calendar years, 10 codes per call)."""
    key = get_api_key(api_key)
    if not key:
        return {}
    sym_list = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
    code_to_sym = {to_thscode(s): s for s in sym_list}
    start_ms = _date_to_ms_cst(start, end_of_day=False)
    end_ms = _date_to_ms_cst(end, end_of_day=True)
    out: dict[str, pd.DataFrame] = {}

    for chunk in _chunked(list(code_to_sym.keys()), 10):
        body = _get_json(
            client,
            key,
            "/api/fund/market/historical-batch",
            {"thscodes": ",".join(chunk), "interval": "1d", "start": start_ms, "end": end_ms},
        )
        for grp in (body.get("data") or {}).get("item") or []:
            tc = str(grp.get("thscode") or "").upper()
            sym = code_to_sym.get(tc)
            if not sym:
                continue
            dedup: dict[str, dict[str, Any]] = {}
            for row in grp.get("item") or []:
                d_ms = row.get("date_ms")
                if d_ms is None:
                    continue
                op = float(row.get("open_price") or 0.0)
                cl = float(row.get("close_price") or 0.0)
                hi = float(row.get("high_price") or max(op, cl))
                lo = float(row.get("low_price") or min(op, cl))
                if op <= 0.0 or cl <= 0.0:
                    continue
                dt_str = _ms_to_date_str(d_ms)
                dedup[dt_str] = {
                    "trade_date": dt_str,
                    "open": op,
                    "close": cl,
                    "high": hi,
                    "low": lo,
                }
            if dedup:
                out[sym] = pd.DataFrame(sorted(dedup.values(), key=lambda r: r["trade_date"])).reset_index(drop=True)
    return out


def fetch_fund_snapshot(
    client: httpx.Client,
    symbols: Iterable[str],
    *,
    api_key: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch unadjusted latest/close snapshots for ETFs (up to 100 codes per call)."""
    key = get_api_key(api_key)
    if not key:
        return {}
    sym_list = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
    code_to_sym = {to_thscode(s): s for s in sym_list}
    out: dict[str, dict[str, Any]] = {}
    for chunk in _chunked(list(code_to_sym.keys()), 100):
        body = _get_json(client, key, "/api/fund/market/snapshot", {"thscode": ",".join(chunk)})
        data = body.get("data") or {}
        snap_ts = data.get("timestamp")
        snap_date = _ms_to_date_str(snap_ts) if snap_ts is not None else ""
        for item in data.get("item") or []:
            tc = str(item.get("thscode") or "").upper()
            sym = code_to_sym.get(tc)
            if not sym:
                continue
            last_px = float(item.get("last_price") or 0.0)
            if last_px <= 0.0:
                continue
            out[sym] = {
                "code": tc.split(".")[0],
                "trade_date": snap_date,
                "open": float(item.get("open_price") or last_px),
                "high": float(item.get("high_price") or last_px),
                "low": float(item.get("low_price") or last_px),
                "close": last_px,
                "prev_close": float(item.get("prev_price") or 0.0),
                "volume": float(item.get("volume") or 0.0),
            }
    return out


def fetch_fund_unit_nav(
    client: httpx.Client,
    symbol: str,
    *,
    range_: str = "fyear",
    api_key: str | None = None,
) -> dict[str, float]:
    """Fetch official unit NAV map ``{YYYY-MM-DD: unit_nav}`` for QDII de-prem."""
    key = get_api_key(api_key)
    if not key:
        return {}
    tc = to_thscode(symbol)
    body = _get_json(
        client,
        key,
        "/api/fund/performance/nav",
        {"thscode": tc, "range": range_, "nav_type": "unit"},
    )
    out: dict[str, float] = {}
    for row in (body.get("data") or {}).get("item") or []:
        nd = row.get("nav_date")
        uv = row.get("unit_nav")
        if nd is not None and uv is not None and float(uv) > 0.0:
            out[_ms_to_date_str(nd)] = float(uv)
    return out


def fetch_a_share_daily_k_10d(
    client: httpx.Client,
    *,
    api_key: str | None = None,
) -> tuple[pd.DataFrame, str]:
    """Download the last 10 trading days of unadjusted A-share daily bars via 1 Parquet dump."""
    key = get_api_key(api_key)
    if not key:
        return pd.DataFrame(), ""
    body = _get_json(client, key, "/api/dump/market-dumps/daily-k-10d/download-url")
    dl_url = str((body.get("data") or {}).get("presigned_url") or "").strip()
    if not dl_url:
        raise RuntimeError("hithink daily-k-10d missing presigned_url")
    # Never send X-api-key to S3/OSS presigned download URLs.
    resp = client.get(dl_url, timeout=60.0)
    if resp.status_code != 200:
        raise RuntimeError(f"hithink daily-k-10d download HTTP {resp.status_code}")
    df = pd.read_parquet(io.BytesIO(resp.content))
    if df.empty or "thscode" not in df.columns or "date_ms" not in df.columns:
        return pd.DataFrame(), ""
    df = df.copy()
    df["trade_date"] = df["date_ms"].apply(_ms_to_date_str)
    latest_dt = str(df["trade_date"].max())
    return df, latest_dt


def fetch_a_share_snapshot(
    client: httpx.Client,
    symbols: Iterable[str],
    *,
    api_key: str | None = None,
) -> dict[str, dict[str, Any]]:
    key = get_api_key(api_key)
    if not key:
        return {}
    sym_list = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
    code_to_sym = {to_thscode(s): s for s in sym_list}
    out: dict[str, dict[str, Any]] = {}
    for chunk in _chunked(list(code_to_sym.keys()), 100):
        body = _get_json(client, key, "/api/a-share/prices/snapshot", {"thscodes": ",".join(chunk)})
        data = body.get("data") or {}
        snap_ts = data.get("timestamp")
        snap_date = _ms_to_date_str(snap_ts) if snap_ts is not None else ""
        for item in data.get("item") or []:
            tc = str(item.get("thscode") or "").upper()
            sym = code_to_sym.get(tc)
            if not sym:
                continue
            last_px = float(item.get("last_price") or 0.0)
            if last_px <= 0.0:
                continue
            out[sym] = {
                "trade_date": snap_date,
                "open": float(item.get("open_price") or last_px),
                "high": float(item.get("high_price") or last_px),
                "low": float(item.get("low_price") or last_px),
                "close": last_px,
                "prev_close": float(item.get("prev_price") or 0.0),
                "volume": float(item.get("volume") or 0.0),
                "turnover": float(item.get("turnover") or 0.0),
            }
    return out


def stitch_recent_series(
    fallback_df: pd.DataFrame | None,
    ths_df: pd.DataFrame,
    *,
    max_ratio_jump: float = 0.35,
) -> pd.DataFrame:
    """Stitch official 5-year THS forward-adjusted history onto older pre-5y history.

    If ``fallback_df`` is None/empty or starts on/after ``ths_df``, returns ``ths_df``.
    Otherwise scales pre-overlap bars by the close ratio at the first overlapping date
    so returns are continuous across the boundary with zero artificial jump.
    """
    if ths_df is None or ths_df.empty:
        return fallback_df.copy() if fallback_df is not None else pd.DataFrame()
    tdf = ths_df.sort_values("trade_date").drop_duplicates("trade_date", keep="last").reset_index(drop=True)
    if fallback_df is None or fallback_df.empty:
        return tdf
    fdf = fallback_df.sort_values("trade_date").drop_duplicates("trade_date", keep="last").reset_index(drop=True)
    ths_first = str(tdf["trade_date"].iloc[0])
    fb_first = str(fdf["trade_date"].iloc[0])
    if fb_first >= ths_first:
        return tdf
    older = fdf[fdf["trade_date"] < ths_first]
    if older.empty:
        return tdf
    overlap = fdf.merge(tdf[["trade_date", "close"]], on="trade_date", suffixes=("_fb", "_ths"))
    if overlap.empty:
        return tdf
    fb_c = float(overlap["close_fb"].iloc[0])
    ths_c = float(overlap["close_ths"].iloc[0])
    if fb_c <= 0.0 or ths_c <= 0.0:
        return tdf
    scale = ths_c / fb_c
    prev_scaled_c = float(older["close"].iloc[-1]) * scale
    first_ths_c = float(tdf["close"].iloc[0])
    if prev_scaled_c > 0.0 and abs(first_ths_c / prev_scaled_c - 1.0) > max_ratio_jump:
        return tdf
    scaled_older = older.copy()
    for col in ("open", "close", "high", "low"):
        if col in scaled_older.columns:
            scaled_older[col] = scaled_older[col].astype(float) * scale
    return pd.concat([scaled_older, tdf], ignore_index=True).sort_values("trade_date").reset_index(drop=True)
