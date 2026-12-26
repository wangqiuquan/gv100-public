"""Standalone multi-channel notifier for M3 mainboard sniper signals.

Zero imports from the main ETF backend or a_stock package. Reads the compact
`public/data/m3-signal.json` feed and deduplicates per channel in
`data/m3/m3_notify_state.json`.

Channels are automatically enabled ONLY when their corresponding environment
variables (e.g., GitHub Actions Secrets) are non-empty:
- openclaw_webhook : OPENCLAW_WEBHOOK_URL (+ optional OPENCLAW_WEBHOOK_TOKEN)
- serverchan       : SERVERCHAN_SENDKEY (supports both SCT... and sctp...)
- pushplus         : PUSHPLUS_TOKEN
- wxpusher         : WXPUSHER_APP_TOKEN + WXPUSHER_UID
- wecom            : WECOM_WEBHOOK_URL
- feishu_webhook   : FEISHU_WEBHOOK_URL
- feishu_app       : FEISHU_APP_ID + FEISHU_APP_SECRET + FEISHU_RECEIVE_ID
                     (+ optional FEISHU_RECEIVE_ID_TYPE, default "open_id")
"""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

APP_ROOT = Path(__file__).resolve().parents[1]
SIGNAL_PATH = APP_ROOT / "public" / "data" / "m3-signal.json"
NOTIFY_STATE_PATH = APP_ROOT / "data" / "m3" / "m3_notify_state.json"
BEIJING_TZ = timezone(timedelta(hours=8))

ALL_CHANNELS: tuple[str, ...] = (
    "openclaw_webhook",
    "serverchan",
    "pushplus",
    "wxpusher",
    "wecom",
    "feishu_webhook",
    "feishu_app",
)


def _env(name: str, env: dict[str, str] | None = None) -> str:
    src = env if env is not None else os.environ
    return str(src.get(name, "")).strip()


def detect_channels(env: dict[str, str] | None = None) -> list[str]:
    enabled: list[str] = []
    if _env("OPENCLAW_WEBHOOK_URL", env):
        enabled.append("openclaw_webhook")
    if _env("SERVERCHAN_SENDKEY", env):
        enabled.append("serverchan")
    if _env("PUSHPLUS_TOKEN", env):
        enabled.append("pushplus")
    if _env("WXPUSHER_APP_TOKEN", env) and _env("WXPUSHER_UID", env):
        enabled.append("wxpusher")
    if _env("WECOM_WEBHOOK_URL", env):
        enabled.append("wecom")
    if _env("FEISHU_WEBHOOK_URL", env):
        enabled.append("feishu_webhook")
    if (
        _env("FEISHU_APP_ID", env)
        and _env("FEISHU_APP_SECRET", env)
        and _env("FEISHU_RECEIVE_ID", env)
    ):
        enabled.append("feishu_app")
    return enabled


def should_send_for_mode(signal: dict[str, Any], mode: str, force: bool = False) -> bool:
    if force:
        return True
    has_action = bool(signal.get("has_trade_action"))
    if mode == "action_only":
        return has_action
    if mode == "action_and_weekly":
        if has_action:
            return True
        dt_str = str(signal.get("latest_trade_date", ""))
        try:
            return date.fromisoformat(dt_str).weekday() == 4
        except ValueError:
            return False
    # Default: "daily" sends once per new signal_id
    return True


def _plain_text(md: str) -> str:
    return md.replace("**", "").replace("`", "")


def _truncate_wecom_markdown(
    md: str,
    *,
    max_bytes: int = 3950,
    dashboard_url: str = "https://wangqiuquan.github.io/gv100-public/",
) -> str:
    """Truncate WeCom markdown cleanly at a line boundary within the 4096-byte UTF-8 cap."""
    if len(md.encode("utf-8")) <= max_bytes:
        return md
    footer = f"\n\n> …内容过长已截断，完整内容请看：[打开看板]({dashboard_url})"
    budget = max(0, max_bytes - len(footer.encode("utf-8")))
    kept: list[str] = []
    used = 0
    for line in md.splitlines():
        raw = (line + "\n") if kept else line
        sz = len(raw.encode("utf-8"))
        if used + sz > budget:
            break
        kept.append(line)
        used += sz
    if not kept:
        # Pathological single mega-line: slice safely on UTF-8 character boundary.
        body = md.encode("utf-8")[:budget].decode("utf-8", errors="ignore")
        return body + footer
    return "\n".join(kept).rstrip() + footer


