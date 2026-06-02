from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ralph import CONTRACT_VERSION
from ralph.fleetdm import _assert_read_only_fleet_request
from ralph.intent import analyze_intent
from ralph.models import BotResponse, Claim, ClaimType, Confidence, Source, StructuredAnswer
from ralph.outgoing_quality import judge_outgoing_response
from ralph.renderer import render_slack_response
from ralph.slack_app import RecentRequestGate, _event_dedupe_key
from ralph.slack_canary import run_response_path_canary
from ralph.system_standards import standards_kb_health


ERROR_PATTERNS = (
    "Traceback",
    "SlackApiError",
    "Task exception was never retrieved",
    "channel_not_found",
    "invalid_auth",
    "Ralph request failed",
)

SLACK_REQUIRED_BOT_SCOPES = (
    "commands",
    "chat:write",
    "app_mentions:read",
    "im:history",
    "users:read",
    "users:read.email",
    "files:read",
    "mpim:history",
    "channels:history",
)

DEFAULT_CLI_SOURCES = (
    "glean",
    "sharepoint",
    "confluence",
    "rovo",
)
CODEX_APP_SERVER_URL = "ws://127.0.0.1:9234"
CODEX_APP_SERVER_HOST = "127.0.0.1"
CODEX_APP_SERVER_PORT = 9234
APP_SERVER_CLIENT = Path("/home/cvalenti/codex/cdd-codex-agent/scripts/codex_app_server_client.py")
APP_SERVER_CONNECTORS = {
    "rovo": ("codex_apps", "atlassian rovo_"),
    "servicenow": ("servicenow", ""),
}
CLI_CONNECTOR_COMMANDS = {
    "glean": (("glean-cli",), ("health",)),
    "sharepoint": (("sharepoint-cli",), ("health",)),
    "confluence": (("confluence-cli",), ("auth", "status")),
    "rovo": (("rovo-cli",), ("auth", "status")),
    "databricks": (("databricks-cli",), ("health",)),
    "teams": (("teams-cli",), ("auth", "status", "--json")),
    "outlook_email": (("outlook-cli",), ("auth", "status", "--json")),
    "outlook_calendar": (("calendar-cli",), ("auth", "status", "--json")),
}


@dataclass(frozen=True)
class WatchmanConfig:
    root: Path
    interval_seconds: int = 30
    self_heal: bool = False
    pid_file: Path | None = None
    watchman_dir: Path | None = None
    socket_log: Path | None = None
    connector_timeout_seconds: float = 8.0
    app_server_pid_file: Path | None = None
    app_server_log: Path | None = None
    fleetdm_health_probe: bool = True

    def resolved_pid_file(self) -> Path:
        return self.pid_file or self.root / ".ralph.pid"

    def resolved_watchman_dir(self) -> Path:
        return self.watchman_dir or self.root / "logs" / "watchman"

    def resolved_socket_log(self) -> Path:
        return self.socket_log or self.root / "logs" / "socket_mode.log"

    def resolved_app_server_pid_file(self) -> Path:
        return self.app_server_pid_file or self.root / ".ralph_rovo_app_server.pid"

    def resolved_app_server_log(self) -> Path:
        return self.app_server_log or self.root / "logs" / "watchman" / "codex-app-server-9234.log"


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    severity: str = "info"


@dataclass
class WatchmanReport:
    ok: bool
    checks: list[CheckResult] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    timestamp: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "timestamp": self.timestamp,
            "actions": self.actions,
            "checks": [check.__dict__ for check in self.checks],
        }


def run_once(config: WatchmanConfig) -> WatchmanReport:
    env = _env_for_config(config)
    checks = [
        _check_manifest(config.root),
        _check_env(config.root),
        _check_system_standards_kb(),
        *_check_connectors(config, env),
        _check_response_smoke(),
        _check_slack_response_path(),
        _check_log_errors(config.resolved_socket_log()),
    ]
    process_check = _check_process(config.resolved_pid_file())
    checks.insert(0, process_check)
    checks.insert(1, _check_runtime_contract(config.root, config.resolved_pid_file()))
    checks.insert(2, _check_socket_singleton(config.root, config.resolved_pid_file()))

    actions: list[str] = []
    if config.self_heal and _needs_restart(checks):
        restarted = _restart_socket_mode(config)
        actions.append("restarted_socket_mode" if restarted else "restart_failed")
        checks[0] = _check_process(config.resolved_pid_file())
        checks[1] = _check_runtime_contract(config.root, config.resolved_pid_file())
        checks[2] = _check_socket_singleton(config.root, config.resolved_pid_file())

    if config.self_heal and _needs_app_server_start(checks):
        started = _start_codex_app_server_listener(config)
        actions.append("started_codex_app_server_listener" if started else "codex_app_server_start_failed")
        checks = _replace_check(checks, _check_app_server_listener(_expected_connectors(env)))
        for name in _expected_connectors(env):
            if name in APP_SERVER_CONNECTORS:
                checks = _replace_check(checks, _check_connector(name, env, config.root, config.connector_timeout_seconds, config.fleetdm_health_probe))

    report = WatchmanReport(
        ok=all(check.ok for check in checks if check.severity in {"error", "critical"}),
        checks=checks,
        actions=actions,
        timestamp=_utc_timestamp(),
    )
    _write_report(config, report)
    return report


