from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ClaimType(StrEnum):
    RECOMMENDED_STEP = "recommended_step"
    HYPOTHESIS = "hypothesis"
    ESCALATION = "escalation"
    QUESTION = "question"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    NEEDS_MORE_EVIDENCE = "needs_more_evidence"


@dataclass(frozen=True)
class SlackRequestContext:
    user_id: str
    channel_id: str
    text: str
    response_mode: str
    thread_ts: str | None = None


@dataclass(frozen=True)
class Source:
    id: str
    title: str
    url: str
    snippet: str
    owner_team: str | None = None
    freshness: str | None = None
    authority: str | None = None
    accessible: bool = True


@dataclass(frozen=True)
class Claim:
    claim: str
    type: ClaimType
    source_ids: tuple[str, ...] = ()
    confidence: Confidence = Confidence.NEEDS_MORE_EVIDENCE
    allowed: bool = False
    validation_evidence: str | None = None


@dataclass(frozen=True)
class StructuredAnswer:
    claims: tuple[Claim, ...] = ()
    confidence: Confidence = Confidence.NEEDS_MORE_EVIDENCE
    escalation_owner: str | None = None
    source_gaps: tuple[str, ...] = ()


@dataclass(frozen=True)
class BotResponse:
    answer: StructuredAnswer
    sources: tuple[Source, ...] = ()
    fallback_reason: str | None = None
    intent_label: str | None = None
    context_text: str = ""


@dataclass(frozen=True)
class GateResult:
    ok: bool
    gate: str
    reasons: tuple[str, ...] = field(default_factory=tuple)
