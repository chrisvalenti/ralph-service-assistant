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
GUARDIAN_PID_FILE = ROOT / ".ralph_guardian.pid"
SUPERVISOR_PID_FILE = ROOT / ".ralph_supervisor.pid"
GUARDIAN_STATUS_FILE = ROOT / "logs" / "watchman" / "guardian_status.json"
SUPERVISOR_STATUS_FILE = ROOT / "logs" / "watchman" / "supervisor_status.json"
GUARDIAN_LOG_FILE = ROOT / "logs" / "watchman" / "guardian.log"
DEFAULT_INTERVAL_SECONDS = 30
DEFAULT_MAX_SUPERVISOR_AGE_SECONDS = 90


def main() -> int:
    parser = argparse.ArgumentParser(description="Start and inspect Ralph's guardian supervisor watchdog.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start", help="Start the guardian in the background.")
    start.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)
    start.add_argument("--settle-seconds", type=float, default=2.0)
    start.add_argument("--max-supervisor-age", type=int, default=DEFAULT_MAX_SUPERVISOR_AGE_SECONDS)

    supervise = subparsers.add_parser("supervise", help="Run the guardian loop in the foreground.")
    supervise.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS)
    supervise.add_argument("--max-supervisor-age", type=int, default=DEFAULT_MAX_SUPERVISOR_AGE_SECONDS)
    supervise.add_argument("--max-iterations", type=int, default=None)

    status = subparsers.add_parser("status", help="Show guardian status.")
    status.add_argument("--max-age", type=int, default=DEFAULT_MAX_SUPERVISOR_AGE_SECONDS)

    subparsers.add_parser("stop", help="Stop only the Ralph guardian process.")

    args = parser.parse_args()
    if args.command == "start":
        _validate_interval(args.interval)
        return start_guardian(args.interval, args.settle_seconds, args.max_supervisor_age)
    if args.command == "supervise":
        _validate_interval(args.interval)
        return supervise_guardian(args.interval, args.max_supervisor_age, args.max_iterations)
    if args.command == "status":
        return print_status(args.max_age)
    if args.command == "stop":
        return stop_guardian()
    return 2


def start_guardian(interval_seconds: int, settle_seconds: float, max_supervisor_age_seconds: int) -> int:
    running_pid = running_pid_from_file(GUARDIAN_PID_FILE)
    if running_pid and not guardian_heartbeat_is_stale(max_supervisor_age_seconds):
        print(f"Ralph guardian already running: PID {running_pid}")
        ensure_supervisor_running(interval_seconds, max_supervisor_age_seconds)
        return print_status(max_supervisor_age_seconds)
    if running_pid:
        print(f"Ralph guardian heartbeat is stale; restarting PID {running_pid}")
        terminate_pid(running_pid, timeout_seconds=5.0)

    GUARDIAN_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with GUARDIAN_LOG_FILE.open("ab") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "scripts/ralph_guardian.py",
                "supervise",
                "--interval",
                str(interval_seconds),
                "--max-supervisor-age",
                str(max_supervisor_age_seconds),
            ],
            cwd=ROOT,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    GUARDIAN_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    time.sleep(settle_seconds)
    if proc.poll() is not None:
        print("Ralph guardian failed to stay running.")
        print(f"Check: {GUARDIAN_LOG_FILE}")
        return 2
    print(f"Ralph guardian started: PID {proc.pid}; interval {interval_seconds}s")
    return print_status(max_supervisor_age_seconds)


def supervise_guardian(interval_seconds: int, max_supervisor_age_seconds: int, max_iterations: int | None = None) -> int:
    existing_pid = running_pid_from_file(GUARDIAN_PID_FILE)
    if existing_pid and existing_pid != os.getpid():
        print(f"Another Ralph guardian is already running: PID {existing_pid}")
        return 2

    _write_owned_pid(GUARDIAN_PID_FILE)
    iterations = 0
    while max_iterations is None or iterations < max_iterations:
        actions: list[str] = []
        try:
            ok, detail, action = ensure_supervisor_running(interval_seconds, max_supervisor_age_seconds)
            if action:
                actions.append(action)
            _write_guardian_status(ok=ok, detail=detail, interval_seconds=interval_seconds, actions=actions)
        except Exception as exc:  # pragma: no cover - defensive long-running guard
            _write_guardian_status(
                ok=False,
                detail=f"guardian exception: {type(exc).__name__}",
                interval_seconds=interval_seconds,
                actions=["guardian_exception_captured"],
            )
        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            break
        time.sleep(interval_seconds)
    return 0