def run_loop(config: WatchmanConfig, max_iterations: int | None = None) -> None:
    iterations = 0
    while max_iterations is None or iterations < max_iterations:
        try:
            run_once(config)
        except Exception as exc:
            _write_exception_report(config, exc)
        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            break
        time.sleep(config.interval_seconds)


def _check_process(pid_file: Path) -> CheckResult:
    if not pid_file.exists():
        return CheckResult("socket_process", False, "PID file missing", "critical")
    raw_pid = pid_file.read_text(encoding="utf-8").strip()
    if not raw_pid.isdigit():
        return CheckResult("socket_process", False, "PID file is invalid", "critical")
    pid = int(raw_pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return CheckResult("socket_process", False, f"PID {pid} is not running", "critical")
    return CheckResult("socket_process", True, f"PID {pid} running")


def _check_runtime_contract(root: Path, pid_file: Path) -> CheckResult:
    pid = _pid_from_file(pid_file)
    if pid is None:
        return CheckResult("runtime_contract", False, "PID file missing or invalid", "critical")
    proc_root = Path("/proc") / str(pid)
    try:
        cwd = Path(os.readlink(proc_root / "cwd")).resolve()
        cmdline = (proc_root / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
    except OSError:
        return CheckResult("runtime_contract", False, f"PID {pid} cannot be inspected", "critical")
    if cwd != root.resolve():
        return CheckResult("runtime_contract", False, "Socket process cwd mismatch", "critical")
    if "ralph.socket_mode" not in cmdline:
        return CheckResult("runtime_contract", False, "Socket process is not running ralph.socket_mode", "critical")
    if not CONTRACT_VERSION.startswith("ralph-operational-contract-"):
        return CheckResult("runtime_contract", False, "Ralph operational contract version missing", "critical")
    return CheckResult("runtime_contract", True, f"{CONTRACT_VERSION} loaded")


def _check_socket_singleton(root: Path, pid_file: Path) -> CheckResult:
    expected_pid = _pid_from_file(pid_file)
    pids = _socket_mode_pids(root)
    if not pids:
        return CheckResult("socket_singleton", False, "No Ralph Socket Mode process found for this runtime", "critical")
    if expected_pid is not None and expected_pid not in pids:
        return CheckResult("socket_singleton", False, "Socket PID file does not match the active Ralph listener", "critical")
    if len(pids) > 1:
        return CheckResult("socket_singleton", False, "Multiple Ralph Socket Mode listeners running: " + ", ".join(map(str, pids)), "critical")
    return CheckResult("socket_singleton", True, f"single listener PID {pids[0]}")


def _socket_mode_pids(root: Path) -> list[int]:
    root = root.resolve()
    pids: list[int] = []
    proc_root = Path("/proc")
    for entry in proc_root.iterdir() if proc_root.exists() else ():
        if not entry.name.isdigit():
            continue
        try:
            cwd = Path(os.readlink(entry / "cwd")).resolve()
            if cwd != root:
                continue
            cmdline = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
        except OSError:
            continue
        if "ralph.socket_mode" in cmdline:
            pids.append(int(entry.name))
    return sorted(pids)


def _pid_from_file(pid_file: Path) -> int | None:
    try:
        raw_pid = pid_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(raw_pid) if raw_pid.isdigit() else None


def _check_manifest(root: Path) -> CheckResult:
    manifest = root / "ops" / "slack-app-manifest.socket-mode.yaml"
    if not manifest.exists():
        return CheckResult("manifest", False, "Socket Mode manifest missing", "error")
    text = manifest.read_text(encoding="utf-8")
    required = (
        "socket_mode_enabled: true",
        "message.im",
        "message.mpim",
        "message.channels",
        "app_mention",
        "commands",
        "chat:write",
        "im:history",
        "users:read",
        "users:read.email",
        "files:read",
        "mpim:history",
        "channels:history",
    )
    missing = [item for item in required if item not in text]
    if missing:
        return CheckResult("manifest", False, "Missing: " + ", ".join(missing), "error")
    return CheckResult("manifest", True, "Socket Mode manifest has required bot surfaces")


def _check_env(root: Path) -> CheckResult:
    env_file = root / ".env"
    if not env_file.exists():
        return CheckResult("env", False, ".env missing", "error")
    env = _load_env(env_file)
    missing = []
    if not env.get("SLACK_APP_TOKEN", "").startswith("xapp-"):
        missing.append("SLACK_APP_TOKEN")
    if not env.get("SLACK_BOT_TOKEN", "").startswith("xoxb-"):
        missing.append("SLACK_BOT_TOKEN")
    if missing:
        return CheckResult("env", False, "Missing/invalid: " + ", ".join(missing), "error")
    return CheckResult("env", True, "Slack tokens present with expected prefixes")


def _check_connectors(config: WatchmanConfig, env: dict[str, str]) -> list[CheckResult]:
    connectors = _expected_connectors(env)
    checks = [_check_app_server_listener(connectors)]
    checks.extend(
        _check_connector(name, env, config.root, config.connector_timeout_seconds, config.fleetdm_health_probe)
        for name in connectors
    )
    return checks


def _expected_connectors(env: dict[str, str]) -> tuple[str, ...]:
    explicit = env.get("WATCHMAN_CONNECTOR_SOURCES", "")
    if explicit.strip():
        return tuple(name for name in _ordered_unique(_csv_list(explicit)) if name in _known_connectors())

    names: list[str] = ["slack"]
    cli_sources = _csv_list(env.get("CLI_RETRIEVAL_SOURCES", ",".join(DEFAULT_CLI_SOURCES)))
    names.extend(cli_sources)

    if _truthy(env.get("ENABLE_FLEETDM_RETRIEVAL", "")) or env.get("FLEETDM_BASE_URL") or env.get("FLEETDM_API_TOKEN"):
        names.append("fleetdm")

    if "databricks" in cli_sources:
        names.append("databricks")

    if "servicenow" in cli_sources or _is_tcp_listener_active(CODEX_APP_SERVER_HOST, CODEX_APP_SERVER_PORT):
        names.append("servicenow")

    return tuple(name for name in _ordered_unique(names) if name in _known_connectors())


def _known_connectors() -> set[str]:
    return {"slack", "fleetdm", *CLI_CONNECTOR_COMMANDS.keys(), *APP_SERVER_CONNECTORS.keys()}


def _check_connector(name: str, env: dict[str, str], root: Path, timeout_seconds: float, fleetdm_health_probe: bool = True) -> CheckResult:
    if name == "slack":
        return _check_slack_connector(env, root, timeout_seconds)

    if name == "fleetdm":
        return _check_fleetdm_connector(env, timeout_seconds, fleetdm_health_probe)

    if name == "servicenow":
        return _check_app_server_tool_connector("servicenow", root, timeout_seconds)

    if name in CLI_CONNECTOR_COMMANDS:
        executables, args = CLI_CONNECTOR_COMMANDS[name]
        return _check_cli_connector(name, executables, args, root, timeout_seconds)

    return CheckResult(f"connector:{name}", False, "Unknown connector", "warning")


def _check_app_server_listener(connectors: tuple[str, ...]) -> CheckResult:
    app_backed = [name for name in connectors if name in APP_SERVER_CONNECTORS]
    if not app_backed:
        return CheckResult("app_server_listener", True, "No app-server-backed connectors configured")
    if _is_tcp_listener_active(CODEX_APP_SERVER_HOST, CODEX_APP_SERVER_PORT):
        return CheckResult("app_server_listener", True, f"Codex app-server listener active for {', '.join(app_backed)}")
    return CheckResult("app_server_listener", False, f"Codex app-server listener down for {', '.join(app_backed)}", "error")


def _check_slack_connector(env: dict[str, str], root: Path, timeout_seconds: float) -> CheckResult:
    missing = []
    if not env.get("SLACK_APP_TOKEN", "").startswith("xapp-"):
        missing.append("SLACK_APP_TOKEN")
    if not env.get("SLACK_BOT_TOKEN", "").startswith("xoxb-"):
        missing.append("SLACK_BOT_TOKEN")
    if missing:
        return CheckResult("connector:slack", False, "Missing/invalid: " + ", ".join(missing), "critical")

    bot_probe = _run_slack_bot_auth_test(env["SLACK_BOT_TOKEN"], timeout_seconds)
    if bot_probe["timeout"]:
        return CheckResult("connector:slack", False, "Slack bot auth probe timed out", "error")
    if bot_probe["returncode"] != 0:
        error = bot_probe.get("error") or "unknown_error"
        return CheckResult("connector:slack", False, f"Slack bot auth failed: {error}", "critical")
    if bot_probe.get("scope_probe_available"):
        scopes = set(bot_probe.get("scopes") or ())
        missing_scopes = [scope for scope in SLACK_REQUIRED_BOT_SCOPES if scope not in scopes]
        if missing_scopes:
            return CheckResult(
                "connector:slack",
                False,
                "Slack bot token missing live scopes: " + ", ".join(missing_scopes),
                "error",
            )

    if shutil.which("slack-cli"):
        result = _run_connector_command(("slack-cli", "auth", "status"), root, timeout_seconds)
        if result["timeout"]:
            return CheckResult("connector:slack", False, "Slack bot token healthy; slack-cli auth probe timed out", "warning")
        if result["returncode"] != 0:
            return CheckResult("connector:slack", False, f"Slack bot token healthy; slack-cli auth probe failed with exit {result['returncode']}", "warning")
        return CheckResult("connector:slack", True, "Socket Mode token, bot token, and slack-cli auth healthy")

    return CheckResult("connector:slack", True, "Socket Mode and bot token configured")


def _run_slack_bot_auth_test(bot_token: str, timeout_seconds: float) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=timeout_seconds) as client:
            response = client.post(
                "https://slack.com/api/auth.test",
                headers={"Authorization": f"Bearer {bot_token}", "Accept": "application/json"},
            )
    except httpx.TimeoutException:
        return {"returncode": 124, "timeout": True, "error": "timeout"}
    except httpx.HTTPError:
        return {"returncode": 1, "timeout": False, "error": "http_error"}

    try:
        data = response.json()
    except ValueError:
        return {"returncode": 1, "timeout": False, "error": "invalid_json"}
    if not data.get("ok"):
        return {"returncode": 1, "timeout": False, "error": str(data.get("error") or "auth_test_failed")}
    scope_header = response.headers.get("x-oauth-scopes", "")
    return {
        "returncode": 0,
        "timeout": False,
        "error": "",
        "scope_probe_available": bool(scope_header),
        "scopes": _parse_oauth_scopes(scope_header),
    }


def _parse_oauth_scopes(value: str) -> tuple[str, ...]:
    return tuple(scope.strip() for scope in value.split(",") if scope.strip())


def _check_fleetdm_connector(env: dict[str, str], timeout_seconds: float, fleetdm_health_probe: bool) -> CheckResult:
    if not _truthy(env.get("ENABLE_FLEETDM_RETRIEVAL", "")):
        return CheckResult("connector:fleetdm", False, "FleetDM is present but retrieval is not enabled", "warning")

    base_url = env.get("FLEETDM_BASE_URL", "").rstrip("/")
    token = env.get("FLEETDM_API_TOKEN", "")
    missing = []
    if not base_url:
        missing.append("FLEETDM_BASE_URL")
    if not token:
        missing.append("FLEETDM_API_TOKEN")
    if missing:
        return CheckResult("connector:fleetdm", False, "Missing: " + ", ".join(missing), "error")

    try:
        _assert_read_only_fleet_request("GET", f"{base_url}/api/v1/fleet/hosts?query=ralph-watchman&per_page=1")
    except Exception as exc:
        return CheckResult("connector:fleetdm", False, f"Read-only guard failed: {type(exc).__name__}", "critical")

    if fleetdm_health_probe:
        probe = _run_fleetdm_health_probe(base_url, token, timeout_seconds)
        if probe["timeout"]:
            return CheckResult("connector:fleetdm", False, "Fleet API read-only health probe timed out", "error")
        if probe["returncode"] != 0:
            return CheckResult("connector:fleetdm", False, f"Fleet API read-only health probe failed with status {probe['returncode']}", "error")

    return CheckResult("connector:fleetdm", True, "Fleet API reachable with read-only guard")


def _run_fleetdm_health_probe(base_url: str, token: str, timeout_seconds: float) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/api/v1/fleet/me"
    try:
        _assert_read_only_fleet_request("GET", url)
    except Exception:
        return {"returncode": 403, "timeout": False}
    try:
        with httpx.Client(timeout=timeout_seconds) as client:
            response = client.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    except httpx.TimeoutException:
        return {"returncode": 124, "timeout": True}
    except httpx.HTTPError:
        return {"returncode": 1, "timeout": False}
    return {"returncode": response.status_code if response.status_code >= 400 else 0, "timeout": False}


def _check_system_standards_kb() -> CheckResult:
    health = standards_kb_health()
    if health["is_current"]:
        return CheckResult("system_standards_kb", True, str(health["detail"]))
    return CheckResult("system_standards_kb", False, str(health["detail"]), "warning")


def _check_cli_connector(name: str, executables: tuple[str, ...], args: tuple[str, ...], root: Path, timeout_seconds: float) -> CheckResult:
    executable = _first_available_executable(executables)
    if not executable:
        return CheckResult(f"connector:{name}", False, f"Missing executable: {'/'.join(executables)}", "error")

    result = _run_connector_command((executable, *args), root, timeout_seconds)
    if result["timeout"]:
        return CheckResult(f"connector:{name}", False, "Read-only health probe timed out", "error")
    if result["returncode"] != 0:
        return CheckResult(f"connector:{name}", False, f"Read-only health probe failed with exit {result['returncode']}", "error")
    return CheckResult(f"connector:{name}", True, "Read-only health probe passed")


def _first_available_executable(executables: tuple[str, ...]) -> str:
    for executable in executables:
        resolved = shutil.which(executable)
        if resolved:
            return resolved
    return ""


def _run_connector_command(command: tuple[str, ...], root: Path, timeout_seconds: float) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            command,
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"returncode": 124, "timeout": True}
    except Exception:
        return {"returncode": 1, "timeout": False}
    return {"returncode": proc.returncode, "timeout": False}


