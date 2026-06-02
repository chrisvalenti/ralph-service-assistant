import asyncio
import time

import pytest

from ralph.composite_retrieval import CompositeRetriever
from ralph.models import Source


class SlowRetriever:
    def __init__(self, name: str, delay_seconds: float):
        self.name = name
        self.delay_seconds = delay_seconds

    async def search(self, query: str, glean_identity: str):
        await asyncio.sleep(self.delay_seconds)
        return (
            Source(
                id=self.name,
                title=f"{self.name} source",
                url=f"https://docs.example/{self.name}",
                snippet="Documented test guidance.",
            ),
        )


class FailingRetriever:
    async def search(self, query: str, glean_identity: str):
        raise RuntimeError("source unavailable")


@pytest.mark.asyncio
async def test_composite_retrieval_runs_sources_in_parallel():
    retriever = CompositeRetriever(
        (
            SlowRetriever("one", 0.08),
            SlowRetriever("two", 0.08),
        )
    )

    started = time.perf_counter()
    sources = await retriever.search("login error", "person@example.com")
    elapsed = time.perf_counter() - started

    assert {source.id for source in sources} == {"one", "two"}
    assert elapsed < 0.14


@pytest.mark.asyncio
async def test_composite_retrieval_keeps_fast_sources_when_one_fails():
    retriever = CompositeRetriever(
        (
            FailingRetriever(),
            SlowRetriever("healthy", 0.01),
        )
    )

    sources = await retriever.search("login error", "person@example.com")

    assert tuple(source.id for source in sources) == ("healthy",)
