#!/usr/bin/env python3
from __future__ import annotations

import argparse
import atexit
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ralph.watchman import WatchmanConfig, run_loop, run_once


WATCHMAN_PID_FILE = ROOT / ".ralph_watchman.pid"


def _write_watchman_pid() -> None:
    WATCHMAN_PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    def _cleanup() -> None:
        try:
            if WATCHMAN_PID_FILE.exists() and WATCHMAN_PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
                WATCHMAN_PID_FILE.unlink()
        except OSError:
            pass

    atexit.register(_cleanup)


def _validate_interval(parser: argparse.ArgumentParser, interval: int) -> None:
    if interval < 1 or interval > 60:
        parser.error("--interval must be between 1 and 60 seconds so Ralph is checked at least once per minute")


def main() -> int:
    parser = argparse.ArgumentParser(description="Continuously monitor Ralph runtime and response regressions.")
    parser.add_argument("--interval", type=int, default=30, help="Seconds between monitor checks.")
    parser.add_argument("--once", action="store_true", help="Run one check and exit.")
    parser.add_argument("--self-heal", action="store_true", help="Restart Socket Mode when safe runtime checks fail.")
    parser.add_argument("--max-iterations", type=int, default=None, help="Optional bounded loop for tests/manual runs.")
    args = parser.parse_args()
    _validate_interval(parser, args.interval)

    config = WatchmanConfig(root=ROOT, interval_seconds=args.interval, self_heal=args.self_heal)
    if args.once:
        report = run_once(config)
        print("OK" if report.ok else "ISSUES")
        for check in report.checks:
            marker = "OK" if check.ok else check.severity.upper()
            print(f"[{marker}] {check.name}: {check.detail}")
        if report.actions:
            print("Actions: " + ", ".join(report.actions))
        return 0 if report.ok else 2

    _write_watchman_pid()
    run_loop(config, max_iterations=args.max_iterations)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
