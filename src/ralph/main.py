from __future__ import annotations

from fastapi import FastAPI, Request
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler

from ralph.cli_retrieval import EnterpriseCliRetriever
from ralph.composite_retrieval import CompositeRetriever
from ralph.config import get_settings
from ralph.context_budget import SourceBudget
from ralph.conversation import ConversationMemory
from ralph.fleetdm import FleetDMRetriever
from ralph.identity import IdentityMapper
from ralph.learning import LearningSignalRecorder
from ralph.llm import ExtractiveAnswerGenerator, FallbackAnswerGenerator, InternalLLMAnswerGenerator
from ralph.logging import configure_logging
from ralph.pipeline import RalphPipeline
from ralph.retrieval import GleanRetriever
from ralph.slack_app import build_slack_app
from ralph.status import render_runtime_status


settings = get_settings()
configure_logging(settings.log_level)

identity_mapper = IdentityMapper(
    slack_to_glean=settings.slack_to_glean_map,
    enable_slack_identity_lookup=settings.enable_slack_identity_lookup,
)
retrievers = []
if settings.enable_fleetdm_retrieval:
    retrievers.append(
        FleetDMRetriever(
            base_url=settings.fleetdm_base_url,
            api_token=settings.fleetdm_api_token,
            timeout_seconds=settings.fleetdm_timeout_seconds,
        )
    )
if settings.enable_cli_retrieval:
    retrievers.append(EnterpriseCliRetriever.from_settings(settings))
if settings.glean_configured:
    retrievers.append(
        GleanRetriever(
            base_url=settings.glean_base_url,
            api_token=settings.glean_api_token,
            search_path=settings.glean_search_path,
            limit=settings.glean_result_limit,
        )
    )
retriever = CompositeRetriever(tuple(retrievers))
primary_answer_generator = InternalLLMAnswerGenerator(
    gateway_url=settings.internal_llm_gateway_url,
    api_token=settings.internal_llm_api_token,
    timeout_seconds=settings.internal_llm_timeout_seconds,
)
answer_generator = FallbackAnswerGenerator(
    primary_answer_generator,
    ExtractiveAnswerGenerator() if settings.enable_extractive_answer_fallback else None,
)
conversation_memory = None
if settings.conversation_context_enabled:
    conversation_memory = ConversationMemory(
        ttl_seconds=settings.conversation_context_ttl_seconds,
        max_messages=settings.conversation_context_max_messages,
    )
learning_recorder = LearningSignalRecorder(
    enabled=settings.learning_signals_enabled,
    max_signals=settings.learning_signals_max,
)
pipeline = RalphPipeline(
    identity_mapper=identity_mapper,
    retriever=retriever,
    answer_generator=answer_generator,
    block_on_input_secrets=settings.block_on_input_secrets,
    conversation_memory=conversation_memory,
    learning_recorder=learning_recorder,
    answer_source_budget=SourceBudget(
        source_limit=settings.answer_context_source_limit,
        snippet_max_chars=settings.answer_context_snippet_max_chars,
        total_snippet_chars=settings.answer_context_total_chars,
    ),
)


def _configured_source_names(settings) -> set[str]:
    names: set[str] = set()
    if settings.fleetdm_configured:
        names.add("fleetdm")
    if settings.glean_configured:
        names.add("glean")
    if settings.cli_retrieval_configured:
        names.update(item.strip().lower() for item in settings.cli_retrieval_sources.split(",") if item.strip())
    return names


slack_app = build_slack_app(
    bot_token=settings.slack_bot_token,
    signing_secret=settings.slack_signing_secret,
    allowed_channels=settings.allowed_channel_set,
    pipeline=pipeline,
    status_text=render_runtime_status(settings),
    configured_source_names=_configured_source_names(settings),
    bot_display_name=settings.bot_display_name,
)
slack_handler = AsyncSlackRequestHandler(slack_app)

api = FastAPI(title=settings.bot_display_name, version="0.1.0")


@api.get("/healthz")
async def healthz():
    return {
        "ok": True,
        "slack_configured": bool(settings.slack_bot_token and settings.slack_signing_secret),
        "glean_configured": settings.glean_configured,
        "cli_retrieval_configured": settings.cli_retrieval_configured,
        "fleetdm_configured": settings.fleetdm_configured,
        "llm_configured": settings.llm_configured,
        "allowed_channel_count": len(settings.allowed_channel_set),
    }


@api.post("/slack/events")
async def slack_events(req: Request):
    return await slack_handler.handle(req)
