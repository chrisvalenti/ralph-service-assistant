from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from slack_bolt.async_app import AsyncApp

from ralph.intent import analyze_intent
from ralph.models import SlackRequestContext
from ralph.outgoing_quality import judge_outgoing_response, render_outgoing_quality_fallback
from ralph.pipeline import RalphPipeline
from ralph.renderer import render_slack_response


RESPONSE_TIMEOUT_SECONDS = 45


@dataclass(frozen=True)
class WorkingMessage:
    channel_id: str
    ts: str


class RecentRequestGate:
    def __init__(self, ttl_seconds: int = 300, max_entries: int = 500) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._seen: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def claim(self, key: str) -> bool:
        if not key:
            return True
        now = time.monotonic()
        async with self._lock:
            self._prune(now)
            previous = self._seen.get(key)
            if previous is not None and now - previous <= self.ttl_seconds:
                return False
            self._seen[key] = now
            self._prune(now)
            return True

    def _prune(self, now: float) -> None:
        expired = [key for key, seen_at in self._seen.items() if now - seen_at > self.ttl_seconds]
        for key in expired:
            self._seen.pop(key, None)
        while len(self._seen) > self.max_entries:
            oldest = min(self._seen, key=self._seen.__getitem__)
            self._seen.pop(oldest, None)


class ActiveThreadRegistry:
    def __init__(self, ttl_seconds: int = 14_400, max_entries: int = 500) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._threads: dict[tuple[str, str], float] = {}
        self._lock = asyncio.Lock()

    async def mark(self, channel_id: str, thread_ts: str | None) -> None:
        if not channel_id or not thread_ts:
            return
        now = time.monotonic()
        async with self._lock:
            self._prune(now)
            self._threads[(channel_id, thread_ts)] = now
            self._prune(now)

    async def is_active(self, channel_id: str, thread_ts: str | None) -> bool:
        if not channel_id or not thread_ts:
            return False
        now = time.monotonic()
        async with self._lock:
            self._prune(now)
            return (channel_id, thread_ts) in self._threads

    def _prune(self, now: float) -> None:
        expired = [key for key, seen_at in self._threads.items() if now - seen_at > self.ttl_seconds]
        for key in expired:
            self._threads.pop(key, None)
        while len(self._threads) > self.max_entries:
            oldest = min(self._threads, key=self._threads.__getitem__)
            self._threads.pop(oldest, None)


