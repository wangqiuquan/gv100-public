"""Tests for standalone GV100 + 7 Focus public snapshot pipeline."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfoNotFoundError

import numpy as np
import pandas as pd
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = APP_ROOT / "scripts"
SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import update_snapshot
from update_snapshot import (
    _causal_bar_index,
    _compute_period_returns,
    _downsample_curve,
    _filter_closed_bars,
    _make_b2_5_fn,
    _make_hierarchical_fn,
    _make_paa_fn,
    _make_r2_momentum_fn,
    _period_end_indices,
    _pick_usdcny_from_chart,
    _simulate_focus,
    align_cn_hfq_completeness,
    build_spot_prices,
    fetch_tencent,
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
        assert {"R3_REGRESS_MOM", "A3_FAST_EXIT", "B_5050_M", "B_5050_Q", "B_GRW", "B_VAL"}.issubset(
            set(pack["windows"]["full"]["metrics"].keys())
        )
        assert "A3_FAST_EXIT" in pack["strategy_returns"]
        assert "A3_FAST_EXIT" in pack["switch_history"]
        assert pack["a3_live_signal"]["current_side"] in {"G", "V"}
        assert "A3" in pack["windows"]["full"]["curve"][-1]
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


def test_a3_fast_exit_midweek_asymmetry_and_causality() -> None:
    # End on Thursday 2026-12-17: sharp G drop mid-week makes score(V) > score(G).
    # R3 must wait for Friday (stay G); A3 must exit G -> V immediately on Thursday.
    dates = pd.bdate_range(end="2026-12-17", periods=59).strftime("%Y-%m-%d").tolist()
    assert dates[-1] == "2026-12-17"
    g_c = np.concatenate([np.linspace(1.0, 1.30, 55), np.linspace(1.30, 1.05, 4)])
    v_c = np.concatenate([np.linspace(1.0, 1.02, 55), np.linspace(1.02, 1.35, 4)])
    g_df = pd.DataFrame({"trade_date": dates, "open": g_c, "close": g_c})
    v_df = pd.DataFrame({"trade_date": dates, "open": v_c, "close": v_c})

    thu_res = run_gv100_basis(g_df, v_df, basis_id="etf_basis", g_code="159259", v_code="159263", g_label="G", v_label="V")
    assert thu_res["live_signal"]["current_side"] == "G"
    assert thu_res["a3_live_signal"]["current_side"] == "V"
    assert thu_res["a3_live_signal"]["fast_exit_active"] is True
    # Verify A3 exited mid-week (after prior Friday 2026-12-11, on or before Thursday 2026-12-17)
    assert "2026-12-11" < thu_res["a3_live_signal"]["last_switch_date"] <= "2026-12-17"
    # Verify signal_changed_today is True on the exact mid-week bar A3 first switched
    sw_sig_date = thu_res["switch_history"]["A3_FAST_EXIT"][0]["signal_date"]
    sw_idx = dates.index(sw_sig_date) + 1
    exact_res = run_gv100_basis(
        g_df.iloc[:sw_idx].reset_index(drop=True),
        v_df.iloc[:sw_idx].reset_index(drop=True),
        basis_id="etf_basis",
        g_code="159259",
        v_code="159263",
        g_label="G",
        v_label="V",
    )
    assert exact_res["live_signal"]["current_side"] == "G"
    assert exact_res["a3_live_signal"]["current_side"] == "V"
    assert exact_res["a3_live_signal"]["signal_changed_today"] is True

    # Prefix-truncation causality check on A3_FAST_EXIT (600 deterministic bars)
    rng = np.random.default_rng(7)
    d2 = pd.bdate_range("2020-01-02", periods=600).strftime("%Y-%m-%d").tolist()
    g2 = 1.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.015, size=600))
    v2 = 1.0 * np.cumprod(1.0 + rng.normal(0.0004, 0.010, size=600))
    g2_df = pd.DataFrame({"trade_date": d2, "open": g2 * 0.999, "close": g2})
    v2_df = pd.DataFrame({"trade_date": d2, "open": v2 * 0.999, "close": v2})
    cutoff = d2[399]
    full = run_gv100_basis(g2_df, v2_df, basis_id="etf_basis", g_code="159259", v_code="159263", g_label="G", v_label="V")
    pref = run_gv100_basis(
        g2_df.iloc[:400].reset_index(drop=True),
        v2_df.iloc[:400].reset_index(drop=True),
        basis_id="etf_basis",
        g_code="159259",
        v_code="159263",
        g_label="G",
        v_label="V",
    )
    full_sw = [s for s in reversed(full["switch_history"]["A3_FAST_EXIT"]) if s["date"] < cutoff]
    pref_sw = [s for s in reversed(pref["switch_history"]["A3_FAST_EXIT"]) if s["date"] < cutoff]
    assert len(full_sw) == len(pref_sw)
    for a, b in zip(full_sw, pref_sw, strict=True):
        assert a["date"] == b["date"]
        assert a["direction"] == b["direction"]
        assert abs(a["nav"] - b["nav"]) < 1e-4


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


def test_filter_closed_bars_cn_and_us_with_dst_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    cn_df = pd.DataFrame(
        {
            "trade_date": ["2026-12-18", "2026-12-21"],
            "open": [1.0, 1.01],
            "close": [1.0, 1.02],
        }
    )
    # 2026-12-21 09:55 CST == 2026-12-21 01:55 UTC (intraday CN)
    cn_morning_utc = datetime(2026, 12, 21, 1, 55, tzinfo=UTC)
    assert _filter_closed_bars(cn_df, "CN", cn_morning_utc)["trade_date"].tolist() == ["2026-12-18"]
    assert _filter_closed_bars(cn_df, "CNINDEX", cn_morning_utc)["trade_date"].tolist() == ["2026-12-18"]

    # 2026-12-21 15:05 CST == 2026-12-21 07:05 UTC (CN closed)
    cn_close_utc = datetime(2026, 12, 21, 7, 5, tzinfo=UTC)
    assert _filter_closed_bars(cn_df, "CN", cn_close_utc)["trade_date"].tolist() == ["2026-12-18", "2026-12-21"]

    # US winter EST (UTC-5): 2026-12-21 15:00 UTC == 10:00 EST (intraday)
    us_df = pd.DataFrame(
        {
            "trade_date": ["2026-12-18", "2026-12-21"],
            "open": [100.0, 101.0],
            "close": [100.0, 101.5],
        }
    )
    us_intraday_est = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
    us_closed_est = datetime(2026, 12, 21, 21, 20, tzinfo=UTC)  # 16:20 EST
    assert _filter_closed_bars(us_df, "US", us_intraday_est)["trade_date"].tolist() == ["2026-12-18"]
    assert _filter_closed_bars(us_df, "US", us_closed_est)["trade_date"].tolist() == ["2026-12-18", "2026-12-21"]

    # Force pure-stdlib DST fallback (Windows without tzdata) for both EST & EDT
    def _no_tzdata(_name: str):
        raise ZoneInfoNotFoundError("no tzdata")

    monkeypatch.setattr(update_snapshot, "ZoneInfo", _no_tzdata)
    assert _filter_closed_bars(us_df, "US", us_intraday_est)["trade_date"].tolist() == ["2026-12-18"]
    assert _filter_closed_bars(us_df, "US", us_closed_est)["trade_date"].tolist() == ["2026-12-18", "2026-12-21"]

    # US summer EDT (UTC-4): 2026-07-06 20:10 UTC == 16:10 EDT (still < 16:15), 20:20 UTC == 16:20 EDT (closed)
    us_sum_df = pd.DataFrame(
        {
            "trade_date": ["2026-07-03", "2026-07-06"],
            "open": [100.0, 101.0],
            "close": [100.0, 101.5],
        }
    )
    assert _filter_closed_bars(us_sum_df, "US", datetime(2026, 7, 6, 20, 10, tzinfo=UTC))["trade_date"].tolist() == [
        "2026-07-03"
    ]
    assert _filter_closed_bars(us_sum_df, "US", datetime(2026, 7, 6, 20, 20, tzinfo=UTC))["trade_date"].tolist() == [
        "2026-07-03",
        "2026-07-06",
    ]


def test_downsample_curve_preserves_dense_260_day_tail_and_keep_dates() -> None:
    dates = pd.bdate_range(end="2026-12-18", periods=1500).strftime("%Y-%m-%d").tolist()
    vals = np.linspace(1.0, 2.5, 1500)
    keep_dt = dates[257]
    pts = _downsample_curve(dates, {"nav": vals}, max_points=360, dense_tail_points=260, keep_dates={keep_dt})
    out_dates = [p["d"] for p in pts]
    assert out_dates[-260:] == dates[-260:]
    assert keep_dt in out_dates
    assert out_dates[0] == dates[0]
    assert out_dates[-1] == dates[-1]
    assert len(out_dates) < 400


def test_simulate_focus_no_false_drift_rebalance_and_real_switch() -> None:
    dates = pd.bdate_range("2025-01-02", periods=100).strftime("%Y-%m-%d").tolist()
    # A doubles while B stays flat -> huge natural weight drift (>16%) away from 50/50
    a_c = np.linspace(1.0, 2.0, 100)
    b_c = np.full(100, 1.0)
    bars = {
        "AAA": (dates, a_c, a_c),
        "BBB": (dates, b_c, b_c),
    }

    def _const_5050(_bars, full_cal):
        return [{"AAA": 0.5, "BBB": 0.5} for _ in full_cal]

    res_const = _simulate_focus(
        "TEST_CONST",
        {"release_date": "2025-06-01"},
        bars,
        ["AAA", "BBB"],
        _const_5050,
        start_date=dates[0],
        rebalance_threshold=0.01,
    )
    assert res_const["recent_switches"] == []
    assert res_const["last_switch_date"] == dates[0]

    # Single genuine target change at index 50 -> exactly one switch at index 51 open
    def _one_switch(_bars, full_cal):
        return [{"AAA": 0.5, "BBB": 0.5} if i < 50 else {"AAA": 1.0} for i in range(len(full_cal))]

    res_sw = _simulate_focus(
        "TEST_SW",
        {"release_date": "2025-06-01"},
        bars,
        ["AAA", "BBB"],
        _one_switch,
        start_date=dates[0],
        rebalance_threshold=0.01,
    )
    assert len(res_sw["recent_switches"]) == 1
    assert res_sw["recent_switches"][0]["date"] == dates[51]
    assert res_sw["last_switch_date"] == dates[51]


def test_holiday_causal_alignment_uses_latest_closed_bar() -> None:
    dates = pd.bdate_range("2024-01-02", periods=300).strftime("%Y-%m-%d").tolist()
    # Strong rising asset missing the final date (simulating cross-market holiday on dt = dates[-1])
    hol_dates = dates[:-1]
    hol_c = np.linspace(1.0, 3.0, len(hol_dates))
    flat_c = np.linspace(1.0, 1.05, len(dates))
    late_dates = dates[-10:]
    late_c = np.linspace(1.0, 10.0, len(late_dates))

    assert _causal_bar_index(hol_dates, dates[-1]) == len(hol_dates) - 1
    assert _causal_bar_index(late_dates, dates[10]) == -1

    bars = {
        "HOL": (hol_dates, hol_c, hol_c),
        "FLAT": (dates, flat_c, flat_c),
        "LATE": (late_dates, late_c, late_c),
    }
    r2_fn = _make_r2_momentum_fn(["HOL", "FLAT", "LATE"], 25, "daily", True, "FLAT")
    weights = r2_fn(bars, dates)
    assert weights[-1] == {"HOL": 1.0}

    # PAA must still score a US ETF on a CN-only day (and vice versa) via causal lookup
    paa_bars: dict[str, tuple[list[str], np.ndarray, np.ndarray]] = {
        "USHJ511010": (dates, flat_c, flat_c),
        "USHJ518880": (dates, hol_c, hol_c),
        "SPY": (hol_dates, hol_c, hol_c),
        "USHJ510300": (dates, flat_c, flat_c),
    }
    paa_w = _make_paa_fn()(paa_bars, dates)
    # On final bar dates[-1], SPY (missing that day due to holiday) must still be evaluated and selected
    assert "SPY" in paa_w[-1]

    # B2_5 must still evaluate QQQ/TQQQ on a day missing from US bars
    b25_bars = {
        "USZJ159915": (dates, flat_c, flat_c),
        "USHJ510300": (dates, flat_c, flat_c),
        "USHJ518880": (dates, flat_c, flat_c),
        "USHJ512800": (dates, flat_c, flat_c),
        "USHJ511010": (dates, flat_c, flat_c),
        "QQQ": (hol_dates, hol_c, hol_c),
        "TQQQ": (hol_dates, hol_c, hol_c),
        "TLT": (hol_dates, flat_c, flat_c),
        "BIL": (hol_dates, flat_c, flat_c),
    }
    b25_w = _make_b2_5_fn()(b25_bars, dates)
    assert b25_w[-1].get("TQQQ", 0.0) == pytest.approx(0.35)

    # Hierarchical V3_3/M5_1 must keep USZJ159985 / USHJ513100 eligible on holiday gap
    h_bars = {
        "USZJ159915": (dates, flat_c, flat_c),
        "USHJ518880": (dates, flat_c, flat_c),
        "USHJ513100": (hol_dates, hol_c, hol_c),
        "USZJ159985": (dates, flat_c, flat_c),
        "USHJ511010": (dates, flat_c, flat_c),
    }
    h_w = _make_hierarchical_fn(None)(h_bars, dates)
    assert h_w[-1] == {"USHJ513100": 1.0}


def test_compute_period_returns_exact_calendar_lookback() -> None:
    dates = [
        "2025-12-18",
        "2026-09-18",
        "2026-11-17",  # <= 2026-11-18 cutoff
        "2026-12-17",
        "2026-12-18",
    ]
    vals = np.array([1.0, 1.2, 1.5, 1.8, 2.0])
    pr = _compute_period_returns(dates, vals)
    assert pr == {
        "d1": round(2.0 / 1.8 - 1.0, 5),
        "m1": round(2.0 / 1.5 - 1.0, 5),
        "m3": round(2.0 / 1.2 - 1.0, 5),
        "y1": round(2.0 / 1.0 - 1.0, 5),
        "all": round(2.0 / 1.0 - 1.0, 5),
    }

    # Short history -> m3 / y1 must be None
    short_pr = _compute_period_returns(["2026-11-18", "2026-12-17", "2026-12-18"], np.array([1.0, 1.1, 1.2]))
    assert short_pr["d1"] == round(1.2 / 1.1 - 1.0, 5)
    assert short_pr["m1"] == round(1.2 / 1.0 - 1.0, 5)
    assert short_pr["m3"] is None
    assert short_pr["y1"] is None
    assert short_pr["all"] == round(1.2 / 1.0 - 1.0, 5)


def test_fetch_tencent_requests_hfq_and_falls_back_to_day() -> None:
    called_urls: list[str] = []

    def _mock_get(url: str):
        called_urls.append(url)
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if "hfq" in url and "510300" in url:
            resp.json.return_value = {
                "data": {
                    "sh510300": {
                        "hfqday": [
                            ["2026-12-17", "4.10", "4.12", "4.15", "4.09"],
                            ["2026-12-18", "4.12", "4.16", "4.18", "4.11"],
                        ]
                    }
                }
            }
        else:
            resp.json.return_value = {
                "data": {
                    "sz159259": {
                        "day": [
                            ["2026-12-17", "0.87", "0.88", "0.89", "0.86"],
                            ["2026-12-18", "0.88", "0.89", "0.90", "0.87"],
                        ]
                    }
                }
            }
        return resp

    client = MagicMock()
    client.get.side_effect = _mock_get

    df_hfq = fetch_tencent(client, "USHJ510300", "1.510300", adjusted=True, beg_iso="2026-12-01", end_iso="2026-12-18")
    assert "hfq" in called_urls[0] and "qfq" not in called_urls[0]
    assert df_hfq["close"].tolist() == [4.12, 4.16]

    df_fb = fetch_tencent(client, "USZJ159259", "0.159259", adjusted=True, beg_iso="2026-12-01", end_iso="2026-12-18")
    assert "hfq" in called_urls[1]
    assert df_fb["close"].tolist() == [0.88, 0.89]


def test_snapshot_period_returns_dense_tail_and_no_drift_switches() -> None:
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert data["meta"]["latest_trade_date"] >= "2026-12-18"
    expected_keys = {"d1", "m1", "m3", "y1", "all"}
    gv_strategies = {
        "R3_REGRESS_MOM",
        "A3_FAST_EXIT",
        "F5_DYN_DEFENSE",
        "F3_CN_BG",
        "B_5050_M",
        "B_5050_Q",
        "B_GRW",
        "B_VAL",
    }

    for basis in ("etf_basis", "index_basis"):
        pack = data["gv100"][basis]
        sr = pack["strategy_returns"]
        assert gv_strategies.issubset(sr.keys())
        for sk in gv_strategies:
            assert set(sr[sk].keys()) == expected_keys
            assert sr[sk]["d1"] is not None
            assert sr[sk]["all"] is not None
        for wname, win in pack["windows"].items():
            pts = win["curve"]
            end_d = pd.Timestamp(pts[-1]["d"])
            m1_cut = (end_d - pd.DateOffset(months=1)).strftime("%Y-%m-%d")
            m3_cut = (end_d - pd.DateOffset(months=3)).strftime("%Y-%m-%d")
            assert sum(1 for p in pts if p["d"] >= m1_cut) >= 18, f"{basis}.{wname} sparse 1M"
            assert sum(1 for p in pts if p["d"] >= m3_cut) >= 55, f"{basis}.{wname} sparse 3M"

    for item in data["focus_strategies"]:
        pr = item["period_returns"]
        assert set(pr.keys()) == expected_keys
        assert pr["d1"] is not None and pr["m1"] is not None and pr["m3"] is not None and pr["y1"] is not None
        pts = item["curve"]
        end_d = pd.Timestamp(pts[-1]["d"])
        m1_cut = (end_d - pd.DateOffset(months=1)).strftime("%Y-%m-%d")
        m3_cut = (end_d - pd.DateOffset(months=3)).strftime("%Y-%m-%d")
        assert sum(1 for p in pts if p["d"] >= m1_cut) >= 18, f"{item['id']} sparse 1M"
        assert sum(1 for p in pts if p["d"] >= m3_cut) >= 55, f"{item['id']} sparse 3M"

        if item["id"] == "PAA":
            assert all(sw["turnover"] >= 0.05 for sw in item["recent_switches"]), (
                f"PAA spurious drift switches: {[(s['date'], s['turnover']) for s in item['recent_switches']]}"
            )
        if item["id"] == "B2_6":
            assert all(sw["turnover"] >= 0.1 for sw in item["recent_switches"]), (
                f"B2_6 spurious drift switches: {[(s['date'], s['turnover']) for s in item['recent_switches']]}"
            )


def test_align_cn_hfq_completeness_bridge_and_guards() -> None:
    def _df(rows: list[tuple[str, float]]) -> pd.DataFrame:
        return pd.DataFrame(
            [{"trade_date": d, "open": c, "close": c, "high": c, "low": c} for d, c in rows]
        )

    cn_hfq = {
        "A": _df([("2026-12-21", 10.0), ("2026-12-22", 10.2)]),
        "B": _df([("2026-12-21", 4.0)]),
    }
    cn_unadj = {
        "A": _df([("2026-12-21", 10.0), ("2026-12-22", 10.2)]),
        "B": _df([("2026-12-21", 2.0), ("2026-12-22", 2.1)]),
    }
    qt = {"B": {"prev_close": 2.0, "qt_date": "2026-12-22"}}
    aligned, common_dt, ext = align_cn_hfq_completeness(cn_hfq, cn_unadj, qt_info=qt)
    assert common_dt == "2026-12-22"
    assert ext == ["B"]
    assert abs(float(aligned["B"]["close"].iloc[-1]) - 4.2) < 1e-6

    qt_exdiv = {"B": {"prev_close": 1.90, "qt_date": "2026-12-22"}}
    aligned2, common_dt2, ext2 = align_cn_hfq_completeness(cn_hfq, cn_unadj, qt_info=qt_exdiv)
    assert common_dt2 == "2026-12-21"
    assert ext2 == []
    assert str(aligned2["A"]["trade_date"].iloc[-1]) == "2026-12-21"
    assert str(aligned2["B"]["trade_date"].iloc[-1]) == "2026-12-21"


def test_f5_and_f3_defense_causality_and_r3_invariance() -> None:
    dates = pd.bdate_range("2024-01-02", periods=220).strftime("%Y-%m-%d").tolist()
    n = len(dates)
    rng = np.random.default_rng(7)
    # Build synthetic rally -> crash-vol -> bear scenario to exercise both brakes
    g_ret = np.full(n, 0.002)
    g_ret[130:160] = rng.normal(-0.008, 0.036, 30)  # crash volatility > 48%
    g_ret[160:] = -0.003
    v_ret = np.full(n, 0.001)
    v_ret[130:160] = rng.normal(-0.006, 0.032, 30)
    v_ret[160:] = -0.0025

    gc = 100.0 * np.cumprod(1.0 + g_ret)
    vc = 100.0 * np.cumprod(1.0 + v_ret)
    bc = 100.0 * np.cumprod(1.0 + np.full(n, 0.00015))
    xc = 100.0 * np.cumprod(1.0 + np.full(n, 0.0008))
    nc = 100.0 * np.cumprod(1.0 + np.full(n, 0.0010))

    g_df = pd.DataFrame({"trade_date": dates, "open": gc, "close": gc})
    v_df = pd.DataFrame({"trade_date": dates, "open": vc, "close": vc})
    b_df = pd.DataFrame({"trade_date": dates, "open": bc, "close": bc})
    x_df = pd.DataFrame({"trade_date": dates, "open": xc, "close": xc})
    n_df = pd.DataFrame({"trade_date": dates, "open": nc, "close": nc})

    base = run_gv100_basis(
        g_df, v_df, basis_id="index_basis", g_code="480080", v_code="480081", g_label="成长100R", v_label="价值100R"
    )
    full = run_gv100_basis(
        g_df,
        v_df,
        basis_id="index_basis",
        g_code="480080",
        v_code="480081",
        g_label="成长100R",
        v_label="价值100R",
        bond_df=b_df,
        gold_df=x_df,
        ndx_df=n_df,
    )

    # R3 and A3 must remain bit-for-bit identical when defensive legs are attached
    assert full["live_signal"] == base["live_signal"]
    assert full["a3_live_signal"] == base["a3_live_signal"]
    assert full["windows"]["full"]["metrics"]["R3_REGRESS_MOM"] == base["windows"]["full"]["metrics"]["R3_REGRESS_MOM"]
    assert full["windows"]["full"]["metrics"]["A3_FAST_EXIT"] == base["windows"]["full"]["metrics"]["A3_FAST_EXIT"]

    # F5 and F3 present, weights sum to 1.0, dual <MA120 bear cap active at end
    for sig_key, m_key in (("f5_live_signal", "F5_DYN_DEFENSE"), ("f3_live_signal", "F3_CN_BG")):
        sig = full[sig_key]
        w_sum = sum(item["weight"] for item in sig["current_weights"])
        assert abs(w_sum - 1.0) < 1e-3
        assert sig["bear_cap_active"] is True
        assert sig["equity_weight"] <= 0.50
        assert m_key in full["windows"]["full"]["metrics"]

    # Hard prefix-truncation causality check at bar 155
    cut = 155
    pref = run_gv100_basis(
        g_df.iloc[:cut].reset_index(drop=True),
        v_df.iloc[:cut].reset_index(drop=True),
        basis_id="index_basis",
        g_code="480080",
        v_code="480081",
        g_label="成长100R",
        v_label="价值100R",
        bond_df=b_df.iloc[:cut].reset_index(drop=True),
        gold_df=x_df.iloc[:cut].reset_index(drop=True),
        ndx_df=n_df.iloc[:cut].reset_index(drop=True),
    )
    pref_dt = dates[cut - 1]
    full_map = {pt["d"]: pt for pt in full["windows"]["full"]["curve"]}
    for pt in pref["windows"]["full"]["curve"]:
        if pt["d"] <= pref_dt and pt["d"] in full_map:
            assert abs(pt["F5"] - full_map[pt["d"]]["F5"]) < 1e-4
            assert abs(pt["F3"] - full_map[pt["d"]]["F3"]) < 1e-4

    # Pre-listing fallback: omit GOLD and NDX before end -> F3 falls back to 100% BOND (511010)
    later_dt = dates[-5]
    late_x = x_df[x_df["trade_date"] >= later_dt].reset_index(drop=True)
    late_n = n_df[n_df["trade_date"] >= later_dt].reset_index(drop=True)
    fb = run_gv100_basis(
        g_df.iloc[:cut].reset_index(drop=True),
        v_df.iloc[:cut].reset_index(drop=True),
        basis_id="index_basis",
        g_code="480080",
        v_code="480081",
        g_label="成长100R",
        v_label="价值100R",
        bond_df=b_df.iloc[:cut].reset_index(drop=True),
        gold_df=late_x,
        ndx_df=late_n,
    )
    f3_fb_codes = {w["code"]: w["weight"] for w in fb["f3_live_signal"]["current_weights"]}
    assert "518880" not in f3_fb_codes
    assert "513100" not in f3_fb_codes
    if fb["f3_live_signal"]["equity_weight"] < 0.99:
        assert f3_fb_codes.get("511010", 0.0) > 0.0


def test_f5_f3_previous_weights_on_signal_changed_and_bt2_no_false_rebal() -> None:
    # Build deterministic series with high-vol crash (bt==2) followed by recovery
    dates = pd.bdate_range("2024-01-02", periods=220).strftime("%Y-%m-%d").tolist()
    n = len(dates)
    rng = np.random.default_rng(7)
    g_ret = np.full(n, 0.002)
    g_ret[130:160] = rng.normal(-0.008, 0.036, 30)
    g_ret[160:] = -0.003
    v_ret = np.full(n, 0.001)
    v_ret[130:160] = rng.normal(-0.006, 0.032, 30)
    v_ret[160:] = -0.0025

    gc = 100.0 * np.cumprod(1.0 + g_ret)
    vc = 100.0 * np.cumprod(1.0 + v_ret)
    bc = 100.0 * np.cumprod(1.0 + np.full(n, 0.00015))
    xc = 100.0 * np.cumprod(1.0 + np.full(n, 0.0008))
    nc = 100.0 * np.cumprod(1.0 + np.full(n, 0.0010))

    g_df = pd.DataFrame({"trade_date": dates, "open": gc, "close": gc})
    v_df = pd.DataFrame({"trade_date": dates, "open": vc, "close": vc})
    b_df = pd.DataFrame({"trade_date": dates, "open": bc, "close": bc})
    x_df = pd.DataFrame({"trade_date": dates, "open": xc, "close": xc})
    n_df = pd.DataFrame({"trade_date": dates, "open": nc, "close": nc})

    prev_f5_codes: dict[str, float] | None = None
    saw_real_switch = False
    for cut in range(120, 175):
        res = run_gv100_basis(
            g_df.iloc[:cut].reset_index(drop=True),
            v_df.iloc[:cut].reset_index(drop=True),
            basis_id="index_basis",
            g_code="480080",
            v_code="480081",
            g_label="成长100R",
            v_label="价值100R",
            bond_df=b_df.iloc[:cut].reset_index(drop=True),
            gold_df=x_df.iloc[:cut].reset_index(drop=True),
            ndx_df=n_df.iloc[:cut].reset_index(drop=True),
        )
        sig = res["f5_live_signal"]
        curr_map = {w["code"]: w["weight"] for w in sig["current_weights"]}
        # Format hygiene: no trailing space, space before % for partial weights
        assert sig["state_summary"] == sig["state_summary"].strip()
        assert not sig["state_summary"].endswith(" ")
        if sig["signal_changed_today"] and prev_f5_codes is not None:
            saw_real_switch = True
            prev_map = {w["code"]: w["weight"] for w in sig["previous_weights"]}
            # Must never report unchanged weights as signal_changed_today
            all_k = set(curr_map) | set(prev_map)
            assert sum(abs(curr_map.get(k, 0.0) - prev_map.get(k, 0.0)) for k in all_k) > 1e-3
            # previous_weights must match the actual prior bar target weights
            for k in set(prev_f5_codes) | set(prev_map):
                assert abs(prev_f5_codes.get(k, 0.0) - prev_map.get(k, 0.0)) < 1e-3
        prev_f5_codes = curr_map
    assert saw_real_switch is True


def test_write_snapshot_atomic_strict_guards(tmp_path: Path) -> None:
    target = tmp_path / "strict.json"

    # Reject NaN even on fresh file
    with pytest.raises(ValueError):
        write_snapshot_atomic({"meta": {"latest_trade_date": "2026-12-25"}, "bad": float("nan")}, target)

    # Reject empty latest_trade_date
    with pytest.raises(RuntimeError, match="empty meta.latest_trade_date"):
        write_snapshot_atomic({"meta": {"latest_trade_date": ""}}, target)

    def _valid_full() -> dict:
        w1 = [{"symbol": "USZJ159263", "code": "159263", "name": "价值100", "weight": 1.0}]
        def_sig = {"current_weights": w1, "previous_weights": w1}
        basis_ok = {
            "live_signal": {"current_side": "V"},
            "a3_live_signal": {"current_side": "V"},
            "f5_live_signal": def_sig,
            "f3_live_signal": def_sig,
            "windows": {"full": {"start_date": "2013-01-04"}},
        }
        return {
            "meta": {
                "latest_trade_date": "2026-12-25",
                "index_latest_date": "2026-12-25",
                "common_cn_date": "2026-12-25",
                "focus_count": 1,
                "us_fetch_errors": {},
                "data_sources": {
                    "defensive_start_dates": {
                        "USHJ511010": "2013-03-25",
                        "USHJ518880": "2013-07-29",
                        "USHJ513100": "2013-05-15",
                    }
                },
            },
            "gv100": {"etf_basis": basis_ok, "index_basis": basis_ok},
            "focus_strategies": [{"id": "V3_3"}],
        }

    write_snapshot_atomic(_valid_full(), target)

    # Missing f5_live_signal
    s_no_f5 = _valid_full()
    del s_no_f5["gv100"]["etf_basis"]["f5_live_signal"]
    with pytest.raises(RuntimeError, match="f5_live_signal"):
        write_snapshot_atomic(s_no_f5, target)

    # Bad weight sum
    s_bad_w = _valid_full()
    s_bad_w["gv100"]["etf_basis"]["f3_live_signal"] = {
        "current_weights": [{"code": "159263", "weight": 0.4}],
        "previous_weights": [{"code": "159263", "weight": 1.0}],
    }
    with pytest.raises(RuntimeError, match="weights sum"):
        write_snapshot_atomic(s_bad_w, target)

    # focus_count mismatch
    s_bad_fc = _valid_full()
    s_bad_fc["meta"]["focus_count"] = 7
    with pytest.raises(RuntimeError, match="focus_count"):
        write_snapshot_atomic(s_bad_fc, target)

    # Regressing index_latest_date / common_cn_date
    s_reg_idx = _valid_full()
    s_reg_idx["meta"]["index_latest_date"] = "2020-01-01"
    with pytest.raises(RuntimeError, match="index_latest_date"):
        write_snapshot_atomic(s_reg_idx, target)

    # Defensive ETF missing pre-2013-08 history
    s_late_def = _valid_full()
    s_late_def["meta"]["data_sources"]["defensive_start_dates"]["USHJ511010"] = "2022-01-04"
    with pytest.raises(RuntimeError, match="USHJ511010"):
        write_snapshot_atomic(s_late_def, target)


def test_can_append_ths_snapshot_and_fetch_tencent_end_filter() -> None:
    tdf = pd.DataFrame([
        {"trade_date": "2026-12-24", "open": 1.0, "close": 1.0, "high": 1.01, "low": 0.99},
    ])
    ok, _ = update_snapshot._can_append_ths_snapshot(
        tdf,
        {"trade_date": "2026-12-25", "open": 1.0, "close": 1.02, "high": 1.03, "low": 0.99, "prev_close": 1.0, "volume": 1000},
    )
    assert ok is True

    # Zero volume rejected
    ok_vol, r_vol = update_snapshot._can_append_ths_snapshot(
        tdf,
        {"trade_date": "2026-12-25", "open": 1.0, "close": 1.02, "high": 1.03, "low": 0.99, "prev_close": 1.0, "volume": 0},
    )
    assert ok_vol is False and r_vol == "zero_volume"

    # Ex-div / prev_close mismatch rejected
    ok_pc, r_pc = update_snapshot._can_append_ths_snapshot(
        tdf,
        {"trade_date": "2026-12-25", "open": 0.95, "close": 0.96, "high": 0.97, "low": 0.94, "prev_close": 0.95, "volume": 1000},
    )
    assert ok_pc is False and r_pc == "prev_close_mismatch"

    # >15% move rejected
    ok_mv, r_mv = update_snapshot._can_append_ths_snapshot(
        tdf,
        {"trade_date": "2026-12-25", "open": 1.0, "close": 1.25, "high": 1.25, "low": 1.0, "prev_close": 1.0, "volume": 1000},
    )
    assert ok_mv is False and r_mv == "move_exceeds_15pct"

    # fetch_tencent must drop rows after end_iso
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "data": {
            "sz159259": {
                "day": [
                    ["2026-12-24", "0.87", "0.88", "0.89", "0.86"],
                    ["2026-12-25", "0.88", "0.89", "0.90", "0.87"],
                    ["2026-12-26", "0.89", "0.91", "0.92", "0.88"],
                ]
            }
        }
    }
    client = MagicMock()
    client.get.return_value = resp
    df = fetch_tencent(client, "USZJ159259", "0.159259", adjusted=False, beg_iso="2026-12-01", end_iso="2026-12-25")
    assert df["trade_date"].tolist() == ["2026-12-24", "2026-12-25"]


def test_build_spot_prices_includes_511220_smallcap_bond() -> None:
    assert "USHJ511220" not in update_snapshot.FOCUS_CN_SECIDS
    assert "USHJ511220" in update_snapshot.SPOT_ONLY_CN_SECIDS
    assert update_snapshot.SPOT_ONLY_CN_SECIDS["USHJ511220"] == "1.511220"
    assert update_snapshot.ETF_NAMES["USHJ511220"] == "城投债ETF"
    cn_unadj = {
        "USHJ511010": pd.DataFrame({"trade_date": ["2026-12-25"], "close": [140.70]}),
        "USHJ511220": pd.DataFrame({"trade_date": ["2026-12-25"], "close": [10.12]}),
    }
    cn_adj = {
        "USHJ511010": pd.DataFrame({"trade_date": ["2026-12-25"], "close": [140.70]}),
    }
    spot = build_spot_prices(cn_unadj, cn_adj, {})
    assert spot["USHJ511220"] == {
        "symbol": "USHJ511220",
        "code": "511220",
        "name": "城投债ETF",
        "date": "2026-12-25",
        "close": 10.12,
        "currency": "CNY",
        "lot_size": 100,
        "market": "CN",
    }
    assert spot["USHJ511010"]["close"] == 140.70

    # Missing spot-only symbol is skipped cleanly without raising
    spot_missing = build_spot_prices({"USHJ511010": cn_unadj["USHJ511010"]}, cn_adj, {})
    assert "USHJ511220" not in spot_missing
    assert "USHJ511010" in spot_missing

