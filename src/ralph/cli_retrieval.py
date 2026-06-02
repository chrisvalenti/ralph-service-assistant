from __future__ import annotations

import asyncio
import json
import logging
import shutil
from dataclasses import dataclass
from typing import Any

from ralph.intent import analyze_intent, source_names_for_intent
from ralph.logging import audit, text_fingerprint
from ralph.models import Source


@dataclass(frozen=True)
class CliSourceSpec:
    name: str
    command: tuple[str, ...]
    enabled: bool = True


class EnterpriseCliRetriever:
    def __init__(
        self,
        specs: tuple[CliSourceSpec, ...],
        limit: int = 3,
        timeout_seconds: float = 10.0,
        allowed_identities: set[str] | None = None,
    ) -> None:
        self.specs = tuple(spec for spec in specs if spec.enabled)
        self.limit = limit
        self.timeout_seconds = timeout_seconds
        self.allowed_identities = allowed_identities or set()
        self.logger = logging.getLogger(__name__)

    @classmethod
    def from_settings(cls, settings) -> "EnterpriseCliRetriever":
        enabled_sources = _csv(settings.cli_retrieval_sources)
        specs: list[CliSourceSpec] = []

        if "glean" in enabled_sources and shutil.which("glean-cli"):
            specs.append(CliSourceSpec("glean", ("glean-cli", "search", "--query", "{query}", "--limit", "{limit}", "--output", "json")))
        if "sharepoint" in enabled_sources and shutil.which("sharepoint-cli"):
            specs.append(CliSourceSpec("sharepoint", ("sharepoint-cli", "search", "--query", "{query}", "--limit", "{limit}", "--output", "json")))
        if "confluence" in enabled_sources and shutil.which("confluence-cli"):
            specs.append(CliSourceSpec("confluence", ("confluence-cli", "page", "find", "{query}", "--limit", "{limit}", "--json")))
        if "rovo" in enabled_sources and shutil.which("rovo-cli"):
            specs.append(CliSourceSpec("rovo", ("rovo-cli", "--json", "search", "{query}")))

        return cls(
            tuple(specs),
            limit=settings.cli_retrieval_result_limit,
            timeout_seconds=settings.cli_retrieval_timeout_seconds,
            allowed_identities=_csv(settings.cli_retrieval_allowed_identities),
        )

    async def search(self, query: str, glean_identity: str) -> tuple[Source, ...]:
        if not self.allowed_identities:
            audit(self.logger, "cli_retrieval_skipped", reason="allowed_identity_not_configured")
            return ()
        if glean_identity.lower() not in self.allowed_identities:
            audit(self.logger, "cli_retrieval_skipped", reason="identity_not_allowed")
            return ()
        if not self.specs:
            audit(self.logger, "cli_retrieval_skipped", reason="no_cli_sources_enabled")
            return ()
        intent = analyze_intent(query)
        specs = tuple(spec for spec in _read_only_specs(self.specs) if spec.name in source_names_for_intent(intent.label))
        if not specs:
            audit(self.logger, "cli_retrieval_skipped", reason="no_read_only_sources_enabled")
            return ()

        audit(
            self.logger,
            "cli_retrieval_started",
            query_hash=text_fingerprint(query),
            intent_label=intent.label,
            routed_sources=[spec.name for spec in specs],
            source_count=len(specs),
        )
        tasks = [self._run_spec(spec, intent.search_query) for spec in specs]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        sources: list[Source] = []
        for result in results:
            if isinstance(result, Exception):
                continue
            sources.extend(result)

        deduped = _dedupe_sources(sources)
        audit(
            self.logger,
            "cli_retrieval_finished",
            query_hash=text_fingerprint(query),
            intent_label=intent.label,
            source_count=len(deduped),
        )
        return tuple(deduped[: self.limit * max(1, len(specs))])

    async def _run_spec(self, spec: CliSourceSpec, query: str) -> list[Source]:
        command = tuple(
            part.replace("{query}", query).replace("{limit}", str(self.limit))
            for part in spec.command
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=self.timeout_seconds)
        except Exception as exc:
            audit(self.logger, "cli_retrieval_source_failed", source=spec.name, error_type=type(exc).__name__)
            return []

        if proc.returncode != 0:
            audit(self.logger, "cli_retrieval_source_failed", source=spec.name, exit_code=proc.returncode)
            return []

        data = _loads_json(stdout.decode("utf-8", errors="replace"))
        if data is None:
            audit(self.logger, "cli_retrieval_source_failed", source=spec.name, reason="json_parse_failed")
            return []
        return _normalize_cli_results(spec.name, data, self.limit)