def build_slack_app(
    *,
    bot_token: str,
    signing_secret: str,
    allowed_channels: set[str],
    pipeline: RalphPipeline,
    status_text: str | None = None,
    configured_source_names: set[str] | None = None,
    bot_display_name: str = "Ralph",
) -> AsyncApp:
    app = AsyncApp(token=bot_token, signing_secret=signing_secret, process_before_response=False)
    logger = logging.getLogger(__name__)
    request_gate = RecentRequestGate()
    active_threads = ActiveThreadRegistry()

    @app.command("/ralph")
    async def handle_slash_command(ack, body, client):
        command_text = body.get("text", "")
        if _is_status_request(command_text) and status_text:
            await ack({"response_type": "ephemeral", "text": status_text})
            return
        if _is_help_request(command_text):
            await ack({"response_type": "ephemeral", "text": _help_text(bot_display_name)})
            return

        await ack()
        if not await request_gate.claim(_slash_dedupe_key(body)):
            logger.warning("slack_duplicate_request_suppressed", extra={"fields": {"kind": "slash_command"}})
            return
        channel_id = body.get("channel_id", "")
        context = SlackRequestContext(
            user_id=body.get("user_id", ""),
            channel_id=channel_id,
            text=command_text,
            response_mode=_slash_response_mode(channel_id),
        )
        asyncio.create_task(_process_and_post(context, client, pipeline, logger, configured_source_names))

    @app.event("app_mention")
    async def handle_app_mention(event, client, body=None):
        channel_id = event.get("channel", "")
        thread_ts = event.get("thread_ts") or event.get("ts")
        logger.info("slack_app_mention_seen", extra={"fields": {"channel": channel_id, "user": event.get("user", "")}})
        if allowed_channels and channel_id not in allowed_channels:
            asyncio.create_task(_post_channel_notice(client, channel_id, thread_ts, logger, f"{bot_display_name} is not enabled in this channel."))
            return
        if not await request_gate.claim(_event_dedupe_key("app_mention", event, body)):
            logger.warning("slack_duplicate_request_suppressed", extra={"fields": {"kind": "app_mention"}})
            return
        await active_threads.mark(channel_id, thread_ts)

        context = SlackRequestContext(
            user_id=event.get("user", ""),
            channel_id=channel_id,
            text=_strip_bot_mention(event.get("text", "")),
            response_mode="thread",
            thread_ts=thread_ts,
        )
        asyncio.create_task(_process_and_post(context, client, pipeline, logger, configured_source_names))

    @app.event("message")
    async def handle_message(event, client, body=None):
        if event.get("bot_id") or event.get("subtype"):
            return
        channel_id = event.get("channel", "")
        channel_type = event.get("channel_type")
        thread_ts = event.get("thread_ts") or event.get("ts")
        logger.info("slack_message_seen", extra={"fields": {"channel_type": channel_type, "channel": channel_id, "user": event.get("user", "")}})
        channel_followup = await _is_channel_thread_followup(event, allowed_channels, active_threads)
        if channel_type not in {"im", "app_home", "mpim"} and not channel_followup:
            return
        if not await request_gate.claim(_event_dedupe_key("message", event, body)):
            logger.warning("slack_duplicate_request_suppressed", extra={"fields": {"kind": "message"}})
            return

        message_text = _message_text_with_file_context(event)
        if _is_status_request(message_text) and status_text:
            asyncio.create_task(_post_channel_notice(client, channel_id, thread_ts, logger, status_text))
            return
        if _is_help_request(message_text):
            asyncio.create_task(_post_channel_notice(client, channel_id, thread_ts, logger, _help_text(bot_display_name)))
            return

        if channel_followup:
            await active_threads.mark(channel_id, event.get("thread_ts"))

        context = SlackRequestContext(
            user_id=event.get("user", ""),
            channel_id=channel_id,
            text=message_text,
            response_mode="thread" if channel_type == "mpim" or channel_followup else "dm",
            thread_ts=thread_ts,
        )
        asyncio.create_task(_process_and_post(context, client, pipeline, logger, configured_source_names))

    return app


def _slash_dedupe_key(body: dict) -> str:
    return "|".join(
        (
            "slash",
            str(body.get("team_id") or ""),
            str(body.get("command") or ""),
            str(body.get("channel_id") or ""),
            str(body.get("user_id") or ""),
            str(body.get("trigger_id") or ""),
            _compact_for_key(str(body.get("text") or "")),
        )
    )


def _event_dedupe_key(kind: str, event: dict, body: dict | None = None) -> str:
    body = body or {}
    event_id = str(body.get("event_id") or body.get("envelope_id") or "")
    stable_message_id = str(event.get("client_msg_id") or event.get("event_ts") or event.get("ts") or "")
    return "|".join(
        (
            kind,
            event_id,
            stable_message_id,
            str(event.get("channel") or ""),
            str(event.get("user") or ""),
            _compact_for_key(str(event.get("text") or "")),
        )
    )


def _compact_for_key(value: str) -> str:
    return " ".join(value.split())[:500]


def _message_text_with_file_context(event: dict) -> str:
    text = str(event.get("text", "") or "").strip()
    file_summaries = _slack_file_summaries(event.get("files"))
    if not file_summaries:
        return text

    file_context = "Attached files:\n" + "\n".join(f"- {summary}" for summary in file_summaries)
    if not text:
        return file_context
    return f"{text}\n\n{file_context}"


def _slack_file_summaries(files: object) -> tuple[str, ...]:
    if not isinstance(files, list):
        return ()
    summaries: list[str] = []
    for file_info in files[:3]:
        if not isinstance(file_info, dict):
            continue
        label = _clean_file_label(
            str(file_info.get("title") or file_info.get("name") or file_info.get("filetype") or "uploaded file")
        )
        kind = _clean_file_label(str(file_info.get("mimetype") or file_info.get("filetype") or "file"))
        mode = "screenshot" if kind.lower().startswith("image/") else "attachment"
        summaries.append(f"{label} ({kind}; {mode})")
    return tuple(summaries)


