"""Standalone daily notifier for GV100 (成长×价值), 7 Focus ETF strategies & M3/S14 digest.

Reuses channel senders and atomic deduplication state helpers from
`notify_m3_signal.py` so zero extra secrets are required (works seamlessly with
the existing `SERVERCHAN_SENDKEY` and all other configured channels).

Anti-spam guarantees (added 2026-12-23):
1. All CN focus strategies must share `latest_trade_date` before notifying.
2. Quiet-hours suppression (23:00–07:30 CST) prevents delayed midnight cron runs
   from waking the user; the 08:37/08:40 morning run delivers cleanly before open.
3. Same-day smart deduplication: once a trade date has been pushed, a second push
   is ONLY allowed if a genuinely NEW strategy switch appears (e.g., US+CN overnight).
4. Optional compact M3/S14 status summary is appended so normal days need only
   **1 unified push per trading day** (dedicated M3 push fires only on real trades).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from notify_m3_signal import (
    BEIJING_TZ,
    _env,
    _send_channel,
    detect_channels,
    load_notify_state,
    save_notify_state_atomic,
    should_send_for_mode,
)

APP_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
M3_SIGNAL_PATH = APP_ROOT / "public" / "data" / "m3-signal.json"
NOTIFY_STATE_PATH = APP_ROOT / "data" / "gv100_notify_state.json"
# Primary: VPN-free GitHub Pages; secondary backup: Cloudflare Workers
DASHBOARD_GH_URL = "https://wangqiuquan.github.io/gv100-public/"
DASHBOARD_M3_GH_URL = "https://wangqiuquan.github.io/gv100-public/#m3"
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
        name = str(w.get("name") or w.get("code") or "").replace("ETF", "").replace("国泰", "")
        code = str(w.get("code") or "")
        pct_val = round(float(w.get("weight") or 0.0) * 100.0, 1)
        pct_str = f"{int(pct_val)}" if pct_val.is_integer() else f"{pct_val:.1f}"
        if len(weights) == 1:
            if code and code in name:
                parts.append(f"`{code}`")
            else:
                parts.append(f"{name} `{code}`" if code else name)
        else:
            parts.append(f"{name}{pct_str}%")
    return " · ".join(parts)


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


def _format_r3_prev_holding(
    eb: dict[str, Any],
    curr_side: str,
    *,
    hist_key: str = "R3_REGRESS_MOM",
    curr_code_override: str | None = None,
) -> tuple[str, str]:
    raw_hist = eb.get("switch_history")
    sw_list = (
        raw_hist.get(hist_key, [])
        if isinstance(raw_hist, dict)
        else (raw_hist if isinstance(raw_hist, list) else [])
    )
    curr_code = curr_code_override if curr_code_override is not None else str(eb.get("live_signal", {}).get("current_code") or "")
    dict_items = [x for x in sw_list if isinstance(x, dict)]
    if dict_items:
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


def _parse_switched_ids_from_signal_id(sig_id: str) -> set[str]:
    """Fallback parser for legacy gv100_notify_state.json records lacking last_switched_ids."""
    out: set[str] = set()
    if not sig_id:
        return out
    parts = sig_id.split("|")
    for p in parts:
        if p.startswith("R3:") and p.endswith(":1"):
            out.add("R3")
        elif p.startswith("A3:") and p.endswith(":1"):
            out.add("A3")
        elif p.startswith("F5:") and p.endswith(":1"):
            out.add("F5")
        elif p.startswith("F3:") and p.endswith(":1"):
            out.add("F3")
        elif p.startswith("M:"):
            if p.startswith("M:1"):
                out.add("月50/50")
            if "Q:1" in p:
                out.add("季50/50")
        elif p.startswith("F:"):
            for entry in p[2:].split(";"):
                bits = entry.split(":")
                if len(bits) >= 2 and bits[1] == "1":
                    out.add(bits[0])
    return out


def _is_quiet_hours_bj(now_bj: datetime) -> bool:
    """Suppress non-urgent notifications during 23:00–07:29 CST."""
    hm = (now_bj.hour, now_bj.minute)
    return now_bj.hour >= 23 or hm < (7, 30)


def _format_diff_line(d: dict[str, Any]) -> str:
    if d.get("code") == "CASH" or d.get("name") == "现金":
        kind_map = {
            "卖出": "动用现金",
            "减仓": "动用现金",
            "买入": "留存现金",
            "加仓": "增持现金",
            "保留": "保留现金",
        }
        lbl = kind_map.get(d["kind"], d["kind"])
        if d["kind"] == "保留":
            return f"> - **{lbl}**（维持 `{_fmt_w_pct(d['curr_weight'])}`）"
        return f"> - **{lbl}**（`{_fmt_w_pct(d['prev_weight'])} → {_fmt_w_pct(d['curr_weight'])}`）"
    if d["kind"] == "保留":
        return f"> - **保留**：{d['name']} `{d['code']}`（维持 `{_fmt_w_pct(d['curr_weight'])}`）"
    return (
        f"> - **{d['kind']}**：{d['name']} `{d['code']}`"
        f"（`{_fmt_w_pct(d['prev_weight'])} → {_fmt_w_pct(d['curr_weight'])}`）"
    )


def _format_m3_digest_lines(m3_signal: dict[str, Any], *, expected_date: str | None = None) -> list[str]:
    m3_dt = str(m3_signal.get("latest_trade_date") or "")
    br = m3_signal.get("breadth") or {}
    pct_b = float(br.get("pct_above_ma20_100") or 0.0)
    ew_ret = float(br.get("ew_ret_1d_pct") or 0.0)
    act_lbl = str(m3_signal.get("action_label") or "空窗期")
    stale_warn = (
        f" ｜ ⚠️ M3数据滞后（主线 `{expected_date}`）"
        if (expected_date and m3_dt and m3_dt != expected_date)
        else ""
    )
    lines = [
        "",
        "### 三、主板冰点狙击 M3 / S14 速览",
        "",
        f"> 数据日 `{m3_dt}`{stale_warn} ｜ MA20 宽度 **{pct_b:.1f}%**（冰点 `12%` / 收割 `60%`）｜ 等权 `{ew_ret:+.2f}%`",
        f"> 状态：**{act_lbl}**" + ("（🔔 有买卖信号，见独立急报）" if m3_signal.get("has_trade_action") else " · 继续持有防守底仓"),
        "",
    ]
    t10 = m3_signal.get("small_capital_10k")
    t5 = m3_signal.get("small_capital_5k")
    if isinstance(t10, dict):
        etfs = t10.get("idle_etf_lots") or []
        ref = " · ".join(f"`{e['code']}` {e['name'].replace('ETF', '')}{e['lots']}手" for e in etfs if e.get("lots", 0) > 0)
        lines.append(f"- **1万·2槽推荐**（净值 `{float(t10.get('latest_nav') or 0):.4f}`）：{ref or '见看板'}")
    if isinstance(t5, dict):
        etfs = t5.get("idle_etf_lots") or []
        ref = " · ".join(f"`{e['code']}` {e['name'].replace('ETF', '')}{e['lots']}手" for e in etfs if e.get("lots", 0) > 0)
        lines.append(f"- **5千·1槽推荐**（净值 `{float(t5.get('latest_nav') or 0):.4f}`）：{ref or '见看板'}")
    lines.append(f"- 个股 K 线与手数：[主板狙击看板（免VPN直连）]({DASHBOARD_M3_GH_URL})")
    return lines


def build_etf_signal(
    snapshot: dict[str, Any],
    *,
    chart_version: str | None = None,
    m3_signal: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build compact notification payload & unified action-first mobile Markdown."""
    meta = snapshot["meta"]
    latest_date = str(meta["latest_trade_date"])
    eb = snapshot["gv100"]["etf_basis"]
    live = eb["live_signal"]
    rebal = eb["rebalance_assistant"]
    sret = eb["strategy_returns"]
    focus_list: list[dict[str, Any]] = list(snapshot.get("focus_strategies") or [])

    # Verify gv100 etf_basis and all pure-CN focus strategies share latest_trade_date (mixed-date guard)
    cn_dates = {
        str(f.get("latest_date") or "")
        for f in focus_list
        if str(f.get("market_type") or "CN") == "CN"
    }
    eb_date = str(eb.get("latest_date") or "")
    all_cn_dates_aligned = (
        (eb_date == latest_date)
        and (all(d == latest_date for d in cn_dates) if cn_dates else True)
    )

    r3_side = str(live.get("current_side") or "")
    r3_code = str(live.get("current_code") or "")
    r3_label = str(live.get("current_label") or r3_code)
    r3_short = r3_label.replace(" ETF", "")
    r3_changed = bool(live.get("signal_changed_today"))
    r3_last_sw = str(live.get("last_switch_date") or "")
    r3_next_chk = str(live.get("next_check_date") or "")

    a3_live = eb.get("a3_live_signal")
    a3_ret = sret.get("A3_FAST_EXIT")
    has_a3 = isinstance(a3_live, dict) and isinstance(a3_ret, dict)
    a3_side = str(a3_live.get("current_side") or "") if has_a3 else ""
    a3_code = str(a3_live.get("current_code") or "") if has_a3 else ""
    a3_label = str(a3_live.get("current_label") or a3_code) if has_a3 else ""
    a3_short = a3_label.replace(" ETF", "") if has_a3 else ""
    a3_changed = bool(a3_live.get("signal_changed_today")) if has_a3 else False
    a3_last_sw = str(a3_live.get("last_switch_date") or "") if has_a3 else ""

    f5_live = eb.get("f5_live_signal")
    f5_ret = sret.get("F5_DYN_DEFENSE")
    has_f5 = isinstance(f5_live, dict) and isinstance(f5_ret, dict)
    f5_changed = bool(f5_live.get("signal_changed_today")) if has_f5 else False

    f3_live = eb.get("f3_live_signal")
    f3_ret = sret.get("F3_CN_BG")
    has_f3 = isinstance(f3_live, dict) and isinstance(f3_ret, dict)
    f3_changed = bool(f3_live.get("signal_changed_today")) if has_f3 else False

    total_etf = 3 + (1 if has_a3 else 0) + (1 if has_f5 else 0) + (1 if has_f3 else 0) + len(focus_list)

    m50 = rebal["monthly_5050"]
    q50 = rebal["quarterly_5050"]
    m_rebal_due = str(m50.get("next_rebal_date") or "") == latest_date
    q_rebal_due = str(q50.get("next_rebal_date") or "") == latest_date
    rebal_due = m_rebal_due or q_rebal_due

    switched_focus = [f for f in focus_list if f.get("changed_today")]
    has_trade_action = r3_changed or a3_changed or f5_changed or f3_changed or bool(switched_focus) or rebal_due

    focus_sig = ";".join(
        f"{f.get('id')}:{int(bool(f.get('changed_today')))}:{_weights_signature(list(f.get('current_weights') or []))}"
        for f in focus_list
    )
    a3_sig_part = f"|A3:{a3_side}:{int(a3_changed)}" if has_a3 else ""
    f5_sig_part = f"|F5:{_weights_signature(list(f5_live.get('current_weights') or []))}:{int(f5_changed)}" if has_f5 else ""
    f3_sig_part = f"|F3:{_weights_signature(list(f3_live.get('current_weights') or []))}:{int(f3_changed)}" if has_f3 else ""
    signal_id = f"{latest_date}|R3:{r3_side}:{int(r3_changed)}{a3_sig_part}{f5_sig_part}{f3_sig_part}|M:{int(m_rebal_due)}Q:{int(q_rebal_due)}|F:{focus_sig}"

    changed_names: list[str] = []
    switched_sigs: list[str] = []
    if r3_changed:
        changed_names.append("R3")
        switched_sigs.append(f"R3:{r3_code}")
    if a3_changed:
        changed_names.append("A3")
        switched_sigs.append(f"A3:{a3_code}")
    if f5_changed:
        changed_names.append("F5")
        switched_sigs.append(f"F5:{_weights_signature(list(f5_live.get('current_weights') or []))}")
    if f3_changed:
        changed_names.append("F3")
        switched_sigs.append(f"F3:{_weights_signature(list(f3_live.get('current_weights') or []))}")
    if m_rebal_due:
        changed_names.append("月50/50")
        switched_sigs.append(f"月50/50:{round(float(m50['drifted_growth_weight'])*1000)}")
    if q_rebal_due:
        changed_names.append("季50/50")
        switched_sigs.append(f"季50/50:{round(float(q50['drifted_growth_weight'])*1000)}")
    for f in switched_focus:
        fid_s = str(f.get("id", ""))
        changed_names.append(fid_s)
        switched_sigs.append(f"{fid_s}:{_weights_signature(list(f.get('current_weights') or []))}")

    if len(changed_names) == 1 and len(switched_focus) == 1:
        summary_title = _format_single_switch_title(switched_focus[0], latest_date)
    elif len(changed_names) == 1 and r3_changed:
        prev_code, prev_name = _format_r3_prev_holding(eb, r3_side)
        summary_title = f"【ETF调仓】R3：卖{prev_name}{prev_code}→买{r3_short}{r3_code}（{latest_date}）"
    elif len(changed_names) == 1 and a3_changed:
        prev_code, prev_name = _format_r3_prev_holding(
            eb, a3_side, hist_key="A3_FAST_EXIT", curr_code_override=a3_code
        )
        summary_title = f"【ETF调仓】A3：卖{prev_name}{prev_code}→买{a3_short}{a3_code}（{latest_date}）"
    elif len(changed_names) == 1 and f5_changed and has_f5:
        summary_title = f"【ETF调仓】F5 金纳债防守：{f5_live.get('state_summary') or '目标调整'}（{latest_date}）"
    elif len(changed_names) == 1 and f3_changed and has_f3:
        summary_title = f"【ETF调仓】F3 纯国内债金：{f3_live.get('state_summary') or '目标调整'}（{latest_date}）"
    elif changed_names:
        summary_title = f"【ETF调仓】{latest_date} {len(changed_names)}套调仓 · {'/'.join(changed_names[:3])}"
    else:
        summary_title = f"【每日总览】{latest_date} 全部持有无换仓 · 成长×价值/精选/M3"

    if changed_names:
        summary_short = f"触发{len(changed_names)}项调仓：{'/'.join(changed_names[:3])} · 点开看类纸简报"
    else:
        m3_br = (m3_signal or {}).get("breadth") or {}
        if m3_br:
            summary_short = f"全员持有 · R3持{r3_short} · M3宽度{float(m3_br.get('pct_above_ma20_100') or 0.0):.1f}%"
        else:
            summary_short = f"全员持有无换仓 · R3持有{r3_short}({r3_code})"
    summary_short = summary_short[:60]

    ver = chart_version or latest_date
    chart_url = f"{CHART_BASE_URL}?v={ver}"

    lines: list[str] = []

    if has_trade_action:
        lines.append("### 🔔 今日调仓操作指令（请优先查看）")
        lines.append("")

        if r3_changed:
            prev_code, prev_name = _format_r3_prev_holding(eb, r3_side)
            lines.append("**R3 成长100 × 价值100 回归轮动**（纯 A股）")
            lines.append(f"> - **卖出**：{prev_name} `{prev_code}`（`100% → 0%`）")
            lines.append(f"> - **买入**：{r3_short} `{r3_code}`（`0% → 100%`）")
            lines.append(f"> - **什么时候调**：{_timing_hint('CN', latest_date)}")
            lines.append("> - **怎么调**：先卖旧仓释放资金，再整手（100股=1手）贴近盘口限价买入。")
            lines.append("")

        if a3_changed and has_a3:
            prev_code, prev_name = _format_r3_prev_holding(
                eb, a3_side, hist_key="A3_FAST_EXIT", curr_code_override=a3_code
            )
            lines.append("**A3 成长快退（成长100 × 价值100 正式策略）**（纯 A股）")
            lines.append(f"> - **卖出**：{prev_name} `{prev_code}`（`100% → 0%`）")
            lines.append(f"> - **买入**：{a3_short} `{a3_code}`（`0% → 100%`）")
            lines.append(f"> - **什么时候调**：{_timing_hint('CN', latest_date)}")
            lines.append("> - **怎么调**：先卖旧仓释放资金，再整手（100股=1手）贴近盘口限价买入。")
            lines.append("")

        for def_title, def_live, def_chg in (
            ("F5 双刹车·金纳债（综合防守升级版）", f5_live, f5_changed and has_f5),
            ("F3 双刹车·纯国内债金（70债30金·零纳指）", f3_live, f3_changed and has_f3),
        ):
            if not def_chg or not isinstance(def_live, dict):
                continue
            diffs = _diff_weights(
                list(def_live.get("previous_weights") or []),
                list(def_live.get("current_weights") or []),
            )
            lines.append(f"**{def_title}**（纯 A股场内ETF）")
            for d in diffs:
                lines.append(_format_diff_line(d))
            if def_live.get("small_cap_bond_note"):
                lines.append(f"> - **小资金提示**：{def_live['small_cap_bond_note']}")
            lines.append(f"> - **什么时候调**：{_timing_hint('CN', latest_date)}")
            lines.append("> - **怎么调**：先卖旧仓/超配释放资金，再整手（100股=1手）贴近盘口限价买入。")
            lines.append("")

        for label, rb, due in (
            ("50/50 月度再平衡", m50, m_rebal_due),
            ("50/50 季度再平衡", q50, q_rebal_due),
        ):
            if not due:
                continue
            gw = float(rb["drifted_growth_weight"])
            vw = float(rb["drifted_value_weight"])
            lines.append(f"**{label}**（纯 A股）")
            if gw > vw:
                lines.append(f"> - **减仓**：成长100 `159259`（`{_fmt_w_pct(gw)} → 50%`）")
                lines.append(f"> - **加仓**：价值100 `159263`（`{_fmt_w_pct(vw)} → 50%`）")
            else:
                lines.append(f"> - **减仓**：价值100 `159263`（`{_fmt_w_pct(vw)} → 50%`）")
                lines.append(f"> - **加仓**：成长100 `159259`（`{_fmt_w_pct(gw)} → 50%`）")
            lines.append(f"> - **什么时候调**：{_timing_hint('CN', latest_date)}")
            lines.append("> - **怎么调**：先卖出超配一侧释放资金，再整手限价买回低配一侧至 `50% / 50%`。")
            lines.append("")

        for f in switched_focus:
            fid = str(f.get("id", ""))
            title = str(f.get("title", fid))
            mtype = str(f.get("market_type") or "CN")
            mtype_zh = "跨境 `US+CN`" if mtype == "US+CN" else "纯 A股"
            diffs = _diff_weights(
                list(f.get("previous_weights") or []),
                list(f.get("current_weights") or []),
            )
            lines.append(f"**{fid} · {title}**（{mtype_zh}）")
            for d in diffs:
                lines.append(_format_diff_line(d))
            if any(
                str(d.get("code") or "") in ("511010", "USHJ511010")
                and float(d.get("curr_weight") or 0.0) > float(d.get("prev_weight") or 0.0) + 0.005
                for d in diffs
            ):
                lines.append(
                    "> - **小资金提示**：<3万买不起 511010(≈1.4万/手)时，有免五可用 511220 城投债(≈1千/手)替代，无免五优先 1,000元起逆回购。"
                )
            lines.append(f"> - **什么时候调**：{_timing_hint(mtype, latest_date)}")
            lines.append("> - **怎么调**：先卖旧仓/超配释放资金，再整手（A股100股=1手）贴近盘口限价买入。")
            lines.append("")

    status_note = (
        f"**触发调仓**：{' / '.join(changed_names)}（其余继续持有）"
        if changed_names
        else f"全部 {total_etf} 套 ETF **无换仓 · 继续持有**"
    )

    lines.extend([
        f"![ETF每日战报]({chart_url})",
        "",
        f"> `{latest_date}` ｜ {status_note}",
        f"> 下次评估：R3 `{r3_next_chk}` ｜ 50/50 `{m50.get('next_rebal_date')}`（月） / `{q50.get('next_rebal_date')}`（季）",
        "",
        "### 一、成长100 × 价值100",
        "",
        (
            f"- **R3 回归轮动** · {r3_short} `{r3_code}` ｜ 今日 `{_fmt_pct(sret['R3_REGRESS_MOM'].get('d1'))}`"
            f" · 1月 `{_fmt_pct(sret['R3_REGRESS_MOM'].get('m1'))}` · 成立 `{_fmt_pct(sret['R3_REGRESS_MOM'].get('all'))}`"
        ),
        *(
            [
                (
                    f"- **A3 成长快退** · {a3_short} `{a3_code}` ｜ 今日 `{_fmt_pct(a3_ret.get('d1'))}`"
                    f" · 1月 `{_fmt_pct(a3_ret.get('m1'))}` · 成立 `{_fmt_pct(a3_ret.get('all'))}`"
                    + (f"（上次切换 `{a3_last_sw}`）" if a3_last_sw else "")
                )
            ]
            if has_a3 and isinstance(a3_ret, dict)
            else []
        ),
        *(
            [
                (
                    f"- **F5 双刹车·金纳债** · {_fmt_weights_compact(list(f5_live.get('current_weights') or []))}"
                    f" ｜ 今日 `{_fmt_pct(f5_ret.get('d1'))}` · 1月 `{_fmt_pct(f5_ret.get('m1'))}` · 成立 `{_fmt_pct(f5_ret.get('all'))}`"
                )
            ]
            if has_f5 and isinstance(f5_ret, dict) and isinstance(f5_live, dict)
            else []
        ),
        *(
            [
                (
                    f"- **F3 双刹车·纯国内债金** · {_fmt_weights_compact(list(f3_live.get('current_weights') or []))}"
                    f" ｜ 今日 `{_fmt_pct(f3_ret.get('d1'))}` · 1月 `{_fmt_pct(f3_ret.get('m1'))}` · 成立 `{_fmt_pct(f3_ret.get('all'))}`"
                )
            ]
            if has_f3 and isinstance(f3_ret, dict) and isinstance(f3_live, dict)
            else []
        ),
        (
            f"- **50/50 月度** · 成长{m50['drifted_growth_weight']*100:.0f}%/价值{m50['drifted_value_weight']*100:.0f}%"
            f" ｜ 今日 `{_fmt_pct(sret['B_5050_M'].get('d1'))}` · 1月 `{_fmt_pct(sret['B_5050_M'].get('m1'))}` · 成立 `{_fmt_pct(sret['B_5050_M'].get('all'))}`"
        ),
        (
            f"- **50/50 季度** · 成长{q50['drifted_growth_weight']*100:.0f}%/价值{q50['drifted_value_weight']*100:.0f}%"
            f" ｜ 今日 `{_fmt_pct(sret['B_5050_Q'].get('d1'))}` · 1月 `{_fmt_pct(sret['B_5050_Q'].get('m1'))}` · 成立 `{_fmt_pct(sret['B_5050_Q'].get('all'))}`"
        ),
        "",
        (
            f"> 动量分：成长 **{live['growth_25d']['score']:.3f}** vs 价值 **{live['value_25d']['score']:.3f}**"
            f"（差值 `{live['score_gap']:+.3f}` ｜ 上次切换 `{r3_last_sw}`）"
        ),
        "",
        "### 二、实盘精选（7 套 ETF 策略）",
        "",
        "| 策略 | 今日 | 当前持仓 |",
        "| :--- | :---: | :--- |",
    ])

    for f in focus_list:
        fid = str(f.get("id", ""))
        short = FOCUS_SHORT_TITLES.get(fid, str(f.get("title", fid))[:12])
        if f.get("changed_today"):
            short = f"🔔 {short}"
        d1_str = f"`{_fmt_pct(f.get('latest_daily_return'))}`"
        hold_str = _fmt_weights_compact(list(f.get("current_weights") or []))
        lines.append(f"| {short} | {d1_str} | {hold_str} |")

    qdii_mon = snapshot.get("qdii_monitor")
    if isinstance(qdii_mon, dict) and qdii_mon.get("items"):
        q_items = list(qdii_mon["items"])
        held_codes = {
            str(w.get("code") or "")
            for f in focus_list
            for w in (f.get("current_weights") or [])
        }
        warn_held = [
            it for it in q_items
            if str(it.get("code") or "") in held_codes and float(it.get("premium_pct") or 0.0) >= 0.03
        ]
        parts: list[str] = []
        for it in q_items:
            code = str(it.get("code") or "")
            label = str(it.get("name") or code).replace("ETF", "").replace("国泰", "").replace("广发", "")
            prem = float(it.get("premium_pct") or 0.0) * 100.0
            tag = f"{label} {code} {prem:+.2f}%"
            if it.get("nav_date") and code == "513100":
                tag += f"（净值日 {it['nav_date']}）"
            parts.append(tag)
        quotas = qdii_mon.get("quota_summary") or []
        if quotas and isinstance(quotas[0], dict):
            q0 = quotas[0]
            if q0.get("buy") is not None and q0.get("total") is not None:
                unlim = q0.get("unlimited") if q0.get("unlimited") is not None else 0
                parts.append(f"纳指100 QDII可购 {q0['buy']}/{q0['total']}（无限额 {unlim} 只）")
        prefix = "⚠️ 高溢价提示 · QDII 溢价与额度：" if warn_held else "QDII 溢价与额度："
        lines.extend(["", f"> {prefix}" + " ｜ ".join(parts)])

    if isinstance(m3_signal, dict) and m3_signal.get("latest_trade_date"):
        lines.extend(_format_m3_digest_lines(m3_signal, expected_date=latest_date))

    lines.extend([
        "",
        "---",
        f"[打开网页看板（免VPN直连）]({DASHBOARD_GH_URL}) ｜ [Cloudflare 备用]({DASHBOARD_CF_URL})",
        "",
        "> 仅作策略信号参考，未启用自动实盘交易。",
    ])

    return {
        "schema_version": 3,
        "signal_id": signal_id,
        "latest_trade_date": latest_date,
        "all_cn_dates_aligned": all_cn_dates_aligned,
        "has_trade_action": has_trade_action,
        "switched_names": changed_names,
        "switched_ids": sorted(changed_names),
        "switched_sigs": sorted(switched_sigs),
        "summary_title": summary_title,
        "summary_short": summary_short,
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
    now_bj: datetime | None = None,
) -> dict[str, Any]:
    channels = detect_channels(env)
    sig_id = str(signal.get("signal_id", ""))
    trade_date = str(signal.get("latest_trade_date", ""))
    curr_sw = set(signal.get("switched_ids") or signal.get("switched_names") or [])
    curr_sw_sigs = set(signal.get("switched_sigs") or [])
    ref_now = now_bj if now_bj is not None else datetime.now(BEIJING_TZ)
    result: dict[str, Any] = {
        "signal_id": sig_id,
        "mode": mode,
        "channels_detected": channels,
        "sent": [],
        "skipped": [],
        "failed": [],
        "skip_reason": None,
    }

    if not channels:
        print("[notify_etf] No notification channels configured; skipping.", flush=True)
        return result

    if not force and _is_quiet_hours_bj(ref_now):
        print(
            f"[notify_etf] SKIP quiet hours ({ref_now.strftime('%H:%M')} CST); will deliver in morning window.",
            flush=True,
        )
        result["skipped"] = list(channels)
        result["skip_reason"] = "quiet_hours"
        return result

    if not force and not signal.get("all_cn_dates_aligned", True):
        print(
            f"[notify_etf] SKIP mixed CN strategy dates on {trade_date}; waiting for complete snapshot.",
            flush=True,
        )
        result["skipped"] = list(channels)
        result["skip_reason"] = "mixed_dates"
        return result

    if not should_send_for_mode(signal, mode=mode, force=force):
        print(
            f"[notify_etf] Mode={mode} skipped signal {sig_id} (has_trade_action={signal.get('has_trade_action')}).",
            flush=True,
        )
        result["skipped"] = list(channels)
        result["skip_reason"] = "mode_filter"
        return result

    if dry_run:
        print(f"[notify_etf] DRY-RUN | mode={mode} | channels={channels} | signal_id={sig_id}", flush=True)
        print(f"TITLE: {signal['summary_title']}\n{signal['summary_markdown']}", flush=True)
        return result

    state = load_notify_state(state_path)
    ch_state = state.setdefault("channels", {})
    owns_client = client is None
    http = client if client is not None else httpx.Client(timeout=15.0)
    changed = False
    now_iso = ref_now.isoformat(timespec="seconds")
    try:
        for ch in channels:
            prev = ch_state.get(ch) or {}
            prev_date = str(prev.get("last_trade_date") or "")
            prev_id = str(prev.get("last_signal_id") or "")
            if not force:
                if prev_date and prev_date > trade_date:
                    print(f"[notify_etf] SKIP {ch}: stale trade_date {trade_date} < {prev_date}", flush=True)
                    result["skipped"].append(ch)
                    continue
                if prev_date == trade_date:
                    if prev_id == sig_id:
                        print(f"[notify_etf] SKIP {ch}: already notified {sig_id}", flush=True)
                        result["skipped"].append(ch)
                        continue
                    prev_sw = (
                        set(prev["last_switched_ids"])
                        if isinstance(prev.get("last_switched_ids"), list)
                        else _parse_switched_ids_from_signal_id(prev_id)
                    )
                    new_switches = curr_sw - prev_sw
                    new_weight_updates = (
                        curr_sw_sigs - set(prev["last_switched_sigs"])
                        if (curr_sw_sigs and isinstance(prev.get("last_switched_sigs"), list))
                        else set()
                    )
                    if not new_switches and not new_weight_updates:
                        print(
                            f"[notify_etf] SKIP {ch}: same trade_date {trade_date} with no new switches",
                            flush=True,
                        )
                        result["skipped"].append(ch)
                        continue
            try:
                ok, detail = _send_channel(http, ch, signal, env=env)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                ok, detail = False, f"{type(exc).__name__}"
            if ok:
                print(f"[notify_etf] SENT {ch}: {detail}", flush=True)
                result["sent"].append(ch)
                ch_state[ch] = {
                    "last_signal_id": sig_id,
                    "last_trade_date": trade_date,
                    "last_switched_ids": sorted(curr_sw),
                    "last_switched_sigs": sorted(curr_sw_sigs),
                    "last_sent_at": now_iso,
                    "last_status": detail,
                }
                changed = True
            else:
                print(f"[notify_etf] FAIL {ch}: {detail}", flush=True)
                result["failed"].append({"channel": ch, "detail": detail})
    finally:
        if owns_client:
            http.close()

    if changed:
        save_notify_state_atomic(state, state_path)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Send daily unified GV100, Focus ETF & M3 digest notifications.")
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT_PATH, help="Path to gv100-snapshot.json")
    parser.add_argument("--m3-signal", type=Path, default=M3_SIGNAL_PATH, help="Optional path to m3-signal.json")
    parser.add_argument("--state", type=Path, default=NOTIFY_STATE_PATH, help="Path to gv100_notify_state.json")
    parser.add_argument("--chart-version", type=str, default=None, help="Cache-busting query param for chart URL")
    parser.add_argument("--dry-run", action="store_true", help="Print rendered message without sending")
    parser.add_argument("--force", action="store_true", help="Ignore deduplication, quiet hours, and mode filter")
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
    m3_signal: dict[str, Any] | None = None
    if args.m3_signal and args.m3_signal.is_file():
        try:
            m3_signal = json.loads(args.m3_signal.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            m3_signal = None

    signal = build_etf_signal(snapshot, chart_version=args.chart_version, m3_signal=m3_signal)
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
