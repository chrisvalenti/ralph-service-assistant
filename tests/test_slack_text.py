import pytest

from ralph.slack_app import (
    ActiveThreadRegistry,
    _clean_failure_text,
    _is_channel_thread_followup,
    _is_help_request,
    _is_status_request,
    _looks_like_direct_support_followup,
    _message_text_with_file_context,
    _slash_response_mode,
    _strip_bot_mention,
    _working_notice,
)


def test_strip_bot_mention_removes_slack_mention_tokens():
    assert _strip_bot_mention("<@U123ABC> INC123 login failure") == "INC123 login failure"


def test_strip_bot_mention_keeps_target_user_mentions_after_command():
    assert _strip_bot_mention("<@UBOT> check <@URUDY>") == "check <@URUDY>"
    assert _strip_bot_mention("<@URUDY>") == ""


def test_strip_bot_mention_keeps_plain_ticket_text():
    assert _strip_bot_mention("INC123 login failure") == "INC123 login failure"


def test_strip_bot_mention_keeps_plain_at_name_for_dm_context():
    assert _strip_bot_mention("@Ralph - Test") == "@Ralph - Test"


def test_status_and_help_request_detection():
    assert _is_status_request("status")
    assert _is_status_request(" HEALTH ")
    assert _is_help_request("help")
    assert _is_help_request("what do you need")
    assert _is_help_request("Hi, are you working?")
    assert not _is_status_request("status of INC123")


def test_working_notice_is_specific_and_source_backed():
    rendered = _working_notice("System Health - NV-PF5NX157 Uptime: 14 days Microsoft Edge CVEs detected")

    assert rendered == ":computer: Pulling device health..."
    assert _working_notice("Check my system") == ":computer: Looking up devices..."


def test_working_notice_for_endpoint_diagnostics_uses_single_clean_message():
    assert _working_notice("why can I not connect to other systems on my local network?") == ":mag: Reviewing sources and device context..."
    assert _working_notice("Outlook stopped producing sounds for notifications") == ":mag: Reviewing sources and device context..."
    assert _working_notice("why my laptop used a lot of CPU for the last 10 mins?") == ":mag: Reviewing sources and device context..."


def test_clean_failure_text_is_not_generic_for_system_health():
    rendered = _clean_failure_text("System Health - NV-PF5NX157")

    assert "could not pull the device health record" in rendered
    assert "Escalate with the original ticket context" not in rendered


def test_slash_command_in_dm_responds_as_dm_not_ephemeral():
    assert _slash_response_mode("D123") == "dm"
    assert _slash_response_mode("C123") == "ephemeral"


def test_message_text_with_file_context_adds_safe_attachment_metadata():
    rendered = _message_text_with_file_context(
        {
            "text": "camera error",
            "files": [
                {
                    "title": "camera-error.png",
                    "mimetype": "image/png",
                    "url_private": "https://files.slack.com/private/sensitive",
                }
            ],
        }
    )

    assert "camera error" in rendered
    assert "Attached files:" in rendered
    assert "camera-error.png (image/png; screenshot)" in rendered
    assert "files.slack.com" not in rendered


def test_message_text_with_file_context_handles_file_only_message():
    rendered = _message_text_with_file_context(
        {
            "files": [
                {
                    "name": "system.log",
                    "filetype": "text",
                }
            ],
        }
    )

    assert rendered == "Attached files:\n- system.log (text; attachment)"


def test_direct_support_followup_detection_is_issue_specific():
    assert _looks_like_direct_support_followup("Check the health of my device")
    assert not _looks_like_direct_support_followup("thanks")
    assert not _looks_like_direct_support_followup("what is ralph?")


@pytest.mark.asyncio
async def test_channel_thread_followup_requires_allowed_thread_context():
    registry = ActiveThreadRegistry()
    event = {
        "channel": "C123",
        "channel_type": "channel",
        "thread_ts": "111.222",
        "ts": "111.333",
        "text": "still not working",
    }

    assert not await _is_channel_thread_followup(event, {"C999"}, registry)
    assert not await _is_channel_thread_followup(event, {"C123"}, registry)

    await registry.mark("C123", "111.222")

    assert await _is_channel_thread_followup(event, {"C123"}, registry)


@pytest.mark.asyncio
async def test_channel_thread_followup_allows_direct_support_request_in_allowlisted_thread():
    registry = ActiveThreadRegistry()
    event = {
        "channel": "C123",
        "channel_type": "channel",
        "thread_ts": "111.222",
        "ts": "111.333",
        "text": "Check the health of my device",
    }

    assert await _is_channel_thread_followup(event, {"C123"}, registry)
