import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


def _load_guardian_module():
    module_path = Path(__file__).resolve().parents[1] / "scripts" / "ralph_guardian.py"
    spec = importlib.util.spec_from_file_location("ralph_guardian", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _timestamp(seconds_ago: int = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_status_age_seconds_returns_none_for_missing_timestamp():
    guardian = _load_guardian_module()

    assert guardian.status_age_seconds({}) is None


def test_guardian_heartbeat_is_stale_when_status_missing(tmp_path, monkeypatch):
    guardian = _load_guardian_module()
    monkeypatch.setattr(guardian, "GUARDIAN_STATUS_FILE", tmp_path / "missing.json")

    assert guardian.guardian_heartbeat_is_stale(90)


def test_supervisor_heartbeat_is_stale_when_status_missing(tmp_path, monkeypatch):
    guardian = _load_guardian_module()
    monkeypatch.setattr(guardian, "SUPERVISOR_STATUS_FILE", tmp_path / "missing.json")

    assert guardian.supervisor_heartbeat_is_stale(90)


def test_ensure_supervisor_running_returns_healthy_when_pid_and_heartbeat_are_fresh(monkeypatch):
    guardian = _load_guardian_module()
    monkeypatch.setattr(guardian, "running_pid_from_file", lambda path: 24680)
    monkeypatch.setattr(guardian, "supervisor_heartbeat_is_stale", lambda max_age: False)

    ok, detail, action = guardian.ensure_supervisor_running(30, 90)

    assert ok
    assert "Supervisor healthy PID 24680" == detail
    assert action == ""


def test_ensure_supervisor_running_starts_runtime_when_supervisor_missing(monkeypatch):
    guardian = _load_guardian_module()
    calls = []
    pids = iter([None, 13579])

    class DummyCompleted:
        returncode = 0

    monkeypatch.setattr(guardian, "running_pid_from_file", lambda path: next(pids))
    monkeypatch.setattr(guardian, "supervisor_heartbeat_is_stale", lambda max_age: True)
    monkeypatch.setattr(guardian.subprocess, "run", lambda command, **kwargs: calls.append(command) or DummyCompleted())

    ok, detail, action = guardian.ensure_supervisor_running(30, 90)

    assert ok
    assert action == "started_supervisor"
    assert "scripts/ralph_runtime.py" in calls[0]
    assert "Supervisor recovered PID 13579" in detail


def test_ensure_supervisor_running_reports_failed_start(monkeypatch):
    guardian = _load_guardian_module()

    class DummyCompleted:
        returncode = 2

    monkeypatch.setattr(guardian, "running_pid_from_file", lambda path: None)
    monkeypatch.setattr(guardian, "supervisor_heartbeat_is_stale", lambda max_age: True)
    monkeypatch.setattr(guardian.subprocess, "run", lambda command, **kwargs: DummyCompleted())

    ok, detail, action = guardian.ensure_supervisor_running(30, 90)

    assert not ok
    assert action == "supervisor_start_failed"
    assert "exit 2" in detail


def test_write_guardian_status_records_interval_and_actions(tmp_path, monkeypatch):
    guardian = _load_guardian_module()
    status_file = tmp_path / "watchman" / "guardian_status.json"
    monkeypatch.setattr(guardian, "GUARDIAN_STATUS_FILE", status_file)
    monkeypatch.setattr(guardian, "SUPERVISOR_PID_FILE", tmp_path / ".ralph_supervisor.pid")

    guardian._write_guardian_status(True, "healthy", 30, ["started_supervisor"])

    payload = status_file.read_text(encoding="utf-8")
    assert '"interval_seconds": 30' in payload
    assert '"started_supervisor"' in payload


def test_validate_interval_requires_sub_minute_cadence():
    guardian = _load_guardian_module()

    with pytest.raises(SystemExit):
        guardian._validate_interval(61)
