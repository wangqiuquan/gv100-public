"""Sunday 20:00 CST Weekly Strategy Review & System Health notifier.

Reads the 6 public snapshots (`gv100`, `p63`, `p61`, `p59`, `p48`, `m3`) and
5 mainboard signal files gracefully, computes ISO-week returns and health
diagnostics, and dispatches one editorial markdown summary via the shared
multi-channel notifier (`notify_m3_signal`). Deduplicates monotonically by
ISO week key (`YYYY-Www`) in `data/weekly_notify_state.json`.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from notify_m3_signal import (
    BEIJING_TZ,
    _send_channel,
    _truncate_wecom_markdown,
    detect_channels,
    load_notify_state,
    save_notify_state_atomic,
)

APP_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DATA_DIR = APP_ROOT / "public" / "data"
NOTIFY_STATE_PATH = APP_ROOT / "data" / "weekly_notify_state.json"
P61_SUE_PATH = APP_ROOT / "data" / "p61" / "p61_sue_ext.parquet"

DASHBOARD_BASE = "https://wangqiuquan.github.io/gv100-public"
DASHBOARD_CF_BASE = "https://gv100-public.wangqiuquan.workers.dev"
WECOM_MAX_BYTES = 3950

SNAPSHOT_FILES: dict[str, str] = {
    "GV100": "gv100-snapshot.json",
    "P63": "p63-snapshot.json",
    "P61": "p61-snapshot.json",
    "P59": "p59-snapshot.json",
    "P48": "p48-snapshot.json",
    "M3": "m3-snapshot.json",
}

SIGNAL_FILES: dict[str, str] = {
    "P63": "p63-signal.json",
    "P61": "p61-signal.json",
    "P59": "p59-signal.json",
    "P48": "p48-signal.json",
    "M3": "m3-signal.json",
}

SUE_WARN_DAYS = 150
SUE_CRIT_DAYS = 200
BLACKOUT_LOOKAHEAD_DAYS = 30

GV100_CURVE_MAP: dict[str, str] = {
    "F5_DYN_DEFENSE": "F5",
    "F3_CN_BG": "F3",
    "R3_REGRESS_MOM": "R3",
    "A3_FAST_EXIT": "A3",
}


def _load_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def load_all_inputs(
    data_dir: Path = PUBLIC_DATA_DIR,
) -> tuple[dict[str, dict[str, Any] | None], dict[str, dict[str, Any] | None]]:
    snapshots = {key: _load_json(data_dir / fname) for key, fname in SNAPSHOT_FILES.items()}
    signals = {key: _load_json(data_dir / fname) for key, fname in SIGNAL_FILES.items()}
    return snapshots, signals


def iso_week_key(date_str: str | None) -> str:
    """Return canonical ISO week string `YYYY-Www`, or `'unknown'` if invalid."""
    if not date_str:
        return "unknown"
    try:
        dt = date.fromisoformat(str(date_str)[:10])
    except ValueError:
        return "unknown"
    iso_year, iso_week, _ = dt.isocalendar()
    return f"{iso_year:04d}-W{iso_week:02d}"


def _normalize_curve_points(curve: Any) -> list[tuple[str, float]]:
    if not isinstance(curve, list):
        return []
    pts: list[tuple[str, float]] = []
    for item in curve:
        d_raw: Any = None
        v_raw: Any = None
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            d_raw, v_raw = item[0], item[1]
        elif isinstance(item, dict):
            d_raw = item.get("d") or item.get("date")
            v_raw = item.get("nav") if "nav" in item else item.get("value")
        if not d_raw or v_raw is None:
            continue
        d_str = str(d_raw)[:10]
        try:
            date.fromisoformat(d_str)
            val = float(v_raw)
        except (TypeError, ValueError):
            continue
        pts.append((d_str, val))
    pts.sort(key=lambda x: x[0])
    return pts


def extract_gv100_curve(gv100_snap: dict[str, Any] | None, strategy_id: str) -> list[tuple[str, float]]:
    if not isinstance(gv100_snap, dict):
        return []
    short_key = GV100_CURVE_MAP.get(strategy_id, strategy_id)
    eb = (gv100_snap.get("gv100") or {}).get("etf_basis") or {}
    curve = ((eb.get("windows") or {}).get("full") or {}).get("curve") or []
    pts: list[tuple[str, float]] = []
    for row in curve:
        if not isinstance(row, dict):
            continue
        d_raw = row.get("d")
        v_raw = row.get(short_key)
        if not d_raw or v_raw is None:
            continue
        d_str = str(d_raw)[:10]
        try:
            date.fromisoformat(d_str)
            val = float(v_raw)
        except (TypeError, ValueError):
            continue
        pts.append((d_str, val))
    pts.sort(key=lambda x: x[0])
    return pts


def compute_weekly_return(
    curve: Any,
    target_week: str | None = None,
) -> tuple[float | None, float | None, str | None]:
    """Compute weekly return from last bar of previous ISO week (or `curve[-6]` fallback).

    Returns `(weekly_ret_ratio, latest_nav, base_date)`.
    """
    pts = _normalize_curve_points(curve)
    if not pts:
        return None, None, None
    latest_date, latest_nav = pts[-1]
    week_key = target_week if target_week and target_week != "unknown" else iso_week_key(latest_date)

    base_pt: tuple[str, float] | None = None
    if week_key != "unknown":
        prior = [p for p in pts if iso_week_key(p[0]) < week_key]
        if prior:
            base_pt = prior[-1]

    if base_pt is None:
        if len(pts) >= 6:
            base_pt = pts[-6]
        elif len(pts) >= 2:
            base_pt = pts[0]

    if base_pt is None or base_pt[1] <= 0:
        return None, latest_nav, None
    return (latest_nav / base_pt[1]) - 1.0, latest_nav, base_pt[0]


def filter_closed_trades_in_week(trades: Any, target_week: str) -> list[dict[str, Any]]:
    if not isinstance(trades, list) or not target_week or target_week == "unknown":
        return []
    matched: list[dict[str, Any]] = []
    for t in trades:
        if not isinstance(t, dict):
            continue
        exit_dt = str(t.get("exit_date") or "")[:10]
        if exit_dt and iso_week_key(exit_dt) == target_week:
            matched.append(t)
    matched.sort(key=lambda x: str(x.get("exit_date") or ""))
    return matched


def read_p61_sue_max_date(sue_path: Path = P61_SUE_PATH) -> str | None:
    if not sue_path.is_file():
        return None
    try:
        import pandas as pd
        import pyarrow as pa
    except ImportError:
        return None
    try:
        df = pd.read_parquet(sue_path, columns=["last_sue_pub_date"])
        if "last_sue_pub_date" not in df.columns:
            return None
        vals = [
            str(v)[:10]
            for v in df["last_sue_pub_date"].dropna().astype(str).tolist()
            if str(v).strip()
        ]
        valid: list[str] = []
        for s in vals:
            try:
                date.fromisoformat(s)
                valid.append(s)
            except ValueError:
                continue
        return max(valid) if valid else None
    except (OSError, ValueError, KeyError, TypeError, pa.ArrowException):
        return None


def check_csrc_blackout(
    ref_date_str: str | None,
    *,
    lookahead_days: int = BLACKOUT_LOOKAHEAD_DAYS,
) -> dict[str, Any]:
    """Check whether `ref_date_str` is inside or within `lookahead_days` of a CSRC blackout window."""
    if not ref_date_str:
        return {"status": "unknown", "window_label": "", "days_until": -1, "message": "日期缺失，无法计算静默期"}
    try:
        ref = date.fromisoformat(str(ref_date_str)[:10])
    except ValueError:
        return {"status": "unknown", "window_label": "", "days_until": -1, "message": "日期格式异常，无法计算静默期"}

    windows: list[tuple[date, date, str]] = []
    for yr in (ref.year, ref.year + 1):
        windows.append((date(yr, 1, 15), date(yr, 1, 31), f"{yr}-01-15~01-31"))
        windows.append((date(yr, 4, 1), date(yr, 4, 30), f"{yr}-04-01~04-30"))

    for start, end, label in windows:
        if start <= ref <= end:
            return {
                "status": "active",
                "window_label": label,
                "days_until": 0,
                "message": f"⚠️ **静默期生效中**：{label}（CSRC 业绩预告/年报期，控仓禁新开）",
            }

    upcoming = sorted(((start - ref).days, start, label) for start, _end, label in windows if start > ref)
    if upcoming:
        delta, _start, label = upcoming[0]
        if delta <= lookahead_days:
            return {
                "status": "upcoming",
                "window_label": label,
                "days_until": delta,
                "message": f"🟡 距 CSRC 静默期 `{label}` 还有 **{delta} 天**，留意提前降风险",
            }
        return {
            "status": "clear",
            "window_label": label,
            "days_until": delta,
            "message": f"✅ 无近期静默期（下一窗口 `{label}`，还有 {delta} 天）",
        }
    return {"status": "clear", "window_label": "", "days_until": -1, "message": "✅ 无近期静默期"}


def _snapshot_trade_date(snap: dict[str, Any] | None) -> str | None:
    if not isinstance(snap, dict):
        return None
    meta = snap.get("meta")
    if isinstance(meta, dict) and meta.get("latest_trade_date"):
        return str(meta["latest_trade_date"])[:10]
    if snap.get("latest_trade_date"):
        return str(snap["latest_trade_date"])[:10]
    return None


def analyze_health(
    snapshots: dict[str, dict[str, Any] | None],
    latest_date: str,
    *,
    sue_max_date: str | None = None,
) -> dict[str, Any]:
    dates_by_name: dict[str, str] = {}
    missing_snapshots: list[str] = []
    stale_snapshots: list[str] = []

    for name in SNAPSHOT_FILES:
        dt = _snapshot_trade_date(snapshots.get(name))
        if not dt:
            missing_snapshots.append(name)
            continue
        dates_by_name[name] = dt
        if latest_date != "unknown" and dt < latest_date:
            stale_snapshots.append(f"{name}:{dt}")

    all_aligned = bool(dates_by_name) and not missing_snapshots and not stale_snapshots

    gv_meta = ((snapshots.get("GV100") or {}).get("meta") or {}) if isinstance(snapshots.get("GV100"), dict) else {}
    ds = gv_meta.get("data_sources") if isinstance(gv_meta.get("data_sources"), dict) else {}

    cn_etf_source = str(ds.get("cn_etf") or "unknown")
    cn_etf_ths_count = int(ds.get("cn_etf_ths_count") or 0)
    cn_etf_fallbacks = list(ds.get("cn_etf_fallbacks") or [])
    pre5y_failures = (
        ds.get("cn_etf_backfill_failures")
        or ds.get("pre5y_backfill_failures")
        or gv_meta.get("pre5y_backfill_failures")
        or {}
    )
    us_fetch_errors = gv_meta.get("us_fetch_errors") or {}
    t2_prem_skipped = ds.get("t2_prem_513100_skipped") or gv_meta.get("t2_prem_513100_skipped")

    sue_age_days: int | None = None
    sue_status = "missing"
    if sue_max_date and latest_date != "unknown":
        try:
            sue_age_days = (date.fromisoformat(latest_date) - date.fromisoformat(str(sue_max_date)[:10])).days
            if sue_age_days > SUE_CRIT_DAYS:
                sue_status = "crit"
            elif sue_age_days > SUE_WARN_DAYS:
                sue_status = "warn"
            else:
                sue_status = "ok"
        except ValueError:
            sue_status = "missing"

    return {
        "dates": dates_by_name,
        "missing_snapshots": missing_snapshots,
        "stale_snapshots": stale_snapshots,
        "all_aligned": all_aligned,
        "cn_etf_source": cn_etf_source,
        "cn_etf_ths_count": cn_etf_ths_count,
        "cn_etf_fallbacks": cn_etf_fallbacks,
        "pre5y_backfill_failures": pre5y_failures,
        "us_fetch_errors": us_fetch_errors,
        "t2_prem_513100_skipped": t2_prem_skipped,
        "sue_max_date": sue_max_date,
        "sue_age_days": sue_age_days,
        "sue_status": sue_status,
    }


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val * 100:+.2f}%"


def _fmt_nav(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val:.4f}"


def _p63_tier_summary(
    label: str,
    strat: dict[str, Any] | None,
    week_key: str,
) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(strat, dict):
        return {"label": label, "weekly_ret": None, "latest_nav": None, "closed_trades": []}, [
            f"- **{label}**：数据缺失"
        ]
    w_ret, nav, base_dt = compute_weekly_return(strat.get("curve"), week_key)
    held_stocks = list(strat.get("held_stocks") or [])
    gate_open = bool(strat.get("gate_open"))
    action = strat.get("action") if isinstance(strat.get("action"), dict) else {}
    action_label = str(action.get("label") or "")

    if held_stocks:
        names = "、".join(str(h.get("name") or h.get("symbol") or "") for h in held_stocks[:3])
        if len(held_stocks) > 3:
            names += f"等{len(held_stocks)}只"
        pos_txt = f"持股 {len(held_stocks)}只（{names}）"
    else:
        pos_txt = "空仓防守 ETF（城投债70%/黄金30%）"

    gate_txt = "开" if gate_open else "关"
    status_parts = [pos_txt, f"门控{gate_txt}"]
    if action_label:
        status_parts.append(action_label)

    closed = filter_closed_trades_in_week(strat.get("trades"), week_key)
    lines = [
        f"- **{label}**：周收益 **{_fmt_pct(w_ret)}** · 净值 `{_fmt_nav(nav)}`｜{' · '.join(status_parts)}"
    ]
    if closed:
        items = []
        for t in closed[:3]:
            nm = str(t.get("name") or t.get("symbol") or "")
            rp = t.get("net_ret_pct")
            rp_txt = f"{float(rp):+.2f}%" if rp is not None else "N/A"
            rsn = str(t.get("reason") or "")
            items.append(f"{nm}({rp_txt}{f'/{rsn}' if rsn else ''})")
        extra = f" 等共{len(closed)}笔" if len(closed) > 3 else ""
        lines.append(f"  - 本周平仓：{'、'.join(items)}{extra}")
    else:
        lines.append("  - 本周平仓：无")

    return (
        {
            "label": label,
            "weekly_ret": w_ret,
            "latest_nav": nav,
            "base_date": base_dt,
            "held_count": len(held_stocks),
            "gate_open": gate_open,
            "action_code": str(action.get("code") or ""),
            "closed_trades": closed,
        },
        lines,
    )


def _compact_gv100_status(eb: dict[str, Any], sid: str) -> str:
    if sid == "F5_DYN_DEFENSE":
        return str((eb.get("f5_live_signal") or {}).get("state_summary") or "")
    if sid == "F3_CN_BG":
        return str((eb.get("f3_live_signal") or {}).get("state_summary") or "")
    if sid == "R3_REGRESS_MOM":
        ls = eb.get("live_signal") or {}
        if ls.get("both_negative_defense"):
            return "双负防守"
        return str(ls.get("current_label") or ls.get("current_side") or "")
    if sid == "A3_FAST_EXIT":
        a3 = eb.get("a3_live_signal") or {}
        base = str(a3.get("current_label") or a3.get("current_side") or "")
        return f"{base}(快退中)" if a3.get("fast_exit_active") else base
    return ""


def _compact_mb_status(strat: dict[str, Any] | None) -> str:
    if not isinstance(strat, dict):
        return "缺失"
    held = list(strat.get("held_stocks") or [])
    if held:
        return f"持股{len(held)}只"
    action = strat.get("action") if isinstance(strat.get("action"), dict) else {}
    return str(action.get("label") or "空窗防守").split("·")[0].strip()


def _extract_next_dates(gv100_snap: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(gv100_snap, dict):
        return {}
    eb = (gv100_snap.get("gv100") or {}).get("etf_basis") or {}
    ls = eb.get("live_signal") or {}
    ra = eb.get("rebalance_assistant") or {}
    out: dict[str, str] = {}
    if ls.get("next_check_date"):
        out["r3_next_check"] = str(ls["next_check_date"])[:10]
    m50 = (ra.get("monthly_5050") or {}).get("next_rebal_date")
    if m50:
        out["m5050_next_rebal"] = str(m50)[:10]
    q50 = (ra.get("quarterly_5050") or {}).get("next_rebal_date")
    if q50:
        out["q5050_next_rebal"] = str(q50)[:10]
    return out


def build_weekly_review_report(
    snapshots: dict[str, dict[str, Any] | None],
    signals: dict[str, dict[str, Any] | None] | None = None,
    *,
    sue_max_date: str | None = None,
    now_bj: datetime | None = None,
) -> dict[str, Any]:
    sigs = signals or {}
    cand_dates: list[str] = []
    for snap in snapshots.values():
        dt = _snapshot_trade_date(snap)
        if dt:
            cand_dates.append(dt)
    if not cand_dates:
        for sig in sigs.values():
            if isinstance(sig, dict) and sig.get("latest_trade_date"):
                cand_dates.append(str(sig["latest_trade_date"])[:10])
    if cand_dates:
        latest_date = max(cand_dates)
    elif now_bj is not None:
        latest_date = now_bj.date().isoformat()
    else:
        latest_date = "unknown"

    week_key = iso_week_key(latest_date)
    health = analyze_health(snapshots, latest_date, sue_max_date=sue_max_date)
    blackout = check_csrc_blackout(latest_date)
    next_dates = _extract_next_dates(snapshots.get("GV100"))

    # --- Section ①: System health ---
    total_snaps = len(SNAPSHOT_FILES)
    aligned_cnt = len(health["dates"]) - len(health["stale_snapshots"])
    if health["all_aligned"]:
        align_line = f"- **快照对齐**：✅ {total_snaps}/{total_snaps} 已对齐至 `{latest_date}`"
    else:
        issues: list[str] = []
        if health["stale_snapshots"]:
            issues.append("滞后 " + "、".join(health["stale_snapshots"]))
        if health["missing_snapshots"]:
            issues.append("缺失 " + "、".join(health["missing_snapshots"]))
        align_line = f"- **快照对齐**：⚠️ {aligned_cnt}/{total_snaps}（{'；'.join(issues)}）"

    fb_cnt = len(health["cn_etf_fallbacks"])
    bf_cnt = len(health["pre5y_backfill_failures"])
    us_cnt = len(health["us_fetch_errors"])
    src_parts = [
        f"主源 `{health['cn_etf_source']}`（THS:{health['cn_etf_ths_count']}）",
        f"回退 `{fb_cnt}` 只",
    ]
    if bf_cnt:
        src_parts.append(f"⚠️补历史失败 `{bf_cnt}`")
    if us_cnt:
        src_parts.append(f"⚠️美股报错 `{us_cnt}`")
    if health["t2_prem_513100_skipped"]:
        src_parts.append(f"⚠️513100溢价跳过:`{health['t2_prem_513100_skipped']}`")
    src_line = f"- **数据源诊断**：{' · '.join(src_parts)}"

    sue_age = health["sue_age_days"]
    if health["sue_status"] == "crit":
        sue_line = f"- **P61 SUE 新鲜度**：🚨 `{health['sue_max_date']}`（距今 **{sue_age}天** > 200天，需刷新财报）"
    elif health["sue_status"] == "warn":
        sue_line = f"- **P61 SUE 新鲜度**：⚠️ `{health['sue_max_date']}`（距今 **{sue_age}天** > 150天，留意季报）"
    elif health["sue_status"] == "ok":
        sue_line = f"- **P61 SUE 新鲜度**：✅ `{health['sue_max_date']}`（距今 {sue_age}天）"
    else:
        sue_line = "- **P61 SUE 新鲜度**：未检测到本地 `p61_sue_ext.parquet`"

    # --- Section ②: Core strategies ---
    p63_strats = ((snapshots.get("P63") or {}).get("strategies") or {}) if isinstance(snapshots.get("P63"), dict) else {}
    p63_10k_info, p63_10k_lines = _p63_tier_summary("P63_2 1万·2槽", p63_strats.get("P63_2_10K_CB70_G30"), week_key)
    p63_5k_info, p63_5k_lines = _p63_tier_summary("P63_2 5千·1槽", p63_strats.get("P63_2_5K_CB70_G30"), week_key)

    gv_snap = snapshots.get("GV100")
    eb = ((gv_snap or {}).get("gv100") or {}).get("etf_basis") or {} if isinstance(gv_snap, dict) else {}
    p48_strats = ((snapshots.get("P48") or {}).get("strategies") or {}) if isinstance(snapshots.get("P48"), dict) else {}
    m3_strats = ((snapshots.get("M3") or {}).get("strategies") or {}) if isinstance(snapshots.get("M3"), dict) else {}

    compact_specs = [
        ("F5 动态防守", "F5_DYN_DEFENSE", extract_gv100_curve(gv_snap, "F5_DYN_DEFENSE"), _compact_gv100_status(eb, "F5_DYN_DEFENSE")),
        ("F3 股债轮动", "F3_CN_BG", extract_gv100_curve(gv_snap, "F3_CN_BG"), _compact_gv100_status(eb, "F3_CN_BG")),
        ("R3 回归动量", "R3_REGRESS_MOM", extract_gv100_curve(gv_snap, "R3_REGRESS_MOM"), _compact_gv100_status(eb, "R3_REGRESS_MOM")),
        ("A3 快速退出", "A3_FAST_EXIT", extract_gv100_curve(gv_snap, "A3_FAST_EXIT"), _compact_gv100_status(eb, "A3_FAST_EXIT")),
        ("P48 低波红利", "P48_10K_CB70_G30", (p48_strats.get("P48_10K_CB70_G30") or {}).get("curve"), _compact_mb_status(p48_strats.get("P48_10K_CB70_G30"))),
        ("S14 冰点狙击", "S14_10K_CB70_G30", (m3_strats.get("S14_10K_CB70_G30") or {}).get("curve"), _compact_mb_status(m3_strats.get("S14_10K_CB70_G30"))),
    ]

    strat_metrics: dict[str, dict[str, Any]] = {
        "P63_2_10K_CB70_G30": p63_10k_info,
        "P63_2_5K_CB70_G30": p63_5k_info,
    }
    compact_lines: list[str] = []
    for label, sid, curve, status in compact_specs:
        w_ret, nav, base_dt = compute_weekly_return(curve, week_key)
        strat_metrics[sid] = {
            "label": label,
            "weekly_ret": w_ret,
            "latest_nav": nav,
            "base_date": base_dt,
            "status": status,
        }
        status_seg = f"｜{status}" if status else ""
        compact_lines.append(f"- {label}：**{_fmt_pct(w_ret)}**（净值 `{_fmt_nav(nav)}`）{status_seg}")

    # --- Section ③: Next week calendar & risk ---
    cal_lines = [f"- **CSRC 静默期**：{blackout['message']}"]
    r3_dt = next_dates.get("r3_next_check", "—")
    m50_dt = next_dates.get("m5050_next_rebal", "—")
    q50_dt = next_dates.get("q5050_next_rebal", "—")
    cal_lines.append(f"- **GV100 节点**：R3 下次检查 `{r3_dt}`｜50/50 月度 `{m50_dt}` · 季度 `{q50_dt}`")
    cal_lines.append(
        f"- **看板直达**：[P63_2]({DASHBOARD_BASE}/#p63) · [持仓账本]({DASHBOARD_BASE}/#ledger) · [总览]({DASHBOARD_BASE}/#overview) · [CF备用]({DASHBOARD_CF_BASE}/#p63)"
    )

    has_diag_warn = bool(
        health["pre5y_backfill_failures"]
        or health["us_fetch_errors"]
        or health["t2_prem_513100_skipped"]
    )
    health_tag = (
        "体检正常"
        if (health["all_aligned"] and health["sue_status"] in ("ok", "missing") and not has_diag_warn)
        else "需留意体检"
    )
    title = f"周度策略复盘｜{week_key}｜P63_2 {_fmt_pct(p63_10k_info['weekly_ret'])}｜{health_tag}"
    short = f"{week_key} P63_2(1万) {_fmt_pct(p63_10k_info['weekly_ret'])} / {health_tag}"

    md_lines = [
        f"> **每周复盘简报** · `{week_key}`（截至 `{latest_date}`）",
        "",
        "### ① 本周系统体检",
        align_line,
        src_line,
        sue_line,
        "",
        "### ② 核心策略周报（P63_2 主攻 + GV100）",
        *p63_10k_lines,
        *p63_5k_lines,
        "",
        *compact_lines,
        "",
        "### ③ 下周日历与风控提醒",
        *cal_lines,
    ]
    md = _truncate_wecom_markdown("\n".join(md_lines), max_bytes=WECOM_MAX_BYTES, dashboard_url=f"{DASHBOARD_BASE}/#p63")

    return {
        "week_key": week_key,
        "latest_trade_date": latest_date,
        "summary_title": title,
        "summary_short": short,
        "summary_markdown": md,
        "health": health,
        "blackout": blackout,
        "strategies": strat_metrics,
        "next_dates": next_dates,
    }


def dispatch_weekly_notifications(
    report: dict[str, Any],
    *,
    state_path: Path = NOTIFY_STATE_PATH,
    env: dict[str, str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    channels = detect_channels(env)
    week_key = str(report.get("week_key") or "unknown")
    md = str(report.get("summary_markdown") or "")
    byte_len = len(md.encode("utf-8"))
    result: dict[str, Any] = {
        "week_key": week_key,
        "byte_size": byte_len,
        "channels_detected": channels,
        "sent": [],
        "skipped": [],
        "failed": [],
    }

    if dry_run:
        print(
            f"[notify_weekly] DRY-RUN | week={week_key} | bytes={byte_len}/{WECOM_MAX_BYTES} | channels={channels}",
            flush=True,
        )
        print(f"TITLE: {report.get('summary_title', '')}\n{md}", flush=True)
        return result

    if not channels:
        print("[notify_weekly] No notification channels configured; skipping.", flush=True)
        return result

    state = load_notify_state(state_path)
    ch_state = state.setdefault("channels", {})
    owns_client = client is None
    http = client if client is not None else httpx.Client(timeout=15.0)
    changed = False
    now_iso = datetime.now(BEIJING_TZ).isoformat(timespec="seconds")

    try:
        for ch in channels:
            prev_week = str((ch_state.get(ch) or {}).get("last_week_key") or "")
            if not force and prev_week and week_key != "unknown" and prev_week >= week_key:
                print(
                    f"[notify_weekly] SKIP {ch}: monotonic dedup prev_week={prev_week} >= curr_week={week_key}",
                    flush=True,
                )
                result["skipped"].append(ch)
                continue
            try:
                ok, detail = _send_channel(http, ch, report, env=env)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                ok, detail = False, f"{type(exc).__name__}"
            if ok:
                print(f"[notify_weekly] SENT {ch}: {detail}", flush=True)
                result["sent"].append(ch)
                ch_state[ch] = {
                    "last_week_key": week_key,
                    "last_trade_date": str(report.get("latest_trade_date") or ""),
                    "last_sent_at": now_iso,
                    "last_status": detail,
                }
                changed = True
            else:
                print(f"[notify_weekly] FAIL {ch}: {detail}", flush=True)
                result["failed"].append({"channel": ch, "detail": detail})
    finally:
        if owns_client:
            http.close()

    if changed:
        save_notify_state_atomic(state, state_path)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Send Sunday 20:00 CST weekly strategy review & health check.")
    parser.add_argument("--state", type=Path, default=NOTIFY_STATE_PATH, help="Path to weekly_notify_state.json")
    parser.add_argument("--dry-run", action="store_true", help="Print rendered markdown & UTF-8 byte size without sending")
    parser.add_argument("--force", action="store_true", help="Ignore ISO-week monotonic deduplication")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any configured channel fails")
    args = parser.parse_args()

    snapshots, signals = load_all_inputs()
    sue_max_date = read_p61_sue_max_date()
    report = build_weekly_review_report(
        snapshots,
        signals,
        sue_max_date=sue_max_date,
        now_bj=datetime.now(BEIJING_TZ),
    )
    res = dispatch_weekly_notifications(
        report,
        state_path=args.state,
        force=args.force,
        dry_run=args.dry_run,
    )
    if args.strict and res["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
