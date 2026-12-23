"""Render crisp mobile-friendly PNG summary cards for WeChat/Server酱 notifications.

Outputs:
  - public/data/charts/etf-daily-card.png  (成长100×价值100 + 实盘精选 7 套)
  - public/data/charts/m3-daily-card.png   (A股主板冰点狙击 M3 / S14 9 套)
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

APP_ROOT = Path(__file__).resolve().parents[1]
GV100_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
M3_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "m3-snapshot.json"
CHARTS_DIR = APP_ROOT / "public" / "data" / "charts"
ETF_CARD_PATH = CHARTS_DIR / "etf-daily-card.png"
M3_CARD_PATH = CHARTS_DIR / "m3-daily-card.png"

# Claude / Anthropic Warm Editorial Paper Palette (A-share: terracotta-red up, forest-green down)
BG_PAGE = "#F4F3EE"
BG_CARD = "#FCFBF8"
BORDER = "#E2DDD0"
TEXT_DARK = "#191815"
TEXT_BODY = "#4A463C"
TEXT_MUTED = "#767063"
COLOR_UP = "#B83A2D"
COLOR_DOWN = "#2D6A4F"
COLOR_FLAT = "#9C9588"
COLOR_NAVY = "#C96442"
COLOR_GOLD = "#A85B26"
COLOR_BADGE_BG = "#FBF0EB"
COLOR_BADGE_TX = "#B45332"
COLOR_ALERT_BG = "#FCEFED"
COLOR_ALERT_TX = "#B83A2D"
COLOR_OK_BG = "#ECF5F0"
COLOR_OK_TX = "#2D6A4F"

CJK_FONT_CANDIDATES = (
    "Microsoft YaHei",
    "SimHei",
    "PingFang SC",
    "WenQuanYi Zen Hei",
    "WenQuanYi Micro Hei",
    "Noto Sans CJK SC",
    "Noto Sans CJK JP",
    "Noto Sans SC",
    "Source Han Sans SC",
)

FOCUS_SHORT_LABELS: dict[str, str] = {
    "V3_3": "V3_3 境内宏观T-2",
    "M5_1": "M5_1 境内高弹性",
    "B2_6": "B2_6 五资产双周期",
    "B2_5": "B2_5 200日双引擎",
    "B2_4": "B2_4 全球六大类",
    "PAA": "PAA 半数避险",
    "REF25": "REF25 四大类25日",
}

M3_SHORT_LABELS: dict[str, str] = {
    "M3_BOND_100": "M3 10槽 · 国债100%",
    "M3_BOND70_GOLD30": "M3 10槽 · 70债30金",
    "M3_BOND50_GOLD25_NDX25": "M3 10槽 · 50债25金25纳",
    "S14_5K_CASH": "S14 5千1槽 · 纯现金",
    "S14_5K_CB70_G30": "★ S14 5千1槽 · 70城30金",
    "S14_5K_CB50_G25_N25": "S14 5千1槽 · 50城25金25纳",
    "S14_10K_CASH": "S14 1万2槽 · 纯现金",
    "S14_10K_CB70_G30": "★ S14 1万2槽 · 70城30金",
    "S14_10K_CB50_G25_N25": "S14 1万2槽 · 50城25金25纳",
}

LINE_PALETTE = [
    "#C96442",  # R3 成长×价值 (terracotta)
    "#524B8A",  # 50/50 季度 (editorial indigo)
    "#B83A2D",  # V3_3 (brick red)
    "#2D6A4F",  # B2_6 (forest green)
    "#A85B26",  # B2_5 (warm sienna)
    "#5E6B73",  # REF25 (warm slate)
]


def configure_cjk_font() -> str:
    """Pick the first installed CJK font so Chinese glyphs never render as boxes."""
    available = {f.name for f in fm.fontManager.ttflist}
    chosen = "DejaVu Sans"
    for candidate in CJK_FONT_CANDIDATES:
        if candidate in available:
            chosen = candidate
            break
    else:
        for name in sorted(available):
            low = name.lower()
            if any(k in low for k in ("yahei", "simhei", "wqy", "zen hei", "cjk", "noto sans sc", "pingfang")):
                chosen = name
                break
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = [chosen, "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    return chosen


def _ret_color(val_pct: float) -> str:
    if val_pct > 0.005:
        return COLOR_UP
    if val_pct < -0.005:
        return COLOR_DOWN
    return COLOR_FLAT


def _short_holding_label(weights: list[dict[str, Any]]) -> str:
    if not weights:
        return "空仓"
    parts: list[str] = []
    for w in weights[:2]:
        name = str(w.get("name") or w.get("code") or "")
        name = name.replace("ETF", "")
        parts.append(name)
    label = "+".join(parts)
    if len(weights) > 2:
        label += f"等{len(weights)}只"
    return label


def _draw_header(
    fig: plt.Figure,
    title: str,
    subtitle: str,
    date_str: str,
    badge_text: str,
    badge_bg: str,
    badge_fg: str,
) -> None:
    ax_h = fig.add_axes([0.0, 0.885, 1.0, 0.115])
    ax_h.set_axis_off()
    ax_h.set_xlim(0, 1)
    ax_h.set_ylim(0, 1)
    # Subtle top accent bar
    ax_h.add_patch(FancyBboxPatch((0.03, 0.14), 0.94, 0.74, boxstyle="round,pad=0.012,rounding_size=0.03", facecolor=BG_CARD, edgecolor=BORDER, linewidth=1.0))
    ax_h.add_patch(FancyBboxPatch((0.03, 0.14), 0.009, 0.74, boxstyle="square,pad=0", facecolor=COLOR_NAVY, edgecolor="none"))
    ax_h.text(0.058, 0.63, title, fontsize=15.5, fontweight="bold", color=TEXT_DARK, va="center", ha="left")
    ax_h.text(0.058, 0.31, f"{subtitle}  ·  交易日 {date_str}", fontsize=9.8, color=TEXT_MUTED, va="center", ha="left")

    # Right-side status badge
    pill_w = min(0.34, max(0.18, 0.018 * len(badge_text) + 0.05))
    ax_h.add_patch(
        FancyBboxPatch(
            (0.955 - pill_w, 0.30),
            pill_w,
            0.40,
            boxstyle="round,pad=0.008,rounding_size=0.04",
            facecolor=badge_bg,
            edgecolor=badge_fg,
            linewidth=0.8,
            alpha=0.95,
        )
    )
    ax_h.text(0.955 - pill_w / 2, 0.50, badge_text, fontsize=9.8, fontweight="bold", color=badge_fg, va="center", ha="center")


def _parse_dates(date_strs: list[str]) -> list[datetime]:
    return [datetime.strptime(s, "%Y-%m-%d") for s in date_strs]


def _rebase_curve(points: list[tuple[str, float]], lookback: int = 60) -> tuple[list[datetime], list[float]]:
    sliced = points[-lookback:] if len(points) > lookback else points
    if not sliced:
        return [], []
    base = float(sliced[0][1]) or 1.0
    dts = _parse_dates([d for d, _ in sliced])
    rets = [(float(v) / base - 1.0) * 100.0 for _, v in sliced]
    return dts, rets


def render_etf_daily_card(snapshot: dict[str, Any], out_path: Path = ETF_CARD_PATH) -> Path:
    """Generate the mobile daily summary card for GV100 (3) + Focus (7)."""
    configure_cjk_font()
    meta = snapshot["meta"]
    latest_date = str(meta["latest_trade_date"])
    eb = snapshot["gv100"]["etf_basis"]
    live = eb["live_signal"]
    sret = eb["strategy_returns"]
    rebal = eb["rebalance_assistant"]
    focus_list: list[dict[str, Any]] = list(snapshot.get("focus_strategies") or [])

    r3_changed = bool(live.get("signal_changed_today"))
    r3_label = str(live.get("current_label") or live.get("current_code") or "").replace(" ETF", "")
    switched_count = int(r3_changed) + sum(1 for f in focus_list if f.get("changed_today"))
    rebal_due = (
        rebal.get("monthly_5050", {}).get("next_rebal_date") == latest_date
        or rebal.get("quarterly_5050", {}).get("next_rebal_date") == latest_date
    )

    if switched_count > 0:
        badge_text = f"触发 {switched_count} 项换仓"
        badge_bg, badge_fg = COLOR_ALERT_BG, COLOR_ALERT_TX
    elif rebal_due:
        badge_text = "50/50 调仓日"
        badge_bg, badge_fg = "#FBF4E6", COLOR_GOLD
    else:
        badge_text = "今日无换仓 · 持有"
        badge_bg, badge_fg = COLOR_OK_BG, COLOR_OK_TX

    # Collect all 10 strategies for horizontal bar chart
    rows: list[tuple[str, float, str, bool]] = [
        ("GV100 · R3 轮动", float(sret["R3_REGRESS_MOM"]["d1"]) * 100.0, r3_label, r3_changed),
        ("GV100 · 50/50 月度", float(sret["B_5050_M"]["d1"]) * 100.0, "成长+价值", False),
        ("GV100 · 50/50 季度", float(sret["B_5050_Q"]["d1"]) * 100.0, "成长+价值", False),
    ]
    for f in focus_list:
        fid = str(f.get("id", ""))
        label = FOCUS_SHORT_LABELS.get(fid, str(f.get("title", fid))[:12])
        d1_pct = float(f.get("latest_daily_return") or 0.0) * 100.0
        holding = _short_holding_label(list(f.get("current_weights") or []))
        rows.append((label, d1_pct, holding, bool(f.get("changed_today"))))

    rows.sort(key=lambda x: x[1], reverse=True)

    fig = plt.figure(figsize=(8.6, 10.6), facecolor=BG_PAGE)
    _draw_header(
        fig,
        "ETF 策略每日战报 · 成长×价值 & 实盘精选",
        "10 套场内/跨境策略全景",
        latest_date,
        badge_text,
        badge_bg,
        badge_fg,
    )

    # Top card background: Daily returns bar chart
    ax_bar_bg = fig.add_axes([0.03, 0.39, 0.94, 0.475])
    ax_bar_bg.set_axis_off()
    ax_bar_bg.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.025", facecolor=BG_CARD, edgecolor=BORDER, linewidth=1.0))

    ax_bar = fig.add_axes([0.275, 0.425, 0.485, 0.39])
    ax_bar.set_facecolor(BG_CARD)

    y_pos = list(range(len(rows)))[::-1]
    labels = [r[0] for r in rows]
    vals = [r[1] for r in rows]
    holdings = [r[2] for r in rows]
    changed_flags = [r[3] for r in rows]
    colors = [_ret_color(v) for v in vals]

    ax_bar.barh(y_pos, vals, height=0.60, color=colors, edgecolor="none", alpha=0.9, zorder=3)
    ax_bar.axvline(0.0, color="#D0C9B8", linewidth=1.0, zorder=2)
    ax_bar.grid(axis="x", linestyle="--", linewidth=0.6, color="#E8E3D7", zorder=1)

    max_abs = max([abs(v) for v in vals] + [0.8])
    x_lim = max_abs * 1.38
    ax_bar.set_xlim(-x_lim, x_lim)
    ax_bar.set_yticks(y_pos)
    ax_bar.set_yticklabels(labels, fontsize=9.8, color=TEXT_DARK)
    ax_bar.tick_params(axis="y", length=0, pad=8)
    ax_bar.tick_params(axis="x", labelsize=8.5, colors=TEXT_MUTED)
    ax_bar.set_xlabel("当日涨跌幅 (%)", fontsize=8.8, color=TEXT_MUTED, labelpad=4)
    for spine in ("top", "right", "left"):
        ax_bar.spines[spine].set_visible(False)
    ax_bar.spines["bottom"].set_color(BORDER)

    # Value labels next to bars + holding tags in right gutter
    for y, v, h_lbl, is_sw in zip(y_pos, vals, holdings, changed_flags):
        if v >= 0:
            ax_bar.text(v + x_lim * 0.025, y, f"{v:+.2f}%", va="center", ha="left", fontsize=9.0, fontweight="bold", color=_ret_color(v))
        else:
            ax_bar.text(v - x_lim * 0.025, y, f"{v:+.2f}%", va="center", ha="right", fontsize=9.0, fontweight="bold", color=_ret_color(v))
        tag = f"{h_lbl} [换仓]" if is_sw else h_lbl
        tag_color = COLOR_ALERT_TX if is_sw else TEXT_MUTED
        ax_bar.text(
            1.02,
            y,
            tag,
            transform=ax_bar.get_yaxis_transform(),
            va="center",
            ha="left",
            fontsize=8.8,
            fontweight="bold" if is_sw else "normal",
            color=tag_color,
        )

    ax_bar_bg.text(0.03, 0.935, "一、今日涨跌排行（红涨绿跌 · 右侧为当前持仓）", fontsize=11.5, fontweight="bold", color=TEXT_DARK, va="center")
    ax_bar_bg.text(0.97, 0.935, "共 10 套策略", fontsize=8.8, color=TEXT_MUTED, va="center", ha="right")

    # Bottom card background: 60-trading-day relative cumulative return curves
    ax_line_bg = fig.add_axes([0.03, 0.048, 0.94, 0.322])
    ax_line_bg.set_axis_off()
    ax_line_bg.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.025", facecolor=BG_CARD, edgecolor=BORDER, linewidth=1.0))

    ax_line = fig.add_axes([0.088, 0.095, 0.692, 0.215])
    ax_line.set_facecolor(BG_CARD)

    full_curve = eb.get("windows", {}).get("full", {}).get("curve") or []
    focus_map = {str(f.get("id")): f for f in focus_list}

    series_specs: list[tuple[str, list[tuple[str, float]], str]] = [
        ("R3 成长×价值", [(pt["d"], float(pt["R3"])) for pt in full_curve], LINE_PALETTE[0]),
        ("50/50 季度", [(pt["d"], float(pt["Q50"])) for pt in full_curve], LINE_PALETTE[1]),
    ]
    for fid, sname, color in (
        ("V3_3", "V3_3 宏观", LINE_PALETTE[2]),
        ("B2_6", "B2_6 五资产", LINE_PALETTE[3]),
        ("B2_5", "B2_5 双引擎", LINE_PALETTE[4]),
        ("REF25", "REF25", LINE_PALETTE[5]),
    ):
        f_obj = focus_map.get(fid)
        if f_obj and f_obj.get("curve"):
            series_specs.append((sname, [(pt["d"], float(pt["nav"])) for pt in f_obj["curve"]], color))

    all_y: list[float] = []
    endpoints: list[tuple[float, str, str]] = []
    for name, pts, color in series_specs:
        dts, rets = _rebase_curve(pts, lookback=60)
        if not dts:
            continue
        ax_line.plot(dts, rets, label=name, color=color, linewidth=1.8, alpha=0.92, zorder=3)
        ax_line.scatter([dts[-1]], [rets[-1]], color=color, s=22, zorder=4)
        all_y.extend(rets)
        endpoints.append((rets[-1], name, color))

    ax_line.axhline(0.0, color="#D0C9B8", linewidth=0.9, linestyle="--", zorder=2)
    ax_line.grid(axis="y", linestyle=":", linewidth=0.6, color="#E8E3D7", zorder=1)
    ax_line.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
    ax_line.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax_line.tick_params(axis="both", labelsize=8.3, colors=TEXT_MUTED)
    for spine in ("top", "right"):
        ax_line.spines[spine].set_visible(False)
    ax_line.spines["left"].set_color(BORDER)
    ax_line.spines["bottom"].set_color(BORDER)

    if all_y:
        ymin, ymax = min(all_y), max(all_y)
        pad = max(1.2, (ymax - ymin) * 0.14)
        ax_line.set_ylim(ymin - pad, ymax + pad)
        # De-overlap right-edge endpoint labels
        endpoints.sort(key=lambda t: t[0])
        min_gap = (ymax - ymin + 2 * pad) * 0.085
        placed_y: list[float] = []
        for val, _nm, col in endpoints:
            y_lbl = val
            if placed_y and y_lbl - placed_y[-1] < min_gap:
                y_lbl = placed_y[-1] + min_gap
            placed_y.append(y_lbl)
            ax_line.text(
                1.015,
                y_lbl,
                f"{_nm} {val:+.1f}%",
                transform=ax_line.get_yaxis_transform(),
                va="center",
                ha="left",
                fontsize=7.9,
                fontweight="bold",
                color=col,
            )

    ax_line_bg.text(0.03, 0.905, "二、近 60 个交易日累计收益率走势（起点归零）", fontsize=11.5, fontweight="bold", color=TEXT_DARK, va="center")
    ax_line.legend(loc="upper left", ncol=3, frameon=False, fontsize=7.6, handlelength=1.4, columnspacing=0.9)

    fig.text(
        0.5,
        0.022,
        "数据来源：公开行情 · wangqiuquan.github.io/gv100-public（免VPN直连） · 仅作信号参考",
        fontsize=8.2,
        color=TEXT_MUTED,
        ha="center",
        va="center",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


def render_m3_daily_card(snapshot: dict[str, Any], out_path: Path = M3_CARD_PATH) -> Path:
    """Generate the mobile daily summary card for M3 / S14 (9 strategies)."""
    configure_cjk_font()
    meta = snapshot["meta"]
    breadth = snapshot["breadth"]
    latest_date = str(meta["latest_trade_date"])
    pct_b_100 = float(breadth["latest_pct_above_ma20"]) * 100.0
    ew_ret = float(breadth.get("latest_ew_ret_1d_pct") or 0.0)
    buy_th = float(breadth.get("buy_threshold") or 0.12) * 100.0
    harvest_th = float(breadth.get("harvest_threshold") or 0.60) * 100.0

    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    any_buy = any(bool((s.get("action") or {}).get("queued_buys")) for s in strategies.values())
    any_sell = any(bool((s.get("action") or {}).get("queued_sells")) for s in strategies.values())
    any_hold = any(bool(s.get("held_stocks")) for s in strategies.values())

    if any_buy:
        badge_text = "冰点买入触发"
        badge_bg, badge_fg = COLOR_ALERT_BG, COLOR_ALERT_TX
    elif any_sell:
        badge_text = "卖出信号触发"
        badge_bg, badge_fg = "#FBF4E6", COLOR_GOLD
    elif any_hold:
        badge_text = "个股持有中"
        badge_bg, badge_fg = COLOR_BADGE_BG, COLOR_BADGE_TX
    else:
        badge_text = "空窗期 · 防守ETF"
        badge_bg, badge_fg = COLOR_OK_BG, COLOR_OK_TX

    fig = plt.figure(figsize=(8.6, 10.2), facecolor=BG_PAGE)
    _draw_header(
        fig,
        "A股主板冰点狙击 · M3 / S14 每日战报",
        f"站上 MA20 宽度 {pct_b_100:.1f}%  ·  等权 {ew_ret:+.2f}%",
        latest_date,
        badge_text,
        badge_bg,
        badge_fg,
    )

    # Top card: 90-day MA20 breadth curve
    ax_b_bg = fig.add_axes([0.03, 0.505, 0.94, 0.36])
    ax_b_bg.set_axis_off()
    ax_b_bg.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.025", facecolor=BG_CARD, edgecolor=BORDER, linewidth=1.0))

    ax_b = fig.add_axes([0.085, 0.552, 0.845, 0.245])
    ax_b.set_facecolor(BG_CARD)

    hist = list(breadth.get("history") or [])[-90:]
    b_dates = _parse_dates([str(row[0]) for row in hist])
    b_vals = [float(row[1]) * 100.0 for row in hist]

    ax_b.axhspan(0.0, buy_th, color="#F7E4E1", alpha=0.65, zorder=1)
    ax_b.axhspan(harvest_th, 100.0, color="#E2EFE8", alpha=0.6, zorder=1)
    ax_b.axhline(buy_th, color=COLOR_UP, linestyle="--", linewidth=1.0, zorder=2)
    ax_b.axhline(harvest_th, color=COLOR_DOWN, linestyle="--", linewidth=1.0, zorder=2)

    if b_dates:
        ax_b.plot(b_dates, b_vals, color=COLOR_NAVY, linewidth=2.1, zorder=3)
        ax_b.scatter([b_dates[-1]], [b_vals[-1]], color=COLOR_UP if b_vals[-1] <= buy_th else COLOR_NAVY, s=46, zorder=5, edgecolor="#FFFFFF", linewidth=1.4)
        # Annotation pill slightly inside right edge
        y_ann = b_vals[-1] - 11.5 if b_vals[-1] > 78 else b_vals[-1] + 9.5
        ax_b.annotate(
            f"今日 {b_vals[-1]:.1f}%\n等权 {ew_ret:+.2f}%",
            xy=(b_dates[-1], b_vals[-1]),
            xytext=(b_dates[max(0, len(b_dates) - 18)], max(6.0, min(92.0, y_ann))),
            fontsize=8.6,
            fontweight="bold",
            color=COLOR_NAVY,
            ha="center",
            va="center",
            bbox={"boxstyle": "round,pad=0.32", "facecolor": "#FCFBF8", "edgecolor": COLOR_NAVY, "linewidth": 0.9},
            arrowprops={"arrowstyle": "-", "color": COLOR_NAVY, "linewidth": 0.8},
            zorder=6,
        )
        ax_b.text(
            b_dates[1],
            buy_th - 3.5,
            f"冰点买入区 ≤{buy_th:.0f}%",
            fontsize=7.9,
            color=COLOR_UP,
            fontweight="bold",
            va="top",
            bbox={"facecolor": "#FFFFFF", "alpha": 0.80, "edgecolor": "none", "pad": 1.2},
            zorder=4,
        )
        ax_b.text(
            b_dates[1],
            harvest_th + 3.5,
            f"修复收割区 ≥{harvest_th:.0f}%",
            fontsize=7.9,
            color=COLOR_DOWN,
            fontweight="bold",
            va="bottom",
            bbox={"facecolor": "#FFFFFF", "alpha": 0.80, "edgecolor": "none", "pad": 1.2},
            zorder=4,
        )

    ax_b.set_ylim(0, 100)
    ax_b.set_ylabel("占比 (%)", fontsize=8.6, color=TEXT_MUTED)
    ax_b.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=7))
    ax_b.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax_b.tick_params(axis="both", labelsize=8.4, colors=TEXT_MUTED)
    ax_b.grid(axis="x", linestyle=":", linewidth=0.6, color="#E8E3D7", zorder=1)
    for spine in ("top", "right"):
        ax_b.spines[spine].set_visible(False)
    ax_b.spines["left"].set_color(BORDER)
    ax_b.spines["bottom"].set_color(BORDER)

    ax_b_bg.text(0.03, 0.915, "一、近 90 个交易日全主板站上 MA20 宽度走势", fontsize=11.5, fontweight="bold", color=TEXT_DARK, va="center")
    ax_b_bg.text(0.97, 0.915, f"距冰点线 {pct_b_100 - buy_th:+.1f}pp", fontsize=8.9, color=TEXT_MUTED, va="center", ha="right")

    # Bottom card: 9 strategies daily returns & NAV
    ax_s_bg = fig.add_axes([0.03, 0.048, 0.94, 0.437])
    ax_s_bg.set_axis_off()
    ax_s_bg.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.025", facecolor=BG_CARD, edgecolor=BORDER, linewidth=1.0))

    ax_s = fig.add_axes([0.315, 0.095, 0.435, 0.325])
    ax_s.set_facecolor(BG_CARD)

    rows: list[tuple[str, float, float, bool]] = []
    for sid, sdata in strategies.items():
        lbl = M3_SHORT_LABELS.get(sid, str(sdata.get("title", sid))[:16])
        dr_pct = float(sdata.get("latest_daily_return") or 0.0) * 100.0
        nav = float(sdata.get("latest_nav") or 1.0)
        is_rec = sid in ("S14_10K_CB70_G30", "S14_5K_CB70_G30")
        rows.append((lbl, dr_pct, nav, is_rec))

    rows.sort(key=lambda x: x[1], reverse=True)
    y_pos = list(range(len(rows)))[::-1]
    labels = [r[0] for r in rows]
    vals = [r[1] for r in rows]
    navs = [r[2] for r in rows]
    recs = [r[3] for r in rows]
    colors = [_ret_color(v) for v in vals]

    ax_s.barh(y_pos, vals, height=0.60, color=colors, edgecolor="none", alpha=0.9, zorder=3)
    ax_s.axvline(0.0, color="#D0C9B8", linewidth=1.0, zorder=2)
    ax_s.grid(axis="x", linestyle="--", linewidth=0.6, color="#E8E3D7", zorder=1)

    max_abs = max([abs(v) for v in vals] + [0.4])
    x_lim = max_abs * 1.45
    ax_s.set_xlim(-x_lim, x_lim)
    ax_s.set_yticks(y_pos)
    yt_labels = ax_s.set_yticklabels(labels, fontsize=9.2, color=TEXT_DARK)
    for t_obj, is_rec in zip(yt_labels, recs):
        if is_rec:
            t_obj.set_fontweight("bold")
            t_obj.set_color(COLOR_NAVY)
    ax_s.tick_params(axis="y", length=0, pad=8)
    ax_s.tick_params(axis="x", labelsize=8.4, colors=TEXT_MUTED)
    ax_s.set_xlabel("当日涨跌幅 (%)", fontsize=8.8, color=TEXT_MUTED, labelpad=4)
    for spine in ("top", "right", "left"):
        ax_s.spines[spine].set_visible(False)
    ax_s.spines["bottom"].set_color(BORDER)

    for y, v, nav, is_rec in zip(y_pos, vals, navs, recs):
        if v >= 0:
            ax_s.text(v + x_lim * 0.03, y, f"{v:+.2f}%", va="center", ha="left", fontsize=8.8, fontweight="bold", color=_ret_color(v))
        else:
            ax_s.text(v - x_lim * 0.03, y, f"{v:+.2f}%", va="center", ha="right", fontsize=8.8, fontweight="bold", color=_ret_color(v))
        suffix = " · 推荐" if is_rec else ""
        ax_s.text(
            1.02,
            y,
            f"净值 {nav:.4f}{suffix}",
            transform=ax_s.get_yaxis_transform(),
            va="center",
            ha="left",
            fontsize=8.6,
            fontweight="bold" if is_rec else "normal",
            color=COLOR_NAVY if is_rec else TEXT_MUTED,
        )

    ax_s_bg.text(0.03, 0.925, "二、M3 / S14 全 9 套策略当日涨跌与最新净值", fontsize=11.5, fontweight="bold", color=TEXT_DARK, va="center")
    ax_s_bg.text(0.97, 0.925, "★ 为小资金推荐组合", fontsize=8.6, color=COLOR_NAVY, va="center", ha="right")

    fig.text(
        0.5,
        0.022,
        "数据来源：沪深主板公开行情 · wangqiuquan.github.io/gv100-public/#m3（免VPN直连） · 仅作信号参考",
        fontsize=8.2,
        color=TEXT_MUTED,
        ha="center",
        va="center",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=160, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render PNG daily notification cards for ETF & M3 pushes.")
    parser.add_argument("--target", choices=("etf", "m3", "all"), default="all")
    parser.add_argument("--etf-snapshot", type=Path, default=GV100_SNAPSHOT_PATH)
    parser.add_argument("--m3-snapshot", type=Path, default=M3_SNAPSHOT_PATH)
    parser.add_argument("--etf-out", type=Path, default=ETF_CARD_PATH)
    parser.add_argument("--m3-out", type=Path, default=M3_CARD_PATH)
    args = parser.parse_args()

    if args.target in ("etf", "all"):
        etf_snap = json.loads(args.etf_snapshot.read_text(encoding="utf-8"))
        out = render_etf_daily_card(etf_snap, args.etf_out)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)

    if args.target in ("m3", "all"):
        m3_snap = json.loads(args.m3_snapshot.read_text(encoding="utf-8"))
        out = render_m3_daily_card(m3_snap, args.m3_out)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
