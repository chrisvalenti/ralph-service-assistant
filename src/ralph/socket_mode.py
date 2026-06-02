from __future__ import annotations

import asyncio
import json
import logging

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_sdk.web.async_client import AsyncWebClient

import ralph
from ralph.config import get_settings


class BearerAppTokenWebClient(AsyncWebClient):
    async def apps_connections_open(self, *, app_token: str, **kwargs):
        return await self.api_call(
            "apps.connections.open",
            http_verb="POST",
            headers={"Authorization": f"Bearer {app_token}"},
        )


async def log_socket_envelope(message) -> None:
    logger = logging.getLogger(__name__)
    try:
        data = json.loads(message.data)
    except Exception:
        logger.info("socket_mode_raw_message", extra={"fields": {"parseable": False}})
        return

    payload = data.get("payload", {})
    event = payload.get("event", {}) if isinstance(payload, dict) else {}
    logger.info(
        "socket_mode_envelope_seen",
        extra={
            "fields": {
                "envelope_type": data.get("type"),
                "payload_type": payload.get("type") if isinstance(payload, dict) else None,
                "event_type": event.get("type") if isinstance(event, dict) else None,
                "channel_type": event.get("channel_type") if isinstance(event, dict) else None,
                "has_text": bool(event.get("text")) if isinstance(event, dict) else False,
            }
        },
    )


async def main() -> int:
    settings = get_settings()
    if not settings.slack_app_token:
        raise RuntimeError("SLACK_APP_TOKEN is required for Socket Mode. Create an app-level token with connections:write.")
    if not settings.slack_bot_token:
        raise RuntimeError("SLACK_BOT_TOKEN is required for Socket Mode.")

    from ralph.main import slack_app

    logging.getLogger(__name__).info(
        "ralph_socket_contract_loaded",
        extra={
            "fields": {
                "package_path": ralph.__file__,
                "contract_version": ralph.CONTRACT_VERSION,
            }
        },
    )

    socket_web_client = BearerAppTokenWebClient(token=None)
    handler = AsyncSocketModeHandler(slack_app, settings.slack_app_token, web_client=socket_web_client)
    handler.client.on_message_listeners.append(log_socket_envelope)
    await handler.start_async()
    return 0


def cli() -> None:
    try:
        raise SystemExit(asyncio.run(main()))
    except RuntimeError as exc:
        raise SystemExit(f"Ralph setup error: {exc}") from None


if __name__ == "__main__":
    cli()
