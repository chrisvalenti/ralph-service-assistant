from __future__ import annotations

from dataclasses import dataclass, replace
import re

from ralph.models import Source


@dataclass(frozen=True)
class SourceBudget:
    source_limit: int = 3
    snippet_max_chars: int = 650
    total_snippet_chars: int = 1600


INTENT_BUDGETS: dict[str, SourceBudget] = {
    "simple_question": SourceBudget(source_limit=1, snippet_max_chars=360, total_snippet_chars=420),
    "endpoint_power_boot": SourceBudget(source_limit=2, snippet_max_chars=520, total_snippet_chars=900),
    "endpoint_peripheral": SourceBudget(source_limit=2, snippet_max_chars=520, total_snippet_chars=900),
    "endpoint_performance": SourceBudget(source_limit=2, snippet_max_chars=520, total_snippet_chars=900),
    "app_notification": SourceBudget(source_limit=2, snippet_max_chars=520, total_snippet_chars=900),
    "identity_access": SourceBudget(source_limit=2, snippet_max_chars=520, total_snippet_chars=1000),
    "network_access": SourceBudget(source_limit=2, snippet_max_chars=520, total_snippet_chars=1000),
    "document_access": SourceBudget(source_limit=2, snippet_max_chars=520, total_snippet_chars=1000),
    "runbook_lookup": SourceBudget(source_limit=3, snippet_max_chars=520, total_snippet_chars=1300),
    "service_management": SourceBudget(source_limit=3, snippet_max_chars=520, total_snippet_chars=1300),
    "data_platform": SourceBudget(source_limit=3, snippet_max_chars=520, total_snippet_chars=1300),
    "general_service_desk": SourceBudget(source_limit=3, snippet_max_chars=520, total_snippet_chars=1300),
}


def direct_render_sources(intent_label: str | None, sources: tuple[Source, ...]) -> tuple[Source, ...]:
    if intent_label == "codex_health":
        source = _first_authority(sources, "CodexLocalHealth")
        return (source,) if source else ()
    if intent_label == "device_lookup":
        source = _first_authority(sources, "FleetDMUserDevices")
        return (source,) if source else ()
    if intent_label == "device_health":
        source = _first_authority(sources, "FleetDM")
        return (source,) if source else ()
    if intent_label in {
        "endpoint_power_boot",
        "endpoint_peripheral",
        "endpoint_performance",
        "app_notification",
        "network_access",
        "access_issue",
    }:
        source = _first_authority(sources, "FleetDM")
        return (source,) if source else ()
    return ()


def budget_sources_for_answer(
    intent_label: str | None,
    sources: tuple[Source, ...],
    budget: SourceBudget | None = None,
) -> tuple[Source, ...]:
    active_budget = _budget_for_intent(intent_label, budget)
    if active_budget.source_limit <= 0 or active_budget.snippet_max_chars <= 0 or active_budget.total_snippet_chars <= 0:
        return ()

    selected: list[Source] = []
    remaining = active_budget.total_snippet_chars
    for source in sources:
        if len(selected) >= active_budget.source_limit:
            break
        cap = min(active_budget.snippet_max_chars, remaining)
        if cap < 80:
            break
        compact = compact_source(source, cap)
        selected.append(compact)
        remaining -= len(compact.snippet)
    return tuple(selected)


def compact_source(source: Source, snippet_max_chars: int) -> Source:
    snippet = _compact_text(source.snippet)
    if len(snippet) > snippet_max_chars:
        snippet = _clip(snippet, snippet_max_chars)
    return replace(source, snippet=snippet)


def source_context_stats(sources: tuple[Source, ...]) -> dict[str, int]:
    snippet_chars = sum(len(source.snippet) for source in sources)
    title_chars = sum(len(source.title) for source in sources)
    return {
        "source_count": len(sources),
        "snippet_chars": snippet_chars,
        "title_chars": title_chars,
        "estimated_context_tokens": _estimate_tokens(snippet_chars + title_chars),
    }


def _budget_for_intent(intent_label: str | None, override: SourceBudget | None) -> SourceBudget:
    base = INTENT_BUDGETS.get(intent_label or "", SourceBudget())
    if override is None:
        return base
    return SourceBudget(
        source_limit=min(base.source_limit, override.source_limit),
        snippet_max_chars=min(base.snippet_max_chars, override.snippet_max_chars),
        total_snippet_chars=min(base.total_snippet_chars, override.total_snippet_chars),
    )


def _first_authority(sources: tuple[Source, ...], authority: str) -> Source | None:
    normalized = authority.lower()
    for source in sources:
        if (source.authority or "").lower() == normalized:
            return source
    return None


def _compact_text(text: str) -> str:
    without_urls = re.sub(r"<https?://[^|>]+\\|([^>]+)>", r"\1", text)
    without_urls = re.sub(r"https?://\S+", "", without_urls)
    without_noise = re.sub(r"\bexternal site:\s*", "", without_urls, flags=re.IGNORECASE)
    return " ".join(without_noise.split()).strip(" -")


def _clip(text: str, max_chars: int) -> str:
    clipped = text[:max_chars].rsplit(" ", 1)[0].rstrip(".,;:")
    return f"{clipped}..." if clipped else text[:max_chars]


def _estimate_tokens(char_count: int) -> int:
    if char_count <= 0:
        return 0
    return max(1, round(char_count / 4))
