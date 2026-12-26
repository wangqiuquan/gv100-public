"""Unit tests for scripts/notify_weekly_review.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = APP_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import notify_m3_signal
import notify_weekly_review


def _make_sample_snapshots(
    *,
    gv100_date: str = "2026-12-25",
    p48_date: str = "2026-12-25",
    cn_etf_fallbacks: list[str] | None = None,
    pre5y_failures: dict[str, str] | None = None,
    us_errors: dict[str, str] | None = None,
    t2_prem_skipped: str | None = None,
    p63_trades: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any] | None]:
    gv_curve = [
        {"d": "2026-12-18", "F5": 1.00, "F3": 1.00, "R3": 1.00, "A3": 1.00},
        {"d": "2026-12-21", "F5": 1.01, "F3": 1.02, "R3": 0.99, "A3": 1.03},
        {"d": "2026-12-25", "F5": 1.05, "F3": 1.04, "R3": 0.98, "A3": 1.06},
    ]
    mb_curve_p63_10k = [
        ["2026-12-18", 20.0],
        ["2026-12-21", 20.5],
        ["2026-12-25", 21.0],
    ]
    mb_curve_p63_5k = [
        ["2026-12-18", 25.0],
        ["2026-12-25", 24.0],
    ]
    return {
        "GV100": {
            "meta": {
                "latest_trade_date": gv100_date,
                "us_fetch_errors": us_errors or {},
                "data_sources": {
                    "cn_etf": "tencent_fqkline" if cn_etf_fallbacks else "hithink_api",
                    "cn_etf_ths_count": 0 if cn_etf_fallbacks else 21,
                    "cn_etf_fallbacks": cn_etf_fallbacks or [],
                    "cn_etf_backfill_failures": pre5y_failures,
                    "t2_prem_513100_skipped": t2_prem_skipped,
                },
            },
            "gv100": {
                "etf_basis": {
                    "live_signal": {"current_label": "价值100 ETF", "next_check_date": "2027-01-01"},
                    "a3_live_signal": {"current_label": "价值100 ETF", "fast_exit_active": False},
                    "f5_live_signal": {"state_summary": "满仓价值100"},
                    "f3_live_signal": {"state_summary": "满仓价值100"},
                    "rebalance_assistant": {
                        "monthly_5050": {"next_rebal_date": "2026-12-31"},
                        "quarterly_5050": {"next_rebal_date": "2026-12-31"},
                    },
                    "windows": {"full": {"curve": gv_curve}},
                }
            },
        },
        "P63": {
            "meta": {"latest_trade_date": "2026-12-25"},
            "strategies": {
                "P63_2_10K_CB70_G30": {
                    "gate_open": False,
                    "action": {"code": "HOLD_DEFENSIVE", "label": "空窗期防守"},
                    "held_stocks": [{"symbol": "sh.603332", "name": "苏州龙杰"}],
                    "held_etfs": [],
                    "curve": mb_curve_p63_10k,
                    "trades": p63_trades or [],
                },
                "P63_2_5K_CB70_G30": {
                    "gate_open": False,
                    "action": {"code": "HOLD_DEFENSIVE", "label": "空窗期防守"},
                    "held_stocks": [],
                    "held_etfs": [],
                    "curve": mb_curve_p63_5k,
                    "trades": [],
                },
            },
        },
        "P61": {"meta": {"latest_trade_date": "2026-12-25"}},
        "P59": {"meta": {"latest_trade_date": "2026-12-25"}},
        "P48": {
            "meta": {"latest_trade_date": p48_date},
            "strategies": {
                "P48_10K_CB70_G30": {
                    "held_stocks": [{"symbol": "sh.601997"}, {"symbol": "sh.600000"}],
                    "action": {"label": "持有个股（2只）"},
                    "curve": [["2026-12-18", 4.0], ["2026-12-25", 4.2]],
                }
            },
        },
        "M3": {
            "meta": {"latest_trade_date": "2026-12-25"},
            "strategies": {
                "S14_10K_CB70_G30": {
                    "held_stocks": [],
                    "action": {"label": "空窗期 · 持有防守 ETF 底仓"},
                    "curve": [["2026-12-18", 5.0], ["2026-12-25", 5.1]],
                }
            },
        },
    }


def test_iso_week_key_calculation() -> None:
    assert notify_weekly_review.iso_week_key("2026-12-25") == "2026-W52"
    assert notify_weekly_review.iso_week_key("2027-01-01") == "2026-W53"
    assert notify_weekly_review.iso_week_key("2027-01-04") == "2027-W01"
    assert notify_weekly_review.iso_week_key("bad-date") == "unknown"
    assert notify_weekly_review.iso_week_key(None) == "unknown"


def test_compute_weekly_return_prior_week_and_fallbacks() -> None:
    # Prior ISO week base (2026-12-18) -> 2026-12-25
    curve = [["2026-12-18", 10.0], ["2026-12-21", 10.2], ["2026-12-25", 11.0]]
    ret, nav, base_dt = notify_weekly_review.compute_weekly_return(curve, "2026-W52")
    assert ret == pytest.approx(0.10)
    assert nav == pytest.approx(11.0)
    assert base_dt == "2026-12-18"

    # Short curve all in same week with >= 6 bars falls back to curve[-6]
    same_week = [{"d": f"2026-12-2{i}", "nav": 10.0 + i} for i in range(1, 7)]
    ret2, nav2, base_dt2 = notify_weekly_review.compute_weekly_return(same_week, "2026-W52")
    assert base_dt2 == "2026-12-21"
    assert nav2 == pytest.approx(16.0)
    assert ret2 == pytest.approx((16.0 / 11.0) - 1.0)

    # Empty / single-point curves
    assert notify_weekly_review.compute_weekly_return([], "2026-W52") == (None, None, None)
    assert notify_weekly_review.compute_weekly_return([["2026-12-25", 3.5]], "2026-W52") == (None, 3.5, None)


def test_p63_closed_trades_filtered_to_iso_week() -> None:
    trades = [
        {"name": "旧股", "exit_date": "2026-12-14", "net_ret_pct": 2.5, "reason": "HARVEST"},
        {"name": "本周股A", "exit_date": "2026-12-21", "net_ret_pct": 4.2, "reason": "REGIME_EXIT"},
        {"name": "本周股B", "exit_date": "2026-12-25", "net_ret_pct": -1.3, "reason": "STOP"},
        {"name": "下周股", "exit_date": "2026-12-28", "net_ret_pct": 3.0, "reason": "TARGET"},
    ]
    snaps = _make_sample_snapshots(p63_trades=trades)
    report = notify_weekly_review.build_weekly_review_report(snaps, sue_max_date="2026-10-31")
    md = report["summary_markdown"]
    assert "本周股A(+4.20%/REGIME_EXIT)" in md
    assert "本周股B(-1.30%/STOP)" in md
    assert "旧股" not in md
    assert "下周股" not in md


def test_csrc_blackout_proximity() -> None:
    active_jan = notify_weekly_review.check_csrc_blackout("2027-01-20")
    assert active_jan["status"] == "active"
    assert "2027-01-15~01-31" in active_jan["message"]

    active_apr = notify_weekly_review.check_csrc_blackout("2027-04-10")
    assert active_apr["status"] == "active"

    upcoming = notify_weekly_review.check_csrc_blackout("2026-12-25")
    assert upcoming["status"] == "upcoming"
    assert upcoming["days_until"] == 21
    assert "2027-01-15~01-31" in upcoming["message"]

    clear = notify_weekly_review.check_csrc_blackout("2027-06-15")
    assert clear["status"] == "clear"


def test_health_diagnostics_aligned_vs_fallback_stale_and_sue() -> None:
    ok_snaps = _make_sample_snapshots()
    ok_report = notify_weekly_review.build_weekly_review_report(ok_snaps, sue_max_date="2026-10-31")
    assert ok_report["health"]["all_aligned"] is True
    assert ok_report["health"]["sue_status"] == "ok"
    assert "✅ 6/6 已对齐" in ok_report["summary_markdown"]

    warn_snaps = _make_sample_snapshots(
        p48_date="2026-12-24",
        cn_etf_fallbacks=["USHJ510300", "USHJ518880"],
        pre5y_failures={"USHJ510300": "TimeoutError"},
        us_errors={"QQQ": "HTTPError"},
        t2_prem_skipped="unadj_fallback",
    )
    warn_snaps["P59"] = None
    warn_report = notify_weekly_review.build_weekly_review_report(warn_snaps, sue_max_date="2026-07-01")
    h = warn_report["health"]
    assert h["all_aligned"] is False
    assert h["stale_snapshots"] == ["P48:2026-12-24"]
    assert h["missing_snapshots"] == ["P59"]
    assert h["sue_status"] == "warn"
    md = warn_report["summary_markdown"]
    assert "滞后 P48:2026-12-24" in md
    assert "缺失 P59" in md
    assert "回退 `2` 只" in md
    assert "补历史失败 `1`" in md
    assert "美股报错 `1`" in md
    assert "513100溢价跳过:`unadj_fallback`" in md
    assert "> 150天" in md

    crit_report = notify_weekly_review.build_weekly_review_report(ok_snaps, sue_max_date="2026-05-01")
    assert crit_report["health"]["sue_status"] == "crit"
    assert "> 200天" in crit_report["summary_markdown"]


def test_iso_week_monotonic_dedup(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"code": 0})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    state_file = tmp_path / "weekly_notify_state.json"
    env = {"SERVERCHAN_SENDKEY": "SCT_TEST"}
    base_report = notify_weekly_review.build_weekly_review_report(
        _make_sample_snapshots(), sue_max_date="2026-10-31"
    )

    r1 = notify_weekly_review.dispatch_weekly_notifications(
        base_report, state_path=state_file, env=env, client=client
    )
    assert r1["sent"] == ["serverchan"]

    # Same ISO week -> skipped
    r2 = notify_weekly_review.dispatch_weekly_notifications(
        base_report, state_path=state_file, env=env, client=client
    )
    assert r2["sent"] == [] and r2["skipped"] == ["serverchan"]

    # Older ISO week -> skipped (monotonic guard)
    older = dict(base_report, week_key="2026-W51")
    r3 = notify_weekly_review.dispatch_weekly_notifications(
        older, state_path=state_file, env=env, client=client
    )
    assert r3["sent"] == [] and r3["skipped"] == ["serverchan"]

    # Newer ISO week -> sent
    newer = dict(base_report, week_key="2027-W01")
    r4 = notify_weekly_review.dispatch_weekly_notifications(
        newer, state_path=state_file, env=env, client=client
    )
    assert r4["sent"] == ["serverchan"]

    # --force overrides monotonic guard
    r5 = notify_weekly_review.dispatch_weekly_notifications(
        older, state_path=state_file, env=env, force=True, client=client
    )
    assert r5["sent"] == ["serverchan"]
    assert len(calls) == 3


def test_wecom_markdown_cap_and_links() -> None:
    report = notify_weekly_review.build_weekly_review_report(
        _make_sample_snapshots(), sue_max_date="2026-10-31"
    )
    md = report["summary_markdown"]
    assert len(md.encode("utf-8")) <= 3950
    assert "① 本周系统体检" in md
    assert "② 核心策略周报" in md
    assert "③ 下周日历与风控提醒" in md
    for link in ("#p63", "#ledger", "#overview", "gv100-public.wangqiuquan.workers.dev/#p63"):
        assert link in md

    oversized = "\n".join(f"- **条目{i}** 长文本测试内容用于验证企微字节截断上限" for i in range(150))
    truncated = notify_m3_signal._truncate_wecom_markdown(oversized, max_bytes=3950)
    assert len(truncated.encode("utf-8")) <= 3950
    assert "打开看板" in truncated
