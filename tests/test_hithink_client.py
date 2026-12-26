"""Tests for standalone official Tonghuashun Financial-API client (hithink_client.py)."""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = APP_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from check_m3_auction import build_auction_alert, collect_queued_stocks
from hithink_client import (
    fetch_a_share_auction_snapshot,
    fetch_fund_historical_batch,
    fetch_fund_nav_snapshot,
    fetch_fund_snapshot,
    fetch_fund_unit_nav,
    fetch_qdii_quota_summary,
    fetch_stock_notices,
    fetch_trading_days,
    stitch_recent_series,
    to_thscode,
)
from update_snapshot import _next_rebalance_date_estimate

CST = timezone(timedelta(hours=8))
KEY = "sk-fuyao-MOCK_TEST_KEY"


def test_to_thscode_and_no_key_noop() -> None:
    assert to_thscode("USHJ511010") == "511010.SH"
    assert to_thscode("USZJ159259") == "159259.SZ"
    assert to_thscode("sh.600519") == "600519.SH"
    client = httpx.Client(transport=httpx.MockTransport(lambda req: pytest.fail("should not call network")))
    assert fetch_fund_historical_batch(client, ["USZJ159259"], start=date(2026, 12, 1), end=date(2026, 12, 25), api_key="") == {}
    assert fetch_fund_snapshot(client, ["USZJ159259"], api_key="") == {}
    assert fetch_fund_unit_nav(client, "USHJ513100", api_key="") == {}


