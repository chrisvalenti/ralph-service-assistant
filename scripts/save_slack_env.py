#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"


DEFAULTS = {
    "BOT_DISPLAY_NAME": "Ralph",
    "SLACK_BOT_TOKEN": "",
    "SLACK_APP_TOKEN": "",
    "SLACK_SIGNING_SECRET": "not-needed-for-socket-mode",
    "ALLOWED_SLACK_CHANNELS": "",
    "SLACK_TO_GLEAN_MAP_JSON": "",
    "GLEAN_BASE_URL": "",
    "GLEAN_API_TOKEN": "",
    "GLEAN_SEARCH_PATH": "/api/v1/search",
    "ENABLE_CLI_RETRIEVAL": "true",
    "CLI_RETRIEVAL_SOURCES": "glean,sharepoint,confluence,rovo",
    "CLI_RETRIEVAL_RESULT_LIMIT": "3",
    "CLI_RETRIEVAL_TIMEOUT_SECONDS": "6",
    "CLI_RETRIEVAL_ALLOWED_IDENTITIES": "",
    "ENABLE_FLEETDM_RETRIEVAL": "false",
    "FLEETDM_BASE_URL": "",
    "FLEETDM_API_TOKEN": "",
    "FLEETDM_TIMEOUT_SECONDS": "8",
    "INTERNAL_LLM_GATEWAY_URL": "",
    "INTERNAL_LLM_API_TOKEN": "",
    "ENABLE_EXTRACTIVE_ANSWER_FALLBACK": "true",
    "CONVERSATION_CONTEXT_ENABLED": "true",
    "CONVERSATION_CONTEXT_TTL_SECONDS": "1800",
    "CONVERSATION_CONTEXT_MAX_MESSAGES": "6",
    "BLOCK_ON_INPUT_SECRETS": "true",
    "LOG_LEVEL": "INFO",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Save local Ralph Slack setup values without printing secrets.")
    parser.add_argument("--bot-token", help="Slack Bot User OAuth Token beginning with xoxb-.")
    parser.add_argument("--app-token", help="Slack app-level Socket Mode token beginning with xapp-.")
    parser.add_argument("--slack-user-id", help="Your Slack user ID, for example U012ABCDEF.")
    parser.add_argument("--glean-identity", help="Your Glean identity or email.")
    parser.add_argument("--cli-retrieval-identity", help="Identity allowed to use local enterprise CLI retrieval.")
    parser.add_argument("--allowed-channels", default=None, help="Comma-separated Slack channel IDs. Leave empty for dev smoke test.")
    args = parser.parse_args()

    env = DEFAULTS | _read_env()
    if args.bot_token:
        _require_prefix("SLACK_BOT_TOKEN", args.bot_token, "xoxb-")
        env["SLACK_BOT_TOKEN"] = args.bot_token
    if args.app_token:
        _require_prefix("SLACK_APP_TOKEN", args.app_token, "xapp-")
        env["SLACK_APP_TOKEN"] = args.app_token
    if args.allowed_channels is not None:
        env["ALLOWED_SLACK_CHANNELS"] = args.allowed_channels
    if args.slack_user_id and args.glean_identity:
        env["SLACK_TO_GLEAN_MAP_JSON"] = json.dumps({args.slack_user_id: args.glean_identity}, separators=(",", ":"))
    elif args.slack_user_id or args.glean_identity:
        raise SystemExit("--slack-user-id and --glean-identity must be provided together.")
    if args.cli_retrieval_identity:
        env["CLI_RETRIEVAL_ALLOWED_IDENTITIES"] = args.cli_retrieval_identity

    _write_env(env)
    print(f"Updated {ENV_FILE}")
    print("Run: python3 scripts/validate_slack_setup.py")
    return 0


def _read_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _write_env(values: dict[str, str]) -> None:
    lines = [f"{key}={values.get(key, '')}" for key in DEFAULTS]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _require_prefix(name: str, value: str, prefix: str) -> None:
    if not value.startswith(prefix):
        raise SystemExit(f"{name} must start with {prefix}")


if __name__ == "__main__":
    raise SystemExit(main())
