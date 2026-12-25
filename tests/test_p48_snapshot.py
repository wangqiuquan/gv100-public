"""Schema, continuity, causality, fail-closed, and notifier tests for P48_1 cloud pipeline."""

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
from update_p48_snapshot import (
    ALL_DISPLAY_STRATS,
    RELEASE_DATE,
    build_p48_signal_digest,
    validate_p48_snapshot,
)


def test_p48_snapshot_and_klines_schema_and_continuity() -> None:
    snap_path = APP_ROOT / "public" / "data" / "p48-snapshot.json"
    kl_path = APP_ROOT / "public" / "data" / "p48-klines.json"
    m3_snap_path = APP_ROOT / "public" / "data" / "m3-snapshot.json"
    assert snap_path.is_file(), "p48-snapshot.json missing"
    assert kl_path.is_file(), "p48-klines.json missing"

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    klines = json.loads(kl_path.read_text(encoding="utf-8"))
    m3_snap = json.loads(m3_snap_path.read_text(encoding="utf-8"))

    validate_p48_snapshot(snap)
    assert snap["meta"]["release_date"] == RELEASE_DATE
    assert tuple(snap["selected_strategies"]) == ALL_DISPLAY_STRATS
    assert len(snap["selected_strategies"]) == 6
    assert len(snap["strategy_groups"]) == 2
    assert snap["meta"]["latest_trade_date"] == m3_snap["meta"]["latest_trade_date"]
    assert snap["meta"]["last_div_date"] <= snap["meta"]["latest_trade_date"]

    for sid in ALL_DISPLAY_STRATS:
        sv = snap["strategies"][sid]
        assert len(sv["curve"]) >= 2000
        assert len(sv["trades"]) >= 35
        bid = sv["benchmark_id"]
        if bid:
            bcurve = snap["benchmarks"][bid]["curve"]
            assert bcurve[-1][0] == snap["meta"]["latest_trade_date"]
        for tr in sv["trades"]:
            kk = tr["kline_key"]
            assert kk in klines, f"Missing K-line for {kk}"
            bars = klines[kk]
            assert len(bars) >= 5
            assert bars[0][0] <= tr["entry_date"] <= bars[-1][0]
            assert bars[0][0] <= tr["exit_date"] <= bars[-1][0]


def test_validate_p48_snapshot_fail_closed() -> None:
    with pytest.raises(ValueError, match="release_date"):
        validate_p48_snapshot({"meta": {"release_date": "2020-01-01"}})

    with pytest.raises(ValueError, match="breadth"):
        validate_p48_snapshot({"meta": {"release_date": RELEASE_DATE}, "macro": {"latest_pct_above_ma20": 1.8}})


def test_p48_signal_digest_and_auction_collection() -> None:
    snap = json.loads((APP_ROOT / "public" / "data" / "p48-snapshot.json").read_text(encoding="utf-8"))
    sig = build_p48_signal_digest(snap)
    assert sig["latest_trade_date"] == snap["meta"]["latest_trade_date"]
    assert "gv100-public/#p48" in sig["summary_markdown"]
    assert "p48-daily-card.png" in sig["summary_markdown"]
    sig_path = APP_ROOT / "public" / "data" / "p48-signal.json"
    assert sig_path.is_file()
    assert sig_path.stat().st_size < 15_000

    mock_m3 = {"queued_buys": [], "queued_sells": []}
    mock_p48 = {
        "small_capital_10k": {"queued_buys": [{"symbol": "sh.600036", "code": "600036", "name": "招商银行"}], "queued_sells": []},
        "relay_10k": {"queued_buys": [{"symbol": "sh.600036", "code": "600036", "name": "招商银行"}], "queued_sells": []},
        "standard_8s": {"queued_buys": [], "queued_sells": [{"symbol": "sz.000001", "code": "000001", "name": "平安银行"}]},
    }
    collected = collect_queued_stocks(mock_m3, mock_p48)
    by_sym = {x["symbol"]: x for x in collected}
    assert "sh.600036" in by_sym and by_sym["sh.600036"]["tiers"] == ["P48-1万2槽", "P48接力"]
    assert "sz.000001" in by_sym and by_sym["sz.000001"]["side"] == "SELL"