def test_batch_snapshot_and_nav_parsing() -> None:
    d1_ms = int(datetime(2026, 12, 24, tzinfo=CST).timestamp() * 1000)
    d2_ms = int(datetime(2026, 12, 25, tzinfo=CST).timestamp() * 1000)

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("X-api-key") == KEY
        if "historical-batch" in str(req.url):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "item": [
                            {
                                "thscode": "159259.SZ",
                                "item": [
                                    {"date_ms": d1_ms, "open_price": 0.80, "high_price": 0.81, "low_price": 0.79, "close_price": 0.793},
                                    {"date_ms": d2_ms, "open_price": 0.79, "high_price": 0.794, "low_price": 0.754, "close_price": 0.758},
                                ],
                            }
                        ]
                    },
                },
            )
        if "market/snapshot" in str(req.url):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "timestamp": d2_ms,
                        "item": [
                            {"thscode": "159259.SZ", "last_price": 0.758, "open_price": 0.79, "high_price": 0.794, "low_price": 0.754, "prev_price": 0.793, "volume": 1000}
                        ],
                    },
                },
            )
        if "performance/nav" in str(req.url):
            return httpx.Response(
                200,
                json={"code": 0, "data": {"item": [{"nav_date": d1_ms, "unit_nav": 1.861}]}},
            )
        return httpx.Response(404, json={"code": 404, "message": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    dfs = fetch_fund_historical_batch(client, ["USZJ159259"], start=date(2026, 12, 1), end=date(2026, 12, 25), api_key=KEY)
    assert list(dfs["USZJ159259"]["trade_date"]) == ["2026-12-24", "2026-12-25"]
    snaps = fetch_fund_snapshot(client, ["USZJ159259"], api_key=KEY)
    assert snaps["USZJ159259"]["close"] == 0.758
    navs = fetch_fund_unit_nav(client, "USHJ513100", api_key=KEY)
    assert navs == {"2026-12-24": 1.861}


def test_stitch_recent_series_ratio_continuous() -> None:
    fb = pd.DataFrame([
        {"trade_date": "2021-12-30", "open": 2.0, "close": 2.0, "high": 2.05, "low": 1.95},
        {"trade_date": "2021-12-31", "open": 2.0, "close": 2.1, "high": 2.15, "low": 1.98},
        {"trade_date": "2022-01-04", "open": 2.1, "close": 2.2, "high": 2.25, "low": 2.08},
    ])
    ths = pd.DataFrame([
        {"trade_date": "2021-12-31", "open": 4.0, "close": 4.2, "high": 4.3, "low": 3.96},
        {"trade_date": "2022-01-04", "open": 4.2, "close": 4.4, "high": 4.5, "low": 4.16},
    ])
    stitched = stitch_recent_series(fb, ths)
    assert list(stitched["trade_date"]) == ["2021-12-30", "2021-12-31", "2022-01-04"]
    assert float(stitched.loc[0, "close"]) == pytest.approx(4.0, abs=1e-6)
    assert float(stitched.loc[1, "close"]) == pytest.approx(4.2, abs=1e-6)


def test_calendar_nav_quota_auction_and_notices() -> None:
    d_ms = int(datetime(2026, 12, 24, tzinfo=CST).timestamp() * 1000)

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("X-api-key") == KEY
        url = str(req.url)
        if "calendar/trading-days" in url:
            assert "start_date=20261201" in url
            assert "end_date=20261231" in url
            return httpx.Response(
                200,
                json={"code": 0, "data": {"item": [{"date": "20261224", "date_ms": d_ms}, {"date": "20261225", "date_ms": d_ms}, {"date": "20261230", "date_ms": d_ms}]}},
            )
        if "performance/nav-snapshot" in url:
            return httpx.Response(
                200,
                json={"code": 0, "data": {"item": [{"thscode": "513100.SH", "unit_nav": 1.861, "adj_nav": 9.305, "nav_date": d_ms, "chg_pct": 1.25}]}},
            )
        if "quota/summary" in url:
            return httpx.Response(
                200,
                json={"code": 0, "data": [{"name": "nazhi100", "unlimited": "0", "total_limit": "121.00", "total": "27", "buy": "17"}]},
            )
        if "auction/snapshot" in url:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "auction_phase": "closed",
                        "data_status": "final",
                        "item": [
                            {"thscode": "600519.SH", "name": "贵州茅台", "auction_price": 1680.0, "auction_pct": 9.8, "auction_volume": 500, "auction_amount": 840000, "auction_unmatched": 200, "pre_close_price": 1530.0},
                            {"thscode": "000858.SZ", "name": "五粮液", "auction_price": 75.7, "auction_pct": -0.1, "auction_volume": 266, "auction_amount": 20000, "auction_unmatched": 0, "pre_close_price": 75.8},
                        ],
                    },
                },
            )
        if "news/notice/list" in url:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "items": [
                            {"date": "2026-12-23", "title": "关于收到证监会立案告知书的公告", "pc_url": "https://example.com/1"},
                            {"date": "2026-11-01", "title": "过期公告减持计划", "pc_url": "https://example.com/old"},
                        ]
                    },
                },
            )
        return httpx.Response(404, json={"code": 404, "message": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tdays = fetch_trading_days(client, start=date(2026, 12, 1), end=date(2026, 12, 31), api_key=KEY)
    assert tdays == ["2026-12-24", "2026-12-25", "2026-12-30"]
    assert _next_rebalance_date_estimate("2026-12-25", "monthly", tdays) == "2026-12-30"
    assert _next_rebalance_date_estimate("2026-12-25", "quarterly", tdays) == "2026-12-30"

    navs = fetch_fund_nav_snapshot(client, ["USHJ513100"], api_key=KEY)
    assert navs["USHJ513100"]["unit_nav"] == 1.861
    assert navs["USHJ513100"]["nav_date"] == "2026-12-24"

    quotas = fetch_qdii_quota_summary(client, ("nazhi100",), api_key=KEY)
    assert quotas == [{"name": "nazhi100", "total": 27, "buy": 17, "unlimited": 0, "total_limit": 121.0}]

    auc = fetch_a_share_auction_snapshot(client, ["sh.600519", "sz.000858"], stage="final", api_key=KEY)
    assert "limit_up_blocked" in auc["sh.600519"]["risk_flags"]
    assert auc["sz.000858"]["risk_flags"] == []

    notices = fetch_stock_notices(client, "sh.600519", limit=3, lookback_days=14, today=date(2026, 12, 25), api_key=KEY)
    assert len(notices) == 1
    assert notices[0]["risk_keywords"] == ["立案"]

    queued = collect_queued_stocks({
        "queued_buys": [{"symbol": "sh.600519", "code": "600519", "name": "贵州茅台"}],
        "queued_sells": [],
        "small_capital_10k": {"queued_buys": [{"symbol": "sz.000858", "code": "000858", "name": "五粮液"}]},
    })
    assert len(queued) == 2
    alert = build_auction_alert(queued, auc, {"sh.600519": notices, "sz.000858": []}, today_str="2026-12-25", signal_date="2026-12-24")
    assert alert["risk_count"] == 1
    assert "一字涨停买不进" in alert["summary_markdown"]
    assert "立案" in alert["summary_markdown"]


def test_nan_filtered_and_stitch_diag() -> None:
    d1_ms = int(datetime(2026, 12, 24, tzinfo=CST).timestamp() * 1000)

    # Use raw JSON text so NaN/Infinity tokens reach the parser directly.
    def raw_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "historical-batch" in url:
            txt = f'{{"code":0,"data":{{"item":[{{"thscode":"159259.SZ","item":[{{"date_ms":{d1_ms},"open_price":NaN,"close_price":1.0}},{{"date_ms":{d1_ms},"open_price":1.0,"close_price":Infinity}}]}}]}}}}'
        elif "market/snapshot" in url:
            txt = f'{{"code":0,"data":{{"timestamp":{d1_ms},"item":[{{"thscode":"159259.SZ","last_price":NaN}}]}}}}'
        elif "performance/nav-snapshot" in url:
            txt = '{"code":0,"data":{"item":[{"thscode":"513100.SH","unit_nav":NaN}]}}'
        elif "performance/nav" in url:
            txt = f'{{"code":0,"data":{{"item":[{{"nav_date":{d1_ms},"unit_nav":NaN}}]}}}}'
        else:
            return httpx.Response(404)
        return httpx.Response(200, text=txt, headers={"Content-Type": "application/json"})

    client = httpx.Client(transport=httpx.MockTransport(raw_handler))
    assert fetch_fund_historical_batch(client, ["USZJ159259"], start=date(2026, 12, 1), end=date(2026, 12, 25), api_key=KEY) == {}
    assert fetch_fund_snapshot(client, ["USZJ159259"], api_key=KEY) == {}
    assert fetch_fund_unit_nav(client, "USHJ513100", api_key=KEY) == {}
    assert fetch_fund_nav_snapshot(client, ["USHJ513100"], api_key=KEY) == {}

    # stitch diag flags no_overlap and ratio_jump_exceeded
    fb = pd.DataFrame([
        {"trade_date": "2021-12-30", "open": 2.0, "close": 2.0, "high": 2.0, "low": 2.0},
    ])
    ths = pd.DataFrame([
        {"trade_date": "2022-01-04", "open": 4.0, "close": 4.0, "high": 4.0, "low": 4.0},
    ])
    diag: dict[str, str] = {}
    out = stitch_recent_series(fb, ths, diag=diag)
    assert diag["status"] == "no_overlap"
    assert list(out["trade_date"]) == ["2022-01-04"]

    fb_jump = pd.DataFrame([
        {"trade_date": "2021-12-30", "open": 1.0, "close": 1.0, "high": 1.0, "low": 1.0},
        {"trade_date": "2022-01-04", "open": 2.0, "close": 2.0, "high": 2.0, "low": 2.0},
    ])
    diag2: dict[str, str] = {}
    out2 = stitch_recent_series(fb_jump, ths, diag=diag2)
    assert diag2["status"] == "ratio_jump_exceeded"
    assert list(out2["trade_date"]) == ["2022-01-04"]

