"""Render publication-grade Claude Editorial Paper PNG briefs for WeChat/Server酱 pushes.

Design system: Anthropic / Claude Warm Editorial Paper
  - Linen paper canvas : #F4F3EE
  - Cotton surface card: #FCFBF8
  - Terracotta accent  : #C96442
  - Ink primary        : #191815
  - A-share up/down    : cinnabar #B83A2D / pine #2D6A4F

Outputs (1296px wide @ 180 DPI, Retina mobile portrait):
  - public/data/charts/etf-daily-card.png  (成长100×价值100 + 实盘精选 7 套 + 可选 M3/S14 速览)
  - public/data/charts/m3-daily-card.png   (A股主板冰点狙击 M3 / S14 全 9 套)
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Circle, FancyBboxPatch, Rectangle

APP_ROOT = Path(__file__).resolve().parents[1]
GV100_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "gv100-snapshot.json"
M3_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "m3-snapshot.json"
M3_SIGNAL_PATH = APP_ROOT / "public" / "data" / "m3-signal.json"
P48_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "p48-snapshot.json"
P59_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "p59-snapshot.json"
P61_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "p61-snapshot.json"
P63_SNAPSHOT_PATH = APP_ROOT / "public" / "data" / "p63-snapshot.json"
CHARTS_DIR = APP_ROOT / "public" / "data" / "charts"
ETF_CARD_PATH = CHARTS_DIR / "etf-daily-card.png"
M3_CARD_PATH = CHARTS_DIR / "m3-daily-card.png"
P48_CARD_PATH = CHARTS_DIR / "p48-daily-card.png"
P59_CARD_PATH = CHARTS_DIR / "p59-daily-card.png"
P61_CARD_PATH = CHARTS_DIR / "p61-daily-card.png"
P63_CARD_PATH = CHARTS_DIR / "p63-daily-card.png"

# Canvas geometry (7.2 in * 180 DPI = 1296 px mobile Retina width)
FIG_W = 7.2
DPI = 180
MARGIN_X = 0.042
CONTENT_W = 1.0 - 2 * MARGIN_X

# Claude / Anthropic Warm Editorial Paper Palette
BG_PAGE = "#F4F3EE"
BG_CARD = "#FCFBF8"
BG_SUBTLE = "#F8F6F0"
BG_ACTION = "#FDF6F2"
BG_HOLD = "#F2F7F4"
BG_REC = "#FAF1E9"
BORDER = "#E3DDD0"
BORDER_STRONG = "#D6CEBF"
RULE_SOFT = "#ECE7DC"
ZERO_LINE = "#CEC7B6"

TEXT_DARK = "#191815"
TEXT_BODY = "#464239"
TEXT_MUTED = "#767063"
TEXT_FAINT = "#9A9385"

ACCENT = "#C96442"
ACCENT_DARK = "#A84E2F"
COLOR_UP = "#B83A2D"
COLOR_DOWN = "#2D6A4F"
COLOR_FLAT = "#9B9486"
COLOR_GOLD = "#9A5B1F"

PILL_ALERT_BG = "#FCECE9"
PILL_ALERT_BD = "#E3B6AE"
PILL_ALERT_TX = "#A63226"

PILL_WARN_BG = "#FAF2E3"
PILL_WARN_BD = "#E3CAA0"
PILL_WARN_TX = "#8F531B"

PILL_OK_BG = "#EAF3EE"
PILL_OK_BD = "#B8D4C5"
PILL_OK_TX = "#255B43"

PILL_NEUTRAL_BG = "#EFECE4"
PILL_NEUTRAL_TX = "#6A6457"

SERIF_CANDIDATES = (
    "Noto Serif CJK SC",
    "STZhongsong",
    "STSong",
    "Noto Serif CJK JP",
    "SimSun",
    "DejaVu Serif",
)
SERIF_DISPLAY_CANDIDATES = (
    "Noto Serif CJK SC",
    "STZhongsong",
    "STSong",
    "Noto Serif CJK JP",
    "SimSun",
    "DejaVu Serif",
)
SANS_CANDIDATES = (
    "Noto Sans SC",
    "Noto Sans CJK SC",
    "Microsoft YaHei",
    "PingFang SC",
    "WenQuanYi Zen Hei",
    "WenQuanYi Micro Hei",
    "SimHei",
    "Noto Sans CJK JP",
    "DejaVu Sans",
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
    "S14_5K_CB70_G30": "S14 5千1槽 · 70城30金",
    "S14_5K_CB50_G25_N25": "S14 5千1槽 · 50城25金25纳",
    "S14_10K_CASH": "S14 1万2槽 · 纯现金",
    "S14_10K_CB70_G30": "S14 1万2槽 · 70城30金",
    "S14_10K_CB50_G25_N25": "S14 1万2槽 · 50城25金25纳",
}

LINE_PALETTE = [
    "#C96442",  # R3 成长×价值 (terracotta)
    "#58518E",  # 50/50 季度 (editorial indigo)
    "#B83A2D",  # V3_3 (cinnabar)
    "#2D6A4F",  # B2_6 (pine)
    "#A86B2B",  # B2_5 (warm ochre)
    "#637079",  # REF25 (warm slate)
]

_ACTIVE_SERIF = "DejaVu Serif"
_ACTIVE_SERIF_DISPLAY = "DejaVu Serif"
_ACTIVE_SANS = "DejaVu Sans"


def _pick_font(available: set[str], candidates: tuple[str, ...], keywords: tuple[str, ...], fallback: str) -> str:
    for c in candidates:
        if c in available:
            return c
    for name in sorted(available):
        low = name.lower()
        if any(k in low for k in keywords):
            return name
    return fallback


def configure_editorial_fonts() -> tuple[str, str]:
    """Configure paired CJK editorial serif + humanist sans fonts."""
    global _ACTIVE_SERIF, _ACTIVE_SERIF_DISPLAY, _ACTIVE_SANS
    available = {f.name for f in fm.fontManager.ttflist}
    _ACTIVE_SERIF = _pick_font(
        available,
        SERIF_CANDIDATES,
        ("noto serif cjk", "noto serif sc", "zhongsong", "stsong", "simsun"),
        "DejaVu Serif",
    )
    _ACTIVE_SERIF_DISPLAY = _pick_font(
        available,
        SERIF_DISPLAY_CANDIDATES,
        ("noto serif cjk", "zhongsong", "stsong", "simsun"),
        _ACTIVE_SERIF,
    )
    _ACTIVE_SANS = _pick_font(
        available,
        SANS_CANDIDATES,
        ("noto sans sc", "noto sans cjk", "yahei", "pingfang", "wqy", "zen hei", "simhei"),
        "DejaVu Sans",
    )
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = [_ACTIVE_SANS, "DejaVu Sans"]
    plt.rcParams["font.serif"] = [_ACTIVE_SERIF, "DejaVu Serif"]
    plt.rcParams["axes.unicode_minus"] = False
    return _ACTIVE_SERIF, _ACTIVE_SANS


def configure_cjk_font() -> str:
    """Backward-compatible helper returning the active CJK body font name."""
    _, sans = configure_editorial_fonts()
    return sans


def _fp(
    *,
    serif: bool = False,
    display: bool = False,
    size: float = 9.5,
    weight: str = "normal",
) -> fm.FontProperties:
    if display:
        family = _ACTIVE_SERIF_DISPLAY
        # Heavy display faces already carry strong stroke weight.
        eff_weight = "normal" if "heavy" in family.lower() else weight
        return fm.FontProperties(family=family, size=size, weight=eff_weight)
    if serif:
        return fm.FontProperties(family=_ACTIVE_SERIF, size=size, weight=weight)
    return fm.FontProperties(family=_ACTIVE_SANS, size=size, weight=weight)


def _ret_color(val_pct: float) -> str:
    if val_pct > 0.005:
        return COLOR_UP
    if val_pct < -0.005:
        return COLOR_DOWN
    return COLOR_FLAT


def _fmt_w_pct(weight: float) -> str:
    pct_val = round(float(weight) * 100.0, 1)
    return f"{int(pct_val)}%" if pct_val.is_integer() else f"{pct_val:.1f}%"


def _clean_etf_name(name: str, code: str) -> str:
    clean = str(name or code).replace("ETF", "").replace("国泰", "").strip()
    if not clean:
        clean = code
    return clean


def _short_holding_label(weights: list[dict[str, Any]]) -> str:
    if not weights:
        return "空仓"
    parts = [_clean_etf_name(str(w.get("name") or ""), str(w.get("code") or "")) for w in weights[:2]]
    label = " · ".join(parts)
    if len(weights) > 2:
        label += f" +{len(weights) - 2}"
    return label


def _diff_weights(
    prev_weights: list[dict[str, Any]],
    curr_weights: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    prev_map: dict[str, tuple[str, float]] = {}
    for w in prev_weights:
        code = str(w.get("code") or w.get("symbol") or "")
        prev_map[code] = (_clean_etf_name(str(w.get("name") or ""), code), float(w.get("weight") or 0.0))

    curr_map: dict[str, tuple[str, float]] = {}
    for w in curr_weights:
        code = str(w.get("code") or w.get("symbol") or "")
        curr_map[code] = (_clean_etf_name(str(w.get("name") or ""), code), float(w.get("weight") or 0.0))

    actions: list[dict[str, Any]] = []
    for code in sorted(set(prev_map) | set(curr_map)):
        p_name, p_w = prev_map.get(code, ("", 0.0))
        c_name, c_w = curr_map.get(code, ("", 0.0))
        name = c_name or p_name or code
        diff = c_w - p_w
        if p_w > 1e-4 and c_w <= 1e-4:
            kind = "卖"
        elif c_w > 1e-4 and p_w <= 1e-4:
            kind = "买"
        elif diff < -1e-3:
            kind = "减"
        elif diff > 1e-3:
            kind = "加"
        else:
            kind = "持"
        actions.append({"kind": kind, "code": code, "name": name, "prev_w": p_w, "curr_w": c_w})

    order = {"卖": 0, "减": 1, "买": 2, "加": 3, "持": 4}
    actions.sort(key=lambda x: (order.get(x["kind"], 9), x["code"]))
    return actions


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
    dict_items = sorted(
        (x for x in sw_list if isinstance(x, dict)),
        key=lambda x: str(x.get("date") or ""),
        reverse=True,
    )
    for item in dict_items:
        t_code = str(item.get("target_code") or item.get("from_code") or "")
        t_name = _clean_etf_name(str(item.get("target") or item.get("from_label") or ""), t_code)
        if t_code and t_code != curr_code:
            return t_code, t_name
    if curr_side == "G":
        return str(eb.get("value_code") or "159263"), _clean_etf_name(str(eb.get("value_label") or "价值100"), "159263")
    if curr_side == "V":
        return str(eb.get("growth_code") or "159259"), _clean_etf_name(str(eb.get("growth_label") or "成长100"), "159259")
    return "", "原持仓"


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        out = float(val)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _extract_etf_action_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    meta = snapshot["meta"]
    latest_date = str(meta["latest_trade_date"])
    eb = snapshot["gv100"]["etf_basis"]
    live = eb["live_signal"]
    rebal = eb["rebalance_assistant"]
    focus_list: list[dict[str, Any]] = list(snapshot.get("focus_strategies") or [])

    items: list[dict[str, Any]] = []
    if live.get("signal_changed_today"):
        curr_side = str(live.get("current_side") or "")
        curr_code = str(live.get("current_code") or "")
        curr_name = _clean_etf_name(str(live.get("current_label") or ""), curr_code)
        prev_code, prev_name = _format_r3_prev_holding(eb, curr_side)
        items.append(
            {
                "id": "R3",
                "title": "R3 成长×价值轮动",
                "market": "A股 CN",
                "legs": [
                    {"kind": "卖", "code": prev_code, "name": prev_name, "prev_w": 1.0, "curr_w": 0.0},
                    {"kind": "买", "code": curr_code, "name": curr_name, "prev_w": 0.0, "curr_w": 1.0},
                ],
            }
        )

    a3_live = eb.get("a3_live_signal")
    if isinstance(a3_live, dict) and a3_live.get("signal_changed_today"):
        a3_side = str(a3_live.get("current_side") or "")
        a3_code = str(a3_live.get("current_code") or "")
        a3_name = _clean_etf_name(str(a3_live.get("current_label") or ""), a3_code)
        prev_code, prev_name = _format_r3_prev_holding(
            eb, a3_side, hist_key="A3_FAST_EXIT", curr_code_override=a3_code
        )
        items.append(
            {
                "id": "A3",
                "title": "A3 成长快退（正式）",
                "market": "A股 CN",
                "legs": [
                    {"kind": "卖", "code": prev_code, "name": prev_name, "prev_w": 1.0, "curr_w": 0.0},
                    {"kind": "买", "code": a3_code, "name": a3_name, "prev_w": 0.0, "curr_w": 1.0},
                ],
            }
        )

    for did, dkey, dtitle in (
        ("F5", "f5_live_signal", "F5 双刹车·金纳债（防守）"),
        ("F3", "f3_live_signal", "F3 双刹车·纯国内债金"),
    ):
        dlive = eb.get(dkey)
        if isinstance(dlive, dict) and dlive.get("signal_changed_today"):
            diffs = _diff_weights(
                list(dlive.get("previous_weights") or []),
                list(dlive.get("current_weights") or []),
            )
            active_legs = [d for d in diffs if d["kind"] != "持"]
            kept_legs = [d for d in diffs if d["kind"] == "持"]
            items.append(
                {
                    "id": did,
                    "title": dtitle,
                    "market": "A股 CN",
                    "legs": active_legs + kept_legs[:1],
                }
            )

    for rid, title, rb in (
        ("月50/50", "50/50 月度再平衡", rebal.get("monthly_5050") or {}),
        ("季50/50", "50/50 季度再平衡", rebal.get("quarterly_5050") or {}),
    ):
        if str(rb.get("next_rebal_date") or "") == latest_date:
            gw = float(rb.get("drifted_growth_weight") or 0.5)
            vw = float(rb.get("drifted_value_weight") or 0.5)
            if gw >= vw:
                legs = [
                    {"kind": "减", "code": "159259", "name": "成长100", "prev_w": gw, "curr_w": 0.5},
                    {"kind": "加", "code": "159263", "name": "价值100", "prev_w": vw, "curr_w": 0.5},
                ]
            else:
                legs = [
                    {"kind": "减", "code": "159263", "name": "价值100", "prev_w": vw, "curr_w": 0.5},
                    {"kind": "加", "code": "159259", "name": "成长100", "prev_w": gw, "curr_w": 0.5},
                ]
            items.append({"id": rid, "title": title, "market": "A股 CN", "legs": legs})

    for f in focus_list:
        if not f.get("changed_today"):
            continue
        fid = str(f.get("id", ""))
        mtype = str(f.get("market_type") or "CN")
        diffs = _diff_weights(list(f.get("previous_weights") or []), list(f.get("current_weights") or []))
        active_legs = [d for d in diffs if d["kind"] != "持"]
        kept_legs = [d for d in diffs if d["kind"] == "持"]
        items.append(
            {
                "id": fid,
                "title": FOCUS_SHORT_LABELS.get(fid, str(f.get("title", fid))[:12]),
                "market": "跨境 US+CN" if mtype == "US+CN" else "A股 CN",
                "legs": active_legs + kept_legs[:1],
            }
        )
    return items


def _rect_in(total_h: float, top_in: float, h_in: float, left: float = MARGIN_X, width: float = CONTENT_W) -> list[float]:
    return [left, (total_h - top_in - h_in) / total_h, width, h_in / total_h]


def _make_card_ax(
    fig: plt.Figure,
    total_h: float,
    top_in: float,
    h_in: float,
    *,
    facecolor: str = BG_CARD,
    edgecolor: str = BORDER,
    linewidth: float = 0.85,
    radius_in: float = 0.11,
    left_stripe_color: str | None = None,
    left_stripe_in: float = 0.052,
) -> plt.Axes:
    ax = fig.add_axes(_rect_in(total_h, top_in, h_in))
    ax.set_axis_off()
    card_w_in = FIG_W * CONTENT_W
    ax.set_xlim(0, card_w_in)
    ax.set_ylim(0, h_in)
    ax.add_patch(
        FancyBboxPatch(
            (0.0, 0.0),
            card_w_in,
            h_in,
            boxstyle=f"round,pad=0,rounding_size={radius_in}",
            facecolor=facecolor,
            edgecolor=edgecolor,
            linewidth=linewidth,
            clip_on=False,
        )
    )
    if left_stripe_color:
        ax.add_patch(
            FancyBboxPatch(
                (0.0, radius_in * 0.65),
                left_stripe_in,
                max(0.05, h_in - radius_in * 1.3),
                boxstyle=f"round,pad=0,rounding_size={left_stripe_in * 0.45}",
                facecolor=left_stripe_color,
                edgecolor="none",
            )
        )
    return ax


def _draw_pill_in(
    ax: plt.Axes,
    x_right: float,
    y_center: float,
    text: str,
    *,
    bg: str,
    fg: str,
    bd: str = "none",
    h: float = 0.24,
    fontsize: float = 8.0,
    min_w: float = 0.72,
    pad_x: float = 0.16,
    align: str = "right",
) -> float:
    # Approximate width in inches calibrated for CJK (~0.12in/char @ 8pt) + ASCII (~0.062in/char)
    est_chars = sum(1.0 if ord(ch) > 127 else 0.56 for ch in text)
    w = max(min_w, est_chars * (fontsize / 8.0) * 0.118 + pad_x * 2)
    if align == "right":
        x0 = x_right - w
    elif align == "center":
        x0 = x_right - w / 2
    else:
        x0 = x_right
    ax.add_patch(
        FancyBboxPatch(
            (x0, y_center - h / 2),
            w,
            h,
            boxstyle=f"round,pad=0,rounding_size={h * 0.45}",
            facecolor=bg,
            edgecolor=bd,
            linewidth=0.75 if bd != "none" else 0.0,
        )
    )
    ax.text(
        x0 + w / 2,
        y_center,
        text,
        fontproperties=_fp(size=fontsize, weight="bold"),
        color=fg,
        va="center",
        ha="center",
    )
    return w


def _draw_top_rule(fig: plt.Figure, total_h: float) -> None:
    rule_h_in = 0.055
    ax_r = fig.add_axes([0.0, (total_h - rule_h_in) / total_h, 1.0, rule_h_in / total_h])
    ax_r.set_axis_off()
    ax_r.set_xlim(0, 1)
    ax_r.set_ylim(0, 1)
    ax_r.add_patch(Rectangle((0, 0), 1, 1, facecolor=ACCENT, edgecolor="none"))


def _draw_masthead(
    fig: plt.Figure,
    total_h: float,
    top_in: float,
    h_in: float,
    *,
    kicker: str,
    title: str,
    subtitle: str,
    date_str: str,
    badge_text: str,
    badge_bg: str,
    badge_bd: str,
    badge_fg: str,
) -> None:
    ax = fig.add_axes(_rect_in(total_h, top_in, h_in))
    ax.set_axis_off()
    w = FIG_W * CONTENT_W
    ax.set_xlim(0, w)
    ax.set_ylim(0, h_in)

    # Kicker line
    ax.text(
        0.0,
        h_in - 0.16,
        kicker,
        fontproperties=_fp(size=7.4, weight="bold"),
        color=ACCENT,
        va="center",
        ha="left",
    )
    ax.text(
        w,
        h_in - 0.16,
        f"交易日  {date_str}",
        fontproperties=_fp(size=8.0, weight="bold"),
        color=TEXT_MUTED,
        va="center",
        ha="right",
    )

    # Thin kicker divider
    ax.plot([0.0, w], [h_in - 0.29, h_in - 0.29], color=RULE_SOFT, linewidth=0.9)

    # Serif display headline + subtitle
    ax.text(
        0.0,
        h_in - 0.60,
        title,
        fontproperties=_fp(display=True, size=20.0, weight="bold"),
        color=TEXT_DARK,
        va="center",
        ha="left",
    )
    ax.text(
        0.0,
        h_in - 0.90,
        subtitle,
        fontproperties=_fp(size=8.7),
        color=TEXT_MUTED,
        va="center",
        ha="left",
    )

    # Right status pill
    _draw_pill_in(
        ax,
        w,
        h_in - 0.62,
        badge_text,
        bg=badge_bg,
        bd=badge_bd,
        fg=badge_fg,
        h=0.31,
        fontsize=8.6,
        min_w=1.22,
        pad_x=0.18,
    )

    # Editorial double hairline bottom divider
    ax.plot([0.0, w], [0.055, 0.055], color=BORDER_STRONG, linewidth=1.1)
    ax.plot([0.0, w], [0.018, 0.018], color=BORDER, linewidth=0.55)


def _draw_colophon(fig: plt.Figure, total_h: float, top_in: float, h_in: float, text: str) -> None:
    ax = fig.add_axes(_rect_in(total_h, top_in, h_in))
    ax.set_axis_off()
    w = FIG_W * CONTENT_W
    ax.set_xlim(0, w)
    ax.set_ylim(0, h_in)
    ax.plot([0.0, w], [h_in - 0.06, h_in - 0.06], color=BORDER, linewidth=0.75)
    ax.text(
        w / 2,
        h_in * 0.40,
        text,
        fontproperties=_fp(size=7.4),
        color=TEXT_FAINT,
        ha="center",
        va="center",
    )


def _draw_kpi_strip(
    fig: plt.Figure,
    total_h: float,
    top_in: float,
    h_in: float,
    cards: list[tuple[str, str, str, str]],
) -> None:
    """Draw a 3-up cotton KPI card row: (label, big_value, value_color, foot_note)."""
    gap_in = 0.14
    card_w_total = FIG_W * CONTENT_W
    single_w_in = (card_w_total - gap_in * 2) / 3.0
    for i, (lbl, val, val_col, foot) in enumerate(cards):
        left_norm = MARGIN_X + i * (single_w_in + gap_in) / FIG_W
        w_norm = single_w_in / FIG_W
        ax = fig.add_axes(_rect_in(total_h, top_in, h_in, left=left_norm, width=w_norm))
        ax.set_axis_off()
        ax.set_xlim(0, single_w_in)
        ax.set_ylim(0, h_in)
        ax.add_patch(
            FancyBboxPatch(
                (0, 0),
                single_w_in,
                h_in,
                boxstyle="round,pad=0,rounding_size=0.095",
                facecolor=BG_CARD,
                edgecolor=BORDER,
                linewidth=0.85,
            )
        )
        # Subtle top accent tick
        ax.plot([0.16, 0.42], [h_in - 0.03, h_in - 0.03], color=ACCENT, linewidth=1.8, solid_capstyle="round")
        ax.text(
            0.16,
            h_in * 0.78,
            lbl,
            fontproperties=_fp(size=7.5, weight="bold"),
            color=TEXT_MUTED,
            va="center",
            ha="left",
        )
        ax.text(
            0.16,
            h_in * 0.46,
            val,
            fontproperties=_fp(serif=True, size=14.6, weight="bold"),
            color=val_col,
            va="center",
            ha="left",
        )
        ax.text(
            0.16,
            h_in * 0.18,
            foot,
            fontproperties=_fp(size=7.3),
            color=TEXT_FAINT,
            va="center",
            ha="left",
        )


def _draw_action_card(
    fig: plt.Figure,
    total_h: float,
    top_in: float,
    h_in: float,
    action_items: list[dict[str, Any]],
    hold_summary: str,
    *,
    discipline_note: str = "执行要点：先卖旧仓/超配释放资金，再按目标权重整手(A股100股=1手)贴近盘口限价买入；美股ETF于当晚开盘执行。",
) -> None:
    w = FIG_W * CONTENT_W
    if not action_items:
        ax = _make_card_ax(
            fig,
            total_h,
            top_in,
            h_in,
            facecolor=BG_HOLD,
            edgecolor=PILL_OK_BD,
            linewidth=0.9,
            left_stripe_color=COLOR_DOWN,
        )
        ax.text(
            0.22,
            h_in * 0.65,
            "今日全员持有 · 无需调仓",
            fontproperties=_fp(serif=True, size=11.5, weight="bold"),
            color=PILL_OK_TX,
            va="center",
            ha="left",
        )
        ax.text(
            0.22,
            h_in * 0.30,
            hold_summary,
            fontproperties=_fp(size=7.8),
            color=TEXT_BODY,
            va="center",
            ha="left",
        )
        _draw_pill_in(
            ax,
            w - 0.18,
            h_in * 0.64,
            "HOLD",
            bg=PILL_OK_BG,
            bd=PILL_OK_BD,
            fg=PILL_OK_TX,
            h=0.22,
            fontsize=7.3,
            min_w=0.62,
            pad_x=0.12,
        )
        return

    ax = _make_card_ax(
        fig,
        total_h,
        top_in,
        h_in,
        facecolor=BG_ACTION,
        edgecolor="#E4BEAD",
        linewidth=1.0,
        left_stripe_color=ACCENT,
        left_stripe_in=0.06,
    )
    y_top = h_in - 0.25
    ax.text(
        0.22,
        y_top,
        f"今日调仓指令（{len(action_items)} 套触发）",
        fontproperties=_fp(serif=True, size=11.6, weight="bold"),
        color=TEXT_DARK,
        va="center",
        ha="left",
    )
    _draw_pill_in(
        ax,
        w - 0.18,
        y_top,
        "09:30-10:00 限价执行",
        bg=PILL_ALERT_BG,
        bd=PILL_ALERT_BD,
        fg=PILL_ALERT_TX,
        h=0.23,
        fontsize=7.3,
        min_w=1.45,
        pad_x=0.12,
    )
    y_cur = y_top - 0.22
    ax.plot([0.20, w - 0.18], [y_cur, y_cur], color="#EBD6CB", linewidth=0.8)

    for idx, item in enumerate(action_items):
        y_row_title = y_cur - 0.18
        ax.text(
            0.22,
            y_row_title,
            item["title"],
            fontproperties=_fp(size=8.6, weight="bold"),
            color=TEXT_DARK,
            va="center",
            ha="left",
        )
        ax.text(
            w - 0.18,
            y_row_title,
            item["market"],
            fontproperties=_fp(size=7.2, weight="bold"),
            color=TEXT_MUTED,
            va="center",
            ha="right",
        )

        # Wrap legs 2 per line cleanly
        legs = item["legs"]
        y_leg = y_row_title - 0.24
        for chunk_i in range(0, len(legs), 2):
            pair = legs[chunk_i : chunk_i + 2]
            x_leg = 0.22
            for leg in pair:
                kind = leg["kind"]
                if kind in ("买", "加"):
                    k_bg, k_fg, k_bd = PILL_ALERT_BG, PILL_ALERT_TX, PILL_ALERT_BD
                elif kind in ("卖", "减"):
                    k_bg, k_fg, k_bd = PILL_OK_BG, PILL_OK_TX, PILL_OK_BD
                else:
                    k_bg, k_fg, k_bd = PILL_NEUTRAL_BG, PILL_NEUTRAL_TX, BORDER

                pw = _draw_pill_in(
                    ax,
                    x_leg,
                    y_leg,
                    kind,
                    bg=k_bg,
                    fg=k_fg,
                    bd=k_bd,
                    h=0.20,
                    fontsize=7.1,
                    min_w=0.28,
                    pad_x=0.06,
                    align="left",
                )
                if leg.get("display_text"):
                    full_leg_txt = str(leg["display_text"])
                else:
                    code_txt = leg["code"]
                    name_txt = leg["name"]
                    if code_txt and code_txt in name_txt:
                        lbl_txt = name_txt
                    elif code_txt:
                        lbl_txt = f"{name_txt} {code_txt}"
                    else:
                        lbl_txt = name_txt
                    w_txt = f"{_fmt_w_pct(leg['prev_w'])}→{_fmt_w_pct(leg['curr_w'])}" if kind != "持" else f"维持 {_fmt_w_pct(leg['curr_w'])}"
                    full_leg_txt = f"{lbl_txt}  {w_txt}"
                ax.text(
                    x_leg + pw + 0.06,
                    y_leg,
                    full_leg_txt,
                    fontproperties=_fp(size=7.9, weight="bold" if kind in ("买", "卖") else "normal"),
                    color=TEXT_DARK if kind != "持" else TEXT_MUTED,
                    va="center",
                    ha="left",
                )
                x_leg += (w - 0.36) / 2.0
            y_leg -= 0.25

        y_cur = y_leg + 0.08
        if idx < len(action_items) - 1:
            ax.plot([0.22, w - 0.18], [y_cur - 0.02, y_cur - 0.02], color="#EFE0D7", linewidth=0.65, linestyle="--")
            y_cur -= 0.06

    ax.plot([0.20, w - 0.18], [0.30, 0.30], color="#EBD6CB", linewidth=0.7)
    ax.text(
        0.22,
        0.15,
        discipline_note,
        fontproperties=_fp(size=6.9),
        color=TEXT_MUTED,
        va="center",
        ha="left",
    )


def _calc_action_card_height(action_items: list[dict[str, Any]]) -> float:
    if not action_items:
        return 0.78
    h = 0.25 + 0.22 + 0.36  # header + divider + bottom discipline note
    for idx, item in enumerate(action_items):
        leg_rows = max(1, (len(item["legs"]) + 1) // 2)
        h += 0.18 + 0.24 + (leg_rows - 1) * 0.25 + 0.18
        if idx < len(action_items) - 1:
            h += 0.06
    return h


def _parse_dates(date_strs: list[str]) -> list[datetime]:
    return [datetime.strptime(s, "%Y-%m-%d") for s in date_strs]


def _rebase_curve(points: list[tuple[str, float]], lookback: int = 60) -> tuple[list[datetime], list[float]]:
    sliced = points[-lookback:] if len(points) > lookback else points
    if not sliced:
        return [], []
    base = float(sliced[0][1]) or 1.0
    return _parse_dates([d for d, _ in sliced]), [(float(v) / base - 1.0) * 100.0 for _, v in sliced]


def render_etf_daily_card(
    snapshot: dict[str, Any],
    out_path: Path = ETF_CARD_PATH,
    *,
    m3_signal: dict[str, Any] | None = None,
) -> Path:
    """Generate the Claude Editorial Paper portrait brief for GV100 (3) + Focus (7) + optional M3 strip."""
    configure_editorial_fonts()
    meta = snapshot["meta"]
    latest_date = str(meta["latest_trade_date"])
    eb = snapshot["gv100"]["etf_basis"]
    live = eb["live_signal"]
    sret = eb["strategy_returns"]
    rebal = eb["rebalance_assistant"]
    focus_list: list[dict[str, Any]] = list(snapshot.get("focus_strategies") or [])

    r3_changed = bool(live.get("signal_changed_today"))
    r3_code = str(live.get("current_code") or "")
    r3_label = _clean_etf_name(str(live.get("current_label") or ""), r3_code)
    r3_next_chk = str(live.get("next_check_date") or "")
    m_next = str((rebal.get("monthly_5050") or {}).get("next_rebal_date") or "")
    q_next = str((rebal.get("quarterly_5050") or {}).get("next_rebal_date") or "")

    action_items = _extract_etf_action_items(snapshot)
    rebal_due = m_next == latest_date or q_next == latest_date

    if action_items:
        badge_text = f"触发 {len(action_items)} 项调仓"
        badge_bg, badge_bd, badge_fg = PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    elif rebal_due:
        badge_text = "50/50 再平衡日"
        badge_bg, badge_bd, badge_fg = PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    else:
        badge_text = "全员持有 · 无换仓"
        badge_bg, badge_bd, badge_fg = PILL_OK_BG, PILL_OK_BD, PILL_OK_TX

    # Collect 10 to 13 strategies (including formal A3 and upgraded F5 / F3 when present)
    a3_live = eb.get("a3_live_signal")
    a3_ret = sret.get("A3_FAST_EXIT")
    has_a3 = isinstance(a3_live, dict) and isinstance(a3_ret, dict)
    f5_live = eb.get("f5_live_signal")
    f5_ret = sret.get("F5_DYN_DEFENSE")
    has_f5 = isinstance(f5_live, dict) and isinstance(f5_ret, dict)
    f3_live = eb.get("f3_live_signal")
    f3_ret = sret.get("F3_CN_BG")
    has_f3 = isinstance(f3_live, dict) and isinstance(f3_ret, dict)
    rows: list[tuple[str, float, str, bool]] = [
        ("GV100 · R3 轮动", _safe_float(sret["R3_REGRESS_MOM"].get("d1")) * 100.0, r3_label, r3_changed),
        *(
            [
                (
                    "GV100 · A3 成长快退",
                    _safe_float(a3_ret.get("d1")) * 100.0,
                    _clean_etf_name(str(a3_live.get("current_label") or ""), str(a3_live.get("current_code") or "")),
                    bool(a3_live.get("signal_changed_today")),
                )
            ]
            if has_a3 and isinstance(a3_live, dict) and isinstance(a3_ret, dict)
            else []
        ),
        *(
            [
                (
                    "GV100 · F5 金纳债防守",
                    _safe_float(f5_ret.get("d1")) * 100.0,
                    _short_holding_label(list(f5_live.get("current_weights") or [])),
                    bool(f5_live.get("signal_changed_today")),
                )
            ]
            if has_f5 and isinstance(f5_live, dict) and isinstance(f5_ret, dict)
            else []
        ),
        *(
            [
                (
                    "GV100 · F3 纯国内债金",
                    _safe_float(f3_ret.get("d1")) * 100.0,
                    _short_holding_label(list(f3_live.get("current_weights") or [])),
                    bool(f3_live.get("signal_changed_today")),
                )
            ]
            if has_f3 and isinstance(f3_live, dict) and isinstance(f3_ret, dict)
            else []
        ),
        ("GV100 · 50/50 月度", _safe_float(sret["B_5050_M"].get("d1")) * 100.0, "成长 · 价值", m_next == latest_date),
        ("GV100 · 50/50 季度", _safe_float(sret["B_5050_Q"].get("d1")) * 100.0, "成长 · 价值", q_next == latest_date),
    ]
    for f in focus_list:
        fid = str(f.get("id", ""))
        label = FOCUS_SHORT_LABELS.get(fid, str(f.get("title", fid))[:12])
        d1_pct = _safe_float(f.get("latest_daily_return")) * 100.0
        holding = _short_holding_label(list(f.get("current_weights") or []))
        rows.append((label, d1_pct, holding, bool(f.get("changed_today"))))
    rows.sort(key=lambda x: x[1], reverse=True)

    # Calculate exact vertical band layout in inches
    has_m3 = isinstance(m3_signal, dict) and bool(m3_signal.get("latest_trade_date"))
    pad_top = 0.22
    h_mast = 1.10
    gap = 0.16
    h_action = _calc_action_card_height(action_items)
    h_kpi = 0.96
    h_ledger = 0.92 + len(rows) * 0.30
    h_curve = 3.00
    h_m3 = 1.18 if has_m3 else 0.0
    h_footer = 0.42

    y_mast = pad_top
    y_action = y_mast + h_mast + gap
    y_kpi = y_action + h_action + gap
    y_ledger = y_kpi + h_kpi + gap
    y_curve = y_ledger + h_ledger + gap
    y_m3 = y_curve + h_curve + (gap if has_m3 else 0.0)
    y_footer = y_m3 + h_m3 + 0.14
    total_h = y_footer + h_footer

    fig = plt.figure(figsize=(FIG_W, total_h), facecolor=BG_PAGE)
    _draw_top_rule(fig, total_h)

    sub_txt = "成长100 × 价值100 · 实盘精选 7 套"
    if has_m3:
        sub_txt += " · 主板冰点 M3 速览"
    _draw_masthead(
        fig,
        total_h,
        y_mast,
        h_mast,
        kicker="DAILY PORTFOLIO DISPATCH  ·  GV100 & FOCUS",
        title="今日策略简报",
        subtitle=sub_txt,
        date_str=latest_date,
        badge_text=badge_text,
        badge_bg=badge_bg,
        badge_bd=badge_bd,
        badge_fg=badge_fg,
    )

    hold_note = f"R3 持有 {r3_label} ({r3_code}) · 下次评估 {r3_next_chk} · 50/50 下次再平衡 {m_next}"
    _draw_action_card(fig, total_h, y_action, h_action, action_items, hold_note)

    # 3-up KPI strip
    top_row = rows[0]
    g_score = float(live["growth_25d"]["score"])
    v_score = float(live["value_25d"]["score"])
    g_disp = 0.0 if abs(g_score) < 0.005 else g_score
    v_disp = 0.0 if abs(v_score) < 0.005 else v_score
    if has_m3 and m3_signal is not None:
        m3_br = m3_signal.get("breadth") or {}
        m3_pct = float(m3_br.get("pct_above_ma20_100") or 0.0)
        m3_has_act = bool(m3_signal.get("has_trade_action"))
        kpi_3 = (
            "主板 M3 宽度",
            f"{m3_pct:.1f}%",
            COLOR_UP if m3_pct <= 12.0 else (ACCENT if m3_has_act else COLOR_DOWN),
            "触发冰点/买卖信号" if m3_has_act else "空窗期 · 持有防守ETF",
        )
    else:
        avg_d1 = sum(r[1] for r in rows) / max(1, len(rows))
        up_cnt = sum(1 for r in rows if r[1] > 0.005)
        dn_cnt = sum(1 for r in rows if r[1] < -0.005)
        kpi_3 = (
            f"{len(rows)} 套策略日均",
            f"{avg_d1:+.2f}%",
            _ret_color(avg_d1),
            f"上涨 {up_cnt} 套 · 下跌 {dn_cnt} 套",
        )

    _draw_kpi_strip(
        fig,
        total_h,
        y_kpi,
        h_kpi,
        [
            ("今日领涨策略", f"{top_row[1]:+.2f}%", _ret_color(top_row[1]), top_row[0]),
            ("R3 回归动量", r3_label, ACCENT, f"成长 {g_disp:.2f} vs 价值 {v_disp:.2f}"),
            kpi_3,
        ],
    )

    # Band 4: Editorial 10-strategy ranked ledger (strict 3-column layout, zero overlap)
    card_w = FIG_W * CONTENT_W
    ax_l = _make_card_ax(fig, total_h, y_ledger, h_ledger)
    ax_l.text(0.22, h_ledger - 0.25, "一、今日策略表现排行", fontproperties=_fp(serif=True, size=11.4, weight="bold"), color=TEXT_DARK, va="center")
    ax_l.text(card_w - 0.22, h_ledger - 0.25, "红涨绿跌 · 右侧为当前持仓", fontproperties=_fp(size=7.6), color=TEXT_MUTED, va="center", ha="right")

    # Table header row
    y_hdr = h_ledger - 0.56
    ax_l.plot([0.20, card_w - 0.20], [y_hdr + 0.12, y_hdr + 0.12], color=BORDER, linewidth=0.8)
    ax_l.text(0.26, y_hdr, "策略名称", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center")
    ax_l.text(card_w * 0.515, y_hdr, "当日涨跌", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="center")
    ax_l.text(card_w - 0.22, y_hdr, "当前持仓", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_l.plot([0.20, card_w - 0.20], [y_hdr - 0.12, y_hdr - 0.12], color=RULE_SOFT, linewidth=0.75)

    # Embedded center diverging bar lane aligned precisely with row centers
    row_top_in = 0.72
    row_bot_in = 0.20
    row_area_in = h_ledger - row_top_in - row_bot_in
    n_rows = len(rows)
    row_h_in = row_area_in / max(1, n_rows)

    lane_left = MARGIN_X + CONTENT_W * 0.345
    lane_w = CONTENT_W * 0.340
    ax_bar = fig.add_axes(_rect_in(total_h, y_ledger + row_top_in, row_area_in, left=lane_left, width=lane_w))
    ax_bar.set_facecolor("none")
    ax_bar.set_axis_off()
    finite_abs = [abs(r[1]) for r in rows if math.isfinite(r[1])]
    max_abs = max(finite_abs + [1.0])
    x_lim = max_abs * 1.56
    ax_bar.set_xlim(-x_lim, x_lim)
    ax_bar.set_ylim(0, n_rows)
    ax_bar.plot([0, 0], [0.12, n_rows - 0.12], color=ZERO_LINE, linewidth=0.85, linestyle="-", zorder=2)

    for idx, (lbl, val, holding, is_sw) in enumerate(rows):
        y_center_in = h_ledger - row_top_in - (idx + 0.5) * row_h_in
        if is_sw:
            ax_l.add_patch(
                Rectangle(
                    (0.14, y_center_in - row_h_in * 0.44),
                    card_w - 0.28,
                    row_h_in * 0.88,
                    facecolor="#FDF5F0",
                    edgecolor="none",
                    zorder=0,
                )
            )
        # Hairline row divider
        if idx < n_rows - 1:
            ax_l.plot(
                [0.22, card_w - 0.22],
                [y_center_in - row_h_in * 0.5, y_center_in - row_h_in * 0.5],
                color=RULE_SOFT,
                linewidth=0.6,
            )
        # Left column: dot + strategy label
        dot_col = ACCENT if is_sw else BORDER_STRONG
        ax_l.add_patch(Circle((0.28, y_center_in), radius=0.032 if is_sw else 0.024, facecolor=dot_col, edgecolor="none"))
        ax_l.text(
            0.36,
            y_center_in,
            lbl,
            fontproperties=_fp(size=8.3, weight="bold" if is_sw else "normal"),
            color=TEXT_DARK if is_sw else TEXT_BODY,
            va="center",
            ha="left",
        )

        # Center bar + value label
        y_bar = n_rows - 0.5 - idx
        b_col = _ret_color(val)
        bar_val = val if abs(val) >= 0.02 else (0.04 if val >= 0 else -0.04)
        ax_bar.barh([y_bar], [bar_val], height=0.50, color=b_col, alpha=0.88, edgecolor="none", zorder=3)
        if val >= 0:
            ax_bar.text(
                max(bar_val, 0.0) + x_lim * 0.045,
                y_bar,
                f"{val:+.2f}%",
                fontproperties=_fp(size=7.9, weight="bold"),
                color=b_col,
                va="center",
                ha="left",
            )
        else:
            ax_bar.text(
                min(bar_val, 0.0) - x_lim * 0.045,
                y_bar,
                f"{val:+.2f}%",
                fontproperties=_fp(size=7.9, weight="bold"),
                color=b_col,
                va="center",
                ha="right",
            )

        # Right column: optional 换仓 pill + holding text
        if is_sw:
            pw = _draw_pill_in(
                ax_l,
                card_w - 0.22,
                y_center_in,
                "换仓",
                bg=PILL_ALERT_BG,
                bd=PILL_ALERT_BD,
                fg=PILL_ALERT_TX,
                h=0.18,
                fontsize=6.5,
                min_w=0.38,
                pad_x=0.06,
            )
            ax_l.text(
                card_w - 0.22 - pw - 0.07,
                y_center_in,
                holding,
                fontproperties=_fp(size=7.7, weight="bold"),
                color=TEXT_DARK,
                va="center",
                ha="right",
            )
        else:
            ax_l.text(
                card_w - 0.22,
                y_center_in,
                holding,
                fontproperties=_fp(size=7.7),
                color=TEXT_MUTED,
                va="center",
                ha="right",
            )

    # Band 5: 60-trading-day rebased curve card (legend above plot, labels in clean right gutter)
    ax_c = _make_card_ax(fig, total_h, y_curve, h_curve)
    ax_c.text(0.22, h_curve - 0.25, "二、近 60 交易日相对走势", fontproperties=_fp(serif=True, size=11.4, weight="bold"), color=TEXT_DARK, va="center")
    ax_c.text(card_w - 0.22, h_curve - 0.25, "起点归零 · 6 条核心策略", fontproperties=_fp(size=7.6), color=TEXT_MUTED, va="center", ha="right")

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

    # Draw clean horizontal legend strip ABOVE chart axes (zero overlap with lines)
    y_leg = h_curve - 0.56
    legend_handles = [Line2D([0], [0], color=col, lw=2.0, label=nm) for nm, _, col in series_specs]
    ax_c.legend(
        handles=legend_handles,
        loc="center left",
        bbox_to_anchor=(0.025, y_leg / h_curve),
        ncol=6,
        frameon=False,
        prop=_fp(size=6.8),
        handlelength=1.1,
        handletextpad=0.45,
        columnspacing=0.95,
    )

    ax_line = fig.add_axes(
        _rect_in(
            total_h,
            y_curve + 0.72,
            h_curve - 1.08,
            left=MARGIN_X + CONTENT_W * 0.082,
            width=CONTENT_W * 0.650,
        )
    )
    ax_line.set_facecolor(BG_CARD)

    all_y: list[float] = []
    endpoints: list[tuple[float, str, str]] = []
    for name, pts, color in series_specs:
        dts, rets = _rebase_curve(pts, lookback=60)
        if not dts:
            continue
        ax_line.plot(dts, rets, color=color, linewidth=1.85, alpha=0.93, zorder=3)
        ax_line.scatter([dts[-1]], [rets[-1]], color=color, s=22, edgecolor=BG_CARD, linewidth=0.8, zorder=4)
        all_y.extend(rets)
        endpoints.append((rets[-1], name, color))

    ax_line.axhline(0.0, color=ZERO_LINE, linewidth=0.85, linestyle="--", zorder=2)
    ax_line.grid(axis="y", linestyle=":", linewidth=0.65, color=RULE_SOFT, zorder=1)
    ax_line.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
    ax_line.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax_line.tick_params(axis="both", labelsize=7.3, colors=TEXT_MUTED)
    for tl in ax_line.get_xticklabels() + ax_line.get_yticklabels():
        tl.set_fontproperties(_fp(size=7.3))
    ax_line.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:+.0f}%" if abs(v) >= 0.05 else "0%"))
    for spine in ("top", "right"):
        ax_line.spines[spine].set_visible(False)
    ax_line.spines["left"].set_color(BORDER)
    ax_line.spines["bottom"].set_color(BORDER)

    finite_y = [v for v in all_y if math.isfinite(v)]
    if finite_y:
        ymin, ymax = min(finite_y), max(finite_y)
        pad = max(1.6, (ymax - ymin) * 0.14)
        ax_line.set_ylim(ymin - pad, ymax + pad)
        y_lo = ymin - pad * 0.85
        y_hi = ymax + pad * 0.85
        valid_eps = [(val, nm, col) for val, nm, col in endpoints if math.isfinite(val)]
        valid_eps.sort(key=lambda t: t[0])
        min_gap = (ymax - ymin + 2 * pad) * 0.12
        if len(valid_eps) > 1:
            min_gap = min(min_gap, (y_hi - y_lo) / (len(valid_eps) - 1))
        placed_y = [max(y_lo, min(y_hi, val)) for val, _, _ in valid_eps]
        # Pass 1: bottom-up spread
        for i in range(1, len(placed_y)):
            if placed_y[i] - placed_y[i - 1] < min_gap:
                placed_y[i] = placed_y[i - 1] + min_gap
        # Pass 2: top-down pull back inside [y_lo, y_hi]
        if placed_y:
            placed_y[-1] = min(placed_y[-1], y_hi)
            for i in range(len(placed_y) - 2, -1, -1):
                if placed_y[i + 1] - placed_y[i] < min_gap:
                    placed_y[i] = placed_y[i + 1] - min_gap
            if placed_y[0] < y_lo:
                placed_y[0] = y_lo
                for i in range(1, len(placed_y)):
                    if placed_y[i] - placed_y[i - 1] < min_gap:
                        placed_y[i] = min(y_hi, placed_y[i - 1] + min_gap)
        for y_lbl, (val, nm, col) in zip(placed_y, valid_eps, strict=True):
            ax_line.text(
                1.028,
                y_lbl,
                f"{nm}  {val:+.1f}%",
                transform=ax_line.get_yaxis_transform(),
                va="center",
                ha="left",
                fontproperties=_fp(size=7.1, weight="bold"),
                color=col,
                clip_on=False,
            )

    # Band 6: Optional M3 / S14 Breadth Thermometer Strip
    if has_m3 and m3_signal is not None:
        ax_m = _make_card_ax(fig, total_h, y_m3, h_m3)
        br = m3_signal.get("breadth") or {}
        pct_b = max(0.0, min(100.0, float(br.get("pct_above_ma20_100") or 0.0)))
        buy_th = float(br.get("buy_threshold_100") or 12.0)
        harv_th = float(br.get("harvest_threshold_100") or 60.0)
        m3_has_act = bool(m3_signal.get("has_trade_action"))
        m3_lbl = str(m3_signal.get("action_label") or "空窗期")
        m3_dt = str(m3_signal.get("latest_trade_date") or "")

        ax_m.text(0.22, h_m3 - 0.24, "三、主板冰点狙击 M3 / S14 温度计", fontproperties=_fp(serif=True, size=10.6, weight="bold"), color=TEXT_DARK, va="center")
        _draw_pill_in(
            ax_m,
            card_w - 0.22,
            h_m3 - 0.24,
            m3_lbl,
            bg=PILL_ALERT_BG if m3_has_act else PILL_OK_BG,
            bd=PILL_ALERT_BD if m3_has_act else PILL_OK_BD,
            fg=PILL_ALERT_TX if m3_has_act else PILL_OK_TX,
            h=0.22,
            fontsize=7.1,
            min_w=1.18,
            pad_x=0.12,
        )

        # Horizontal thermometer bar
        bar_x0 = 0.24
        bar_w_in = card_w - 0.48
        bar_y = 0.50
        bar_h = 0.16
        ax_m.add_patch(Rectangle((bar_x0, bar_y), bar_w_in * (buy_th / 100.0), bar_h, facecolor="#F3D6D1", edgecolor="none"))
        ax_m.add_patch(Rectangle((bar_x0 + bar_w_in * (buy_th / 100.0), bar_y), bar_w_in * ((harv_th - buy_th) / 100.0), bar_h, facecolor="#ECE8DE", edgecolor="none"))
        ax_m.add_patch(Rectangle((bar_x0 + bar_w_in * (harv_th / 100.0), bar_y), bar_w_in * ((100.0 - harv_th) / 100.0), bar_h, facecolor="#D7EAE0", edgecolor="none"))
        ax_m.add_patch(Rectangle((bar_x0, bar_y), bar_w_in, bar_h, facecolor="none", edgecolor=BORDER_STRONG, linewidth=0.75))

        for th, lbl_t, col_t in ((buy_th, f"冰点 {buy_th:.0f}%", COLOR_UP), (harv_th, f"收割 {harv_th:.0f}%", COLOR_DOWN)):
            tx = bar_x0 + bar_w_in * (th / 100.0)
            ax_m.plot([tx, tx], [bar_y - 0.03, bar_y + bar_h + 0.03], color=col_t, linewidth=1.0)
            ax_m.text(tx, bar_y - 0.09, lbl_t, fontproperties=_fp(size=6.6, weight="bold"), color=col_t, ha="center", va="center")

        mx = bar_x0 + bar_w_in * (pct_b / 100.0)
        ax_m.plot([mx, mx], [bar_y - 0.03, bar_y + bar_h + 0.06], color=ACCENT, linewidth=2.0, zorder=5)
        ax_m.add_patch(Circle((mx, bar_y + bar_h / 2), radius=0.055, facecolor=ACCENT, edgecolor=BG_CARD, linewidth=1.1, zorder=6))
        ax_m.text(
            max(bar_x0 + 0.35, min(bar_x0 + bar_w_in - 0.35, mx)),
            bar_y + bar_h + 0.13,
            f"MA20宽度 {pct_b:.1f}%",
            fontproperties=_fp(size=6.9, weight="bold"),
            color=ACCENT_DARK,
            ha="center",
            va="center",
        )

        # Bottom compact lot summary
        t10 = m3_signal.get("small_capital_10k")
        t5 = m3_signal.get("small_capital_5k")
        parts: list[str] = []
        if isinstance(t10, dict):
            lots10 = " / ".join(f"{e['code']} {int(_safe_float(e.get('lots')))}手" for e in (t10.get("idle_etf_lots") or []) if _safe_float(e.get("lots")) > 0)
            if lots10:
                parts.append(f"1万2槽推荐：{lots10}")
        if isinstance(t5, dict):
            lots5 = " / ".join(f"{e['code']} {int(_safe_float(e.get('lots')))}手" for e in (t5.get("idle_etf_lots") or []) if _safe_float(e.get("lots")) > 0)
            if lots5:
                parts.append(f"5千1槽推荐：{lots5}")
        foot_m3 = "  ·  ".join(parts) if parts else f"数据日 {m3_dt} · 详情见主板狙击看板"
        ax_m.text(0.24, 0.16, foot_m3, fontproperties=_fp(size=7.3), color=TEXT_BODY, va="center", ha="left")
        ax_m.text(card_w - 0.22, 0.16, f"数据日 {m3_dt}", fontproperties=_fp(size=6.9), color=TEXT_FAINT, va="center", ha="right")

    _draw_colophon(
        fig,
        total_h,
        y_footer,
        h_footer,
        "GV100 RESEARCH BRIEF  ·  wangqiuquan.github.io/gv100-public  ·  免VPN直连 · 仅作信号参考",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=DPI, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


def _extract_m3_action_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    items: list[dict[str, Any]] = []
    for sid in ("M3_BOND70_GOLD30", "S14_10K_CB70_G30", "S14_5K_CB70_G30"):
        s = strategies.get(sid)
        if not s:
            continue
        act = s.get("action") or {}
        buys = list(act.get("queued_buys") or [])
        sells = list(act.get("queued_sells") or [])
        if not buys and not sells:
            continue
        legs: list[dict[str, Any]] = []
        for q in sells[:4]:
            sym = str(q.get("symbol") or "")
            code = sym[-6:]
            nm = str(q.get("name") or sym)
            legs.append({"kind": "卖", "code": code, "name": nm, "prev_w": 1.0, "curr_w": 0.0, "display_text": f"{nm} {code} · 卖出清仓"})
        for q in buys[:4]:
            sym = str(q.get("symbol") or "")
            code = sym[-6:]
            nm = str(q.get("name") or sym)
            cl = float(q.get("close") or 0.0)
            legs.append({"kind": "买", "code": code, "name": nm, "prev_w": 0.0, "curr_w": 1.0, "display_text": f"{nm} {code} · 收 ¥{cl:.2f}"})
        items.append({"id": sid, "title": M3_SHORT_LABELS.get(sid, sid), "market": "次日开盘", "legs": legs})
    return items


def render_m3_daily_card(snapshot: dict[str, Any], out_path: Path = M3_CARD_PATH) -> Path:
    """Generate the Claude Editorial Paper portrait brief for M3 / S14 (9 strategies)."""
    configure_editorial_fonts()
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
        badge_bg, badge_bd, badge_fg = PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    elif any_sell:
        badge_text = "卖出信号触发"
        badge_bg, badge_bd, badge_fg = PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_hold:
        badge_text = "个股持有中"
        badge_bg, badge_bd, badge_fg = "#FBF0EB", "#E8C6B6", ACCENT_DARK
    else:
        badge_text = "空窗期 · 防守ETF"
        badge_bg, badge_bd, badge_fg = PILL_OK_BG, PILL_OK_BD, PILL_OK_TX

    action_items = _extract_m3_action_items(snapshot)
    has_action = bool(action_items)

    pad_top = 0.22
    h_mast = 1.10
    gap = 0.16
    h_action = _calc_action_card_height(action_items) if has_action else 0.0
    h_kpi = 0.96
    h_breadth = 3.12
    h_ledger = 3.88
    h_footer = 0.42

    y_mast = pad_top
    y_action = y_mast + h_mast + (gap if has_action else 0.0)
    y_kpi = y_action + h_action + gap
    y_breadth = y_kpi + h_kpi + gap
    y_ledger = y_breadth + h_breadth + gap
    y_footer = y_ledger + h_ledger + 0.14
    total_h = y_footer + h_footer

    fig = plt.figure(figsize=(FIG_W, total_h), facecolor=BG_PAGE)
    _draw_top_rule(fig, total_h)

    _draw_masthead(
        fig,
        total_h,
        y_mast,
        h_mast,
        kicker="MAINBOARD SNIPER DISPATCH  ·  M3 & S14",
        title="主板冰点狙击简报",
        subtitle="全主板站上 MA20 宽度监控 · 9 套策略净值总览",
        date_str=latest_date,
        badge_text=badge_text,
        badge_bg=badge_bg,
        badge_bd=badge_bd,
        badge_fg=badge_fg,
    )

    if has_action:
        _draw_action_card(
            fig,
            total_h,
            y_action,
            h_action,
            action_items,
            "",
            discipline_note="执行要点：次日开盘卖出防守ETF，按可用仓位等权整手(100股=1手)贴近盘口限价买入；注意核对停牌与涨跌停。",
        )

    s14_5k_nav = float((strategies.get("S14_5K_CB70_G30") or {}).get("latest_nav") or 0.0)
    s14_10k_nav = float((strategies.get("S14_10K_CB70_G30") or {}).get("latest_nav") or 0.0)
    _draw_kpi_strip(
        fig,
        total_h,
        y_kpi,
        h_kpi,
        [
            ("站上 MA20 宽度", f"{pct_b_100:.1f}%", COLOR_UP if pct_b_100 <= buy_th else ACCENT, f"距冰点线 {pct_b_100 - buy_th:+.1f}pp"),
            ("主板等权日涨跌", f"{ew_ret:+.2f}%", _ret_color(ew_ret), f"交易日 {latest_date}"),
            ("小资金推荐净值", f"{s14_5k_nav:.4f}", TEXT_DARK, f"5千1槽 · 1万2槽 {s14_10k_nav:.4f}"),
        ],
    )

    # Band 4: 90-day breadth curve (non-overlapping zone labels)
    card_w = FIG_W * CONTENT_W
    ax_b_card = _make_card_ax(fig, total_h, y_breadth, h_breadth)
    ax_b_card.text(0.22, h_breadth - 0.25, "一、近 90 交易日全主板站上 MA20 宽度", fontproperties=_fp(serif=True, size=11.4, weight="bold"), color=TEXT_DARK, va="center")
    ax_b_card.text(card_w - 0.22, h_breadth - 0.25, f"冰点线 {buy_th:.0f}% · 收割线 {harvest_th:.0f}%", fontproperties=_fp(size=7.6), color=TEXT_MUTED, va="center", ha="right")

    ax_b = fig.add_axes(
        _rect_in(
            total_h,
            y_breadth + 0.56,
            h_breadth - 0.92,
            left=MARGIN_X + CONTENT_W * 0.088,
            width=CONTENT_W * 0.855,
        )
    )
    ax_b.set_facecolor(BG_CARD)

    hist = list(breadth.get("history") or [])[-90:]
    b_dates = _parse_dates([str(row[0]) for row in hist])
    b_vals = [float(row[1]) * 100.0 for row in hist]

    ax_b.axhspan(0.0, buy_th, color="#F7E4E1", alpha=0.65, zorder=1)
    ax_b.axhspan(harvest_th, 100.0, color="#E4F0E9", alpha=0.60, zorder=1)
    ax_b.axhline(buy_th, color=COLOR_UP, linestyle="--", linewidth=0.95, zorder=2)
    ax_b.axhline(harvest_th, color=COLOR_DOWN, linestyle="--", linewidth=0.95, zorder=2)

    if b_dates:
        ax_b.fill_between(b_dates, b_vals, 0, color=ACCENT, alpha=0.075, zorder=2)
        ax_b.plot(b_dates, b_vals, color=ACCENT, linewidth=2.0, zorder=3)
        latest_col = COLOR_UP if b_vals[-1] <= buy_th else ACCENT
        ax_b.scatter([b_dates[-1]], [b_vals[-1]], color=latest_col, s=44, edgecolor=BG_CARD, linewidth=1.4, zorder=5)

        # Clean pinned zone labels inside top/bottom corners away from the line
        ax_b.text(
            0.015,
            0.94,
            f"修复收割区 ≥{harvest_th:.0f}%",
            transform=ax_b.transAxes,
            fontproperties=_fp(size=7.0, weight="bold"),
            color=COLOR_DOWN,
            va="top",
            ha="left",
            bbox={"boxstyle": "round,pad=0.22", "facecolor": BG_CARD, "alpha": 0.88, "edgecolor": "none"},
            zorder=6,
        )
        ax_b.text(
            0.015,
            0.04,
            f"冰点买入区 ≤{buy_th:.0f}%",
            transform=ax_b.transAxes,
            fontproperties=_fp(size=7.0, weight="bold"),
            color=COLOR_UP,
            va="bottom",
            ha="left",
            bbox={"boxstyle": "round,pad=0.22", "facecolor": BG_CARD, "alpha": 0.88, "edgecolor": "none"},
            zorder=6,
        )

        y_ann = b_vals[-1] - 18.0 if b_vals[-1] > 76 else b_vals[-1] + 15.0
        ax_b.annotate(
            f"今日 {b_vals[-1]:.1f}%\n等权 {ew_ret:+.2f}%",
            xy=(b_dates[-1], b_vals[-1]),
            xytext=(b_dates[max(0, len(b_dates) - 20)], max(10.0, min(88.0, y_ann))),
            fontproperties=_fp(size=7.3, weight="bold"),
            color=ACCENT_DARK,
            ha="center",
            va="center",
            bbox={"boxstyle": "round,pad=0.30", "facecolor": BG_CARD, "edgecolor": ACCENT, "linewidth": 0.85},
            arrowprops={"arrowstyle": "-", "color": ACCENT, "linewidth": 0.8},
            zorder=7,
        )

    ax_b.set_ylim(0, 100)
    ax_b.set_yticks([0, 12, 40, 60, 80, 100])
    ax_b.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{int(v)}%"))
    ax_b.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
    ax_b.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax_b.tick_params(axis="both", labelsize=7.3, colors=TEXT_MUTED)
    for tl in ax_b.get_xticklabels() + ax_b.get_yticklabels():
        tl.set_fontproperties(_fp(size=7.3))
    ax_b.grid(axis="x", linestyle=":", linewidth=0.6, color=RULE_SOFT, zorder=1)
    for spine in ("top", "right"):
        ax_b.spines[spine].set_visible(False)
    ax_b.spines["left"].set_color(BORDER)
    ax_b.spines["bottom"].set_color(BORDER)

    # Band 5: Editorial 9-strategy performance ledger
    ax_t = _make_card_ax(fig, total_h, y_ledger, h_ledger)
    ax_t.text(0.22, h_ledger - 0.25, "二、9 套策略净值与收益总览", fontproperties=_fp(serif=True, size=11.4, weight="bold"), color=TEXT_DARK, va="center")
    ax_t.text(card_w - 0.22, h_ledger - 0.25, "◆ 为小资金推荐组合", fontproperties=_fp(size=7.5, weight="bold"), color=ACCENT, va="center", ha="right")

    y_hdr = h_ledger - 0.56
    ax_t.plot([0.20, card_w - 0.20], [y_hdr + 0.12, y_hdr + 0.12], color=BORDER, linewidth=0.8)
    ax_t.text(0.26, y_hdr, "策略组合", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center")
    ax_t.text(card_w * 0.565, y_hdr, "今日涨跌", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="center")
    ax_t.text(card_w * 0.775, y_hdr, "近 1 年", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.text(card_w - 0.22, y_hdr, "最新净值", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.plot([0.20, card_w - 0.20], [y_hdr - 0.12, y_hdr - 0.12], color=RULE_SOFT, linewidth=0.75)

    t_rows: list[tuple[str, float, float | None, float, bool]] = []
    for sid, sdata in strategies.items():
        lbl = M3_SHORT_LABELS.get(sid, str(sdata.get("title", sid))[:16])
        dr_pct = float(sdata.get("latest_daily_return") or 0.0) * 100.0
        y1_raw = (sdata.get("period_returns") or {}).get("y1")
        y1_pct = float(y1_raw) * 100.0 if y1_raw is not None else None
        nav = float(sdata.get("latest_nav") or 1.0)
        is_rec = sid in ("S14_10K_CB70_G30", "S14_5K_CB70_G30")
        t_rows.append((lbl, dr_pct, y1_pct, nav, is_rec))

    has_nonzero = max((abs(r[1]) for r in t_rows), default=0.0) > 0.05
    if has_nonzero:
        t_rows.sort(key=lambda x: (x[1], x[3]), reverse=True)

    row_top_in = 0.72
    row_bot_in = 0.20
    row_area_in = h_ledger - row_top_in - row_bot_in
    n_rows = len(t_rows)
    row_h_in = row_area_in / max(1, n_rows)

    for idx, (lbl, dr_pct, y1_pct, nav, is_rec) in enumerate(t_rows):
        yc = h_ledger - row_top_in - (idx + 0.5) * row_h_in
        if is_rec:
            ax_t.add_patch(
                Rectangle(
                    (0.14, yc - row_h_in * 0.43),
                    card_w - 0.28,
                    row_h_in * 0.86,
                    facecolor=BG_REC,
                    edgecolor="#ECD5C5",
                    linewidth=0.65,
                )
            )
        if idx < n_rows - 1 and not is_rec:
            ax_t.plot([0.22, card_w - 0.22], [yc - row_h_in * 0.5, yc - row_h_in * 0.5], color=RULE_SOFT, linewidth=0.6)

        prefix = "◆ " if is_rec else ""
        ax_t.text(
            0.26,
            yc,
            f"{prefix}{lbl}",
            fontproperties=_fp(size=8.1, weight="bold" if is_rec else "normal"),
            color=ACCENT_DARK if is_rec else TEXT_DARK,
            va="center",
            ha="left",
        )

        # Daily return pill centered strictly under the header
        dr_col = _ret_color(dr_pct)
        if has_nonzero and abs(dr_pct) > 0.005:
            p_bg = PILL_ALERT_BG if dr_pct > 0 else PILL_OK_BG
            p_tx = PILL_ALERT_TX if dr_pct > 0 else PILL_OK_TX
            _draw_pill_in(ax_t, card_w * 0.565, yc, f"{dr_pct:+.2f}%", bg=p_bg, fg=p_tx, h=0.20, fontsize=7.5, min_w=0.72, pad_x=0.08, align="center")
        else:
            _draw_pill_in(ax_t, card_w * 0.565, yc, f"{dr_pct:+.2f}%", bg=PILL_NEUTRAL_BG, fg=PILL_NEUTRAL_TX, h=0.19, fontsize=7.4, min_w=0.68, pad_x=0.08, align="center")

        y1_txt = f"{y1_pct:+.1f}%" if y1_pct is not None else "--"
        y1_col = _ret_color(y1_pct) if y1_pct is not None else TEXT_FAINT
        ax_t.text(
            card_w * 0.775,
            yc,
            y1_txt,
            fontproperties=_fp(size=8.0, weight="bold" if is_rec else "normal"),
            color=y1_col,
            va="center",
            ha="right",
        )
        ax_t.text(
            card_w - 0.22,
            yc,
            f"{nav:.4f}",
            fontproperties=_fp(serif=is_rec, size=8.3, weight="bold" if is_rec else "normal"),
            color=dr_col if (has_nonzero and abs(dr_pct) > 0.05) else (ACCENT_DARK if is_rec else TEXT_DARK),
            va="center",
            ha="right",
        )

    _draw_colophon(
        fig,
        total_h,
        y_footer,
        h_footer,
        "M3 & S14 SNIPER BRIEF  ·  wangqiuquan.github.io/gv100-public/#m3  ·  免VPN直连 · 仅作信号参考",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=DPI, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


P48_SHORT_LABELS: dict[str, str] = {
    "P48_10K_CB70_G30": "P48 1万2槽 × 70城投30金",
    "P48_10K_RELAY_CB70_G30": "接力1万 × 70城投30金",
    "P48_10K_CASH": "P48 1万2槽 · 纯现金",
    "P48_STD_B70_G30": "P48 标准8槽 × 70债30金",
    "P48_STD_B50_G25_N25": "P48 标准8槽 × 50/25/25",
    "P48_STD_CASH": "P48 标准8槽 · 纯现金",
}


def _extract_p48_action_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    for sid in ("P48_10K_CB70_G30", "P48_10K_RELAY_CB70_G30", "P48_STD_B70_G30"):
        s = strategies.get(sid)
        if not s:
            continue
        act = s.get("action") or {}
        buys = list(act.get("queued_buys") or [])
        sells = list(act.get("queued_sells") or [])
        if not buys and not sells:
            continue
        legs: list[dict[str, Any]] = []
        for q in sells[:4]:
            sym = str(q.get("symbol") or "")
            nm = str(q.get("name") or sym)
            legs.append({"kind": "卖", "code": sym[-6:], "name": nm, "prev_w": 1.0, "curr_w": 0.0, "display_text": f"{nm} {sym[-6:]} · 卖出离场"})
        for q in buys[:4]:
            sym = str(q.get("symbol") or "")
            nm = str(q.get("name") or sym)
            cl = float(q.get("close") or 0.0)
            tag = "S14" if q.get("entry_leg") == "S14_1B" else "P48"
            legs.append({"kind": "买", "code": sym[-6:], "name": nm, "prev_w": 0.0, "curr_w": 1.0, "display_text": f"[{tag}] {nm} {sym[-6:]} · 收 ¥{cl:.2f}"})
        items.append({"id": sid, "title": P48_SHORT_LABELS.get(sid, sid), "market": "次日开盘", "legs": legs})
    return items


def render_p48_daily_card(snapshot: dict[str, Any], out_path: Path = P48_CARD_PATH) -> Path:
    """Generate the Claude Editorial Paper portrait brief for P48_1 low-vol dividend fortress."""
    configure_editorial_fonts()
    meta = snapshot["meta"]
    macro = snapshot["macro"]
    latest_date = str(meta["latest_trade_date"])
    b20_100 = float(macro["latest_pct_above_ma20"]) * 100.0
    min20_100 = float(macro["latest_min_b20_20d"]) * 100.0
    b60_100 = float(macro["latest_pct_above_ma60"]) * 100.0
    ew_ratio = float(macro["latest_ew_ratio"])
    ew_ret = float(macro.get("latest_ew_ret_1d_pct") or 0.0)
    gate_open = bool(macro.get("p48_gate_open"))

    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    any_buy = any(bool((s.get("action") or {}).get("queued_buys")) for s in strategies.values())
    any_sell = any(bool((s.get("action") or {}).get("queued_sells")) for s in strategies.values())
    any_hold = any(bool(s.get("held_stocks")) for s in strategies.values())

    if any_buy:
        badge_text = "买入信号触发"
        badge_bg, badge_bd, badge_fg = PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    elif any_sell:
        badge_text = "卖出信号触发"
        badge_bg, badge_bd, badge_fg = PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_hold:
        badge_text = "低波股息持仓中"
        badge_bg, badge_bd, badge_fg = "#E6F1EC", "#B4D2C2", COLOR_DOWN
    elif gate_open:
        badge_text = "门禁开启 · 筛选中"
        badge_bg, badge_bd, badge_fg = PILL_OK_BG, PILL_OK_BD, PILL_OK_TX
    else:
        badge_text = "门禁关闭 · 防守ETF"
        badge_bg, badge_bd, badge_fg = PILL_NEUTRAL_BG, BORDER_STRONG, TEXT_BODY

    action_items = _extract_p48_action_items(snapshot)
    has_action = bool(action_items)

    pad_top = 0.22
    h_mast = 1.10
    gap = 0.16
    h_action = _calc_action_card_height(action_items) if has_action else 0.0
    h_gates = 1.40
    h_chart = 2.86
    h_ledger = 2.95
    h_footer = 0.42

    y_mast = pad_top
    y_action = y_mast + h_mast + (gap if has_action else 0.0)
    y_gates = y_action + h_action + gap
    y_chart = y_gates + h_gates + gap
    y_ledger = y_chart + h_chart + gap
    y_footer = y_ledger + h_ledger + 0.14
    total_h = y_footer + h_footer

    fig = plt.figure(figsize=(FIG_W, total_h), facecolor=BG_PAGE)
    _draw_top_rule(fig, total_h)

    _draw_masthead(
        fig,
        total_h,
        y_mast,
        h_mast,
        kicker="NON-PANIC LOW-VOL FORTRESS  ·  P48_1",
        title="低波股息堡垒简报",
        subtitle="与线上 M3 冰点狙击 100% 错峰互斥 · 6 套策略净值总览",
        date_str=latest_date,
        badge_text=badge_text,
        badge_bg=badge_bg,
        badge_bd=badge_bd,
        badge_fg=badge_fg,
    )

    if has_action:
        _draw_action_card(
            fig,
            total_h,
            y_action,
            h_action,
            action_items,
            "",
            discipline_note="执行要点：次日开盘先卖防守ETF再整手买入；-16%止损 / 估值+22% / 宽度回暖+18% / 65日到期（接力S14腿独立按M3规则退出）。",
        )

    card_w = FIG_W * CONTENT_W
    ax_g = _make_card_ax(fig, total_h, y_gates, h_gates)
    ax_g.text(0.22, h_gates - 0.24, "一、非恐慌四重门禁（与 M3 冰点严格错峰）", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    gate_cards = [
        ("站上MA20", f"{b20_100:.1f}%", "需 > 15%", bool(macro["gate_b20_ok"])),
        ("近20日最低", f"{min20_100:.1f}%", "需 > 12%", bool(macro["gate_min_b20_ok"])),
        ("站上MA60", f"{b60_100:.1f}%", "需 ≤ 40%", bool(macro["gate_b60_ok"])),
        ("等权/MA120", f"{ew_ratio:.3f}", "需 ≥ 0.90", bool(macro["gate_ew_trend_ok"])),
    ]
    inner_w = card_w - 0.44
    box_gap = 0.12
    box_w = (inner_w - 3 * box_gap) / 4
    for idx, (lbl, val, rule, ok) in enumerate(gate_cards):
        bx = 0.22 + idx * (box_w + box_gap)
        bg = PILL_OK_BG if ok else BG_SUBTLE
        bd = PILL_OK_BD if ok else BORDER
        tx = COLOR_DOWN if ok else TEXT_MUTED
        ax_g.add_patch(FancyBboxPatch((bx, 0.18), box_w, 0.78, boxstyle="round,pad=0.0,rounding_size=0.06", facecolor=bg, edgecolor=bd, linewidth=0.85))
        ax_g.text(bx + box_w / 2, 0.78, f"{'✓ ' if ok else '○ '}{lbl}", fontproperties=_fp(size=7.4, weight="bold"), color=tx, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.50, val, fontproperties=_fp(serif=True, size=11.8, weight="bold"), color=TEXT_DARK, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.28, rule, fontproperties=_fp(size=6.9), color=TEXT_FAINT, ha="center", va="center")

    # Band 4: 90-day B60 vs B20 dual curve
    ax_c_card = _make_card_ax(fig, total_h, y_chart, h_chart)
    ax_c_card.text(0.22, h_chart - 0.24, "二、近 90 交易日站上 MA60（中冷）与 MA20 宽度", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_c_card.text(card_w - 0.22, h_chart - 0.24, f"等权日涨跌 {ew_ret:+.2f}%", fontproperties=_fp(size=7.5), color=_ret_color(ew_ret), va="center", ha="right")

    ax_c = fig.add_axes(
        _rect_in(
            total_h,
            y_chart + 0.52,
            h_chart - 0.88,
            left=MARGIN_X + CONTENT_W * 0.088,
            width=CONTENT_W * 0.855,
        )
    )
    ax_c.set_facecolor(BG_CARD)
    hist = list(macro.get("history") or [])[-90:]
    m_dates = _parse_dates([str(r[0]) for r in hist])
    b20_vals = [float(r[1]) * 100.0 if r[1] is not None else 0.0 for r in hist]
    b60_vals = [float(r[3]) * 100.0 if r[3] is not None else 0.0 for r in hist]

    ax_c.axhspan(0.0, 40.0, color="#E4F0E9", alpha=0.52, zorder=1)
    ax_c.axhline(40.0, color=COLOR_DOWN, linestyle="--", linewidth=0.9, zorder=2)
    ax_c.axhline(12.0, color=COLOR_UP, linestyle=":", linewidth=0.85, zorder=2)
    if m_dates:
        ax_c.plot(m_dates, b60_vals, color=COLOR_DOWN, linewidth=2.0, label="站上MA60", zorder=4)
        ax_c.plot(m_dates, b20_vals, color=ACCENT, linewidth=1.35, alpha=0.85, label="站上MA20", zorder=3)
        ax_c.scatter([m_dates[-1]], [b60_vals[-1]], color=COLOR_DOWN, s=38, edgecolor=BG_CARD, linewidth=1.3, zorder=5)
        ax_c.legend(loc="upper left", frameon=True, facecolor=BG_CARD, edgecolor=BORDER, prop=_fp(size=7.0), ncol=2)

    ax_c.set_ylim(0, 108)
    ax_c.set_yticks([0, 12, 40, 60, 80, 100])
    ax_c.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{int(v)}%"))
    ax_c.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
    ax_c.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    for tl in ax_c.get_xticklabels() + ax_c.get_yticklabels():
        tl.set_fontproperties(_fp(size=7.3))
        tl.set_color(TEXT_MUTED)
    ax_c.grid(axis="x", linestyle=":", linewidth=0.6, color=RULE_SOFT, zorder=1)
    for spine in ("top", "right"):
        ax_c.spines[spine].set_visible(False)
    ax_c.spines["left"].set_color(BORDER)
    ax_c.spines["bottom"].set_color(BORDER)

    # Band 5: 6-strategy performance ledger
    ax_t = _make_card_ax(fig, total_h, y_ledger, h_ledger)
    ax_t.text(0.22, h_ledger - 0.25, "三、6 套 P48 策略净值与收益总览", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_t.text(card_w - 0.22, h_ledger - 0.25, "◆ 为小资金重点推荐", fontproperties=_fp(size=7.5, weight="bold"), color=COLOR_DOWN, va="center", ha="right")

    y_hdr = h_ledger - 0.56
    ax_t.plot([0.20, card_w - 0.20], [y_hdr + 0.12, y_hdr + 0.12], color=BORDER, linewidth=0.8)
    ax_t.text(0.26, y_hdr, "策略组合", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center")
    ax_t.text(card_w * 0.565, y_hdr, "今日涨跌", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="center")
    ax_t.text(card_w * 0.775, y_hdr, "近 1 年", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.text(card_w - 0.22, y_hdr, "最新净值", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.plot([0.20, card_w - 0.20], [y_hdr - 0.12, y_hdr - 0.12], color=RULE_SOFT, linewidth=0.75)

    t_rows = []
    for sid, sdata in strategies.items():
        lbl = P48_SHORT_LABELS.get(sid, str(sdata.get("title", sid))[:16])
        dr_pct = float(sdata.get("latest_daily_return") or 0.0) * 100.0
        y1_raw = (sdata.get("period_returns") or {}).get("y1")
        y1_pct = float(y1_raw) * 100.0 if y1_raw is not None else None
        nav = float(sdata.get("latest_nav") or 1.0)
        is_rec = sid in ("P48_10K_CB70_G30", "P48_10K_RELAY_CB70_G30")
        t_rows.append((lbl, dr_pct, y1_pct, nav, is_rec))

    row_top_in = 0.72
    row_bot_in = 0.20
    row_h_in = (h_ledger - row_top_in - row_bot_in) / max(1, len(t_rows))
    for idx, (lbl, dr_pct, y1_pct, nav, is_rec) in enumerate(t_rows):
        yc = h_ledger - row_top_in - (idx + 0.5) * row_h_in
        if is_rec:
            ax_t.add_patch(Rectangle((0.14, yc - row_h_in * 0.43), card_w - 0.28, row_h_in * 0.86, facecolor=BG_HOLD, edgecolor=PILL_OK_BD, linewidth=0.65))
        if idx < len(t_rows) - 1 and not is_rec:
            ax_t.plot([0.22, card_w - 0.22], [yc - row_h_in * 0.5, yc - row_h_in * 0.5], color=RULE_SOFT, linewidth=0.6)
        ax_t.text(0.26, yc, f"{'◆ ' if is_rec else ''}{lbl}", fontproperties=_fp(size=8.1, weight="bold" if is_rec else "normal"), color=COLOR_DOWN if is_rec else TEXT_DARK, va="center", ha="left")
        p_bg = PILL_ALERT_BG if dr_pct > 0.005 else (PILL_OK_BG if dr_pct < -0.005 else PILL_NEUTRAL_BG)
        p_tx = PILL_ALERT_TX if dr_pct > 0.005 else (PILL_OK_TX if dr_pct < -0.005 else PILL_NEUTRAL_TX)
        _draw_pill_in(ax_t, card_w * 0.565, yc, f"{dr_pct:+.2f}%", bg=p_bg, fg=p_tx, h=0.20, fontsize=7.5, min_w=0.72, pad_x=0.08, align="center")
        y1_txt = f"{y1_pct:+.1f}%" if y1_pct is not None else "--"
        ax_t.text(card_w * 0.775, yc, y1_txt, fontproperties=_fp(size=8.0, weight="bold" if is_rec else "normal"), color=_ret_color(y1_pct) if y1_pct is not None else TEXT_FAINT, va="center", ha="right")
        ax_t.text(card_w - 0.22, yc, f"{nav:.4f}", fontproperties=_fp(serif=is_rec, size=8.3, weight="bold" if is_rec else "normal"), color=COLOR_DOWN if is_rec else TEXT_DARK, va="center", ha="right")

    _draw_colophon(
        fig,
        total_h,
        y_footer,
        h_footer,
        "P48 LOW-VOL FORTRESS BRIEF  ·  wangqiuquan.github.io/gv100-public/#p48  ·  免VPN直连 · 仅作信号参考",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=DPI, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


def _pos_year_tag(sdata: dict[str, Any] | None, *, full_word: bool = True) -> str:
    yrs = (sdata or {}).get("yearly_ret_pct") or {}
    if not isinstance(yrs, dict) or not yrs:
        return ""
    vals = [v for v in yrs.values() if isinstance(v, (int, float))]
    if not vals:
        return ""
    pos = sum(1 for v in vals if v > 0)
    tot = len(vals)
    if full_word:
        return f"{pos}/{tot}年全正" if pos == tot else f"{pos}/{tot}年正"
    return f"{pos}/{tot}全正" if pos == tot else f"{pos}/{tot}正"


P59_SHORT_LABELS: dict[str, str] = {
    "P59_3_10K_CB70_G30": "P59_3 1万2槽 · 平滑MA5/10",
    "P59_1_10K_CB70_G30": "P59_1 1万2槽 · 70城30金",
    "P59_1_10K_CASH": "P59_1 1万2槽 · 纯现金",
    "P59_1_5K_CB70_G30": "P59_1 5千1槽 · 70城30金",
    "P59_1_5K_CB50_G25_N25": "P59_1 5千1槽 · 50/25/25",
    "P59_1_5K_CASH": "P59_1 5千1槽 · 纯现金",
    "P59_1_STD_B70_G30": "P59_1 标准8槽 · 70债30金",
    "P59_1_STD_B50_G25_N25": "P59_1 标准8槽 · 50/25/25",
    "P59_1_STD_CASH": "P59_1 标准8槽 · 纯现金",
}

INDIGO = "#3B5284"
INDIGO_BG = "#EDF1F8"
INDIGO_BD = "#BCC8E0"


def _extract_p59_action_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    for sid in ("P59_3_10K_CB70_G30", "P59_1_10K_CB70_G30", "P59_1_5K_CB70_G30", "P59_1_STD_B70_G30"):
        s = strategies.get(sid)
        if not s:
            continue
        act = s.get("action") or {}
        buys = list(act.get("queued_buys") or [])
        sells = list(act.get("queued_sells") or [])
        if not buys and not sells:
            continue
        legs: list[dict[str, Any]] = []
        for q in sells[:4]:
            sym = str(q.get("symbol") or "")
            legs.append({"kind": "卖", "code": sym[-6:], "name": sym[-6:], "prev_w": 1.0, "curr_w": 0.0, "display_text": f"{sym[-6:]} · 轮出/避险卖出"})
        for q in buys[:4]:
            sym = str(q.get("symbol") or "")
            nm = str(q.get("name") or sym)
            cl = float(q.get("close") or 0.0)
            legs.append({"kind": "买", "code": sym[-6:], "name": nm, "prev_w": 0.0, "curr_w": 1.0, "display_text": f"{nm} {sym[-6:]} · 收 ¥{cl:.2f}"})
        items.append({"id": sid, "title": P59_SHORT_LABELS.get(sid, sid), "market": "次日开盘", "legs": legs})
    return items


def render_p59_daily_card(snapshot: dict[str, Any], out_path: Path = P59_CARD_PATH) -> Path:
    """Generate the Claude Editorial Paper portrait brief for Phase 59 Schmitt-bridge rotation."""
    configure_editorial_fonts()
    meta = snapshot["meta"]
    macro = snapshot["macro"]
    latest_date = str(meta["latest_trade_date"])
    b20_100 = float(macro["latest_sc_b20"]) * 100.0
    min20_100 = float(macro["latest_sc_b20_min20"]) * 100.0
    ew_ret = float(macro.get("latest_sc_ew_ret_1d_pct") or 0.0)
    g_h1 = bool(macro.get("gate_h1_open"))
    g_h5 = bool(macro.get("gate_h5_open"))
    is_blk = bool(macro.get("is_blackout"))
    trend_bull = bool(macro.get("trend_bull"))

    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    any_buy = any(bool((s.get("action") or {}).get("queued_buys")) for s in strategies.values())
    any_sell = any(bool((s.get("action") or {}).get("queued_sells")) for s in strategies.values())
    any_hold = any(bool(s.get("held_stocks")) for s in strategies.values())

    if is_blk:
        badge_text, badge_bg, badge_bd, badge_fg = "财报黑窗避险", PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_buy:
        badge_text, badge_bg, badge_bd, badge_fg = "轮动买入信号", PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    elif any_sell:
        badge_text, badge_bg, badge_bd, badge_fg = "轮出/避险信号", PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_hold:
        badge_text, badge_bg, badge_bd, badge_fg = "滞回持仓中", INDIGO_BG, INDIGO_BD, INDIGO
    elif g_h1 or g_h5:
        badge_text, badge_bg, badge_bd, badge_fg = "施密特门控开启", INDIGO_BG, INDIGO_BD, INDIGO
    else:
        badge_text, badge_bg, badge_bd, badge_fg = "门控关闭 · 防守ETF", PILL_NEUTRAL_BG, BORDER_STRONG, TEXT_BODY

    action_items = _extract_p59_action_items(snapshot)
    has_action = bool(action_items)

    pad_top = 0.22
    h_mast = 1.10
    gap = 0.16
    h_action = _calc_action_card_height(action_items) if has_action else 0.0
    h_gates = 1.40
    h_chart = 2.86
    h_ledger = 3.85
    h_footer = 0.42

    y_mast = pad_top
    y_action = y_mast + h_mast + (gap if has_action else 0.0)
    y_gates = y_action + h_action + gap
    y_chart = y_gates + h_gates + gap
    y_ledger = y_chart + h_chart + gap
    y_footer = y_ledger + h_ledger + 0.14
    total_h = y_footer + h_footer

    fig = plt.figure(figsize=(FIG_W, total_h), facecolor=BG_PAGE)
    _draw_top_rule(fig, total_h)

    _draw_masthead(
        fig,
        total_h,
        y_mast,
        h_mast,
        kicker="SCHMITT HYSTERESIS ROTATION  ·  PHASE 59",
        title="施密特无相位轮动简报",
        subtitle="与线上 M3 相关性 +0.08 · 9 套策略净值总览",
        date_str=latest_date,
        badge_text=badge_text,
        badge_bg=badge_bg,
        badge_bd=badge_bd,
        badge_fg=badge_fg,
    )

    if has_action:
        _draw_action_card(
            fig,
            total_h,
            y_action,
            h_action,
            action_items,
            "",
            discipline_note="执行要点：100%无相位日频滞回，最少持有10日；盈利站上MA20放宽2x排名缓冲，-18%熔断，关门切防守ETF。",
        )

    card_w = FIG_W * CONTENT_W
    ax_g = _make_card_ax(fig, total_h, y_gates, h_gates)
    ax_g.text(0.22, h_gates - 0.24, "一、施密特双门控状态（小盘 8–80 亿等权）", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    gate_cards = [
        ("财报黑窗", "避雷中" if is_blk else "安全", "1/15–31及4月", not is_blk),
        ("小盘趋势", "多头" if trend_bull else "偏弱", "MA20 ≥ MA60", trend_bull),
        ("小盘宽度", f"{b20_100:.1f}%", f"20日低 {min20_100:.1f}%", b20_100 >= 25.0),
        ("H1 / H5", f"{'开' if g_h1 else '关'} / {'开' if g_h5 else '关'}", "施密特滞回桥", g_h1 or g_h5),
    ]
    inner_w = card_w - 0.44
    box_gap = 0.12
    box_w = (inner_w - 3 * box_gap) / 4
    for idx, (lbl, val, rule, ok) in enumerate(gate_cards):
        bx = 0.22 + idx * (box_w + box_gap)
        bg = INDIGO_BG if ok else BG_SUBTLE
        bd = INDIGO_BD if ok else BORDER
        tx = INDIGO if ok else TEXT_MUTED
        ax_g.add_patch(FancyBboxPatch((bx, 0.18), box_w, 0.78, boxstyle="round,pad=0.0,rounding_size=0.06", facecolor=bg, edgecolor=bd, linewidth=0.85))
        ax_g.text(bx + box_w / 2, 0.78, f"{'✓ ' if ok else '○ '}{lbl}", fontproperties=_fp(size=7.4, weight="bold"), color=tx, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.50, val, fontproperties=_fp(serif=True, size=11.6, weight="bold"), color=TEXT_DARK, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.28, rule, fontproperties=_fp(size=6.8), color=TEXT_FAINT, ha="center", va="center")

    ax_c_card = _make_card_ax(fig, total_h, y_chart, h_chart)
    ax_c_card.text(0.22, h_chart - 0.24, "二、近 90 交易日小盘站上 MA20 宽度与点火线", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_c_card.text(card_w - 0.22, h_chart - 0.24, f"小盘等权日 {ew_ret:+.2f}%", fontproperties=_fp(size=7.5), color=_ret_color(ew_ret), va="center", ha="right")

    ax_c = fig.add_axes(
        _rect_in(total_h, y_chart + 0.52, h_chart - 0.88, left=MARGIN_X + CONTENT_W * 0.088, width=CONTENT_W * 0.855)
    )
    ax_c.set_facecolor(BG_CARD)
    hist = list(macro.get("history") or [])[-90:]
    m_dates = _parse_dates([str(r[0]) for r in hist])
    b20_vals = [float(r[1]) * 100.0 if r[1] is not None else 0.0 for r in hist]

    ax_c.axhspan(0.0, 18.0, color="#F8E8E6", alpha=0.55, zorder=1)
    ax_c.axhline(18.0, color=COLOR_UP, linestyle=":", linewidth=0.9, label="洗盘18%", zorder=2)
    ax_c.axhline(25.0, color=ACCENT, linestyle="--", linewidth=0.9, label="点火25%", zorder=2)
    ax_c.axhline(35.0, color=INDIGO, linestyle="--", linewidth=0.9, label="维持35%", zorder=2)
    if m_dates:
        ax_c.plot(m_dates, b20_vals, color=INDIGO, linewidth=2.1, label="小盘宽度", zorder=4)
        ax_c.scatter([m_dates[-1]], [b20_vals[-1]], color=INDIGO, s=38, edgecolor=BG_CARD, linewidth=1.3, zorder=5)
        ax_c.legend(loc="upper left", frameon=True, facecolor=BG_CARD, edgecolor=BORDER, prop=_fp(size=6.8), ncol=4)
    ax_c.set_ylim(0, 114)
    ax_c.set_yticks([0, 18, 25, 35, 60, 80, 100])
    ax_c.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{int(v)}%"))
    ax_c.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
    ax_c.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    for tl in ax_c.get_xticklabels() + ax_c.get_yticklabels():
        tl.set_fontproperties(_fp(size=7.2))
        tl.set_color(TEXT_MUTED)
    ax_c.grid(axis="x", linestyle=":", linewidth=0.6, color=RULE_SOFT, zorder=1)
    for spine in ("top", "right"):
        ax_c.spines[spine].set_visible(False)
    ax_c.spines["left"].set_color(BORDER)
    ax_c.spines["bottom"].set_color(BORDER)

    ax_t = _make_card_ax(fig, total_h, y_ledger, h_ledger)
    ax_t.text(0.22, h_ledger - 0.25, "三、9 套 P59 策略净值与收益总览", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_t.text(card_w - 0.22, h_ledger - 0.25, "◆ 为各档重点推荐", fontproperties=_fp(size=7.5, weight="bold"), color=INDIGO, va="center", ha="right")

    y_hdr = h_ledger - 0.56
    ax_t.plot([0.20, card_w - 0.20], [y_hdr + 0.12, y_hdr + 0.12], color=BORDER, linewidth=0.8)
    ax_t.text(0.26, y_hdr, "策略组合", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center")
    ax_t.text(card_w * 0.565, y_hdr, "今日涨跌", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="center")
    ax_t.text(card_w * 0.775, y_hdr, "近 1 年", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.text(card_w - 0.22, y_hdr, "最新净值", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.plot([0.20, card_w - 0.20], [y_hdr - 0.12, y_hdr - 0.12], color=RULE_SOFT, linewidth=0.75)

    t_rows = []
    for sid, sdata in strategies.items():
        lbl = P59_SHORT_LABELS.get(sid, str(sdata.get("title", sid))[:18])
        dr_pct = float(sdata.get("latest_daily_return") or 0.0) * 100.0
        y1_raw = (sdata.get("period_returns") or {}).get("y1")
        y1_pct = float(y1_raw) * 100.0 if y1_raw is not None else None
        nav = float(sdata.get("latest_nav") or 1.0)
        is_rec = sid in ("P59_3_10K_CB70_G30", "P59_1_5K_CB70_G30", "P59_1_STD_B70_G30")
        t_rows.append((lbl, dr_pct, y1_pct, nav, is_rec))

    row_top_in = 0.72
    row_bot_in = 0.20
    row_h_in = (h_ledger - row_top_in - row_bot_in) / max(1, len(t_rows))
    for idx, (lbl, dr_pct, y1_pct, nav, is_rec) in enumerate(t_rows):
        yc = h_ledger - row_top_in - (idx + 0.5) * row_h_in
        if is_rec:
            ax_t.add_patch(Rectangle((0.14, yc - row_h_in * 0.43), card_w - 0.28, row_h_in * 0.86, facecolor=INDIGO_BG, edgecolor=INDIGO_BD, linewidth=0.65))
        if idx < len(t_rows) - 1 and not is_rec:
            ax_t.plot([0.22, card_w - 0.22], [yc - row_h_in * 0.5, yc - row_h_in * 0.5], color=RULE_SOFT, linewidth=0.6)
        ax_t.text(0.26, yc, f"{'◆ ' if is_rec else ''}{lbl}", fontproperties=_fp(size=7.9, weight="bold" if is_rec else "normal"), color=INDIGO if is_rec else TEXT_DARK, va="center", ha="left")
        p_bg = PILL_ALERT_BG if dr_pct > 0.005 else (PILL_OK_BG if dr_pct < -0.005 else PILL_NEUTRAL_BG)
        p_tx = PILL_ALERT_TX if dr_pct > 0.005 else (PILL_OK_TX if dr_pct < -0.005 else PILL_NEUTRAL_TX)
        _draw_pill_in(ax_t, card_w * 0.565, yc, f"{dr_pct:+.2f}%", bg=p_bg, fg=p_tx, h=0.20, fontsize=7.4, min_w=0.72, pad_x=0.08, align="center")
        y1_txt = f"{y1_pct:+.1f}%" if y1_pct is not None else "--"
        ax_t.text(card_w * 0.775, yc, y1_txt, fontproperties=_fp(size=7.9, weight="bold" if is_rec else "normal"), color=_ret_color(y1_pct) if y1_pct is not None else TEXT_FAINT, va="center", ha="right")
        ax_t.text(card_w - 0.22, yc, f"{nav:.4f}", fontproperties=_fp(serif=is_rec, size=8.2, weight="bold" if is_rec else "normal"), color=INDIGO if is_rec else TEXT_DARK, va="center", ha="right")

    _draw_colophon(
        fig,
        total_h,
        y_footer,
        h_footer,
        "PHASE 59 SCHMITT ROTATION BRIEF  ·  wangqiuquan.github.io/gv100-public/#p59  ·  免VPN直连 · 仅作信号参考",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=DPI, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


P61_SHORT_LABELS: dict[str, str] = {
    "P61_1_10K_CB70_G30": "P61_1 1万2槽 · OCF接力",
    "P61_2_10K_CB70_G30": "P61_2 1万2槽 · 纯非M3",
    "P61_1_10K_CASH": "P61_1 1万2槽 · 纯现金",
    "P61_1_5K_CB70_G30": "P61_1 5千1槽 · OCF接力",
    "P61_1_5K_CB50_G25_N25": "P61_1 5千1槽 · 50/25/25",
    "P61_1_5K_CASH": "P61_1 5千1槽 · 纯现金",
    "P61_3_STD_B70_G30": "P61_3 标准8槽 · SUE",
    "P61_1_STD_B70_G30": "P61_1 标准8槽 · OCF接力",
    "P61_1_STD_CASH": "P61_1 标准8槽 · 纯现金",
}

BURGUNDY = "#8C3B2B"
BURGUNDY_BG = "#FAF0EE"
BURGUNDY_BD = "#DFBBB4"


def _extract_p61_action_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    for sid in ("P61_1_10K_CB70_G30", "P61_2_10K_CB70_G30", "P61_1_5K_CB70_G30", "P61_3_STD_B70_G30", "P61_1_STD_B70_G30"):
        s = strategies.get(sid)
        if not s:
            continue
        act = s.get("action") or {}
        buys = list(act.get("queued_buys") or [])
        sells = list(act.get("queued_sells") or [])
        if not buys and not sells:
            continue
        legs: list[dict[str, Any]] = []
        for q in sells[:4]:
            sym = str(q.get("symbol") or "")
            legs.append({"kind": "卖", "code": sym[-6:], "name": sym[-6:], "prev_w": 1.0, "curr_w": 0.0, "display_text": f"{sym[-6:]} · 轮出/收割卖出"})
        for q in buys[:4]:
            sym = str(q.get("symbol") or "")
            nm = str(q.get("name") or sym)
            cl = float(q.get("close") or 0.0)
            slv = "冰点" if q.get("sleeve") == "PANIC" else "趋势"
            legs.append({"kind": "买", "code": sym[-6:], "name": nm, "prev_w": 0.0, "curr_w": 1.0, "display_text": f"({slv}) {nm} {sym[-6:]} · 收 ¥{cl:.2f}"})
        items.append({"id": sid, "title": P61_SHORT_LABELS.get(sid, sid), "market": "次日开盘", "legs": legs})
    return items


def render_p61_daily_card(snapshot: dict[str, Any], out_path: Path = P61_CARD_PATH) -> Path:
    """Generate the Claude Editorial Paper portrait brief for Phase 61 OCF-Yield/SUE + M3 Relay."""
    configure_editorial_fonts()
    meta = snapshot["meta"]
    macro = snapshot["macro"]
    latest_date = str(meta["latest_trade_date"])
    sc_b20 = float(macro["latest_sc_b20"]) * 100.0
    mkt_b20 = float(macro["latest_mkt_b20"]) * 100.0
    ew_ret = float(macro.get("latest_sc_ew_ret_1d_pct") or 0.0)
    gate_sa = bool(macro.get("gate_state_a"))
    panic_trig = bool(macro.get("panic_relay_trig"))
    is_blk = bool(macro.get("is_blackout"))

    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    any_buy = any(bool((s.get("action") or {}).get("queued_buys")) for s in strategies.values())
    any_sell = any(bool((s.get("action") or {}).get("queued_sells")) for s in strategies.values())
    any_hold = any(bool(s.get("held_stocks")) for s in strategies.values())

    if is_blk and not panic_trig:
        badge_text, badge_bg, badge_bd, badge_fg = "财报黑窗避险", PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_buy:
        badge_text, badge_bg, badge_bd, badge_fg = "趋势/冰点买入", PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    elif any_sell:
        badge_text, badge_bg, badge_bd, badge_fg = "轮出/收割信号", PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_hold:
        badge_text, badge_bg, badge_bd, badge_fg = "接力持仓中", BURGUNDY_BG, BURGUNDY_BD, BURGUNDY
    elif gate_sa:
        badge_text, badge_bg, badge_bd, badge_fg = "State-A 开启", BURGUNDY_BG, BURGUNDY_BD, BURGUNDY
    elif panic_trig:
        badge_text, badge_bg, badge_bd, badge_fg = "冰点接力触发", PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    else:
        badge_text, badge_bg, badge_bd, badge_fg = "门控关闭 · 防守ETF", PILL_NEUTRAL_BG, BORDER_STRONG, TEXT_BODY

    action_items = _extract_p61_action_items(snapshot)
    has_action = bool(action_items)

    pad_top = 0.22
    h_mast = 1.10
    gap = 0.16
    h_action = _calc_action_card_height(action_items) if has_action else 0.0
    h_gates = 1.40
    h_chart = 2.86
    h_ledger = 3.85
    h_footer = 0.42

    y_mast = pad_top
    y_action = y_mast + h_mast + (gap if has_action else 0.0)
    y_gates = y_action + h_action + gap
    y_chart = y_gates + h_gates + gap
    y_ledger = y_chart + h_chart + gap
    y_footer = y_ledger + h_ledger + 0.14
    total_h = y_footer + h_footer

    fig = plt.figure(figsize=(FIG_W, total_h), facecolor=BG_PAGE)
    _draw_top_rule(fig, total_h)

    _draw_masthead(
        fig,
        total_h,
        y_mast,
        h_mast,
        kicker="OCF-YIELD / SUE + M3 RELAY  ·  PHASE 61",
        title="现金流接力策略简报",
        subtitle=(
            f"1万 {_pos_year_tag(strategies.get('P61_1_10K_CB70_G30'), full_word=False)}"
            f" · 5千 {_pos_year_tag(strategies.get('P61_1_5K_CB70_G30'), full_word=False)}"
            f" · 标8SUE {_pos_year_tag(strategies.get('P61_3_STD_B70_G30'), full_word=False)} · 零调参"
        ),
        date_str=latest_date,
        badge_text=badge_text,
        badge_bg=badge_bg,
        badge_bd=badge_bd,
        badge_fg=badge_fg,
    )

    if has_action:
        _draw_action_card(
            fig,
            total_h,
            y_action,
            h_action,
            action_items,
            "",
            discipline_note="执行要点：State-A(MA20≥MA60)等权3因子持仓，非多头且全市场宽度≤12%单账户接力M3至≥60%收割。",
        )

    card_w = FIG_W * CONTENT_W
    ax_g = _make_card_ax(fig, total_h, y_gates, h_gates)
    ax_g.text(0.22, h_gates - 0.24, "一、State-A 趋势门控与 M3 冰点接力状态", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    gate_cards = [
        ("财报黑窗", "避雷中" if is_blk else "安全", "1/15–31及4月", not is_blk),
        ("State-A", "开启" if gate_sa else "关闭", "小盘MA20≥MA60", gate_sa),
        ("全市场宽度", f"{mkt_b20:.1f}%", "冰点12% / 收割60%", mkt_b20 <= 12.0 or mkt_b20 >= 60.0),
        ("冰点接力", "触发" if panic_trig else "待机", f"小盘宽度 {sc_b20:.1f}%", panic_trig),
    ]
    inner_w = card_w - 0.44
    box_gap = 0.12
    box_w = (inner_w - 3 * box_gap) / 4
    for idx, (lbl, val, rule, ok) in enumerate(gate_cards):
        bx = 0.22 + idx * (box_w + box_gap)
        bg = BURGUNDY_BG if ok else BG_SUBTLE
        bd = BURGUNDY_BD if ok else BORDER
        tx = BURGUNDY if ok else TEXT_MUTED
        ax_g.add_patch(FancyBboxPatch((bx, 0.18), box_w, 0.78, boxstyle="round,pad=0.0,rounding_size=0.06", facecolor=bg, edgecolor=bd, linewidth=0.85))
        ax_g.text(bx + box_w / 2, 0.78, f"{'✓ ' if ok else '○ '}{lbl}", fontproperties=_fp(size=7.4, weight="bold"), color=tx, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.50, val, fontproperties=_fp(serif=True, size=11.6, weight="bold"), color=TEXT_DARK, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.28, rule, fontproperties=_fp(size=6.8), color=TEXT_FAINT, ha="center", va="center")

    ax_c_card = _make_card_ax(fig, total_h, y_chart, h_chart)
    ax_c_card.text(0.22, h_chart - 0.24, "二、近 90 交易日全市场与小盘站上 MA20 宽度", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_c_card.text(card_w - 0.22, h_chart - 0.24, f"小盘等权日 {ew_ret:+.2f}%", fontproperties=_fp(size=7.5), color=_ret_color(ew_ret), va="center", ha="right")

    ax_c = fig.add_axes(
        _rect_in(total_h, y_chart + 0.52, h_chart - 0.88, left=MARGIN_X + CONTENT_W * 0.088, width=CONTENT_W * 0.855)
    )
    ax_c.set_facecolor(BG_CARD)
    hist = list(macro.get("history") or [])[-90:]
    m_dates = _parse_dates([str(r[0]) for r in hist])
    sc_vals = [float(r[1]) * 100.0 if r[1] is not None else 0.0 for r in hist]
    mkt_vals = [float(r[2]) * 100.0 if r[2] is not None else 0.0 for r in hist]

    ax_c.axhspan(0.0, 12.0, color="#F8E8E6", alpha=0.55, zorder=1)
    ax_c.axhline(12.0, color=COLOR_UP, linestyle=":", linewidth=0.9, label="冰点12%", zorder=2)
    ax_c.axhline(60.0, color=COLOR_DOWN, linestyle="--", linewidth=0.9, label="收割60%", zorder=2)
    if m_dates:
        ax_c.plot(m_dates, mkt_vals, color=BURGUNDY, linewidth=2.1, label="全市场", zorder=4)
        ax_c.plot(m_dates, sc_vals, color="#9C9588", linewidth=1.35, linestyle="--", label="小盘", zorder=3)
        ax_c.scatter([m_dates[-1]], [mkt_vals[-1]], color=BURGUNDY, s=38, edgecolor=BG_CARD, linewidth=1.3, zorder=5)
        ax_c.legend(loc="upper left", frameon=True, facecolor=BG_CARD, edgecolor=BORDER, prop=_fp(size=6.9), ncol=4)
    ax_c.set_ylim(0, 114)
    ax_c.set_yticks([0, 12, 30, 60, 80, 100])
    ax_c.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{int(v)}%"))
    ax_c.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
    ax_c.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    for tl in ax_c.get_xticklabels() + ax_c.get_yticklabels():
        tl.set_fontproperties(_fp(size=7.2))
        tl.set_color(TEXT_MUTED)
    ax_c.grid(axis="x", linestyle=":", linewidth=0.6, color=RULE_SOFT, zorder=1)
    for spine in ("top", "right"):
        ax_c.spines[spine].set_visible(False)
    ax_c.spines["left"].set_color(BORDER)
    ax_c.spines["bottom"].set_color(BORDER)

    ax_t = _make_card_ax(fig, total_h, y_ledger, h_ledger)
    ax_t.text(0.22, h_ledger - 0.25, "三、9 套 P61 策略净值与收益总览", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_t.text(card_w - 0.22, h_ledger - 0.25, "◆ 为各档默认旗舰", fontproperties=_fp(size=7.5, weight="bold"), color=BURGUNDY, va="center", ha="right")

    y_hdr = h_ledger - 0.56
    ax_t.plot([0.20, card_w - 0.20], [y_hdr + 0.12, y_hdr + 0.12], color=BORDER, linewidth=0.8)
    ax_t.text(0.26, y_hdr, "策略组合", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center")
    ax_t.text(card_w * 0.565, y_hdr, "今日涨跌", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="center")
    ax_t.text(card_w * 0.775, y_hdr, "近 1 年", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.text(card_w - 0.22, y_hdr, "最新净值", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.plot([0.20, card_w - 0.20], [y_hdr - 0.12, y_hdr - 0.12], color=RULE_SOFT, linewidth=0.75)

    t_rows = []
    for sid, sdata in strategies.items():
        lbl = P61_SHORT_LABELS.get(sid, str(sdata.get("title", sid))[:18])
        dr_pct = float(sdata.get("latest_daily_return") or 0.0) * 100.0
        y1_raw = (sdata.get("period_returns") or {}).get("y1")
        y1_pct = float(y1_raw) * 100.0 if y1_raw is not None else None
        nav = float(sdata.get("latest_nav") or 1.0)
        is_rec = sid in ("P61_1_10K_CB70_G30", "P61_1_5K_CB70_G30", "P61_3_STD_B70_G30")
        t_rows.append((lbl, dr_pct, y1_pct, nav, is_rec))

    row_top_in = 0.72
    row_bot_in = 0.20
    row_h_in = (h_ledger - row_top_in - row_bot_in) / max(1, len(t_rows))
    for idx, (lbl, dr_pct, y1_pct, nav, is_rec) in enumerate(t_rows):
        yc = h_ledger - row_top_in - (idx + 0.5) * row_h_in
        if is_rec:
            ax_t.add_patch(Rectangle((0.14, yc - row_h_in * 0.43), card_w - 0.28, row_h_in * 0.86, facecolor=BURGUNDY_BG, edgecolor=BURGUNDY_BD, linewidth=0.65))
        if idx < len(t_rows) - 1 and not is_rec:
            ax_t.plot([0.22, card_w - 0.22], [yc - row_h_in * 0.5, yc - row_h_in * 0.5], color=RULE_SOFT, linewidth=0.6)
        ax_t.text(0.26, yc, f"{'◆ ' if is_rec else ''}{lbl}", fontproperties=_fp(size=7.9, weight="bold" if is_rec else "normal"), color=BURGUNDY if is_rec else TEXT_DARK, va="center", ha="left")
        p_bg = PILL_ALERT_BG if dr_pct > 0.005 else (PILL_OK_BG if dr_pct < -0.005 else PILL_NEUTRAL_BG)
        p_tx = PILL_ALERT_TX if dr_pct > 0.005 else (PILL_OK_TX if dr_pct < -0.005 else PILL_NEUTRAL_TX)
        _draw_pill_in(ax_t, card_w * 0.565, yc, f"{dr_pct:+.2f}%", bg=p_bg, fg=p_tx, h=0.20, fontsize=7.4, min_w=0.72, pad_x=0.08, align="center")
        y1_txt = f"{y1_pct:+.1f}%" if y1_pct is not None else "--"
        ax_t.text(card_w * 0.775, yc, y1_txt, fontproperties=_fp(size=7.9, weight="bold" if is_rec else "normal"), color=_ret_color(y1_pct) if y1_pct is not None else TEXT_FAINT, va="center", ha="right")
        ax_t.text(card_w - 0.22, yc, f"{nav:.4f}", fontproperties=_fp(serif=is_rec, size=8.2, weight="bold" if is_rec else "normal"), color=BURGUNDY if is_rec else TEXT_DARK, va="center", ha="right")

    _draw_colophon(
        fig,
        total_h,
        y_footer,
        h_footer,
        "PHASE 61 OCF-YIELD/SUE + M3 RELAY  ·  wangqiuquan.github.io/gv100-public/#p61  ·  免VPN直连 · 仅作信号参考",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=DPI, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


P63_SHORT_LABELS: dict[str, str] = {
    "P63_2_10K_CB70_G30": "P63_2 1万2槽 · 70城30金",
    "P63_2_10K_CB50_G25_N25": "P63_2 1万2槽 · 50/25/25",
    "P63_2_10K_CASH": "P63_2 1万2槽 · 纯现金",
    "P63_2_5K_CB70_G30": "P63_2 5千1槽 · 70城30金",
    "P63_2_5K_CB50_G25_N25": "P63_2 5千1槽 · 50/25/25",
    "P63_2_5K_CASH": "P63_2 5千1槽 · 纯现金",
    "P63_2_STD8_B70_G30": "P63_2 标准8槽 · 70债30金",
    "P63_2_STD4_B70_G30": "P63_2 集中4槽 · 70债30金",
    "P63_2_STD8_CASH": "P63_2 标准8槽 · 纯现金",
}

TEAL = "#1F6A6E"
TEAL_BG = "#EEF6F6"
TEAL_BD = "#BDD6D8"


def _extract_p63_action_items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    for sid in ("P63_2_10K_CB70_G30", "P63_2_5K_CB70_G30", "P63_2_STD8_B70_G30", "P63_2_STD4_B70_G30"):
        s = strategies.get(sid)
        if not s:
            continue
        act = s.get("action") or {}
        buys = list(act.get("queued_buys") or [])
        sells = list(act.get("queued_sells") or [])
        if not buys and not sells:
            continue
        legs: list[dict[str, Any]] = []
        for q in sells[:4]:
            sym = str(q.get("symbol") or "")
            legs.append({"kind": "卖", "code": sym[-6:], "name": sym[-6:], "prev_w": 1.0, "curr_w": 0.0, "display_text": f"{sym[-6:]} · 轮出/收割卖出"})
        for q in buys[:4]:
            sym = str(q.get("symbol") or "")
            nm = str(q.get("name") or sym)
            cl = float(q.get("close") or 0.0)
            slv = "冰点" if q.get("sleeve") == "PANIC" else "趋势"
            legs.append({"kind": "买", "code": sym[-6:], "name": nm, "prev_w": 0.0, "curr_w": 1.0, "display_text": f"({slv}) {nm} {sym[-6:]} · 收 ¥{cl:.2f}"})
        items.append({"id": sid, "title": P63_SHORT_LABELS.get(sid, sid), "market": "次日开盘", "legs": legs})
    return items


def render_p63_daily_card(snapshot: dict[str, Any], out_path: Path = P63_CARD_PATH) -> Path:
    """Generate the Claude Editorial Paper portrait brief for Phase 63 (P63_2) Schmitt Breadth-Handoff + M3 Relay."""
    configure_editorial_fonts()
    meta = snapshot["meta"]
    macro = snapshot["macro"]
    latest_date = str(meta["latest_trade_date"])
    sc_b20 = float(macro["latest_sc_b20"]) * 100.0
    mkt_b20 = float(macro["latest_mkt_b20"]) * 100.0
    ew_ret = float(macro.get("latest_sc_ew_ret_1d_pct") or 0.0)
    gate_sch = bool(macro.get("gate_bh_schmitt"))
    gate_sa = bool(macro.get("gate_state_a"))
    panic_trig = bool(macro.get("panic_relay_trig"))
    is_blk = bool(macro.get("is_blackout"))

    strategies: dict[str, dict[str, Any]] = dict(snapshot.get("strategies") or {})
    any_buy = any(bool((s.get("action") or {}).get("queued_buys")) for s in strategies.values())
    any_sell = any(bool((s.get("action") or {}).get("queued_sells")) for s in strategies.values())
    any_hold = any(bool(s.get("held_stocks")) for s in strategies.values())

    if is_blk and not panic_trig:
        badge_text, badge_bg, badge_bd, badge_fg = "财报黑窗避险", PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_buy:
        badge_text, badge_bg, badge_bd, badge_fg = "趋势/冰点买入", PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    elif any_sell:
        badge_text, badge_bg, badge_bd, badge_fg = "轮出/收割信号", PILL_WARN_BG, PILL_WARN_BD, PILL_WARN_TX
    elif any_hold:
        badge_text, badge_bg, badge_bd, badge_fg = "迟滞接力持仓中", TEAL_BG, TEAL_BD, TEAL
    elif gate_sch:
        badge_text, badge_bg, badge_bd, badge_fg = "Schmitt-BH 开启", TEAL_BG, TEAL_BD, TEAL
    elif panic_trig:
        badge_text, badge_bg, badge_bd, badge_fg = "冰点接力触发", PILL_ALERT_BG, PILL_ALERT_BD, PILL_ALERT_TX
    else:
        badge_text, badge_bg, badge_bd, badge_fg = "门控关闭 · 防守ETF", PILL_NEUTRAL_BG, BORDER_STRONG, TEXT_BODY

    action_items = _extract_p63_action_items(snapshot)
    has_action = bool(action_items)

    pad_top = 0.22
    h_mast = 1.10
    gap = 0.16
    h_action = _calc_action_card_height(action_items) if has_action else 0.0
    h_gates = 1.40
    h_chart = 2.86
    h_ledger = 3.85
    h_footer = 0.42

    y_mast = pad_top
    y_action = y_mast + h_mast + (gap if has_action else 0.0)
    y_gates = y_action + h_action + gap
    y_chart = y_gates + h_gates + gap
    y_ledger = y_chart + h_chart + gap
    y_footer = y_ledger + h_ledger + 0.14
    total_h = y_footer + h_footer

    fig = plt.figure(figsize=(FIG_W, total_h), facecolor=BG_PAGE)
    _draw_top_rule(fig, total_h)

    def _ref_str(sid: str) -> str:
        c = ((strategies.get(sid) or {}).get("metrics") or {}).get("ref", {}).get("cagr_pct")
        return f"{float(c):+.1f}%" if isinstance(c, (int, float)) else "--"

    _draw_masthead(
        fig,
        total_h,
        y_mast,
        h_mast,
        kicker="SCHMITT BREADTH-HANDOFF + M3 RELAY  ·  PHASE 63",
        title="迟滞接力策略简报（P63_2）",
        subtitle=(
            f"Ref 5千 {_ref_str('P63_2_5K_CB70_G30')} / 1万 {_ref_str('P63_2_10K_CB70_G30')}"
            f" / 标8 {_ref_str('P63_2_STD8_B70_G30')}（历史参考期）"
        ),
        date_str=latest_date,
        badge_text=badge_text,
        badge_bg=badge_bg,
        badge_bd=badge_bd,
        badge_fg=badge_fg,
    )

    if has_action:
        _draw_action_card(
            fig,
            total_h,
            y_action,
            h_action,
            action_items,
            "",
            discipline_note="执行要点：入场MA20≥MA60或宽度≥50%站上MA20；维持0.985×MA20或≥35%；关门且≤12%接力M3。",
        )

    card_w = FIG_W * CONTENT_W
    ax_g = _make_card_ax(fig, total_h, y_gates, h_gates)
    ax_g.text(0.22, h_gates - 0.24, "一、Schmitt-BH 迟滞门控与 M3 冰点接力状态", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    gate_cards = [
        ("Schmitt-BH", "开启" if gate_sch else "关闭", f"State-A:{'开' if gate_sa else '关'} · 黑窗:{'避' if is_blk else '无'}", gate_sch),
        ("冰点接力", "触发" if panic_trig else "待机", "全市场≤12%接力", panic_trig),
        ("小盘宽度", f"{sc_b20:.1f}%", "交接50% / 维持35%", sc_b20 >= 35.0),
        ("全市场宽度", f"{mkt_b20:.1f}%", "冰点12% / 收割60%", mkt_b20 <= 12.0 or mkt_b20 >= 60.0),
    ]
    inner_w = card_w - 0.44
    box_gap = 0.12
    box_w = (inner_w - 3 * box_gap) / 4
    for idx, (lbl, val, rule, ok) in enumerate(gate_cards):
        bx = 0.22 + idx * (box_w + box_gap)
        bg = TEAL_BG if ok else BG_SUBTLE
        bd = TEAL_BD if ok else BORDER
        tx = TEAL if ok else TEXT_MUTED
        ax_g.add_patch(FancyBboxPatch((bx, 0.18), box_w, 0.78, boxstyle="round,pad=0.0,rounding_size=0.06", facecolor=bg, edgecolor=bd, linewidth=0.85))
        ax_g.text(bx + box_w / 2, 0.78, f"{'✓ ' if ok else '○ '}{lbl}", fontproperties=_fp(size=7.4, weight="bold"), color=tx, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.50, val, fontproperties=_fp(serif=True, size=11.6, weight="bold"), color=TEXT_DARK, ha="center", va="center")
        ax_g.text(bx + box_w / 2, 0.28, rule, fontproperties=_fp(size=6.8), color=TEXT_FAINT, ha="center", va="center")

    ax_c_card = _make_card_ax(fig, total_h, y_chart, h_chart)
    ax_c_card.text(0.22, h_chart - 0.24, "二、近 90 交易日小盘与全市场站上 MA20 宽度", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_c_card.text(card_w - 0.22, h_chart - 0.24, f"小盘等权日 {ew_ret:+.2f}%", fontproperties=_fp(size=7.5), color=_ret_color(ew_ret), va="center", ha="right")

    ax_c = fig.add_axes(
        _rect_in(total_h, y_chart + 0.52, h_chart - 0.88, left=MARGIN_X + CONTENT_W * 0.088, width=CONTENT_W * 0.855)
    )
    ax_c.set_facecolor(BG_CARD)
    hist = list(macro.get("history") or [])[-90:]
    m_dates = _parse_dates([str(r[0]) for r in hist])
    sc_vals = [float(r[1]) * 100.0 if r[1] is not None else 0.0 for r in hist]
    mkt_vals = [float(r[2]) * 100.0 if r[2] is not None else 0.0 for r in hist]

    ax_c.axhspan(0.0, 12.0, color="#F8E8E6", alpha=0.55, zorder=1)
    ax_c.axhline(12.0, color=COLOR_UP, linestyle=":", linewidth=0.9, label="冰点12%", zorder=2)
    ax_c.axhline(35.0, color=TEAL, linestyle=":", linewidth=0.85, label="维持35%", zorder=2)
    ax_c.axhline(50.0, color=COLOR_GOLD, linestyle="--", linewidth=0.85, label="交接50%", zorder=2)
    if m_dates:
        ax_c.plot(m_dates, sc_vals, color=TEAL, linewidth=2.1, label="小盘宽度", zorder=4)
        ax_c.plot(m_dates, mkt_vals, color="#9C9588", linewidth=1.35, linestyle="--", label="全市场", zorder=3)
        ax_c.scatter([m_dates[-1]], [sc_vals[-1]], color=TEAL, s=38, edgecolor=BG_CARD, linewidth=1.3, zorder=5)
        ax_c.legend(loc="upper left", frameon=True, facecolor=BG_CARD, edgecolor=BORDER, prop=_fp(size=6.7), ncol=5)
    ax_c.set_ylim(0, 114)
    ax_c.set_yticks([0, 12, 35, 50, 60, 80, 100])
    ax_c.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{int(v)}%"))
    ax_c.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
    ax_c.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    for tl in ax_c.get_xticklabels() + ax_c.get_yticklabels():
        tl.set_fontproperties(_fp(size=7.2))
        tl.set_color(TEXT_MUTED)
    ax_c.grid(axis="x", linestyle=":", linewidth=0.6, color=RULE_SOFT, zorder=1)
    for spine in ("top", "right"):
        ax_c.spines[spine].set_visible(False)
    ax_c.spines["left"].set_color(BORDER)
    ax_c.spines["bottom"].set_color(BORDER)

    ax_t = _make_card_ax(fig, total_h, y_ledger, h_ledger)
    ax_t.text(0.22, h_ledger - 0.25, "三、9 套 P63_2 策略净值与收益总览", fontproperties=_fp(serif=True, size=11.0, weight="bold"), color=TEXT_DARK, va="center")
    ax_t.text(card_w - 0.22, h_ledger - 0.25, "◆ 为各档默认旗舰", fontproperties=_fp(size=7.5, weight="bold"), color=TEAL, va="center", ha="right")

    y_hdr = h_ledger - 0.56
    ax_t.plot([0.20, card_w - 0.20], [y_hdr + 0.12, y_hdr + 0.12], color=BORDER, linewidth=0.8)
    ax_t.text(0.26, y_hdr, "策略组合", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center")
    ax_t.text(card_w * 0.565, y_hdr, "今日涨跌", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="center")
    ax_t.text(card_w * 0.775, y_hdr, "近 1 年", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.text(card_w - 0.22, y_hdr, "最新净值", fontproperties=_fp(size=7.3, weight="bold"), color=TEXT_FAINT, va="center", ha="right")
    ax_t.plot([0.20, card_w - 0.20], [y_hdr - 0.12, y_hdr - 0.12], color=RULE_SOFT, linewidth=0.75)

    t_rows = []
    for sid, sdata in strategies.items():
        lbl = P63_SHORT_LABELS.get(sid, str(sdata.get("title", sid))[:18])
        dr_pct = float(sdata.get("latest_daily_return") or 0.0) * 100.0
        y1_raw = (sdata.get("period_returns") or {}).get("y1")
        y1_pct = float(y1_raw) * 100.0 if y1_raw is not None else None
        nav = float(sdata.get("latest_nav") or 1.0)
        is_rec = sid in ("P63_2_10K_CB70_G30", "P63_2_5K_CB70_G30", "P63_2_STD8_B70_G30")
        t_rows.append((lbl, dr_pct, y1_pct, nav, is_rec))

    row_top_in = 0.72
    row_bot_in = 0.20
    row_h_in = (h_ledger - row_top_in - row_bot_in) / max(1, len(t_rows))
    for idx, (lbl, dr_pct, y1_pct, nav, is_rec) in enumerate(t_rows):
        yc = h_ledger - row_top_in - (idx + 0.5) * row_h_in
        if is_rec:
            ax_t.add_patch(Rectangle((0.14, yc - row_h_in * 0.43), card_w - 0.28, row_h_in * 0.86, facecolor=TEAL_BG, edgecolor=TEAL_BD, linewidth=0.65))
        if idx < len(t_rows) - 1 and not is_rec:
            ax_t.plot([0.22, card_w - 0.22], [yc - row_h_in * 0.5, yc - row_h_in * 0.5], color=RULE_SOFT, linewidth=0.6)
        ax_t.text(0.26, yc, f"{'◆ ' if is_rec else ''}{lbl}", fontproperties=_fp(size=7.9, weight="bold" if is_rec else "normal"), color=TEAL if is_rec else TEXT_DARK, va="center", ha="left")
        p_bg = PILL_ALERT_BG if dr_pct > 0.005 else (PILL_OK_BG if dr_pct < -0.005 else PILL_NEUTRAL_BG)
        p_tx = PILL_ALERT_TX if dr_pct > 0.005 else (PILL_OK_TX if dr_pct < -0.005 else PILL_NEUTRAL_TX)
        _draw_pill_in(ax_t, card_w * 0.565, yc, f"{dr_pct:+.2f}%", bg=p_bg, fg=p_tx, h=0.20, fontsize=7.4, min_w=0.72, pad_x=0.08, align="center")
        y1_txt = f"{y1_pct:+.1f}%" if y1_pct is not None else "--"
        ax_t.text(card_w * 0.775, yc, y1_txt, fontproperties=_fp(size=7.9, weight="bold" if is_rec else "normal"), color=_ret_color(y1_pct) if y1_pct is not None else TEXT_FAINT, va="center", ha="right")
        ax_t.text(card_w - 0.22, yc, f"{nav:.4f}", fontproperties=_fp(serif=is_rec, size=8.2, weight="bold" if is_rec else "normal"), color=TEAL if is_rec else TEXT_DARK, va="center", ha="right")

    _draw_colophon(
        fig,
        total_h,
        y_footer,
        h_footer,
        "PHASE 63 (P63_2) SCHMITT-BH + M3 RELAY  ·  wangqiuquan.github.io/gv100-public/#p63  ·  免VPN直连 · 仅作信号参考",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=DPI, facecolor=BG_PAGE)
    plt.close(fig)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render Claude Editorial Paper PNG briefs for ETF, M3, P48, P59, P61 & P63 pushes.")
    parser.add_argument("--target", choices=("etf", "m3", "p48", "p59", "p61", "p63", "all"), default="all")
    parser.add_argument("--etf-snapshot", type=Path, default=GV100_SNAPSHOT_PATH)
    parser.add_argument("--m3-snapshot", type=Path, default=M3_SNAPSHOT_PATH)
    parser.add_argument("--p48-snapshot", type=Path, default=P48_SNAPSHOT_PATH)
    parser.add_argument("--p59-snapshot", type=Path, default=P59_SNAPSHOT_PATH)
    parser.add_argument("--p61-snapshot", type=Path, default=P61_SNAPSHOT_PATH)
    parser.add_argument("--p63-snapshot", type=Path, default=P63_SNAPSHOT_PATH)
    parser.add_argument("--m3-signal", type=Path, default=M3_SIGNAL_PATH)
    parser.add_argument("--etf-out", type=Path, default=ETF_CARD_PATH)
    parser.add_argument("--m3-out", type=Path, default=M3_CARD_PATH)
    parser.add_argument("--p48-out", type=Path, default=P48_CARD_PATH)
    parser.add_argument("--p59-out", type=Path, default=P59_CARD_PATH)
    parser.add_argument("--p61-out", type=Path, default=P61_CARD_PATH)
    parser.add_argument("--p63-out", type=Path, default=P63_CARD_PATH)
    args = parser.parse_args()

    m3_sig: dict[str, Any] | None = None
    if args.m3_signal and args.m3_signal.is_file():
        try:
            m3_sig = json.loads(args.m3_signal.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            m3_sig = None

    if args.target in ("etf", "all"):
        etf_snap = json.loads(args.etf_snapshot.read_text(encoding="utf-8"))
        out = render_etf_daily_card(etf_snap, args.etf_out, m3_signal=m3_sig)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)

    if args.target in ("m3", "all"):
        m3_snap = json.loads(args.m3_snapshot.read_text(encoding="utf-8"))
        out = render_m3_daily_card(m3_snap, args.m3_out)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)

    if args.target in ("p48", "all") and args.p48_snapshot.is_file():
        p48_snap = json.loads(args.p48_snapshot.read_text(encoding="utf-8"))
        out = render_p48_daily_card(p48_snap, args.p48_out)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)

    if args.target in ("p59", "all") and args.p59_snapshot.is_file():
        p59_snap = json.loads(args.p59_snapshot.read_text(encoding="utf-8"))
        out = render_p59_daily_card(p59_snap, args.p59_out)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)

    if args.target in ("p61", "all") and args.p61_snapshot.is_file():
        p61_snap = json.loads(args.p61_snapshot.read_text(encoding="utf-8"))
        out = render_p61_daily_card(p61_snap, args.p61_out)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)

    if args.target in ("p63", "all") and args.p63_snapshot.is_file():
        p63_snap = json.loads(args.p63_snapshot.read_text(encoding="utf-8"))
        out = render_p63_daily_card(p63_snap, args.p63_out)
        print(f"[render_charts] OK: {out} ({out.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