def _check_app_server_tool_connector(name: str, root: Path, timeout_seconds: float) -> CheckResult:
    server_name, tool_prefix = APP_SERVER_CONNECTORS[name]
    if not _is_tcp_listener_active(CODEX_APP_SERVER_HOST, CODEX_APP_SERVER_PORT):
        return CheckResult(f"connector:{name}", False, f"Codex app-server listener not running on {CODEX_APP_SERVER_URL}", "error")
    if not APP_SERVER_CLIENT.exists():
        return CheckResult(f"connector:{name}", False, "Codex app-server client missing", "error")
    command = (
        "python3",
        str(APP_SERVER_CLIENT),
        "mcpServerStatus/list",
        '{"detail":"toolsAndAuthOnly","limit":100}',
        "--timeout",
        str(max(1, int(timeout_seconds))),
    )
    try:
        proc = subprocess.run(
            command,
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout_seconds + 2,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CheckResult(f"connector:{name}", False, "App-server health probe timed out", "error")
    except Exception:
        return CheckResult(f"connector:{name}", False, "App-server health probe failed", "error")
    if proc.returncode != 0:
        return CheckResult(f"connector:{name}", False, f"App-server health probe failed with exit {proc.returncode}", "error")
    try:
        data = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return CheckResult(f"connector:{name}", False, "App-server health probe returned invalid JSON", "error")
    servers = data.get("result", {}).get("data", []) if isinstance(data, dict) else []
    server = next((item for item in servers if isinstance(item, dict) and item.get("name") == server_name), {})
    raw_tools = server.get("tools", {}) if isinstance(server, dict) else {}
    tool_names = tuple(raw_tools) if isinstance(raw_tools, dict) else ()
    matching_tools = [tool for tool in tool_names if not tool_prefix or str(tool).startswith(tool_prefix)]
    if not matching_tools:
        return CheckResult(f"connector:{name}", False, f"{server_name} tools unavailable in app-server", "error")
    return CheckResult(f"connector:{name}", True, f"{server_name} app-server tools available")


def _check_response_smoke() -> CheckResult:
    cases = {
        "how many systems does cvalenti have?": "device_lookup",
        "Check my system": "device_lookup",
        "The user is rudys": "device_lookup",
        "what is ZTNA?": "simple_question",
        "Users windows system will not boot": "endpoint_power_boot",
        "Why am I experience a flickering black screen?": "endpoint_peripheral",
        "how is my Codex session and MCP server health?": "codex_health",
    }
    failures = []
    for text, expected in cases.items():
        actual = analyze_intent(text).label
        if actual != expected:
            failures.append(f"{text!r} => {actual}, expected {expected}")

    fleet_source = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for cvalenti@nvidia.com",
        url="https://fleet.example/hosts/manage?query=cvalenti",
        snippet='{"lookup":"cvalenti@nvidia.com","count":1,"devices":[{"hostname":"NV-TEST1234","status":"online","platform":"windows","model":"ThinkPad","serial":"TEST1234","last_seen":"now"}]}',
        authority="FleetDMUserDevices",
    )
    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(fleet_source,),
            intent_label="device_lookup",
        )
    )
    if "*Choose a device*" not in rendered or "*Quick Answer*" in rendered:
        failures.append("device lookup renderer did not produce Choose a device layout")

    codex_rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(
                Source(
                    id="codex_local_health",
                    title="Codex local health",
                    url="",
                    snippet='{"allowed": false, "blocked_reason": "other_user_requested", "healthy": [], "warnings": [], "critical": []}',
                    authority="CodexLocalHealth",
                ),
            ),
            intent_label="codex_health",
        )
    )
    if "cannot check another user's Codex" not in codex_rendered or "requester-local Codex only" not in codex_rendered:
        failures.append("codex health renderer did not enforce local-only scope")

    bad_render = "\n".join(
        [
            "*Notification Check*",
            ":white_check_mark: *Recommended Steps*",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "2. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            ":link: *Internal sources*",
            "- <https://confluence.example/outlook|CLAUDE CODE - read outlook emails>",
        ]
    )
    bad_judge = judge_outgoing_response(bad_render, "app_notification", "Outlook stopped producing sounds for notifications")
    if bad_judge.ok:
        failures.append("outgoing response judge did not catch duplicate steps and noisy sources")

    source_mismatch_render = "\n".join(
        [
            "*Notification Check*",
            ":large_green_circle: *What I Found*",
            "This lines up with app-level and OS-level notification settings as the first checks.",
            ":white_check_mark: *Recommended Steps*",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "*Next Check*",
            "- Do you want me to check the app state and endpoint notification context next?",
            ":link: *Internal sources*",
            "- <https://confluence.example/slack|Slack>",
        ]
    )
    mismatch_judge = judge_outgoing_response(source_mismatch_render, "app_notification", "Outlook stopped producing sounds for notifications")
    if mismatch_judge.ok:
        failures.append("outgoing response judge did not catch Outlook/Slack source mismatch")

    source_blob_render = "\n".join(
        [
            "*Quick Answer*",
            "NVIDIA-HCL SRO Site Support Runbook V1.1: This article contains general overview about Major Incident Management process, Internal - Service Desk Major Incident Management Process - KB0020201 # Boot Issues (Blue Screen, Black Screen, Crashing).",
            ":link: *Internal sources*",
            "- <https://confluence.example/sro|NVIDIA-HCL SRO Site Support Runbook V1.1>",
        ]
    )
    source_blob_judge = judge_outgoing_response(
        source_blob_render,
        "simple_question",
        "Why am I experience a flickering black screen?",
    )
    if source_blob_judge.ok:
        failures.append("outgoing response judge did not catch black-screen source blob")

    legacy_render = "\n".join(
        [
            "*Notification Check*",
            ":large_green_circle: *What I Found*",
            "This lines up with app-level and OS-level notification settings as the first checks.",
            ":white_check_mark: *Recommended Steps*",
            "Here are the concrete next steps, in priority order:",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "*Next Check*",
            "- Do you want me to check the app state and endpoint notification context next?",
            ":link: *Internal sources*",
            "- <https://confluence.example/outlook|Internal Outlook Notification Runbook>",
        ]
    )
    legacy_judge = judge_outgoing_response(legacy_render, "app_notification", "Outlook stopped producing sounds for notifications")
    if legacy_judge.ok:
        failures.append("outgoing response judge did not catch legacy verbose active issue format")

    good_render = "\n".join(
        [
            "*Notification Check*",
            "*Next check:*",
            "- Which platform is affected: Mac or Windows?",
            "*Try this:*",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "*Why:*",
            "- This lines up with app notification settings, alert volume, output device, or OS notification permission.",
            "*Escalate if:*",
            "- App and OS notification settings are correct but alerts still fail, especially for multiple users.",
        ]
    )
    good_judge = judge_outgoing_response(good_render, "app_notification", "Outlook stopped producing sounds for notifications")
    if not good_judge.ok:
        failures.append("outgoing response judge rejected clean notification response: " + ", ".join(good_judge.reasons))

    stale_display_render = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="Confirm whether the flicker is on the built-in display, an external monitor, or both; then check dock/cable path, display settings, graphics driver/update state, and when the flicker starts.",
                        type=ClaimType.RECOMMENDED_STEP,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                    Claim(
                        claim="This looks like a display path issue, but the next step depends on whether it affects the built-in screen, an external monitor, or both.",
                        type=ClaimType.HYPOTHESIS,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                    Claim(
                        claim="Send the hostname so I can check device health, display/driver context, and recent endpoint state.",
                        type=ClaimType.QUESTION,
                        confidence=Confidence.NEEDS_MORE_EVIDENCE,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            ),
            sources=(
                Source(
                    id="src_1",
                    title="Internal - Dell Laptop Display Issues",
                    url="https://confluence.example/display",
                    snippet="Troubleshoot external monitor flicker by checking dock, cable, refresh rate, and driver state.",
                    authority="confluence",
                ),
            ),
            intent_label="endpoint_peripheral",
            context_text="Why am I experiencing a flickering black screen?\nexternal monitor",
        )
    )
    if "*Do this*" in stale_display_render or "*Internal source*" in stale_display_render or "Confirm whether the flicker" in stale_display_render:
        failures.append("display follow-up renderer leaked stale repeated-question format")
    display_judge = judge_outgoing_response(
        stale_display_render,
        "endpoint_peripheral",
        "Why am I experiencing a flickering black screen?\nexternal monitor",
        ("Internal - Dell Laptop Display Issues",),
    )
    if not display_judge.ok:
        failures.append("outgoing response judge rejected clean display follow-up: " + ", ".join(display_judge.reasons))

    fleet_health_source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/42",
        snippet=(
            "Fleet host: NV-PF5NX157; status: online; platform: windows; "
            "OS: Windows 11 Enterprise; model: ThinkPad X1 Carbon; "
            "disk available: 90%; failing policies: 0; critical failing policies: 0"
        ),
        authority="FleetDM",
    )
    fleet_continuation_cases = (
        ("endpoint_power_boot", "User's Windows system won't turn on or boot\nNV-PF5NX157", "Boot / Power Troubleshooting"),
        ("endpoint_peripheral", "Why am I experiencing a flickering black screen?\nexternal monitor\nNV-PF5NX157", "Display / Dock Troubleshooting"),
        ("endpoint_performance", "my laptop is overheating\nNV-PF5NX157", "Performance Check"),
        ("app_notification", "Outlook stopped producing sounds for notifications\nmac\nNV-PF5NX157", "Notification Check"),
        ("network_access", "GlobalProtect VPN keeps disconnecting\nNV-PF5NX157", "VPN / Network Check"),
        ("access_issue", "user lost access to an app on this laptop\nNV-PF5NX157", "Access Check"),
    )
    for intent_label, ticket_text, expected_title in fleet_continuation_cases:
        rendered_continuation = render_slack_response(
            BotResponse(
                answer=StructuredAnswer(confidence=Confidence.MEDIUM),
                sources=(fleet_health_source,),
                intent_label=intent_label,
                context_text=ticket_text,
            )
        )
        if expected_title not in rendered_continuation or "System Health" in rendered_continuation or "No immediate Fleet-backed action" in rendered_continuation:
            failures.append(f"Fleet continuation renderer stopped instead of troubleshooting for {intent_label}")
        continuation_judge = judge_outgoing_response(
            rendered_continuation,
            intent_label,
            ticket_text,
            ("Fleet device health - NV-PF5NX157",),
        )
        if not continuation_judge.ok:
            failures.append(f"outgoing response judge rejected Fleet continuation for {intent_label}: " + ", ".join(continuation_judge.reasons))

    if not asyncio.run(_request_gate_smoke()):
        failures.append("Slack request gate did not suppress a duplicate event retry")

    if failures:
        return CheckResult("response_smoke", False, "; ".join(failures), "critical")
    return CheckResult("response_smoke", True, "intent, render, outgoing quality, and duplicate request smoke checks passed")


