"""Unified single-message daily notifier for ALL 5 mainboard strategy families.

Merges P63 (Schmitt breadth-handoff relay), P61 (cashflow relay), P59 (Schmitt hysteresis),
P48 (low-vol dividend), and M3/S14 (panic sniper) into ONE push message per day to preserve
Server酱's 5-push/day free quota. Deduplicates via `data/m3/mainboard_notify_state.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from notify_m3_signal import _env, dispatch_notifications

APP_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DATA_DIR = APP_ROOT / "public" / "data"

P63_SIGNAL_PATH = PUBLIC_DATA_DIR / "p63-signal.json"
P61_SIGNAL_PATH = PUBLIC_DATA_DIR / "p61-signal.json"
P59_SIGNAL_PATH = PUBLIC_DATA_DIR / "p59-signal.json"
P48_SIGNAL_PATH = PUBLIC_DATA_DIR / "p48-signal.json"
M3_SIGNAL_PATH = PUBLIC_DATA_DIR / "m3-signal.json"
NOTIFY_STATE_PATH = APP_ROOT / "data" / "m3" / "mainboard_notify_state.json"

P63_CHART_BASE_URL = "https://wangqiuquan.github.io/gv100-public/data/charts/p63-daily-card.png"
P61_CHART_BASE_URL = "https://wangqiuquan.github.io/gv100-public/data/charts/p61-daily-card.png"
DASHBOARD_BASE = "https://wangqiuquan.github.io/gv100-public"
DASHBOARD_CF_BASE = "https://gv100-public.wangqiuquan.workers.dev"


def _load_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _tier_action_lines(label: str, tier: dict[str, Any] | None) -> list[str]:
    if not isinstance(tier, dict):
        return []
    buys = list(tier.get("queued_buys") or [])
    sells = list(tier.get("queued_sells") or [])
    if not buys and not sells:
        return []
    nav = tier.get("latest_nav")
    nav_str = f"（净值 `{float(nav):.4f}`）" if isinstance(nav, (int, float)) else ""
    lines = [f"- **{label}**{nav_str}"]
    for s in sells[:4]:
        reason = s.get("reason_zh") or s.get("reason") or "卖出"
        lines.append(f"  - 卖 `{s.get('code', '')}` {s.get('name', '')}（{reason}）")
    if len(sells) > 4:
        lines.append(f"  - …其余 {len(sells) - 4} 笔卖出（共 {len(sells)} 笔）见看板")
    for b in buys[:4]:
        lots = b.get("lots")
        lots_str = f" `{lots}`手" if isinstance(lots, (int, float)) else ""
        px = b.get("close")
        px_str = f" @≈¥{float(px):.2f}" if isinstance(px, (int, float)) else ""
        slv_tag = "冰点" if b.get("sleeve") == "PANIC" else ("趋势" if b.get("sleeve") == "TREND" else "")
        slv_pfx = f"({slv_tag})" if slv_tag else ""
        lines.append(f"  - 买{slv_pfx} `{b.get('code', '')}` {b.get('name', '')}{lots_str}{px_str}")
    if len(buys) > 4:
        lines.append(f"  - …其余 {len(buys) - 4} 笔买入（共 {len(buys)} 笔）见看板")
    return lines


def _compact_status_text(tier: dict[str, Any] | None, label: str) -> str:
    if not isinstance(tier, dict):
        return f"{label}: --"
    nav = tier.get("latest_nav")
    nav_txt = f"{float(nav):.4f}" if isinstance(nav, (int, float)) else "--"
    held = list(tier.get("held_summary") or [])
    if held:
        names = "、".join(f"{h.get('name', h.get('code', ''))}({float(h.get('ret_pct', 0.0)):+.1f}%)" for h in held[:2])
        if len(held) > 2:
            names += f"+{len(held)-2}"
        return f"{label} `{nav_txt}` 持:{names}"
    if tier.get("idle_etf_lots"):
        return f"{label} `{nav_txt}` 防守ETF"
    return f"{label} `{nav_txt}` 现金"


def _section_p63(sig: dict[str, Any] | None) -> tuple[list[str], bool]:
    if not sig:
        return ["### ① P63 迟滞接力（新旗舰）", "- 暂无信号文件"], False
    has_act = bool(sig.get("has_trade_action"))
    sch = "开" if sig.get("gate_bh_schmitt") else "关"
    pn = "触发" if sig.get("panic_relay_trig") else "待机"
    sc_b = float(sig.get("sc_b20") or 0.0) * 100.0
    lines = [f"### ① P63 迟滞接力（新旗舰 · Schmitt-BH:{sch} · 冰点:{pn} · 小盘宽度 `{sc_b:.1f}%`）"]
    tier_defs = (
        ("1万旗舰(P63_2)", sig.get("small_10k_p63_2")),
        ("5千冠军(P63_2)", sig.get("small_5k_p63_2")),
        ("标准8槽(P63_2)", sig.get("standard_8s_p63_2")),
        ("集中4槽(P63_2)", sig.get("standard_4s_p63_2")),
    )
    if has_act:
        for lbl, t in tier_defs:
            lines.extend(_tier_action_lines(lbl, t))
    else:
        parts = [
            _compact_status_text(sig.get("small_10k_p63_2"), "1万P63_2"),
            _compact_status_text(sig.get("small_5k_p63_2"), "5千P63_2"),
            _compact_status_text(sig.get("standard_8s_p63_2"), "标8P63_2"),
        ]
        lines.append("- " + " ｜ ".join(parts))
    return lines, has_act


def _section_p61(sig: dict[str, Any] | None, *, num: str = "①") -> tuple[list[str], bool]:
    if not sig:
        return [f"### {num} P61 现金流接力", "- 暂无信号文件"], False
    has_act = bool(sig.get("has_trade_action"))
    sa = "开" if sig.get("gate_state_a") else "关"
    pn = "触发" if sig.get("panic_relay_trig") else "待机"
    mkt_b = float(sig.get("mkt_b20") or 0.0) * 100.0
    lines = [f"### {num} P61 现金流接力（State-A:{sa} · 冰点:{pn} · 宽度 `{mkt_b:.1f}%`）"]
    tier_defs = (
        ("1万旗舰(P61_1)", sig.get("small_10k_p61_1")),
        ("1万纯非M3(P61_2)", sig.get("small_10k_p61_2")),
        ("5千旗舰(P61_1)", sig.get("small_5k_p61_1")),
        ("标准8槽(P61_3 SUE)", sig.get("standard_8s_p61_3")),
        ("标准8槽(P61_1 OCF)", sig.get("standard_8s_p61_1")),
    )
    if has_act:
        for lbl, t in tier_defs:
            lines.extend(_tier_action_lines(lbl, t))
    else:
        parts = [
            _compact_status_text(sig.get("small_10k_p61_1"), "1万P61_1"),
            _compact_status_text(sig.get("small_5k_p61_1"), "5千P61_1"),
            _compact_status_text(sig.get("standard_8s_p61_3"), "标8SUE"),
        ]
        lines.append("- " + " ｜ ".join(parts))
    return lines, has_act


def _section_p59(sig: dict[str, Any] | None, *, num: str = "②") -> tuple[list[str], bool]:
    if not sig:
        return [f"### {num} P59 施密特轮动", "- 暂无信号文件"], False
    has_act = bool(sig.get("has_trade_action"))
    g1 = "开" if sig.get("gate_h1_open") else "关"
    g5 = "开" if sig.get("gate_h5_open") else "关"
    lines = [f"### {num} P59 施密特轮动（H1:{g1} / H5:{g5}）"]
    tier_defs = (
        ("P59_3 1万(9年全正)", sig.get("small_10k_p59_3")),
        ("P59_1 1万", sig.get("small_10k_p59_1")),
        ("P59_1 5千", sig.get("small_5k_p59_1")),
        ("P59_1 标准8槽", sig.get("standard_8s_p59_1")),
    )
    if has_act:
        for lbl, t in tier_defs:
            lines.extend(_tier_action_lines(lbl, t))
    else:
        parts = [
            _compact_status_text(sig.get("small_10k_p59_3"), "1万P59_3"),
            _compact_status_text(sig.get("small_5k_p59_1"), "5千P59_1"),
            _compact_status_text(sig.get("standard_8s_p59_1"), "标8P59_1"),
        ]
        lines.append("- " + " ｜ ".join(parts))
    return lines, has_act


def _section_p48(sig: dict[str, Any] | None, *, num: str = "③") -> tuple[list[str], bool]:
    if not sig:
        return [f"### {num} P48 低波股息", "- 暂无信号文件"], False
    has_act = bool(sig.get("has_trade_action"))
    gate = "开" if sig.get("p48_gate_open") else "关"
    lines = [f"### {num} P48 低波股息（门禁:{gate}）"]
    tier_defs = (
        ("P48 1万2槽", sig.get("small_capital_10k")),
        ("P48×S14接力 1万", sig.get("relay_10k")),
        ("P48 标准8槽", sig.get("standard_8s")),
    )
    if has_act:
        for lbl, t in tier_defs:
            lines.extend(_tier_action_lines(lbl, t))
    else:
        parts = [
            _compact_status_text(sig.get("small_capital_10k"), "1万P48"),
            _compact_status_text(sig.get("relay_10k"), "1万接力"),
            _compact_status_text(sig.get("standard_8s"), "标8P48"),
        ]
        lines.append("- " + " ｜ ".join(parts))
    return lines, has_act


def _section_m3(sig: dict[str, Any] | None, *, num: str = "④") -> tuple[list[str], bool]:
    if not sig:
        return [f"### {num} M3/S14 冰点狙击", "- 暂无信号文件"], False
    has_act = bool(sig.get("has_trade_action"))
    breadth = sig.get("breadth") or {}
    b100 = float(breadth.get("pct_above_ma20_100") or 0.0)
    lines = [f"### {num} M3/S14 冰点狙击（MA20宽度 `{b100:.1f}%` · 冰点12%/收割60%）"]
    if has_act:
        std_buys = list(sig.get("queued_buys") or [])
        std_sells = list(sig.get("queued_sells") or [])
        if std_buys or std_sells:
            lines.append("- **M3 标准10槽**")
            for s in std_sells[:4]:
                lines.append(f"  - 卖 `{s.get('code', '')}` {s.get('name', '')}（{s.get('reason_zh', '卖出')}）")
            for b in std_buys[:4]:
                lines.append(f"  - 买 `{b.get('code', '')}` {b.get('name', '')} @≈¥{float(b.get('close', 0.0)):.2f}")
        lines.extend(_tier_action_lines("S14 1万2槽", sig.get("small_capital_10k")))
        lines.extend(_tier_action_lines("S14 5千1槽", sig.get("small_capital_5k")))
    else:
        std_nav = next(
            (s.get("latest_nav") for s in (sig.get("strategies") or []) if s.get("id") == "M3_BOND70_GOLD30"),
            None,
        )
        std_txt = f"标10M3 `{float(std_nav):.4f}` 防守ETF" if isinstance(std_nav, (int, float)) else "标10M3 防守"
        parts = [
            _compact_status_text(sig.get("small_capital_10k"), "1万S14"),
            _compact_status_text(sig.get("small_capital_5k"), "5千S14"),
            std_txt,
        ]
        lines.append("- " + " ｜ ".join(parts))
    return lines, has_act


def build_unified_mainboard_signal(
    *,
    p63_sig: dict[str, Any] | None = None,
    p61_sig: dict[str, Any] | None = None,
    p59_sig: dict[str, Any] | None = None,
    p48_sig: dict[str, Any] | None = None,
    m3_sig: dict[str, Any] | None = None,
    chart_version: str | None = None,
) -> dict[str, Any]:
    use_p63 = p63_sig is not None
    all_sigs = (p63_sig, p61_sig, p59_sig, p48_sig, m3_sig) if use_p63 else (p61_sig, p59_sig, p48_sig, m3_sig)
    dates = [
        str(s.get("latest_trade_date") or "")
        for s in all_sigs
        if isinstance(s, dict) and s.get("latest_trade_date")
    ]
    latest_date = max(dates) if dates else "unknown"
    ver = chart_version or latest_date.replace("-", "")

    sections: list[list[str]] = []
    family_flags: list[tuple[str, bool]] = []
    if use_p63:
        s0, a0 = _section_p63(p63_sig)
        s1, a1 = _section_p61(p61_sig, num="②")
        s2, a2 = _section_p59(p59_sig, num="③")
        s3, a3 = _section_p48(p48_sig, num="④")
        s4, a4 = _section_m3(m3_sig, num="⑤")
        sections = [s0, s1, s2, s3, s4]
        family_flags = [("P63", a0), ("P61", a1), ("P59", a2), ("P48", a3), ("M3", a4)]
        line_lbl = "5线"
        card_url = f"{P63_CHART_BASE_URL}?v={ver}"
        card_alt = "P63与主板5线日报"
        banner = f"> **主板 5 大策略合并简报** ｜ 交易日 `{latest_date}` ｜ 每日最多 1 条（保护免费推送额度）"
        idle_short = f"{latest_date} P63/P61/P59/P48/M3 全线持有观察"
        links = (
            f"[P63]({DASHBOARD_BASE}/#p63) ｜ [P61]({DASHBOARD_BASE}/#p61) ｜ [P59]({DASHBOARD_BASE}/#p59) ｜ "
            f"[P48]({DASHBOARD_BASE}/#p48) ｜ [M3]({DASHBOARD_BASE}/#m3) ｜ "
            f"[总览]({DASHBOARD_BASE}/#overview) ｜ [Cloudflare备用]({DASHBOARD_CF_BASE}/#p63)"
        )
    else:
        s1, a1 = _section_p61(p61_sig, num="①")
        s2, a2 = _section_p59(p59_sig, num="②")
        s3, a3 = _section_p48(p48_sig, num="③")
        s4, a4 = _section_m3(m3_sig, num="④")
        sections = [s1, s2, s3, s4]
        family_flags = [("P61", a1), ("P59", a2), ("P48", a3), ("M3", a4)]
        line_lbl = "4线"
        card_url = f"{P61_CHART_BASE_URL}?v={ver}"
        card_alt = "P61与主板4线日报"
        banner = f"> **主板 4 大策略合并简报** ｜ 交易日 `{latest_date}` ｜ 每日最多 1 条（保护免费推送额度）"
        idle_short = f"{latest_date} P61/P59/P48/M3 全线持有观察"
        links = (
            f"[P61]({DASHBOARD_BASE}/#p61) ｜ [P59]({DASHBOARD_BASE}/#p59) ｜ "
            f"[P48]({DASHBOARD_BASE}/#p48) ｜ [M3]({DASHBOARD_BASE}/#m3) ｜ "
            f"[总览]({DASHBOARD_BASE}/#overview) ｜ [Cloudflare备用]({DASHBOARD_CF_BASE}/#p61)"
        )

    active_families = [lbl for lbl, flg in family_flags if flg]
    has_action = bool(active_families)

    digest_src = "|".join(str((s or {}).get("signal_id") or "") for s in all_sigs)
    action_digest = hashlib.sha1(digest_src.encode("utf-8")).hexdigest()[:8]
    signal_id = f"MBALL_{latest_date}_{action_digest}"

    if has_action:
        title = f"【主板{line_lbl}合推·调仓】{latest_date} {'/'.join(active_families)} 有信号"
        short_txt = f"{latest_date} 调仓:{'/'.join(active_families)} (单条合推省额度)"
    else:
        title = f"【主板{line_lbl}合推·观察】{latest_date} 全线持仓/防守"
        short_txt = idle_short

    md_lines = [f"![{card_alt}]({card_url})", "", banner, ""]
    for sec in sections:
        md_lines.extend(sec)
        md_lines.append("")
    md_lines.extend(["---", links, "> 仅作研究信号参考，未启用自动实盘交易。"])

    return {
        "schema_version": 1,
        "signal_id": signal_id,
        "latest_trade_date": latest_date,
        "has_trade_action": has_action,
        "active_families": active_families,
        "summary_title": title[:95],
        "summary_short": short_txt[:64],
        "summary_markdown": "\n".join(md_lines),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Send ONE unified push merging P63, P61, P59, P48, and M3/S14 signals.")
    parser.add_argument("--p63-signal", type=Path, default=P63_SIGNAL_PATH)
    parser.add_argument("--p61-signal", type=Path, default=P61_SIGNAL_PATH)
    parser.add_argument("--p59-signal", type=Path, default=P59_SIGNAL_PATH)
    parser.add_argument("--p48-signal", type=Path, default=P48_SIGNAL_PATH)
    parser.add_argument("--m3-signal", type=Path, default=M3_SIGNAL_PATH)
    parser.add_argument("--state", type=Path, default=NOTIFY_STATE_PATH)
    parser.add_argument("--chart-version", type=str, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--mode",
        choices=("daily", "action_only", "action_and_weekly"),
        default=None,
    )
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    mode = args.mode or _env("M3_NOTIFY_MODE") or "daily"
    if mode not in ("daily", "action_only", "action_and_weekly"):
        mode = "daily"

    p63_sig = _load_json(args.p63_signal)
    p61_sig = _load_json(args.p61_signal)
    p59_sig = _load_json(args.p59_signal)
    p48_sig = _load_json(args.p48_signal)
    m3_sig = _load_json(args.m3_signal)
    if not any((p63_sig, p61_sig, p59_sig, p48_sig, m3_sig)):
        raise SystemExit("[notify_mainboard_all] No mainboard signal files found.")

    signal = build_unified_mainboard_signal(
        p63_sig=p63_sig,
        p61_sig=p61_sig,
        p59_sig=p59_sig,
        p48_sig=p48_sig,
        m3_sig=m3_sig,
        chart_version=args.chart_version,
    )
    res = dispatch_notifications(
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
