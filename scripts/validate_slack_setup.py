#!/usr/bin/env python3
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ralph.watchman import SLACK_REQUIRED_BOT_SCOPES, _run_slack_bot_auth_test

ENV_FILE = ROOT / ".env"
SOCKET_MANIFEST = ROOT / "ops" / "slack-app-manifest.socket-mode.yaml"


def main() -> int:
    env = _load_env()
    required_checks = [
        _check_file("Socket Mode manifest", SOCKET_MANIFEST),
        _check_token("SLACK_APP_TOKEN", env.get("SLACK_APP_TOKEN"), "xapp-"),
        _check_token("SLACK_BOT_TOKEN", env.get("SLACK_BOT_TOKEN"), "xoxb-"),
        _check_live_slack_bot_scopes(env.get("SLACK_BOT_TOKEN")),
        _check_manifest_contains("socket_mode_enabled: true"),
        _check_manifest_contains("connections:write", allow_missing=True),
        _check_manifest_contains("app_mention"),
        _check_manifest_contains("message.im"),
        _check_manifest_contains("im:history"),
        _check_manifest_contains("users:read"),
        _check_manifest_contains("users:read.email"),
        _check_manifest_contains("files:read"),
        _check_manifest_contains("mpim:history"),
        _check_manifest_contains("message.mpim"),
        _check_manifest_contains("channels:history"),
        _check_manifest_contains("message.channels"),
    ]
    optional_checks = [
        _check_present("SLACK_TO_GLEAN_MAP_JSON", env.get("SLACK_TO_GLEAN_MAP_JSON")),
        _check_present("CLI_RETRIEVAL_ALLOWED_IDENTITIES", env.get("CLI_RETRIEVAL_ALLOWED_IDENTITIES")),
        _check_cli("glean-cli"),
        _check_cli("sharepoint-cli"),
        _check_cli("confluence-cli"),
        _check_cli("rovo-cli"),
        _check_cli("databricks-cli", required=False),
        _check_optional_present("FLEETDM_BASE_URL", env.get("FLEETDM_BASE_URL")),
        _check_optional_present("FLEETDM_API_TOKEN", env.get("FLEETDM_API_TOKEN")),
    ]

    print("Ralph Slack setup check")
    print("=" * 40)
    for ok, label, detail in required_checks:
        marker = "OK" if ok else "MISSING"
        print(f"[{marker}] {label}: {detail}")
    for ok, label, detail in optional_checks:
        marker = "OK" if ok else "LATER"
        print(f"[{marker}] {label}: {detail}")

    ready = all(ok for ok, label, _ in required_checks if "connections:write" not in label)
    fully_configured = ready and all(ok for ok, _, _ in optional_checks)
    print()
    if ready:
        print("Ready to start Ralph self-heal runtime:")
        print("  python3 scripts/ralph_guardian.py start")
        if not fully_configured:
            print()
            print("Note: static identity mapping or Slack profile email lookup is needed for user-aware source retrieval.")
            return 2
        return 0

    print("Not ready yet. Next actions:")
    if not ENV_FILE.exists():
        print("  1. Create .env from .env.example.")
    if not _valid_prefix(env.get("SLACK_APP_TOKEN"), "xapp-"):
        print("  2. In Slack Basic Information, generate an app-level token with connections:write and save it as SLACK_APP_TOKEN.")
    if not _valid_prefix(env.get("SLACK_BOT_TOKEN"), "xoxb-"):
        print("  3. In Slack OAuth & Permissions or Install App, install/request install and save the Bot User OAuth Token as SLACK_BOT_TOKEN.")
    scope_action = _missing_live_scope_action(required_checks)
    if scope_action:
        print("  4. " + scope_action)
    else:
        print("  4. Reinstall the Slack app after changing scopes, events, or manifest.")
    return 1


def _missing_live_scope_action(checks: list[tuple[bool, str, str]]) -> str:
    for ok, label, detail in checks:
        if ok or label != "live Slack bot scopes":
            continue
        marker = "missing approved live scopes: "
        if marker in detail:
            missing = detail.split(marker, 1)[1]
            return (
                "Request Slack admin approval/reinstall for Bot Token Scope(s): "
                f"{missing}. Without these live scopes, Ralph may miss channel/thread follow-ups."
            )
    return ""


def _load_env() -> dict[str, str]:
    values = dict(os.environ)
    if not ENV_FILE.exists():
        return values

    for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values.setdefault(key.strip(), value.strip().strip("'\""))
    return values


def _check_live_slack_bot_scopes(bot_token: str | None) -> tuple[bool, str, str]:
    label = "live Slack bot scopes"
    if not _valid_prefix(bot_token, "xoxb-"):
        return False, label, "bot token unavailable"
    result = _run_slack_bot_auth_test(str(bot_token), 8.0)
    if result["timeout"]:
        return False, label, "Slack auth probe timed out"
    if result["returncode"] != 0:
        return False, label, "Slack auth probe failed: " + str(result.get("error") or "unknown_error")
    if not result.get("scope_probe_available"):
        return True, label, "Slack did not return scope header; token auth passed"
    scopes = set(result.get("scopes") or ())
    missing = [scope for scope in SLACK_REQUIRED_BOT_SCOPES if scope not in scopes]
    if missing:
        return False, label, "missing approved live scopes: " + ", ".join(missing)
    return True, label, "all required scopes approved on live bot token"


def _check_file(label: str, path: Path) -> tuple[bool, str, str]:
    return path.exists(), label, str(path)


def _check_token(name: str, value: str | None, prefix: str) -> tuple[bool, str, str]:
    if _valid_prefix(value, prefix):
        return True, name, f"present with {prefix} prefix"
    if value:
        return False, name, f"present but does not start with {prefix}"
    return False, name, "not set"


def _check_present(name: str, value: str | None) -> tuple[bool, str, str]:
    if value and "REPLACE_ME" not in value:
        return True, name, "present"
    return False, name, "not set"


def _check_optional_present(name: str, value: str | None) -> tuple[bool, str, str]:
    if value and "REPLACE_ME" not in value and "replace_me" not in value:
        return True, name, "present"
    return True, name, "not set; optional"


def _check_cli(name: str, required: bool = True) -> tuple[bool, str, str]:
    found = shutil.which(name)
    if found:
        return True, name, found
    return False if required else True, name, "not found" if required else "not found; optional"


def _check_manifest_contains(text: str, allow_missing: bool = False) -> tuple[bool, str, str]:
    if not SOCKET_MANIFEST.exists():
        return allow_missing, f"manifest contains {text}", "manifest missing"
    found = text in SOCKET_MANIFEST.read_text(encoding="utf-8")
    if found:
        return True, f"manifest contains {text}", "found"
    return allow_missing, f"manifest contains {text}", "not required in manifest body; configure in Slack App-Level Tokens" if allow_missing else "missing"


def _valid_prefix(value: str | None, prefix: str) -> bool:
    return bool(value and value.startswith(prefix) and "REPLACE_ME" not in value)


if __name__ == "__main__":
    raise SystemExit(main())
