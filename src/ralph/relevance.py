from __future__ import annotations

import re

from ralph.device_subject import DeviceSubjectScope, classify_device_subject
from ralph.hostnames import extract_host_identifier
from ralph.models import Source
from ralph.source_policy import (
    is_external_source,
    is_internal_source,
    is_low_trust_external_source,
    is_trusted_external_source,
    official_vendor_rank,
    order_sources_internal_first,
)


STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "for",
    "from",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "this",
    "to",
    "user",
    "users",
    "with",
    "won",
    "wont",
    "will",
}

NOISY_TITLE_TERMS = (
    "psirt bug",
    "sk test",
    "escalated tickets",
    "intern onboarding",
    "exit high level plan",
    "archived",
    "claude code",
    "training guide",
)

TOKEN_SYNONYMS = {
    "boot": {"boot", "startup", "start", "power", "safe", "bios", "uefi"},
    "camera": {"camera", "webcam", "video", "privacy", "driver", "device", "manager"},
    "microphone": {"microphone", "mic", "audio", "sound", "speaker", "input", "output"},
    "monitor": {"monitor", "display", "dock", "docking", "screen", "driver"},
    "power": {"power", "charger", "battery", "adapter", "fan", "light", "led", "turn"},
    "windows": {"windows", "win10", "win11", "microsoft"},
    "login": {"login", "signin", "sign", "sso", "account"},
    "locked": {"locked", "blocked", "disabled", "risk", "risky"},
    "password": {"password", "reset", "credential"},
    "outlook": {"outlook", "notification", "notifications", "alert", "sound", "focus", "permission"},
    "notification": {"notification", "notifications", "alert", "sound", "focus", "permission", "volume"},
    "notifications": {"notification", "notifications", "alert", "sound", "focus", "permission", "volume"},
    "sound": {"sound", "sounds", "alert", "volume", "output", "notification"},
}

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


def filter_relevant_sources(ticket_text: str, sources: tuple[Source, ...], limit: int = 5) -> tuple[Source, ...]:
    platform_hint = _platform_hint(ticket_text)
    fleet_sources = [
        source for source in sources
        if source.url and source.snippet and source.authority in {"FleetDM", "FleetDMUserDevices"} and _fleet_source_fits_query(ticket_text, source)
    ]
    scored = [
        (score_source_relevance(ticket_text, source), source)
        for source in sources
        if (
            source.url
            and source.snippet
            and source not in fleet_sources
            and not _looks_noisy(ticket_text, source)
            and _matches_issue_family(ticket_text, source)
            and _is_allowed_evidence_source(source)
        )
    ]
    ranked = [
        source
        for score, source in sorted(
            scored,
            key=lambda item: (
                0 if is_internal_source(item[1]) else 1,
                official_vendor_rank(item[1], platform_hint),
                -item[0],
                item[1].title.lower(),
            ),
        )
        if score >= 2
    ]
    return order_sources_internal_first(tuple(fleet_sources + ranked), platform_hint=platform_hint)[:limit]


def score_source_relevance(ticket_text: str, source: Source) -> int:
    query_tokens = _expand_tokens(_tokens(ticket_text))
    source_tokens = _tokens(" ".join((source.title, source.snippet, source.authority or "")))
    overlap = query_tokens & source_tokens
    score = len(overlap)

    query_lower = ticket_text.lower()
    source_lower = f"{source.title} {source.snippet}".lower()
    for phrase in _important_phrases(query_lower):
        if phrase in source_lower:
            score += 2

    if "windows" in query_tokens and "windows" in source_tokens:
        score += 1
    if {"boot", "power"} & query_tokens and {"boot", "power", "startup", "bios", "safe"} & source_tokens:
        score += 1
    if {"locked", "password"} & query_tokens and {"locked", "blocked", "password", "reset"} & source_tokens:
        score += 1

    return score


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower().replace("won't", "wont"))
        if len(token) > 2 and token not in STOPWORDS
    }