async def _request_gate_smoke() -> bool:
    gate = RecentRequestGate(ttl_seconds=300)
    key = _event_dedupe_key(
        "message",
        {
            "channel": "D123",
            "user": "U123",
            "text": "Outlook stopped producing sounds for notifications",
            "ts": "1710000000.123",
            "client_msg_id": "abc-123",
        },
        {"event_id": "Ev123"},
    )
    return await gate.claim(key) and not await gate.claim(key)


def _check_slack_response_path() -> CheckResult:
    failures = run_response_path_canary()
    if failures:
        return CheckResult("slack_response_path", False, "; ".join(failures), "critical")
    return CheckResult("slack_response_path", True, "non-sending Slack response-path canary passed")


def _check_log_errors(socket_log: Path) -> CheckResult:
    if not socket_log.exists():
        return CheckResult("socket_log", True, "socket log missing; no errors scanned")
    text = _tail_text(socket_log, max_bytes=80000)
    hits = [pattern for pattern in ERROR_PATTERNS if pattern in text]
    if hits:
        if _slack_transport_recovered_after_traceback(text):
            return CheckResult(
                "socket_log",
                True,
                "recent Slack websocket reconnect recovered after transient transport traceback",
            )
        return CheckResult("socket_log", False, "Recent log contains: " + ", ".join(sorted(set(hits))), "error")
    return CheckResult("socket_log", True, "no recent error patterns")


