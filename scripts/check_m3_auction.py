"""Pre-open 9:25 call-auction & recent-notice guardrail checker for M3/S14.

Runs right after 09:25 CST on trading days (via GitHub Actions cron `26 1 * * 1-5`).
On normal idle days (no queued buys/sells in `public/data/m3-signal.json`), it exits
immediately with zero notifications and zero API calls.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from hithink_client import (
    fetch_a_share_auction_snapshot,
    fetch_stock_notices,
    fetch_trading_days,
    get_api_key,
)
from notify_m3_signal import (
    BEIJING_TZ,
    _env,
    dispatch_notifications,
)

APP_ROOT = Path(__file__).resolve().parents[1]
SIGNAL_PATH = APP_ROOT / "public" / "data" / "m3-signal.json"
P48_SIGNAL_PATH = APP_ROOT / "public" / "data" / "p48-signal.json"
P59_SIGNAL_PATH = APP_ROOT / "public" / "data" / "p59-signal.json"
P61_SIGNAL_PATH = APP_ROOT / "public" / "data" / "p61-signal.json"
P63_SIGNAL_PATH = APP_ROOT / "public" / "data" / "p63-signal.json"
STATE_PATH = APP_ROOT / "data" / "m3" / "m3_auction_notify_state.json"
DASHBOARD_M3_URL = "https://wangqiuquan.github.io/gv100-public/#m3"
DASHBOARD_P48_URL = "https://wangqiuquan.github.io/gv100-public/#p48"
DASHBOARD_P59_URL = "https://wangqiuquan.github.io/gv100-public/#p59"
DASHBOARD_P61_URL = "https://wangqiuquan.github.io/gv100-public/#p61"
DASHBOARD_P63_URL = "https://wangqiuquan.github.io/gv100-public/#p63"


def filter_fresh_signals(
    named_signals: dict[str, dict[str, Any] | None],
) -> tuple[dict[str, dict[str, Any] | None], str, list[str]]:
    """Drop stale signal files whose latest_trade_date trails max(latest_trade_date)."""
    sig_dates = [
        str(s.get("latest_trade_date") or "")
        for s in named_signals.values()
        if isinstance(s, dict) and s.get("latest_trade_date")
    ]
    max_sig_date = max(sig_dates) if sig_dates else ""
    fresh: dict[str, dict[str, Any] | None] = {}
    stale_lines: list[str] = []
    for name, s in named_signals.items():
        if isinstance(s, dict):
            sdt = str(s.get("latest_trade_date") or "")
            if max_sig_date and sdt and sdt < max_sig_date:
                stale_lines.append(f"{name}({sdt})")
                fresh[name] = None
                continue
        fresh[name] = s
    return fresh, max_sig_date, stale_lines


def collect_queued_stocks(
    signal_data: dict[str, Any],
    p48_signal_data: dict[str, Any] | None = None,
    p59_signal_data: dict[str, Any] | None = None,
    p61_signal_data: dict[str, Any] | None = None,
    p63_signal_data: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Collect unique queued (symbol, side) orders across M3/S14, P48, P59, P61, and P63 tiers."""
    collected: dict[tuple[str, str], dict[str, Any]] = {}

    def _add(item: dict[str, Any], side: str, tier: str) -> None:
        sym = str(item.get("symbol") or "").strip()
        code = str(item.get("code") or "").strip()
        if not sym and len(code) == 6 and code.isdigit():
            sym = f"sh.{code}" if code.startswith(("5", "6", "9")) else f"sz.{code}"
        if not sym:
            return
        key = (sym, side)
        if key not in collected:
            collected[key] = {
                "symbol": sym,
                "code": code or sym[-6:],
                "name": str(item.get("name") or sym),
                "side": side,
                "tiers": [tier],
                "reason_zh": str(item.get("reason_zh") or ""),
            }
        elif tier not in collected[key]["tiers"]:
            collected[key]["tiers"].append(tier)

    for q in signal_data.get("queued_buys") or []:
        _add(q, "BUY", "M3标准")
    for q in signal_data.get("queued_sells") or []:
        _add(q, "SELL", "M3标准")

    for tier_key, tier_lbl in (("small_capital_10k", "1万2槽"), ("small_capital_5k", "5千1槽")):
        tier = signal_data.get(tier_key)
        if not isinstance(tier, dict):
            continue
        for q in tier.get("queued_buys") or []:
            _add(q, "BUY", tier_lbl)
        for q in tier.get("queued_sells") or []:
            _add(q, "SELL", tier_lbl)

    if isinstance(p48_signal_data, dict):
        for tier_key, tier_lbl in (
            ("small_capital_10k", "P48-1万2槽"),
            ("relay_10k", "P48接力"),
            ("standard_8s", "P48标准8槽"),
        ):
            tier = p48_signal_data.get(tier_key)
            if not isinstance(tier, dict):
                continue
            for q in tier.get("queued_buys") or []:
                _add(q, "BUY", tier_lbl)
            for q in tier.get("queued_sells") or []:
                _add(q, "SELL", tier_lbl)

    if isinstance(p59_signal_data, dict):
        for tier_key, tier_lbl in (
            ("small_10k_p59_3", "P59_3-1万"),
            ("small_10k_p59_1", "P59_1-1万"),
            ("small_5k_p59_1", "P59_1-5千"),
            ("standard_8s_p59_1", "P59_1-标准8槽"),
        ):
            tier = p59_signal_data.get(tier_key)
            if not isinstance(tier, dict):
                continue
            for q in tier.get("queued_buys") or []:
                _add(q, "BUY", tier_lbl)
            for q in tier.get("queued_sells") or []:
                _add(q, "SELL", tier_lbl)

    if isinstance(p61_signal_data, dict):
        for tier_key, tier_lbl in (
            ("small_10k_p61_1", "P61_1-1万"),
            ("small_10k_p61_2", "P61_2-1万"),
            ("small_5k_p61_1", "P61_1-5千"),
            ("standard_8s_p61_3", "P61_3-标准8槽"),
            ("standard_8s_p61_1", "P61_1-标准8槽"),
        ):
            tier = p61_signal_data.get(tier_key)
            if not isinstance(tier, dict):
                continue
            for q in tier.get("queued_buys") or []:
                _add(q, "BUY", tier_lbl)
            for q in tier.get("queued_sells") or []:
                _add(q, "SELL", tier_lbl)

    if isinstance(p63_signal_data, dict):
        for tier_key, tier_lbl in (
            ("small_10k_p63_2", "P63_2-1万"),
            ("small_5k_p63_2", "P63_2-5千"),
            ("standard_8s_p63_2", "P63_2-标准8槽"),
            ("standard_4s_p63_2", "P63_2-集中4槽"),
        ):
            tier = p63_signal_data.get(tier_key)
            if not isinstance(tier, dict):
                continue
            for q in tier.get("queued_buys") or []:
                _add(q, "BUY", tier_lbl)
            for q in tier.get("queued_sells") or []:
                _add(q, "SELL", tier_lbl)

    return list(collected.values())


