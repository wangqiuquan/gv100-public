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


def _is_quiet_hours_bj(now_bj: datetime) -> bool:
    """Suppress non-urgent notifications during 23:00–07:29 CST."""
    hm = (now_bj.hour, now_bj.minute)
    return now_bj.hour >= 23 or hm < (7, 30)


def _stale_tag(sig: dict[str, Any] | None, latest_date: str) -> str:
    if not isinstance(sig, dict):
        return ""
    dt = str(sig.get("latest_trade_date") or "")
    if dt and latest_date != "unknown" and dt < latest_date:
        return f" ⚠️滞后:{dt}"
    return ""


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
    if sells and not buys and tier.get("idle_etf_lots"):
        valid_lots = [e for e in (tier.get("idle_etf_lots") or []) if (e.get("lots") or 0) > 0]
        if valid_lots:
            ref = " · ".join(
                f"`{e['code']}` {(e.get('name') or '').replace('ETF', '')}{int(e['lots'])}手"
                for e in valid_lots
            )
            lines.append(f"  - 卖出成交后转入防守底仓：{ref}")
    if buys and not sells and not tier.get("held_summary"):
        lines.append("  - 先卖空窗防守ETF释放资金，再按上述手数限价买入")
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
        ("P59_3 1万", sig.get("small_10k_p59_3")),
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
            if len(std_sells) > 4:
                lines.append(f"  - …其余 {len(std_sells) - 4} 笔卖出（共 {len(std_sells)} 笔）见看板")
            for b in std_buys[:4]:
                lines.append(f"  - 买 `{b.get('code', '')}` {b.get('name', '')} @≈¥{float(b.get('close', 0.0)):.2f}")
            if len(std_buys) > 4:
                lines.append(f"  - …其余 {len(std_buys) - 4} 笔买入（共 {len(std_buys)} 笔）见看板")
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
    named_sigs: list[tuple[str, dict[str, Any] | None]]
    if use_p63:
        s0, a0 = _section_p63(p63_sig)
        s1, a1 = _section_p61(p61_sig, num="②")
        s2, a2 = _section_p59(p59_sig, num="③")
        s3, a3 = _section_p48(p48_sig, num="④")
        s4, a4 = _section_m3(m3_sig, num="⑤")
        sections = [s0, s1, s2, s3, s4]
        family_flags = [("P63", a0), ("P61", a1), ("P59", a2), ("P48", a3), ("M3", a4)]
        named_sigs = [("P63", p63_sig), ("P61", p61_sig), ("P59", p59_sig), ("P48", p48_sig), ("M3", m3_sig)]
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
        named_sigs = [("P61", p61_sig), ("P59", p59_sig), ("P48", p48_sig), ("M3", m3_sig)]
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

    stale_families: list[str] = []
    stale_details: list[str] = []
    for idx, (fam, sig_obj) in enumerate(named_sigs):
        tag = _stale_tag(sig_obj, latest_date)
        if tag:
            stale_families.append(fam)
            stale_details.append(f"{fam}({sig_obj.get('latest_trade_date')})")
            sections[idx][0] = sections[idx][0] + tag
    all_dates_aligned = not stale_families

    active_families = [lbl for lbl, flg in family_flags if flg]
    has_action = bool(active_families)
    action_keys = sorted(
        f"{fam}:{(sig_obj or {}).get('signal_id') or ''!s}"
        for (fam, sig_obj), (_, flg) in zip(named_sigs, family_flags, strict=True)
        if flg
    )

    digest_src = "|".join(str((s or {}).get("signal_id") or "") for s in all_sigs)
    action_digest = hashlib.sha1(digest_src.encode("utf-8")).hexdigest()[:8]
    signal_id = f"MBALL_{latest_date}_{action_digest}"

    if has_action:
        title = f"【主板{line_lbl}合推·调仓】{latest_date} {'/'.join(active_families)} 有信号"
        short_txt = f"{latest_date} 调仓:{'/'.join(active_families)} (单条合推省额度)"
    else:
        title = f"【主板{line_lbl}合推·观察】{latest_date} 全线持仓/防守"
        short_txt = idle_short

    md_lines = [f"![{card_alt}]({card_url})", "", banner]
    if has_action:
        md_lines.append("> ⏰ **执行窗口**：次日 **09:26** 先看集合竞价排雷推送，**09:30–10:00** 限价执行（先卖后买）。")
    if stale_details:
        md_lines.append(f"> ⚠️ **数据日期不一致**：{'、'.join(stale_details)} 滞后于 `{latest_date}`")
    md_lines.append("")
    for sec in sections:
        md_lines.extend(sec)
        md_lines.append("")
    md_lines.extend(["---", links, "> 仅作研究信号参考，未启用自动实盘交易。"])

    return {
        "schema_version": 2,
        "signal_id": signal_id,
        "latest_trade_date": latest_date,
        "all_dates_aligned": all_dates_aligned,
        "stale_families": stale_families,
        "has_trade_action": has_action,
        "active_families": active_families,
        "action_keys": action_keys,
        "summary_title": title[:95],
        "summary_short": short_txt[:64],
        "summary_markdown": "\n".join(md_lines),
    }


