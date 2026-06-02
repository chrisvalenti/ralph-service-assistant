#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JOURNAL = ROOT / "docs" / "build_journal.md"


def main() -> int:
    parser = argparse.ArgumentParser(description="Append an entry to the Ralph running build journal.")
    parser.add_argument("--summary", required=True, help="Short summary of the change.")
    parser.add_argument("--changed", required=True, help="Files or subsystems changed.")
    parser.add_argument("--tests", default="Not run.", help="Tests or checks run.")
    parser.add_argument("--notes", default="None.", help="Risks, follow-ups, or decisions.")
    args = parser.parse_args()

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    entry = f"""
### {timestamp} - {args.summary}

Summary:

- {args.summary}

Files/subsystems changed:

- {args.changed}

Validation:

- {args.tests}

Risks/follow-ups:

- {args.notes}
"""

    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open("a", encoding="utf-8") as handle:
        handle.write(entry)

    print(f"Updated {JOURNAL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
