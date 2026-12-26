"""Schema, continuity, causality, fail-closed, and notifier tests for P48_1 cloud pipeline."""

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
from update_p48_snapshot import (
    ALL_DISPLAY_STRATS,
    RELEASE_DATE,
    _fetch_incremental_dividends,
    _fetch_incremental_ext_financials,
    _step_forward_day,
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


def test_p48_dividend_ttm_expiry_and_pagination_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ext_df = pd.DataFrame(
        [
            {"symbol": "sh.600000", "ocf_to_np": 1.0, "yoy_rev": 5.0, "ttm_bonus_per10": 5.0, "div_ttm_yield": 0.05, "last_div_date": "2026-07-01", "last_ext_fin_date": "2026-10-31"},
            {"symbol": "sh.600006", "ocf_to_np": 1.0, "yoy_rev": 5.0, "ttm_bonus_per10": 2.0, "div_ttm_yield": 0.02, "last_div_date": "2025-07-17", "last_ext_fin_date": "2026-10-31"},
        ]
    )
    events_file = tmp_path / "p48_div_events.json"
    # Seed sh.600000 with an old payout (>365d relative to 2026-12-25) and a recent payout
    events_file.write_text(json.dumps({"sh.600000": [["2025-12-20", 3.0], ["2026-07-01", 2.0]]}), encoding="utf-8")

    orig_client = httpx.Client
    seen_urls: list[str] = []

    def ok_handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        rows = [
            {"SECURITY_CODE": "600000", "EX_DIVIDEND_DATE": "2026-12-20 00:00:00", "PRETAX_BONUS_RMB": 1.5},
            {"SECURITY_CODE": "600001", "EX_DIVIDEND_DATE": "2026-12-01 00:00:00", "PRETAX_BONUS_RMB": 0.5},
        ]
        return httpx.Response(200, json={"result": {"data": rows}})

    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: orig_client(*a, transport=httpx.MockTransport(ok_handler), **kw))
    upd, wm = _fetch_incremental_dividends(ext_df, "2026-12-07", "2026-12-25", events_path=events_file, max_pages=3)
    assert wm == "2026-12-20"
    assert "EX_DIVIDEND_DATE" in seen_urls[0] and "2026-12-25" in seen_urls[0]
    # sh.600000: 2025-12-20 (3.0) expired; 2026-07-01 (2.0) + 2026-12-20 (1.5) = 3.5
    assert upd.at[0, "ttm_bonus_per10"] == pytest.approx(3.5)
    # sh.600006: legacy row with last_div_date 2025-07-17 <= 2025-12-25 expired to 0.0
    assert upd.at[1, "ttm_bonus_per10"] == pytest.approx(0.0)

    # Pagination cap hit without stop_early keeps watermark unchanged
    def cap_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"result": {"data": [{"SECURITY_CODE": "600000", "EX_DIVIDEND_DATE": "2026-12-22 00:00:00", "PRETAX_BONUS_RMB": 0.5}]}},
        )

    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: orig_client(*a, transport=httpx.MockTransport(cap_handler), **kw))
    _, wm_cap = _fetch_incremental_dividends(ext_df, "2026-12-07", "2026-12-25", events_path=tmp_path / "ev2.json", max_pages=2)
    assert wm_cap == "2026-12-07"


def test_p48_ext_financials_pagination_cap_preserves_watermark(monkeypatch: pytest.MonkeyPatch) -> None:
    ext_df = pd.DataFrame(
        [{"symbol": "sh.600000", "ocf_to_np": 1.0, "yoy_rev": 5.0, "ttm_bonus_per10": 1.0, "div_ttm_yield": 0.01, "last_div_date": "2026-07-01", "last_ext_fin_date": "2026-10-31"}]
    )
    orig_client = httpx.Client

    def cap_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "data": [
                        {
                            "SECURITY_CODE": "600000",
                            "NOTICE_DATE": "2026-11-10 00:00:00",
                            "TOTALOPERATEREVETZ": 12.0,
                            "BASIC_EPS": 1.0,
                            "MGJYXJJE": 1.2,
                            "PARENT_NETPROFIT": 5e8,
                        }
                    ]
                }
            },
        )

    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: orig_client(*a, transport=httpx.MockTransport(cap_handler), **kw))
    _, wm = _fetch_incremental_ext_financials(ext_df, "2026-10-31", max_pages=2)
    assert wm == "2026-10-31"


