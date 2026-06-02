#!/usr/bin/env python3
from __future__ import annotations

import argparse
import atexit
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SUPERVISOR_PID_FILE = ROOT / ".ralph_supervisor.pid"
WATCHMAN_PID_FILE = ROOT / ".ralph_watchman.pid"
SOCKET_PID_FILE = ROOT / ".ralph.pid"
WATCHMAN_STATUS_FILE = ROOT / "logs" / "watchman" / "status.json"
SUPERVISOR_STATUS_FILE = ROOT / "logs" / "watchman" / "supervisor_status.json"
WATCHMAN_LOG_FILE = ROOT / "logs" / "watchman" / "monitor.log"
SUPERVISOR_LOG_FILE = ROOT / "logs" / "watchman" / "supervisor.log"
DEFAULT_INTERVAL_SECONDS = 30
DEFAULT_MAX_STATUS_AGE_SECONDS = 90


def main() -> int:
    parser = argparse.ArgumentParser(description="Start and inspect Ralph's self-healing runtime.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start", help="Start the background Ralph supervisor and Watchman self-heal loop.")
    start.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)
    start.add_argument("--settle-seconds", type=float, default=3.0)
    start.add_argument("--max-status-age", type=int, default=DEFAULT_MAX_STATUS_AGE_SECONDS)

    supervise = subparsers.add_parser("supervise", help="Run the long-lived Ralph supervisor in the foreground.")
    supervise.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)
    supervise.add_argument("--max-status-age", type=int, default=DEFAULT_MAX_STATUS_AGE_SECONDS)
    supervise.add_argument("--max-iterations", type=int, default=None, help="Optional bounded loop for tests/manual runs.")

    status = subparsers.add_parser("status", help="Show Ralph monitor/listener readiness.")
    status.add_argument("--max-age", type=int, default=DEFAULT_MAX_STATUS_AGE_SECONDS)
    status.add_argument("--liveness-only", action="store_true", help="Only require running supervisor/processes, not a green health report.")

    once = subparsers.add_parser("once", help="Run one self-healing Watchman pass.")
    once.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)

    subparsers.add_parser("stop-supervisor", help="Stop only the Ralph supervisor process, leaving Watchman/Socket Mode running.")
    subparsers.add_parser("stop-all", help="Stop the Ralph supervisor, Watchman monitor, and Socket Mode listener in order.")

    pulse = subparsers.add_parser("pulse", help="Show Ralph pulse/readiness checks.")
    pulse.add_argument("--max-age", type=int, default=DEFAULT_MAX_STATUS_AGE_SECONDS)
    pulse.add_argument("--liveness-only", action="store_true")
    pulse.add_argument("--json", action="store_true")

    args = parser.parse_args()
    if args.command == "start":
        _validate_interval(args.interval)
        return start_supervisor(args.interval, args.settle_seconds, args.max_status_age)
    if args.command == "supervise":
        _validate_interval(args.interval)
        return supervise_runtime(args.interval, args.max_status_age, args.max_iterations)
    if args.command == "status":
        return print_status(args.max_age, require_green_report=not args.liveness_only)
    if args.command == "once":
        _validate_interval(args.interval)
        return subprocess.call(
            [sys.executable, "scripts/watchman_monitor.py", "--once", "--self-heal", "--interval", str(args.interval)],
            cwd=ROOT,
        )
    if args.command == "stop-supervisor":
        return stop_supervisor()
    if args.command == "stop-all":
        return stop_all()
    if args.command == "pulse":
        command = [sys.executable, "scripts/ralph_pulse.py", "--max-age", str(args.max_age)]
        if args.liveness_only:
            command.append("--liveness-only")
        if args.json:
            command.append("--json")
        return subprocess.call(command, cwd=ROOT)
    return 2