def _loads_json(text: str) -> Any | None:
    stripped = text.strip()
    if not stripped:
        return None
    starts = [index for index in (stripped.find("{"), stripped.find("[")) if index >= 0]
    if starts:
        stripped = stripped[min(starts):]
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _normalize_cli_results(source_name: str, data: Any, limit: int) -> list[Source]:
    candidates = _find_result_lists(data)
    raw_results = max(candidates, key=_score_result_list) if candidates else []
    sources: list[Source] = []
    for index, item in enumerate(raw_results[:limit], start=1):
        if not isinstance(item, dict):
            continue
        source = _source_from_item(source_name, item, index)
        if source.url:
            sources.append(source)
    return sources


def _find_result_lists(value: Any) -> list[list[Any]]:
    lists: list[list[Any]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"results", "data"} and isinstance(child, list):
                lists.append(child)
            lists.extend(_find_result_lists(child))
    elif isinstance(value, list):
        if value and all(isinstance(item, dict) for item in value):
            lists.append(value)
        for child in value:
            lists.extend(_find_result_lists(child))
    return lists


def _score_result_list(items: list[Any]) -> tuple[int, int]:
    score = 0
    for item in items[:5]:
        if not isinstance(item, dict):
            continue
        doc = item.get("document") if isinstance(item.get("document"), dict) else item
        if isinstance(item.get("document"), dict):
            score += 4
        if doc.get("title") or item.get("title"):
            score += 3
        if doc.get("url") or item.get("url"):
            score += 2
        if item.get("snippets") or item.get("text") or doc.get("text"):
            score += 1
    return score, len(items)


def _source_from_item(source_name: str, item: dict[str, Any], index: int) -> Source:
    doc = item.get("document") if isinstance(item.get("document"), dict) else item
    metadata = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
    snippets = item.get("snippets") if isinstance(item.get("snippets"), list) else []
    snippet = _first_text(
        item.get("text"),
        item.get("snippet"),
        item.get("summary"),
        doc.get("text"),
        doc.get("snippet"),
        doc.get("summary"),
        snippets,
    )
    owner = _first_text(
        metadata.get("owner", {}).get("name") if isinstance(metadata.get("owner"), dict) else metadata.get("owner"),
        metadata.get("author", {}).get("name") if isinstance(metadata.get("author"), dict) else metadata.get("author"),
        metadata.get("assignedTo", {}).get("name") if isinstance(metadata.get("assignedTo"), dict) else metadata.get("assignedTo"),
        doc.get("owner_team"),
        item.get("owner_team"),
    )
    freshness = _first_text(
        metadata.get("updateTime"),
        metadata.get("updatedAt"),
        doc.get("updatedAt"),
        item.get("updatedAt"),
        item.get("updated_at"),
    )
    authority = _first_text(
        source_name,
        metadata.get("datasource"),
        doc.get("datasource"),
        item.get("type"),
    )
    return Source(
        id=f"{source_name}_{index}",
        title=_first_text(doc.get("title"), item.get("title"), f"{source_name} source {index}"),
        url=_first_text(doc.get("url"), item.get("url")),
        snippet=snippet[:1200],
        owner_team=owner or None,
        freshness=freshness or None,
        authority=authority or None,
        accessible=True,
    )


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list):
            pieces: list[str] = []
            for entry in value:
                if isinstance(entry, str):
                    pieces.append(entry)
                elif isinstance(entry, dict):
                    pieces.append(str(entry.get("text") or entry.get("snippet") or entry.get("title") or ""))
            joined = " ".join(piece.strip() for piece in pieces if piece.strip())
            if joined:
                return joined
    return ""


def _dedupe_sources(sources: list[Source]) -> list[Source]:
    seen: set[str] = set()
    deduped: list[Source] = []
    for source in sources:
        key = source.url or source.id
        if key in seen:
            continue
        seen.add(key)
        deduped.append(source)
    return deduped


def _csv(value: str) -> set[str]:
    return {item.strip().lower() for item in value.split(",") if item.strip()}


def _read_only_specs(specs: tuple[CliSourceSpec, ...]) -> tuple[CliSourceSpec, ...]:
    return tuple(spec for spec in specs if _is_read_only_spec(spec))


def _is_read_only_spec(spec: CliSourceSpec) -> bool:
    command = spec.command
    if command[:2] == ("glean-cli", "search"):
        return True
    if command[:2] == ("sharepoint-cli", "search"):
        return True
    if command[:3] == ("confluence-cli", "page", "find"):
        return True
    if command[:3] == ("rovo-cli", "--json", "search"):
        return True
    return False
