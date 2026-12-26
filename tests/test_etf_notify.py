"""Tests for unified ETF+M3 daily notification builder, quiet hours, smart dedup, and PNG cards."""

from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = APP_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from notify_etf_daily import _diff_weights, build_etf_signal, dispatch_etf_notifications
from render_notify_charts import render_etf_daily_card, render_m3_daily_card

GV100_SNAPSHOT = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
M3_SNAPSHOT = APP_ROOT / "public" / "data" / "m3-snapshot.json"
M3_SIGNAL = APP_ROOT / "public" / "data" / "m3-signal.json"
CST = timezone(timedelta(hours=8))


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_diff_weights_partial_rebalance() -> None:
    prev = [
        {"code": "511010", "name": "国债ETF", "weight": 0.5},
        {"code": "512800", "name": "银行ETF", "weight": 0.5},
    ]
    curr = [
        {"code": "511010", "name": "国债ETF", "weight": 0.5},
        {"code": "512800", "name": "银行ETF", "weight": 0.25},
        {"code": "159915", "name": "创业板ETF", "weight": 0.25},
    ]
    diffs = {d["code"]: d for d in _diff_weights(prev, curr)}
    assert diffs["511010"]["kind"] == "保留"
    assert diffs["512800"]["kind"] == "减仓"
    assert diffs["159915"]["kind"] == "买入"


def test_build_etf_signal_normal_switch_and_m3_digest() -> None:
    snap = _load_json(GV100_SNAPSHOT)
    m3_sig = _load_json(M3_SIGNAL)
    hold_snap = copy.deepcopy(snap)
    hold_snap["gv100"]["etf_basis"]["live_signal"]["signal_changed_today"] = False
    for sk in ("a3_live_signal", "f5_live_signal", "f3_live_signal"):
        if isinstance(hold_snap["gv100"]["etf_basis"].get(sk), dict):
            hold_snap["gv100"]["etf_basis"][sk]["signal_changed_today"] = False
    for f in hold_snap["focus_strategies"]:
        f["changed_today"] = False

    sig = build_etf_signal(hold_snap, chart_version="abc123", m3_signal=m3_sig)
    assert sig["latest_trade_date"] == hold_snap["meta"]["latest_trade_date"]
    assert sig["all_cn_dates_aligned"] is True
    assert 0 < len(sig["summary_short"]) <= 64
    assert "wangqiuquan.github.io/gv100-public/data/charts/etf-daily-card.png?v=abc123" in sig["summary_markdown"]
    assert "成长100 × 价值100" in sig["summary_markdown"]
    assert "A3 成长快退" in sig["summary_markdown"]
    assert "实盘精选" in sig["summary_markdown"]
    assert "主板冰点狙击 M3 / S14 速览" in sig["summary_markdown"]
    assert "免VPN直连" in sig["summary_markdown"]
    assert "今日调仓操作指令" not in sig["summary_markdown"]
    assert "每日总览" in sig["summary_title"]
    for f in hold_snap["focus_strategies"]:
        assert f["id"] in sig["summary_markdown"]

    # Simulated A3 single switch triggers formal action block & title
    a3_sw_snap = copy.deepcopy(hold_snap)
    a3_sw_snap["gv100"]["etf_basis"]["a3_live_signal"]["signal_changed_today"] = True
    a3_sw_sig = build_etf_signal(a3_sw_snap, chart_version="a3test")
    assert a3_sw_sig["has_trade_action"] is True
    assert "A3：" in a3_sw_sig["summary_title"]
    assert "A3 成长快退" in a3_sw_sig["summary_markdown"]
    assert a3_sw_sig["summary_markdown"].index("今日调仓操作指令") < a3_sw_sig["summary_markdown"].index("![ETF每日战报]")

    # Simulated single switch (action block ABOVE chart with exact sell/buy/when/how)
    one_sw = copy.deepcopy(hold_snap)
    one_sw["focus_strategies"][4]["changed_today"] = True
    one_sw["focus_strategies"][4]["previous_weights"] = [
        {"symbol": "TLT", "code": "TLT", "name": "美长债TLT", "weight": 1.0}
    ]
    one_sw["focus_strategies"][4]["current_weights"] = [
        {"symbol": "USHJ511010", "code": "511010", "name": "国债ETF", "weight": 1.0}
    ]
    sw1 = build_etf_signal(one_sw, chart_version="xyz789")
    assert sw1["has_trade_action"] is True
    assert 0 < len(sw1["summary_short"]) <= 64
    assert "卖美长债TLT" in sw1["summary_title"]
    assert "511010" in sw1["summary_title"]
    md1 = sw1["summary_markdown"]
    assert md1.index("今日调仓操作指令") < md1.index("![ETF每日战报]")
    assert "**卖出**" in md1 and "TLT" in md1
    assert "**买入**" in md1 and "511010" in md1
    assert "什么时候调" in md1
    assert "怎么调" in md1
    assert "小资金提示" in md1 and "511220 城投债" in md1


