#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
from pathlib import Path

import httpx

from ralph.watchman_report import build_daily_report


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate or send the Ralph Watchman daily health report.")
    parser.add_argument("--window-hours", type=int, default=24)
    parser.add_argument("--send-slack", action="store_true", help="Send the report as a Slack DM using SLACK_BOT_TOKEN.")
    parser.add_argument("--user-id", default="", help="Slack user ID to DM. Defaults to WATCHMAN_REPORT_SLACK_USER_ID.")
    args = parser.parse_args()

    _load_env(ROOT / ".env")
    report = build_daily_report(ROOT / "logs" / "watchman", window_hours=args.window_hours)

    if not args.send_slack:
        print(report.text)
        return 0 if report.ok else 2

    user_id = args.user_id or os.environ.get("WATCHMAN_REPORT_SLACK_USER_ID", "")
    if not user_id:
        raise SystemExit("Missing Slack user ID. Set WATCHMAN_REPORT_SLACK_USER_ID or pass --user-id.")
    _send_slack_dm(user_id, report.text)
    return 0 if report.ok else 2


def _send_slack_dm(user_id: str, text: str) -> None:
    token = os.environ.get("SLACK_BOT_TOKEN", "")
    if not token.startswith("xoxb-"):
        raise SystemExit("SLACK_BOT_TOKEN is missing or invalid.")
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(timeout=15) as client:
        opened = client.post("https://slack.com/api/conversations.open", headers=headers, json={"users": user_id})
        opened.raise_for_status()
        data = opened.json()
        if not data.get("ok"):
            raise SystemExit(f"Could not open Slack DM: {data.get('error')}")
        channel = data.get("channel", {}).get("id")
        posted = client.post("https://slack.com/api/chat.postMessage", headers=headers, json={"channel": channel, "text": text})
        posted.raise_for_status()
        post_data = posted.json()
        if not post_data.get("ok"):
            raise SystemExit(f"Could not send Slack report: {post_data.get('error')}")


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


if __name__ == "__main__":
    raise SystemExit(main())
