import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _load_pulse_module():
    module_path = Path(__file__).resolve().parents[1] / "scripts" / "ralph_pulse.py"
    spec = importlib.util.spec_from_file_location("ralph_pulse", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_runtime_files(root: Path, *, timestamp: datetime | None = None, slack_ok: bool = True) -> None:
    timestamp = timestamp or datetime.now(timezone.utc)
    watchman_dir = root / "logs" / "watchman"
    watchman_dir.mkdir(parents=True)
    for name in (".ralph_guardian.pid", ".ralph_supervisor.pid", ".ralph_watchman.pid", ".ralph.pid"):
        (root / name).write_text(str(os.getpid()), encoding="utf-8")
    (watchman_dir / "guardian_status.json").write_text(
        '{"timestamp":"' + timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '","interval_seconds":30}',
        encoding="utf-8",
    )
    (watchman_dir / "supervisor_status.json").write_text(
        '{"timestamp":"' + timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '","interval_seconds":30}',
        encoding="utf-8",
    )
    slack_check = '{"name":"connector:slack","ok":true,"detail":"healthy","severity":"info"}'
    if not slack_ok:
        slack_check = '{"name":"connector:slack","ok":false,"detail":"Slack bot token missing live scopes: channels:history","severity":"error"}'
    status_payload = '{"ok":true,"timestamp":"' + timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '","checks":[' + slack_check + ']}'
    (watchman_dir / "status.json").write_text(status_payload, encoding="utf-8")
    previous = timestamp - timedelta(seconds=30)
    (watchman_dir / "events.jsonl").write_text(
        '{"timestamp":"' + previous.strftime("%Y-%m-%dT%H:%M:%SZ") + '"}\n' + status_payload + "\n",
        encoding="utf-8",
    )


def _write_autostart(path: Path, root: Path, interval: int = 30) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'Exec=/usr/bin/python3 "{root / "scripts" / "ralph_guardian.py"}" start --interval {interval}\n',
        encoding="utf-8",
    )


def _stub_socket_checks(pulse) -> None:
    pulse.check_socket_contract = lambda root, pid_file: pulse.PulseCheck("socket_contract", True, "test contract")
    pulse.check_socket_singleton = lambda root, pid_file: pulse.PulseCheck("socket_singleton", True, "test singleton")


def test_pulse_report_is_ready_when_runtime_and_autostart_are_healthy(tmp_path):
    pulse = _load_pulse_module()
    _write_runtime_files(tmp_path)
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert report.runtime_ok
    assert report.ready


def test_pulse_report_separates_runtime_from_slack_scope_blocker(tmp_path):
    pulse = _load_pulse_module()
    _write_runtime_files(tmp_path, slack_ok=False)
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert report.runtime_ok
    assert not report.ready
    blocker = next(check for check in report.checks if check.name == "slack_channel_followups")
    assert "channels:history" in blocker.detail


def test_pulse_report_fails_runtime_when_heartbeat_is_stale(tmp_path):
    pulse = _load_pulse_module()
    old_timestamp = datetime.now(timezone.utc) - timedelta(seconds=240)
    _write_runtime_files(tmp_path, timestamp=old_timestamp)
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert not report.runtime_ok
    stale = next(check for check in report.checks if check.name == "supervisor_heartbeat")
    assert "stale" in stale.detail


def test_pulse_report_fails_runtime_when_guardian_is_missing(tmp_path):
    pulse = _load_pulse_module()
    _write_runtime_files(tmp_path)
    (tmp_path / ".ralph_guardian.pid").unlink()
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert not report.runtime_ok
    guardian = next(check for check in report.checks if check.name == "guardian_process")
    assert guardian.detail == "not running"


def test_pulse_report_fails_runtime_when_guardian_heartbeat_is_stale(tmp_path):
    pulse = _load_pulse_module()
    _write_runtime_files(tmp_path)
    old_timestamp = datetime.now(timezone.utc) - timedelta(seconds=240)
    (tmp_path / "logs" / "watchman" / "guardian_status.json").write_text(
        '{"timestamp":"' + old_timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '","interval_seconds":30}',
        encoding="utf-8",
    )
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert not report.runtime_ok
    stale = next(check for check in report.checks if check.name == "guardian_heartbeat")
    assert "stale" in stale.detail


def test_pulse_report_requires_sub_minute_autostart_interval(tmp_path):
    pulse = _load_pulse_module()
    _write_runtime_files(tmp_path)
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path, interval=120)

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert report.runtime_ok
    assert not report.ready
    startup = next(check for check in report.checks if check.name == "startup_recovery")
    assert "too slow" in startup.detail


