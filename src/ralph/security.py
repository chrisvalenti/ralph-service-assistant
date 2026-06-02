from __future__ import annotations

import re
from dataclasses import dataclass


SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("slack_token", re.compile(r"\bxox(?:b|p|a|r|s)-[A-Za-z0-9-]{10,}\b")),
    ("slack_app_token", re.compile(r"\bxapp-[A-Za-z0-9-]{10,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL)),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}\b", re.IGNORECASE)),
    ("assignment_secret", re.compile(r"\b(password|passwd|pwd|secret|token|api[_-]?key)\s*[:=]\s*['\"]?[^'\"\s]{8,}", re.IGNORECASE)),
)


@dataclass(frozen=True)
class RedactionResult:
    text: str
    findings: tuple[str, ...]


def redact_secrets(text: str) -> RedactionResult:
    findings: list[str] = []
    redacted = text
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(redacted):
            findings.append(name)
            redacted = pattern.sub(f"[REDACTED_{name.upper()}]", redacted)
    return RedactionResult(text=redacted, findings=tuple(sorted(set(findings))))


def contains_secret_like_text(text: str) -> bool:
    return bool(redact_secrets(text).findings)

