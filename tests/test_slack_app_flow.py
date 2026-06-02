import logging

import pytest

import ralph.slack_app as slack_app
from ralph.models import BotResponse, Claim, ClaimType, Confidence, SlackRequestContext, Source, StructuredAnswer
from ralph.slack_app import RecentRequestGate, _event_dedupe_key, _process_and_post, _slash_dedupe_key


class FakeClient:
    def __init__(self):
        self.posted = []
        self.updated = []
        self.ephemeral = []

    async def chat_postMessage(self, **kwargs):
        self.posted.append(kwargs)
        return {"ok": True, "ts": f"bot.{len(self.posted)}"}

    async def chat_update(self, **kwargs):
        self.updated.append(kwargs)
        return {"ok": True}

    async def chat_postEphemeral(self, **kwargs):
        self.ephemeral.append(kwargs)
        return {"ok": True}


class UpdateFailingClient(FakeClient):
    async def chat_update(self, **kwargs):
        raise RuntimeError("slack update failed")


class FakePipeline:
    async def run(self, context, slack_client=None):
        return BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="Reboot the device, then check Edge for updates.",
                        type=ClaimType.RECOMMENDED_STEP,
                        source_ids=(),
                        confidence=Confidence.NEEDS_MORE_EVIDENCE,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.NEEDS_MORE_EVIDENCE,
            ),
            intent_label="device_health",
        )


class ExplodingPipeline:
    async def run(self, context, slack_client=None):
        raise RuntimeError("boom")


class HangingPipeline:
    async def run(self, context, slack_client=None):
        await slack_app.asyncio.sleep(60)


class DuplicateStepPipeline:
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
                        source_ids=("src_2",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            ),
            sources=(
                # The bad title simulates retrieval noise that must never leave the app.
                Source(
                    id="src_1",
                    title="CLAUDE CODE - read outlook emails",
                    url="https://confluence.example/outlook-reader",
                    snippet="Read Outlook email guidance.",
                    authority="confluence",
                ),
                Source(
                    id="src_2",
                    title="Internal Outlook Notification Runbook",
                    url="https://confluence.example/outlook-notifications",
                    snippet="Check Outlook notification settings.",
                    authority="confluence",
                ),
            ),
            intent_label="app_notification",
        )


class MismatchedSourcePipeline:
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
                        claim="This lines up with app-level and OS-level notification settings as the first checks.",
                        type=ClaimType.HYPOTHESIS,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                    Claim(
                        claim="Do you want me to check the app state and endpoint notification context next?",
                        type=ClaimType.QUESTION,
                        confidence=Confidence.NEEDS_MORE_EVIDENCE,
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
                    snippet="Slack notification settings and sound troubleshooting.",
                    authority="confluence",
                ),
            ),
            intent_label="app_notification",
        )


class BlackScreenSourceBlobPipeline:
    async def run(self, context, slack_client=None):
        return BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="NVIDIA-HCL SRO Site Support Runbook V1.1: This article contains general overview about Major Incident Management process, Internal - Service Desk Major Incident Management Process - KB0020201 # Boot Issues (Blue Screen, Black Screen, Crashing).",
                        type=ClaimType.HYPOTHESIS,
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
                    title="NVIDIA-HCL SRO Site Support Runbook V1.1",
                    url="https://confluence.example/sro",
                    snippet="This article contains general overview about Major Incident Management process.",
                    authority="confluence",
                ),
            ),
            intent_label="endpoint_peripheral",
        )


class StaleDisplayFollowupPipeline:
    async def run(self, context, slack_client=None):
        return BotResponse(
            answer=StructuredAnswer(
                claims=(
                    Claim(
                        claim="Confirm whether the flicker is on the built-in display, an external monitor, or both; then check dock/cable path, display settings, graphics driver/update state, and when the flicker starts.",
                        type=ClaimType.RECOMMENDED_STEP,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                    Claim(
                        claim="This looks like a display path issue, but the next step depends on whether it affects the built-in screen, an external monitor, or both.",
                        type=ClaimType.HYPOTHESIS,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                    Claim(
                        claim="Send the hostname so I can check device health, display/driver context, and recent endpoint state.",
                        type=ClaimType.QUESTION,
                        confidence=Confidence.NEEDS_MORE_EVIDENCE,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            ),
            sources=(
                Source(
                    id="src_1",
                    title="Internal - Dell Laptop Display Issues",
                    url="https://confluence.example/display",
                    snippet="Troubleshoot external monitor flicker by checking dock, cable, refresh rate, and driver state.",
                    authority="confluence",
                ),
            ),
            intent_label="endpoint_peripheral",
            context_text="Why am I experiencing a flickering black screen?\nexternal monitor",
        )


class FleetDisplayContinuationPipeline:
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


@pytest.mark.asyncio
async def test_dm_response_edits_working_message_in_place():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        FakePipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.posted) == 1
    assert client.posted[0]["text"] == ":computer: Pulling device health..."
    assert len(client.updated) == 1
    assert client.updated[0]["channel"] == "D123"
    assert client.updated[0]["ts"] == "bot.1"
    assert "System Health" in client.updated[0]["text"]
    assert client.ephemeral == []


@pytest.mark.asyncio
async def test_dm_failure_edits_working_message_in_place():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        ExplodingPipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.posted) == 1
    assert len(client.updated) == 1
    assert "could not pull the device health record" in client.updated[0]["text"]


@pytest.mark.asyncio
async def test_dm_response_posts_final_when_working_message_update_fails():
    client = UpdateFailingClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        FakePipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.posted) == 2
    assert client.posted[0]["text"] == ":computer: Pulling device health..."
    assert "System Health" in client.posted[1]["text"]
    assert client.posted[1]["channel"] == "D123"
    assert client.posted[1]["thread_ts"] == "111.222"
    assert client.updated == []


@pytest.mark.asyncio
async def test_dm_failure_posts_fallback_when_working_message_update_fails():
    client = UpdateFailingClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        ExplodingPipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.posted) == 2
    assert "could not pull the device health record" in client.posted[1]["text"]
    assert client.posted[1]["thread_ts"] == "111.222"


