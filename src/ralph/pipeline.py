from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from typing import Protocol
from urllib.parse import urlparse

from ralph.codex_health import build_codex_health_response
from ralph.context_budget import SourceBudget, budget_sources_for_answer, direct_render_sources, source_context_stats
from ralph.conversation import ConversationMemory
from ralph.device_subject import DeviceSubjectScope, classify_device_subject
from ralph.hostnames import device_selector_tokens, extract_host_identifier, normalize_slack_links
from ralph.identity import IdentityMapper, IdentityMappingError
from ralph.intent import analyze_intent
from ralph.learning import LearningSignalRecorder
from ralph.logging import audit, text_fingerprint
from ralph.models import BotResponse, Claim, ClaimType, Confidence, SlackRequestContext, Source, StructuredAnswer
from ralph.reasoning import choose_interaction_mode
from ralph.relevance import filter_relevant_sources
from ralph.security import redact_secrets
from ralph.triage import is_resolution_update, resolution_acknowledgement
from ralph.validators import (
    clarification_needed_reason,
    filter_supported_claims,
    has_conflicting_sources,
    run_validation_gates,
    safe_fallback,
)


class Retriever(Protocol):
    async def search(self, query: str, glean_identity: str) -> tuple[Source, ...]:
        ...


class AnswerGenerator(Protocol):
    async def generate(self, ticket_text: str, sources: tuple[Source, ...]):
        ...


