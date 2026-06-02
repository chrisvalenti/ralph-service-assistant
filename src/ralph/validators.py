from __future__ import annotations

import asyncio
from dataclasses import replace
import re
from urllib.parse import urlparse

from ralph.hostnames import extract_host_identifier
from ralph.intent import analyze_intent
from ralph.models import BotResponse, Claim, ClaimType, Confidence, GateResult, Source, StructuredAnswer
from ralph.security import contains_secret_like_text
from ralph.source_policy import (
    is_external_source,
    is_internal_source,
    is_low_trust_external_source,
    is_trusted_external_source,
    order_source_ids_internal_first,
)
from ralph.triage import guided_follow_up_question


BLOCKED_CONFIDENCE_PHRASES = (
    "this will fix",
    "known working",
    "tested",
    "root cause confirmed",
)

ACCESS_AMBIGUITY_TERMS = (
    "lost access",
    "access issue",
    "access problem",
    "no access",
    "cannot access",
    "cant access",
    "can't access",
    "unable to access",
)

GENERIC_PROBLEM_TERMS = (
    "help",
    "issue",
    "problem",
    "not working",
    "doesnt work",
    "doesn't work",
    "broken",
    "trouble",
    "failing",
    "failed",
    "down",
    "lost access",
    "cannot access",
    "cant access",
    "can't access",
    "unable to access",
)

SPECIFIC_DETAIL_TERMS = (
    "401",
    "403",
    "404",
    "500",
    "account locked",
    "adapter",
    "battery",
    "bios",
    "bitlocker",
    "blocked",
    "blue screen",
    "bluetooth",
    "boot",
    "bsod",
    "camera",
    "charger",
    "claude",
    "confluence",
    "credential",
    "databricks",
    "denied",
    "disk",
    "dock",
    "driver",
    "duo",
    "edge",
    "error",
    "file",
    "folder",
    "globalprotect",
    "headset",
    "intune",
    "jira",
    "keyboard",
    "locked",
    "login",
    "microphone",
    "mfa",
    "monitor",
    "notification",
    "notifications",
    "onedrive",
    "okta",
    "outlook",
    "panGPS",
    "permission denied",
    "password",
    "power",
    "ram",
    "safe mode",
    "servicenow",
    "sharepoint",
    "slack",
    "slow",
    "sluggish",
    "sound",
    "speaker",
    "sso",
    "teams",
    "thermal",
    "touchpad",
    "timeout",
    "turn on",
    "vpn",
    "webcam",
    "wifi",
    "wi-fi",
    "nvwrls2",
    "nv_visitor",
    "dns",
    "routing",
    "local network",
    "will not boot",
    "wont boot",
    "won't boot",
)


async def run_validation_gates(answer: StructuredAnswer, sources: tuple[Source, ...], ticket_text: str) -> tuple[GateResult, ...]:
    return await asyncio.gather(
        evidence_safety_gate(answer, sources),
        intent_fit_gate(answer, sources, ticket_text),
        source_precedence_gate(answer, sources),
        quality_consistency_gate(answer, sources, ticket_text),
        source_hygiene_gate(answer, sources),
        source_reputation_gate(answer, sources),
        simplicity_gate(answer),
        presentation_polish_gate(answer),
        tone_gate(answer),
    )


async def evidence_safety_gate(answer: StructuredAnswer, sources: tuple[Source, ...]) -> GateResult:
    reasons: list[str] = []
    source_by_id = {source.id: source for source in sources}

    for claim in answer.claims:
        if contains_secret_like_text(claim.claim):
            reasons.append("claim contains secret-like text")

        if claim.type != ClaimType.QUESTION and not claim.source_ids:
            reasons.append(f"{claim.type.value} claim lacks source IDs")

        if claim.type == ClaimType.RECOMMENDED_STEP and not claim.source_ids:
            reasons.append("recommended step lacks source IDs")

        missing_source_ids = [source_id for source_id in claim.source_ids if source_id not in source_by_id]
        if missing_source_ids:
            reasons.append(f"claim references missing sources: {', '.join(missing_source_ids)}")

        for source_id in claim.source_ids:
            source = source_by_id.get(source_id)
            if source and not source.accessible:
                reasons.append(f"claim references inaccessible source: {source_id}")

        lowered = claim.claim.lower()
        if any(phrase in lowered for phrase in BLOCKED_CONFIDENCE_PHRASES) and not claim.validation_evidence:
            reasons.append("claim uses unsupported validation language")

    for source in sources:
        if contains_secret_like_text(source.url) or contains_secret_like_text(source.snippet):
            reasons.append(f"source {source.id} contains secret-like text")
        if source.url and not _is_valid_url(source.url):
            reasons.append(f"source {source.id} has invalid URL")

    return GateResult(ok=not reasons, gate="evidence_safety", reasons=tuple(sorted(set(reasons))))


