#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ralph.intent import analyze_intent
from ralph.models import BotResponse, Claim, ClaimType, Confidence, Source, StructuredAnswer
from ralph.outgoing_quality import judge_outgoing_response
from ralph.renderer import render_slack_response
from ralph.watchman import WatchmanConfig, run_once


DEFAULT_STATUS_DIR = ROOT / "logs" / "overnight_validation"
DEFAULT_TZ = "America/Los_Angeles"


@dataclass(frozen=True)
class LaneResult:
    name: str
    ok: bool
    detail: str
    duration_ms: int
    severity: str = "info"
    output: str = ""


@dataclass
class LaneState:
    total_runs: int = 0
    total_failures: int = 0
    consecutive_failures: int = 0
    flag_count: int = 0
    last_ok: bool = True
    last_detail: str = ""
    last_seen_at: str = ""

    def observe(self, result: LaneResult, three_strike_threshold: int) -> bool:
        self.total_runs += 1
        self.last_ok = result.ok
        self.last_detail = result.detail
        self.last_seen_at = utc_timestamp()
        if result.ok:
            self.consecutive_failures = 0
            return False
        self.total_failures += 1
        self.consecutive_failures += 1
        if self.consecutive_failures >= three_strike_threshold:
            self.flag_count += 1
            self.consecutive_failures = 0
            return True
        return False


@dataclass(frozen=True)
class ValidationLane:
    name: str
    description: str
    runner: Callable[[], LaneResult]
    every_iterations: int = 1


@dataclass
class ValidationStatus:
    started_at: str
    until_at: str
    iteration: int = 0
    ok: bool = True
    lanes: dict[str, LaneState] = field(default_factory=dict)
    last_results: list[dict] = field(default_factory=list)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Ralph's dev-only overnight validator loop.")
    parser.add_argument("--interval-seconds", type=int, default=300, help="Seconds between validation iterations.")
    parser.add_argument("--until-local", default="10:00", help="Local HH:MM stop time. Rolls to tomorrow if already past.")
    parser.add_argument("--duration-hours", type=float, default=None, help="Optional duration override.")
    parser.add_argument("--max-iterations", type=int, default=None, help="Optional bounded iteration count for smoke tests.")
    parser.add_argument("--full-suite-every", type=int, default=6, help="Run the full pytest suite every N iterations.")
    parser.add_argument("--three-strike-threshold", type=int, default=3, help="Flag a lane after this many consecutive failures.")
    parser.add_argument("--status-dir", type=Path, default=DEFAULT_STATUS_DIR, help="Directory for local validator logs.")
    parser.add_argument("--pid-file", type=Path, default=ROOT / ".ralph_overnight_validation.pid", help="PID file to write.")
    parser.add_argument("--watchman-self-heal", action="store_true", help="Allow local Watchman self-heal actions.")
    args = parser.parse_args()

    args.status_dir.mkdir(parents=True, exist_ok=True)
    args.pid_file.write_text(str(os.getpid()), encoding="utf-8")

    until_epoch = compute_until_epoch(args.until_local, args.duration_hours)
    status = ValidationStatus(started_at=utc_timestamp(), until_at=epoch_to_local_iso(until_epoch))
    states: dict[str, LaneState] = {}
    lanes = build_lanes(args.full_suite_every, args.watchman_self_heal)

    append_jsonl(args.status_dir / "events.jsonl", {"event": "started", "timestamp": utc_timestamp(), "until_at": status.until_at})
    write_status(args.status_dir / "status.json", status, states)

    try:
        while time.time() < until_epoch:
            if args.max_iterations is not None and status.iteration >= args.max_iterations:
                break
            status.iteration += 1
            iteration_results: list[LaneResult] = []
            for lane in lanes:
                if status.iteration % lane.every_iterations != 0:
                    continue
                result = run_lane_safely(lane)
                iteration_results.append(result)
                state = states.setdefault(lane.name, LaneState())
                flagged = state.observe(result, args.three_strike_threshold)
                if flagged:
                    append_jsonl(
                        args.status_dir / "learning_queue.jsonl",
                        {
                            "timestamp": utc_timestamp(),
                            "lane": lane.name,
                            "description": lane.description,
                            "reason": result.detail,
                            "severity": result.severity,
                            "diagnosis": failure_hint(lane.name, result),
                            "three_strike_threshold": args.three_strike_threshold,
                            "output": result.output,
                        },
                    )

            status.ok = all(result.ok for result in iteration_results if result.severity in {"error", "critical"})
            status.last_results = [result_to_dict(result) for result in iteration_results]
            append_jsonl(
                args.status_dir / "events.jsonl",
                {
                    "event": "iteration",
                    "timestamp": utc_timestamp(),
                    "iteration": status.iteration,
                    "ok": status.ok,
                    "results": status.last_results,
                },
            )
            write_status(args.status_dir / "status.json", status, states)

            if args.max_iterations is not None and status.iteration >= args.max_iterations:
                break
            sleep_seconds = min(max(args.interval_seconds, 1), max(0, int(until_epoch - time.time())))
            if sleep_seconds <= 0:
                break
            time.sleep(sleep_seconds)
    finally:
        append_jsonl(args.status_dir / "events.jsonl", {"event": "stopped", "timestamp": utc_timestamp(), "iteration": status.iteration})
        write_status(args.status_dir / "status.json", status, states)

    return 0


