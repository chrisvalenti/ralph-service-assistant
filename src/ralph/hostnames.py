from __future__ import annotations

import re


_SLACK_LINK_RE = re.compile(r"<(?!@)([^>|]+)(?:\|([^>]+))?>")
_TOKEN_RE = re.compile(r"\b[A-Za-z0-9][A-Za-z0-9._-]{2,62}\b")

_BLOCKED_HOST_TOKENS = {
    "apple",
    "darwin",
    "device",
    "devices",
    "fleet",
    "health",
    "hostname",
    "last",
    "mac",
    "macos",
    "model",
    "online",
    "offline",
    "platform",
    "serial",
    "system",
    "systems",
    "ubuntu",
    "windows",
}


def normalize_slack_links(text: str) -> str:
    """Return visible Slack link labels so linked hostnames remain parseable."""
    if "<" not in text:
        return text

    def replace_link(match: re.Match[str]) -> str:
        value = match.group(1).strip()
        label = (match.group(2) or "").strip()
        return label or value

    return _SLACK_LINK_RE.sub(replace_link, text)


def extract_host_identifier(text: str) -> str:
    normalized = normalize_slack_links(text)

    explicit = _first_explicit_host(normalized)
    if explicit:
        return explicit

    for line in normalized.replace("\r", "\n").split("\n"):
        candidate = _host_from_line(line)
        if candidate:
            return candidate

    for match in _TOKEN_RE.finditer(normalized):
        token = _clean_token(match.group(0))
        if is_likely_host_identifier(token):
            return token
    return ""


def device_selector_tokens(text: str) -> tuple[str, ...]:
    normalized = normalize_slack_links(text)
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(normalized):
        token = _clean_token(match.group(0))
        if token:
            tokens.append(token.lower())
    return tuple(dict.fromkeys(tokens))


def is_likely_host_identifier(token: str) -> bool:
    token = _clean_token(token)
    if not token or len(token) < 6 or len(token) > 63:
        return False
    lowered = token.lower()
    if lowered in _BLOCKED_HOST_TOKENS:
        return False
    if "@" in token or "://" in token:
        return False
    if re.fullmatch(r"NV-[A-Za-z0-9-]{4,}", token, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"DESKTOP-[A-Za-z0-9-]{4,}", token, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"omni-[A-Za-z0-9-]{4,}", token, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"[A-Z0-9]{6,16}", token) and re.search(r"[A-Z]", token) and re.search(r"\d", token):
        return True
    if "-" in token and re.search(r"\d", token) and re.search(r"[A-Za-z]", token):
        return True
    if lowered.startswith(("nv", "omni-")) and re.search(r"\d", lowered):
        return True
    return False


def _first_explicit_host(text: str) -> str:
    patterns = (
        r"\bNV-[A-Za-z0-9-]{4,}\b",
        r"\bDESKTOP-[A-Za-z0-9-]{4,}\b",
        r"\bomni-[A-Za-z0-9-]{4,}\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(0)
    return ""


def _host_from_line(line: str) -> str:
    stripped = line.strip()
    if not stripped:
        return ""
    label_match = re.match(r"(?i)^(?:host|hostname|device|system|serial)\s*[:|]\s*(.+)$", stripped)
    value = label_match.group(1).strip() if label_match else stripped
    first_token = _TOKEN_RE.search(value)
    if not first_token:
        return ""
    token = _clean_token(first_token.group(0))
    return token if is_likely_host_identifier(token) else ""


def _clean_token(token: str) -> str:
    return token.strip("`*_~.,:;()[]{}<>")