class RalphPipeline:
    def __init__(
        self,
        identity_mapper: IdentityMapper,
        retriever: Retriever,
        answer_generator: AnswerGenerator,
        block_on_input_secrets: bool = True,
        conversation_memory: ConversationMemory | None = None,
        learning_recorder: LearningSignalRecorder | None = None,
        answer_source_budget: SourceBudget | None = None,
    ) -> None:
        self.identity_mapper = identity_mapper
        self.retriever = retriever
        self.answer_generator = answer_generator
        self.block_on_input_secrets = block_on_input_secrets
        self.conversation_memory = conversation_memory
        self.learning_recorder = learning_recorder
        self.answer_source_budget = answer_source_budget
        self.logger = logging.getLogger(__name__)

    async def run(self, context: SlackRequestContext, slack_client=None) -> BotResponse:
        normalized_text = _normalize_ticket_text(context.text)
        redaction = redact_secrets(normalized_text)
        query_hash = text_fingerprint(redaction.text)
        audit(
            self.logger,
            "request_received",
            query_hash=query_hash,
            slack_user=context.user_id,
            channel=context.channel_id,
            response_mode=context.response_mode,
            redaction_findings=list(redaction.findings),
        )

        ticket_text = redaction.text
        ticket_text = await _expand_slack_user_mentions(ticket_text, slack_client)
        if redaction.findings and self.block_on_input_secrets:
            audit(self.logger, "validation_failed", query_hash=query_hash, reason="input_secret_detected")
            return self._finalize_response(
                safe_fallback(
                    (),
                    "secret-like input detected",
                    source_gaps=("Remove secret-like values, rotate exposed credentials if needed, then resubmit the ticket context.",),
                    ticket_text=ticket_text,
                ),
                ticket_text,
            )

        if is_resolution_update(ticket_text):
            decision = choose_interaction_mode("resolution_update", is_resolution=True)
            audit(self.logger, "interaction_decision", query_hash=query_hash, mode=decision.mode, response_goal=decision.response_goal)
            if self.conversation_memory is not None:
                self.conversation_memory.clear(_conversation_key(context))
            response = BotResponse(
                answer=StructuredAnswer(
                    claims=(
                        Claim(
                            claim=resolution_acknowledgement(),
                            type=ClaimType.HYPOTHESIS,
                            confidence=Confidence.MEDIUM,
                            allowed=True,
                        ),
                    ),
                    confidence=Confidence.MEDIUM,
                ),
                intent_label="resolution_update",
            )
            self._record_learning(query_hash, "resolution_update", response)
            return self._finalize_response(response, ticket_text)

        direct_response = _direct_smalltalk_response(ticket_text)
        if direct_response is not None:
            self._record_learning(query_hash, direct_response.intent_label or "simple_question", direct_response)
            return self._finalize_response(direct_response, ticket_text)

        device_selection = self._resolve_device_selection(context, ticket_text)
        if isinstance(device_selection, Source):
            response = BotResponse(
                answer=StructuredAnswer(confidence=Confidence.MEDIUM),
                sources=(device_selection,),
                intent_label="device_lookup",
            )
            self._record_learning(query_hash, "device_lookup", response)
            return self._finalize_response(response, ticket_text)
        if isinstance(device_selection, str) and device_selection:
            ticket_text = device_selection

        raw_intent = analyze_intent(ticket_text)
        if self.conversation_memory is not None and ticket_text:
            ticket_text = self._contextualize_ticket_text(context, ticket_text, raw_intent.label)
        intent = analyze_intent(ticket_text)

        clarification_reason = clarification_needed_reason(ticket_text, intent.label)
        decision = choose_interaction_mode(intent.label, needs_clarification=bool(clarification_reason))
        audit(self.logger, "interaction_decision", query_hash=query_hash, mode=decision.mode, response_goal=decision.response_goal)
        if clarification_reason:
            response = safe_fallback(
                (),
                clarification_reason,
                intent_label=intent.label,
                source_gaps=(),
                ticket_text=ticket_text,
            )
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        try:
            glean_identity = await self.identity_mapper.resolve(context.user_id, slack_client=slack_client)
        except IdentityMappingError:
            if intent.label == "device_lookup" and _has_explicit_user_lookup(ticket_text):
                audit(
                    self.logger,
                    "identity_mapping_missing_bypassed",
                    query_hash=query_hash,
                    reason="explicit_device_user_lookup",
                )
                glean_identity = ""
            else:
                audit(self.logger, "validation_failed", query_hash=query_hash, reason="identity_mapping_missing")
                response = safe_fallback(
                    (),
                    "identity mapping missing",
                    intent_label=intent.label,
                    source_gaps=("Admin setup needed: map this Slack user to a Glean identity before source retrieval can run.",),
                    ticket_text=ticket_text,
                )
                self._record_learning(query_hash, intent.label, response)
                return self._finalize_response(response, ticket_text)

        if intent.label == "codex_health":
            audit(
                self.logger,
                "answer_generation_skipped",
                query_hash=query_hash,
                intent_label=intent.label,
                reason="read_only_local_codex_health",
            )
            response = build_codex_health_response(glean_identity, request_text=ticket_text)
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        try:
            sources = await self.retriever.search(ticket_text, glean_identity)
        except Exception:
            audit(self.logger, "retrieval_failed", query_hash=query_hash)
            response = safe_fallback(
                (),
                "retrieval failed",
                intent_label=intent.label,
                source_gaps=("Enterprise retrieval did not return successfully. Check CLI auth/connectivity or configure Glean API retrieval.",),
                ticket_text=ticket_text,
            )
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        accessible_sources = filter_relevant_sources(ticket_text, tuple(source for source in sources if source.accessible))
        if not accessible_sources:
            response = safe_fallback(
                (),
                "no relevant source match",
                intent_label=intent.label,
                source_gaps=("Retrieved sources did not match this issue closely enough to support remediation.",),
                ticket_text=ticket_text,
            )
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        device_selection_source = _device_selection_source(intent.label, ticket_text, accessible_sources)
        if device_selection_source is not None:
            audit(
                self.logger,
                "answer_generation_skipped",
                query_hash=query_hash,
                intent_label=intent.label,
                reason="device_subject_selection",
                source_count=1,
            )
            response = BotResponse(
                answer=StructuredAnswer(confidence=Confidence.MEDIUM),
                sources=(device_selection_source,),
                intent_label="device_lookup",
            )
            self._remember_device_choices(context, (device_selection_source,))
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        direct_sources = direct_render_sources(intent.label, accessible_sources)
        if direct_sources:
            audit(
                self.logger,
                "answer_generation_skipped",
                query_hash=query_hash,
                intent_label=intent.label,
                reason="deterministic_renderer",
                source_count=len(direct_sources),
            )
            response = BotResponse(
                answer=StructuredAnswer(confidence=Confidence.MEDIUM),
                sources=direct_sources,
                intent_label=intent.label,
            )
            self._remember_device_choices(context, direct_sources)
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        if has_conflicting_sources(accessible_sources):
            response = safe_fallback(
                accessible_sources,
                "conflicting or superseded sources detected",
                intent_label=intent.label,
                source_gaps=("Retrieved sources appear to conflict or include deprecated guidance.",),
                ticket_text=ticket_text,
            )
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        answer_sources = budget_sources_for_answer(intent.label, accessible_sources, self.answer_source_budget)
        if not answer_sources:
            response = safe_fallback(
                (),
                "no relevant source match",
                intent_label=intent.label,
                source_gaps=("Relevant sources did not fit the answer context budget.",),
                ticket_text=ticket_text,
            )
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        before_stats = source_context_stats(accessible_sources)
        after_stats = source_context_stats(answer_sources)
        audit(
            self.logger,
            "answer_context_budgeted",
            query_hash=query_hash,
            intent_label=intent.label,
            source_count_before=before_stats["source_count"],
            source_count_after=after_stats["source_count"],
            snippet_chars_before=before_stats["snippet_chars"],
            snippet_chars_after=after_stats["snippet_chars"],
            estimated_tokens_before=before_stats["estimated_context_tokens"],
            estimated_tokens_after=after_stats["estimated_context_tokens"],
        )

        try:
            draft_answer = await self.answer_generator.generate(ticket_text, answer_sources)
        except Exception:
            audit(self.logger, "answer_generation_failed", query_hash=query_hash)
            response = safe_fallback(
                answer_sources,
                "answer generation failed",
                intent_label=intent.label,
                source_gaps=("The internal LLM gateway is not configured or did not return successfully.",),
                ticket_text=ticket_text,
            )
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        filtered_answer = filter_supported_claims(draft_answer, answer_sources)
        gate_results = await run_validation_gates(filtered_answer, answer_sources, ticket_text)
        failed = [gate for gate in gate_results if not gate.ok]
        if failed:
            audit(
                self.logger,
                "validation_failed",
                query_hash=query_hash,
                gates=[gate.gate for gate in failed],
                reasons=[reason for gate in failed for reason in gate.reasons],
            )
            response = safe_fallback(
                answer_sources,
                "validation gate failed",
                owner_team=filtered_answer.escalation_owner,
                intent_label=intent.label,
                source_gaps=tuple(reason for gate in failed for reason in gate.reasons),
                ticket_text=ticket_text,
            )
            self._record_learning(query_hash, intent.label, response)
            return self._finalize_response(response, ticket_text)

        audit(self.logger, "validation_passed", query_hash=query_hash, source_count=len(answer_sources))
        response = BotResponse(answer=filtered_answer, sources=answer_sources, intent_label=intent.label)
        self._record_learning(query_hash, intent.label, response)
        return self._finalize_response(response, ticket_text)

    def _record_learning(self, query_hash: str, intent_label: str, response: BotResponse) -> None:
        if self.learning_recorder is None:
            return
        self.learning_recorder.record(
            self.logger,
            query_hash=query_hash,
            intent_label=intent_label,
            outcome=response.fallback_reason or "answered",
            cited_source_count=len({source_id for claim in response.answer.claims for source_id in claim.source_ids}),
            source_gaps=response.answer.source_gaps,
        )

    def _finalize_response(self, response: BotResponse, ticket_text: str) -> BotResponse:
        return replace(response, context_text=ticket_text)

    def _resolve_device_selection(self, context: SlackRequestContext, current_text: str) -> str | Source | None:
        fleet_host_id = _fleet_host_id_from_text(current_text)
        if fleet_host_id:
            return f"System Health - Fleet host id {fleet_host_id}"
        if self.conversation_memory is None:
            return None
        choices = self.conversation_memory.get_device_choices(_conversation_key(context))
        if not choices or not _looks_like_device_choice_reply(current_text):
            return None
        devices = _ordered_device_choices(choices.get("devices"))
        if not devices:
            return None
        matches = _matching_device_choices(current_text, devices)
        if len(matches) == 1:
            return _device_health_query(matches[0])
        if len(matches) > 1:
            return _device_choices_source(
                lookup=str(choices.get("lookup") or "those devices"),
                devices=matches,
                url=str(choices.get("url") or ""),
            )
        if _is_platform_or_status_selector(current_text):
            return _device_choices_source(
                lookup=str(choices.get("lookup") or "those devices"),
                devices=devices,
                url=str(choices.get("url") or ""),
            )
        return None

    def _remember_device_choices(self, context: SlackRequestContext, sources: tuple[Source, ...]) -> None:
        if self.conversation_memory is None:
            return
        for source in sources:
            if source.authority != "FleetDMUserDevices":
                continue
            payload = _fleet_user_devices_payload(source)
            devices = payload.get("devices")
            if isinstance(devices, list):
                self.conversation_memory.remember_device_choices(
                    _conversation_key(context),
                    str(payload.get("lookup") or source.title.removeprefix("Fleet devices for ").strip()),
                    [device for device in devices if isinstance(device, dict)],
                    source.url,
                )
            return

    def _contextualize_ticket_text(self, context: SlackRequestContext, current_text: str, raw_intent_label: str) -> str:
        if self.conversation_memory is None:
            return current_text
        combined_text = self.conversation_memory.add_and_get_context(_conversation_key(context), current_text)
        combined_intent = analyze_intent(combined_text)
        if _is_user_lookup_followup(current_text, combined_text, combined_intent.label):
            return f"devices for {current_text.strip()}"
        if _should_use_conversation_context(current_text, combined_text, raw_intent_label, combined_intent.label):
            return combined_text
        audit(
            self.logger,
            "conversation_context_ignored",
            query_hash=text_fingerprint(current_text),
            raw_intent=raw_intent_label,
            combined_intent=combined_intent.label,
        )
        return current_text


