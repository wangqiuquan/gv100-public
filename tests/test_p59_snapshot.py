"""Schema, continuity, Schmitt state-machine, fail-closed, and notifier tests for P59 cloud pipeline."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = APP_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from check_m3_auction import collect_queued_stocks
from update_p59_snapshot import (
    ALL_DISPLAY_STRATS,
    RELEASE_DATE,
    build_p59_signal_digest,
    is_csrc_blackout_date,
    step_schmitt_h1,
    step_smooth_h5,
    validate_p59_snapshot,
)


def test_schmitt_state_machines_and_blackout() -> None:
    assert is_csrc_blackout_date("2026-01-15") is True
    assert is_csrc_blackout_date("2026-01-14") is False
    assert is_csrc_blackout_date("2026-04-10") is True
    assert is_csrc_blackout_date("2026-05-06") is False

    # Blackout resets latch and closes gate
    g, on = step_schmitt_h1(True, is_blackout=True, sc_b20=0.60, sc_b20_min20=0.10, sc_ew_idx=1.1, sc_ew_ma5=1.0, sc_ew_ma10=1.0, sc_ew_ma20=1.1, sc_ew_ma60=1.0)
    assert g is False and on is False

    # Trend bull opens gate & clears b_on
    g, on = step_schmitt_h1(True, is_blackout=False, sc_b20=0.20, sc_b20_min20=0.10, sc_ew_idx=1.1, sc_ew_ma5=1.0, sc_ew_ma10=1.0, sc_ew_ma20=1.05, sc_ew_ma60=1.00)
    assert g is True and on is False

    # V-bottom ignition H1
    g, on = step_schmitt_h1(False, is_blackout=False, sc_b20=0.26, sc_b20_min20=0.16, sc_ew_idx=1.01, sc_ew_ma5=1.00, sc_ew_ma10=1.03, sc_ew_ma20=0.98, sc_ew_ma60=1.05)
    assert g is True and on is True

    # Hold while idx < ma10 if b20 >= 0.35
    g, on = step_schmitt_h1(True, is_blackout=False, sc_b20=0.36, sc_b20_min20=0.16, sc_ew_idx=0.99, sc_ew_ma5=1.00, sc_ew_ma10=1.02, sc_ew_ma20=0.98, sc_ew_ma60=1.05)
    assert g is True and on is True

    # Exit when both idx < ma10 and b20 < 0.35
    g, on = step_schmitt_h1(True, is_blackout=False, sc_b20=0.30, sc_b20_min20=0.16, sc_ew_idx=0.99, sc_ew_ma5=1.00, sc_ew_ma10=1.02, sc_ew_ma20=0.98, sc_ew_ma60=1.05)
    assert g is False and on is False

    # H5 smooth ignition & hold
    g5, on5 = step_smooth_h5(False, is_blackout=False, sc_b20=0.31, sc_b20_min20=0.15, sc_ew_idx=1.01, sc_ew_ma5=1.02, sc_ew_ma10=1.00, sc_ew_ma20=0.99, sc_ew_ma60=1.05)
    assert g5 is True and on5 is True
    g5, on5 = step_smooth_h5(True, is_blackout=False, sc_b20=0.20, sc_b20_min20=0.15, sc_ew_idx=1.01, sc_ew_ma5=0.99, sc_ew_ma10=1.00, sc_ew_ma20=1.00, sc_ew_ma60=1.05)
    assert g5 is True and on5 is True


def test_p59_snapshot_and_klines_schema_and_continuity() -> None:
    snap_path = APP_ROOT / "public" / "data" / "p59-snapshot.json"
    kl_path = APP_ROOT / "public" / "data" / "p59-klines.json"
    m3_snap_path = APP_ROOT / "public" / "data" / "m3-snapshot.json"
    assert snap_path.is_file(), "p59-snapshot.json missing"
    assert kl_path.is_file(), "p59-klines.json missing"

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    klines = json.loads(kl_path.read_text(encoding="utf-8"))
    m3_snap = json.loads(m3_snap_path.read_text(encoding="utf-8"))

    validate_p59_snapshot(snap)
    assert snap["meta"]["release_date"] == RELEASE_DATE
    assert tuple(snap["selected_strategies"]) == ALL_DISPLAY_STRATS
    assert len(snap["selected_strategies"]) == 9
    assert len(snap["strategy_groups"]) == 3
    assert snap["meta"]["latest_trade_date"] == m3_snap["meta"]["latest_trade_date"]

    for sid in ALL_DISPLAY_STRATS:
        sv = snap["strategies"][sid]
        assert len(sv["curve"]) >= 2000
        assert len(sv["trades"]) >= 30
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


def test_validate_p59_snapshot_fail_closed() -> None:
    with pytest.raises(ValueError, match="release_date"):
        validate_p59_snapshot({"meta": {"release_date": "2020-01-01"}})
    with pytest.raises(ValueError, match="sc_b20"):
        validate_p59_snapshot({"meta": {"release_date": RELEASE_DATE}, "macro": {"latest_sc_b20": 1.5}})


def test_p59_signal_digest_and_auction_collection() -> None:
    snap = json.loads((APP_ROOT / "public" / "data" / "p59-snapshot.json").read_text(encoding="utf-8"))
    sig = build_p59_signal_digest(snap)
    assert sig["latest_trade_date"] == snap["meta"]["latest_trade_date"]
    assert "gv100-public/#p59" in sig["summary_markdown"]
    assert "p59-daily-card.png" in sig["summary_markdown"]
    sig_path = APP_ROOT / "public" / "data" / "p59-signal.json"
    assert sig_path.is_file()
    assert sig_path.stat().st_size < 15_000

    mock_p59 = {
        "small_10k_p59_3": {"queued_buys": [{"symbol": "sh.600123", "code": "600123", "name": "兰花科创"}], "queued_sells": []},
        "standard_8s_p59_1": {"queued_buys": [], "queued_sells": [{"symbol": "sz.000555", "code": "000555", "name": "神州信息"}]},
    }
    collected = collect_queued_stocks({"queued_buys": [], "queued_sells": []}, None, mock_p59)
    by_sym = {x["symbol"]: x for x in collected}
    assert "sh.600123" in by_sym and by_sym["sh.600123"]["tiers"] == ["P59_3-1万"]
    assert "sz.000555" in by_sym and by_sym["sz.000555"]["side"] == "SELL"
