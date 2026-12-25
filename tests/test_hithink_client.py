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

from hithink_client import (  # noqa: E402
    fetch_fund_historical_batch,
    fetch_fund_snapshot,
    fetch_fund_unit_nav,
    stitch_recent_series,
    to_thscode,
)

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
