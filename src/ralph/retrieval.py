from __future__ import annotations

import logging
from typing import Any

import httpx

from ralph.logging import audit, text_fingerprint
from ralph.models import Source


class RetrievalError(RuntimeError):
    pass


class GleanRetriever:
    def __init__(
        self,
        base_url: str,
        api_token: str,
        search_path: str = "/api/v1/search",
        limit: int = 6,
        timeout_seconds: float = 8.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.search_path = search_path
        self.limit = limit
        self.timeout_seconds = timeout_seconds
        self.client = client
        self.logger = logging.getLogger(__name__)

    async def search(self, query: str, glean_identity: str) -> tuple[Source, ...]:
        if not self.base_url or not self.api_token:
            raise RetrievalError("Glean is not configured.")

        payload = {
            "query": query,
            "page_size": self.limit,
            "request_options": {"user": glean_identity},
        }
        headers = {"Authorization": f"Bearer {self.api_token}"}
        url = f"{self.base_url}{self.search_path}"

        audit(
            self.logger,
            "retrieval_started",
            query_hash=text_fingerprint(query),
            result_limit=self.limit,
        )

        close_client = False
        client = self.client
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout_seconds)
            close_client = True

        try:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            sources = normalize_glean_results(data, limit=self.limit)
            audit(
                self.logger,
                "retrieval_finished",
                query_hash=text_fingerprint(query),
                source_count=len(sources),
            )
            return sources
        except httpx.HTTPError as exc:
            audit(self.logger, "retrieval_failed", error_type=type(exc).__name__)
            raise RetrievalError("Glean retrieval failed.") from exc
        finally:
            if close_client:
                await client.aclose()


def normalize_glean_results(data: dict[str, Any], limit: int = 6) -> tuple[Source, ...]:
    raw_results = data.get("results") or data.get("documents") or data.get("items") or []
    sources: list[Source] = []

    for index, item in enumerate(raw_results[:limit], start=1):
        doc = item.get("document") if isinstance(item.get("document"), dict) else item
        source_id = str(doc.get("id") or item.get("id") or f"src_{index}")
        title = str(doc.get("title") or item.get("title") or "Untitled source")
        url = str(doc.get("url") or item.get("url") or "")
        snippet = _first_text(
            item.get("snippet"),
            item.get("snippets"),
            doc.get("snippet"),
            doc.get("summary"),
            doc.get("text"),
        )
        owner_team = _first_text(doc.get("ownerTeam"), doc.get("owner_team"), item.get("owner_team"))
        freshness = _first_text(doc.get("updatedAt"), doc.get("freshness"), item.get("freshness"))
        authority = _first_text(doc.get("authority"), doc.get("sourceType"), item.get("authority"))
        accessible = bool(item.get("accessible", doc.get("accessible", True)))

        sources.append(
            Source(
                id=source_id,
                title=title,
                url=url,
                snippet=snippet,
                owner_team=owner_team or None,
                freshness=freshness or None,
                authority=authority or None,
                accessible=accessible,
            )
        )

    return tuple(sources)


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list) and value:
            pieces = []
            for entry in value:
                if isinstance(entry, str):
                    pieces.append(entry)
                elif isinstance(entry, dict):
                    pieces.append(str(entry.get("text") or entry.get("snippet") or ""))
            joined = " ".join(piece.strip() for piece in pieces if piece.strip())
            if joined:
                return joined
    return ""