def _clean_file_label(value: str) -> str:
    cleaned = " ".join(value.replace("\n", " ").replace("\r", " ").split())
    cleaned = cleaned.replace("<", "").replace(">", "")
    return cleaned[:120] or "uploaded file"


async def _is_channel_thread_followup(event: dict, allowed_channels: set[str], active_threads: ActiveThreadRegistry) -> bool:
    channel_id = str(event.get("channel") or "")
    channel_type = str(event.get("channel_type") or "")
    thread_ts = str(event.get("thread_ts") or "")
    event_ts = str(event.get("ts") or "")
    if not channel_id.startswith("C") and channel_type != "channel":
        return False
    if allowed_channels and channel_id not in allowed_channels:
        return False
    if not thread_ts or thread_ts == event_ts:
        return False
    if await active_threads.is_active(channel_id, thread_ts):
        return True
    return _looks_like_direct_support_followup(_message_text_with_file_context(event))


def _looks_like_direct_support_followup(text: str) -> bool:
    compact = " ".join(text.split())
    if len(compact) < 8:
        return False
    intent = analyze_intent(compact)
    if intent.label in {"general_service_desk", "simple_question"}:
        return False
    return True


async def _post_channel_notice(client, channel_id: str, thread_ts: str | None, logger: logging.Logger, text: str) -> None:
    try:
        await client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text=text)
    except Exception:
        logger.exception("Ralph could not post channel notice")


async def _post_checking_and_process(context: SlackRequestContext, client, pipeline: RalphPipeline, logger: logging.Logger) -> None:
    await _process_and_post(context, client, pipeline, logger)


async def _process_and_post(
    context: SlackRequestContext,
    client,
    pipeline: RalphPipeline,
    logger: logging.Logger,
    configured_source_names: set[str] | None = None,
) -> None:
    working_message: WorkingMessage | None = None
    try:
        working_message = await _post_working_notice(context, client, logger, configured_source_names)
        response = await asyncio.wait_for(
            pipeline.run(context, slack_client=client),
            timeout=RESPONSE_TIMEOUT_SECONDS,
        )
        text = render_slack_response(response)
        effective_ticket_text = response.context_text or context.text
        quality = judge_outgoing_response(
            text,
            response.intent_label,
            effective_ticket_text,
            tuple(source.title for source in response.sources),
        )
        if not quality.ok:
            logger.warning(
                "outgoing_response_quality_failed",
                extra={"fields": {"intent_label": response.intent_label, "reasons": list(quality.reasons)}},
            )
            text = render_outgoing_quality_fallback(effective_ticket_text, response.intent_label)
        await _send_final_response(context, client, text, working_message, logger)
    except asyncio.TimeoutError:
        logger.exception(
            "Ralph request timed out",
            extra={"fields": {"timeout_seconds": RESPONSE_TIMEOUT_SECONDS}},
        )
        fallback_text = _clean_failure_text(context.text)
        await _send_final_response_safely(context, client, fallback_text, working_message, logger)
    except Exception:
        logger.exception("Ralph request failed")
        fallback_text = _clean_failure_text(context.text)
        await _send_final_response_safely(context, client, fallback_text, working_message, logger)


async def _post_working_notice(
    context: SlackRequestContext,
    client,
    logger: logging.Logger,
    configured_source_names: set[str] | None,
) -> WorkingMessage | None:
    text = _working_notice(context.text, configured_source_names)
    if not text or context.response_mode == "ephemeral":
        return None
    try:
        result = await client.chat_postMessage(channel=context.channel_id, thread_ts=context.thread_ts, text=text)
        ts = _slack_response_value(result, "ts")
        if ts:
            return WorkingMessage(channel_id=context.channel_id, ts=ts)
    except Exception:
        logger.exception("Ralph could not post working notice")
    return None


