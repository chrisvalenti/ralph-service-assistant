from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import shutil
import socket

from ralph.models import BotResponse, Confidence, Source, StructuredAnswer


DEFAULT_CODEX_ROOT = Path("/home/cvalenti/codex")
DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_SERVER_HOST = "127.0.0.1"
APP_SERVER_PORT = 9234

CONNECTOR_EXECUTABLES = (
    "glean-cli",
    "sharepoint-cli",
    "confluence-cli",
    "rovo-cli",
    "databricks-cli",
    "slack-cli",
)


def build_codex_health_response(
    requester_identity: str,
    *,
    request_text: str = "",
    project_root: Path = DEFAULT_PROJECT_ROOT,
    codex_root: Path = DEFAULT_CODEX_ROOT,
    local_username: str | None = None,
    env: dict[str, str] | None = None,
) -> BotResponse:
    active_env = dict(os.environ if env is None else env)
    local_user = local_username or active_env.get("RALPH_CODEX_HEALTH_LOCAL_USER") or getpass.getuser()
    allowed = _requester_matches_local_user(requester_identity, local_user, active_env)
    requested_target = _requested_codex_target(request_text)
    blocked_reason = ""
    if requested_target and _identity_key(requested_target) != _identity_key(requester_identity):
        allowed = False
        blocked_reason = "other_user_requested"

    payload: dict[str, object] = {
        "allowed": allowed,
        "blocked_reason": blocked_reason,
        "scope": "requester_local_codex_only",
        "healthy": [],
        "warnings": [],
        "critical": [],
        "next_checks": [],
    }

    if not allowed:
        payload["next_checks"] = [
            "Connect Ralph to your own approved read-only local Codex health source before requesting Codex, SSH, or MCP health.",
        ]
        return _response_from_payload(payload)

    healthy: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    critical: list[dict[str, str]] = []

    _append_codex_tool_check(healthy, critical, codex_root)

    if _is_pid_running(project_root / ".ralph.pid"):
        healthy.append({"label": "Ralph listener", "detail": "Socket Mode process appears to be running."})
    else:
        warnings.append({"label": "Ralph listener", "detail": "Socket Mode pid file is missing or stale."})

    if _is_tcp_listener_active(APP_SERVER_HOST, APP_SERVER_PORT):
        healthy.append({"label": "MCP/app-server listener", "detail": f"Reachable on {APP_SERVER_HOST}:{APP_SERVER_PORT}."})
    else:
        warnings.append({"label": "MCP/app-server listener", "detail": f"Not reachable on {APP_SERVER_HOST}:{APP_SERVER_PORT}."})

    if shutil.which("ssh"):
        healthy.append({"label": "SSH client", "detail": "ssh is installed on PATH."})
    else:
        warnings.append({"label": "SSH client", "detail": "ssh was not found on PATH."})

    ssh_agent = active_env.get("SSH_AUTH_SOCK", "")
    if ssh_agent and Path(ssh_agent).exists():
        healthy.append({"label": "SSH agent", "detail": "SSH_AUTH_SOCK is present."})
    else:
        warnings.append({"label": "SSH agent", "detail": "No active SSH agent socket was detected."})

    connector_names = _available_connectors()
    if connector_names:
        healthy.append({"label": "Connector CLIs", "detail": ", ".join(connector_names)})
    else:
        warnings.append({"label": "Connector CLIs", "detail": "No supported connector CLIs were found on PATH."})

    recent_errors = _recent_socket_errors(project_root / "logs" / "socket_mode.err")
    if recent_errors:
        warnings.append({"label": "Recent Ralph errors", "detail": recent_errors})

    payload["healthy"] = healthy
    payload["warnings"] = warnings
    payload["critical"] = critical
    payload["next_checks"] = [
        "For SSH issues, send the host alias and exact error.",
        "For MCP issues, send the connector name and failing command.",
    ]
    return _response_from_payload(payload)


def _response_from_payload(payload: dict[str, object]) -> BotResponse:
    return BotResponse(
        answer=StructuredAnswer(confidence=Confidence.MEDIUM),
        sources=(
            Source(
                id="codex_local_health",
                title="Codex local health",
                url="",
                snippet=json.dumps(payload, sort_keys=True),
                authority="CodexLocalHealth",
                accessible=True,
            ),
        ),
        intent_label="codex_health",
    )


def _requester_matches_local_user(requester_identity: str, local_username: str, env: dict[str, str]) -> bool:
    requester_key = _identity_key(requester_identity)
    local_key = _identity_key(local_username)
    if not requester_key or not local_key:
        return False
    if requester_key == local_key:
        return True
    allowed = {
        _identity_key(item)
        for item in (env.get("RALPH_CODEX_HEALTH_ALLOWED_IDENTITIES") or "").split(",")
        if item.strip()
    }
    return requester_key in allowed


def _identity_key(value: str) -> str:
    return value.strip().lower().split("@", 1)[0]


def _requested_codex_target(text: str) -> str:
    import re

    compact = " ".join(text.replace("’", "'").split())
    email = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", compact)
    if email:
        return email.group(0)
    patterns = (
        r"\b([A-Za-z][A-Za-z0-9._-]+)'s\s+(?:codex|ssh|mcp|mpc)",
        r"(?:codex|ssh|mcp|mpc)\s+(?:for|under|of)\s+([A-Za-z][A-Za-z0-9._-]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, compact, flags=re.IGNORECASE)
        if match:
            candidate = match.group(1).strip(".,:;()[]<>")
            if candidate.lower() not in {"my", "me", "own", "local", "this", "the", "user"}:
                return candidate
    return ""


def _append_codex_tool_check(
    healthy: list[dict[str, str]],
    critical: list[dict[str, str]],
    codex_root: Path,
) -> None:
    required = {
        "Codex root": codex_root,
        "lifecycle tool": codex_root / "tools" / "codex_lifecycle.py",
        "interaction logger": codex_root / "tools" / "log_codex_interaction.py",
    }
    missing = [label for label, path in required.items() if not path.exists()]
    if missing:
        critical.append({"label": "Codex tools", "detail": "Missing " + ", ".join(missing) + "."})
        return
    healthy.append({"label": "Codex tools", "detail": "Workspace, lifecycle, and logging tools are present."})


def _is_pid_running(pid_file: Path) -> bool:
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _is_tcp_listener_active(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def _available_connectors() -> list[str]:
    names: list[str] = []
    for executable in CONNECTOR_EXECUTABLES:
        if shutil.which(executable):
            names.append(executable.removesuffix("-cli"))
    return names


def _recent_socket_errors(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    tail = text[-6000:].lower()
    markers = ("traceback", "slackapierror", "invalid_auth", "channel_not_found", "connectionerror")
    hits = [marker for marker in markers if marker in tail]
    if not hits:
        return ""
    return "Recent socket log contains: " + ", ".join(hits[:4])
