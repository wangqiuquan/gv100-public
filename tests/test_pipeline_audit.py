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
        assert "for attempt in 1 2 3" in txt, f"{name} must retry git push up to 3 times"

    for name, txt in (("daily-m3-update", m3_wf), ("daily-update", etf_wf)):
        assert "actions: write" in txt, f"{name} needs actions: write to dispatch deploy-pages.yml"
        assert "gh workflow run deploy-pages.yml" in txt, f"{name} should dispatch Pages deploy before notify"
        assert "headSha" in txt, f"{name} must match deploy-pages run by headSha"

    assert 'cron: "35 8 * * 1-5"' in etf_wf, "daily-update.yml must run after daily-m3-update.yml (16:23 CST)"
    assert "vars.M3_NOTIFY_MODE" not in etf_wf, "ETF_NOTIFY_MODE must not inherit vars.M3_NOTIFY_MODE"
    assert "mainboard_notify_state.json" in m3_wf
    assert "m3_notify_state.json" not in m3_wf
    assert "data/p48/p48_dividend_events.json" in m3_wf
    assert "EXISTING_PATHS=()" in m3_wf
    assert 'git ls-files -- "$p"' in m3_wf
    assert 'git status --porcelain -- "${EXISTING_PATHS[@]}"' in m3_wf
    assert 'git add -- "${EXISTING_PATHS[@]}"' in m3_wf
    for name, txt in (("daily-m3-update", m3_wf), ("daily-update", etf_wf)):
        assert "id: send_notify" in txt, f"{name} must assign id: send_notify to notification step"
        assert "continue-on-error: true" in txt, f"{name} must set continue-on-error: true on notification step"
        assert "if: steps.send_notify.outcome == 'failure'" in txt, f"{name} must warn on notification failure"
        assert "::warning::Notification step failed" in txt, f"{name} must emit GitHub warning annotation"
    assert (
        'python scripts/notify_etf_daily.py --force --mode "$ETF_NOTIFY_MODE" --chart-version "$CHART_VER" --strict'
        in etf_wf
    )
    assert (
        'python scripts/notify_etf_daily.py --mode "$ETF_NOTIFY_MODE" --chart-version "$CHART_VER" --strict'
        in etf_wf
    )
    assert (
        'python scripts/notify_mainboard_all.py --force --mode "$M3_NOTIFY_MODE" --chart-version "$CHART_VER" --strict'
        in m3_wf
    )
    assert (
        'python scripts/notify_mainboard_all.py --mode "$M3_NOTIFY_MODE" --chart-version "$CHART_VER" --strict'
        in m3_wf
    )
    assert "python scripts/check_m3_auction.py $ARGS --strict" in auc_wf
    assert "id: send_notify" in auc_wf
    assert "continue-on-error: true" in auc_wf
    assert "if: steps.send_notify.outcome == 'failure'" in auc_wf
    assert (
        "::warning::Auction check notification failed (check secrets/channel keys); state commit skipped if unchanged."
        in auc_wf
    )
    assert "FEISHU_RECEIVE_ID_TYPE" in auc_wf
    assert "M3_NOTIFY_MODE" in auc_wf
    assert "workflow_run:" not in dep_wf, "deploy-pages.yml must not double-deploy via workflow_run"
    assert dep_wf.count("timeout-minutes:") == 2


def test_limit_move_and_turnover_helpers() -> None:
    import pandas as pd

    prev_bar = pd.DataFrame(
        [
            {"symbol": "sh.600001", "close": 10.0, "adjust_factor": 1.0},
            {"symbol": "sh.600002", "close": 10.0, "adjust_factor": 1.0},
            {"symbol": "sh.600003", "close": 10.0, "adjust_factor": 2.0},
        ]
    ).set_index("symbol")
    last_bar = pd.DataFrame(
        [
            {"symbol": "sh.600001", "open": 11.0, "high": 11.0, "low": 11.0, "close": 11.0, "amount": 500_000.0, "volume": 1000.0, "adjust_factor": 1.0},
            {"symbol": "sh.600002", "open": 9.0, "high": 9.0, "low": 9.0, "close": 9.0, "amount": 0.0, "volume": 2000.0, "adjust_factor": 1.0},
            {"symbol": "sh.600003", "open": 5.5, "high": 5.5, "low": 5.5, "close": 5.5, "amount": 100_000.0, "volume": 1000.0, "adjust_factor": 4.0},
        ]
    ).set_index("symbol")
    assert update_m3_snapshot._bar_is_limit_move(last_bar, prev_bar, "sh.600001", direction="up") is True
    assert update_m3_snapshot._bar_is_limit_move(last_bar, prev_bar, "sh.600002", direction="down") is True
    assert update_m3_snapshot._bar_is_limit_move(last_bar, prev_bar, "sh.600003", direction="up") is True
    assert update_m3_snapshot._bar_is_limit_move(last_bar, prev_bar, "sh.600001", direction="down") is False
    assert update_m3_snapshot._bar_turnover(last_bar, "sh.600001") == 500_000.0
    assert update_m3_snapshot._bar_turnover(last_bar, "sh.600002") == 18_000.0