async def quality_consistency_gate(answer: StructuredAnswer, sources: tuple[Source, ...], ticket_text: str) -> GateResult:
    reasons: list[str] = []
    if len(ticket_text.strip()) < 12:
        reasons.append("ticket context is too short")

    supported_claims = [
        claim for claim in answer.claims
        if claim.allowed and (claim.type == ClaimType.QUESTION or claim.source_ids)
    ]
    if not supported_claims and not answer.source_gaps:
        reasons.append("answer has no supported claims or source gaps")

    if answer.confidence == Confidence.HIGH:
        has_high_source_claim = any(
            claim.allowed and claim.confidence == Confidence.HIGH and claim.source_ids
            for claim in answer.claims
        )
        if not has_high_source_claim:
            reasons.append("high confidence is not justified by high-confidence sourced claims")

    if sources and not any(_is_valid_url(source.url) for source in sources):
        reasons.append("no valid source links available")

    return GateResult(ok=not reasons, gate="quality_consistency", reasons=tuple(sorted(set(reasons))))


async def intent_fit_gate(answer: StructuredAnswer, sources: tuple[Source, ...], ticket_text: str) -> GateResult:
    reasons: list[str] = []
    intent = analyze_intent(ticket_text)
    has_fleet_health = any(source.authority == "FleetDM" for source in sources)
    has_fleet_user_devices = any(source.authority == "FleetDMUserDevices" for source in sources)

    if has_fleet_health and intent.label == "endpoint_power_boot":
        reasons.append("fleet health summary does not answer a boot/power ticket")
    if has_fleet_user_devices and intent.label != "device_lookup":
        reasons.append("fleet user-device list does not match ticket intent")

    return GateResult(ok=not reasons, gate="intent_fit", reasons=tuple(sorted(set(reasons))))


async def source_hygiene_gate(answer: StructuredAnswer, sources: tuple[Source, ...]) -> GateResult:
    reasons: list[str] = []
    source_ids = {source.id for source in sources}
    cited_ids = [source_id for claim in answer.claims for source_id in claim.source_ids]

    if len(set(cited_ids)) > 3:
        reasons.append("too many cited sources for a concise answer")
    for claim in answer.claims:
        if len(claim.source_ids) > 2:
            reasons.append("claim cites too many sources")
        if any(source_id not in source_ids for source_id in claim.source_ids):
            reasons.append("claim cites unknown source")

    return GateResult(ok=not reasons, gate="source_hygiene", reasons=tuple(sorted(set(reasons))))


async def source_reputation_gate(answer: StructuredAnswer, sources: tuple[Source, ...]) -> GateResult:
    reasons: list[str] = []
    source_by_id = {source.id: source for source in sources}

    for claim in answer.claims:
        if not claim.allowed or claim.type == ClaimType.QUESTION:
            continue
        for source_id in claim.source_ids:
            source = source_by_id.get(source_id)
            if not source or not is_external_source(source):
                continue
            if is_low_trust_external_source(source):
                reasons.append(f"claim cites blocked low-trust external source: {source_id}")
            elif not is_trusted_external_source(source):
                reasons.append(f"claim cites untrusted external source: {source_id}")

    return GateResult(ok=not reasons, gate="source_reputation", reasons=tuple(sorted(set(reasons))))