def test_p48_defensive_etf_entry_waits_for_stuck_sell() -> None:
    vid = "P48_STD_B70_G30"
    fund_df = pd.DataFrame(
        [
            {
                "symbol": "sh.600001",
                "name": "测试股",
                "pub_date": "2026-10-31",
                "ann_np_yi": 2.0,
                "ann_rev_yi": 10.0,
                "ocf_per_share": 1.0,
                "roe_avg": 10.0,
                "pit_ep": 0.08,
                "cap_yi": 50.0,
                "bar_index": 200,
                "is_st": False,
                "last_close": 10.0,
            }
        ]
    )
    ext_df = pd.DataFrame(
        [{"symbol": "sh.600001", "ocf_to_np": 1.5, "yoy_rev": 5.0, "ttm_bonus_per10": 4.0, "div_ttm_yield": 0.04, "last_div_date": "2026-07-01", "last_ext_fin_date": "2026-10-31"}]
    )
    bars_d1 = pd.DataFrame(
        [
            {
                "symbol": "sh.600001",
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
        ]
    )
    etf_std = {
        "USHJ511010": {"2026-12-28": {"open": 100.0, "close": 100.0}, "2026-12-29": {"open": 100.0, "close": 100.0}},
        "USHJ518880": {"2026-12-28": {"open": 5.0, "close": 5.0}, "2026-12-29": {"open": 5.0, "close": 5.0}},
    }
    state: dict[str, Any] = {
        "strategies": {
            vid: {
                "cash": 200_000.0,
                "held_stocks": [
                    {
                        "symbol": "sh.600001",
                        "entry_leg": "P48_1",
                        "entry_date": "2026-12-20",
                        "signal_date": "2026-12-19",
                        "pub_date": "2026-10-31",
                        "entry_px": 10.0,
                        "entry_hfq": 10.0,
                        "entry_fac": 1.0,
                        "mark_raw": 10.0,
                        "mark_hfq": 10.0,
                        "shares_left": 1000,
                        "cost": 10_000.0,
                        "received": 0.0,
                        "hold_days": 5,
                    }
                ],
                "etf_held": {},
                "etf_cost_basis": {},
                "etf_last_mark": {},
                "queued_sell_next": [{"symbol": "sh.600001", "signal_date": "2026-12-25", "reason": "VAL_TARGET_22"}],
                "queued_buy_next": [],
                "queued_etf_target_next": {"USHJ511010": 0.7, "USHJ518880": 0.3},
                "forward_nav_points": [],
                "forward_closed_trades": [],
                "forward_closed_campaigns": [],
                "last_exit_dates": {},
                "as_of_date": "2026-12-25",
            }
        }
    }
    _step_forward_day(
        "2026-12-28",
        bars_d1,
        fund_df,
        ext_df,
        {},
        etf_std,
        state,
        [],
        {"sh.600001": "测试股"},
        [vid],
        {"2026-12-28": 0, "2026-12-29": 1},
    )
    st = state["strategies"][vid]
    assert len(st["held_stocks"]) == 1
    assert st["etf_held"] == {}
    assert st["queued_etf_target_next"] == {"USHJ511010": 0.7, "USHJ518880": 0.3}

    # Unconditional ETF exit when target == {}
    st["etf_held"] = {"USHJ511010": 100}
    st["etf_cost_basis"] = {"USHJ511010": 10_000.0}
    st["etf_last_mark"] = {"USHJ511010": 100.0}
    st["queued_etf_target_next"] = {}
    bars_d2 = bars_d1.copy()
    bars_d2["trade_date"] = date(2026, 12, 29)
    _step_forward_day(
        "2026-12-29",
        pd.concat([bars_d1, bars_d2], ignore_index=True),
        fund_df,
        ext_df,
        {},
        etf_std,
        state,
        [],
        {"sh.600001": "测试股"},
        [vid],
        {"2026-12-28": 0, "2026-12-29": 1},
    )
    assert st["etf_held"] == {}
    assert st["queued_etf_target_next"] is None