def test_align_etf_prices_scales_unanchored_only() -> None:
    raw = {
        "USHJ511220": {"2026-12-24": {"open": 1.44, "close": 1.45}, "2026-12-25": {"open": 1.45, "close": 1.46}},
        "USHJ518880": {"2026-12-24": {"open": 2.79, "close": 2.80}, "2026-12-25": {"open": 2.80, "close": 2.81}},
    }
    aligned = update_m3_snapshot._align_etf_prices(
        raw,
        anchor_marks={"USHJ511220": 10.15},
        prev_date="2026-12-24",
        fallback_latest_prices={"USHJ511220": {"close": 99.0}, "USHJ518880": {"close": 7.50}},
    )
    assert aligned["USHJ511220"]["2026-12-24"]["close"] == pytest.approx(10.15)
    assert aligned["USHJ518880"]["2026-12-25"]["close"] == pytest.approx(7.50)


def test_sell_fee_notional_uses_split_adjusted_ratio() -> None:
    from datetime import date

    d = date(2026, 12, 25)
    q, px, ratio = 1000, 10.0, 2.0
    unadj_fee = update_m3_snapshot.a_share_fee_custom(q * px, d, is_sell=True, min_comm=0.0)
    adj_fee = update_m3_snapshot.a_share_fee_custom(q * px * ratio, d, is_sell=True, min_comm=0.0)
    assert adj_fee == pytest.approx(2.0 * unadj_fee, rel=1e-6)


def test_live_p63_and_p61_signals_have_no_stale_hardcoded_claims() -> None:
    p63_snap = json.loads((APP_ROOT / "public" / "data" / "p63-snapshot.json").read_text(encoding="utf-8"))
    for sid, s in p63_snap["strategies"].items():
        assert s["catastrophic_stop_pct"] == pytest.approx(0.18), f"{sid} stop_pct not decimal ratio"
    p63_sig = json.loads((APP_ROOT / "public" / "data" / "p63-signal.json").read_text(encoding="utf-8"))
    assert "Ref +39.3%" not in p63_sig["summary_markdown"]
    assert "9/9全正" not in p63_sig["summary_markdown"] or "8/9正" in p63_sig["summary_markdown"]
    p61_sig = json.loads((APP_ROOT / "public" / "data" / "p61-signal.json").read_text(encoding="utf-8"))
    assert "P61_1 1万·2槽（8/9正旗舰）" in p61_sig["summary_markdown"]
    p59_sig = json.loads((APP_ROOT / "public" / "data" / "p59-signal.json").read_text(encoding="utf-8"))
    assert p59_sig["latest_trade_date"] == "2026-12-25"


def test_p63_and_p61_badges_timeless_and_stop_ratio_consistent() -> None:
    for mod in (update_p63_snapshot, update_p61_snapshot):
        for badge in mod.STRATEGY_BADGES.values():
            assert "9/9" not in badge, f"stale hardcoded 9/9 badge: {badge}"
            assert "Ref +" not in badge, f"stale hardcoded Ref % badge: {badge}"
        assert 0.0 < mod.P63_STOP_PCT < 1.0 if hasattr(mod, "P63_STOP_PCT") else 0.0 < mod.P61_STOP_PCT < 1.0