def build_lanes(full_suite_every: int, watchman_self_heal: bool) -> tuple[ValidationLane, ...]:
    return (
        ValidationLane(
            "watchman_runtime",
            "Runtime, connector, Slack scope, Fleet read-only, and response-smoke Watchman check.",
            lambda: run_watchman_lane(watchman_self_heal),
        ),
        ValidationLane(
            "scenario_contracts",
            "Inline fast contracts for intent, response judging, source mismatch, and Fleet continuation rendering.",
            run_scenario_contracts,
        ),
        ValidationLane(
            "device_fleet_followups",
            "Fleet/device picker, platform selection, Fleet URL, other-user, and device context regressions.",
            lambda: run_pytest_lane(
                "device_fleet_followups",
                (
                    "tests/test_pipeline.py::test_pipeline_routes_requester_current_device_issue_to_device_picker",
                    "tests/test_pipeline.py::test_pipeline_resolves_platform_followup_against_prior_device_choices",
                    "tests/test_pipeline.py::test_pipeline_routes_fleet_host_url_to_device_health",
                    "tests/test_pipeline.py::test_pipeline_preserves_display_issue_context_when_hostname_selected",
                    "tests/test_pipeline.py::test_pipeline_routes_other_user_device_issue_to_device_picker",
                    "tests/test_fleetdm.py",
                    "tests/test_device_subject.py",
                ),
            ),
        ),
        ValidationLane(
            "conversation_followups",
            "Slack message flow, thread follow-up, duplicate suppression, and one-message edit-in-place regressions.",
            lambda: run_pytest_lane(
                "conversation_followups",
                (
                    "tests/test_slack_app_flow.py",
                    "tests/test_slack_text.py",
                    "tests/test_pipeline.py::test_pipeline_uses_conversation_context_for_followup_details",
                    "tests/test_pipeline.py::test_pipeline_resolution_update_clears_thread_context",
                ),
            ),
        ),
        ValidationLane(
            "response_judges",
            "Outgoing quality, renderer shape, no repeated steps, no source blob, and Polo-style compactness.",
            lambda: run_pytest_lane(
                "response_judges",
                (
                    "tests/test_outgoing_quality.py",
                    "tests/test_renderer.py",
                    "tests/test_llm_extractive.py",
                ),
            ),
        ),
        ValidationLane(
            "source_security_readonly",
            "Source relevance, validators, secret redaction, read-only CLI/Fleet, and requester-local Codex checks.",
            lambda: run_pytest_lane(
                "source_security_readonly",
                (
                    "tests/test_relevance.py",
                    "tests/test_validators.py",
                    "tests/test_security.py",
                    "tests/test_cli_retrieval.py",
                    "tests/test_codex_health.py",
                    "tests/test_composite_retrieval.py",
                    "tests/test_context_budget.py",
                ),
            ),
        ),
        ValidationLane(
            "full_pytest_suite",
            "Full Ralph regression suite.",
            lambda: run_pytest_lane("full_pytest_suite", ("tests",), timeout_seconds=900),
            every_iterations=max(1, full_suite_every),
        ),
    )


