import json
import os

import pytest

from ralph import watchman
from ralph.watchman_report import build_daily_report
from ralph.watchman import CheckResult, WatchmanConfig, run_once


@pytest.fixture(autouse=True)
def _stub_socket_singleton(monkeypatch):
    monkeypatch.setattr(
        watchman,
        "_check_socket_singleton",
        lambda root, pid_file: CheckResult("socket_singleton", True, "test singleton"),
    )


def test_watchman_checks_all_expected_connectors_read_only(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "SLACK_APP_TOKEN=xapp-test",
                "SLACK_BOT_TOKEN=xoxb-test",
                "ENABLE_FLEETDM_RETRIEVAL=true",
                "FLEETDM_BASE_URL=https://fleet.example",
                "FLEETDM_API_TOKEN=fleet-token",
                "WATCHMAN_CONNECTOR_SOURCES=slack,fleetdm,glean,sharepoint,confluence,rovo,databricks,servicenow",
            ]
        ),
        encoding="utf-8",
    )
    commands: list[tuple[str, ...]] = []

    monkeypatch.setattr(watchman, "_first_available_executable", lambda executables: f"/usr/bin/{executables[0]}")
    monkeypatch.setattr(watchman, "_is_tcp_listener_active", lambda host, port: True)
    monkeypatch.setattr(watchman, "_run_slack_bot_auth_test", lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )
    monkeypatch.setattr(
        watchman,
        "_check_app_server_tool_connector",
        lambda name, root, timeout_seconds: CheckResult(f"connector:{name}", True, f"{name} app-server tools available"),
    )

    def fake_run(command, root, timeout_seconds):
        commands.append(command)
        return {"returncode": 0, "timeout": False}

    monkeypatch.setattr(watchman, "_run_connector_command", fake_run)

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
            fleetdm_health_probe=False,
        )
    )

    assert report.ok
    connector_names = {check.name for check in report.checks if check.name.startswith("connector:")}
    assert connector_names == {
        "connector:slack",
        "connector:fleetdm",
        "connector:glean",
        "connector:sharepoint",
        "connector:confluence",
        "connector:rovo",
        "connector:databricks",
        "connector:servicenow",
    }
    assert ("slack-cli", "auth", "status") in commands
    assert ("/usr/bin/glean-cli", "health") in commands
    assert ("/usr/bin/sharepoint-cli", "health") in commands
    assert ("/usr/bin/confluence-cli", "auth", "status") in commands
    assert ("/usr/bin/rovo-cli", "auth", "status") in commands
    assert ("/usr/bin/databricks-cli", "health") in commands

    status = json.loads((tmp_path / "watchman" / "status.json").read_text(encoding="utf-8"))
    assert status["ok"] is True


def test_watchman_supports_optional_collaboration_connectors_when_explicit(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "SLACK_APP_TOKEN=xapp-test",
                "SLACK_BOT_TOKEN=xoxb-test",
                "WATCHMAN_CONNECTOR_SOURCES=teams,outlook_email,outlook_calendar",
            ]
        ),
        encoding="utf-8",
    )
    commands: list[tuple[str, ...]] = []
    monkeypatch.setattr(watchman, "_first_available_executable", lambda executables: f"/usr/bin/{executables[0]}")
    monkeypatch.setattr(watchman, "_run_connector_command", lambda command, root, timeout_seconds: commands.append(command) or {"returncode": 0, "timeout": False})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    assert report.ok
    assert ("/usr/bin/teams-cli", "auth", "status", "--json") in commands
    assert ("/usr/bin/outlook-cli", "auth", "status", "--json") in commands
    assert ("/usr/bin/calendar-cli", "auth", "status", "--json") in commands


def test_watchman_marks_shared_app_server_listener_for_app_backed_connectors(monkeypatch):
    monkeypatch.setattr(watchman, "_is_tcp_listener_active", lambda host, port: False)

    down = watchman._check_app_server_listener(("rovo", "servicenow"))

    assert not down.ok
    assert down.name == "app_server_listener"
    assert "rovo, servicenow" in down.detail

    monkeypatch.setattr(watchman, "_is_tcp_listener_active", lambda host, port: True)

    up = watchman._check_app_server_listener(("rovo", "servicenow"))

    assert up.ok
    assert "Codex app-server listener active" in up.detail