def test_notify_mainboard_all_m3_overflow_mixed_dates_and_dedup(tmp_path: Path) -> None:
    sells_7 = [{"code": f"60000{i}", "name": f"卖股{i}", "reason_zh": "止损"} for i in range(7)]
    buys_6 = [{"code": f"00000{i}", "name": f"买股{i}", "close": 12.3} for i in range(6)]
    m3_sig = {
        "signal_id": "M3_2026-12-25_A",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": True,
        "breadth": {"pct_above_ma20_100": 9.5},
        "queued_sells": sells_7,
        "queued_buys": buys_6,
    }
    p48_stale = {"signal_id": "P48_OLD", "latest_trade_date": "2026-12-24", "has_trade_action": False}
    unified = notify_mainboard_all.build_unified_mainboard_signal(
        p63_sig={"signal_id": "P63_A", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p61_sig={"signal_id": "P61_A", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p59_sig={"signal_id": "P59_A", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p48_sig=p48_stale,
        m3_sig=m3_sig,
    )
    md = unified["summary_markdown"]
    assert "…其余 3 笔卖出（共 7 笔）见看板" in md
    assert "…其余 2 笔买入（共 6 笔）见看板" in md
    assert unified["all_dates_aligned"] is False
    assert unified["stale_families"] == ["P48"]
    assert "数据日期不一致" in md
    assert "滞后:2026-12-24" in md

    calls: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"code": 0})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    state_file = tmp_path / "mainboard_notify_state.json"
    env = {"SERVERCHAN_SENDKEY": "SCT_TEST"}
    quiet = datetime(2026, 12, 25, 23, 15, tzinfo=BEIJING_TZ)
    day = datetime(2026, 12, 25, 16, 40, tzinfo=BEIJING_TZ)

    rq = notify_mainboard_all.dispatch_mainboard_notifications(
        unified, state_path=state_file, env=env, now_bj=quiet, client=client
    )
    assert rq["skip_reason"] == "quiet_hours" and rq["sent"] == []

    r1 = notify_mainboard_all.dispatch_mainboard_notifications(
        unified, state_path=state_file, env=env, now_bj=day, client=client
    )
    assert r1["sent"] == ["serverchan"]

    # Non-action signal_id drift on same date -> skipped!
    drift = dict(unified, signal_id="MBALL_2026-12-25_DRIFTED")
    r2 = notify_mainboard_all.dispatch_mainboard_notifications(
        drift, state_path=state_file, env=env, now_bj=day, client=client
    )
    assert r2["sent"] == [] and r2["skipped"] == ["serverchan"]

    # New trade action on same date -> allowed!
    new_act = dict(unified, signal_id="MBALL_2026-12-25_NEWACT", action_keys=unified["action_keys"] + ["P63:P63_BUY"])
    r3 = notify_mainboard_all.dispatch_mainboard_notifications(
        new_act, state_path=state_file, env=env, now_bj=day, client=client
    )
    assert r3["sent"] == ["serverchan"]

    # Stale trade_date -> blocked!
    older = dict(unified, latest_trade_date="2026-12-24", signal_id="MBALL_2026-12-24_OLD")
    r4 = notify_mainboard_all.dispatch_mainboard_notifications(
        older, state_path=state_file, env=env, now_bj=day, client=client
    )
    assert r4["sent"] == [] and r4["skipped"] == ["serverchan"]
    assert len(calls) == 2


def test_wecom_markdown_truncation_cap() -> None:
    import notify_m3_signal

    heavy_line = "- **调仓** `159259` 成长100ETF 买入 100% → 0% 价格 ¥1.2345"
    heavy_md = "\n".join(heavy_line for _ in range(120))
    assert len(heavy_md.encode("utf-8")) > 4096
    truncated = notify_m3_signal._truncate_wecom_markdown(heavy_md)
    assert len(truncated.encode("utf-8")) <= 3950
    assert "打开看板" in truncated

    captured: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured.update(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"errcode": 0})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        ok, _ = notify_m3_signal._send_channel(
            client,
            "wecom",
            {"summary_title": "测试", "summary_markdown": heavy_md},
            env={"WECOM_WEBHOOK_URL": "https://qyapi.weixin.qq.com/mock"},
        )
    assert ok is True
    assert len(captured["markdown"]["content"].encode("utf-8")) <= 3950