@pytest.mark.asyncio
async def test_dm_timeout_edits_working_message_with_safe_fallback(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(slack_app, "RESPONSE_TIMEOUT_SECONDS", 0.01)

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        HangingPipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.posted) == 1
    assert len(client.updated) == 1
    assert "could not pull the device health record" in client.updated[0]["text"]


@pytest.mark.asyncio
async def test_ephemeral_response_does_not_post_duplicate_working_notice():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="C123",
            text="/ralph System Health - NV-PF5NX157",
            response_mode="ephemeral",
        ),
        client,
        FakePipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert client.posted == []
    assert client.updated == []
    assert len(client.ephemeral) == 1


@pytest.mark.asyncio
async def test_outgoing_quality_gate_replaces_bad_rendered_response():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Outlook stopped producing sounds for notifications",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        DuplicateStepPipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.posted) == 1
    assert len(client.updated) == 1
    final_text = client.updated[0]["text"]
    assert "Which platform is affected: Mac or Windows?" in final_text
    assert "CLAUDE CODE" not in final_text
    assert final_text.count("Check Outlook notification settings") == 0


@pytest.mark.asyncio
async def test_outgoing_quality_gate_replaces_mismatched_app_source():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Outlook stopped producing sounds for notifications mac",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        MismatchedSourcePipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.updated) == 1
    final_text = client.updated[0]["text"]
    assert "Slack" not in final_text
    assert "Check Outlook notification settings" not in final_text
    assert "If it is still silent" in final_text


@pytest.mark.asyncio
async def test_outgoing_quality_gate_replaces_black_screen_source_blob():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Why am I experience a flickering black screen?",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        BlackScreenSourceBlobPipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    final_text = client.updated[0]["text"]
    assert "This article contains" not in final_text
    assert "NVIDIA-HCL SRO" not in final_text
    assert "Which display is affected" in final_text


@pytest.mark.asyncio
async def test_display_followup_uses_context_and_does_not_repeat_answered_question():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="external monitor",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        StaleDisplayFollowupPipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    assert len(client.posted) == 1
    final_text = client.updated[0]["text"] if client.updated else client.posted[0]["text"]
    assert "Display / Dock Troubleshooting" in final_text
    assert "Send the hostname" in final_text
    assert "Reseat the cable/dock" in final_text
    assert "Confirm whether the flicker" not in final_text
    assert "built-in display, an external monitor, or both" not in final_text
    assert "*Do this*" not in final_text
    assert "*Internal source*" not in final_text


@pytest.mark.asyncio
async def test_device_selection_continues_troubleshooting_with_fleet_context():
    client = FakeClient()

    await _process_and_post(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="NV-PF5NX157",
            response_mode="dm",
            thread_ts="111.222",
        ),
        client,
        FleetDisplayContinuationPipeline(),
        logging.getLogger(__name__),
        {"fleetdm", "glean"},
    )

    final_text = client.updated[0]["text"] if client.updated else client.posted[0]["text"]
    assert "Display / Dock Troubleshooting" in final_text
    assert "Fleet shows `NV-PF5NX157`" in final_text
    assert "external monitor" in final_text
    assert "Bypass the dock" in final_text
    assert "No immediate Fleet-backed action" not in final_text
    assert "*System Health" not in final_text
    assert "*Source*" not in final_text


@pytest.mark.asyncio
async def test_recent_request_gate_suppresses_same_slack_event_retry():
    gate = RecentRequestGate(ttl_seconds=300)
    key = _event_dedupe_key(
        "message",
        {
            "channel": "D123",
            "user": "U123",
            "text": "Outlook stopped producing sounds for notifications",
            "ts": "1710000000.123",
            "client_msg_id": "abc-123",
        },
        {"event_id": "Ev123"},
    )

    assert await gate.claim(key) is True
    assert await gate.claim(key) is False


@pytest.mark.asyncio
async def test_recent_request_gate_allows_distinct_slash_invocations():
    gate = RecentRequestGate(ttl_seconds=300)
    first = _slash_dedupe_key(
        {
            "team_id": "T123",
            "command": "/ralph",
            "channel_id": "D123",
            "user_id": "U123",
            "trigger_id": "trigger.1",
            "text": "test",
        }
    )
    second = _slash_dedupe_key(
        {
            "team_id": "T123",
            "command": "/ralph",
            "channel_id": "D123",
            "user_id": "U123",
            "trigger_id": "trigger.2",
            "text": "test",
        }
    )

    assert await gate.claim(first) is True
    assert await gate.claim(first) is False
    assert await gate.claim(second) is True
