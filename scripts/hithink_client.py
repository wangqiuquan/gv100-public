"""Standalone official Tonghuashun Financial-API (https://fuyao.aicubes.cn) client.

Zero imports from the main ETF backend so GitHub Actions workflows stay
self-contained. Reads ``HITHINK_FINANCE_API_KEY`` from environment; never logs
the API key or short-lived presigned dump URLs.
"""

from __future__ import annotations

import io
import json
import math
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
_NOTICE_RISK_RE = re.compile(r"立案|退市|风险警示|\*ST|ST|减持|预亏|亏损|停牌|问询|监管函|冻结|诉讼|违规|处罚")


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


def _ms_to_date_str(ms: float) -> str:
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=CST).strftime("%Y-%m-%d")


def _chunked(seq: Sequence[str], size: int) -> list[list[str]]:
    return [list(seq[i : i + size]) for i in range(0, len(seq), size)]


_TRANSIENT_HTTP_STATUSES = {500, 502, 503, 504}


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
        try:
            resp = client.get(url, params=params, headers=headers, timeout=25.0)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            if attempt + 1 < max_retries:
                time.sleep(0.8 * (2**attempt))
                continue
            safe_exc = str(exc).replace(api_key, "***")
            raise RuntimeError(f"hithink network error on {path}: {type(exc).__name__} {safe_exc}") from exc
        if resp.status_code in _TRANSIENT_HTTP_STATUSES:
            if attempt + 1 < max_retries:
                time.sleep(0.8 * (2**attempt))
                continue
            raise RuntimeError(f"hithink server error on {path}: HTTP {resp.status_code}")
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
                if not (math.isfinite(op) and math.isfinite(cl) and math.isfinite(hi) and math.isfinite(lo)):
                    continue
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
            if not math.isfinite(last_px) or last_px <= 0.0:
                continue
            op_px = float(item.get("open_price") or last_px)
            hi_px = float(item.get("high_price") or last_px)
            lo_px = float(item.get("low_price") or last_px)
            prev_px = float(item.get("prev_price") or 0.0)
            vol_v = float(item.get("volume") or 0.0)
            out[sym] = {
                "code": tc.split(".")[0],
                "trade_date": snap_date,
                "open": op_px if math.isfinite(op_px) and op_px > 0.0 else last_px,
                "high": hi_px if math.isfinite(hi_px) and hi_px > 0.0 else last_px,
                "low": lo_px if math.isfinite(lo_px) and lo_px > 0.0 else last_px,
                "close": last_px,
                "prev_close": prev_px if math.isfinite(prev_px) and prev_px > 0.0 else 0.0,
                "volume": vol_v if math.isfinite(vol_v) and vol_v >= 0.0 else 0.0,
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
        if nd is not None and uv is not None:
            uv_f = float(uv)
            if math.isfinite(uv_f) and uv_f > 0.0:
                out[_ms_to_date_str(nd)] = uv_f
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
            if not math.isfinite(last_px) or last_px <= 0.0:
                continue
            op_px = float(item.get("open_price") or last_px)
            hi_px = float(item.get("high_price") or last_px)
            lo_px = float(item.get("low_price") or last_px)
            prev_px = float(item.get("prev_price") or 0.0)
            vol_v = float(item.get("volume") or 0.0)
            turn_v = float(item.get("turnover") or 0.0)
            out[sym] = {
                "trade_date": snap_date,
                "open": op_px if math.isfinite(op_px) and op_px > 0.0 else last_px,
                "high": hi_px if math.isfinite(hi_px) and hi_px > 0.0 else last_px,
                "low": lo_px if math.isfinite(lo_px) and lo_px > 0.0 else last_px,
                "close": last_px,
                "prev_close": prev_px if math.isfinite(prev_px) and prev_px > 0.0 else 0.0,
                "volume": vol_v if math.isfinite(vol_v) and vol_v >= 0.0 else 0.0,
                "turnover": turn_v if math.isfinite(turn_v) and turn_v >= 0.0 else 0.0,
            }
    return out


def stitch_recent_series(
    fallback_df: pd.DataFrame | None,
    ths_df: pd.DataFrame,
    *,
    max_ratio_jump: float = 0.35,
    diag: dict[str, str] | None = None,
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
        if diag is not None:
            diag["status"] = "empty_fallback"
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
        if diag is not None:
            diag["status"] = "no_overlap"
        return tdf
    fb_c = float(overlap["close_fb"].iloc[0])
    ths_c = float(overlap["close_ths"].iloc[0])
    if not (math.isfinite(fb_c) and math.isfinite(ths_c)) or fb_c <= 0.0 or ths_c <= 0.0:
        if diag is not None:
            diag["status"] = "invalid_overlap_close"
        return tdf
    scale = ths_c / fb_c
    prev_scaled_c = float(older["close"].iloc[-1]) * scale
    first_ths_c = float(tdf["close"].iloc[0])
    if (
        not (math.isfinite(prev_scaled_c) and math.isfinite(first_ths_c))
        or (prev_scaled_c > 0.0 and abs(first_ths_c / prev_scaled_c - 1.0) > max_ratio_jump)
    ):
        if diag is not None:
            diag["status"] = "ratio_jump_exceeded"
        return tdf
    scaled_older = older.copy()
    for col in ("open", "close", "high", "low"):
        if col in scaled_older.columns:
            scaled_older[col] = scaled_older[col].astype(float) * scale
    if diag is not None:
        diag["status"] = "stitched"
    return pd.concat([scaled_older, tdf], ignore_index=True).sort_values("trade_date").reset_index(drop=True)


def _normalize_yyyymmdd(val: str) -> str:
    s = str(val).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    return ""


def fetch_trading_days(
    client: httpx.Client,
    *,
    start: date | None = None,
    end: date | None = None,
    api_key: str | None = None,
) -> list[str]:
    """Fetch official CN A-share trading days as sorted unique ``YYYY-MM-DD`` strings."""
    key = get_api_key(api_key)
    if not key:
        return []
    params: dict[str, str] | None = None
    if start is not None or end is not None:
        params = {}
        if start is not None:
            params["start_date"] = start.strftime("%Y%m%d")
        if end is not None:
            params["end_date"] = end.strftime("%Y%m%d")
    body = _get_json(client, key, "/api/a-share/calendar/trading-days", params)
    out: set[str] = set()
    for row in (body.get("data") or {}).get("item") or []:
        dt_str = _normalize_yyyymmdd(row.get("date") or "")
        if not dt_str and row.get("date_ms") is not None:
            dt_str = _ms_to_date_str(row["date_ms"])
        if dt_str:
            out.add(dt_str)
    return sorted(out)


def fetch_fund_nav_snapshot(
    client: httpx.Client,
    symbols: Iterable[str],
    *,
    api_key: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch latest official unit/adjusted NAV snapshots for ETFs/funds."""
    key = get_api_key(api_key)
    if not key:
        return {}
    sym_list = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
    code_to_sym = {to_thscode(s): s for s in sym_list}
    out: dict[str, dict[str, Any]] = {}
    for chunk in _chunked(list(code_to_sym.keys()), 50):
        body = _get_json(client, key, "/api/fund/performance/nav-snapshot", {"thscodes": ",".join(chunk)})
        for item in (body.get("data") or {}).get("item") or []:
            tc = str(item.get("thscode") or "").upper()
            sym = code_to_sym.get(tc)
            if not sym:
                continue
            unit_nav = float(item.get("unit_nav") or 0.0)
            if not math.isfinite(unit_nav) or unit_nav <= 0.0:
                continue
            nd = item.get("nav_date")
            chg = item.get("chg_pct")
            out[sym] = {
                "code": tc.split(".")[0],
                "thscode": tc,
                "unit_nav": unit_nav,
                "adj_nav": float(item["adj_nav"]) if item.get("adj_nav") is not None else None,
                "nav_date": _ms_to_date_str(nd) if nd is not None else "",
                "chg_pct": float(chg) if chg is not None else None,
            }
    return out


def fetch_qdii_quota_summary(
    client: httpx.Client,
    tabs: Sequence[str] = ("nazhi100",),
    *,
    api_key: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch official QDII subscription quota summary by category tab."""
    key = get_api_key(api_key)
    if not key:
        return []
    tab_list = [str(t).strip() for t in tabs if str(t).strip()]
    if not tab_list:
        return []
    body = _get_json(client, key, "/api/fund/quota/summary", {"tab": json.dumps(tab_list)})
    raw_items = body.get("data") or []
    if not isinstance(raw_items, list):
        return []

    def _to_int(v: Any) -> int | None:
        if v is None or v == "":
            return None
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None

    def _to_float(v: Any) -> float | None:
        if v is None or v == "":
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    out: list[dict[str, Any]] = []
    for row in raw_items:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "name": str(row.get("name") or ""),
                "total": _to_int(row.get("total")),
                "buy": _to_int(row.get("buy")),
                "unlimited": _to_int(row.get("unlimited")),
                "total_limit": _to_float(row.get("total_limit")),
            }
        )
    return out


def _compute_auction_risk_flags(auction_pct: float | None, auction_volume: float | None, auction_phase: str) -> list[str]:
    flags: list[str] = []
    if auction_pct is not None:
        if auction_pct >= 9.5:
            flags.append("limit_up_blocked")
        elif auction_pct <= -9.5:
            flags.append("limit_down_risk")
        elif auction_pct >= 5.0:
            flags.append("large_gap_up")
        elif auction_pct <= -5.0:
            flags.append("large_gap_down")
    if (auction_volume is None or auction_volume <= 0.0) and auction_phase in {"final", "closed"}:
        flags.append("zero_auction_vol")
    return flags


def fetch_a_share_auction_snapshot(
    client: httpx.Client,
    symbols: Iterable[str],
    *,
    stage: str = "final",
    api_key: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch 9:25 A-share call-auction snapshot (up to 100 symbols per batch)."""
    key = get_api_key(api_key)
    if not key:
        return {}
    sym_list = list(dict.fromkeys(s.strip() for s in symbols if s.strip()))
    code_to_sym = {to_thscode(s): s for s in sym_list}
    out: dict[str, dict[str, Any]] = {}
    for chunk in _chunked(list(code_to_sym.keys()), 100):
        body = _get_json(
            client,
            key,
            "/api/a-share/auction/snapshot",
            {"thscodes": ",".join(chunk), "stage": stage},
        )
        data = body.get("data") or {}
        phase = str(data.get("auction_phase") or "")
        status = str(data.get("data_status") or "")
        for item in data.get("item") or []:
            tc = str(item.get("thscode") or "").upper()
            sym = code_to_sym.get(tc)
            if not sym:
                continue
            apct = float(item["auction_pct"]) if item.get("auction_pct") is not None else None
            avol = float(item["auction_volume"]) if item.get("auction_volume") is not None else None
            out[sym] = {
                "code": tc.split(".")[0],
                "name": str(item.get("name") or ""),
                "auction_phase": phase,
                "data_status": status,
                "auction_price": float(item["auction_price"]) if item.get("auction_price") is not None else None,
                "auction_pct": round(apct, 3) if apct is not None else None,
                "auction_volume": avol,
                "auction_amount": float(item["auction_amount"]) if item.get("auction_amount") is not None else None,
                "auction_unmatched": float(item["auction_unmatched"]) if item.get("auction_unmatched") is not None else None,
                "pre_close_price": float(item["pre_close_price"]) if item.get("pre_close_price") is not None else None,
                "risk_flags": _compute_auction_risk_flags(apct, avol, phase),
            }
    return out


def fetch_stock_notices(
    client: httpx.Client,
    symbol: str,
    *,
    limit: int = 3,
    lookback_days: int = 14,
    today: date | None = None,
    api_key: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch recent official stock announcements and tag risk keywords."""
    key = get_api_key(api_key)
    if not key:
        return []
    tc = to_thscode(symbol)
    body = _get_json(client, key, "/api/news/notice/list", {"thscode": tc, "limit": limit})
    ref_today = today if today is not None else datetime.now(CST).date()
    cutoff = ref_today - timedelta(days=lookback_days)
    out: list[dict[str, Any]] = []
    for item in (body.get("data") or {}).get("items") or []:
        dt_str = str(item.get("date") or "").strip()[:10]
        if dt_str:
            try:
                if date.fromisoformat(dt_str) < cutoff:
                    continue
            except ValueError:
                pass
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        keywords = list(dict.fromkeys(m.group(0) for m in _NOTICE_RISK_RE.finditer(title)))
        out.append(
            {
                "date": dt_str,
                "title": title,
                "url": str(item.get("pc_url") or ""),
                "risk_keywords": keywords,
            }
        )
    return out
