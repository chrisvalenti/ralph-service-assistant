from ralph.outgoing_quality import judge_outgoing_response, render_outgoing_quality_fallback


def test_outgoing_quality_blocks_duplicate_steps_and_noisy_sources():
    text = "\n".join(
        [
            "*Notification Check*",
            ":white_check_mark: *Recommended Steps*",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "2. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            ":link: *Internal sources*",
            "- <https://confluence.example/outlook|CLAUDE CODE - read outlook emails>",
        ]
    )

    result = judge_outgoing_response(text, "app_notification")

    assert not result.ok
    assert any("duplicate numbered step" in reason for reason in result.reasons)
    assert any("noisy or irrelevant source" in reason for reason in result.reasons)


def test_outgoing_quality_blocks_validation_jargon():
    result = judge_outgoing_response("*Quick Answer*\nI found a possible answer, but it did not pass validation.")

    assert not result.ok
    assert any("validation" in reason for reason in result.reasons)


def test_outgoing_quality_blocks_black_screen_source_blob_quick_answer():
    text = "\n".join(
        [
            "*Quick Answer*",
            "NVIDIA-HCL SRO Site Support Runbook V1.1: This article contains general overview about Major Incident Management process, Internal - Service Desk Major Incident Management Process - KB0020201 # Boot Issues (Blue Screen, Black Screen, Crashing).",
            ":link: *Internal sources*",
            "- <https://confluence.example/sro|NVIDIA-HCL SRO Site Support Runbook V1.1>",
        ]
    )

    result = judge_outgoing_response(text, "simple_question", "Why am I experience a flickering black screen?")

    assert not result.ok
    assert any("source blob" in reason or "active issue" in reason for reason in result.reasons)


def test_outgoing_quality_allows_clean_notification_response():
    text = "\n".join(
        [
            "*Notification Check*",
            "*Next check:*",
            "- Which platform is affected: Mac or Windows?",
            "*Try this:*",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "*Why:*",
            "- This lines up with app notification settings, alert volume, output device, or OS notification permission.",
            "*Escalate if:*",
            "- App and OS notification settings are correct but alerts still fail, especially for multiple users.",
        ]
    )

    result = judge_outgoing_response(text, "app_notification")

    assert result.ok


def test_outgoing_quality_blocks_legacy_active_issue_format():
    text = "\n".join(
        [
            "*Notification Check*",
            ":large_green_circle: *What I Found*",
            "This lines up with app-level and OS-level notification settings as the first checks.",
            ":white_check_mark: *Recommended Steps*",
            "Here are the concrete next steps, in priority order:",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "*Next Check*",
            "- Do you want me to check the app state and endpoint notification context next?",
            ":link: *Internal sources*",
            "- <https://confluence.example/outlook|Internal Outlook Notification Runbook>",
        ]
    )

    result = judge_outgoing_response(text, "app_notification")

    assert not result.ok
    assert any("legacy/source heading" in reason for reason in result.reasons)


def test_outgoing_quality_blocks_overlong_active_issue_response():
    text = "*Network Diagnostics*\n" + "\n".join(
        f"{index}. This is an overlong diagnostic line with extra detail that should be compressed before it reaches Slack."
        for index in range(1, 28)
    )

    result = judge_outgoing_response(text, "network_access")

    assert not result.ok
    assert any("too long" in reason for reason in result.reasons)


def test_outgoing_quality_fallback_is_clean_and_context_aware():
    rendered = render_outgoing_quality_fallback("Outlook stopped producing sounds for notifications", "app_notification")

    assert "*Notification Check*" in rendered
    assert "Which platform is affected: Mac or Windows?" in rendered
    assert "*Next check:*" in rendered
    assert "*Why:*" in rendered
    assert "validation" not in rendered.lower()
    assert "confidence" not in rendered.lower()


def test_outgoing_quality_blocks_source_app_mismatch():
    text = "\n".join(
        [
            "*Notification Check*",
            ":large_green_circle: *What I Found*",
            "This lines up with app-level and OS-level notification settings as the first checks.",
            ":white_check_mark: *Recommended Steps*",
            "1. Check Outlook notification settings, OS notification permission for Outlook, Focus/DND, alert volume/output, then reopen Outlook and test.",
            "*Next Check*",
            "- Do you want me to check the app state and endpoint notification context next?",
            ":link: *Internal sources*",
            "- <https://confluence.example/slack|Slack>",
        ]
    )

    result = judge_outgoing_response(text, "app_notification", "Outlook stopped producing sounds for notifications mac")

    assert not result.ok
    assert any("source app mismatch" in reason for reason in result.reasons)


def test_outgoing_quality_blocks_repeated_display_question_after_user_answered():
    text = "\n".join(
        [
            "*Display / Dock Troubleshooting*",
            "*Next check:*",
            "- Send the hostname so I can check device health, display/driver context, and recent endpoint state.",
            "*Try this:*",
            "1. Confirm whether the flicker is on the built-in display, an external monitor, or both; then check dock/cable path, display settings, graphics driver/update state, and when the flicker starts.",
            "*Why:*",
            "- This looks like a display path issue, but the next step depends on whether it affects the built-in screen, an external monitor, or both.",
        ]
    )

    result = judge_outgoing_response(
        text,
        "endpoint_peripheral",
        "Why am I experiencing a flickering black screen?\nexternal monitor",
    )

    assert not result.ok
    assert any("information already present" in reason for reason in result.reasons)


def test_outgoing_quality_blocks_legacy_source_heading_even_for_non_active_response():
    text = "\n".join(
        [
            "*Quick Answer*",
            "Use the first internal support path.",
            ":link: *Internal sources*",
            "- <https://confluence.example/doc|Internal runbook>",
        ]
    )

    result = judge_outgoing_response(text, "simple_question", "What is the support path?")

    assert not result.ok
    assert any("legacy/source heading" in reason for reason in result.reasons)


def test_outgoing_quality_blocks_dead_end_fleet_health_language():
    text = "\n".join(
        [
            ":computer: *System Health - NV-PF5NX157*",
            ":clipboard: *Recommendations*",
            "1. No immediate Fleet-backed action. Continue normal troubleshooting if the user reported a symptom.",
        ]
    )

    result = judge_outgoing_response(text, "device_health")

    assert not result.ok
    assert any("low-quality wording" in reason for reason in result.reasons)


def test_outgoing_quality_blocks_endpoint_file_access_promises():
    text = "\n".join(
        [
            "*Device Issue*",
            "*Next check:*",
            "- I will pull files from the user's laptop and inspect them.",
        ]
    )

    result = judge_outgoing_response(text, "endpoint_peripheral", "Check my laptop")

    assert not result.ok
    assert any("endpoint file access" in reason for reason in result.reasons)
