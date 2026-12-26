"""Standalone multi-channel notifier for P48_1 low-vol dividend fortress signals.

Reuses channel delivery and deduplication helpers from `notify_m3_signal.py`
with its own state file (`data/p48/p48_notify_state.json`) and signal feed
(`public/data/p48-signal.json`).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from notify_m3_signal import _env, dispatch_notifications

APP_ROOT = Path(__file__).resolve().parents[1]
SIGNAL_PATH = APP_ROOT / "public" / "data" / "p48-signal.json"
NOTIFY_STATE_PATH = APP_ROOT / "data" / "p48" / "p48_notify_state.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Send P48_1 signal notifications via configured channels.")
    parser.add_argument("--signal", type=Path, default=SIGNAL_PATH, help="Path to p48-signal.json")
    parser.add_argument("--state", type=Path, default=NOTIFY_STATE_PATH, help="Path to p48_notify_state.json")
    parser.add_argument("--chart-version", type=str, default=None, help="Cache-busting query param for embedded chart URL")
    parser.add_argument("--dry-run", action="store_true", help="Print rendered message without sending")
    parser.add_argument("--force", action="store_true", help="Ignore deduplication and mode filter")
    parser.add_argument(
        "--mode",
        choices=("daily", "action_only", "action_and_weekly"),
        default=None,
        help="Notification frequency (defaults to env P48_NOTIFY_MODE or M3_NOTIFY_MODE or 'action_only')",
    )
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any configured channel fails")
    args = parser.parse_args()

    if not args.signal.is_file():
        raise SystemExit(f"[notify_p48] Signal file not found: {args.signal}")

    mode = args.mode or _env("P48_NOTIFY_MODE") or _env("M3_NOTIFY_MODE") or "action_only"
    if mode not in ("daily", "action_only", "action_and_weekly"):
        mode = "action_only"

    signal = json.loads(args.signal.read_text(encoding="utf-8"))
    if args.chart_version and isinstance(signal.get("summary_markdown"), str):
        signal["summary_markdown"] = re.sub(
            r"(p48-daily-card\.png\?v=)[^\s)]+",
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