def dispatch_mainboard_notifications(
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
    """Dispatch unified mainboard push with quiet hours, monotonic date guard, and action-only diff."""
    channels = detect_channels(env)
    sig_id = str(signal.get("signal_id", ""))
    trade_date = str(signal.get("latest_trade_date", ""))
    curr_actions = set(signal.get("action_keys") or [])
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
        print("[notify_mainboard_all] No notification channels configured; skipping.", flush=True)
        return result

    if not force and _is_quiet_hours_bj(ref_now):
        print(
            f"[notify_mainboard_all] SKIP quiet hours ({ref_now.strftime('%H:%M')} CST); will deliver in morning window.",
            flush=True,
        )
        result["skipped"] = list(channels)
        result["skip_reason"] = "quiet_hours"
        return result

    if not should_send_for_mode(signal, mode=mode, force=force):
        print(
            f"[notify_mainboard_all] Mode={mode} skipped signal {sig_id} (has_trade_action={signal.get('has_trade_action')}).",
            flush=True,
        )
        result["skipped"] = list(channels)
        result["skip_reason"] = "mode_filter"
        return result

    if dry_run:
        print(f"[notify_mainboard_all] DRY-RUN | mode={mode} | channels={channels} | signal_id={sig_id}", flush=True)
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
                if prev_date and trade_date and prev_date > trade_date:
                    print(f"[notify_mainboard_all] SKIP {ch}: stale trade_date {trade_date} < {prev_date}", flush=True)
                    result["skipped"].append(ch)
                    continue
                if prev_date and prev_date == trade_date:
                    if prev_id == sig_id:
                        print(f"[notify_mainboard_all] SKIP {ch}: already notified {sig_id}", flush=True)
                        result["skipped"].append(ch)
                        continue
                    prev_actions = set(prev.get("last_action_keys") or [])
                    if not (curr_actions - prev_actions):
                        print(
                            f"[notify_mainboard_all] SKIP {ch}: same trade_date {trade_date} with no new trade actions",
                            flush=True,
                        )
                        result["skipped"].append(ch)
                        continue
            try:
                ok, detail = _send_channel(http, ch, signal, env=env)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                ok, detail = False, f"{type(exc).__name__}"
            if ok:
                print(f"[notify_mainboard_all] SENT {ch}: {detail}", flush=True)
                result["sent"].append(ch)
                ch_state[ch] = {
                    "last_signal_id": sig_id,
                    "last_trade_date": trade_date,
                    "last_action_keys": sorted(curr_actions),
                    "last_sent_at": now_iso,
                    "last_status": detail,
                }
                changed = True
            else:
                print(f"[notify_mainboard_all] FAIL {ch}: {detail}", flush=True)
                result["failed"].append({"channel": ch, "detail": detail})
    finally:
        if owns_client:
            http.close()

    if changed:
        save_notify_state_atomic(state, state_path)
    return result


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
    if p63_sig is None:
        print("[notify_mainboard_all] WARN: p63-signal.json missing or unreadable; falling back to 4-line digest.", flush=True)

    signal = build_unified_mainboard_signal(
        p63_sig=p63_sig,
        p61_sig=p61_sig,
        p59_sig=p59_sig,
        p48_sig=p48_sig,
        m3_sig=m3_sig,
        chart_version=args.chart_version,
    )
    res = dispatch_mainboard_notifications(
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