def _status_badge(
    side: str,
    auc: dict[str, Any] | None,
    notice_kws: list[str],
    *,
    auction_failed: bool = False,
) -> tuple[str, bool]:
    flags = list((auc or {}).get("risk_flags") or [])
    if side == "BUY":
        if "limit_up_blocked" in flags:
            return "⛔ 一字涨停买不进/需顺延", True
        if "limit_down_risk" in flags:
            return "⚠️ 竞价跌停/核查公告后再买", True
        if "large_gap_up" in flags:
            return "⚠️ 大幅高开(+5%+)/谨慎追价", True
        if "large_gap_down" in flags:
            return "⚠️ 大幅低开(-5%-)/留意风险", True
        if "zero_auction_vol" in flags:
            return "⚠️ 竞价无成交/留意停牌", True
    else:
        if "limit_down_risk" in flags:
            return "⛔ 跌停封板难卖/密切关注", True
        if "zero_auction_vol" in flags:
            return "⚠️ 竞价无成交/留意停牌", True
    if notice_kws:
        return f"⚠️ 近期公告含[{','.join(notice_kws[:2])}]", True
    if auction_failed and auc is None:
        return "⚠️ 竞价接口异常/待人工复核", True
    return "✅ 正常可参考执行", False


def build_auction_alert(
    queued: list[dict[str, Any]],
    auction_map: dict[str, dict[str, Any]],
    notices_map: dict[str, list[dict[str, Any]]],
    *,
    today_str: str,
    signal_date: str,
    auction_error: str | None = None,
    stale_lines: list[str] | None = None,
) -> dict[str, Any]:
    risk_count = 0
    lines = [
        f"> 核查日 `{today_str}`（信号来源 `{signal_date}`）｜ 09:25 集合竞价终态排雷",
        "",
    ]
    if stale_lines:
        lines.extend([f"> ⚠️ 已跳过过期信号线：`{', '.join(stale_lines)}`（落后于 `{signal_date}`）", ""])
    if auction_error:
        lines.extend([f"> ⚠️ 竞价接口异常降级（`{auction_error}`），仅完成近期公告核查，请手动复核集合竞价。", ""])
    lines.extend(
        [
            "| 方向 | 股票 | 竞价涨跌 | 竞价价 | 结论 |",
            "| :---: | :--- | :---: | :---: | :--- |",
        ]
    )
    detail_notes: list[str] = []

    for item in queued:
        sym = item["symbol"]
        auc = auction_map.get(sym)
        notices = notices_map.get(sym) or []
        notice_kws = list(dict.fromkeys(kw for n in notices for kw in (n.get("risk_keywords") or [])))
        badge, has_risk = _status_badge(item["side"], auc, notice_kws, auction_failed=bool(auction_error))
        if has_risk:
            risk_count += 1
        side_zh = "买入" if item["side"] == "BUY" else "卖出"
        pct_str = f"`{float(auc['auction_pct']):+.2f}%`" if auc and auc.get("auction_pct") is not None else "--"
        px_str = f"¥{float(auc['auction_price']):.2f}" if auc and auc.get("auction_price") is not None else "--"
        tiers_str = "/".join(item["tiers"])
        lines.append(f"| {side_zh} | `{item['code']}` {item['name']} ({tiers_str}) | {pct_str} | {px_str} | {badge} |")
        if notice_kws:
            top_n = next((n for n in notices if n.get("risk_keywords")), notices[0])
            detail_notes.append(f"- `{item['code']}` {item['name']}：{top_n.get('date', '')} {top_n.get('title', '')}")

    if detail_notes:
        lines.extend(["", "**近期风险公告：**", *detail_notes])

    lines.extend(["", f"[打开P63看板]({DASHBOARD_P63_URL})  ｜  [P61]({DASHBOARD_P61_URL})  ｜  [P59]({DASHBOARD_P59_URL})  ｜  [P48]({DASHBOARD_P48_URL})  ｜  [M3]({DASHBOARD_M3_URL})", "", "> 仅作盘前执行排雷参考，未启用自动下单。"])

    title_prefix = f"⚠️ 含 {risk_count} 项风险" if risk_count else "全部正常"
    if auction_error:
        title_prefix = f"⚠️ 竞价降级 · {title_prefix}"
    summary_title = f"【盘前竞价排雷】P63/P61/P59/P48/M3 9:25 竞价核查 · {title_prefix}"
    summary_short = f"{len(queued)}项待执行 · {title_prefix}"[:60]
    items_key = ",".join(sorted(f"{x['code']}:{x['side']}" for x in queued))
    deg_suffix = "|DEG" if auction_error else ""

    return {
        "schema_version": 1,
        "signal_id": f"AUCTION|{today_str}|{items_key}|R{risk_count}{deg_suffix}",
        "latest_trade_date": today_str,
        "has_trade_action": True,
        "risk_count": risk_count,
        "auction_degraded": bool(auction_error),
        "stale_lines": list(stale_lines or []),
        "summary_title": summary_title,
        "summary_short": summary_short,
        "summary_markdown": "\n".join(lines),
    }


