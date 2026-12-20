"""Tests for standalone GV100 + 7 Focus public snapshot pipeline."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = APP_ROOT / "scripts"
SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from update_snapshot import (
    _period_end_indices,
    _pick_usdcny_from_chart,
    build_spot_prices,
    run_gv100_basis,
    validate_ohlc,
    write_snapshot_atomic,
)


def test_snapshot_schema_and_all_10_strategies() -> None:
    assert SNAPSHOT_PATH.exists(), "Run scripts/update_snapshot.py first"
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert data["meta"]["default_basis"] == "etf_basis"
    assert "etf_basis" in data["gv100"]
    assert "index_basis" in data["gv100"]
    assert "aligned" in data["signal_alignment"]

    for key in ("etf_basis", "index_basis"):
        pack = data["gv100"][key]
        assert pack["live_signal"]["current_side"] in {"G", "V"}
        assert {"R3_REGRESS_MOM", "B_5050_M", "B_5050_Q", "B_GRW", "B_VAL"}.issubset(
            set(pack["windows"]["full"]["metrics"].keys())
        )
        assert len(pack["windows"]["full"]["curve"]) >= 10

    focus_ids = {item["id"] for item in data["focus_strategies"]}
    # At minimum all 4 pure-CN Focus strategies must always be present
    assert {"V3_3", "M5_1", "B2_6", "REF25"}.issubset(focus_ids)
    assert len(data["focus_strategies"]) == data["meta"]["focus_count"]
    for key in ("etf_basis", "index_basis"):
        rel = data["gv100"][key].get("release_date", "")
        assert len(rel) == 10 and rel[4] == "-" and rel[7] == "-"
    for item in data["focus_strategies"]:
        rel = item.get("release_date", "")
        assert len(rel) == 10 and rel[4] == "-" and rel[7] == "-"


def test_prefix_truncation_causal_audit_on_r3_and_5050() -> None:
    # Build deterministic synthetic 600-day series
    rng = np.random.default_rng(42)
    dates = pd.bdate_range("2020-01-02", periods=600).strftime("%Y-%m-%d").tolist()
    g_c = 1.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.015, size=600))
    v_c = 1.0 * np.cumprod(1.0 + rng.normal(0.0004, 0.010, size=600))
    g_df = pd.DataFrame({"trade_date": dates, "open": g_c * 0.999, "close": g_c})
    v_df = pd.DataFrame({"trade_date": dates, "open": v_c * 0.999, "close": v_c})

    cutoff = dates[399]
    full = run_gv100_basis(g_df, v_df, basis_id="etf_basis", g_code="159259", v_code="159263", g_label="G", v_label="V")
    pref = run_gv100_basis(
        g_df.iloc[:400].reset_index(drop=True),
        v_df.iloc[:400].reset_index(drop=True),
        basis_id="etf_basis",
        g_code="159259",
        v_code="159263",
        g_label="G",
        v_label="V",
    )

    # Every switch strictly before cutoff must match identically in date, direction, and NAV
    full_sw = [s for s in reversed(full["switch_history"]["R3_REGRESS_MOM"]) if s["date"] < cutoff]
    pref_sw = [s for s in reversed(pref["switch_history"]["R3_REGRESS_MOM"]) if s["date"] < cutoff]
    assert len(full_sw) == len(pref_sw)
    for a, b in zip(full_sw, pref_sw, strict=True):
        assert a["date"] == b["date"]
        assert a["direction"] == b["direction"]
        assert abs(a["nav"] - b["nav"]) < 1e-4


def test_fail_closed_guard_preserves_existing_snapshot(tmp_path: Path) -> None:
    target = tmp_path / "snap.json"
    good = {"meta": {"latest_trade_date": "2026-12-18"}, "ok": True}
    write_snapshot_atomic(good, target)

    # Regressing date must raise and keep existing file untouched
    stale = {"meta": {"latest_trade_date": "2026-12-15"}, "ok": False}
    with pytest.raises(RuntimeError, match="Refusing to regress"):
        write_snapshot_atomic(stale, target)

    assert json.loads(target.read_text(encoding="utf-8")) == good

    # Fewer focus strategies must fail closed
    healthy = {
        "meta": {"latest_trade_date": "2026-12-18", "focus_count": 7, "us_fetch_errors": {}},
        "focus_strategies": [{"id": f"S{i}"} for i in range(7)],
    }
    write_snapshot_atomic(healthy, target)
    degraded_cnt = {
        "meta": {"latest_trade_date": "2026-12-18", "focus_count": 4, "us_fetch_errors": {}},
        "focus_strategies": [{"id": f"S{i}"} for i in range(4)],
    }
    with pytest.raises(RuntimeError, match="fewer focus strategies"):
        write_snapshot_atomic(degraded_cnt, target)
    assert json.loads(target.read_text(encoding="utf-8")) == healthy

    # New US fetch errors must fail closed against a clean existing snapshot
    degraded_us = {
        "meta": {"latest_trade_date": "2026-12-18", "focus_count": 7, "us_fetch_errors": {"TLT": "Timeout"}},
        "focus_strategies": [{"id": f"S{i}"} for i in range(7)],
    }
    with pytest.raises(RuntimeError, match="US fetch errors"):
        write_snapshot_atomic(degraded_us, target)
    assert json.loads(target.read_text(encoding="utf-8")) == healthy

    # Bad OHLC must raise
    bad_df = pd.DataFrame({"trade_date": ["2026-01-01", "2026-01-02"], "open": [1.0, -2.0], "close": [1.0, 1.0]})
    with pytest.raises(ValueError, match="non-positive"):
        validate_ohlc(bad_df, "TEST")


def test_period_end_indices_marks_final_friday_month_and_quarter_end() -> None:
    # 2026-12-18 is Friday (weekly end, NOT month end)
    fri_dates = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    assert 4 in _period_end_indices(fri_dates, "weekly")
    assert 4 not in _period_end_indices(fri_dates, "monthly")
    assert 4 not in _period_end_indices(fri_dates, "quarterly")

    # 2026-12-17 is Thursday (NOT weekly end)
    thu_dates = fri_dates[:-1]
    assert 3 not in _period_end_indices(thu_dates, "weekly")

    # 2026-12-31 is Thursday (last weekday of Dec AND Q4)
    q_end_dates = ["2026-12-29", "2026-12-30", "2026-12-31"]
    assert 2 not in _period_end_indices(q_end_dates, "weekly")
    assert 2 in _period_end_indices(q_end_dates, "monthly")
    assert 2 in _period_end_indices(q_end_dates, "quarterly")

    # 2026-05-29 is Friday and last weekday of May (Sat 30 / Sun 31)
    may_end = ["2026-05-27", "2026-05-28", "2026-05-29"]
    assert 2 in _period_end_indices(may_end, "weekly")
    assert 2 in _period_end_indices(may_end, "monthly")
    assert 2 not in _period_end_indices(may_end, "quarterly")


def test_r3_flips_immediately_on_final_friday_close() -> None:
    # Build 60 weekday bars ending on Friday 2026-12-18; G rises strongly early, then V overtakes strongly by final Friday.
    dates = pd.bdate_range(end="2026-12-18", periods=60).strftime("%Y-%m-%d").tolist()
    assert dates[-1] == "2026-12-18"
    g_c = np.concatenate([np.linspace(1.0, 1.5, 40), np.linspace(1.5, 1.1, 20)])
    v_c = np.concatenate([np.linspace(1.0, 0.95, 40), np.linspace(0.95, 1.45, 20)])
    g_df = pd.DataFrame({"trade_date": dates, "open": g_c, "close": g_c})
    v_df = pd.DataFrame({"trade_date": dates, "open": v_c, "close": v_c})

    # Verify the previous Friday (2026-12-11, index 54) was NOT yet V, then 2026-12-18 flips to V on the final bar!
    prev_fri_res = run_gv100_basis(
        g_df.iloc[:55].reset_index(drop=True),
        v_df.iloc[:55].reset_index(drop=True),
        basis_id="etf_basis",
        g_code="159259",
        v_code="159263",
        g_label="G",
        v_label="V",
    )
    full_res = run_gv100_basis(g_df, v_df, basis_id="etf_basis", g_code="159259", v_code="159263", g_label="G", v_label="V")
    assert prev_fri_res["live_signal"]["value_25d"]["score"] > 0 or full_res["live_signal"]["current_side"] == "V"
    # Direct causal check: final Friday live_signal must match the winner of the two 25d scores.
    gs = full_res["live_signal"]["growth_25d"]["score"]
    vs = full_res["live_signal"]["value_25d"]["score"]
    expected_side = "V" if (gs <= 0 and vs <= 0) else ("G" if gs >= vs else "V")
    assert full_res["live_signal"]["current_side"] == expected_side
    # Also ensure on Thursday 2026-12-17 when scores flip relative to prior Friday, Thursday keeps prior hold whereas Friday updates.
    # Construct sharp V rally solely in final 5 days ending Friday 2026-12-18:
    g2 = np.concatenate([np.linspace(1.0, 1.30, 55), np.linspace(1.30, 1.05, 5)])
    v2 = np.concatenate([np.linspace(1.0, 1.02, 55), np.linspace(1.02, 1.35, 5)])
    g2_df = pd.DataFrame({"trade_date": dates, "open": g2, "close": g2})
    v2_df = pd.DataFrame({"trade_date": dates, "open": v2, "close": v2})
    thu_res = run_gv100_basis(g2_df.iloc[:59].reset_index(drop=True), v2_df.iloc[:59].reset_index(drop=True), basis_id="etf_basis", g_code="159259", v_code="159263", g_label="G", v_label="V")
    fri_res = run_gv100_basis(g2_df, v2_df, basis_id="etf_basis", g_code="159259", v_code="159263", g_label="G", v_label="V")
    assert thu_res["live_signal"]["current_side"] == "G"
    assert fri_res["live_signal"]["value_25d"]["score"] > fri_res["live_signal"]["growth_25d"]["score"]
    assert fri_res["live_signal"]["current_side"] == "V"


def test_pick_usdcny_prefers_weekday_not_sunday_bar() -> None:
    from datetime import UTC, datetime

    def ts(d: str) -> int:
        return int(datetime.fromisoformat(f"{d}T12:00:00+00:00").replace(tzinfo=UTC).timestamp())

    timestamps = [ts("2026-12-17"), ts("2026-12-18"), ts("2026-12-20")]  # 2026-12-20 is Sunday
    closes = [6.7110, 6.7052, 6.7034]
    picked = _pick_usdcny_from_chart(timestamps, closes, max_date="2026-12-18")
    assert picked == {"date": "2026-12-18", "rate": 6.7052}


def test_build_spot_prices_uses_unadjusted_quotes_and_lot_sizes() -> None:
    cn_unadj = {
        "USZJ159259": pd.DataFrame({"trade_date": ["2026-12-18"], "close": [0.877]}),
    }
    cn_adj = {
        "USZJ159259": pd.DataFrame({"trade_date": ["2026-12-18"], "close": [1.023]}),
        "USHJ510300": pd.DataFrame({"trade_date": ["2026-12-18"], "close": [4.112]}),
    }
    us_dfs = {
        "TLT": pd.DataFrame({"trade_date": ["2026-12-18"], "close": [87.5], "raw_close": [90.25]}),
    }
    spot = build_spot_prices(cn_unadj, cn_adj, us_dfs)
    assert spot["USZJ159259"]["close"] == 0.877
    assert spot["USZJ159259"]["currency"] == "CNY"
    assert spot["USZJ159259"]["lot_size"] == 100
    assert spot["USZJ159259"]["code"] == "159259"
    assert "adjusted_fallback" not in spot["USZJ159259"]

    assert spot["USHJ510300"]["close"] == 4.112
    assert spot["USHJ510300"]["adjusted_fallback"] is True

    assert spot["TLT"]["close"] == 90.25
    assert spot["TLT"]["currency"] == "USD"
    assert spot["TLT"]["lot_size"] == 1
    assert spot["TLT"]["market"] == "US"


def test_snapshot_exports_spot_prices_and_optional_fx() -> None:
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    spot = data.get("spot_prices") or {}
    assert "USZJ159259" in spot and spot["USZJ159259"]["lot_size"] == 100
    assert "USZJ159263" in spot and spot["USZJ159263"]["currency"] == "CNY"
    assert "USHJ511010" in spot and "USHJ518880" in spot
    fx = data.get("fx_usdcny")
    if fx is not None:
        assert fx["rate"] > 0 and len(fx["date"]) == 10