def test_notify_mainboard_all_execution_window_and_defensive_etf_guidance() -> None:
    exec_win = "> ⏰ **执行窗口**：次日 **09:26** 先看集合竞价排雷推送，**09:30–10:00** 限价执行（先卖后买）。"
    pre_buy_hint = "  - 先卖空窗防守ETF释放资金，再按上述手数限价买入"

    # Idle signal must omit execution window
    idle = notify_mainboard_all.build_unified_mainboard_signal(
        p63_sig={"signal_id": "P63_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p61_sig={"signal_id": "P61_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p59_sig={"signal_id": "P59_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p48_sig={"signal_id": "P48_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        m3_sig={"signal_id": "M3_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
    )
    assert exec_win not in idle["summary_markdown"]

    # Active signal shows execution window right under banner + post-sell / pre-buy defensive ETF guidance
    p63_act = {
        "signal_id": "P63_ACT",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": True,
        "gate_bh_schmitt": True,
        "panic_relay_trig": False,
        "sc_b20": 0.45,
        # Sell-only with valid + zero/None lots
        "small_10k_p63_2": {
            "latest_nav": 1.2345,
            "queued_sells": [{"code": "600001", "name": "卖A", "reason_zh": "止盈"}],
            "queued_buys": [],
            "idle_etf_lots": [
                {"code": "511220", "name": "城投债ETF", "lots": 2},
                {"code": "518880", "name": "黄金ETF", "lots": 1},
                {"code": "511010", "name": "国债ETF", "lots": 0},
                {"code": "159937", "name": "黄金9999", "lots": None},
            ],
        },
        # Sell-only where no valid lots remain -> omit post-sell line
        "small_5k_p63_2": {
            "latest_nav": 1.1111,
            "queued_sells": [{"code": "600002", "name": "卖B", "reason_zh": "退出"}],
            "queued_buys": [],
            "idle_etf_lots": [{"code": "511010", "name": "国债ETF", "lots": 0}],
        },
        # Buy-only with empty held_summary -> include pre-buy defensive ETF exit hint
        "standard_8s_p63_2": {
            "latest_nav": 2.3456,
            "queued_sells": [],
            "queued_buys": [{"code": "000001", "name": "买A", "lots": 3, "close": 11.2, "sleeve": "TREND"}],
            "held_summary": [],
        },
        # Buy-only with existing holdings -> omit pre-buy defensive ETF exit hint
        "standard_4s_p63_2": {
            "latest_nav": 3.4567,
            "queued_sells": [],
            "queued_buys": [{"code": "000002", "name": "买B", "lots": 2, "close": 9.8, "sleeve": "PANIC"}],
            "held_summary": [{"code": "600009", "name": "已有股", "ret_pct": 1.5}],
        },
    }
    active = notify_mainboard_all.build_unified_mainboard_signal(
        p63_sig=p63_act,
        p61_sig={"signal_id": "P61_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p59_sig={"signal_id": "P59_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        p48_sig={"signal_id": "P48_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
        m3_sig={"signal_id": "M3_I", "latest_trade_date": "2026-12-25", "has_trade_action": False},
    )
    md = active["summary_markdown"]
    banner_line = "> **主板 5 大策略合并简报**"
    assert md.splitlines()[2].startswith(banner_line)
    assert md.splitlines()[3] == exec_win
    assert "  - 卖出成交后转入防守底仓：`511220` 城投债2手 · `518880` 黄金1手" in md
    assert md.count("卖出成交后转入防守底仓：") == 1
    assert md.count(pre_buy_hint) == 1


def test_weekly_review_workflow_contract() -> None:
    wk_wf = (WORKFLOWS_DIR / "weekly-review.yml").read_text(encoding="utf-8")
    assert 'cron: "0 12 * * 0"' in wk_wf
    assert "dry_run" in wk_wf
    assert "force_notify" in wk_wf
    assert "contents: write" in wk_wf
    assert "timeout-minutes: 5" in wk_wf
    assert "python scripts/notify_weekly_review.py $ARGS --strict" in wk_wf
    assert "id: send_notify" in wk_wf
    assert "continue-on-error: true" in wk_wf
    assert "if: steps.send_notify.outcome == 'failure'" in wk_wf
    assert "::warning::Weekly review notification failed" in wk_wf
    assert "FEISHU_RECEIVE_ID_TYPE" in wk_wf
    assert "data/weekly_notify_state.json" in wk_wf
    assert "git status --porcelain -- data/weekly_notify_state.json" in wk_wf
    assert "git pull --rebase origin main || true" not in wk_wf
    assert "git rebase --abort" in wk_wf
    assert "for attempt in 1 2 3" in wk_wf
    assert "git push" in wk_wf