def test_pulse_report_surfaces_non_slack_watchman_blockers(tmp_path):
    pulse = _load_pulse_module()
    timestamp = datetime.now(timezone.utc)
    _write_runtime_files(tmp_path, timestamp=timestamp)
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)
    status_payload = (
        '{"ok":false,"timestamp":"'
        + timestamp.strftime("%Y-%m-%dT%H:%M:%SZ")
        + '","checks":[{"name":"connector:fleetdm","ok":false,"detail":"Fleet unavailable","severity":"error"}]}'
    )
    (tmp_path / "logs" / "watchman" / "status.json").write_text(status_payload, encoding="utf-8")
    (tmp_path / "logs" / "watchman" / "events.jsonl").write_text(
        '{"timestamp":"' + (timestamp - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ") + '"}\n' + status_payload + "\n",
        encoding="utf-8",
    )

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert report.runtime_ok
    assert not report.ready
    blocker = next(check for check in report.checks if check.name == "watchman_blockers")
    assert "connector:fleetdm" in blocker.detail
    assert "Fleet unavailable" in report.blockers[0]


def test_pulse_report_fails_runtime_when_socket_contract_breaks(tmp_path):
    pulse = _load_pulse_module()
    _write_runtime_files(tmp_path)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)
    pulse.check_socket_contract = lambda root, pid_file: pulse.PulseCheck(
        "socket_contract", False, "Socket process cwd mismatch", "critical"
    )
    pulse.check_socket_singleton = lambda root, pid_file: pulse.PulseCheck("socket_singleton", True, "test singleton")

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert not report.runtime_ok
    assert not report.ready
    assert "Socket process cwd mismatch" in report.blockers


def test_pulse_report_ignores_pre_restart_watchman_gap_after_fresh_event(tmp_path):
    pulse = _load_pulse_module()
    timestamp = datetime.now(timezone.utc)
    _write_runtime_files(tmp_path, timestamp=timestamp)
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)
    (tmp_path / "logs" / "watchman" / "events.jsonl").write_text(
        '{"timestamp":"' + (timestamp - timedelta(seconds=150)).strftime("%Y-%m-%dT%H:%M:%SZ") + '"}\n'
        + '{"timestamp":"' + timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '"}\n',
        encoding="utf-8",
    )

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert report.runtime_ok
    cadence = next(check for check in report.checks if check.name == "watchman_event_cadence")
    assert "waiting for more current history" in cadence.detail


def test_pulse_report_fails_runtime_when_latest_watchman_event_is_stale(tmp_path):
    pulse = _load_pulse_module()
    timestamp = datetime.now(timezone.utc) - timedelta(seconds=90)
    _write_runtime_files(tmp_path, timestamp=timestamp)
    _stub_socket_checks(pulse)
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)
    (tmp_path / "logs" / "watchman" / "events.jsonl").write_text(
        '{"timestamp":"' + (timestamp - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ") + '"}\n'
        + '{"timestamp":"' + timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '"}\n',
        encoding="utf-8",
    )

    report = pulse.build_pulse_report(tmp_path, 120, autostart)

    assert not report.runtime_ok
    cadence = next(check for check in report.checks if check.name == "watchman_event_cadence")
    assert "latest Watchman event is" in cadence.detail

def test_recent_event_timestamps_ignores_bad_event_lines(tmp_path):
    pulse = _load_pulse_module()
    timestamp = datetime.now(timezone.utc).replace(microsecond=0)
    events = tmp_path / "events.jsonl"
    events.write_text(
        "not-json\n" + '{"timestamp":"' + timestamp.strftime("%Y-%m-%dT%H:%M:%SZ") + '"}\n',
        encoding="utf-8",
    )

    assert pulse.recent_event_timestamps(events) == (timestamp,)


def test_pulse_report_fails_runtime_when_duplicate_socket_listeners_exist(tmp_path):
    pulse = _load_pulse_module()
    _write_runtime_files(tmp_path)
    (tmp_path / ".ralph.pid").write_text("111", encoding="utf-8")
    pulse.check_socket_contract = lambda root, pid_file: pulse.PulseCheck("socket_contract", True, "test contract")
    pulse.socket_mode_pids = lambda root: [111, 222]
    autostart = tmp_path / "autostart" / "ralph-supervisor.desktop"
    _write_autostart(autostart, tmp_path)

    report = pulse.build_pulse_report(tmp_path, 90, autostart)

    assert not report.runtime_ok
    singleton = next(check for check in report.checks if check.name == "socket_singleton")
    assert "Multiple Ralph Socket Mode listeners" in singleton.detail