def _normalize_ticket_text(text: str) -> str:
    text = normalize_slack_links(text)
    lines = [line.strip() for line in text.replace("\r", "\n").split("\n")]
    deduped: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if not line:
            continue
        if line in seen:
            continue
        seen.add(line)
        deduped.append(line)
    return "\n".join(deduped).strip()


def _conversation_key(context: SlackRequestContext) -> str:
    thread = context.thread_ts or "root"
    return f"{context.channel_id}:{context.user_id}:{thread}"


def _direct_smalltalk_response(text: str) -> BotResponse | None:
    compact = re.sub(r"\s+", " ", text).strip().lower().strip("!?., ")
    if not compact:
        return None
    if compact in {"hi", "hello", "hey", "hello ralph", "hi ralph", "hey ralph", "hello?", "hi?", "hey?", "hello??"}:
        return BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="Hey, I’m here. Send the issue, hostname, or say “check my device” and I’ll start with the right next step.",
                        type=ClaimType.HYPOTHESIS,
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            ),
            intent_label="simple_question",
        )
    if _is_bot_identity_question(compact):
        return BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="I’m Ralph, NVIDIA’s internal support copilot for help desk workflows. I help narrow the issue, pull permitted context, and give the next practical step.",
                        type=ClaimType.HYPOTHESIS,
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            ),
            intent_label="simple_question",
        )
    return None


