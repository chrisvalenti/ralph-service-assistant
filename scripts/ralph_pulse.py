#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
GUARDIAN_PID_FILE = ROOT / ".ralph_guardian.pid"
SUPERVISOR_PID_FILE = ROOT / ".ralph_supervisor.pid"
WATCHMAN_PID_FILE = ROOT / ".ralph_watchman.pid"
SOCKET_PID_FILE = ROOT / ".ralph.pid"
GUARDIAN_STATUS_FILE = ROOT / "logs" / "watchman" / "guardian_status.json"
WATCHMAN_STATUS_FILE = ROOT / "logs" / "watchman" / "status.json"
SUPERVISOR_STATUS_FILE = ROOT / "logs" / "watchman" / "supervisor_status.json"
DEFAULT_AUTOSTART_FILE = Path.home() / ".config" / "autostart" / "ralph-supervisor.desktop"
DEFAULT_MAX_AGE_SECONDS = 90
MAX_ALLOWED_INTERVAL_SECONDS = 60
MAX_ALLOWED_EVENT_GAP_SECONDS = 60


@dataclass(frozen=True)
class PulseCheck:
    name: str
    ok: bool
    detail: str
    severity: str = "info"

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail, "severity": self.severity}


@dataclass(frozen=True)
class PulseReport:
    runtime_ok: bool
    ready: bool
    checks: tuple[PulseCheck, ...]
    blockers: tuple[str, ...]
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "runtime_ok": self.runtime_ok,
            "ready": self.ready,
            "timestamp": self.timestamp,
            "blockers": list(self.blockers),
            "checks": [check.to_dict() for check in self.checks],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Show Ralph's runtime pulse and readiness blockers.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    parser.add_argument("--liveness-only", action="store_true", help="Exit 0 when the runtime pulse is alive even if readiness has blockers.")
    parser.add_argument("--max-age", type=int, default=DEFAULT_MAX_AGE_SECONDS)
    parser.add_argument("--autostart-path", type=Path, default=DEFAULT_AUTOSTART_FILE)
    args = parser.parse_args()

    report = build_pulse_report(ROOT, args.max_age, args.autostart_path)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print_human_report(report)

    if args.liveness_only:
        return 0 if report.runtime_ok else 2
    return 0 if report.ready else 2


def build_pulse_report(root: Path, max_age_seconds: int, autostart_path: Path) -> PulseReport:
    guardian_status_file = root / "logs" / "watchman" / "guardian_status.json"
    supervisor_status_file = root / "logs" / "watchman" / "supervisor_status.json"
    watchman_status_file = root / "logs" / "watchman" / "status.json"
    guardian_status = load_status(guardian_status_file)
    supervisor_status = load_status(supervisor_status_file)
    watchman_status = load_status(watchman_status_file)
    checks = [
        check_process("guardian_process", root / ".ralph_guardian.pid"),
        check_process("supervisor_process", root / ".ralph_supervisor.pid"),
        check_process("watchman_process", root / ".ralph_watchman.pid"),
        check_process("socket_process", root / ".ralph.pid"),
        check_socket_contract(root, root / ".ralph.pid"),
        check_socket_singleton(root, root / ".ralph.pid"),
        check_fresh_status("guardian_heartbeat", guardian_status, max_age_seconds),
        check_fresh_status("supervisor_heartbeat", supervisor_status, max_age_seconds),
        check_fresh_status("watchman_health_report", watchman_status, max_age_seconds),
        check_watchman_event_cadence(root / "logs" / "watchman" / "events.jsonl", MAX_ALLOWED_EVENT_GAP_SECONDS),
        check_guardian_interval(guardian_status),
        check_interval(supervisor_status),
        check_autostart(root, autostart_path),
        check_slack_scope_blocker(watchman_status),
        check_watchman_failure_summary(watchman_status),
    ]
    runtime_names = {
        "guardian_process",
        "supervisor_process",
        "watchman_process",
        "socket_process",
        "socket_contract",
        "socket_singleton",
        "guardian_heartbeat",
        "supervisor_heartbeat",
        "watchman_health_report",
        "watchman_event_cadence",
        "guardian_cadence",
        "check_cadence",
    }
    runtime_ok = all(check.ok for check in checks if check.name in runtime_names)
    blockers = readiness_blockers(checks)
    ready = runtime_ok and not blockers
    return PulseReport(runtime_ok=runtime_ok, ready=ready, checks=tuple(checks), blockers=blockers, timestamp=utc_timestamp())


def check_process(name: str, pid_file: Path) -> PulseCheck:
    pid = running_pid_from_file(pid_file)
    if not pid:
        return PulseCheck(name, False, "not running", "critical")
    return PulseCheck(name, True, f"running PID {pid}")


