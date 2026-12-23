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

from notify_etf_daily import _diff_weights, build_etf_signal, dispatch_etf_notifications  # noqa: E402
from render_notify_charts import render_etf_daily_card, render_m3_daily_card  # noqa: E402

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
    for f in hold_snap["focus_strategies"]:
        f["changed_today"] = False

    sig = build_etf_signal(hold_snap, chart_version="abc123", m3_signal=m3_sig)
    assert sig["latest_trade_date"] == hold_snap["meta"]["latest_trade_date"]
    assert sig["all_cn_dates_aligned"] is True
    assert "wangqiuquan.github.io/gv100-public/data/charts/etf-daily-card.png?v=abc123" in sig["summary_markdown"]
    assert "成长100 × 价值100" in sig["summary_markdown"]
    assert "实盘精选" in sig["summary_markdown"]
    assert "主板冰点狙击 M3 / S14 速览" in sig["summary_markdown"]
    assert "免VPN直连" in sig["summary_markdown"]
    assert "今日调仓操作指令" not in sig["summary_markdown"]
    assert "每日总览" in sig["summary_title"]
    for f in hold_snap["focus_strategies"]:
        assert f["id"] in sig["summary_markdown"]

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
    assert "卖美长债TLT" in sw1["summary_title"]
    assert "511010" in sw1["summary_title"]
    md1 = sw1["summary_markdown"]
    assert md1.index("今日调仓操作指令") < md1.index("![ETF每日战报]")
    assert "**卖出**" in md1 and "TLT" in md1
    assert "**买入**" in md1 and "511010" in md1
    assert "什么时候调" in md1
    assert "怎么调" in md1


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

    # 3. Daytime sends once
    r1 = dispatch_etf_notifications(hold_sig, state_path=state_file, env=env, now_bj=daytime, client=client)
    assert r1["sent"] == ["serverchan"]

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
    etf_out = tmp_path / "etf-daily-card.png"
    m3_out = tmp_path / "m3-daily-card.png"
    render_etf_daily_card(_load_json(GV100_SNAPSHOT), etf_out)
    render_m3_daily_card(_load_json(M3_SNAPSHOT), m3_out)
    for p in (etf_out, m3_out):
        assert p.is_file()
        raw = p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20_000