def _serverchan_url(sendkey: str) -> str:
    match = re.match(r"^sctp(\d+)t", sendkey)
    if match:
        uid = match.group(1)
        return f"https://{uid}.push.ft07.com/send/{sendkey}.send"
    return f"https://sctapi.ftqq.com/{sendkey}.send"


def _send_channel(
    client: httpx.Client,
    channel: str,
    signal: dict[str, Any],
    env: dict[str, str] | None = None,
) -> tuple[bool, str]:
    title = str(signal["summary_title"])
    md = str(signal["summary_markdown"])
    plain = _plain_text(md)

    if channel == "openclaw_webhook":
        url = _env("OPENCLAW_WEBHOOK_URL", env)
        token = _env("OPENCLAW_WEBHOOK_TOKEN", env)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload = {"title": title, "message": plain, "text": md, "signal": signal}
        r = client.post(url, json=payload, headers=headers)
        r.raise_for_status()
        return True, f"HTTP {r.status_code}"

    if channel == "serverchan":
        sendkey = _env("SERVERCHAN_SENDKEY", env)
        url = _serverchan_url(sendkey)
        payload = {"title": title, "desp": md}
        short_txt = str(signal.get("summary_short") or "").strip()
        if short_txt:
            payload["short"] = short_txt[:64]
        r = client.post(url, json=payload)
        r.raise_for_status()
        body = r.json()
        code = body.get("code")
        if code not in (0, 200, None):
            return False, f"code={code}"
        return True, f"code={code}"

    if channel == "pushplus":
        token = _env("PUSHPLUS_TOKEN", env)
        r = client.post(
            "https://www.pushplus.plus/send",
            json={"token": token, "title": title, "content": md, "template": "markdown"},
        )
        r.raise_for_status()
        body = r.json()
        code = body.get("code")
        if code != 200:
            return False, f"code={code}"
        return True, f"code={code}"

    if channel == "wxpusher":
        app_token = _env("WXPUSHER_APP_TOKEN", env)
        uid = _env("WXPUSHER_UID", env)
        r = client.post(
            "https://wxpusher.zjiecode.com/api/send/message",
            json={
                "appToken": app_token,
                "content": md,
                "summary": title[:95],
                "contentType": 3,
                "uids": [uid],
            },
        )
        r.raise_for_status()
        body = r.json()
        code = body.get("code")
        if code != 1000:
            return False, f"code={code}"
        return True, f"code={code}"

    if channel == "wecom":
        url = _env("WECOM_WEBHOOK_URL", env)
        wecom_md = _truncate_wecom_markdown(md)
        r = client.post(url, json={"msgtype": "markdown", "markdown": {"content": wecom_md}})
        r.raise_for_status()
        body = r.json()
        errcode = body.get("errcode", 0)
        if errcode != 0:
            return False, f"errcode={errcode}"
        return True, "errcode=0"

    if channel == "feishu_webhook":
        url = _env("FEISHU_WEBHOOK_URL", env)
        r = client.post(url, json={"msg_type": "text", "content": {"text": plain}})
        r.raise_for_status()
        body = r.json()
        code = body.get("code", body.get("StatusCode", 0))
        if code != 0:
            return False, f"code={code}"
        return True, "code=0"

    if channel == "feishu_app":
        app_id = _env("FEISHU_APP_ID", env)
        app_secret = _env("FEISHU_APP_SECRET", env)
        receive_id = _env("FEISHU_RECEIVE_ID", env)
        receive_id_type = _env("FEISHU_RECEIVE_ID_TYPE", env) or "open_id"
        tr = client.post(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
        )
        tr.raise_for_status()
        tbody = tr.json()
        if tbody.get("code") != 0 or not tbody.get("tenant_access_token"):
            return False, f"token_code={tbody.get('code')}"
        token = str(tbody["tenant_access_token"])
        mr = client.post(
            f"https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type={receive_id_type}",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "receive_id": receive_id,
                "msg_type": "text",
                "content": json.dumps({"text": plain}, ensure_ascii=False),
            },
        )
        mr.raise_for_status()
        mbody = mr.json()
        if mbody.get("code") != 0:
            return False, f"msg_code={mbody.get('code')}"
        return True, "msg_code=0"

    return False, f"unknown_channel={channel}"


