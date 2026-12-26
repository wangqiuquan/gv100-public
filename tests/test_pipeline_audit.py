"""Regression tests for pipeline, notifier, workflow, and parity audit fixes."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = APP_ROOT / "scripts"
WORKFLOWS_DIR = APP_ROOT / ".github" / "workflows"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_m3_auction
import hithink_client
import notify_mainboard_all
import update_m3_snapshot
import update_p61_snapshot
import update_p63_snapshot

BEIJING_TZ = timezone(timedelta(hours=8))


def test_hithink_get_json_retries_transient_5xx_and_transport_error() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectTimeout("timed out", request=request)
        if calls["n"] == 2:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, json={"code": 0, "data": {"ok": True}})

    transport = httpx.MockTransport(handler)
    with (
        patch("hithink_client.time.sleep", return_value=None),
        httpx.Client(transport=transport) as client,
    ):
        body = hithink_client._get_json(client, "test-secret-key", "/api/ping", max_retries=3)
    assert body["data"]["ok"] is True
    assert calls["n"] == 3


def test_hithink_get_json_does_not_retry_daily_limit_or_400() -> None:
    calls = {"n": 0}

    def handler_400(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"code": 1001, "message": "bad param test-secret-key"})

    with (
        httpx.Client(transport=httpx.MockTransport(handler_400)) as client,
        pytest.raises(RuntimeError, match=r"\*\*\*") as exc_info,
    ):
        hithink_client._get_json(client, "test-secret-key", "/api/ping", max_retries=3)
    assert "test-secret-key" not in str(exc_info.value)
    assert calls["n"] == 1

    calls["n"] = 0

    def handler_daily(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429, json={"code": 4001, "message": "daily_limited"})

    with (
        httpx.Client(transport=httpx.MockTransport(handler_daily)) as client,
        pytest.raises(RuntimeError, match="daily_limited"),
    ):
        hithink_client._get_json(client, "test-secret-key", "/api/ping", max_retries=3)
    assert calls["n"] == 1


def test_notify_mainboard_all_reports_overflow_orders_and_all_links() -> None:
    sells_8 = [
        {"code": f"60000{i}", "name": f"股票{i}", "reason_zh": "门控关闭退出"}
        for i in range(8)
    ]
    buys_6 = [
        {"code": f"00000{i}", "name": f"新股{i}", "lots": 2, "close": 10.5, "sleeve": "TREND"}
        for i in range(6)
    ]
    p63_sig = {
        "signal_id": "P63_2026-12-25_TEST",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": True,
        "gate_bh_schmitt": False,
        "panic_relay_trig": False,
        "sc_b20": 0.251,
        "standard_8s_p63_2": {"latest_nav": 12.5181, "queued_sells": sells_8, "queued_buys": buys_6},
    }
    unified = notify_mainboard_all.build_unified_mainboard_signal(
        p63_sig=p63_sig,
        p61_sig={"signal_id": "P61", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p59_sig={"signal_id": "P59", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p48_sig={"signal_id": "P48", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        m3_sig={"signal_id": "M3", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        chart_version="abc1234",
    )
    md = unified["summary_markdown"]
    assert "…其余 4 笔卖出（共 8 笔）见看板" in md
    assert "…其余 2 笔买入（共 6 笔）见看板" in md
    for anchor in ("/#p63", "/#p61", "/#p59", "/#p48", "/#m3", "/#overview"):
        assert anchor in md
    assert "p63-daily-card.png?v=abc1234" in md


def test_auction_check_load_optional_json_handles_corrupt_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    assert check_m3_auction._load_optional_json(bad) is None
    assert check_m3_auction._load_optional_json(tmp_path / "missing.json") is None
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"latest_trade_date": "2026-12-25"}), encoding="utf-8")
    assert check_m3_auction._load_optional_json(good) == {"latest_trade_date": "2026-12-25"}


def test_update_m3_etf_raw_latest_preserves_hithink_and_guards_sina_intraday() -> None:
    fake_now = datetime(2026, 12, 26, 10, 0, tzinfo=BEIJING_TZ)

    def handler(request: httpx.Request) -> httpx.Response:
        if "qt.gtimg.cn" in str(request.url):
            # Returns 511010 with a DIFFERENT price to ensure Hithink primary is NOT overwritten.
            return httpx.Response(200, text='v_sh511010="1~国债ETF~511010~99.999~99.000~' + "~" * 26 + '20261225150000~";')
        if "sina.com.cn" in str(request.url):
            # Returns a stale closed bar (2026-12-25) AND an intraday bar (2026-12-26) that must be dropped.
            return httpx.Response(
                200,
                json=[
                    {"day": "2026-12-25", "close": "10.123"},
                    {"day": "2026-12-26", "close": "10.999"},
                ],
            )
        return httpx.Response(404)

    class FakeClient(httpx.Client):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    fake_snaps = {
        "USHJ511010": {
            "code": "511010",
            "close": 140.555,
            "prev_close": 140.400,
            "trade_date": "2026-12-25",
        }
    }

    with (
        patch.object(update_m3_snapshot, "hithink_get_api_key", return_value="dummy-key"),
        patch.object(update_m3_snapshot, "hithink_fetch_etf_snapshot", return_value=fake_snaps),
        patch.object(update_m3_snapshot.httpx, "Client", FakeClient),
        patch.object(update_m3_snapshot, "datetime") as mock_dt,
    ):
        mock_dt.now.return_value = fake_now
        out = update_m3_snapshot._fetch_etf_raw_latest("2026-12-25")

    assert out["USHJ511010"]["close"] == 140.555
    assert out["USHJ511220"]["trade_date"] == "2026-12-25"
    assert out["USHJ511220"]["close"] == 10.123


def test_workflows_porcelain_rebase_and_env_hygiene() -> None:
    m3_wf = (WORKFLOWS_DIR / "daily-m3-update.yml").read_text(encoding="utf-8")
    etf_wf = (WORKFLOWS_DIR / "daily-update.yml").read_text(encoding="utf-8")
    auc_wf = (WORKFLOWS_DIR / "m3-auction-check.yml").read_text(encoding="utf-8")
    dep_wf = (WORKFLOWS_DIR / "deploy-pages.yml").read_text(encoding="utf-8")

    for name, txt in (("daily-m3-update", m3_wf), ("daily-update", etf_wf), ("m3-auction-check", auc_wf)):
        assert "git status --porcelain" in txt, f"{name} must detect untracked files with git status --porcelain"
        assert "git pull --rebase origin main || true" not in txt, f"{name} must not swallow rebase failures"
        assert "git rebase --abort" in txt, f"{name} must abort cleanly on rebase conflict"

    for name, txt in (("daily-m3-update", m3_wf), ("daily-update", etf_wf)):
        assert "actions: write" in txt, f"{name} needs actions: write to dispatch deploy-pages.yml"
        assert "gh workflow run deploy-pages.yml" in txt, f"{name} should dispatch Pages deploy before notify"

    assert "FEISHU_RECEIVE_ID_TYPE" in auc_wf
    assert "M3_NOTIFY_MODE" in auc_wf
    assert dep_wf.count("timeout-minutes:") == 2


def test_p63_and_p61_badges_timeless_and_stop_ratio_consistent() -> None:
    for mod in (update_p63_snapshot, update_p61_snapshot):
        for badge in mod.STRATEGY_BADGES.values():
            assert "9/9" not in badge, f"stale hardcoded 9/9 badge: {badge}"
            assert "Ref +" not in badge, f"stale hardcoded Ref % badge: {badge}"
        assert 0.0 < mod.P63_STOP_PCT < 1.0 if hasattr(mod, "P63_STOP_PCT") else 0.0 < mod.P61_STOP_PCT < 1.0