async def _send_final_response_safely(
    context: SlackRequestContext,
    client,
    text: str,
    working_message: WorkingMessage | None,
    logger: logging.Logger,
) -> None:
    try:
        await _send_final_response(context, client, text, working_message, logger)
    except Exception:
        logger.exception("Ralph could not send fallback response")


async def _send_final_response(
    context: SlackRequestContext,
    client,
    text: str,
    working_message: WorkingMessage | None,
    logger: logging.Logger,
) -> None:
    if context.response_mode == "ephemeral":
        await client.chat_postEphemeral(channel=context.channel_id, user=context.user_id, text=text)
        return

    if working_message is not None:
        try:
            await client.chat_update(channel=working_message.channel_id, ts=working_message.ts, text=text)
        except Exception:
            logger.exception("Ralph could not update working message; posting final response")
            await client.chat_postMessage(channel=context.channel_id, thread_ts=context.thread_ts, text=text)
        return

    await client.chat_postMessage(channel=context.channel_id, thread_ts=context.thread_ts, text=text)


def _strip_bot_mention(text: str) -> str:
    pieces = text.split()
    if pieces and pieces[0].startswith("<@"):
        return " ".join(pieces[1:]).strip()
    return text.strip()


def _is_status_request(text: str) -> bool:
    return text.strip().lower() in {"status", "health", "config"}


def _is_help_request(text: str) -> bool:
    normalized = text.strip().lower()
    exact = {"help", "how do you work", "how does this work", "what do you need"}
    if normalized in exact:
        return True
    return any(
        phrase in normalized
        for phrase in (
            "are you working",
            "are you up",
            "are you running",
            "you online",
        )
    )


def _slash_response_mode(channel_id: str) -> str:
    return "dm" if channel_id.startswith("D") else "ephemeral"


def _help_text(bot_display_name: str = "Ralph") -> str:
    from ralph.status import render_help_text

    return render_help_text(bot_display_name)


def _working_notice(text: str, configured_source_names: set[str] | None = None) -> str:
    compact = " ".join(text.split())
    intent = analyze_intent(compact)
    if intent.label == "device_lookup":
        return ":computer: Looking up devices..."
    if intent.label == "device_health":
        return ":computer: Pulling device health..."
    if intent.label == "codex_health":
        return ":computer: Checking local Codex health..."
    if intent.label in {"endpoint_power_boot", "endpoint_peripheral", "endpoint_performance", "app_notification", "network_access", "access_issue"}:
        return ":mag: Reviewing sources and device context..."
    if intent.label == "simple_question":
        return ":mag: Checking internal sources..."
    if len(compact) < 20:
        return ""
    return ":mag: Reviewing sources..."


def _clean_failure_text(text: str) -> str:
    intent = analyze_intent(text)
    if intent.label == "device_health":
        return "\n\n".join(
            [
                ":computer: *System Health*",
                "I could not pull the device health record.",
                ":question: *Need from you*\n- Paste the Polo/Fleet health output, or finish FleetDM auth and retry the hostname.",
            ]
        )
    return "\n\n".join(
        [
            "*Service Desk*",
            "I could not complete that check.",
            ":question: *Need from you*\n- Retry with the ticket text, exact error, affected system, and impact.",
        ]
    )


def _source_names(source_names: tuple[str, ...]) -> str:
    labels = {
        "glean": "Glean",
        "fleetdm": "FleetDM",
        "sharepoint": "SharePoint",
        "confluence": "Confluence",
        "rovo": "Rovo",
        "codex_local": "local Codex",
    }
    rendered = [labels.get(name, name) for name in source_names]
    if not rendered:
        return "approved sources"
    if len(rendered) == 1:
        return rendered[0]
    if len(rendered) == 2:
        return f"{rendered[0]} and {rendered[1]}"
    return ", ".join(rendered[:-1]) + f", and {rendered[-1]}"


def _slack_response_value(response, key: str) -> str:
    if isinstance(response, dict):
        value = response.get(key)
        return value if isinstance(value, str) else ""
    try:
        value = response[key]
        return value if isinstance(value, str) else ""
    except Exception:
        return ""