def _slack_transport_recovered_after_traceback(text: str) -> bool:
    last_traceback = text.rfind("Traceback")
    if last_traceback == -1:
        return False
    recent = text[last_traceback:]
    recoverable_transport_error = (
        "WSServerHandshakeError" in recent
        and "Failed to connect" in recent
        and "Retrying" in recent
    )
    if not recoverable_transport_error:
        return False
    return (
        "A new session" in recent
        or "socket_mode_envelope_seen" in recent
        or "Bolt app is running" in recent
    )


def _needs_restart(checks: list[CheckResult]) -> bool:
    restart_names = {"socket_process", "runtime_contract", "socket_singleton", "response_smoke", "slack_response_path"}
    return any(not check.ok and check.name in restart_names for check in checks)


def _needs_app_server_start(checks: list[CheckResult]) -> bool:
    app_server_failed = any(not check.ok and check.name == "app_server_listener" for check in checks)
    app_connector_failed = any(not check.ok and check.name in {f"connector:{name}" for name in APP_SERVER_CONNECTORS} for check in checks)
    if not (app_server_failed or app_connector_failed):
        return False
    return not _is_tcp_listener_active(CODEX_APP_SERVER_HOST, CODEX_APP_SERVER_PORT)


def _replace_check(checks: list[CheckResult], replacement: CheckResult) -> list[CheckResult]:
    replaced = False
    updated: list[CheckResult] = []
    for check in checks:
        if check.name == replacement.name:
            updated.append(replacement)
            replaced = True
        else:
            updated.append(check)
    if not replaced:
        updated.append(replacement)
    return updated