async def source_precedence_gate(answer: StructuredAnswer, sources: tuple[Source, ...]) -> GateResult:
    reasons: list[str] = []
    source_by_id = {source.id: source for source in sources}
    internal_source_ids = {source.id for source in sources if is_internal_source(source)}

    for claim in answer.claims:
        if not claim.allowed or claim.type == ClaimType.QUESTION:
            continue

        cited_sources = [source_by_id[source_id] for source_id in claim.source_ids if source_id in source_by_id]
        cited_internal = [source for source in cited_sources if is_internal_source(source)]
        cited_external = [source for source in cited_sources if is_external_source(source)]

        if internal_source_ids and cited_external and not cited_internal:
            reasons.append("external source cited while an internal source is available")
        if claim.type == ClaimType.RECOMMENDED_STEP and cited_external and not cited_internal:
            if claim.confidence == Confidence.HIGH or answer.confidence == Confidence.HIGH:
                reasons.append("external-only remediation cannot be high confidence")

    return GateResult(ok=not reasons, gate="source_precedence", reasons=tuple(sorted(set(reasons))))


async def simplicity_gate(answer: StructuredAnswer) -> GateResult:
    reasons: list[str] = []
    allowed_claims = [claim for claim in answer.claims if claim.allowed]

    if len(allowed_claims) > 5:
        reasons.append("answer has too many claims")
    for claim in allowed_claims:
        if len(claim.claim) > 420:
            reasons.append("claim is too long")
    if len(answer.source_gaps) > 3:
        reasons.append("too many source gaps")

    return GateResult(ok=not reasons, gate="simplicity", reasons=tuple(sorted(set(reasons))))


async def presentation_polish_gate(answer: StructuredAnswer) -> GateResult:
    reasons: list[str] = []
    for claim in answer.claims:
        if re.search(r"https?://", claim.claim):
            reasons.append("claim contains a raw URL; links belong in the source section")
        if re.search(r"\b(?:use|review|follow)\s+the\s+linked\s+guidance\b", claim.claim, flags=re.IGNORECASE):
            reasons.append("claim hides the action behind linked guidance")
        if _looks_like_source_summary_claim(claim.claim):
            reasons.append("claim reads like a source summary instead of an answer")
        if claim.claim.count(";") > 5:
            reasons.append("claim reads like raw telemetry instead of a polished response")
        if claim.claim.count("http") > 1:
            reasons.append("claim contains too many inline links")
    return GateResult(ok=not reasons, gate="presentation_polish", reasons=tuple(sorted(set(reasons))))


async def tone_gate(answer: StructuredAnswer) -> GateResult:
    reasons: list[str] = []
    blocked_terms = (
        "as an ai",
        "i think",
        "maybe",
        "probably",
        "medium confidence",
        "needs more evidence",
        "hallucination",
        "validation gate",
        "use the linked guidance",
    )
    for claim in answer.claims:
        lowered = claim.claim.lower()
        if any(term in lowered for term in blocked_terms):
            reasons.append("claim uses non-operational or uncertain wording")

    return GateResult(ok=not reasons, gate="tone", reasons=tuple(sorted(set(reasons))))


def filter_supported_claims(answer: StructuredAnswer, sources: tuple[Source, ...]) -> StructuredAnswer:
    source_ids = {source.id for source in sources if source.accessible and _is_valid_url(source.url)}
    sources_by_id = {source.id: source for source in sources}
    filtered: list[Claim] = []
    for claim in answer.claims:
        if not claim.allowed:
            continue
        if claim.type == ClaimType.QUESTION:
            filtered.append(claim)
            continue
        if not claim.source_ids:
            continue
        if all(source_id in source_ids for source_id in claim.source_ids):
            filtered.append(replace(claim, source_ids=order_source_ids_internal_first(claim.source_ids, sources_by_id)))

    confidence = answer.confidence if filtered else Confidence.NEEDS_MORE_EVIDENCE
    return StructuredAnswer(
        claims=tuple(filtered),
        confidence=confidence,
        escalation_owner=answer.escalation_owner,
        source_gaps=answer.source_gaps,
    )


def has_conflicting_sources(sources: tuple[Source, ...]) -> bool:
    snippets = " ".join(source.snippet.lower() for source in sources)
    conflict_terms = ("deprecated", "do not use", "replaced by", "conflicts with", "superseded")
    return any(term in snippets for term in conflict_terms)