def _load_optional_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[auction_check] WARN: failed to read {path} ({type(exc).__name__})", flush=True)
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Check 9:25 call auction & notices for queued M3/S14/P48/P59/P61/P63 trades.")
    parser.add_argument("--signal", type=Path, default=SIGNAL_PATH)
    parser.add_argument("--p48-signal", type=Path, default=P48_SIGNAL_PATH)
    parser.add_argument("--p59-signal", type=Path, default=P59_SIGNAL_PATH)
    parser.add_argument("--p61-signal", type=Path, default=P61_SIGNAL_PATH)
    parser.add_argument("--p63-signal", type=Path, default=P63_SIGNAL_PATH)
    parser.add_argument("--state", type=Path, default=STATE_PATH)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any configured channel fails")
    args = parser.parse_args()

    signal_data = _load_optional_json(args.signal) or {}
    p48_signal_data = _load_optional_json(args.p48_signal)
    p59_signal_data = _load_optional_json(args.p59_signal)
    p61_signal_data = _load_optional_json(args.p61_signal)
    p63_signal_data = _load_optional_json(args.p63_signal)
    if not any((signal_data, p48_signal_data, p59_signal_data, p61_signal_data, p63_signal_data)):
        print(f"[auction_check] Signal files missing ({args.signal}, {args.p48_signal}, {args.p59_signal}, {args.p61_signal}, {args.p63_signal}); exiting quietly.", flush=True)
        return 0

    fresh_signals, max_sig_date, stale_lines = filter_fresh_signals(
        {
            "M3": signal_data or None,
            "P48": p48_signal_data,
            "P59": p59_signal_data,
            "P61": p61_signal_data,
            "P63": p63_signal_data,
        }
    )
    if stale_lines:
        print(f"[auction_check] WARN: skipping stale signal line(s) {stale_lines} (latest={max_sig_date})", flush=True)

    queued = collect_queued_stocks(
        fresh_signals.get("M3") or {},
        fresh_signals.get("P48"),
        fresh_signals.get("P59"),
        fresh_signals.get("P61"),
        fresh_signals.get("P63"),
    )
    if not queued:
        print("[auction_check] No queued M3/S14/P48/P59/P61/P63 trades today; exiting quietly.", flush=True)
        return 0

    api_key = get_api_key()
    if not api_key:
        print("[auction_check] HITHINK_FINANCE_API_KEY not configured; skipping.", flush=True)
        return 0

    today_bj = datetime.now(BEIJING_TZ).date()
    today_str = today_bj.isoformat()
    syms = list(dict.fromkeys(q["symbol"] for q in queued))
    auction_error: str | None = None

    with httpx.Client(timeout=20.0) as client:
        if not args.force:
            try:
                tdays = fetch_trading_days(client, start=today_bj, end=today_bj, api_key=api_key)
                if tdays and today_str not in tdays:
                    print(f"[auction_check] {today_str} is not an A-share trading day; exiting quietly.", flush=True)
                    return 0
            except Exception as exc:  # noqa: BLE001
                print(f"[auction_check] WARN: calendar check skipped ({type(exc).__name__})", flush=True)

        try:
            auction_map = fetch_a_share_auction_snapshot(client, syms, stage="final", api_key=api_key)
        except Exception as exc:  # noqa: BLE001
            auction_error = f"{type(exc).__name__}: {exc}"
            print(f"[auction_check] WARN: auction snapshot fetch failed ({auction_error})", flush=True)
            auction_map = {}

        notices_map: dict[str, list[dict[str, Any]]] = {}
        for sym in syms:
            try:
                notices_map[sym] = fetch_stock_notices(client, sym, limit=3, lookback_days=14, today=today_bj, api_key=api_key)
                time.sleep(0.08)
            except Exception as exc:  # noqa: BLE001
                print(f"[auction_check] WARN: notices skipped for {sym} ({type(exc).__name__})", flush=True)
                notices_map[sym] = []

    alert = build_auction_alert(
        queued,
        auction_map,
        notices_map,
        today_str=today_str,
        signal_date=max_sig_date,
        auction_error=auction_error,
        stale_lines=stale_lines,
    )
    mode = _env("M3_NOTIFY_MODE") or "daily"
    res = dispatch_notifications(
        alert,
        state_path=args.state,
        mode=mode,
        force=args.force,
        dry_run=args.dry_run,
    )
    if res["failed"]:
        print(f"[auction_check] WARN: {len(res['failed'])} channel(s) failed: {res['failed']}", flush=True)
        if args.strict:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
