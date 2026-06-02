from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re

from ralph.hostnames import extract_host_identifier


class DeviceSubjectScope(StrEnum):
    EXPLICIT_HOST = "explicit_host"
    REQUESTER_CURRENT = "requester_current"
    REQUESTER_OMNISTATION = "requester_omnistation"
    REQUESTER_OWNED = "requester_owned"
    OTHER_USER = "other_user"
    OTHER_USER_UNKNOWN = "other_user_unknown"
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True)
class DeviceSubject:
    scope: DeviceSubjectScope
    target_user: str | None = None
    target_host: str | None = None
    reason: str = ""


DEVICE_TERMS = (
    "device",
    "devices",
    "system",
    "systems",
    "laptop",
    "laptops",
    "computer",
    "computers",
    "machine",
    "machines",
    "workstation",
    "workstations",
    "mac",
    "macbook",
    "pc",
    "windows",
)

SELF_CURRENT_PHRASES = (
    "my device",
    "my system",
    "my laptop",
    "my computer",
    "my machine",
    "my workstation",
    "my mac",
    "my macbook",
    "my pc",
    "my windows",
    "this device",
    "this system",
    "this laptop",
    "this computer",
    "this machine",
    "current device",
    "current system",
    "current laptop",
    "current computer",
    "current machine",
)

OMNISTATION_PHRASES = (
    "my omnistation",
    "my omni station",
    "my linux vdi",
    "my linux machine",
    "my always-on linux",
    "my always on linux",
    "my workstation vdi",
    "my codex workstation",
    "my codex machine",
    "my dev box",
    "my linux dev box",
    "the linux machine in codex",
)

SELF_OWNED_PHRASES = (
    "my devices",
    "my systems",
    "my laptops",
    "my computers",
    "my machines",
    "one of my devices",
    "one of my systems",
    "one of my laptops",
    "my other device",
    "my other system",
    "my other laptop",
    "how many systems do i",
    "how many devices do i",
    "what systems do i",
    "what devices do i",
)

OTHER_USER_UNKNOWN_PHRASES = (
    "the user's device",
    "the user's system",
    "the user's laptop",
    "the user's computer",
    "users device",
    "users system",
    "users laptop",
    "users computer",
    "user's device",
    "user's system",
    "user's laptop",
    "user's computer",
    "their device",
    "their system",
    "their laptop",
    "their computer",
    "someone else's device",
    "someone else's system",
    "someone else's laptop",
)


def classify_device_subject(text: str, requester_identity: str = "") -> DeviceSubject:
    compact = _compact(text)
    lowered = compact.lower()

    host = _first_host_identifier(compact)
    if host:
        return DeviceSubject(DeviceSubjectScope.EXPLICIT_HOST, target_host=host, reason="explicit host identifier")

    explicit_user = _explicit_target_user(compact)
    if explicit_user:
        if _same_user(explicit_user, requester_identity):
            return DeviceSubject(DeviceSubjectScope.REQUESTER_OWNED, target_user=requester_identity or explicit_user, reason="requester named themself")
        return DeviceSubject(DeviceSubjectScope.OTHER_USER, target_user=explicit_user, reason="explicit other user")

    if any(phrase in lowered for phrase in OMNISTATION_PHRASES):
        return DeviceSubject(DeviceSubjectScope.REQUESTER_OMNISTATION, target_user=requester_identity or None, reason="requester OmniStation")

    if any(phrase in lowered for phrase in SELF_OWNED_PHRASES):
        return DeviceSubject(DeviceSubjectScope.REQUESTER_OWNED, target_user=requester_identity or None, reason="requester owned devices")

    if any(phrase in lowered for phrase in SELF_CURRENT_PHRASES):
        return DeviceSubject(DeviceSubjectScope.REQUESTER_CURRENT, target_user=requester_identity or None, reason="requester current device")

    if _first_person_device_issue(lowered):
        return DeviceSubject(DeviceSubjectScope.REQUESTER_CURRENT, target_user=requester_identity or None, reason="first-person device issue")

    if any(phrase in lowered for phrase in OTHER_USER_UNKNOWN_PHRASES):
        return DeviceSubject(DeviceSubjectScope.OTHER_USER_UNKNOWN, reason="other user without identifier")

    return DeviceSubject(DeviceSubjectScope.UNSPECIFIED)


def should_lookup_user_devices(subject: DeviceSubject) -> bool:
    return subject.scope in {
        DeviceSubjectScope.REQUESTER_CURRENT,
        DeviceSubjectScope.REQUESTER_OMNISTATION,
        DeviceSubjectScope.REQUESTER_OWNED,
        DeviceSubjectScope.OTHER_USER,
    }


def _explicit_target_user(text: str) -> str:
    email = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)
    if email:
        return email.group(0)

    patterns = (
        r"(?:systems|devices|laptops|computers|machines)\s+(?:for|under|assigned to|belonging to)\s+([A-Za-z][A-Za-z0-9._-]+)",
        r"how many\s+(?:systems|devices|laptops|computers|machines)\s+does\s+([A-Za-z][A-Za-z0-9._-]+)\s+have",
        r"\b([A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?)'s\s+(?:device|system|laptop|computer|machine|mac|macbook|pc|windows)",
        r"(?:the\s+)?(?:user|username|employee)(?!')\s+(?:is\s+)?([A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?)",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            candidate = _clean_user_candidate(match.group(1))
            if candidate:
                return candidate
    return ""


def _first_person_device_issue(text: str) -> bool:
    if not re.search(r"\b(i|i'm|im|i am|me|my)\b", text):
        return False
    return any(re.search(rf"\b{re.escape(term)}\b", text) for term in DEVICE_TERMS)


def _first_host_identifier(text: str) -> str:
    return extract_host_identifier(text)


def _same_user(candidate: str, requester_identity: str) -> bool:
    if not candidate or not requester_identity:
        return False
    candidate_key = candidate.lower().split("@", 1)[0]
    requester_key = requester_identity.lower().split("@", 1)[0]
    return candidate.lower() == requester_identity.lower() or candidate_key == requester_key


def _clean_user_candidate(candidate: str) -> str:
    value = candidate.strip(" \t\n\r.,:;()[]<>")
    if not value:
        return ""
    if value.lower().startswith("the "):
        return ""
    blocked = {
        "a",
        "an",
        "my",
        "our",
        "the",
        "their",
        "this",
        "that",
        "user",
        "username",
        "employee",
        "device",
        "devices",
        "system",
        "systems",
    }
    if value.lower() in blocked:
        return ""
    return value


def _compact(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("`", "")).strip()