def test_focus_511010_small_cap_bond_tip_boundary() -> None:
    snap = copy.deepcopy(_load_json(GV100_SNAPSHOT))
    eb = snap["gv100"]["etf_basis"]
    eb["live_signal"]["signal_changed_today"] = False
    for sk in ("a3_live_signal", "f5_live_signal", "f3_live_signal"):
        if isinstance(eb.get(sk), dict):
            eb[sk]["signal_changed_today"] = False
    for f in snap["focus_strategies"]:
        f["changed_today"] = False

    tip = "> - **小资金提示**：<3万买不起 511010(≈1.4万/手)时，有免五可用 511220 城投债(≈1千/手)替代，无免五优先 1,000元起逆回购。"

    # 1. Increasing USHJ511010 weight (> +0.005) triggers the tip
    s_buy = copy.deepcopy(snap)
    s_buy["focus_strategies"][0]["changed_today"] = True
    s_buy["focus_strategies"][0]["previous_weights"] = [
        {"symbol": "CASH", "code": "CASH", "name": "现金", "weight": 1.0}
    ]
    s_buy["focus_strategies"][0]["current_weights"] = [
        {"symbol": "USHJ511010", "code": "USHJ511010", "name": "国债ETF", "weight": 0.5},
        {"symbol": "CASH", "code": "CASH", "name": "现金", "weight": 0.5},
    ]
    assert tip in build_etf_signal(s_buy)["summary_markdown"]

    # 2. Tiny drift (<= +0.005) does not trigger the tip
    s_tiny = copy.deepcopy(snap)
    s_tiny["focus_strategies"][0]["changed_today"] = True
    s_tiny["focus_strategies"][0]["previous_weights"] = [
        {"symbol": "USHJ511010", "code": "511010", "name": "国债ETF", "weight": 0.500},
        {"symbol": "CASH", "code": "CASH", "name": "现金", "weight": 0.500},
    ]
    s_tiny["focus_strategies"][0]["current_weights"] = [
        {"symbol": "USHJ511010", "code": "511010", "name": "国债ETF", "weight": 0.504},
        {"symbol": "CASH", "code": "CASH", "name": "现金", "weight": 0.496},
    ]
    assert tip not in build_etf_signal(s_tiny)["summary_markdown"]

    # 3. Selling 511010 does not trigger the tip
    s_sell = copy.deepcopy(snap)
    s_sell["focus_strategies"][0]["changed_today"] = True
    s_sell["focus_strategies"][0]["previous_weights"] = [
        {"symbol": "USHJ511010", "code": "511010", "name": "国债ETF", "weight": 1.0}
    ]
    s_sell["focus_strategies"][0]["current_weights"] = [
        {"symbol": "CASH", "code": "CASH", "name": "现金", "weight": 1.0}
    ]
    assert tip not in build_etf_signal(s_sell)["summary_markdown"]


