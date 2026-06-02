from ralph.models import Source
from ralph.relevance import filter_relevant_sources, score_source_relevance
from ralph.source_policy import is_external_source, is_internal_source, is_low_trust_external_source


def test_relevance_filters_noisy_bug_for_non_bug_ticket():
    bug = Source(
        id="bug",
        title="SK Test SW - PSIRT Bug",
        url="https://bugs.example/1",
        snippet="Internal test bug metadata.",
    )
    safe_mode = Source(
        id="safe",
        title="Windows boot troubleshooting",
        url="https://support.microsoft.com/windows/startup-repair",
        snippet="If Windows fails to boot, check startup repair and safe mode options.",
    )

    filtered = filter_relevant_sources("Users windows system won't turn on or boot", (bug, safe_mode))

    assert filtered == (safe_mode,)


def test_relevance_scores_password_lock_source():
    source = Source(
        id="kb",
        title="FAQ - NVIDIA Password",
        url="https://docs.example/password",
        snippet="If your NVIDIA account is locked or blocked, reset your password and allow sync time.",
    )

    assert score_source_relevance("account locked after password reset", source) >= 4


def test_relevance_orders_internal_sources_before_external_sources():
    internal = Source(
        id="internal",
        title="Windows boot runbook",
        url="https://confluence.nvidia.com/display/IT/Windows+boot",
        snippet="If Windows fails to boot, use startup repair and safe mode guidance.",
        authority="confluence",
    )
    external = Source(
        id="external",
        title="Microsoft Windows startup repair",
        url="https://support.microsoft.com/windows/startup-repair",
        snippet="If Windows fails to boot, use startup repair and safe mode guidance.",
        authority="web",
    )

    filtered = filter_relevant_sources("Users windows system won't turn on or boot", (external, internal))

    assert filtered[:2] == (internal, external)


def test_glean_authority_and_internal_title_do_not_make_external_url_internal():
    source = Source(
        id="external",
        title="Internal - Troubleshooting Windows 10 Boot Issues",
        url="https://www.groovypost.com/howto/fix-windows-10-wont-boot-startup-repair-bootrec/",
        snippet="Windows startup repair guidance.",
        authority="glean",
    )

    assert is_external_source(source)
    assert not is_internal_source(source)
    assert is_low_trust_external_source(source)


def test_relevance_keeps_camera_sources_for_camera_issue():
    source = Source(
        id="camera",
        title="Internal Camera Troubleshooting",
        url="https://confluence.nvidia.com/display/IT/Camera",
        snippet="Camera failures can require checking privacy settings, Device Manager, drivers, and the camera troubleshooter.",
        authority="confluence",
    )
    unrelated = Source(
        id="vpn",
        title="VPN Troubleshooting",
        url="https://confluence.nvidia.com/display/IT/VPN",
        snippet="GlobalProtect connection troubleshooting.",
        authority="confluence",
    )

    filtered = filter_relevant_sources("Camera is not working with error 0xA00F429F", (unrelated, source))

    assert filtered == (source,)


def test_relevance_prefers_microsoft_docs_and_drops_generic_external_for_windows_fallback():
    microsoft = Source(
        id="microsoft",
        title="Microsoft Support - Windows startup repair",
        url="https://support.microsoft.com/windows/startup-repair",
        snippet="If Windows fails to boot, use startup repair and safe mode guidance.",
        authority="web",
    )
    generic = Source(
        id="generic",
        title="Generic Windows boot blog",
        url="https://example.com/windows-boot",
        snippet="If Windows fails to boot, use startup repair and safe mode guidance.",
        authority="web",
    )

    filtered = filter_relevant_sources("Windows laptop will not boot", (generic, microsoft))

    assert filtered == (microsoft,)


def test_relevance_prefers_apple_docs_and_drops_generic_external_for_mac_fallback():
    apple = Source(
        id="apple",
        title="Apple Support - Mac camera help",
        url="https://support.apple.com/mac-camera",
        snippet="Camera troubleshooting for Mac includes privacy settings and app permissions.",
        authority="web",
    )
    generic = Source(
        id="generic",
        title="Generic Mac camera blog",
        url="https://example.com/mac-camera",
        snippet="Camera troubleshooting for Mac includes privacy settings and app permissions.",
        authority="web",
    )

    filtered = filter_relevant_sources("Mac camera is not working", (generic, apple))

    assert filtered == (apple,)


def test_relevance_blocks_low_trust_external_sources():
    wiki = Source(
        id="wiki",
        title="Wikipedia - Windows boot",
        url="https://en.wikipedia.org/wiki/Windows_boot_manager",
        snippet="Windows boot troubleshooting and startup repair.",
        authority="web",
    )

    filtered = filter_relevant_sources("Windows will not boot", (wiki,))

    assert filtered == ()


def test_relevance_filters_irrelevant_outlook_email_docs_for_notification_issue():
    notification = Source(
        id="notification",
        title="Internal Outlook Notification Runbook",
        url="https://confluence.nvidia.com/display/IT/Outlook+Notifications",
        snippet="Check Outlook notification settings, macOS notification permission, Focus mode, alert sound volume, and output device.",
        authority="confluence",
    )
    email_reader = Source(
        id="email_reader",
        title="CLAUDE CODE - read outlook emails",
        url="https://confluence.nvidia.com/display/IT/Claude+Outlook",
        snippet="Internal notes for reading Outlook email messages with a coding assistant.",
        authority="confluence",
    )
    training = Source(
        id="training",
        title="IT_Feedback_Email_Training_Guide",
        url="https://sharepoint.nvidia.com/sites/it/training",
        snippet="Training guide for collecting feedback by email.",
        authority="sharepoint",
    )

    filtered = filter_relevant_sources(
        "Outlook stopped producing sounds for notifications",
        (email_reader, training, notification),
    )

    assert filtered == (notification,)


def test_relevance_blocks_slack_notification_source_for_outlook_notification_issue():
    outlook = Source(
        id="outlook",
        title="Internal Outlook Notification Runbook",
        url="https://confluence.nvidia.com/display/IT/Outlook+Notifications",
        snippet="Check Outlook notification settings, macOS notification permission, Focus mode, alert sound volume, and output device.",
        authority="confluence",
    )
    slack = Source(
        id="slack",
        title="Slack",
        url="https://confluence.nvidia.com/display/IT/Slack",
        snippet="Slack notification settings, desktop alerts, Focus mode, and sound troubleshooting.",
        authority="confluence",
    )

    filtered = filter_relevant_sources(
        "Outlook stopped producing sounds for notifications mac",
        (slack, outlook),
    )

    assert filtered == (outlook,)


def test_relevance_keeps_slack_notification_source_for_slack_notification_issue():
    slack = Source(
        id="slack",
        title="Slack Notification Runbook",
        url="https://confluence.nvidia.com/display/IT/Slack",
        snippet="Slack notification settings, desktop alerts, Focus mode, and sound troubleshooting.",
        authority="confluence",
    )

    filtered = filter_relevant_sources("Slack stopped making notification sounds on Mac", (slack,))

    assert filtered == (slack,)


def test_relevance_allows_user_device_inventory_for_first_person_device_issue():
    fleet_devices = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for cvalenti@nvidia.com",
        url="https://fleet.example/hosts/manage?query=cvalenti%40nvidia.com",
        snippet='{"lookup":"cvalenti@nvidia.com","count":1,"devices":[{"hostname":"NV-PF5NX157","status":"online"}]}',
        authority="FleetDMUserDevices",
    )

    filtered = filter_relevant_sources("my laptop is overheating", (fleet_devices,))

    assert filtered == (fleet_devices,)