def start_supervisor(interval_seconds: int, settle_seconds: float, max_status_age_seconds: int) -> int:
    running_pid = running_pid_from_file(SUPERVISOR_PID_FILE)
    if running_pid:
        if supervisor_heartbeat_is_stale(max_status_age_seconds):
            print(f"Ralph supervisor heartbeat is stale; restarting PID {running_pid}")
            terminate_pid(running_pid, timeout_seconds=5.0)
        else:
            print(f"Ralph supervisor already running: PID {running_pid}")
            return print_status(max_status_age_seconds, require_green_report=False)

    SUPERVISOR_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with SUPERVISOR_LOG_FILE.open("ab") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "scripts/ralph_runtime.py",
                "supervise",
                "--interval",
                str(interval_seconds),
                "--max-status-age",
                str(max_status_age_seconds),
            ],
            cwd=ROOT,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    SUPERVISOR_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    time.sleep(settle_seconds)

    if proc.poll() is not None:
        print("Ralph supervisor failed to stay running.")
        print(f"Check: {SUPERVISOR_LOG_FILE}")
        return 2

    print(f"Ralph supervisor started: PID {proc.pid}; interval {interval_seconds}s")
    return print_status(max_status_age_seconds, require_green_report=False)


def stop_supervisor() -> int:
    pid = running_pid_from_file(SUPERVISOR_PID_FILE)
    if not pid:
        print("Ralph supervisor is not running")
        return 0
    stopped = terminate_pid(pid, timeout_seconds=5.0)
    if stopped:
        print(f"Stopped Ralph supervisor PID {pid}")
        return 0
    print(f"Ralph supervisor PID {pid} did not stop cleanly")
    return 2


def stop_all() -> int:
    failures: list[str] = []
    targets = (
        ("supervisor", SUPERVISOR_PID_FILE, 5.0),
        ("Watchman monitor", WATCHMAN_PID_FILE, 5.0),
        ("Socket listener", SOCKET_PID_FILE, 5.0),
    )
    for label, pid_file, timeout_seconds in targets:
        pid = running_pid_from_file(pid_file)
        if not pid:
            print(f"Ralph {label} is not running")
            continue
        if terminate_pid(pid, timeout_seconds=timeout_seconds):
            print(f"Stopped Ralph {label} PID {pid}")
        else:
            failures.append(f"{label} PID {pid}")
            print(f"Ralph {label} PID {pid} did not stop cleanly")
    return 2 if failures else 0


def supervise_runtime(interval_seconds: int, max_status_age_seconds: int, max_iterations: int | None = None) -> int:
    existing_pid = running_pid_from_file(SUPERVISOR_PID_FILE)
    if existing_pid and existing_pid != os.getpid():
        print(f"Another Ralph supervisor is already running: PID {existing_pid}")
        return 2

    _write_owned_pid(SUPERVISOR_PID_FILE)
    iterations = 0
    while max_iterations is None or iterations < max_iterations:
        try:
            ok, detail = ensure_watchman_running(interval_seconds, max_status_age_seconds)
            _write_supervisor_status(ok=ok, detail=detail, interval_seconds=interval_seconds)
        except Exception as exc:  # pragma: no cover - defensive guard for long-running process
            _write_supervisor_status(ok=False, detail=f"supervisor exception: {type(exc).__name__}", interval_seconds=interval_seconds)
        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            break
        time.sleep(interval_seconds)
    return 0


def ensure_watchman_running(interval_seconds: int, max_status_age_seconds: int) -> tuple[bool, str]:
    monitor_pid = running_pid_from_file(WATCHMAN_PID_FILE)
    stale = watchman_report_is_stale(max_status_age_seconds)
    if monitor_pid and not stale:
        return True, f"Watchman running PID {monitor_pid}"

    if monitor_pid and stale:
        terminate_pid(monitor_pid, timeout_seconds=3.0)

    proc = start_watchman_process(interval_seconds)
    return True, f"Watchman started PID {proc.pid}"


