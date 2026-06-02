from __future__ import annotations

from dataclasses import dataclass
import re

from ralph.hostnames import extract_host_identifier
from ralph.triage import guided_follow_up_question


BLOCKED_OUTGOING_PHRASES = (
    "did not pass validation",
    "validation gate",
    "validation failed",
    "needs more evidence",
    "medium confidence",
    "high confidence",
    "source-backed",
    "hallucination",
    "setup needed",
    "could not complete the request. escalate",
    "use the linked guidance",
    "here are the concrete next steps",
    "i found a possible answer",
    "this article contains",
    "general overview about",
    "major incident management process",
    "i used a skill",
    "checking permissioned sources",
    "no immediate fleet-backed action",
    "continue normal troubleshooting",
)

NOISY_SOURCE_PHRASES = (
    "claude code",
    "read outlook emails",
    "it_feedback_email_training_guide",
    "training guide",
    "sk test sw",
    "psirt bug",
    "intern onboarding",
    "escalated tickets",
    "nvidia-hcl sro site support runbook",
)

APP_NOTIFICATION_ALIASES = {
    "outlook": ("outlook", "microsoft outlook"),
    "teams": ("teams", "microsoft teams", "ms teams"),
    "slack": ("slack",),
    "zoom": ("zoom",),
    "webex": ("webex",),
    "chrome": ("chrome", "google chrome"),
    "edge": ("edge", "microsoft edge"),
    "safari": ("safari",),
    "mail": ("mail", "apple mail"),
}

ACTIVE_DIAGNOSTIC_INTENTS = {
    "endpoint_power_boot",
    "endpoint_peripheral",
    "endpoint_performance",
    "app_notification",
    "network_access",
    "access_issue",
    "identity_access",
    "document_access",
    "runbook_lookup",
    "service_management",
    "data_platform",
    "general_service_desk",
}


@dataclass(frozen=True)
class OutgoingQualityResult:
    ok: bool
    reasons: tuple[str, ...] = ()


def judge_outgoing_response(
    text: str,
    intent_label: str | None = None,
    ticket_text: str | None = None,
    source_titles: tuple[str, ...] = (),
) -> OutgoingQualityResult:
    reasons: list[str] = []
    compact = text.strip()
    lowered = compact.lower()

    if not compact:
        reasons.append("empty outgoing response")

    blocked = [phrase for phrase in BLOCKED_OUTGOING_PHRASES if phrase in lowered]
    if blocked:
        reasons.append("contains internal validation or low-quality wording: " + ", ".join(blocked[:3]))

    noisy = [phrase for phrase in NOISY_SOURCE_PHRASES if phrase in lowered]
    noisy.extend(
        phrase
        for title in source_titles
        for phrase in NOISY_SOURCE_PHRASES
        if phrase in title.lower()
    )
    if noisy:
        reasons.append("contains noisy or irrelevant source title: " + ", ".join(noisy[:3]))

    duplicate_steps = _duplicate_numbered_steps(compact)
    if duplicate_steps:
        reasons.append("duplicate numbered step: " + duplicate_steps[0])

    duplicate_headings = _duplicate_headings(compact)
    if duplicate_headings:
        reasons.append("duplicate response section: " + duplicate_headings[0])

    raw_urls = _raw_urls_outside_slack_links(compact)
    if raw_urls:
        reasons.append("raw URL outside Slack source link")

    for heading in (
        "*Recommended Steps*",
        "*Do this*",
        "*What I Found*",
        "*Internal source*",
        "*Internal sources*",
        "*Trusted source*",
        "*Next Check*",
    ):
        if heading in compact:
            reasons.append("legacy/source heading leaked into outgoing response: " + heading)

    if intent_label in ACTIVE_DIAGNOSTIC_INTENTS:
        if len(compact) > 1500:
            reasons.append("active diagnostic response is too long")
        if compact.count("────────────────────") > 2:
            reasons.append("active diagnostic response has too many section dividers")
        if re.search(r"<https?://[^|>]+\|[^>]+>", compact) or ":link:" in compact:
            reasons.append("active diagnostic response exposes source links")
        required = ("*Next check:*",)
        if not all(item in compact for item in required):
            reasons.append("active diagnostic response missing Next check")
        if "*Try this:*" in compact and compact.count("\n1.") > 1:
            reasons.append("active diagnostic response has more than one Try this section")
        if _active_bullet_count(compact) > 8:
            reasons.append("active diagnostic response has too many bullets")

    if intent_label == "simple_question" and ticket_text and _looks_like_active_issue(ticket_text):
        reasons.append("active issue rendered as quick answer")

    if _looks_like_source_blob(compact):
        reasons.append("response reads like a retrieved source blob")

    if _exposes_endpoint_file_access(compact):
        reasons.append("response implies endpoint file access")

    mismatched_sources = _mismatched_app_sources(compact, intent_label, ticket_text, source_titles)
    if mismatched_sources:
        reasons.append("source app mismatch for request: " + ", ".join(mismatched_sources[:2]))

    answered_questions = _asks_for_known_information(compact, intent_label, ticket_text)
    if answered_questions:
        reasons.append("asks for information already present: " + ", ".join(answered_questions[:2]))

    return OutgoingQualityResult(ok=not reasons, reasons=tuple(sorted(set(reasons))))


