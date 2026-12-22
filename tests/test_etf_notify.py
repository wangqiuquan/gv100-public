"""Tests for ETF daily notification builder, dedup logic, and PNG card rendering."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import httpx

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = APP_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from notify_etf_daily import _diff_weights, build_etf_signal, dispatch_etf_notifications  # noqa: E402
from render_notify_charts import render_etf_daily_card, render_m3_daily_card  # noqa: E402

GV100_SNAPSHOT = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
M3_SNAPSHOT = APP_ROOT / "public" / "data" / "m3-snapshot.json"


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


def test_build_etf_signal_normal_and_switch() -> None:
    snap = _load_json(GV100_SNAPSHOT)
    # Build clean hold baseline (clear changed_today flags regardless of live day)
    hold_snap = copy.deepcopy(snap)
    hold_snap["gv100"]["etf_basis"]["live_signal"]["signal_changed_today"] = False
    for f in hold_snap["focus_strategies"]:
        f["changed_today"] = False

    sig = build_etf_signal(hold_snap, chart_version="abc123")
    assert sig["latest_trade_date"] == hold_snap["meta"]["latest_trade_date"]
    assert "wangqiuquan.github.io/gv100-public/data/charts/etf-daily-card.png?v=abc123" in sig["summary_markdown"]
    assert "成长100 × 价值100" in sig["summary_markdown"]
    assert "实盘精选" in sig["summary_markdown"]
    assert "免VPN直连" in sig["summary_markdown"]
    assert "今日调仓操作指令" not in sig["summary_markdown"]
    for f in hold_snap["focus_strategies"]:
        assert f["id"] in sig["summary_markdown"]

    # Simulated single switch (must show action block ABOVE chart with exact sell/buy/when/how)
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
    assert "卖美长债TLT" in sw1["summary_title"]
    assert "511010" in sw1["summary_title"]
    md1 = sw1["summary_markdown"]
    assert md1.index("今日调仓操作指令") < md1.index("![ETF每日战报]")
    assert "**卖出**" in md1 and "TLT" in md1
    assert "**买入**" in md1 and "511010" in md1
    assert "什么时候调" in md1
    assert "怎么调" in md1

    # Simulated multi switch on R3 + V3_3
    sw_snap = copy.deepcopy(hold_snap)
    sw_snap["gv100"]["etf_basis"]["live_signal"]["signal_changed_today"] = True
    sw_snap["gv100"]["etf_basis"]["live_signal"]["current_side"] = "V"
    sw_snap["gv100"]["etf_basis"]["live_signal"]["current_code"] = "159263"
    sw_snap["gv100"]["etf_basis"]["live_signal"]["current_label"] = "价值100 ETF"
    sw_snap["focus_strategies"][0]["changed_today"] = True
    sw_snap["focus_strategies"][0]["current_weights"] = [
        {"symbol": "511010", "code": "511010", "name": "国债ETF", "weight": 1.0}
    ]
    sw_sig = build_etf_signal(sw_snap, chart_version="def456")
    assert sw_sig["has_trade_action"] is True
    assert sw_sig["signal_id"] != sig["signal_id"]
    assert "ETF调仓" in sw_sig["summary_title"]
    assert "R3 成长100×价值100 回归轮动" in sw_sig["summary_markdown"]
    assert "511010" in sw_sig["summary_markdown"]


def test_dispatch_etf_notifications_dedup_and_modes(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append({"url": str(request.url), "body": json.loads(request.content.decode("utf-8"))})
        return httpx.Response(200, json={"code": 0})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    state_file = tmp_path / "gv100_notify_state.json"
    env = {"SERVERCHAN_SENDKEY": "SCT_TEST_KEY"}

    snap = _load_json(GV100_SNAPSHOT)
    hold_sig = build_etf_signal(snap)
    hold_sig["has_trade_action"] = False

    # action_only skips hold signal
    r0 = dispatch_etf_notifications(hold_sig, state_path=state_file, env=env, mode="action_only", client=client)
    assert r0["sent"] == []
    assert r0["skipped"] == ["serverchan"]

    # daily sends once, skips duplicate (e.g., morning US-close run with same holdings)
    r1 = dispatch_etf_notifications(hold_sig, state_path=state_file, env=env, mode="daily", client=client)
    assert r1["sent"] == ["serverchan"]
    r2 = dispatch_etf_notifications(hold_sig, state_path=state_file, env=env, mode="daily", client=client)
    assert r2["sent"] == []
    assert r2["skipped"] == ["serverchan"]

    # force sends even when duplicated
    r3 = dispatch_etf_notifications(hold_sig, state_path=state_file, env=env, mode="daily", force=True, client=client)
    assert r3["sent"] == ["serverchan"]
    assert len(calls) == 2


def test_render_notify_charts_produce_valid_png(tmp_path: Path) -> None:
    etf_out = tmp_path / "etf-daily-card.png"
    m3_out = tmp_path / "m3-daily-card.png"
    render_etf_daily_card(_load_json(GV100_SNAPSHOT), etf_out)
    render_m3_daily_card(_load_json(M3_SNAPSHOT), m3_out)
    for p in (etf_out, m3_out):
        assert p.is_file()
        raw = p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20_000