def _is_bot_identity_question(compact: str) -> bool:
    return any(
        phrase in compact
        for phrase in (
            "who is your maker",
            "who made you",
            "who built you",
            "who created you",
            "what are you",
            "who are you",
        )
    )


def _should_use_conversation_context(current_text: str, combined_text: str, raw_intent_label: str, combined_intent_label: str) -> bool:
    if (
        raw_intent_label == "device_health"
        and _has_host_identifier(current_text)
        and combined_intent_label in {
            "endpoint_peripheral",
            "endpoint_performance",
            "app_notification",
            "network_access",
            "access_issue",
            "endpoint_power_boot",
        }
        and _looks_like_device_thread(combined_text)
    ):
        return True
    if combined_intent_label != raw_intent_label and raw_intent_label != "general_service_desk":
        return False
    if raw_intent_label in {"endpoint_power_boot", "access_issue"} and not _has_host_identifier(current_text) and _has_host_identifier(combined_text):
        return False
    lowered = current_text.lower().strip()
    followup_markers = (
        "it ",
        "that ",
        "this ",
        "same ",
        "also ",
        "error says",
        "after ",
        "before ",
        "still ",
        "now ",
        "yes",
        "no",
    )
    if len(lowered) < 80:
        return True
    return lowered.startswith(followup_markers)