def ensure_supervisor_running(interval_seconds: int, max_supervisor_age_seconds: int) -> tuple[bool, str, str]:
    supervisor_pid = running_pid_from_file(SUPERVISOR_PID_FILE)
    stale = supervisor_heartbeat_is_stale(max_supervisor_age_seconds)
    if supervisor_pid and not stale:
        return True, f"Supervisor healthy PID {supervisor_pid}", ""

    command = [
        sys.executable,
        "scripts/ralph_runtime.py",
        "start",
        "--interval",
        str(interval_seconds),
        "--settle-seconds",
        "2",
        "--max-status-age",
        str(max_supervisor_age_seconds),
    ]
    try:
        proc = subprocess.run(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=max(15, max_supervisor_age_seconds // 2),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "Supervisor start timed out", "supervisor_start_timeout"

    new_pid = running_pid_from_file(SUPERVISOR_PID_FILE)
    if new_pid:
        return True, f"Supervisor recovered PID {new_pid}; start exit {proc.returncode}", "started_supervisor"
    return False, f"Supervisor start failed with exit {proc.returncode}", "supervisor_start_failed"


def stop_guardian() -> int:
    pid = running_pid_from_file(GUARDIAN_PID_FILE)
    if not pid:
        print("Ralph guardian is not running")
        return 0
    if terminate_pid(pid, timeout_seconds=5.0):
        print(f"Stopped Ralph guardian PID {pid}")
        return 0
    print(f"Ralph guardian PID {pid} did not stop cleanly")
    return 2


def print_status(max_age_seconds: int) -> int:
    guardian_pid = running_pid_from_file(GUARDIAN_PID_FILE)
    supervisor_pid = running_pid_from_file(SUPERVISOR_PID_FILE)
    status = load_status(GUARDIAN_STATUS_FILE)
    age = status_age_seconds(status)
    interval = status.get("interval_seconds") if isinstance(status, dict) else None

    print("Ralph guardian status")
    print("=====================")
    print(f"Guardian: {'running PID ' + str(guardian_pid) if guardian_pid else 'not running'}")
    print(f"Supervisor: {'running PID ' + str(supervisor_pid) if supervisor_pid else 'not running'}")
    if age is None:
        print("Guardian heartbeat: missing or invalid")
    else:
        print(f"Guardian heartbeat: {age:.0f}s old")
    if interval is not None:
        print(f"Guardian interval: {interval}s")
    if status and status.get("detail"):
        print(f"Detail: {status['detail']}")

    healthy = bool(guardian_pid and supervisor_pid and age is not None and age <= max_age_seconds)
    return 0 if healthy else 2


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


def guardian_heartbeat_is_stale(max_age_seconds: int) -> bool:
    age = status_age_seconds(load_status(GUARDIAN_STATUS_FILE))
    return age is None or age > max_age_seconds


def supervisor_heartbeat_is_stale(max_age_seconds: int) -> bool:
    age = status_age_seconds(load_status(SUPERVISOR_STATUS_FILE))
    return age is None or age > max_age_seconds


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
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return True
    return False


def _write_owned_pid(pid_file: Path) -> None:
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    def _cleanup() -> None:
        try:
            if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass

    atexit.register(_cleanup)


def _write_guardian_status(ok: bool, detail: str, interval_seconds: int, actions: list[str]) -> None:
    GUARDIAN_STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ok": ok,
        "timestamp": utc_timestamp(),
        "detail": detail,
        "interval_seconds": interval_seconds,
        "guardian_pid": os.getpid(),
        "supervisor_pid": running_pid_from_file(SUPERVISOR_PID_FILE),
        "actions": actions,
    }
    GUARDIAN_STATUS_FILE.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_interval(interval_seconds: int) -> None:
    if interval_seconds < 1 or interval_seconds > 60:
        raise SystemExit("--interval must be between 1 and 60 seconds so Ralph recovery is checked at least once per minute")


if __name__ == "__main__":
    raise SystemExit(main())