def _restart_socket_mode(config: WatchmanConfig) -> bool:
    log_path = config.root / "logs" / "socket_mode.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    _stop_socket_mode_processes(config.root, config.resolved_pid_file())
    try:
        with log_path.open("ab") as log:
            proc = subprocess.Popen(
                ["python3", "-m", "ralph.socket_mode"],
                cwd=config.root,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        config.resolved_pid_file().write_text(str(proc.pid), encoding="utf-8")
        time.sleep(2)
        os.kill(proc.pid, 0)
        return True
    except Exception:
        return False


def _stop_socket_mode_processes(root: Path, pid_file: Path) -> None:
    candidates = _socket_mode_pids(root)
    file_pid = _pid_from_file(pid_file)
    if file_pid is not None and file_pid not in candidates:
        candidates.append(file_pid)
    for pid in sorted(set(candidates)):
        _terminate_pid(pid, timeout_seconds=3.0)


def _terminate_pid(pid: int, timeout_seconds: float) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return True
    return False


def _start_codex_app_server_listener(config: WatchmanConfig) -> bool:
    if _is_tcp_listener_active(CODEX_APP_SERVER_HOST, CODEX_APP_SERVER_PORT):
        return True
    executable = shutil.which("codex")
    if not executable:
        return False
    log_path = config.resolved_app_server_log()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with log_path.open("ab") as log:
            proc = subprocess.Popen(
                [executable, "app-server", "--listen", CODEX_APP_SERVER_URL],
                cwd=config.root,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        config.resolved_app_server_pid_file().write_text(str(proc.pid), encoding="utf-8")
        for _ in range(10):
            if _is_tcp_listener_active(CODEX_APP_SERVER_HOST, CODEX_APP_SERVER_PORT):
                return True
            time.sleep(0.5)
        return False
    except Exception:
        return False


def _write_report(config: WatchmanConfig, report: WatchmanReport) -> None:
    watchman_dir = config.resolved_watchman_dir()
    watchman_dir.mkdir(parents=True, exist_ok=True)
    payload = report.to_dict()
    (watchman_dir / "status.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    with (watchman_dir / "events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True) + "\n")



def _write_exception_report(config: WatchmanConfig, exc: Exception) -> None:
    report = WatchmanReport(
        ok=False,
        checks=[
            CheckResult(
                "watchman_loop",
                False,
                f"Watchman check raised {type(exc).__name__}; loop will continue",
                "critical",
            )
        ],
        actions=["watchman_exception_captured"],
        timestamp=_utc_timestamp(),
    )
    _write_report(config, report)


def _load_env(env_file: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip("'\"")
    return env


def _env_for_config(config: WatchmanConfig) -> dict[str, str]:
    env_file = config.root / ".env"
    return _load_env(env_file) if env_file.exists() else {}


def _csv_list(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


def _ordered_unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _is_tcp_listener_active(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _tail_text(path: Path, max_bytes: int) -> str:
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size > max_bytes:
            handle.seek(size - max_bytes)
        return handle.read().decode("utf-8", errors="replace")


def _utc_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
