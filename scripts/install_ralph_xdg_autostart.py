#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_AUTOSTART_FILE = Path.home() / ".config" / "autostart" / "ralph-supervisor.desktop"


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Ralph's desktop-login supervisor autostart entry.")
    parser.add_argument("--print", action="store_true", help="Print the rendered desktop entry and exit.")
    parser.add_argument("--install", action="store_true", help="Write the desktop entry to ~/.config/autostart.")
    parser.add_argument("--desktop-path", type=Path, default=DEFAULT_AUTOSTART_FILE, help="Destination desktop entry path.")
    args = parser.parse_args()

    rendered = render_desktop_entry(ROOT)
    if args.print or not args.install:
        print(rendered)
        if not args.install:
            return 0

    args.desktop_path.parent.mkdir(parents=True, exist_ok=True)
    args.desktop_path.write_text(rendered, encoding="utf-8")
    args.desktop_path.chmod(0o755)
    print(f"Installed {args.desktop_path}")
    return 0


def render_desktop_entry(root: Path) -> str:
    resolved_root = root.resolve()
    guardian = resolved_root / "scripts" / "ralph_guardian.py"
    return "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Name=Ralph Guardian",
            "Comment=Start Ralph Slack bot guardian",
            f"Exec=/usr/bin/python3 {desktop_quote(guardian)} start --interval 30 --settle-seconds 2",
            f"Path={desktop_escape(resolved_root)}",
            "Terminal=false",
            "X-GNOME-Autostart-enabled=true",
            "Categories=Utility;",
            "",
        ]
    )


def desktop_quote(path: Path) -> str:
    return '"' + desktop_escape(path) + '"'


def desktop_escape(path: Path) -> str:
    return str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


if __name__ == "__main__":
    raise SystemExit(main())