def safe_fallback(
    sources: tuple[Source, ...],
    reason: str,
    owner_team: str | None = None,
    intent_label: str | None = None,
    source_gaps: tuple[str, ...] = (),
    ticket_text: str = "",
) -> BotResponse:
    if intent_label or reason in {"ambiguous access target", "no relevant source match"}:
        question = guided_follow_up_question(ticket_text, intent_label, reason)
    elif reason in {"identity mapping missing", "retrieval failed", "answer generation failed"}:
        question = guided_follow_up_question(ticket_text, intent_label, reason)
    elif reason == "no relevant source match":
        question = guided_follow_up_question(ticket_text, intent_label, reason)
    else:
        question = "Please provide the affected system, exact error, user impact, timestamp, and any recent change context."

    fallback_claims = [
        Claim(
            claim=question,
            type=ClaimType.QUESTION,
            confidence=Confidence.NEEDS_MORE_EVIDENCE,
            allowed=True,
        ),
    ]

    escalation_owner = owner_team or _first_owner(sources)
    if escalation_owner:
        fallback_claims.append(
            Claim(
                claim=f"Escalate to {escalation_owner} with the ticket context and related source links.",
                type=ClaimType.ESCALATION,
                source_ids=tuple(source.id for source in sources[:1] if source.url),
                confidence=Confidence.NEEDS_MORE_EVIDENCE,
                allowed=bool(sources[:1]),
            )
        )

    return BotResponse(
        answer=StructuredAnswer(
            claims=tuple(fallback_claims),
            confidence=Confidence.NEEDS_MORE_EVIDENCE,
            escalation_owner=escalation_owner,
            source_gaps=source_gaps[:3] or ("No source-backed remediation was validated.",),
        ),
        sources=sources,
        fallback_reason=reason,
        intent_label=intent_label,
    )


def _first_owner(sources: tuple[Source, ...]) -> str | None:
    for source in sources:
        if source.owner_team:
            return source.owner_team
    return None


def _is_valid_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def looks_vague(text: str) -> bool:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) < 20 and not _has_specific_detail(compact):
        return True
    useful_markers = ("error", "fail", "unable", "cannot", "can't", "ticket", "incident", "user", "service", "login", "timeout", "boot", "turn on", "power", "locked", "vpn", "access", "system health", "device health", "codex", "ssh", "mcp", "mpc", "uptime", "cve", "compliance", "crash", "cpu", "memory", "ram", "overheating", "thermal", "fan", "slow", "sluggish", "notification", "sound", "alert", "outlook", "dns", "routing", "local network", "nvwrls2", "nv_visitor")
    if any(marker in compact.lower() for marker in useful_markers):
        return False
    return analyze_intent(compact).label == "general_service_desk"


def clarification_needed_reason(text: str, intent_label: str | None = None) -> str | None:
    if intent_label in {"simple_question", "codex_health", "device_lookup"}:
        return None
    compact = re.sub(r"\s+", " ", text).strip()
    if looks_vague(compact):
        return "insufficient ticket detail"
    if looks_ambiguous_access_issue(compact):
        return "ambiguous access target"
    if intent_label == "app_notification" and _needs_notification_platform(compact):
        return "insufficient ticket detail"
    if intent_label == "endpoint_peripheral" and _needs_peripheral_target(compact):
        return "insufficient ticket detail"
    if _looks_generic_problem_without_specifics(compact, intent_label):
        return "insufficient ticket detail"
    return None


def looks_ambiguous_access_issue(text: str) -> bool:
    compact = re.sub(r"\s+", " ", text).strip().lower().replace("won't", "wont").replace("can't", "cannot")
    if not any(term.lower().replace("can't", "cannot") in compact for term in ACCESS_AMBIGUITY_TERMS):
        return False
    return not _has_specific_detail(compact)