def _expand_tokens(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for token in tuple(tokens):
        expanded.update(TOKEN_SYNONYMS.get(token, ()))
    return expanded


def _important_phrases(text: str) -> tuple[str, ...]:
    phrases = []
    for phrase in ("won't turn on", "wont turn on", "will not turn on", "account locked", "password reset", "safe mode", "camera is not working", "camera not working", "not detected"):
        if phrase in text:
            phrases.append(phrase)
    return tuple(phrases)


def _platform_hint(text: str) -> str | None:
    lowered = text.lower()
    if any(term in lowered for term in ("windows", "win10", "win11", "microsoft", "pc", "thinkpad", "dell", "latitude", "alienware")):
        return "windows"
    if any(term in lowered for term in ("mac", "macos", "macbook", "apple", "darwin")):
        return "mac"
    return None


def _is_allowed_evidence_source(source: Source) -> bool:
    if is_internal_source(source):
        return True
    if not is_external_source(source):
        return True
    return is_trusted_external_source(source) and not is_low_trust_external_source(source)


def _looks_noisy(ticket_text: str, source: Source) -> bool:
    title = source.title.lower()
    if any(term in title for term in NOISY_TITLE_TERMS):
        return True
    if "bug" in title and "bug" not in ticket_text.lower():
        return True
    return False


def _matches_issue_family(ticket_text: str, source: Source) -> bool:
    query = ticket_text.lower().replace("won't", "wont")
    body = f"{source.title} {source.snippet}".lower()

    if any(term in query for term in ("wont turn on", "will not turn on", "won't turn on", "boot")):
        boot_power_terms = (
            "safe mode",
            "startup repair",
            "recovery drive",
            "system recovery",
            "boot into",
            "will not boot",
            "won't boot",
            "wont boot",
            "power on",
            "no power",
            "no lights",
            "no fan",
        )
        return any(term in body for term in boot_power_terms)

    if any(term in query for term in ("camera", "webcam", "microphone", "audio", "speaker", "bluetooth", "keyboard", "touchpad", "trackpad", "dock", "monitor", "display")):
        peripheral_terms = (
            "camera",
            "webcam",
            "microphone",
            "audio",
            "speaker",
            "bluetooth",
            "keyboard",
            "touchpad",
            "trackpad",
            "dock",
            "monitor",
            "display",
            "device manager",
            "privacy",
            "driver",
        )
        return any(term in body for term in peripheral_terms)

    if any(term in query for term in ("notification", "notifications", "alert", "sound", "sounds", "silent", "not producing")):
        requested_apps = _requested_app_targets(query)
        notification_terms = (
            "notification",
            "notifications",
            "alert",
            "alerts",
            "sound",
            "sounds",
            "focus",
            "do not disturb",
            "dnd",
            "volume",
            "output",
            "permission",
            "permissions",
        )
        if not any(term in body for term in notification_terms):
            return False
        if requested_apps:
            return any(_body_mentions_app(body, app) for app in requested_apps)
        return any(_body_mentions_app(body, app) for app in APP_NOTIFICATION_ALIASES)

    return True


def _fleet_source_fits_query(ticket_text: str, source: Source) -> bool:
    query = ticket_text.lower().replace("won't", "wont")
    if source.authority == "FleetDMUserDevices":
        subject = classify_device_subject(ticket_text)
        return (
            subject.scope in {DeviceSubjectScope.REQUESTER_CURRENT, DeviceSubjectScope.REQUESTER_OMNISTATION, DeviceSubjectScope.REQUESTER_OWNED, DeviceSubjectScope.OTHER_USER}
            or any(term in query for term in ("systems", "devices", "laptops", "computers", "machines", "my devices", "my systems"))
        )
    if any(term in query for term in ("wont turn on", "will not turn on", "won't turn on", "boot", "no power", "power on")):
        return any(term in query for term in ("system health", "device health", "fleet", "hostname", "check ")) and _has_host_identifier(query)
    return any(term in query for term in ("system health", "device health", "fleet", "uptime", "cve", "compliance", "health", "check ")) or _has_host_identifier(query)


def _has_host_identifier(text: str) -> bool:
    return bool(extract_host_identifier(text))


def _requested_app_targets(text: str) -> set[str]:
    return {
        app
        for app, aliases in APP_NOTIFICATION_ALIASES.items()
        if any(re.search(rf"\b{re.escape(alias)}\b", text, flags=re.IGNORECASE) for alias in aliases)
    }


def _body_mentions_app(body: str, app: str) -> bool:
    return any(re.search(rf"\b{re.escape(alias)}\b", body, flags=re.IGNORECASE) for alias in APP_NOTIFICATION_ALIASES.get(app, (app,)))
