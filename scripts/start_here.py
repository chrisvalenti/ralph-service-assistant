#!/usr/bin/env python3
from __future__ import annotations

import getpass
import json
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
ENV_FILE = ROOT / ".env"

DEFAULT_ENV = {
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
    "CLI_RETRIEVAL_TIMEOUT_SECONDS": "12",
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
    "LEARNING_SIGNALS_ENABLED": "true",
    "LEARNING_SIGNALS_MAX": "1000",
    "BLOCK_ON_INPUT_SECRETS": "true",
    "LOG_LEVEL": "INFO",
}


def main() -> int:
    print("Ralph quick start")
    print("=" * 28)
    print("Paste tokens here only. They will be saved to .env and not printed.")
    print()

    env = DEFAULT_ENV | _read_env()

    if not _valid(env.get("SLACK_APP_TOKEN"), "xapp-"):
        env["SLACK_APP_TOKEN"] = _ask_secret("Paste app-level token (xapp-...): ", "xapp-")

    if not _valid(env.get("SLACK_BOT_TOKEN"), "xoxb-"):
        env["SLACK_BOT_TOKEN"] = _ask_secret("Paste bot token (xoxb-...): ", "xoxb-")

    _write_env(env)
    print()
    print("Saved tokens to .env")
    print()

    if not _check_live_slack_tokens(env):
        return 1

    validation = subprocess.run([sys.executable, str(SCRIPTS_DIR / "validate_slack_setup.py")], cwd=ROOT)
    if validation.returncode not in (0, 2):
        return validation.returncode

    print()
    print("Starting Ralph Guardian with 30-second recovery checks.")
    print("In Slack, run: /invite @Ralph")
    print("Then try: @Ralph INC123 login failing after password reset")
    print("Optional FleetDM auth later: python3 scripts/save_fleetdm_env.py")
    print()
    return subprocess.call([sys.executable, str(SCRIPTS_DIR / "ralph_guardian.py"), "start", "--interval", "30"], cwd=ROOT)


def _ask_secret(prompt: str, prefix: str) -> str:
    while True:
        value = getpass.getpass(prompt).strip()
        if _valid(value, prefix):
            return value
        print(f"That token should start with {prefix}. Try again.")


def _valid(value: str | None, prefix: str) -> bool:
    return bool(value and value.startswith(prefix) and "REPLACE_ME" not in value)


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
    ENV_FILE.write_text("\n".join(f"{key}={values.get(key, '')}" for key in DEFAULT_ENV) + "\n", encoding="utf-8")


def _check_live_slack_tokens(env: dict[str, str]) -> bool:
    print("Checking Slack tokens...")
    bot = _slack_post(
        "https://slack.com/api/auth.test",
        headers={"Authorization": f"Bearer {env['SLACK_BOT_TOKEN']}"},
    )
    if not bot.get("ok"):
        print("Bot token failed. Get a fresh Bot User OAuth Token that starts with xoxb-.")
        print(f"Slack error: {bot.get('error', 'unknown_error')}")
        return False

    app = _slack_post(
        "https://slack.com/api/apps.connections.open",
        headers={"Authorization": f"Bearer {env['SLACK_APP_TOKEN']}"},
    )
    if not app.get("ok"):
        print("App-level token failed. Get a fresh app-level token that starts with xapp-.")
        print("Slack path: Basic Information -> App-Level Tokens -> Generate Token and Scopes")
        print("Token name: ralph-socket")
        print("Scope: connections:write")
        print(f"Slack error: {app.get('error', 'unknown_error')}")
        return False

    print(f"Slack tokens look good for workspace: {bot.get('team', 'unknown')}")
    return True


def _slack_post(url: str, data: dict[str, str] | None = None, headers: dict[str, str] | None = None) -> dict[str, object]:
    encoded = urllib.parse.urlencode(data or {}).encode("utf-8")
    request = urllib.request.Request(url, data=encoded, headers=headers or {}, method="POST")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


if __name__ == "__main__":
    raise SystemExit(main())