def run_lane_safely(lane: ValidationLane) -> LaneResult:
    started = time.monotonic()
    try:
        return lane.runner()
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        return LaneResult(
            name=lane.name,
            ok=False,
            detail=f"lane raised {type(exc).__name__}",
            duration_ms=duration_ms,
            severity="critical",
            output=sanitize_output(str(exc)),
        )


def run_watchman_lane(self_heal: bool) -> LaneResult:
    started = time.monotonic()
    report = run_once(WatchmanConfig(root=ROOT, self_heal=self_heal))
    duration_ms = int((time.monotonic() - started) * 1000)
    bad = [check for check in report.checks if not check.ok and check.severity in {"error", "critical"}]
    warnings = [check for check in report.checks if not check.ok and check.severity == "warning"]
    if bad:
        detail = "; ".join(f"{check.name}: {check.detail}" for check in bad[:4])
        return LaneResult("watchman_runtime", False, detail, duration_ms, "critical", sanitize_output(json.dumps(report.to_dict(), sort_keys=True)))
    if warnings:
        detail = "; ".join(f"{check.name}: {check.detail}" for check in warnings[:4])
        return LaneResult("watchman_runtime", True, "warnings: " + detail, duration_ms, "warning")
    return LaneResult("watchman_runtime", True, "Watchman checks passed", duration_ms)


def run_scenario_contracts() -> LaneResult:
    started = time.monotonic()
    failures: list[str] = []

    intent_cases = {
        "Check the health of my device": "device_lookup",
        "Outlook stopped producing sounds for notifications": "app_notification",
        "Why am I experiencing a flickering black screen?": "endpoint_peripheral",
        "how is my Codex session and MCP server health?": "codex_health",
        "Users windows system won't turn on or boot": "endpoint_power_boot",
    }
    for text, expected in intent_cases.items():
        actual = analyze_intent(text).label
        if actual != expected:
            failures.append(f"intent {text!r} -> {actual}, expected {expected}")

    bad_outlook_source = "\n".join(
        [
            "*Notification Check*",
            "*Next check:*",
            "- Check Slack notification settings.",
            "*Try this:*",
            "1. Check Outlook notification settings.",
            ":link: *Internal sources*",
            "- <https://confluence.example/slack|Slack>",
        ]
    )
    mismatch = judge_outgoing_response(
        bad_outlook_source,
        "app_notification",
        "Outlook stopped producing sounds for notifications mac",
        ("Slack",),
    )
    if mismatch.ok:
        failures.append("judge allowed Outlook request with Slack source")

    repeated_display = "\n".join(
        [
            "*Display / Dock Troubleshooting*",
            "*Next check:*",
            "- Which display is affected: built-in laptop screen, external monitor, or both?",
            "*Try this:*",
            "1. Confirm whether the flicker is on the built-in display, an external monitor, or both.",
        ]
    )
    display_judge = judge_outgoing_response(
        repeated_display,
        "endpoint_peripheral",
        "Why am I experiencing a flickering black screen?\nexternal monitor",
    )
    if display_judge.ok:
        failures.append("judge allowed repeated display question after user answered external monitor")

    fleet_source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/42",
        snippet=(
            "Fleet host: NV-PF5NX157; status: online; platform: windows; "
            "OS: Windows 11 Enterprise; model: ThinkPad X1 Carbon; "
            "disk available: 90%; failing policies: 0; critical failing policies: 0"
        ),
        authority="FleetDM",
    )
    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(fleet_source,),
            intent_label="endpoint_peripheral",
            context_text="Why am I experiencing a flickering black screen?\nexternal monitor\nNV-PF5NX157",
        )
    )
    if "Display / Dock Troubleshooting" not in rendered or "System Health" in rendered or "No immediate Fleet-backed action" in rendered:
        failures.append("Fleet device selection stopped at health instead of continuing troubleshooting")

    source_blob = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="NVIDIA-HCL SRO Site Support Runbook V1.1: This article contains general overview about Major Incident Management process.",
                        type=ClaimType.HYPOTHESIS,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            ),
            sources=(
                Source(
                    id="src_1",
                    title="NVIDIA-HCL SRO Site Support Runbook V1.1",
                    url="https://confluence.example/sro",
                    snippet="This article contains general overview about Major Incident Management process.",
                    authority="confluence",
                ),
            ),
            intent_label="endpoint_peripheral",
            context_text="Why am I experiencing a flickering black screen?",
        )
    )
    blob_judge = judge_outgoing_response(source_blob, "endpoint_peripheral", "Why am I experiencing a flickering black screen?")
    if blob_judge.ok:
        failures.append("judge allowed source-blob black screen answer")

    duration_ms = int((time.monotonic() - started) * 1000)
    if failures:
        return LaneResult("scenario_contracts", False, "; ".join(failures), duration_ms, "critical")
    return LaneResult("scenario_contracts", True, "inline scenario contracts passed", duration_ms)


