"""Schema, continuity, fail-closed, and causality parity tests for M3 cloud snapshot."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = APP_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from notify_m3_signal import (
    _serverchan_url,
    dispatch_notifications,
)
from update_m3_snapshot import (
    ALL_DISPLAY_STRATS,
    RELEASE_DATE,
    SMALL_STRATS,
    _archive_closed_trade_klines,
    _compute_period_returns,
    _compute_yearly_returns,
    _is_in_cooldown,
    build_m3_signal_digest,
    compute_weekly_dist_warn,
    validate_m3_snapshot,
)


def test_m3_snapshot_and_klines_schema_and_continuity() -> None:
    snap_path = APP_ROOT / "public" / "data" / "m3-snapshot.json"
    kl_path = APP_ROOT / "public" / "data" / "m3-klines.json"
    assert snap_path.is_file(), "m3-snapshot.json missing"
    assert kl_path.is_file(), "m3-klines.json missing"

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    klines = json.loads(kl_path.read_text(encoding="utf-8"))

    validate_m3_snapshot(snap)
    assert snap["meta"]["release_date"] == RELEASE_DATE
    assert tuple(snap["selected_strategies"]) == ALL_DISPLAY_STRATS
    assert len(snap["selected_strategies"]) == 9
    assert len(snap["strategy_groups"]) == 3
    assert set(snap["etf_latest_prices"].keys()) >= {"USHJ511010", "USHJ511220", "USHJ518880", "USHJ513100"}
    assert snap["meta"]["latest_trade_date"] >= "2026-12-07"

    for sid in ALL_DISPLAY_STRATS:
        sv = snap["strategies"][sid]
        assert len(sv["curve"]) >= 2000
        min_tr = 15 if sid in SMALL_STRATS else 200
        assert len(sv["trades"]) >= min_tr
        bid = sv["benchmark_id"]
        if bid:
            bcurve = snap["benchmarks"][bid]["curve"]
            assert bcurve[-1][0] == snap["meta"]["latest_trade_date"], (
                f"{bid} curve ends {bcurve[-1][0]} != {snap['meta']['latest_trade_date']}"
            )
        # Verify every trade has a K-line window covering entry_date and exit_date
        for tr in sv["trades"]:
            kk = tr["kline_key"]
            assert kk in klines, f"Missing K-line for {kk}"
            bars = klines[kk]
            assert len(bars) >= 5
            d_min, d_max = bars[0][0], bars[-1][0]
            assert d_min <= tr["entry_date"] <= d_max
            assert d_min <= tr["exit_date"] <= d_max


def test_validate_m3_snapshot_fail_closed() -> None:
    bad = {
        "meta": {"release_date": "2020-01-01"},
        "breadth": {"latest_pct_above_ma20": 0.5},
        "strategies": {},
    }
    with pytest.raises(ValueError, match="release_date"):
        validate_m3_snapshot(bad)

    bad2 = {
        "meta": {"release_date": RELEASE_DATE},
        "breadth": {"latest_pct_above_ma20": 1.5},
        "strategies": {s: {"curve": [["2026-01-01", 1.0]]} for s in ALL_DISPLAY_STRATS},
    }
    with pytest.raises(ValueError, match="breadth"):
        validate_m3_snapshot(bad2)


def test_weekly_dist_warn_strictly_causal() -> None:
    dates = pd.bdate_range("2026-01-02", periods=90).date
    px = np.linspace(20.0, 15.0, len(dates))
    df1 = pd.DataFrame(
        {
            "trade_date": dates,
            "hfq_open": px + 0.1,
            "hfq_high": px + 0.4,
            "hfq_low": px - 0.4,
            "hfq_close": px,
            "volume": np.full(len(dates), 1e6),
        }
    )
    assert isinstance(compute_weekly_dist_warn(df1), bool)
    assert compute_weekly_dist_warn(df1.head(15)) is False


def test_m3_signal_json_compact_and_consistent() -> None:
    snap = json.loads((APP_ROOT / "public" / "data" / "m3-snapshot.json").read_text(encoding="utf-8"))
    sig_path = APP_ROOT / "public" / "data" / "m3-signal.json"
    assert sig_path.is_file(), "m3-signal.json missing"
    assert sig_path.stat().st_size < 15_000
    sig = json.loads(sig_path.read_text(encoding="utf-8"))
    assert sig["latest_trade_date"] == snap["meta"]["latest_trade_date"]
    assert isinstance(sig["has_trade_action"], bool)
    assert sig["summary_markdown"].strip()
    assert len(sig["strategies"]) == 9
    assert sig["small_capital_10k"] is not None
    assert sig["small_capital_5k"] is not None
    assert "511220" in sig["summary_markdown"]
    assert "1万" in sig["summary_markdown"]
    assert "5千" in sig["summary_markdown"]


def test_build_m3_signal_digest_buy_and_sell_actions() -> None:
    base_snap = json.loads((APP_ROOT / "public" / "data" / "m3-snapshot.json").read_text(encoding="utf-8"))
    idle_sig = build_m3_signal_digest(base_snap)
    assert idle_sig["urgency"] == "HOLD_IDLE"
    assert idle_sig["has_trade_action"] is False

    buy_snap = copy.deepcopy(base_snap)
    buy_snap["breadth"]["latest_pct_above_ma20"] = 0.085
    buy_snap["strategies"]["M3_BOND70_GOLD30"]["action"] = {
        "code": "ENTER_M3_PANIC",
        "label": "触发冰点买入（2只）",
        "detail": "冰点触发",
        "queued_buys": [
            {"symbol": "sh.600519", "name": "贵州茅台", "close": 1400.0, "ep": 0.05, "roe": 25.0, "dist_ma20": -0.11},
            {"symbol": "sz.000858", "name": "五粮液", "close": 130.0, "ep": 0.07, "roe": 22.0, "dist_ma20": -0.13},
        ],
        "queued_sells": [],
    }
    buy_sig = build_m3_signal_digest(buy_snap)
    assert buy_sig["has_trade_action"] is True
    assert buy_sig["urgency"] == "ACTION_REQUIRED"
    assert buy_sig["signal_id"] != idle_sig["signal_id"]
    assert "600519" in buy_sig["summary_markdown"]
    assert "000858" in buy_sig["summary_markdown"]

    sell_snap = copy.deepcopy(base_snap)
    sell_snap["strategies"]["M3_BOND70_GOLD30"]["held_stocks"] = [
        {
            "symbol": "sz.000430",
            "name": "张家界",
            "entry_date": "2026-11-23",
            "entry_px": 5.18,
            "current_px": 6.39,
            "hold_days": 13,
            "unrealized_ret_pct": 23.06,
            "queued_sell_reason": "BREADTH_NORM",
        }
    ]
    sell_snap["strategies"]["M3_BOND70_GOLD30"]["action"] = {
        "code": "EXIT_TO_DEFENSIVE",
        "label": "触发宽度修复 · 整篮子止盈切换",
        "detail": "情绪修复",
        "queued_buys": [],
        "queued_sells": [{"symbol": "sz.000430", "signal_date": "2026-12-18", "reason": "BREADTH_NORM"}],
    }
    sell_sig = build_m3_signal_digest(sell_snap)
    assert sell_sig["has_trade_action"] is True
    assert sell_sig["urgency"] == "ACTION_REQUIRED"
    assert sell_sig["signal_id"] != buy_sig["signal_id"]
    assert "000430" in sell_sig["summary_markdown"]
    assert "宽度修复止盈" in sell_sig["summary_markdown"]


def test_notify_m3_signal_channels_dedup_and_modes(tmp_path: Path) -> None:
    calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        calls.append((str(req.url), body, dict(req.headers)))
        url = str(req.url)
        if "pushplus" in url:
            return httpx.Response(200, json={"code": 200})
        if "wxpusher" in url:
            return httpx.Response(200, json={"code": 1000})
        if "qyapi.weixin" in url:
            return httpx.Response(200, json={"errcode": 0})
        return httpx.Response(200, json={"code": 0})

    transport = httpx.MockTransport(handler)
    state_file = tmp_path / "notify_state.json"

    idle_signal = {
        "signal_id": "2026-12-18|HOLD_DEFENSIVE|B:|S:|R:",
        "latest_trade_date": "2026-12-18",
        "has_trade_action": False,
        "summary_title": "【M3空窗期】2026-12-18",
        "summary_markdown": "**空窗期**",
    }
    action_signal = {
        "signal_id": "2026-12-21|ENTER_M3_PANIC|B:600519|S:|R:",
        "latest_trade_date": "2026-12-21",
        "has_trade_action": True,
        "summary_title": "【M3买入提醒】2026-12-21",
        "summary_markdown": "**买入 600519**",
    }

    # 1. No channels configured
    res_none = dispatch_notifications(idle_signal, state_path=state_file, env={})
    assert res_none["sent"] == []
    assert calls == []

    env = {
        "OPENCLAW_WEBHOOK_URL": "https://claw.example.com/hook",
        "OPENCLAW_WEBHOOK_TOKEN": "tok-123",
        "SERVERCHAN_SENDKEY": "sctp12345tabc",
        "PUSHPLUS_TOKEN": "pp-tok",
        "WXPUSHER_APP_TOKEN": "AT_xxx",
        "WXPUSHER_UID": "UID_xxx",
        "WECOM_WEBHOOK_URL": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k",
        "FEISHU_WEBHOOK_URL": "https://open.feishu.cn/open-apis/bot/v2/hook/h",
    }
    assert _serverchan_url("SCT999") == "https://sctapi.ftqq.com/SCT999.send"
    assert _serverchan_url("sctp12345tabc") == "https://12345.push.ft07.com/send/sctp12345tabc.send"

    with httpx.Client(transport=transport) as client:
        # 2. action_only skips idle signal
        r_skip = dispatch_notifications(idle_signal, state_path=state_file, env=env, mode="action_only", client=client)
        assert r_skip["sent"] == []
        assert len(r_skip["skipped"]) == 6
        assert calls == []

        # 3. action signal sends to all 6 channels
        r_send = dispatch_notifications(action_signal, state_path=state_file, env=env, mode="action_only", client=client)
        assert len(r_send["sent"]) == 6
        assert len(calls) == 6
        claw_call = next(c for c in calls if "claw.example.com" in c[0])
        assert claw_call[2].get("authorization") == "Bearer tok-123"
        assert claw_call[1]["signal"]["signal_id"] == action_signal["signal_id"]

        # 4. Duplicate signal_id is skipped per channel
        r_dup = dispatch_notifications(action_signal, state_path=state_file, env=env, mode="daily", client=client)
        assert r_dup["sent"] == []
        assert len(r_dup["skipped"]) == 6
        assert len(calls) == 6

        # 5. force=True bypasses dedup & mode
        r_force = dispatch_notifications(idle_signal, state_path=state_file, env=env, mode="action_only", force=True, client=client)
        assert len(r_force["sent"]) == 6
        assert len(calls) == 12


def test_dynamic_yearly_and_period_returns() -> None:
    # Exact calendar-anchored period return lookback (including leap-year / month-end clamping)
    curve = [
        ["2025-12-18", 1.00],
        ["2026-09-18", 1.10],
        ["2026-11-18", 1.20],
        ["2026-12-17", 1.25],
        ["2026-12-18", 1.30],
    ]
    pr = _compute_period_returns(curve)
    assert pr["d1"] == pytest.approx(1.30 / 1.25 - 1.0, abs=1e-6)
    assert pr["m1"] == pytest.approx(1.30 / 1.20 - 1.0, abs=1e-6)
    assert pr["m3"] == pytest.approx(1.30 / 1.10 - 1.0, abs=1e-6)
    assert pr["y1"] == pytest.approx(1.30 / 1.00 - 1.0, abs=1e-6)
    assert pr["all"] == pytest.approx(1.30 / 1.00 - 1.0, abs=1e-6)

    # Insufficient history returns None for missing anchors
    short_pr = _compute_period_returns([["2026-12-17", 1.0], ["2026-12-18", 1.02]])
    assert short_pr["d1"] == pytest.approx(0.02, abs=1e-6)
    assert short_pr["m1"] is None
    assert short_pr["m3"] is None
    assert short_pr["y1"] is None
    assert short_pr["all"] == pytest.approx(0.02, abs=1e-6)

    # Dynamic yearly returns include post-2026-12-07 forward points and future years
    yr_curve = [
        ["2025-12-31", 1.20],
        ["2026-12-07", 1.32],
        ["2026-12-18", 1.44],
        ["2027-01-15", 1.584],
    ]
    yrs = _compute_yearly_returns(yr_curve)
    assert yrs["2025"] == 20.0
    assert yrs["2026"] == pytest.approx((1.44 / 1.20 - 1.0) * 100.0, abs=0.01)
    assert yrs["2027"] == pytest.approx((1.584 / 1.44 - 1.0) * 100.0, abs=0.01)

    # Live snapshot exposes dynamic yearly_ret_pct, latest_daily_return, and period_returns
    snap = json.loads((APP_ROOT / "public" / "data" / "m3-snapshot.json").read_text(encoding="utf-8"))
    for sid in ALL_DISPLAY_STRATS:
        sv = snap["strategies"][sid]
        expected_yrs = _compute_yearly_returns(sv["curve"])
        assert sv["yearly_ret_pct"] == expected_yrs, f"{sid}: yearly_ret_pct not dynamic"
        expected_pr = _compute_period_returns(sv["curve"])
        assert sv["period_returns"] == expected_pr, f"{sid}: period_returns mismatch"
        assert set(sv["period_returns"].keys()) == {"d1", "m1", "m3", "y1", "all"}
        assert sv["latest_daily_return"] == expected_pr["d1"]
        assert all(isinstance(v, float) for v in sv["period_returns"].values())


def test_kline_archival_persistence_and_no_rollover_loss() -> None:
    def _mk_bars(dates: list[str]) -> list[list[Any]]:
        return [[d, 10.0, 10.2, 9.8, 10.1, 1000, 10.0] for d in dates]

    old_key = "sh.600001|2026-01-05|2026-01-15"
    new_key = "sz.000002|2026-11-23|2026-12-11"
    hist_klines = {
        old_key: _mk_bars(["2026-01-05", "2026-01-15"] + [f"2026-02-{i:02d}" for i in range(1, 17)]),
        new_key: _mk_bars(["2026-11-23", "2026-12-11", "2026-12-14", "2026-12-15"]),
    }
    closed_trades = [
        {"kline_key": old_key, "exit_date": "2026-01-15"},
        {"kline_key": new_key, "exit_date": "2026-12-11"},
    ]
    # Simulate rolling bars having dropped old_key entirely while new_key gained more post-exit bars
    fresh_klines = {
        new_key: _mk_bars(["2026-11-23", "2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"]),
    }
    archived, changed = _archive_closed_trade_klines(hist_klines, fresh_klines, closed_trades, min_post_exit_bars=15)
    assert changed == 1
    assert old_key in archived, "Archived key must never be dropped after rollover"
    assert len(archived[old_key]) == 18
    assert len(archived[new_key]) == 6

    # Once a window already has >= 15 post-exit bars, a shorter fresh window must NOT overwrite it
    shorter_fresh = {old_key: _mk_bars(["2026-01-15"])}
    archived2, changed2 = _archive_closed_trade_klines(archived, shorter_fresh, closed_trades, min_post_exit_bars=15)
    assert changed2 == 0
    assert len(archived2[old_key]) == 18


def test_exact_trading_day_cooldown_across_holiday() -> None:
    # Exit on Friday before a 7-day holiday gap: natural days > 7, trading days = 2 -> STILL in cooldown!
    bar_dates = ["2026-09-29", "2026-09-30", "2026-10-08", "2026-10-09", "2026-10-12", "2026-10-13"]
    idx_map = {d: i for i, d in enumerate(bar_dates)}
    assert _is_in_cooldown("2026-09-30", "2026-10-08", idx_map, cooldown_days=5) is True
    assert _is_in_cooldown("2026-09-30", "2026-10-09", idx_map, cooldown_days=5) is True
    # On 2026-10-12 (idx=4), next open exec_idx=5; 5 - 1 = 4 < 5 -> still in cooldown
    assert _is_in_cooldown("2026-09-30", "2026-10-12", idx_map, cooldown_days=5) is True
    # On 2026-10-13 (idx=5), next open exec_idx=6; 6 - 1 = 5 >= 5 -> eligible
    assert _is_in_cooldown("2026-09-30", "2026-10-13", idx_map, cooldown_days=5) is False
    assert _is_in_cooldown(None, "2026-10-13", idx_map, cooldown_days=5) is False


def test_m3_signal_includes_daily_returns() -> None:
    sig_path = APP_ROOT / "public" / "data" / "m3-signal.json"
    sig = json.loads(sig_path.read_text(encoding="utf-8"))
    assert sig_path.stat().st_size < 15_000
    assert len(sig["strategies"]) == 9
    summary_section = sig["summary_markdown"].split("**9套策略最新净值一览：**", 1)[1]
    for sc in sig["strategies"]:
        assert isinstance(sc.get("latest_daily_return_pct"), float)
        assert f"{sc['latest_daily_return_pct']:+.2f}%" in summary_section
        assert f"{sc['latest_nav']:.4f}" in summary_section
