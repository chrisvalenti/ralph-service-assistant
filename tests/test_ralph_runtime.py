import importlib.util
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _load_runtime_module():
    module_path = Path(__file__).resolve().parents[1] / "scripts" / "ralph_runtime.py"
    spec = importlib.util.spec_from_file_location("ralph_runtime", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_running_pid_from_file_accepts_live_pid(tmp_path):
    runtime = _load_runtime_module()
    pid_file = tmp_path / ".ralph_watchman.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    assert runtime.running_pid_from_file(pid_file) == os.getpid()


def test_running_pid_from_file_rejects_dead_pid(tmp_path, monkeypatch):
    runtime = _load_runtime_module()
    pid_file = tmp_path / ".ralph_watchman.pid"
    pid_file.write_text("999999", encoding="utf-8")

    def fake_kill(pid, signal):
        raise OSError("no such process")

    monkeypatch.setattr(runtime.os, "kill", fake_kill)

    assert runtime.running_pid_from_file(pid_file) is None


def test_status_age_seconds_parses_watchman_timestamp():
    runtime = _load_runtime_module()
    timestamp = datetime.now(timezone.utc) - timedelta(seconds=15)
    status = {"timestamp": timestamp.strftime("%Y-%m-%dT%H:%M:%SZ")}

    assert runtime.status_age_seconds(status) < 30


def test_failed_health_checks_returns_error_and_critical_only():
    runtime = _load_runtime_module()
    status = {
        "checks": [
            {"name": "warning", "ok": False, "severity": "warning"},
            {"name": "error", "ok": False, "severity": "error"},
            {"name": "critical", "ok": False, "severity": "critical"},
            {"name": "healthy", "ok": True, "severity": "critical"},
        ]
    }

    assert [check["name"] for check in runtime.failed_health_checks(status)] == ["error", "critical"]



def test_watchman_report_is_stale_when_status_age_exceeds_limit(tmp_path):
    runtime = _load_runtime_module()
    status_file = tmp_path / "status.json"
    old_timestamp = datetime.now(timezone.utc) - timedelta(seconds=120)
    status_file.write_text(
        '{"timestamp": "' + old_timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '"}',
        encoding="utf-8",
    )
    runtime.WATCHMAN_STATUS_FILE = status_file

    assert runtime.watchman_report_is_stale(90)


def test_watchman_report_is_stale_when_report_is_missing(tmp_path):
    runtime = _load_runtime_module()
    runtime.WATCHMAN_STATUS_FILE = tmp_path / "missing-status.json"

    assert runtime.watchman_report_is_stale(90)


def test_supervisor_heartbeat_is_stale_when_status_is_missing(tmp_path):
    runtime = _load_runtime_module()
    runtime.SUPERVISOR_STATUS_FILE = tmp_path / "missing-supervisor-status.json"

    assert runtime.supervisor_heartbeat_is_stale(90)


def test_print_status_liveness_requires_supervisor_heartbeat(tmp_path, monkeypatch, capsys):
    runtime = _load_runtime_module()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    runtime.WATCHMAN_STATUS_FILE = tmp_path / "status.json"
    runtime.SUPERVISOR_STATUS_FILE = tmp_path / "supervisor_status.json"
    runtime.WATCHMAN_STATUS_FILE.write_text('{"ok": true, "timestamp": "' + now + '", "checks": []}', encoding="utf-8")
    runtime.SUPERVISOR_STATUS_FILE.write_text('{"ok": true, "timestamp": "' + now + '"}', encoding="utf-8")
    runtime.SUPERVISOR_PID_FILE = tmp_path / ".ralph_supervisor.pid"
    runtime.WATCHMAN_PID_FILE = tmp_path / ".ralph_watchman.pid"
    runtime.SOCKET_PID_FILE = tmp_path / ".ralph.pid"
    runtime.SUPERVISOR_PID_FILE.write_text("111", encoding="utf-8")
    runtime.WATCHMAN_PID_FILE.write_text("222", encoding="utf-8")
    runtime.SOCKET_PID_FILE.write_text("333", encoding="utf-8")

    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: None if path == runtime.SUPERVISOR_PID_FILE else 999)

    assert runtime.print_status(90, require_green_report=False) == 2
    assert "Supervisor: not running" in capsys.readouterr().out


