from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from ralph.models import BotResponse, Claim, ClaimType, Confidence, SlackRequestContext, Source, StructuredAnswer
from ralph.slack_app import _process_and_post


@dataclass
class CanarySlackClient:
    posted: list[dict] = field(default_factory=list)
    updated: list[dict] = field(default_factory=list)
    ephemeral: list[dict] = field(default_factory=list)

    async def chat_postMessage(self, **kwargs):
        self.posted.append(kwargs)
        return {"ok": True, "ts": f"canary.{len(self.posted)}"}

    async def chat_update(self, **kwargs):
        self.updated.append(kwargs)
        return {"ok": True}

    async def chat_postEphemeral(self, **kwargs):
        self.ephemeral.append(kwargs)
        return {"ok": True}


class UpdateFailingCanarySlackClient(CanarySlackClient):
    async def chat_update(self, **kwargs):
        raise RuntimeError("canary update failed")


class CleanDevicePipeline:
    async def run(self, context, slack_client=None):
        return BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(
                Source(
                    id="fleetdm_1",
                    title="Fleet device health - NV-PF5NX157",
                    url="https://fleet.example/hosts/42",
                    snippet=(
                        "Fleet host: NV-PF5NX157; status: online; platform: windows; "
                        "OS: Windows 11 Enterprise; model: ThinkPad X1 Carbon; "
                        "disk available: 90%; failing policies: 0; critical failing policies: 0"
                    ),
                    authority="FleetDM",
                ),
            ),
            intent_label="endpoint_peripheral",
            context_text="Why am I experiencing a flickering black screen?\nexternal monitor\nNV-PF5NX157",
        )


class BadNotificationPipeline:
    async def run(self, context, slack_client=None):
        return BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
                        type=ClaimType.RECOMMENDED_STEP,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                    Claim(
                        claim="Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
                        type=ClaimType.RECOMMENDED_STEP,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            ),
            sources=(
                Source(
                    id="src_1",
                    title="Slack",
                    url="https://confluence.example/slack",
                    snippet="Slack notification settings and sounds.",
                    authority="confluence",
                ),
            ),
            intent_label="app_notification",
            context_text="Outlook stopped producing sounds for notifications on Mac",
        )


class ExplodingPipeline:
    async def run(self, context, slack_client=None):
        raise RuntimeError("canary boom")


class SilentCanaryLogger:
    def warning(self, *args, **kwargs) -> None:
        return None

    def exception(self, *args, **kwargs) -> None:
        return None


def run_response_path_canary() -> tuple[str, ...]:
    return asyncio.run(_run_response_path_canary())


async def _run_response_path_canary() -> tuple[str, ...]:
    failures: list[str] = []
    logger = SilentCanaryLogger()

    clean_client = CanarySlackClient()
    await _process_and_post(
        SlackRequestContext(
            user_id="UCANARY",
            channel_id="DCANARY",
            text="NV-PF5NX157",
            response_mode="dm",
            thread_ts="100.200",
        ),
        clean_client,
        CleanDevicePipeline(),
        logger,
        {"fleetdm", "glean"},
    )
    clean_text = _final_text(clean_client)
    if len(clean_client.posted) != 1 or len(clean_client.updated) != 1 or clean_client.ephemeral:
        failures.append("DM response path did not edit exactly one working message")
    if "Display / Dock Troubleshooting" not in clean_text or "Bypass the dock" not in clean_text:
        failures.append("DM response path did not preserve troubleshooting continuation")
    if "System Health" in clean_text or "No immediate Fleet-backed action" in clean_text:
        failures.append("DM response path stopped after Fleet context instead of continuing troubleshooting")

    bad_client = CanarySlackClient()
    await _process_and_post(
        SlackRequestContext(
            user_id="UCANARY",
            channel_id="DCANARY",
            text="Outlook stopped producing sounds for notifications on Mac",
            response_mode="dm",
            thread_ts="101.202",
        ),
        bad_client,
        BadNotificationPipeline(),
        logger,
        {"glean", "confluence"},
    )
    bad_text = _final_text(bad_client)
    if len(bad_client.posted) != 1 or len(bad_client.updated) != 1:
        failures.append("quality-gated response path did not edit working message in place")
    if "Slack" in bad_text or bad_text.count("Check Outlook notification settings") > 1:
        failures.append("quality gate failed to scrub mismatched/duplicate notification guidance")
    if "Notification Check" not in bad_text or "Next check" not in bad_text:
        failures.append("quality fallback was not operationally useful")

    update_fail_client = UpdateFailingCanarySlackClient()
    await _process_and_post(
        SlackRequestContext(
            user_id="UCANARY",
            channel_id="DCANARY",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
            thread_ts="102.203",
        ),
        update_fail_client,
        CleanDevicePipeline(),
        logger,
        {"fleetdm", "glean"},
    )
    update_fail_text = _final_text(update_fail_client)
    if len(update_fail_client.posted) != 2 or update_fail_client.updated:
        failures.append("update-failure response path did not post a final threaded fallback")
    if "Display / Dock Troubleshooting" not in update_fail_text or "Bypass the dock" not in update_fail_text:
        failures.append("update-failure fallback lost the final troubleshooting answer")

    fail_client = CanarySlackClient()
    await _process_and_post(
        SlackRequestContext(
            user_id="UCANARY",
            channel_id="DCANARY",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
            thread_ts="102.204",
        ),
        fail_client,
        ExplodingPipeline(),
        logger,
        {"fleetdm"},
    )
    fail_text = _final_text(fail_client)
    if len(fail_client.posted) != 1 or len(fail_client.updated) != 1:
        failures.append("exception fallback did not edit the working message")
    if "could not pull the device health record" not in fail_text:
        failures.append("exception fallback was not device-health specific")

    return tuple(failures)


def _final_text(client: CanarySlackClient) -> str:
    if client.updated:
        value = client.updated[-1].get("text")
    elif client.posted:
        value = client.posted[-1].get("text")
    elif client.ephemeral:
        value = client.ephemeral[-1].get("text")
    else:
        value = ""
    return value if isinstance(value, str) else ""