def _looks_generic_problem_without_specifics(text: str, intent_label: str | None = None) -> bool:
    if intent_label in {"endpoint_power_boot", "endpoint_peripheral", "endpoint_performance", "app_notification", "network_access", "device_health"}:
        return False
    compact = re.sub(r"\s+", " ", text).strip().lower().replace("won't", "wont").replace("can't", "cannot")
    if not any(term.lower().replace("can't", "cannot") in compact for term in GENERIC_PROBLEM_TERMS):
        return False
    return not _has_specific_detail(compact)


def _has_specific_detail(text: str) -> bool:
    compact = text.lower().replace("won't", "wont").replace("can't", "cannot")
    return any(term.lower().replace("can't", "cannot") in compact for term in SPECIFIC_DETAIL_TERMS)


def _needs_notification_platform(text: str) -> bool:
    compact = text.lower()
    has_app = any(app in compact for app in ("outlook", "teams", "slack", "zoom", "webex", "chrome", "edge", "safari", "mail"))
    has_platform = any(platform in compact for platform in ("mac", "macos", "windows", "ios", "android"))
    return has_app and not has_platform


def _needs_peripheral_target(text: str) -> bool:
    compact = text.lower()
    display_issue = any(term in compact for term in ("screen", "black screen", "flicker", "flickering", "display", "monitor"))
    has_target = any(term in compact for term in ("built-in", "builtin", "external", "dock", "docking", "both", "login", "boot", "after login"))
    has_host = _has_host_identifier(compact)
    return display_issue and not (has_target or has_host)


def _has_host_identifier(text: str) -> bool:
    return bool(extract_host_identifier(text))


def _looks_like_source_summary_claim(text: str) -> bool:
    compact = re.sub(r"\s+", " ", text).strip().lower()
    source_summary_patterns = (
        "this article contains",
        "general overview about",
        "major incident management process",
        "knowledge base -",
        "runbook v",
    )
    if any(pattern in compact for pattern in source_summary_patterns):
        return True
    if compact.count(" - ") >= 3 and any(term in compact for term in ("kb", "faq", "runbook", "process")):
        return True
    return False


def _question_for_intent(intent_label: str) -> str:
    prompts = {
        "endpoint_power_boot": "Confirm whether the device has power signs (lights/fan/display), whether Windows starts at all, the exact screen or error, device model, user impact, and recent updates or hardware changes.",
        "access_issue": "What access is lost: login, VPN, app, Wi-Fi, device compliance, or file/site access? Include the exact error or screenshot.",
        "identity_access": "Confirm the app/service, exact login error, whether password reset or MFA changed recently, scope of impact, timestamp, and what access path the user is using.",
        "network_access": "Confirm the network path, exact error, location/VPN state, affected service, whether others are impacted, timestamp, and any recent device or network change.",
        "endpoint_performance": "Confirm the hostname, symptom, time window, user impact, and whether this is CPU, memory, heat, fan, battery, disk, or general slowness.",
        "app_notification": "Confirm the app, platform, notification/sound setting state, Focus/DND state, selected output, and whether the app is running.",
        "endpoint_peripheral": "Confirm the hostname, exact error, affected app or device, whether another app is using it, and what endpoint steps were already tried.",
        "document_access": "Confirm the file/site URL, permission error, expected access level, whether others can open it, and whether access changed recently.",
        "device_lookup": "Send the username or email address so I can list that user's Fleet devices.",
        "runbook_lookup": "Confirm the service name, exact symptom, runbook or wiki area if known, environment, and whether this is a new incident or recurring issue.",
        "service_management": "Confirm the ticket number, affected service, exact symptom, user impact, timestamp, and any known assignment group or related KB.",
        "data_platform": "Confirm the workspace, dashboard/table/job name, exact error, timestamp, query or job link if available, and whether this is data freshness, access, or execution failure.",
        "device_health": "Confirm whether this is a health check only or an active user issue, the hostname, exact symptom, user impact, uptime/reboot status, and any CVE or compliance item that needs action.",
        "codex_health": "Ask about your own local Codex, SSH, MCP, or connector health. I will not inspect another user's Codex runtime.",
        "simple_question": "Add the app, service, or team name if you want me to narrow the answer.",
    }
    return prompts.get(intent_label, "Confirm the affected system, exact error, user impact, timestamp, what changed recently, and what has already been tried.")