def test_watchman_does_not_auto_probe_databricks_just_because_cli_exists(monkeypatch):
    monkeypatch.setattr(watchman.shutil, "which", lambda executable: "/usr/bin/databricks-cli" if executable == "databricks-cli" else None)

    connectors = watchman._expected_connectors({"CLI_RETRIEVAL_SOURCES": "glean,sharepoint,confluence,rovo"})

    assert "databricks" not in connectors


def test_watchman_flags_connector_health_failure(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "SLACK_APP_TOKEN=xapp-test",
                "SLACK_BOT_TOKEN=xoxb-test",
                "WATCHMAN_CONNECTOR_SOURCES=glean",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(watchman, "_first_available_executable", lambda executables: f"/usr/bin/{executables[0]}")
    monkeypatch.setattr(watchman, "_run_connector_command", lambda command, root, timeout_seconds: {"returncode": 1, "timeout": False})
    monkeypatch.setattr(watchman, "_run_slack_bot_auth_test", lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    assert not report.ok
    assert any(check.name == "connector:glean" and not check.ok for check in report.checks)


def test_watchman_flags_recent_socket_errors(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "SLACK_APP_TOKEN=xapp-test",
                "SLACK_BOT_TOKEN=xoxb-test",
                "WATCHMAN_CONNECTOR_SOURCES=slack",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "socket.log").write_text("SlackApiError channel_not_found\n", encoding="utf-8")
    monkeypatch.setattr(watchman, "_run_slack_bot_auth_test", lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    assert not report.ok
    assert any(check.name == "socket_log" and not check.ok for check in report.checks)


def test_watchman_downgrades_slow_slack_cli_when_bot_token_is_healthy(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "SLACK_APP_TOKEN=xapp-test",
                "SLACK_BOT_TOKEN=xoxb-test",
                "WATCHMAN_CONNECTOR_SOURCES=slack",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(watchman.shutil, "which", lambda executable: f"/usr/bin/{executable}" if executable == "slack-cli" else None)
    monkeypatch.setattr(watchman, "_run_slack_bot_auth_test", lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""})
    monkeypatch.setattr(watchman, "_run_connector_command", lambda command, root, timeout_seconds: {"returncode": 124, "timeout": True})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    assert report.ok
    slack_check = next(check for check in report.checks if check.name == "connector:slack")
    assert slack_check.severity == "warning"
    assert "bot token healthy" in slack_check.detail


def test_watchman_flags_missing_live_slack_scope(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "SLACK_APP_TOKEN=xapp-test",
                "SLACK_BOT_TOKEN=xoxb-test",
                "WATCHMAN_CONNECTOR_SOURCES=slack",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        watchman,
        "_run_slack_bot_auth_test",
        lambda bot_token, timeout_seconds: {
            "returncode": 0,
            "timeout": False,
            "error": "",
            "scope_probe_available": True,
            "scopes": tuple(scope for scope in watchman.SLACK_REQUIRED_BOT_SCOPES if scope != "channels:history"),
        },
    )
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    assert not report.ok
    slack_check = next(check for check in report.checks if check.name == "connector:slack")
    assert slack_check.severity == "error"
    assert "channels:history" in slack_check.detail


def test_watchman_tracks_system_standards_kb_as_warning(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "SLACK_APP_TOKEN=xapp-test",
                "SLACK_BOT_TOKEN=xoxb-test",
                "WATCHMAN_CONNECTOR_SOURCES=slack",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(watchman, "_run_slack_bot_auth_test", lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    standards_check = next(check for check in report.checks if check.name == "system_standards_kb")
    assert report.ok
    assert standards_check.severity == "warning"
    assert "KB0021722" in standards_check.detail


def test_daily_report_groups_runtime_and_connectors(tmp_path):
    watchman_dir = tmp_path / "watchman"
    watchman_dir.mkdir()
    payload = {
        "ok": False,
        "timestamp": "2026-05-14T20:00:00Z",
        "actions": ["restarted_socket_mode"],
        "checks": [
            {"name": "socket_process", "ok": True, "detail": "PID running", "severity": "info"},
            {"name": "connector:glean", "ok": True, "detail": "Read-only health probe passed", "severity": "info"},
            {"name": "connector:rovo", "ok": False, "detail": "Read-only health probe failed with exit 1", "severity": "error"},
        ],
    }
    (watchman_dir / "status.json").write_text(json.dumps(payload), encoding="utf-8")
    (watchman_dir / "events.jsonl").write_text(json.dumps(payload) + "\n", encoding="utf-8")

    report = build_daily_report(watchman_dir, now=1_768_000_000)

    assert not report.ok
    assert "*Runtime*" in report.text
    assert "*Connectors*" in report.text
    assert "OK: glean" in report.text
    assert "ERROR: rovo" in report.text
    assert "restarted_socket_mode" in report.text


def test_watchman_loop_records_exception_and_continues(tmp_path, monkeypatch):
    calls = []

    def fake_run_once(config):
        calls.append(config)
        if len(calls) == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(watchman, "run_once", fake_run_once)
    monkeypatch.setattr(watchman.time, "sleep", lambda seconds: None)

    config = WatchmanConfig(root=tmp_path, watchman_dir=tmp_path / "watchman")
    watchman.run_loop(config, max_iterations=2)

    assert len(calls) == 2
    status = json.loads((tmp_path / "watchman" / "status.json").read_text(encoding="utf-8"))
    assert status["checks"][0]["name"] == "watchman_loop"
    assert status["actions"] == ["watchman_exception_captured"]


def _write_minimal_runtime(tmp_path):
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "slack-app-manifest.socket-mode.yaml").write_text(
        "\n".join(
            [
                "settings:",
                "  socket_mode_enabled: true",
                "oauth_config:",
                "  scopes:",
                "    bot:",
                "      - commands",
                "      - chat:write",
                "      - app_mentions:read",
                "      - im:history",
                "      - users:read",
                "      - users:read.email",
                "      - files:read",
                "      - mpim:history",
                "      - channels:history",
                "event_subscriptions:",
                "  bot_events:",
                "    - app_mention",
                "    - message.im",
                "    - message.mpim",
                "    - message.channels",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / ".ralph.pid").write_text(str(os.getpid()), encoding="utf-8")
    (tmp_path / "socket.log").write_text("ok\n", encoding="utf-8")


def test_watchman_restarts_socket_when_runtime_contract_fails():
    checks = [
        CheckResult("socket_process", True, "PID running"),
        CheckResult("runtime_contract", False, "Socket process cwd mismatch", "critical"),
    ]

    assert watchman._needs_restart(checks)


def test_watchman_rechecks_runtime_contract_after_socket_restart(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    pid_file = tmp_path / ".ralph.pid"
    pid_file.write_text("111", encoding="utf-8")
    (tmp_path / ".env").write_text(
        "\n".join(["SLACK_APP_TOKEN=xapp-test", "SLACK_BOT_TOKEN=xoxb-test", "WATCHMAN_CONNECTOR_SOURCES=slack"]),
        encoding="utf-8",
    )
    checked_pids: list[str] = []

    def fake_runtime_contract(root, pid_file):
        pid = pid_file.read_text(encoding="utf-8").strip()
        checked_pids.append(pid)
        if pid == "111":
            return CheckResult("runtime_contract", False, "PID 111 cannot be inspected", "critical")
        return CheckResult("runtime_contract", True, f"PID {pid} contract ok")

    def fake_restart(config):
        config.resolved_pid_file().write_text("222", encoding="utf-8")
        return True

    def fake_process(pid_file):
        pid = pid_file.read_text(encoding="utf-8").strip()
        return CheckResult("socket_process", True, f"PID {pid} running")

    monkeypatch.setattr(watchman, "_check_process", fake_process)
    monkeypatch.setattr(watchman, "_check_runtime_contract", fake_runtime_contract)
    monkeypatch.setattr(watchman, "_restart_socket_mode", fake_restart)
    monkeypatch.setattr(
        watchman,
        "_run_slack_bot_auth_test",
        lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""},
    )
    monkeypatch.setattr(watchman.shutil, "which", lambda executable: None)
    monkeypatch.setattr(watchman, "run_response_path_canary", lambda: ())

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=pid_file,
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
            self_heal=True,
        )
    )

    assert report.ok
    assert report.actions == ["restarted_socket_mode"]
    assert checked_pids == ["111", "222"]
    runtime_check = next(check for check in report.checks if check.name == "runtime_contract")
    assert runtime_check.ok
    assert "222" in runtime_check.detail



def test_watchman_runs_non_sending_slack_response_path_canary(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(["SLACK_APP_TOKEN=xapp-test", "SLACK_BOT_TOKEN=xoxb-test", "WATCHMAN_CONNECTOR_SOURCES=slack"]),
        encoding="utf-8",
    )
    monkeypatch.setattr(watchman, "_run_slack_bot_auth_test", lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )
    monkeypatch.setattr(watchman, "run_response_path_canary", lambda: ())

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    assert report.ok
    check = next(check for check in report.checks if check.name == "slack_response_path")
    assert check.ok


def test_watchman_fails_readiness_when_slack_response_path_canary_fails(tmp_path, monkeypatch):
    _write_minimal_runtime(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(["SLACK_APP_TOKEN=xapp-test", "SLACK_BOT_TOKEN=xoxb-test", "WATCHMAN_CONNECTOR_SOURCES=slack"]),
        encoding="utf-8",
    )
    monkeypatch.setattr(watchman, "_run_slack_bot_auth_test", lambda bot_token, timeout_seconds: {"returncode": 0, "timeout": False, "error": ""})
    monkeypatch.setattr(
        watchman,
        "_check_runtime_contract",
        lambda root, pid_file: CheckResult("runtime_contract", True, "test socket contract"),
    )
    monkeypatch.setattr(watchman, "run_response_path_canary", lambda: ("DM response path did not edit exactly one working message",))

    report = run_once(
        WatchmanConfig(
            root=tmp_path,
            pid_file=tmp_path / ".ralph.pid",
            socket_log=tmp_path / "socket.log",
            watchman_dir=tmp_path / "watchman",
        )
    )

    assert not report.ok
    check = next(check for check in report.checks if check.name == "slack_response_path")
    assert not check.ok
    assert check.severity == "critical"
    assert "edit exactly one working message" in check.detail


def test_watchman_restarts_socket_when_slack_response_path_canary_fails():
    checks = [
        CheckResult("socket_process", True, "PID running"),
        CheckResult("slack_response_path", False, "quality gate failed", "critical"),
    ]

    assert watchman._needs_restart(checks)


def test_watchman_allows_recovered_slack_transport_traceback(tmp_path):
    socket_log = tmp_path / "socket.log"
    socket_log.write_text(
        "Traceback\n"
        "aiohttp.client_exceptions.WSServerHandshakeError: 408\n"
        "Failed to connect (error: 408); Retrying...\n"
        "A new session (s_test) has been established\n",
        encoding="utf-8",
    )

    check = watchman._check_log_errors(socket_log)

    assert check.ok
    assert "recovered" in check.detail


def test_watchman_still_blocks_unrecovered_socket_traceback(tmp_path):
    socket_log = tmp_path / "socket.log"
    socket_log.write_text(
        "Traceback\n"
        "ValueError: response renderer failed\n",
        encoding="utf-8",
    )

    check = watchman._check_log_errors(socket_log)

    assert not check.ok
    assert check.severity == "error"


def test_watchman_restarts_socket_when_duplicate_listener_check_fails():
    checks = [
        CheckResult("socket_process", True, "PID running"),
        CheckResult("socket_singleton", False, "Multiple Ralph Socket Mode listeners running", "critical"),
    ]

    assert watchman._needs_restart(checks)


def test_watchman_socket_restart_stops_existing_socket_listeners(tmp_path, monkeypatch):
    config = WatchmanConfig(root=tmp_path, pid_file=tmp_path / ".ralph.pid")
    config.resolved_pid_file().write_text("111", encoding="utf-8")
    stopped: list[int] = []

    class DummyProcess:
        pid = 333

    monkeypatch.setattr(watchman, "_socket_mode_pids", lambda root: [111, 222])
    monkeypatch.setattr(watchman, "_terminate_pid", lambda pid, timeout_seconds: stopped.append(pid) or True)
    monkeypatch.setattr(watchman.subprocess, "Popen", lambda *args, **kwargs: DummyProcess())
    monkeypatch.setattr(watchman.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(watchman.os, "kill", lambda pid, sig: None)

    assert watchman._restart_socket_mode(config)
    assert stopped == [111, 222]
    assert config.resolved_pid_file().read_text(encoding="utf-8") == "333"