def start_watchman_process(interval_seconds: int) -> subprocess.Popen[bytes]:
    WATCHMAN_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with WATCHMAN_LOG_FILE.open("ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "scripts/watchman_monitor.py", "--self-heal", "--interval", str(interval_seconds)],
            cwd=ROOT,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    WATCHMAN_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    return proc


def terminate_pid(pid: int, timeout_seconds: float) -> bool:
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
    return False


def print_status(max_age_seconds: int, require_green_report: bool = True) -> int:
    supervisor_pid = running_pid_from_file(SUPERVISOR_PID_FILE)
    monitor_pid = running_pid_from_file(WATCHMAN_PID_FILE)
    socket_pid = running_pid_from_file(SOCKET_PID_FILE)
    status = load_watchman_status(WATCHMAN_STATUS_FILE)
    status_age = status_age_seconds(status)
    supervisor_status = load_watchman_status(SUPERVISOR_STATUS_FILE)
    supervisor_age = status_age_seconds(supervisor_status)
    failed_checks = failed_health_checks(status)

    print("Ralph runtime status")
    print("=" * 22)
    print(f"Supervisor: {'running PID ' + str(supervisor_pid) if supervisor_pid else 'not running'}")
    print(f"Watchman monitor: {'running PID ' + str(monitor_pid) if monitor_pid else 'not running'}")
    print(f"Socket listener: {'running PID ' + str(socket_pid) if socket_pid else 'not running'}")

    if supervisor_status is None:
        print("Supervisor heartbeat: missing")
    elif supervisor_age is None:
        print("Supervisor heartbeat: timestamp invalid")
    else:
        print(f"Supervisor heartbeat: {supervisor_age:.0f}s old")

    if status is None:
        print("Latest health report: missing")
    elif status_age is None:
        print("Latest health report: timestamp invalid")
    else:
        age_label = f"{status_age:.0f}s old"
        result_label = "green" if status.get("ok") else "has issues"
        print(f"Latest health report: {result_label}; {age_label}")

    if failed_checks:
        print("Failing checks:")
        for check in failed_checks:
            print(f"- {check.get('name', 'unknown')}: {check.get('detail', '')}")

    fresh = status_age is not None and status_age <= max_age_seconds
    supervisor_fresh = supervisor_age is not None and supervisor_age <= max_age_seconds
    report_ok = bool(status and status.get("ok"))
    process_ok = bool(supervisor_pid and monitor_pid and socket_pid and supervisor_fresh)
    if require_green_report:
        return 0 if process_ok and fresh and report_ok else 2
    return 0 if process_ok else 2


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


def load_watchman_status(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def status_age_seconds(status: dict[str, Any] | None) -> float | None:
    if not status:
        return None
    raw_timestamp = status.get("timestamp")
    if not isinstance(raw_timestamp, str):
        return None
    try:
        timestamp = datetime.strptime(raw_timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - timestamp).total_seconds()


def supervisor_heartbeat_is_stale(max_age_seconds: int) -> bool:
    status = load_watchman_status(SUPERVISOR_STATUS_FILE)
    age = status_age_seconds(status)
    return age is None or age > max_age_seconds


def watchman_report_is_stale(max_age_seconds: int) -> bool:
    status = load_watchman_status(WATCHMAN_STATUS_FILE)
    age = status_age_seconds(status)
    return age is None or age > max_age_seconds


def failed_health_checks(status: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not status:
        return []
    checks = status.get("checks")
    if not isinstance(checks, list):
        return []
    return [
        check
        for check in checks
        if isinstance(check, dict) and not check.get("ok") and check.get("severity") in {"error", "critical"}
    ]


def _write_owned_pid(pid_file: Path) -> None:
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    def _cleanup() -> None:
        try:
            if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass

    atexit.register(_cleanup)


def _write_supervisor_status(ok: bool, detail: str, interval_seconds: int) -> None:
    SUPERVISOR_STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ok": ok,
        "timestamp": _utc_timestamp(),
        "detail": detail,
        "interval_seconds": interval_seconds,
        "supervisor_pid": os.getpid(),
        "watchman_pid": running_pid_from_file(WATCHMAN_PID_FILE),
    }
    SUPERVISOR_STATUS_FILE.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_interval(interval_seconds: int) -> None:
    if interval_seconds < 1 or interval_seconds > 60:
        raise SystemExit("--interval must be between 1 and 60 seconds so Ralph is checked at least once per minute")


if __name__ == "__main__":
    raise SystemExit(main())