def test_ensure_watchman_running_starts_monitor_when_missing(monkeypatch):
    runtime = _load_runtime_module()
    calls = []

    class DummyProcess:
        pid = 12345

    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: None)
    monkeypatch.setattr(runtime, "watchman_report_is_stale", lambda max_age: False)
    monkeypatch.setattr(runtime, "start_watchman_process", lambda interval: calls.append(interval) or DummyProcess())

    ok, detail = runtime.ensure_watchman_running(30, 90)

    assert ok
    assert calls == [30]
    assert "Watchman started PID 12345" == detail


def test_ensure_watchman_running_restarts_stale_monitor(monkeypatch):
    runtime = _load_runtime_module()
    terminated = []
    started = []

    class DummyProcess:
        pid = 45678

    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: 11111)
    monkeypatch.setattr(runtime, "watchman_report_is_stale", lambda max_age: True)
    monkeypatch.setattr(runtime, "terminate_pid", lambda pid, timeout_seconds: terminated.append((pid, timeout_seconds)) or True)
    monkeypatch.setattr(runtime, "start_watchman_process", lambda interval: started.append(interval) or DummyProcess())

    ok, detail = runtime.ensure_watchman_running(30, 90)

    assert ok
    assert terminated == [(11111, 3.0)]
    assert started == [30]
    assert detail == "Watchman started PID 45678"



def test_supervise_runtime_rejects_existing_supervisor(monkeypatch, capsys):
    runtime = _load_runtime_module()
    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: 12345 if path == runtime.SUPERVISOR_PID_FILE else None)

    assert runtime.supervise_runtime(30, 90, max_iterations=1) == 2
    assert "Another Ralph supervisor is already running" in capsys.readouterr().out



def test_stop_supervisor_stops_only_supervisor(monkeypatch, capsys):
    runtime = _load_runtime_module()
    terminated = []
    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: 24680 if path == runtime.SUPERVISOR_PID_FILE else None)
    monkeypatch.setattr(runtime, "terminate_pid", lambda pid, timeout_seconds: terminated.append((pid, timeout_seconds)) or True)

    assert runtime.stop_supervisor() == 0
    assert terminated == [(24680, 5.0)]
    assert "Stopped Ralph supervisor PID 24680" in capsys.readouterr().out


def test_stop_supervisor_is_noop_when_missing(monkeypatch, capsys):
    runtime = _load_runtime_module()
    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: None)

    assert runtime.stop_supervisor() == 0
    assert "not running" in capsys.readouterr().out

def test_stop_all_stops_supervisor_watchman_and_socket(monkeypatch, capsys):
    runtime = _load_runtime_module()
    pid_by_file = {
        runtime.SUPERVISOR_PID_FILE: 111,
        runtime.WATCHMAN_PID_FILE: 222,
        runtime.SOCKET_PID_FILE: 333,
    }
    terminated = []
    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: pid_by_file.get(path))
    monkeypatch.setattr(runtime, "terminate_pid", lambda pid, timeout_seconds: terminated.append((pid, timeout_seconds)) or True)

    assert runtime.stop_all() == 0
    assert terminated == [(111, 5.0), (222, 5.0), (333, 5.0)]
    output = capsys.readouterr().out
    assert "Stopped Ralph supervisor PID 111" in output
    assert "Stopped Ralph Watchman monitor PID 222" in output
    assert "Stopped Ralph Socket listener PID 333" in output


def test_stop_all_reports_failure(monkeypatch):
    runtime = _load_runtime_module()
    monkeypatch.setattr(runtime, "running_pid_from_file", lambda path: 444 if path == runtime.SOCKET_PID_FILE else None)
    monkeypatch.setattr(runtime, "terminate_pid", lambda pid, timeout_seconds: False)

    assert runtime.stop_all() == 2
