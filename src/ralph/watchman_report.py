from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DailyHealthReport:
    ok: bool
    text: str


def build_daily_report(watchman_dir: Path, *, now: float | None = None, window_hours: int = 24) -> DailyHealthReport:
    now = now or time.time()
    events = _read_events(watchman_dir / "events.jsonl")
    cutoff = now - (window_hours * 3600)
    recent_events = [event for event in events if _event_time(event) >= cutoff]
    latest = _read_json(watchman_dir / "status.json") or (recent_events[-1] if recent_events else {})

    latest_checks = latest.get("checks", []) if isinstance(latest, dict) else []
    failing_checks = [check for check in latest_checks if not check.get("ok")]
    current_bad_checks = [check for check in latest_checks if not check.get("ok") and check.get("severity") in {"critical", "error"}]
    recent_bad_events = [
        event
        for event in recent_events
        for check in event.get("checks", [])
        if not check.get("ok") and check.get("severity") in {"critical", "error"}
    ]
    actions = [action for event in recent_events for action in event.get("actions", [])]
    ok = not failing_checks

    runtime_checks = [check for check in latest_checks if not str(check.get("name", "")).startswith("connector:")]
    connector_checks = [check for check in latest_checks if str(check.get("name", "")).startswith("connector:")]

    lines = [
        "*Ralph Daily Health*",
        f"Status: {'Healthy' if ok else 'Needs attention'}",
        f"Window: last {window_hours} hours",
        "",
        "*Runtime*",
    ]
    lines.extend(_render_checks(runtime_checks, empty="- No runtime checks recorded yet."))

    lines.extend(["", "*Connectors*"])
    lines.extend(_render_checks(connector_checks, empty="- No connector checks recorded yet."))

    lines.extend(["", "*Self-heal*"])
    if actions:
        for action in actions[-10:]:
            lines.append(f"- {action}")
    else:
        lines.append("- None recorded.")

    lines.extend(["", "*Needs attention*"])
    if current_bad_checks:
        for check in current_bad_checks[:8]:
            lines.append(f"- {check.get('name')}: {check.get('detail', '')}")
    else:
        lines.append("- No open critical Watchman issues.")

    if recent_bad_events:
        lines.extend(["", "*Recovered / observed today*"])
        for event in recent_bad_events[-8:]:
            bad_checks = [check for check in event.get("checks", []) if not check.get("ok")]
            summary = "; ".join(f"{check.get('name')}: {check.get('detail', '')}" for check in bad_checks[:2])
            lines.append(f"- {event.get('timestamp', 'unknown')}: {summary}")

    return DailyHealthReport(ok=ok, text="\n".join(lines))


def _read_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _render_checks(checks: list[dict[str, Any]], *, empty: str) -> list[str]:
    if not checks:
        return [empty]
    lines: list[str] = []
    for check in checks:
        name = str(check.get("name", "")).replace("connector:", "")
        marker = "OK" if check.get("ok") else str(check.get("severity", "issue")).upper()
        detail = str(check.get("detail", "")).strip()
        lines.append(f"- {marker}: {name} - {detail}")
    return lines


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _event_time(event: dict[str, Any]) -> float:
    raw = str(event.get("timestamp", ""))
    try:
        return time.mktime(time.strptime(raw, "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        return 0.0
