"""Schema, hysteresis, continuity, auction collection, and 5-line unified push tests for P63."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = APP_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from check_m3_auction import collect_queued_stocks
from notify_m3_signal import dispatch_notifications
from notify_mainboard_all import build_unified_mainboard_signal
from update_p63_snapshot import (
    ALL_DISPLAY_STRATS,
    RELEASE_DATE,
    _step_forward_day,
    advance_schmitt_gate,
    build_p63_signal_digest,
    validate_p63_snapshot,
)


def test_advance_schmitt_gate_hysteresis_and_blackout() -> None:
    # Off + breadth handoff >=50% & idx >= ma20 -> ON
    on, raw = advance_schmitt_gate(False, is_blackout=False, state_a=False, sc_b20=0.52, sc_idx=1.01, sc_m20=1.00)
    assert on is True and raw is True

    # Already ON + slight dip (idx=0.99 >= 0.985, b20=0.30 < 0.35) -> stay ON via hysteresis!
    on2, raw2 = advance_schmitt_gate(True, is_blackout=False, state_a=False, sc_b20=0.30, sc_idx=0.99, sc_m20=1.00)
    assert on2 is True and raw2 is False

    # Already ON + deeper drop (idx=0.98 < 0.985, b20=0.30 < 0.35) -> turn OFF
    on3, raw3 = advance_schmitt_gate(True, is_blackout=False, state_a=False, sc_b20=0.30, sc_idx=0.98, sc_m20=1.00)
    assert on3 is False and raw3 is False

    # Blackout always forces OFF
    on4, raw4 = advance_schmitt_gate(True, is_blackout=True, state_a=True, sc_b20=0.80, sc_idx=1.20, sc_m20=1.00)
    assert on4 is False and raw4 is False


def test_p63_snapshot_and_klines_schema_and_continuity() -> None:
    snap_path = APP_ROOT / "public" / "data" / "p63-snapshot.json"
    kl_path = APP_ROOT / "public" / "data" / "p63-klines.json"
    m3_snap_path = APP_ROOT / "public" / "data" / "m3-snapshot.json"
    assert snap_path.is_file(), "p63-snapshot.json missing"
    assert kl_path.is_file(), "p63-klines.json missing"

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    klines = json.loads(kl_path.read_text(encoding="utf-8"))
    m3_snap = json.loads(m3_snap_path.read_text(encoding="utf-8"))

    validate_p63_snapshot(snap)
    assert snap["meta"]["release_date"] == RELEASE_DATE
    assert tuple(snap["selected_strategies"]) == ALL_DISPLAY_STRATS
    assert len(snap["selected_strategies"]) == 9
    assert len(snap["strategy_groups"]) == 3
    assert snap["meta"]["latest_trade_date"] == m3_snap["meta"]["latest_trade_date"]

    for sid in ALL_DISPLAY_STRATS:
        sv = snap["strategies"][sid]
        assert len(sv["curve"]) >= 2000
        assert len(sv["trades"]) >= 20
        bid = sv["benchmark_id"]
        if bid:
            bcurve = snap["benchmarks"][bid]["curve"]
            assert bcurve[-1][0] == snap["meta"]["latest_trade_date"]
        for tr in sv["trades"][-60:]:
            kk = tr["kline_key"]
            assert kk in klines, f"Missing K-line for {kk}"
            bars = klines[kk]
            assert len(bars) >= 5
            assert bars[0][0] <= tr["entry_date"] <= bars[-1][0]


def test_validate_p63_snapshot_fail_closed() -> None:
    with pytest.raises(ValueError, match="release_date"):
        validate_p63_snapshot({"meta": {"release_date": "2020-01-01"}})
    with pytest.raises(ValueError, match="sc_b20"):
        validate_p63_snapshot({"meta": {"release_date": RELEASE_DATE}, "macro": {"latest_sc_b20": 1.5, "latest_mkt_b20": 0.5}})
    with pytest.raises(ValueError, match="mkt_b20"):
        validate_p63_snapshot({"meta": {"release_date": RELEASE_DATE}, "macro": {"latest_sc_b20": 0.4, "latest_mkt_b20": -0.1}})


def test_p63_signal_digest_and_auction_collection() -> None:
    snap = json.loads((APP_ROOT / "public" / "data" / "p63-snapshot.json").read_text(encoding="utf-8"))
    sig = build_p63_signal_digest(snap)
    assert sig["latest_trade_date"] == snap["meta"]["latest_trade_date"]
    assert "gv100-public/#p63" in sig["summary_markdown"]
    assert "p63-daily-card.png" in sig["summary_markdown"]
    sig_path = APP_ROOT / "public" / "data" / "p63-signal.json"
    assert sig_path.is_file()
    assert sig_path.stat().st_size < 15_000

    mock_p63 = {
        "small_10k_p63_2": {"queued_buys": [{"symbol": "sh.600123", "code": "600123", "name": "兰花科创"}], "queued_sells": []},
        "standard_4s_p63_2": {"queued_buys": [], "queued_sells": [{"symbol": "sz.000555", "code": "000555", "name": "神州信息"}]},
    }
    collected = collect_queued_stocks({"queued_buys": [], "queued_sells": []}, None, None, None, mock_p63)
    by_sym = {x["symbol"]: x for x in collected}
    assert "sh.600123" in by_sym and by_sym["sh.600123"]["tiers"] == ["P63_2-1万"]
    assert "sz.000555" in by_sym and by_sym["sz.000555"]["side"] == "SELL"


def test_unified_5line_mainboard_push_single_post_and_dedup(tmp_path: Path) -> None:
    p63_sig = {
        "signal_id": "P63:2026-12-25:action",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": True,
        "gate_bh_schmitt": True,
        "panic_relay_trig": False,
        "sc_b20": 0.44,
        "small_10k_p63_2": {
            "latest_nav": 15.6789,
            "queued_buys": [{"code": "600123", "name": "兰花科创", "lots": 5, "close": 8.2, "sleeve": "TREND"}],
            "queued_sells": [],
        },
        "small_5k_p63_2": {"latest_nav": 18.2, "queued_buys": [], "queued_sells": [], "held_summary": []},
        "standard_8s_p63_2": {"latest_nav": 9.3, "queued_buys": [], "queued_sells": [], "held_summary": []},
        "standard_4s_p63_2": {"latest_nav": 11.4, "queued_buys": [], "queued_sells": [], "held_summary": []},
    }
    p61_sig = {
        "signal_id": "P61:2026-12-25:idle",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": False,
        "gate_state_a": False,
        "panic_relay_trig": False,
        "mkt_b20": 0.25,
        "small_10k_p61_1": {"latest_nav": 12.3, "held_summary": []},
        "small_5k_p61_1": {"latest_nav": 8.2, "held_summary": []},
        "standard_8s_p61_3": {"latest_nav": 4.3, "held_summary": []},
    }
    p59_sig = {
        "signal_id": "P59:2026-12-25:idle",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": False,
        "gate_h1_open": False,
        "gate_h5_open": False,
        "small_10k_p59_3": {"latest_nav": 7.89, "idle_etf_lots": [{"code": "511220"}]},
        "small_5k_p59_1": {"latest_nav": 6.35, "idle_etf_lots": [{"code": "511220"}]},
        "standard_8s_p59_1": {"latest_nav": 8.68, "idle_etf_lots": [{"code": "511010"}]},
    }
    p48_sig = {
        "signal_id": "P48:2026-12-25:idle",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": False,
        "p48_gate_open": False,
        "small_capital_10k": {"latest_nav": 4.72, "held_summary": [{"name": "中国太保", "ret_pct": 8.5}]},
        "relay_10k": {"latest_nav": 7.91, "held_summary": [{"name": "中国太保", "ret_pct": 8.5}]},
        "standard_8s": {"latest_nav": 3.02, "held_summary": [{"name": "苏美达", "ret_pct": 18.7}]},
    }
    m3_sig = {
        "signal_id": "M3:2026-12-25:idle",
        "latest_trade_date": "2026-12-25",
        "has_trade_action": False,
        "breadth": {"pct_above_ma20_100": 24.87},
        "small_capital_10k": {"latest_nav": 5.54, "idle_etf_lots": [{"code": "511220"}]},
        "small_capital_5k": {"latest_nav": 6.62, "idle_etf_lots": [{"code": "511220"}]},
        "strategies": [{"id": "M3_BOND70_GOLD30", "latest_nav": 3.3658}],
    }

    unified = build_unified_mainboard_signal(
        p63_sig=p63_sig,
        p61_sig=p61_sig,
        p59_sig=p59_sig,
        p48_sig=p48_sig,
        m3_sig=m3_sig,
        chart_version="deadbeef",
    )
    md = unified["summary_markdown"]
    assert unified["signal_id"].startswith("MBALL_2026-12-25_")
    assert unified["has_trade_action"] is True
    assert "主板5线合推" in unified["summary_title"]
    assert "① P63 迟滞接力" in md
    assert "② P61 现金流接力" in md
    assert "③ P59 施密特轮动" in md
    assert "④ P48 低波股息" in md
    assert "⑤ M3/S14 冰点狙击" in md
    assert "p63-daily-card.png?v=deadbeef" in md

    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append({"url": str(request.url), "body": json.loads(request.content.decode("utf-8"))})
        return httpx.Response(200, json={"code": 0, "message": "ok"})

    transport = httpx.MockTransport(handler)
    state_file = tmp_path / "mainboard_notify_state.json"
    env = {"SERVERCHAN_SENDKEY": "SCT_DUMMY_KEY_FOR_TEST"}
    with httpx.Client(transport=transport) as client:
        r1 = dispatch_notifications(unified, state_path=state_file, env=env, mode="daily", client=client)
        r2 = dispatch_notifications(unified, state_path=state_file, env=env, mode="daily", client=client)

    assert len(calls) == 1, f"Expected exactly 1 HTTP POST, got {len(calls)}"
    assert r1["sent"] == ["serverchan"]
    assert r2["skipped"] == ["serverchan"]


def test_p63_volume_suspension_guard_and_defensive_etf_entry_guard() -> None:
    vid = "P63_2_10K_CB70_G30"
    fund_df = pd.DataFrame(
        [
            {
                "symbol": sym,
                "name": sym,
                "pub_date": "2026-10-31",
                "ann_np_yi": 2.0,
                "ann_rev_yi": 10.0,
                "ocf_per_share": 1.0,
                "roe_avg": 10.0,
                "pit_ep": 0.08,
                "cap_yi": 30.0,
                "bar_index": 200,
                "is_st": False,
                "last_close": 10.0,
            }
            for sym in ("sh.600001", "sh.600002")
        ]
    )
    bars_d1 = pd.DataFrame(
        [
            {
                "symbol": sym,
                "trade_date": date(2026, 12, 28),
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "hfq_open": 10.0,
                "hfq_high": 10.0,
                "hfq_low": 10.0,
                "hfq_close": 10.0,
                "volume": 0.0,
                "amount": 0.0,
                "adjust_factor": 1.0,
            }
            for sym in ("sh.600001", "sh.600002")
        ]
    )
    etf_small = {
        "USHJ511220": {"2026-12-28": {"open": 10.0, "close": 10.0}, "2026-12-29": {"open": 10.0, "close": 10.0}},
        "USHJ518880": {"2026-12-28": {"open": 5.0, "close": 5.0}, "2026-12-29": {"open": 5.0, "close": 5.0}},
    }
    state: dict[str, Any] = {
        "bh_schmitt_on": False,
        "strategies": {
            vid: {
                "cash": 10_000.0,
                "held": [
                    {
                        "symbol": "sh.600001",
                        "sleeve": "TREND",
                        "entry_date": "2026-12-20",
                        "signal_date": "2026-12-19",
                        "pub_date": "2026-10-31",
                        "entry_px": 10.0,
                        "entry_fac": 1.0,
                        "current_px": 10.0,
                        "shares": 500,
                        "cost": 5_000.0,
                        "received": 0.0,
                        "hold_days": 5,
                        "queued_sell_reason": "REGIME_EXIT",
                    }
                ],
                "etf_held": {},
                "queued_buys": [{"symbol": "sh.600002", "budget": 5_000.0, "signal_date": "2026-12-25", "sleeve": "TREND"}],
                "queued_etf_target": {"USHJ511220": 0.7, "USHJ518880": 0.3},
                "forward_nav_points": [],
                "forward_closed_trades": [],
                "as_of_date": "2026-12-25",
            }
        },
    }
    _step_forward_day("2026-12-28", bars_d1, fund_df, {}, etf_small, {}, state, [], {"sh.600001": "甲", "sh.600002": "乙"}, [vid])
    st = state["strategies"][vid]
    assert [h["symbol"] for h in st["held"]] == ["sh.600001"]
    assert st["etf_held"] == {}

    # Unconditional ETF exit when q_etf == {}
    st["etf_held"] = {"USHJ511220": {"shares": 100, "last_mark": 10.0, "cost_basis": 1000.0}}
    st["queued_etf_target"] = {}
    st["queued_buys"] = []
    bars_d2 = bars_d1.copy()
    bars_d2["trade_date"] = date(2026, 12, 29)
    _step_forward_day(
        "2026-12-29",
        pd.concat([bars_d1, bars_d2], ignore_index=True),
        fund_df,
        {},
        etf_small,
        {},
        state,
        [],
        {"sh.600001": "甲", "sh.600002": "乙"},
        [vid],
    )
    assert st["etf_held"] == {}
