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
# Primary: VPN-free GitHub Pages; secondary backup: Cloudflare Workers
DASHBOARD_GH_URL = "https://wangqiuquan.github.io/gv100-public/"
DASHBOARD_CF_URL = "https://gv100-public.wangqiuquan.workers.dev/"
CHART_BASE_URL = "https://wangqiuquan.github.io/gv100-public/data/charts/etf-daily-card.png"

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


def _fmt_w_pct(weight: float) -> str:
    pct_val = round(float(weight) * 100.0, 1)
    return f"{int(pct_val)}%" if pct_val.is_integer() else f"{pct_val:.1f}%"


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


def _diff_weights(
    prev_weights: list[dict[str, Any]],
    curr_weights: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return structured sell/reduce/buy/increase/keep diffs between two target baskets."""
    prev_map: dict[str, tuple[str, float]] = {}
    for w in prev_weights:
        code = str(w.get("code") or w.get("symbol") or "")
        name = str(w.get("name") or code).replace("ETF", "")
        prev_map[code] = (name, float(w.get("weight") or 0.0))

    curr_map: dict[str, tuple[str, float]] = {}
    for w in curr_weights:
        code = str(w.get("code") or w.get("symbol") or "")
        name = str(w.get("name") or code).replace("ETF", "")
        curr_map[code] = (name, float(w.get("weight") or 0.0))

    actions: list[dict[str, Any]] = []
    all_codes = sorted(set(prev_map) | set(curr_map))
    for code in all_codes:
        p_name, p_w = prev_map.get(code, ("", 0.0))
        c_name, c_w = curr_map.get(code, ("", 0.0))
        name = c_name or p_name or code
        diff = c_w - p_w
        if p_w > 1e-4 and c_w <= 1e-4:
            kind = "卖出"
        elif c_w > 1e-4 and p_w <= 1e-4:
            kind = "买入"
        elif diff < -1e-3:
            kind = "减仓"
        elif diff > 1e-3:
            kind = "加仓"
        else:
            kind = "保留"
        actions.append(
            {
                "kind": kind,
                "code": code,
                "name": name,
                "prev_weight": p_w,
                "curr_weight": c_w,
            }
        )

    order = {"卖出": 0, "减仓": 1, "买入": 2, "加仓": 3, "保留": 4}
    actions.sort(key=lambda x: (order.get(x["kind"], 9), x["code"]))
    return actions


def _timing_hint(market_type: str, latest_date: str) -> str:
    if market_type == "US+CN":
        return (
            f"信号基于 `{latest_date}` 跨境收盘确认；"
            "A股 ETF 请在下一/当日 A股开盘后 **09:30–10:00** 执行，"
            "美股 ETF（如 `TLT`/`QQQ`/`SPY`/`GLD`）请在当晚美股开盘后执行。"
        )
    return (
        f"信号基于 `{latest_date}` A股收盘确认；"
        "请在**下一 A股交易日开盘后 09:30–10:00** 执行（避开集合竞价剧烈波动）。"
    )


def _format_single_switch_title(
    focus_item: dict[str, Any],
    latest_date: str,
) -> str:
    fid = str(focus_item.get("id", ""))
    diffs = _diff_weights(
        list(focus_item.get("previous_weights") or []),
        list(focus_item.get("current_weights") or []),
    )
    sells = [d for d in diffs if d["kind"] in ("卖出", "减仓")]
    buys = [d for d in diffs if d["kind"] in ("买入", "加仓")]
    if len(sells) == 1 and len(buys) == 1:
        s, b = sells[0], buys[0]
        s_lbl = s["name"] if s["code"] in s["name"] else f"{s['name']}{s['code']}"
        b_lbl = b["name"] if b["code"] in b["name"] else f"{b['name']}{b['code']}"
        return f"【ETF调仓】{fid}：卖{s_lbl}→买{b_lbl}（{latest_date}）"
    return f"【ETF调仓】{fid} 目标仓位调整（{latest_date}）"


def _format_r3_prev_holding(eb: dict[str, Any], curr_side: str) -> tuple[str, str]:
    raw_hist = eb.get("switch_history")
    r3_list = raw_hist.get("R3_REGRESS_MOM", []) if isinstance(raw_hist, dict) else (raw_hist if isinstance(raw_hist, list) else [])
    curr_code = str(eb.get("live_signal", {}).get("current_code") or "")
    dict_items = [x for x in r3_list if isinstance(x, dict)]
    if dict_items:
        # Sort descending by date so newest previous holding comes first
        dict_items.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
        for item in dict_items:
            t_code = str(item.get("target_code") or item.get("from_code") or "")
            t_name = str(item.get("target") or item.get("from_label") or "").replace(" ETF", "")
            if t_code and t_code != curr_code:
                return t_code, t_name or t_code
    if curr_side == "G":
        return str(eb.get("value_code") or "159263"), str(eb.get("value_label") or "价值100").replace(" ETF", "")
    if curr_side == "V":
        return str(eb.get("growth_code") or "159259"), str(eb.get("growth_label") or "成长100").replace(" ETF", "")
    return "", "原持仓"


def build_etf_signal(
    snapshot: dict[str, Any],
    *,
    chart_version: str | None = None,
) -> dict[str, Any]:
    """Build compact notification payload & action-first mobile Markdown for ETF strategies."""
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

    if len(changed_names) == 1 and len(switched_focus) == 1:
        summary_title = _format_single_switch_title(switched_focus[0], latest_date)
    elif len(changed_names) == 1 and r3_changed:
        prev_code, prev_name = _format_r3_prev_holding(eb, r3_side)
        summary_title = f"【ETF调仓】R3：卖{prev_name}{prev_code}→买{r3_short}{r3_code}（{latest_date}）"
    elif changed_names:
        summary_title = f"【ETF调仓】{latest_date} {len(changed_names)}套调仓 · {'/'.join(changed_names[:3])}"
    else:
        summary_title = f"【ETF日报】{latest_date} 成长×价值持{r3_short} · 实盘精选全览"

    ver = chart_version or latest_date
    chart_url = f"{CHART_BASE_URL}?v={ver}"

    lines: list[str] = []

    # Action-first execution block placed ABOVE the chart whenever a switch/rebalance triggers!
    if has_trade_action:
        lines.append("### 🔔 今日调仓操作指令（请优先查看）")
        lines.append("")

        if r3_changed:
            prev_code, prev_name = _format_r3_prev_holding(eb, r3_side)
            lines.append("**R3 成长100×价值100 回归轮动**（纯 A股 `CN`）")
            lines.append(f"> - **卖出**：{prev_name} `{prev_code}`（`100% → 0%`）")
            lines.append(f"> - **买入**：{r3_short} `{r3_code}`（`0% → 100%`）")
            lines.append(f"> - **什么时候调**：{_timing_hint('CN', latest_date)}")
            lines.append("> - **怎么调**：先卖旧仓释放资金，再按目标权重整手（100股=1手）挂贴近盘口限价单买入，不追市价。")
            lines.append("")

        for label, rb, due in (
            ("50/50 月度再平衡", m50, m_rebal_due),
            ("50/50 季度再平衡", q50, q_rebal_due),
        ):
            if not due:
                continue
            gw = float(rb["drifted_growth_weight"])
            vw = float(rb["drifted_value_weight"])
            lines.append(f"**{label}**（纯 A股 `CN`）")
            if gw > vw:
                lines.append(f"> - **减仓**：成长100 `159259`（`{_fmt_w_pct(gw)} → 50%`）")
                lines.append(f"> - **加仓**：价值100 `159263`（`{_fmt_w_pct(vw)} → 50%`）")
            else:
                lines.append(f"> - **减仓**：价值100 `159263`（`{_fmt_w_pct(vw)} → 50%`）")
                lines.append(f"> - **加仓**：成长100 `159259`（`{_fmt_w_pct(gw)} → 50%`）")
            lines.append(f"> - **什么时候调**：{_timing_hint('CN', latest_date)}")
            lines.append("> - **怎么调**：先卖出超配一侧释放资金，再整手限价买回低配一侧，使两侧恢复约 `50% / 50%`。")
            lines.append("")

        for f in switched_focus:
            fid = str(f.get("id", ""))
            title = str(f.get("title", fid))
            mtype = str(f.get("market_type") or "CN")
            mtype_zh = "跨境 `US+CN`" if mtype == "US+CN" else "纯 A股 `CN`"
            diffs = _diff_weights(
                list(f.get("previous_weights") or []),
                list(f.get("current_weights") or []),
            )
            lines.append(f"**{fid} · {title}**（{mtype_zh}）")
            for d in diffs:
                if d["kind"] == "保留":
                    lines.append(f"> - **保留**：{d['name']} `{d['code']}`（维持 `{_fmt_w_pct(d['curr_weight'])}`）")
                else:
                    lines.append(
                        f"> - **{d['kind']}**：{d['name']} `{d['code']}`"
                        f"（`{_fmt_w_pct(d['prev_weight'])} → {_fmt_w_pct(d['curr_weight'])}`）"
                    )
            lines.append(f"> - **什么时候调**：{_timing_hint(mtype, latest_date)}")
            lines.append("> - **怎么调**：先卖旧仓/超配释放资金，再按目标权重整手（A股 ETF 100股=1手）挂贴近盘口限价单买入，不追市价。")
            lines.append("")

    status_note = (
        f"🔔 **今日触发调仓**：{'、'.join(changed_names)}（其余策略继续持有）"
        if changed_names
        else "今日全部 10 套 ETF 策略**无换仓，继续持有**"
    )

    lines.extend([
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
        "| 策略 | 今日 | 近1年 | 当前持仓 | 状态 |",
        "| :--- | :---: | :---: | :--- | :---: |",
    ])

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
        f"[打开看板（免VPN直连）]({DASHBOARD_GH_URL}) ｜ [Cloudflare 备用]({DASHBOARD_CF_URL})",
        "",
        "> 仅作策略信号参考，未启用自动实盘交易。",
    ])

    return {
        "schema_version": 2,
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