def test_dispatch_quiet_hours_mixed_dates_and_smart_dedup(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append({"url": str(request.url), "body": json.loads(request.content.decode("utf-8"))})
        return httpx.Response(200, json={"code": 0})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    state_file = tmp_path / "gv100_notify_state.json"
    env = {"SERVERCHAN_SENDKEY": "SCT_TEST_KEY"}
    daytime = datetime(2026, 12, 22, 16, 30, tzinfo=CST)
    midnight = datetime(2026, 12, 23, 0, 43, tzinfo=CST)

    snap = _load_json(GV100_SNAPSHOT)
    hold_snap = copy.deepcopy(snap)
    hold_snap["gv100"]["etf_basis"]["live_signal"]["signal_changed_today"] = False
    for sk in ("a3_live_signal", "f5_live_signal", "f3_live_signal"):
        if isinstance(hold_snap["gv100"]["etf_basis"].get(sk), dict):
            hold_snap["gv100"]["etf_basis"][sk]["signal_changed_today"] = False
    for f in hold_snap["focus_strategies"]:
        f["changed_today"] = False
    hold_sig = build_etf_signal(hold_snap)

    # 1. Quiet hours blocks 00:43 midnight run
    rq = dispatch_etf_notifications(hold_sig, state_path=state_file, env=env, now_bj=midnight, client=client)
    assert rq["sent"] == []
    assert rq["skip_reason"] == "quiet_hours"

    # 2. Mixed CN dates blocks alert
    mixed_sig = copy.deepcopy(hold_sig)
    mixed_sig["all_cn_dates_aligned"] = False
    rm = dispatch_etf_notifications(mixed_sig, state_path=state_file, env=env, now_bj=daytime, client=client)
    assert rm["sent"] == []
    assert rm["skip_reason"] == "mixed_dates"

    # 3. Daytime sends once (and includes Server酱 short preview summary)
    r1 = dispatch_etf_notifications(hold_sig, state_path=state_file, env=env, now_bj=daytime, client=client)
    assert r1["sent"] == ["serverchan"]
    assert calls[0]["body"].get("short") == hold_sig["summary_short"]

    # 4. Same trade_date with different signal_id hash but NO new switches -> skipped!
    same_no_new = copy.deepcopy(hold_sig)
    same_no_new["signal_id"] = hold_sig["signal_id"] + "|diff"
    r2 = dispatch_etf_notifications(same_no_new, state_path=state_file, env=env, now_bj=daytime, client=client)
    assert r2["sent"] == []
    assert r2["skipped"] == ["serverchan"]

    # 5. Same trade_date WITH a genuinely new switch (e.g. overnight US+CN B2_5) -> allowed!
    new_sw = copy.deepcopy(hold_sig)
    new_sw["signal_id"] = hold_sig["signal_id"] + "|B2_5_NEW"
    new_sw["switched_ids"] = ["B2_5"]
    new_sw["switched_names"] = ["B2_5"]
    new_sw["has_trade_action"] = True
    r3 = dispatch_etf_notifications(new_sw, state_path=state_file, env=env, now_bj=daytime, client=client)
    assert r3["sent"] == ["serverchan"]

    # 6. Force bypasses quiet hours and dedup
    r4 = dispatch_etf_notifications(new_sw, state_path=state_file, env=env, force=True, now_bj=midnight, client=client)
    assert r4["sent"] == ["serverchan"]
    assert len(calls) == 3


def test_render_notify_charts_produce_valid_png(tmp_path: Path) -> None:
    gv_snap = _load_json(GV100_SNAPSHOT)
    m3_snap = _load_json(M3_SNAPSHOT)
    m3_sig = _load_json(M3_SIGNAL)

    etf_out = tmp_path / "etf-daily-card.png"
    etf_hold_out = tmp_path / "etf-hold-card.png"
    m3_out = tmp_path / "m3-daily-card.png"
    m3_buy_out = tmp_path / "m3-buy-card.png"

    render_etf_daily_card(gv_snap, etf_out, m3_signal=m3_sig)
    hold_snap = copy.deepcopy(gv_snap)
    hold_snap["gv100"]["etf_basis"]["live_signal"]["signal_changed_today"] = False
    for sk in ("a3_live_signal", "f5_live_signal", "f3_live_signal"):
        if isinstance(hold_snap["gv100"]["etf_basis"].get(sk), dict):
            hold_snap["gv100"]["etf_basis"][sk]["signal_changed_today"] = False
    for f in hold_snap["focus_strategies"]:
        f["changed_today"] = False
    render_etf_daily_card(hold_snap, etf_hold_out)

    render_m3_daily_card(m3_snap, m3_out)
    buy_snap = copy.deepcopy(m3_snap)
    buy_snap["breadth"]["latest_pct_above_ma20"] = 0.085
    buy_snap["strategies"]["M3_BOND70_GOLD30"]["action"] = {
        "code": "ENTER_M3_PANIC",
        "label": "触发冰点买入（2只）",
        "detail": "冰点触发",
        "queued_buys": [
            {"symbol": "sh.600519", "name": "贵州茅台", "close": 1400.0},
            {"symbol": "sz.000858", "name": "五粮液", "close": 130.0},
        ],
        "queued_sells": [],
    }
    buy_snap["strategies"]["S14_5K_CB70_G30"]["latest_daily_return"] = 0.0185
    buy_snap["strategies"]["S14_10K_CB70_G30"]["latest_daily_return"] = -0.0062
    render_m3_daily_card(buy_snap, m3_buy_out)

    for p in (etf_out, etf_hold_out, m3_out, m3_buy_out):
        assert p.is_file()
        raw = p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20_000


def test_build_etf_signal_f5_single_switch_instruction(tmp_path: Path) -> None:
    snap = copy.deepcopy(_load_json(GV100_SNAPSHOT))
    eb = snap["gv100"]["etf_basis"]
    eb["live_signal"]["signal_changed_today"] = False
    if isinstance(eb.get("a3_live_signal"), dict):
        eb["a3_live_signal"]["signal_changed_today"] = False
    if isinstance(eb.get("f3_live_signal"), dict):
        eb["f3_live_signal"]["signal_changed_today"] = False
    for f in snap["focus_strategies"]:
        f["changed_today"] = False

    eb["f5_live_signal"] = {
        "id": "F5_DYN_DEFENSE",
        "current_weights": [
            {"symbol": "USZJ159263", "code": "159263", "name": "价值100", "weight": 0.5},
            {"symbol": "USHJ511010", "code": "511010", "name": "国债ETF", "weight": 0.5},
        ],
        "previous_weights": [
            {"symbol": "USZJ159263", "code": "159263", "name": "价值100", "weight": 1.0},
        ],
        "equity_weight": 0.5,
        "equity_side": "V",
        "vol20_held": 0.37,
        "brake_tier": 1,
        "bear_cap_active": False,
        "signal_changed_today": True,
        "last_switch_date": snap["meta"]["latest_trade_date"],
        "state_summary": "风控50% · 价值10050% + 国债50%",
        "small_cap_bond_note": "1万小资金国债511010单手超1万，实盘可用城投债511220替代",
    }
    eb["strategy_returns"]["F5_DYN_DEFENSE"] = {"d1": 0.004, "m1": 0.02, "m3": 0.05, "y1": 0.21, "all": 0.22}

    sig = build_etf_signal(snap)
    assert sig["has_trade_action"] is True
    assert "F5 金纳债防守" in sig["summary_title"]
    assert "511010" in sig["summary_markdown"]
    assert "511220" in sig["summary_markdown"]
    assert "F5" in sig["switched_ids"]

    card_path = tmp_path / "etf-f5-card.png"
    render_etf_daily_card(snap, card_path)
    assert card_path.is_file() and card_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_notify_etf_mixed_eb_date_none_summary_intraday_weights_and_cash(tmp_path: Path) -> None:
    snap = copy.deepcopy(_load_json(GV100_SNAPSHOT))
    eb = snap["gv100"]["etf_basis"]
    eb["live_signal"]["signal_changed_today"] = False
    if isinstance(eb.get("a3_live_signal"), dict):
        eb["a3_live_signal"]["signal_changed_today"] = False
    if isinstance(eb.get("f3_live_signal"), dict):
        eb["f3_live_signal"]["signal_changed_today"] = False
    for f in snap["focus_strategies"]:
        f["changed_today"] = False

    # 1. Mixed etf_basis latest_date must fail alignment check
    lag_snap = copy.deepcopy(snap)
    lag_snap["gv100"]["etf_basis"]["latest_date"] = "2020-01-02"
    assert build_etf_signal(lag_snap)["all_cn_dates_aligned"] is False

    # 2. None state_summary on F5/F3 must not render literal "None", and CASH wording is natural
    eb["f5_live_signal"]["signal_changed_today"] = True
    eb["f5_live_signal"]["state_summary"] = None
    eb["f5_live_signal"]["previous_weights"] = [{"symbol": "CASH", "code": "CASH", "name": "现金", "weight": 1.0}]
    eb["f5_live_signal"]["current_weights"] = [{"symbol": "USZJ159263", "code": "159263", "name": "价值100", "weight": 1.0}]
    sig1 = build_etf_signal(snap, m3_signal={"latest_trade_date": "2020-01-02", "breadth": {"pct_above_ma20_100": 25.0}})
    assert "None" not in sig1["summary_title"]
    assert "目标调整" in sig1["summary_title"]
    assert "动用现金" in sig1["summary_markdown"]
    assert "卖出**：现金" not in sig1["summary_markdown"]
    assert "M3数据滞后" in sig1["summary_markdown"]

    # 3. Same-day target-weight update on already-switched F5 triggers re-notify via switched_sigs
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"code": 0})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    state_file = tmp_path / "gv100_notify_state.json"
    env = {"SERVERCHAN_SENDKEY": "SCT_TEST_KEY"}
    daytime = datetime(2026, 12, 25, 16, 40, tzinfo=CST)

    r1 = dispatch_etf_notifications(sig1, state_path=state_file, env=env, now_bj=daytime, client=client)
    assert r1["sent"] == ["serverchan"]

    snap2 = copy.deepcopy(snap)
    snap2["gv100"]["etf_basis"]["f5_live_signal"]["current_weights"] = [
        {"symbol": "USHJ511010", "code": "511010", "name": "国债ETF", "weight": 0.5},
        {"symbol": "USHJ518880", "code": "518880", "name": "黄金ETF", "weight": 0.5},
    ]
    sig2 = build_etf_signal(snap2)
    r2 = dispatch_etf_notifications(sig2, state_path=state_file, env=env, now_bj=daytime, client=client)
    assert r2["sent"] == ["serverchan"]
    assert len(calls) == 2


def test_render_etf_daily_card_handles_none_nan_d1_and_none_lots(tmp_path: Path) -> None:
    snap = copy.deepcopy(_load_json(GV100_SNAPSHOT))
    eb = snap["gv100"]["etf_basis"]
    eb["strategy_returns"]["R3_REGRESS_MOM"]["d1"] = float("nan")
    if "F5_DYN_DEFENSE" in eb["strategy_returns"]:
        eb["strategy_returns"]["F5_DYN_DEFENSE"]["d1"] = None
    m3_sig = {
        "latest_trade_date": snap["meta"]["latest_trade_date"],
        "breadth": {"pct_above_ma20_100": 30.0},
        "small_capital_10k": {"idle_etf_lots": [{"code": "511220", "lots": None}]},
        "small_capital_5k": {"idle_etf_lots": [{"code": "511220", "lots": 2}]},
    }
    out = tmp_path / "etf-nan-card.png"
    render_etf_daily_card(snap, out, m3_signal=m3_sig)
    assert out.is_file() and out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