def load_notify_state(path: Path = NOTIFY_STATE_PATH) -> dict[str, Any]:
    if not path.is_file():
        return {"channels": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("channels"), dict):
            return data
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[notify_m3] WARN: failed to load notify state {path} ({exc})", flush=True)
    return {"channels": {}}


def save_notify_state_atomic(state: dict[str, Any], path: Path = NOTIFY_STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def dispatch_notifications(
    signal: dict[str, Any],
    *,
    state_path: Path = NOTIFY_STATE_PATH,
    env: dict[str, str] | None = None,
    mode: str = "daily",
    force: bool = False,
    dry_run: bool = False,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    channels = detect_channels(env)
    sig_id = str(signal.get("signal_id", ""))
    result: dict[str, Any] = {
        "signal_id": sig_id,
        "mode": mode,
        "channels_detected": channels,
        "sent": [],
        "skipped": [],
        "failed": [],
    }

    if not channels:
        print("[notify_m3] No notification channels configured; skipping.", flush=True)
        return result

    if not should_send_for_mode(signal, mode=mode, force=force):
        print(
            f"[notify_m3] Mode={mode} skipped signal {sig_id} (has_trade_action={signal.get('has_trade_action')}).",
            flush=True,
        )
        result["skipped"] = list(channels)
        return result

    if dry_run:
        print(f"[notify_m3] DRY-RUN | mode={mode} | channels={channels} | signal_id={sig_id}", flush=True)
        print(f"TITLE: {signal['summary_title']}\n{signal['summary_markdown']}", flush=True)
        return result

    state = load_notify_state(state_path)
    ch_state = state.setdefault("channels", {})
    owns_client = client is None
    http = client if client is not None else httpx.Client(timeout=15.0)
    changed = False
    now_iso = datetime.now(BEIJING_TZ).isoformat(timespec="seconds")
    try:
        for ch in channels:
            prev_id = (ch_state.get(ch) or {}).get("last_signal_id")
            if not force and prev_id == sig_id:
                print(f"[notify_m3] SKIP {ch}: already notified {sig_id}", flush=True)
                result["skipped"].append(ch)
                continue
            try:
                ok, detail = _send_channel(http, ch, signal, env=env)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                ok, detail = False, f"{type(exc).__name__}"
            if ok:
                print(f"[notify_m3] SENT {ch}: {detail}", flush=True)
                result["sent"].append(ch)
                ch_state[ch] = {
                    "last_signal_id": sig_id,
                    "last_trade_date": str(signal.get("latest_trade_date", "")),
                    "last_sent_at": now_iso,
                    "last_status": detail,
                }
                changed = True
            else:
                print(f"[notify_m3] FAIL {ch}: {detail}", flush=True)
                result["failed"].append({"channel": ch, "detail": detail})
    finally:
        if owns_client:
            http.close()

    if changed:
        save_notify_state_atomic(state, state_path)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Send M3 signal notifications via configured channels.")
    parser.add_argument("--signal", type=Path, default=SIGNAL_PATH, help="Path to m3-signal.json")
    parser.add_argument("--state", type=Path, default=NOTIFY_STATE_PATH, help="Path to m3_notify_state.json")
    parser.add_argument("--chart-version", type=str, default=None, help="Cache-busting query param for embedded chart URL")
    parser.add_argument("--dry-run", action="store_true", help="Print rendered message without sending")
    parser.add_argument("--force", action="store_true", help="Ignore deduplication and mode filter")
    parser.add_argument(
        "--mode",
        choices=("daily", "action_only", "action_and_weekly"),
        default=None,
        help="Notification frequency (defaults to env M3_NOTIFY_MODE or 'daily')",
    )
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any configured channel fails")
    args = parser.parse_args()

    if not args.signal.is_file():
        raise SystemExit(f"[notify_m3] Signal file not found: {args.signal}")

    mode = args.mode or _env("M3_NOTIFY_MODE") or "daily"
    if mode not in ("daily", "action_only", "action_and_weekly"):
        mode = "daily"

    signal = json.loads(args.signal.read_text(encoding="utf-8"))
    if args.chart_version and isinstance(signal.get("summary_markdown"), str):
        signal["summary_markdown"] = re.sub(
            r"(m3-daily-card\.png\?v=)[^\s)]+",
            rf"\g<1>{args.chart_version}",
            signal["summary_markdown"],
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