def render_outgoing_quality_fallback(ticket_text: str, intent_label: str | None = None) -> str:
    question = guided_follow_up_question(ticket_text, intent_label)
    title = {
        "app_notification": "Notification Check",
        "endpoint_performance": "Performance Check",
        "network_access": "Network Diagnostics",
        "endpoint_peripheral": "Device Issue",
        "endpoint_power_boot": "Boot Issue",
        "access_issue": "Access Issue",
        "device_health": "System Health",
    }.get(intent_label or "", "Service Desk")

    return "\n\n".join(
        [
            f"*{title}*",
            "*Next check:*\n- " + question,
            "*Why:*\n- One missing detail determines the right support path.",
        ]
    )


def _duplicate_numbered_steps(text: str) -> tuple[str, ...]:
    seen: set[str] = set()
    duplicates: list[str] = []
    for line in text.splitlines():
        match = re.match(r"^\s*\d+\.\s+(.+)$", line)
        if not match:
            continue
        normalized = _normalize(match.group(1))
        if not normalized:
            continue
        if normalized in seen:
            duplicates.append(match.group(1).strip())
        seen.add(normalized)
    return tuple(duplicates)


def _duplicate_headings(text: str) -> tuple[str, ...]:
    headings = re.findall(r"^\*([^*\n]{2,80})\*$", text, flags=re.MULTILINE)
    seen: set[str] = set()
    duplicates: list[str] = []
    for heading in headings:
        normalized = _normalize(heading)
        if normalized in seen:
            duplicates.append(heading)
        seen.add(normalized)
    return tuple(duplicates)


def _raw_urls_outside_slack_links(text: str) -> tuple[str, ...]:
    without_slack_links = re.sub(r"<https?://[^|>]+\|[^>]+>", "", text)
    return tuple(re.findall(r"https?://\S+", without_slack_links))


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _active_bullet_count(text: str) -> int:
    return sum(1 for line in text.splitlines() if re.match(r"^\s*(?:[-•]|\d+\.)\s+", line))


def _looks_like_active_issue(text: str) -> bool:
    lowered = text.lower().replace("won't", "wont").replace("can't", "cannot")
    active_terms = (
        "black screen",
        "flicker",
        "flickering",
        "not working",
        "stopped",
        "failed",
        "failing",
        "cannot",
        "unable",
        "lost access",
        "won't boot",
        "wont boot",
        "overheating",
        "disconnect",
        "no sound",
    )
    return any(term in lowered for term in active_terms)


def _looks_like_source_blob(text: str) -> bool:
    lowered = text.lower()
    if any(phrase in lowered for phrase in ("this article contains", "general overview about", "major incident management process")):
        return True
    if lowered.count(" - ") >= 3 and any(term in lowered for term in ("runbook", "knowledge base", "faq", "kb00")):
        return True
    return False


def _exposes_endpoint_file_access(text: str) -> bool:
    lowered = text.lower()
    blocked_patterns = (
        r"\bpull files from\b",
        r"\bread files from\b",
        r"\bdownload files from\b",
        r"\bbrowse files on\b",
        r"\baccess (?:the )?(?:user'?s|employee'?s)?\s*files\b",
        r"\bcopy files from\b",
    )
    return any(re.search(pattern, lowered) for pattern in blocked_patterns)


def _mismatched_app_sources(
    text: str,
    intent_label: str | None,
    ticket_text: str | None,
    source_titles: tuple[str, ...] = (),
) -> tuple[str, ...]:
    if intent_label != "app_notification" or not ticket_text:
        return ()
    requested_apps = _app_targets(ticket_text)
    if not requested_apps:
        return ()

    visible_source_titles = re.findall(r"^\s*-\s*<https?://[^|>]+\|([^>]+)>", text, flags=re.MULTILINE)
    mismatches: list[str] = []
    for title in (*visible_source_titles, *source_titles):
        title_apps = _app_targets(title)
        if title_apps and title_apps.isdisjoint(requested_apps):
            mismatches.append(title)
    return tuple(mismatches)


def _app_targets(text: str) -> set[str]:
    lowered = text.lower()
    targets: set[str] = set()
    for app, aliases in APP_NOTIFICATION_ALIASES.items():
        if any(re.search(rf"\b{re.escape(alias)}\b", lowered) for alias in aliases):
            targets.add(app)
    return targets


def _asks_for_known_information(text: str, intent_label: str | None, ticket_text: str | None) -> tuple[str, ...]:
    if not ticket_text:
        return ()
    response = text.lower()
    context = ticket_text.lower().replace("built in", "built-in")
    reasons: list[str] = []

    display_target_known = any(
        term in context
        for term in ("external monitor", "external display", "built-in", "builtin", "both displays", "both screens", "dock", "docking")
    )
    if intent_label == "endpoint_peripheral" and display_target_known:
        repeated_display_prompts = (
            "which display is affected",
            "whether it affects the built-in screen, an external monitor, or both",
            "confirm whether the flicker is on the built-in display",
            "built-in display, an external monitor, or both",
            "built-in screen, external monitor, or both",
        )
        if any(prompt in response for prompt in repeated_display_prompts):
            reasons.append("display target")

    platform_known = any(re.search(rf"\b{platform}\b", context) for platform in ("mac", "macos", "windows"))
    if intent_label == "app_notification" and platform_known and "which platform is affected" in response:
        reasons.append("platform")

    requested_apps = _app_targets(context)
    if intent_label == "app_notification" and requested_apps and "which app is missing" in response:
        reasons.append("app")

    if _has_host_identifier(context) and any(phrase in response for phrase in ("send the hostname", "include the hostname", "hostname or device name")):
        reasons.append("hostname")

    return tuple(reasons)


def _has_host_identifier(text: str) -> bool:
    return bool(extract_host_identifier(text))
