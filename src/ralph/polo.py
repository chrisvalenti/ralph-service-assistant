from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PoloObservation:
    is_polo_like: bool
    device_name: str | None = None
    device_model: str | None = None
    uptime_days: int | None = None
    cves: tuple[str, ...] = ()
    health_terms: tuple[str, ...] = ()

    def search_terms(self) -> str:
        terms: list[str] = []
        terms.extend(term for term in (self.device_name, self.device_model) if term)
        if self.uptime_days is not None:
            terms.append(f"uptime {self.uptime_days} days reboot windows")
        if self.cves:
            terms.append("edge cve vulnerability browser update")
            terms.extend(self.cves[:4])
        terms.extend(self.health_terms)
        return " ".join(terms)


def parse_polo_observation(text: str) -> PoloObservation:
    normalized = _normalize(text)
    lowered = normalized.lower()
    is_polo_like = _looks_like_polo(lowered)
    device_name = _first_match(r"\bsystem health\s*-\s*([A-Za-z0-9_.-]+)", normalized)
    if not device_name:
        device_name = _first_match(r"\breporting on\s+([A-Za-z0-9_.-]+)", normalized)
    device_model = _device_model(normalized, device_name)
    uptime_days = _uptime_days(normalized)
    cves = tuple(sorted(set(re.findall(r"\bCVE-\d{4}-\d{4,8}\b", normalized, flags=re.IGNORECASE))))
    health_terms = _health_terms(lowered)

    return PoloObservation(
        is_polo_like=is_polo_like,
        device_name=device_name,
        device_model=device_model,
        uptime_days=uptime_days,
        cves=cves,
        health_terms=health_terms,
    )


def _normalize(text: str) -> str:
    normalized = text.replace("\u2014", "-").replace("\u2013", "-").replace("\u00b7", "-")
    return re.sub(r"\s+", " ", normalized).strip()


def _looks_like_polo(lowered: str) -> bool:
    markers = (
        "system health",
        "reporting on",
        "top processes",
        "compliance",
        "crashes",
        "cpu idle",
        "memory used",
        "disk used",
    )
    return sum(1 for marker in markers if marker in lowered) >= 2


def _first_match(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if not match:
        return None
    return match.group(1).strip(" .,:;")


def _device_model(text: str, device_name: str | None) -> str | None:
    match = re.search(r"\breporting on\s+[A-Za-z0-9_.-]+\s*-\s*([^-\n]+?)(?:\s+-\s*|\s*$)", text, flags=re.IGNORECASE)
    if match:
        model = match.group(1).strip(" .,:;")
        if model and model != device_name:
            return model
    match = re.search(r"\bthinkpad\b[^,\n-]*(?:gen\s+\d+)?", text, flags=re.IGNORECASE)
    if match:
        return match.group(0).strip(" .,:;")
    return None


def _uptime_days(text: str) -> int | None:
    match = re.search(r"\buptime:\s*(\d+)\s+days?\b", text, flags=re.IGNORECASE)
    if not match:
        return None
    return int(match.group(1))


def _health_terms(lowered: str) -> tuple[str, ...]:
    terms = []
    for marker, term in (
        ("microsoft edge", "microsoft edge browser update"),
        ("edge", "edge browser update"),
        ("cves", "known vulnerabilities cve"),
        ("compliance", "endpoint compliance policy"),
        ("crowdstrike", "crowdstrike falcon endpoint"),
        ("defender", "microsoft defender endpoint"),
        ("crashes", "windows crash reports"),
        ("top processes", "windows top processes performance"),
        ("cpu idle", "windows performance cpu memory disk"),
    ):
        if marker in lowered:
            terms.append(term)
    return tuple(terms)