def _is_user_lookup_followup(current_text: str, combined_text: str, combined_intent_label: str) -> bool:
    if combined_intent_label not in {
        "device_lookup",
        "endpoint_peripheral",
        "endpoint_performance",
        "app_notification",
        "network_access",
        "access_issue",
        "device_health",
    }:
        return False
    compact = current_text.strip().lower()
    if not compact or len(compact) > 80:
        return False
    if _has_host_identifier(compact):
        return False
    if re.search(r"\b(?:built-in|builtin|external|monitor|screen|dock|docking|both|mac|windows|apple|darwin|online|offline)\b", compact):
        return False
    if "@" in compact:
        return bool(re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", compact))
    if len(compact.split()) != 1:
        return False
    if not re.fullmatch(r"[a-z][a-z0-9._-]{2,}", compact):
        return False
    if compact in {"yes", "no", "same", "this", "that", "user", "external", "internal"}:
        return False
    return _looks_like_device_thread(combined_text)


async def _expand_slack_user_mentions(text: str, slack_client) -> str:
    if slack_client is None or "<@" not in text:
        return text
    mentions = tuple(dict.fromkeys(re.findall(r"<@([A-Z0-9]+)>", text)))
    expanded = text
    for user_id in mentions[:3]:
        replacement = await _slack_user_lookup_value(slack_client, user_id)
        if replacement:
            expanded = expanded.replace(f"<@{user_id}>", replacement)
    return expanded


async def _slack_user_lookup_value(slack_client, user_id: str) -> str:
    try:
        user_info = await slack_client.users_info(user=user_id)
    except Exception:
        return ""
    if not hasattr(user_info, "get"):
        return ""
    user = user_info.get("user", {})
    if not isinstance(user, dict):
        return ""
    profile = user.get("profile", {})
    if not isinstance(profile, dict):
        profile = {}
    email = str(profile.get("email") or "").strip()
    if email.lower().endswith("@nvidia.com"):
        return email.lower()
    name = str(profile.get("real_name") or user.get("real_name") or user.get("name") or "").strip()
    return name


def _has_explicit_user_lookup(text: str) -> bool:
    compact = re.sub(r"\s+", " ", text).strip()
    if re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", compact):
        return True
    if re.search(r"\b(?:the\s+)?(?:user|username|employee)(?!')\s+(?:is\s+)?[A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?\b", compact, flags=re.IGNORECASE):
        return True
    if re.search(r"(?:systems|devices|laptops|computers|machines)\s+(?:for|under|assigned to|belonging to)\s+[A-Za-z][A-Za-z0-9._-]+", compact, flags=re.IGNORECASE):
        return True
    return False


def _looks_like_device_thread(text: str) -> bool:
    lowered = text.lower()
    return any(
        term in lowered
        for term in (
            "screen",
            "display",
            "monitor",
            "dock",
            "laptop",
            "device",
            "system",
            "machine",
            "mac",
            "windows",
            "hostname",
            "fleet",
        )
    )


def _has_host_identifier(text: str) -> bool:
    return bool(extract_host_identifier(text))


def _device_selection_source(intent_label: str | None, ticket_text: str, sources: tuple[Source, ...]) -> Source | None:
    if intent_label not in {
        "endpoint_peripheral",
        "endpoint_performance",
        "app_notification",
        "network_access",
        "access_issue",
        "device_health",
    }:
        return None
    if any((source.authority or "").lower() == "fleetdm" for source in sources):
        return None
    subject = classify_device_subject(ticket_text)
    if subject.scope not in {
        DeviceSubjectScope.REQUESTER_CURRENT,
        DeviceSubjectScope.REQUESTER_OMNISTATION,
        DeviceSubjectScope.REQUESTER_OWNED,
        DeviceSubjectScope.OTHER_USER,
    }:
        return None
    for source in sources:
        if (source.authority or "").lower() == "fleetdmuserdevices":
            return source
    return None


def _fleet_host_id_from_text(text: str) -> str:
    for match in re.finditer(r"https?://\S+", text):
        parsed = urlparse(match.group(0).strip(" <>).,;"))
        host_match = re.search(r"/hosts/([0-9]+)(?:$|/)", parsed.path)
        if host_match:
            return host_match.group(1)
    match = re.search(r"\bfleet\s+host\s+(?:id\s+)?([0-9]{2,})\b", text, flags=re.IGNORECASE)
    return match.group(1) if match else ""


def _looks_like_device_choice_reply(text: str) -> bool:
    text = normalize_slack_links(text)
    compact = re.sub(r"\s+", " ", text).strip().lower()
    if not compact or len(compact) > 120:
        return bool(extract_host_identifier(text))
    if _has_issue_terms(compact):
        return False
    if extract_host_identifier(text):
        return True
    if re.fullmatch(r"[0-9]{1,2}", compact):
        return True
    if compact in {"first", "second", "third", "1st", "2nd", "3rd", "online", "offline", "windows", "win", "pc", "apple", "mac", "macos", "darwin"}:
        return True
    return bool(re.fullmatch(r"[a-z0-9._-]{3,}", compact))


def _has_issue_terms(text: str) -> bool:
    issue_terms = (
        "error",
        "fail",
        "failing",
        "failed",
        "broken",
        "not working",
        "won't",
        "wont",
        "cannot",
        "can't",
        "boot",
        "power",
        "screen",
        "monitor",
        "notification",
        "sound",
        "vpn",
        "access",
        "slow",
        "overheat",
        "health",
        "check",
    )
    return any(term in text for term in issue_terms)


def _ordered_device_choices(devices: object) -> list[dict]:
    if not isinstance(devices, list):
        return []
    valid = [device for device in devices if isinstance(device, dict)]
    return sorted(valid, key=lambda device: 0 if str(device.get("status", "")).lower() == "online" else 1)


def _matching_device_choices(text: str, devices: list[dict]) -> list[dict]:
    text = normalize_slack_links(text)
    compact = re.sub(r"\s+", " ", text).strip().lower()
    ordinal = _ordinal_selection(compact)
    if ordinal is not None:
        return [devices[ordinal]] if ordinal < len(devices) else []
    tokens = set(device_selector_tokens(text))
    matches = []
    for device in devices:
        if _device_matches_selector(compact, device, tokens):
            matches.append(device)
    return matches


def _ordinal_selection(compact: str) -> int | None:
    ordinals = {"1": 0, "first": 0, "1st": 0, "2": 1, "second": 1, "2nd": 1, "3": 2, "third": 2, "3rd": 2}
    return ordinals.get(compact)


def _device_matches_selector(compact: str, device: dict, tokens: set[str] | None = None) -> bool:
    tokens = tokens or set()
    fields = {
        "hostname": str(device.get("hostname") or "").lower(),
        "serial": str(device.get("serial") or "").lower(),
        "model": str(device.get("model") or "").lower(),
        "platform": str(device.get("platform") or "").lower(),
        "status": str(device.get("status") or "").lower(),
    }
    if compact in {fields["hostname"], fields["serial"]}:
        return True
    if fields["hostname"] and fields["hostname"] in tokens:
        return True
    if fields["serial"] and fields["serial"] in tokens:
        return True
    if compact in {"online", "offline"}:
        return fields["status"] == compact
    if compact in {"windows", "win", "pc"}:
        return any(term in fields["platform"] for term in ("windows", "win")) or "windows" in fields["model"]
    if compact in {"apple", "mac", "macos", "darwin"}:
        return any(term in fields["platform"] for term in ("apple", "darwin", "mac")) or "mac" in fields["model"]
    return any(compact and compact in value for value in fields.values())


def _is_platform_or_status_selector(text: str) -> bool:
    compact = re.sub(r"\s+", " ", normalize_slack_links(text)).strip().lower()
    return compact in {"online", "offline", "windows", "win", "pc", "apple", "mac", "macos", "darwin"}


def _device_health_query(device: dict) -> str:
    host_id = _fleet_host_id_from_text(str(device.get("url") or ""))
    if host_id:
        return f"System Health - Fleet host id {host_id}"
    hostname = str(device.get("hostname") or device.get("serial") or "").strip()
    return f"System Health - {hostname}" if hostname else "System Health"


def _device_choices_source(lookup: str, devices: list[dict], url: str) -> Source:
    payload = {
        "lookup": lookup,
        "count": len(devices),
        "devices": devices,
    }
    return Source(
        id="fleetdm_user_devices_selection",
        title=f"Fleet devices for {lookup}",
        url=url,
        snippet=json.dumps(payload, separators=(",", ":")),
        authority="FleetDMUserDevices",
    )


def _fleet_user_devices_payload(source: Source) -> dict:
    try:
        data = json.loads(source.snippet)
    except json.JSONDecodeError:
        return {"lookup": source.title.removeprefix("Fleet devices for ").strip(), "devices": []}
    return data if isinstance(data, dict) else {"devices": []}
