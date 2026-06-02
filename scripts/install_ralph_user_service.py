#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "ops" / "systemd" / "ralph-supervisor.service"
DEFAULT_USER_UNIT = Path.home() / ".config" / "systemd" / "user" / "ralph-supervisor.service"


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Ralph's user-level systemd guardian service.")
    parser.add_argument("--print", action="store_true", help="Print the rendered service and exit.")
    parser.add_argument("--install", action="store_true", help="Write the rendered unit to ~/.config/systemd/user.")
    parser.add_argument("--enable", action="store_true", help="Enable and start the user service after installing it.")
    parser.add_argument("--unit-path", type=Path, default=DEFAULT_USER_UNIT, help="Destination unit path for --install.")
    args = parser.parse_args()

    rendered = render_unit(ROOT)
    if args.print or not args.install:
        print(rendered)
        if not args.install:
            return 0

    args.unit_path.parent.mkdir(parents=True, exist_ok=True)
    args.unit_path.write_text(rendered, encoding="utf-8")
    print(f"Installed {args.unit_path}")

    if args.enable:
        existing_guardian_pid = running_pid_from_file(ROOT / ".ralph_guardian.pid")
        existing_supervisor_pid = running_pid_from_file(ROOT / ".ralph_supervisor.pid")
        if existing_guardian_pid or existing_supervisor_pid:
            owner = f"Guardian PID {existing_guardian_pid}" if existing_guardian_pid else f"supervisor PID {existing_supervisor_pid}"
            print(
                f"Ralph is already running outside systemd as {owner}. "
                "Stop that process before enabling the user service."
            )
            return 2
        if not shutil.which("systemctl"):
            print("systemctl is not available on this host")
            return 2
        commands = (
            ("systemctl", "--user", "daemon-reload"),
            ("systemctl", "--user", "enable", "--now", args.unit_path.name),
            ("systemctl", "--user", "status", args.unit_path.name, "--no-pager"),
        )
        for command in commands:
            proc = subprocess.run(command, cwd=ROOT, check=False)
            if proc.returncode != 0:
                return proc.returncode
    return 0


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


def render_unit(root: Path) -> str:
    text = TEMPLATE.read_text(encoding="utf-8")
    resolved_root = root.resolve()
    return text.replace("{{RALPH_ROOT_SYSTEMD}}", systemd_escape_path(resolved_root)).replace(
        "{{RALPH_ROOT_URL}}", path_url_escape(resolved_root)
    )


def systemd_escape_path(path: Path) -> str:
    # systemd unit values understand C-style escapes; keep spaces explicit.
    return str(path).replace(" ", r"\x20")


def path_url_escape(path: Path) -> str:
    return str(path).replace(" ", "%20")


if __name__ == "__main__":
    raise SystemExit(main())
