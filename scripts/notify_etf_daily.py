"""Standalone daily notifier for GV100 (成长×价值) & 7 Focus ETF strategies.

Reuses channel senders and atomic deduplication state helpers from
`notify_m3_signal.py` so zero extra secrets are required (works seamlessly with
the existing `SERVERCHAN_SENDKEY` and all other configured channels).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from notify_m3_signal import (  # noqa: E402
    _env,
    dispatch_notifications,
)

APP_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
NOTIFY_STATE_PATH = APP_ROOT / "data" / "gv100_notify_state.json"
DASHBOARD_CF_URL = "https://gv100-public.wangqiuquan.workers.dev/"
DASHBOARD_GH_URL = "https://wangqiuquan.github.io/gv100-public/"
CHART_BASE_URL = "https://gv100-public.wangqiuquan.workers.dev/data/charts/etf-daily-card.png"

FOCUS_SHORT_TITLES: dict[str, str] = {
    "V3_3": "V3_3 境内宏观T-2",
    "M5_1": "M5_1 境内高弹性",
    "B2_6": "B2_6 五资产双周期",
    "B2_5": "B2_5 200日双引擎",
    "B2_4": "B2_4 全球六大类",
    "PAA": "PAA 半数避险",
    "REF25": "REF25 四大类25日",
}


def _fmt_pct(val: float | None, *, signed: bool = True) -> str:
    if val is None:
        return "--"
    pct = float(val) * 100.0
    if signed:
        return f"{pct:+.2f}%"
    return f"{pct:.2f}%"


def _fmt_weights_compact(weights: list[dict[str, Any]]) -> str:
    if not weights:
        return "空仓"
    parts: list[str] = []
    for w in weights:
        name = str(w.get("name") or w.get("code") or "").replace("ETF", "")
        code = str(w.get("code") or "")
        pct_val = round(float(w.get("weight") or 0.0) * 100.0, 1)
        pct_str = f"{int(pct_val)}" if pct_val.is_integer() else f"{pct_val:.1f}"
        if len(weights) == 1:
            parts.append(f"{name} `{code}`" if code else name)
        else:
            parts.append(f"{name} {pct_str}%")
    return " / ".join(parts)


def _weights_signature(weights: list[dict[str, Any]]) -> str:
    items = sorted(
        f"{w.get('code', '')}:{round(float(w.get('weight') or 0.0) * 1000)}"
        for w in weights
    )
    return ",".join(items)


def build_etf_signal(
    snapshot: dict[str, Any],
    *,
    chart_version: str | None = None,
) -> dict[str, Any]:
    """Build compact notification payload & rich mobile Markdown for ETF strategies."""
    meta = snapshot["meta"]
    latest_date = str(meta["latest_trade_date"])
    eb = snapshot["gv100"]["etf_basis"]
    live = eb["live_signal"]
    rebal = eb["rebalance_assistant"]
    sret = eb["strategy_returns"]
    focus_list: list[dict[str, Any]] = list(snapshot.get("focus_strategies") or [])

    r3_side = str(live.get("current_side") or "")
    r3_code = str(live.get("current_code") or "")
    r3_label = str(live.get("current_label") or r3_code)
    r3_short = r3_label.replace(" ETF", "")
    r3_changed = bool(live.get("signal_changed_today"))
    r3_last_sw = str(live.get("last_switch_date") or "")
    r3_next_chk = str(live.get("next_check_date") or "")

    m50 = rebal["monthly_5050"]
    q50 = rebal["quarterly_5050"]
    m_rebal_due = str(m50.get("next_rebal_date") or "") == latest_date
    q_rebal_due = str(q50.get("next_rebal_date") or "") == latest_date
    rebal_due = m_rebal_due or q_rebal_due

    switched_focus = [f for f in focus_list if f.get("changed_today")]
    has_trade_action = r3_changed or bool(switched_focus) or rebal_due

    focus_sig = ";".join(
        f"{f.get('id')}:{int(bool(f.get('changed_today')))}:{_weights_signature(list(f.get('current_weights') or []))}"
        for f in focus_list
    )
    signal_id = f"{latest_date}|R3:{r3_side}:{int(r3_changed)}|M:{int(m_rebal_due)}Q:{int(q_rebal_due)}|F:{focus_sig}"

    changed_names: list[str] = []
    if r3_changed:
        changed_names.append("R3")
    if m_rebal_due:
        changed_names.append("月50/50")
    if q_rebal_due:
        changed_names.append("季50/50")
    for f in switched_focus:
        changed_names.append(str(f.get("id", "")))

    if changed_names:
        summary_title = f"【ETF换仓提醒】{latest_date} {len(changed_names)}套调仓 · {'/'.join(changed_names[:3])}"
    else:
        summary_title = f"【ETF日报】{latest_date} 成长×价值持{r3_short} · 实盘精选全览"

    ver = chart_version or latest_date
    chart_url = f"{CHART_BASE_URL}?v={ver}"

    status_note = (
        f"🔔 **今日触发调仓**：{'、'.join(changed_names)}"
        if changed_names
        else "今日全部 10 套 ETF 策略**无换仓，继续持有**"
    )

    lines = [
        f"![ETF每日战报]({chart_url})",
        "",
        f"> 📅 交易日：`{latest_date}` ｜ {status_note}",
        f"> ⏱ R3 下次评估：`{r3_next_chk}` ｜ 50/50 下次再平衡：`{m50.get('next_rebal_date')}`（月） / `{q50.get('next_rebal_date')}`（季）",
        "",
        "### 一、成长100 × 价值100（场内 ETF）",
        "",
        "| 策略 | 当前持仓 | 今日 | 近1月 | 成立以来 |",
        "| :--- | :--- | :---: | :---: | :---: |",
        (
            f"| **R3 回归轮动** | {r3_short} `{r3_code}` |"
            f" {_fmt_pct(sret['R3_REGRESS_MOM'].get('d1'))} |"
            f" {_fmt_pct(sret['R3_REGRESS_MOM'].get('m1'))} |"
            f" {_fmt_pct(sret['R3_REGRESS_MOM'].get('all'))} |"
        ),
        (
            f"| 50/50 月度再平衡 | 成长{m50['drifted_growth_weight']*100:.0f}%/价值{m50['drifted_value_weight']*100:.0f}% |"
            f" {_fmt_pct(sret['B_5050_M'].get('d1'))} |"
            f" {_fmt_pct(sret['B_5050_M'].get('m1'))} |"
            f" {_fmt_pct(sret['B_5050_M'].get('all'))} |"
        ),
        (
            f"| 50/50 季度再平衡 | 成长{q50['drifted_growth_weight']*100:.0f}%/价值{q50['drifted_value_weight']*100:.0f}% |"
            f" {_fmt_pct(sret['B_5050_Q'].get('d1'))} |"
            f" {_fmt_pct(sret['B_5050_Q'].get('m1'))} |"
            f" {_fmt_pct(sret['B_5050_Q'].get('all'))} |"
        ),
        "",
        (
            f"25日回归动量分：成长 **{live['growth_25d']['score']:.3f}** vs 价值 **{live['value_25d']['score']:.3f}**"
            f"（差值 `{live['score_gap']:+.3f}` ｜ 上次切换 `{r3_last_sw}`）"
        ),
        "",
        "### 二、实盘精选（7 套 ETF 策略）",
        "",
    ]

    if switched_focus:
        lines.append("> **🔔 实盘精选今日换仓明细**")
        for f in switched_focus:
            fid = str(f.get("id", ""))
            short = FOCUS_SHORT_TITLES.get(fid, str(f.get("title", fid)))
            prev_txt = _fmt_weights_compact(list(f.get("previous_weights") or []))
            curr_txt = _fmt_weights_compact(list(f.get("current_weights") or []))
            lines.append(f"> - **{short}**：{prev_txt} → **{curr_txt}**")
        lines.append("")

    lines.append("| 策略 | 今日 | 近1年 | 当前持仓 | 状态 |")
    lines.append("| :--- | :---: | :---: | :--- | :---: |")
    for f in focus_list:
        fid = str(f.get("id", ""))
        short = FOCUS_SHORT_TITLES.get(fid, str(f.get("title", fid))[:12])
        d1_str = _fmt_pct(f.get("latest_daily_return"))
        y1_str = _fmt_pct((f.get("period_returns") or {}).get("y1"))
        hold_str = _fmt_weights_compact(list(f.get("current_weights") or []))
        if f.get("changed_today"):
            st_str = "🔔今日换仓"
        else:
            last_sw = str(f.get("last_switch_date") or "")
            mmdd = last_sw[5:] if len(last_sw) >= 10 else last_sw
            st_str = f"持有({mmdd})"
        lines.append(f"| {short} | {d1_str} | {y1_str} | {hold_str} | {st_str} |")

    lines.extend([
        "",
        "---",
        f"[打开 Cloudflare 看板（推荐）]({DASHBOARD_CF_URL}) ｜ [GitHub Pages 备用]({DASHBOARD_GH_URL})",
        "",
        "> 仅作策略信号参考，未启用自动实盘交易。",
    ])

    return {
        "schema_version": 1,
        "signal_id": signal_id,
        "latest_trade_date": latest_date,
        "has_trade_action": has_trade_action,
        "switched_names": changed_names,
        "summary_title": summary_title,
        "summary_markdown": "\n".join(lines),
        "chart_url": chart_url,
    }


def dispatch_etf_notifications(
    signal: dict[str, Any],
    *,
    state_path: Path = NOTIFY_STATE_PATH,
    env: dict[str, str] | None = None,
    mode: str = "daily",
    force: bool = False,
    dry_run: bool = False,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    return dispatch_notifications(
        signal,
        state_path=state_path,
        env=env,
        mode=mode,
        force=force,
        dry_run=dry_run,
        client=client,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Send daily GV100 & Focus ETF notifications.")
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT_PATH, help="Path to gv100-snapshot.json")
    parser.add_argument("--state", type=Path, default=NOTIFY_STATE_PATH, help="Path to gv100_notify_state.json")
    parser.add_argument("--chart-version", type=str, default=None, help="Cache-busting query param for chart URL")
    parser.add_argument("--dry-run", action="store_true", help="Print rendered message without sending")
    parser.add_argument("--force", action="store_true", help="Ignore deduplication and mode filter")
    parser.add_argument(
        "--mode",
        choices=("daily", "action_only", "action_and_weekly"),
        default=None,
        help="Notification frequency (defaults to env ETF_NOTIFY_MODE, M3_NOTIFY_MODE, or 'daily')",
    )
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any configured channel fails")
    args = parser.parse_args()

    if not args.snapshot.is_file():
        raise SystemExit(f"[notify_etf] Snapshot file not found: {args.snapshot}")

    mode = args.mode or _env("ETF_NOTIFY_MODE") or _env("M3_NOTIFY_MODE") or "daily"
    if mode not in ("daily", "action_only", "action_and_weekly"):
        mode = "daily"

    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    signal = build_etf_signal(snapshot, chart_version=args.chart_version)
    res = dispatch_etf_notifications(
        signal,
        state_path=args.state,
        mode=mode,
        force=args.force,
        dry_run=args.dry_run,
    )
    if args.strict and res["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