def check_socket_contract(root: Path, pid_file: Path) -> PulseCheck:
    pid = running_pid_from_file(pid_file)
    if not pid:
        return PulseCheck("socket_contract", False, "Socket PID is not running", "critical")
    proc_root = Path("/proc") / str(pid)
    try:
        cwd = Path(os.readlink(proc_root / "cwd")).resolve()
        cmdline = (proc_root / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
    except OSError:
        return PulseCheck("socket_contract", False, f"PID {pid} cannot be inspected", "critical")
    if cwd != root.resolve():
        return PulseCheck("socket_contract", False, "Socket process cwd mismatch", "critical")
    if "ralph.socket_mode" not in cmdline:
        return PulseCheck("socket_contract", False, "Socket process is not running ralph.socket_mode", "critical")
    return PulseCheck("socket_contract", True, "Socket process matches Ralph runtime contract")


def check_socket_singleton(root: Path, pid_file: Path) -> PulseCheck:
    expected_pid = running_pid_from_file(pid_file)
    pids = socket_mode_pids(root)
    if not pids:
        return PulseCheck("socket_singleton", False, "No Ralph Socket Mode process found for this runtime", "critical")
    if expected_pid is not None and expected_pid not in pids:
        return PulseCheck("socket_singleton", False, "Socket PID file does not match the active Ralph listener", "critical")
    if len(pids) > 1:
        return PulseCheck("socket_singleton", False, "Multiple Ralph Socket Mode listeners running: " + ", ".join(map(str, pids)), "critical")
    return PulseCheck("socket_singleton", True, f"single listener PID {pids[0]}")


def socket_mode_pids(root: Path) -> list[int]:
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


def check_fresh_status(name: str, status: dict[str, Any] | None, max_age_seconds: int) -> PulseCheck:
    age = status_age_seconds(status)
    if age is None:
        return PulseCheck(name, False, "missing or invalid timestamp", "critical")
    if age > max_age_seconds:
        return PulseCheck(name, False, f"stale: {age:.0f}s old", "critical")
    return PulseCheck(name, True, f"fresh: {age:.0f}s old")


def check_watchman_event_cadence(events_file: Path, max_gap_seconds: int) -> PulseCheck:
    timestamps = recent_event_timestamps(events_file)
    if not timestamps:
        return PulseCheck("watchman_event_cadence", False, "Watchman event history missing or unreadable", "critical")
    latest_age = (datetime.now(timezone.utc) - timestamps[-1]).total_seconds()
    if latest_age > max_gap_seconds:
        return PulseCheck("watchman_event_cadence", False, f"latest Watchman event is {latest_age:.0f}s old", "critical")

    current_streak = _current_event_streak(timestamps, max_gap_seconds)
    if len(current_streak) < 2:
        return PulseCheck(
            "watchman_event_cadence",
            True,
            f"latest event {latest_age:.0f}s old; waiting for more current history",
        )

    gaps = [(right - left).total_seconds() for left, right in zip(current_streak, current_streak[1:])]
    max_gap = max(gaps)
    return PulseCheck(
        "watchman_event_cadence",
        True,
        f"current streak {len(current_streak)} events; max gap {max_gap:.0f}s; latest event {latest_age:.0f}s old",
    )


def _current_event_streak(timestamps: tuple[datetime, ...], max_gap_seconds: int) -> tuple[datetime, ...]:
    if len(timestamps) < 2:
        return timestamps
    start = len(timestamps) - 1
    for index in range(len(timestamps) - 2, -1, -1):
        gap = (timestamps[index + 1] - timestamps[index]).total_seconds()
        if gap > max_gap_seconds:
            break
        start = index
    return timestamps[start:]


def check_interval(supervisor_status: dict[str, Any] | None) -> PulseCheck:
    interval = None
    if supervisor_status:
        raw_interval = supervisor_status.get("interval_seconds")
        if isinstance(raw_interval, int | float):
            interval = int(raw_interval)
    if interval is None:
        return PulseCheck("check_cadence", False, "supervisor interval missing", "critical")
    if interval > MAX_ALLOWED_INTERVAL_SECONDS:
        return PulseCheck("check_cadence", False, f"too slow: {interval}s", "critical")
    return PulseCheck("check_cadence", True, f"{interval}s")


def check_guardian_interval(guardian_status: dict[str, Any] | None) -> PulseCheck:
    interval = None
    if guardian_status:
        raw_interval = guardian_status.get("interval_seconds")
        if isinstance(raw_interval, int | float):
            interval = int(raw_interval)
    if interval is None:
        return PulseCheck("guardian_cadence", False, "guardian interval missing", "critical")
    if interval > MAX_ALLOWED_INTERVAL_SECONDS:
        return PulseCheck("guardian_cadence", False, f"too slow: {interval}s", "critical")
    return PulseCheck("guardian_cadence", True, f"{interval}s")


def check_autostart(root: Path, autostart_path: Path) -> PulseCheck:
    if not autostart_path.exists():
        return PulseCheck("startup_recovery", False, "desktop autostart missing; use systemd/container scheduler in production", "error")
    try:
        text = autostart_path.read_text(encoding="utf-8")
    except OSError:
        return PulseCheck("startup_recovery", False, "desktop autostart unreadable", "error")
    expected_guardian = str(root / "scripts" / "ralph_guardian.py")
    if expected_guardian not in text:
        return PulseCheck("startup_recovery", False, "desktop autostart must start Ralph Guardian", "error")
    interval = _autostart_interval(text)
    if interval is None:
        return PulseCheck("startup_recovery", False, "desktop autostart interval missing", "error")
    if interval > MAX_ALLOWED_INTERVAL_SECONDS:
        return PulseCheck("startup_recovery", False, f"desktop autostart interval too slow: {interval}s", "error")
    return PulseCheck("startup_recovery", True, f"desktop autostart starts Guardian; interval {interval}s")


def check_slack_scope_blocker(watchman_status: dict[str, Any] | None) -> PulseCheck:
    for check in _watchman_checks(watchman_status):
        if check.get("name") != "connector:slack" or check.get("ok"):
            continue
        detail = str(check.get("detail") or "")
        if "missing live scopes" in detail:
            scopes = detail.split("missing live scopes:", 1)[-1].strip()
            return PulseCheck(
                "slack_channel_followups",
                False,
                f"Slack approval missing for {scopes}; channel/thread follow-ups may be missed",
                "error",
            )
        return PulseCheck("slack_channel_followups", False, detail or "Slack connector unhealthy", "error")
    return PulseCheck("slack_channel_followups", True, "Slack connector has no channel follow-up blocker in latest Watchman report")


def check_watchman_failure_summary(watchman_status: dict[str, Any] | None) -> PulseCheck:
    failures: list[str] = []
    for check in _watchman_checks(watchman_status):
        if check.get("ok") or check.get("severity") not in {"error", "critical"}:
            continue
        name = str(check.get("name") or "unknown")
        detail = str(check.get("detail") or "")
        if name == "connector:slack" and "missing live scopes" in detail:
            continue
        failures.append(f"{name}: {detail}" if detail else name)
    if failures:
        return PulseCheck("watchman_blockers", False, "; ".join(failures[:3]), "error")
    return PulseCheck("watchman_blockers", True, "no other critical Watchman blockers")


def readiness_blockers(checks: list[PulseCheck]) -> tuple[str, ...]:
    return tuple(check.detail for check in checks if not check.ok and check.severity in {"error", "critical"})


def print_human_report(report: PulseReport) -> None:
    print("Ralph pulse")
    print("===========")
    print(f"Runtime: {'alive' if report.runtime_ok else 'down'}")
    print(f"Readiness: {'green' if report.ready else 'blocked'}")
    print(f"Timestamp: {report.timestamp}")
    print()
    for check in report.checks:
        marker = "OK" if check.ok else check.severity.upper()
        print(f"[{marker}] {check.name}: {check.detail}")
    if report.blockers:
        print()
        print("Blockers:")
        for blocker in report.blockers:
            print(f"- {blocker}")


def _autostart_interval(text: str) -> int | None:
    match = re.search(r"--interval\s+(\d+)", text)
    if not match:
        return None
    return int(match.group(1))


def _watchman_checks(status: dict[str, Any] | None) -> tuple[dict[str, Any], ...]:
    if not status:
        return ()
    checks = status.get("checks")
    if not isinstance(checks, list):
        return ()
    return tuple(check for check in checks if isinstance(check, dict))


def running_pid_from_file(pid_file: Path) -> int | None:
    try:
        raw_pid = pid_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not raw_pid.isdigit():
        return None
    pid = int(raw_pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    return pid


def load_status(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def recent_event_timestamps(events_file: Path, max_events: int = 8) -> tuple[datetime, ...]:
    try:
        lines = events_file.read_text(encoding="utf-8").splitlines()[-max_events:]
    except OSError:
        return ()
    timestamps: list[datetime] = []
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        raw_timestamp = event.get("timestamp") if isinstance(event, dict) else None
        timestamp = parse_utc_timestamp(raw_timestamp)
        if timestamp is not None:
            timestamps.append(timestamp)
    return tuple(timestamps)


def parse_utc_timestamp(raw_timestamp: Any) -> datetime | None:
    if not isinstance(raw_timestamp, str):
        return None
    try:
        return datetime.strptime(raw_timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def status_age_seconds(status: dict[str, Any] | None) -> float | None:
    if not status:
        return None
    timestamp = parse_utc_timestamp(status.get("timestamp"))
    if timestamp is None:
        return None
    return (datetime.now(timezone.utc) - timestamp).total_seconds()


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    raise SystemExit(main())
