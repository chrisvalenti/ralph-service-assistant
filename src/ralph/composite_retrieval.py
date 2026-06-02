from __future__ import annotations

import asyncio
import logging
import time
from typing import Protocol

from ralph.logging import audit, text_fingerprint
from ralph.models import Source


class Retriever(Protocol):
    async def search(self, query: str, glean_identity: str) -> tuple[Source, ...]:
        ...


class CompositeRetriever:
    def __init__(self, retrievers: tuple[Retriever, ...]) -> None:
        self.retrievers = retrievers
        self.logger = logging.getLogger(__name__)

    async def search(self, query: str, glean_identity: str) -> tuple[Source, ...]:
        query_hash = text_fingerprint(query)
        started_at = time.perf_counter()
        if not self.retrievers:
            audit(self.logger, "composite_retrieval_skipped", query_hash=query_hash, reason="no_retrievers")
            return ()

        audit(
            self.logger,
            "composite_retrieval_started",
            query_hash=query_hash,
            retrievers=[type(retriever).__name__ for retriever in self.retrievers],
        )

        results = await asyncio.gather(
            *(self._search_one(retriever, query, glean_identity, query_hash) for retriever in self.retrievers),
            return_exceptions=False,
        )
        sources = [source for group in results for source in group]
        deduped = tuple(_dedupe_sources(sources))
        audit(
            self.logger,
            "composite_retrieval_finished",
            query_hash=query_hash,
            source_count=len(deduped),
            duration_ms=round((time.perf_counter() - started_at) * 1000),
        )
        return deduped

    async def _search_one(self, retriever: Retriever, query: str, glean_identity: str, query_hash: str) -> tuple[Source, ...]:
        started_at = time.perf_counter()
        retriever_name = type(retriever).__name__
        try:
            sources = await retriever.search(query, glean_identity)
            audit(
                self.logger,
                "retriever_finished",
                query_hash=query_hash,
                retriever=retriever_name,
                source_count=len(sources),
                duration_ms=round((time.perf_counter() - started_at) * 1000),
            )
            return sources
        except Exception as exc:
            audit(
                self.logger,
                "retriever_failed",
                query_hash=query_hash,
                retriever=retriever_name,
                error_type=type(exc).__name__,
                duration_ms=round((time.perf_counter() - started_at) * 1000),
            )
            return ()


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
