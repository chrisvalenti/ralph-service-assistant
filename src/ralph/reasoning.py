from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class InteractionDecision:
    mode: str
    response_goal: str
    should_retrieve: bool


def choose_interaction_mode(intent_label: str, *, is_resolution: bool = False, needs_clarification: bool = False) -> InteractionDecision:
    if is_resolution:
        return InteractionDecision(
            mode="resolution",
            response_goal="acknowledge resolution and clear thread context",
            should_retrieve=False,
        )
    if intent_label == "simple_question":
        return InteractionDecision(
            mode="quick_answer",
            response_goal="answer the work question briefly with internal sources first",
            should_retrieve=not needs_clarification,
        )
    if needs_clarification:
        return InteractionDecision(
            mode="guided_triage",
            response_goal="ask the single next best question",
            should_retrieve=False,
        )
    return InteractionDecision(
        mode="guided_triage",
        response_goal="move the issue toward a source-backed fix or clean handoff",
        should_retrieve=True,
    )