def run_pytest_lane(name: str, selectors: tuple[str, ...], timeout_seconds: int = 420) -> LaneResult:
    command = ("python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", *selectors)
    started = time.monotonic()
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout_seconds,
        check=False,
        env=env,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    output = sanitize_output(proc.stdout)
    if proc.returncode != 0:
        return LaneResult(name, False, f"pytest failed with exit {proc.returncode}", duration_ms, "critical", output)
    summary = output.strip().splitlines()[-1] if output.strip() else "pytest passed"
    return LaneResult(name, True, summary, duration_ms, "info", output[-1200:])


def compute_until_epoch(until_local: str, duration_hours: float | None = None, now: datetime | None = None, tz_name: str = DEFAULT_TZ) -> float:
    tz = ZoneInfo(tz_name)
    current = now.astimezone(tz) if now else datetime.now(tz)
    if duration_hours is not None:
        return (current + timedelta(hours=duration_hours)).timestamp()

    hour_text, minute_text = until_local.split(":", 1)
    target = current.replace(hour=int(hour_text), minute=int(minute_text), second=0, microsecond=0)
    if target <= current:
        target += timedelta(days=1)
    return target.timestamp()


def epoch_to_local_iso(epoch: float, tz_name: str = DEFAULT_TZ) -> str:
    return datetime.fromtimestamp(epoch, ZoneInfo(tz_name)).isoformat()


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_output(text: str, max_chars: int = 6000) -> str:
    patterns = (
        r"xox[baprs]-[A-Za-z0-9-]+",
        r"xapp-[A-Za-z0-9-]+",
        r"Bearer\s+[A-Za-z0-9._~+/=-]+",
        r"(?i)(token|password|secret|api[_-]?key)=\S+",
    )
    cleaned = text
    for pattern in patterns:
        cleaned = __import__("re").sub(pattern, "[REDACTED]", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[-max_chars:]


def result_to_dict(result: LaneResult) -> dict:
    return {
        "name": result.name,
        "ok": result.ok,
        "detail": result.detail,
        "duration_ms": result.duration_ms,
        "severity": result.severity,
        "output": result.output,
    }


def write_status(path: Path, status: ValidationStatus, states: dict[str, LaneState]) -> None:
    payload = {
        "started_at": status.started_at,
        "until_at": status.until_at,
        "iteration": status.iteration,
        "ok": status.ok,
        "lanes": {name: state.__dict__ for name, state in sorted(states.items())},
        "last_results": status.last_results,
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True) + "\n")


def failure_hint(lane_name: str, result: LaneResult) -> str:
    hints = {
        "watchman_runtime": "Check runtime PID, Slack live scopes, connector auth, and recent socket logs. Keep external actions read-only.",
        "scenario_contracts": "Inspect intent routing, outgoing quality gates, and renderer continuation paths before changing retrieval.",
        "device_fleet_followups": "Inspect thread-scoped ConversationMemory, Fleet host URL parsing, and platform/status selection logic.",
        "conversation_followups": "Inspect Slack event gating, active thread tracking, edit-in-place flow, and short follow-up context handling.",
        "response_judges": "Inspect renderer shape and outgoing_quality blocks for legacy headings, duplicate steps, and raw source leakage.",
        "source_security_readonly": "Inspect source relevance, validators, CLI/Fleet read-only guards, and requester-local Codex restrictions.",
        "full_pytest_suite": "Use the failing test output to pick the smallest focused fix, then rerun targeted and full suites.",
    }
    return hints.get(lane_name, f"Review lane output: {result.detail}")


if __name__ == "__main__":
    raise SystemExit(main())
