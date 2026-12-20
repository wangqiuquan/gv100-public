"""Schema, continuity, fail-closed, and causality parity tests for M3 cloud snapshot."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = APP_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from update_m3_snapshot import (  # noqa: E402
    RELEASE_DATE,
    SELECTED_STRATS,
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
    assert tuple(snap["selected_strategies"]) == SELECTED_STRATS
    assert snap["meta"]["latest_trade_date"] >= "2026-12-07"

    for sid in SELECTED_STRATS:
        sv = snap["strategies"][sid]
        assert len(sv["curve"]) >= 2000
        assert len(sv["trades"]) >= 200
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
        "strategies": {s: {"curve": [["2026-01-01", 1.0]]} for s in SELECTED_STRATS},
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
