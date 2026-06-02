from ralph.models import BotResponse, Claim, ClaimType, Confidence, Source, StructuredAnswer
from ralph.renderer import SECTION_DIVIDER, render_slack_response


def test_renderer_outputs_slack_links():
    source = Source(
        id="src_1",
        title="VPN Runbook",
        url="https://confluence.nvidia.com/display/IT/VPN",
        snippet="Login failures after reset require VPN profile refresh.",
        owner_team="IT Support",
        authority="confluence",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Refresh the VPN profile using the documented remediation.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.HIGH,
                allowed=True,
            ),
        ),
        confidence=Confidence.HIGH,
        escalation_owner="IT Support",
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(source,)))

    assert "<https://confluence.nvidia.com/display/IT/VPN|VPN Runbook>" in rendered
    assert "*Service Desk*" in rendered
    assert ":white_check_mark: *Do this*" in rendered
    assert "*Confidence:*" not in rendered


def test_renderer_outputs_source_gaps_even_with_questions():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Please provide the affected system and exact error.",
                type=ClaimType.QUESTION,
                confidence=Confidence.NEEDS_MORE_EVIDENCE,
                allowed=True,
            ),
        ),
        confidence=Confidence.NEEDS_MORE_EVIDENCE,
        source_gaps=("Admin setup needed: configure Glean.",),
    )

    rendered = render_slack_response(BotResponse(answer=answer, fallback_reason="retrieval failed"))

    assert "I could not check sources" in rendered
    assert "*Need from you*" in rendered
    assert "Why I am stopping here" not in rendered
    assert "configure Glean" not in rendered


def test_renderer_omits_empty_sections_and_uncited_sources():
    cited = Source(
        id="src_1",
        title="Boot Runbook",
        url="https://support.microsoft.com/windows/startup-repair",
        snippet="Windows startup repair guidance.",
    )
    uncited = Source(
        id="src_2",
        title="Unrelated Source",
        url="https://docs.example/noise",
        snippet="Unrelated guidance.",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Check the documented Windows startup repair guidance.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(cited, uncited)))

    assert "Possible cause from sources" not in rendered
    assert "No source-backed cause confirmed" not in rendered
    assert "Confidence" not in rendered
    assert "https://support.microsoft.com/windows/startup-repair" in rendered
    assert "https://docs.example/noise" not in rendered


def test_renderer_hides_vendor_references_when_internal_source_exists():
    internal = Source(
        id="src_1",
        title="Internal VPN Runbook",
        url="https://confluence.nvidia.com/display/IT/VPN",
        snippet="Internal VPN remediation.",
        authority="confluence",
    )
    external = Source(
        id="src_2",
        title="Vendor VPN Reference",
        url="https://vendor.example/vpn",
        snippet="Vendor VPN remediation.",
        authority="web",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use the internal VPN runbook and vendor reference.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_2", "src_1"),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(external, internal)))

    assert "*Internal sources*" in rendered
    assert "*Vendor reference*" not in rendered
    assert "Internal VPN Runbook" in rendered
    assert "Vendor VPN Reference" not in rendered


def test_renderer_shows_only_trusted_vendor_references_for_external_sources():
    microsoft = Source(
        id="src_1",
        title="Microsoft Support - Windows startup repair",
        url="https://support.microsoft.com/windows/startup-repair",
        snippet="Windows startup repair guidance.",
        authority="web",
    )
    generic = Source(
        id="src_2",
        title="Generic Windows boot blog",
        url="https://example.com/windows-boot",
        snippet="Windows startup repair guidance.",
        authority="web",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use vendor documentation only after internal sources do not cover the issue.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_2", "src_1"),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(generic, microsoft)))

    assert "*Trusted vendor reference*" in rendered
    assert "Microsoft Support" in rendered
    assert "Generic Windows boot blog" not in rendered


def test_renderer_strips_raw_urls_from_claim_text():
    source = Source(
        id="src_1",
        title="Internal Boot Runbook",
        url="https://confluence.nvidia.com/display/IT/Boot",
        snippet="Boot guidance.",
        authority="confluence",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="External site: https://vendor.example/boot This will start safe mode.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(source,), intent_label="endpoint_power_boot"))

    assert "https://vendor.example/boot" not in rendered
    assert "External site" not in rendered
    assert "This will start safe mode" in rendered


def test_renderer_uses_external_monitor_followup_context_without_repeating_question():
    source = Source(
        id="src_1",
        title="Internal - Dell Laptop Display Issues",
        url="https://confluence.example/display",
        snippet="Troubleshoot external monitor flicker by checking dock, cable, refresh rate, and driver state.",
        authority="confluence",
    )
    answer = StructuredAnswer(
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
    )

    rendered = render_slack_response(
        BotResponse(
            answer=answer,
            sources=(source,),
            intent_label="endpoint_peripheral",
            context_text="Why am I experiencing a flickering black screen?\nexternal monitor",
        )
    )

    assert "*Display / Dock Troubleshooting*" in rendered
    assert "*Next check:*" in rendered
    assert "*Try this:*" in rendered
    assert "Send the hostname" in rendered
    assert "Reseat the cable/dock" in rendered
    assert "Confirm whether the flicker" not in rendered
    assert "built-in display, an external monitor, or both" not in rendered
    assert "*Do this*" not in rendered
    assert "*Internal source*" not in rendered


def test_renderer_uses_fleet_health_to_continue_display_troubleshooting():
    source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/42",
        snippet=(
            "Fleet host: NV-PF5NX157; status: online; platform: windows; "
            "OS: Windows 11 Enterprise 25H2 10.0.26200.8246; "
            "model: ThinkPad X1 Carbon Gen 13; disk available: 90%; "
            "failing policies: 0; critical failing policies: 0"
        ),
        freshness="2026-05-17T21:14:00Z",
        authority="FleetDM",
    )

    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(source,),
            intent_label="device_health",
            context_text="Why am I experiencing a flickering black screen?\nexternal monitor\nNV-PF5NX157",
        )
    )

    assert "*Display / Dock Troubleshooting*" in rendered
    assert "Fleet shows `NV-PF5NX157`" in rendered
    assert "external monitor" in rendered
    assert "Bypass the dock" in rendered
    assert "60 Hz" in rendered
    assert "Lenovo Commercial Vantage" in rendered
    assert "*System Health" not in rendered
    assert "No immediate Fleet-backed action" not in rendered
    assert "*Source*" not in rendered
    assert "Confirm whether the flicker" not in rendered


def test_renderer_uses_fleet_context_across_core_helpdesk_scenarios():
    source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/42",
        snippet=(
            "Fleet host: NV-PF5NX157; status: online; platform: windows; "
            "OS: Windows 11 Enterprise; model: ThinkPad X1 Carbon; "
            "disk available: 90%; failing policies: 0; critical failing policies: 0"
        ),
        authority="FleetDM",
    )

    cases = (
        ("endpoint_power_boot", "User's Windows system won't turn on or boot\nNV-PF5NX157", "Boot / Power Troubleshooting", "power signs"),
        ("endpoint_performance", "my laptop is overheating\nNV-PF5NX157", "Performance Check", "top processes"),
        ("app_notification", "Outlook stopped producing sounds for notifications\nmac\nNV-PF5NX157", "Notification Check", "Outlook"),
        ("network_access", "GlobalProtect VPN keeps disconnecting\nNV-PF5NX157", "VPN / Network Check", "VPN tunnel"),
        ("access_issue", "user lost access to an app on this laptop\nNV-PF5NX157", "Access Check", "device posture"),
    )

    for intent_label, context_text, title, expected_detail in cases:
        rendered = render_slack_response(
            BotResponse(
                answer=StructuredAnswer(confidence=Confidence.MEDIUM),
                sources=(source,),
                intent_label=intent_label,
                context_text=context_text,
            )
        )

        assert f"*{title}*" in rendered
        assert "Fleet shows `NV-PF5NX157`" in rendered
        assert expected_detail in rendered
        assert "*Next check:*" in rendered
        assert "*Try this:*" in rendered
        assert "*Escalate if:*" in rendered
        assert "*System Health" not in rendered
        assert "No immediate Fleet-backed action" not in rendered
        assert "*Source*" not in rendered


def test_renderer_simple_question_uses_quick_answer_title():
    source = Source(
        id="src_1",
        title="ZTNA FAQ",
        url="https://confluence.nvidia.com/display/IT/ZTNA",
        snippet="ZTNA definition.",
        authority="confluence",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="ZTNA FAQ: ZTNA verifies user, device, and session posture before access.",
                type=ClaimType.HYPOTHESIS,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(source,), intent_label="simple_question"))

    assert "*Quick Answer*" in rendered
    assert "*What I found*" not in rendered
    assert "*Do this*" not in rendered
    assert "ZTNA verifies user, device, and session posture" in rendered


def test_renderer_resolution_update_is_short_ack():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Marked this thread as resolved. Send a new issue whenever you want me to start a fresh triage.",
                type=ClaimType.HYPOTHESIS,
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, intent_label="resolution_update"))

    assert rendered.startswith("*Resolved*")
    assert "*What I found*" not in rendered
    assert "*Do this*" not in rendered


def test_renderer_system_health_missing_record_is_clean():
    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.NEEDS_MORE_EVIDENCE),
            fallback_reason="no relevant source match",
            intent_label="device_health",
        )
    )

    assert "*Choose a device*" in rendered
    assert "Hostname or device name" in rendered
    assert "Confidence" not in rendered
    assert "source-backed" not in rendered


def test_renderer_ambiguous_access_is_short_and_direct():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="What access is lost: login, VPN, app, Wi-Fi, device compliance, or file/site access? Include the exact error or screenshot.",
                type=ClaimType.QUESTION,
                confidence=Confidence.NEEDS_MORE_EVIDENCE,
                allowed=True,
            ),
        ),
        confidence=Confidence.NEEDS_MORE_EVIDENCE,
    )

    rendered = render_slack_response(
        BotResponse(answer=answer, fallback_reason="ambiguous access target", intent_label="access_issue")
    )

    assert "*Access Issue*" in rendered
    assert "*Next check:*" in rendered
    assert "*Why:*" in rendered
    assert "What access is lost" in rendered
    assert "*Do this*" not in rendered
    assert "Sources" not in rendered


def test_renderer_fleet_system_health_uses_polo_style_layout():
    source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/42",
        snippet=(
            "Fleet host: NV-PF5NX157; status: online; platform: windows; OS: Windows 11; "
            "model: ThinkPad X1 Carbon Gen 13; uptime: 14 days; disk available: 90.5%; "
            "failing policies: 1; critical failing policies: 0; "
            "failing policy guidance: Edge is up to date: Update Microsoft Edge from Help > About.; "
            "vulnerable software: Microsoft Edge 148.0"
        ),
        freshness="2026-05-13T00:00:00Z",
        authority="FleetDM",
    )

    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(source,),
            intent_label="device_health",
        )
    )

    assert ":computer: *System Health - NV-PF5NX157*" in rendered
    assert "current Fleet picture" in rendered
    assert ":warning: *Warnings*" in rendered
    assert "Uptime is 14 days" in rendered
    assert "1 Fleet policy check is failing" in rendered
    assert ":white_check_mark: *Good News*" in rendered
    assert "Platform: Windows" in rendered
    assert ":clipboard: *Recommendations*" in rendered
    assert "Update Microsoft Edge" in rendered
    assert "<https://fleet.example/hosts/42|FleetDM device record>" in rendered
    assert "May 13, 2026 00:00 UTC" in rendered
    assert "> Reporting on *NV-PF5NX157 · ThinkPad X1 Carbon Gen 13* - Windows · Windows 11 · online" in rendered
    assert "Was this helpful" not in rendered
    assert "*Do this*" not in rendered
    assert "*What I found*" not in rendered


def test_renderer_fleet_user_devices_uses_choose_device_layout():
    source = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for cvalenti@nvidia.com",
        url="https://fleet.example/hosts/manage?query=cvalenti%40nvidia.com",
        snippet=(
            '{"lookup":"cvalenti@nvidia.com","count":2,"devices":['
            '{"hostname":"NV-PF5NX157","url":"https://fleet.example/hosts/42","status":"online","platform":"windows",'
            '"model":"ThinkPad X1 Carbon Gen 13","serial":"PF5NX157","os":"Windows 11","last_seen":"2026-05-13T23:43:48Z"},'
            '{"hostname":"C5GXMWVCK6","url":"https://fleet.example/hosts/43","status":"offline","platform":"darwin",'
            '"model":"Mac15,12","serial":"C5GXMWVCK6","os":"macOS 15","last_seen":"2026-05-13T23:40:00Z"}'
            ']}'
        ),
        authority="FleetDMUserDevices",
    )

    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(source,),
            intent_label="device_lookup",
        )
    )

    assert "*Choose a device*" in rendered
    assert "I found 2 Fleet devices for `cvalenti@nvidia.com`. Pick one and I'll check its health." in rendered
    assert "*Online devices*" in rendered
    assert "<https://fleet.example/hosts/42|NV-PF5NX157>" in rendered
    assert "*Last online:* 2026-05-13T23:43:48Z" in rendered
    assert "*Offline devices*" in rendered
    assert "Shown for context only" in rendered
    assert "<https://fleet.example/hosts/43|C5GXMWVCK6>" in rendered
    assert "*Platform:* Apple" in rendered
    assert "OS:*" not in rendered
    assert "FleetDM read-only host search" in rendered


def test_renderer_device_lookup_identity_missing_asks_for_username_cleanly():
    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(),
            intent_label="device_lookup",
            fallback_reason="identity mapping missing",
        )
    )

    assert "*Choose a device*" in rendered
    assert "username or email" in rendered
    assert "*Service Desk*" not in rendered


def test_renderer_active_issue_uses_polo_inspired_guided_layout():
    source = Source(
        id="src_1",
        title="Internal Camera Troubleshooting",
        url="https://confluence.nvidia.com/display/IT/Camera",
        snippet="Restart the camera device, check privacy settings, and run the Windows camera troubleshooter.",
        authority="confluence",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="The camera error points to a Windows camera stack or app-permission issue.",
                type=ClaimType.HYPOTHESIS,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
            Claim(
                claim="Restart the camera device in Device Manager, then check the Windows camera privacy toggle.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
            Claim(
                claim="Send the hostname and whether Teams, Zoom, or another video app is open.",
                type=ClaimType.QUESTION,
                confidence=Confidence.NEEDS_MORE_EVIDENCE,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(source,), intent_label="endpoint_peripheral"))

    assert "*Camera Troubleshooting*" in rendered
    assert "*Next check:*" in rendered
    assert "*Try this:*" in rendered
    assert "*Why:*" in rendered
    assert "*Escalate if:*" in rendered
    assert ":large_green_circle:" not in rendered
    assert "*Do this*" not in rendered
    assert "*Recommended Steps*" not in rendered
    assert "Here are the concrete next steps" not in rendered
    assert "Send the hostname" in rendered
    assert "*Internal source*" not in rendered
    assert "*Internal sources*" not in rendered
    assert "https://confluence" not in rendered
    assert SECTION_DIVIDER not in rendered
    assert len(rendered) < 1000
    assert "Was this helpful" not in rendered
    assert "Confidence" not in rendered
    assert "validation gate" not in rendered.lower()


def test_renderer_fleet_system_health_keeps_troubleshooting_open_when_clean():
    source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/42",
        snippet=(
            "Fleet host: NV-PF5NX157; status: online; platform: windows; OS: Windows 11; "
            "model: ThinkPad X1 Carbon Gen 13; disk available: 90%; "
            "failing policies: 0; critical failing policies: 0"
        ),
        freshness="2026-05-13T00:00:00Z",
        authority="FleetDM",
    )

    rendered = render_slack_response(
        BotResponse(
            answer=StructuredAnswer(confidence=Confidence.MEDIUM),
            sources=(source,),
            intent_label="device_health",
        )
    )

    assert "If there is a symptom, send it next" in rendered
    assert "I will keep going with this same device" in rendered
    assert "No immediate Fleet-backed action" not in rendered
    assert "Continue normal troubleshooting" not in rendered


def test_renderer_performance_issue_uses_guided_layout():
    source = Source(
        id="src_1",
        title="Internal Endpoint Performance Runbook",
        url="https://confluence.nvidia.com/display/IT/Endpoint+Performance",
        snippet="Check top CPU processes, memory pressure, disk space, uptime, and thermal state.",
        authority="confluence",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="This lines up with process or resource pressure before treating it as hardware failure.",
                type=ClaimType.HYPOTHESIS,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
            Claim(
                claim="Check top CPU processes, memory pressure, disk space, uptime, and thermal state.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(source,), intent_label="endpoint_performance"))

    assert "*Performance Check*" in rendered
    assert "*Next check:*" in rendered
    assert "*Try this:*" in rendered
    assert "*Why:*" in rendered
    assert "*Escalate if:*" in rendered
    assert "*Do this*" not in rendered
    assert "*Recommended Steps*" not in rendered
    assert "endpoint health and performance guidance" not in rendered
    assert "*Internal source*" not in rendered
    assert SECTION_DIVIDER not in rendered


def test_renderer_network_issue_uses_diagnostic_title():
    source = Source(
        id="src_1",
        title="Internal GlobalProtect VPN Runbook",
        url="https://confluence.nvidia.com/display/IT/GlobalProtect",
        snippet="Check VPN tunnel state, default route, DNS servers, and recent disconnect timing.",
        authority="confluence",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="This lines up with VPN tunnel, route, or DNS state as the first thing to verify.",
                type=ClaimType.HYPOTHESIS,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
            Claim(
                claim="Confirm VPN state, default route, DNS servers, and recent disconnect timing.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(source,), intent_label="network_access"))

    assert "*GlobalProtect VPN Diagnostics*" in rendered
    assert "network guidance" not in rendered
    assert "*Next check:*" in rendered
    assert "*Try this:*" in rendered
    assert "*Why:*" in rendered
    assert "*Do this*" not in rendered
    assert "*Recommended Steps*" not in rendered
    assert "*Internal source*" not in rendered
    assert SECTION_DIVIDER not in rendered


def test_renderer_app_notification_issue_uses_guided_layout():
    source = Source(
        id="src_1",
        title="Internal Outlook Notification Runbook",
        url="https://confluence.nvidia.com/display/IT/Outlook+Notifications",
        snippet="Check Outlook notification settings, macOS notification permission, Focus mode, and alert sound volume.",
        authority="confluence",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="This lines up with app notification settings, alert volume, output device, or OS notification permission.",
                type=ClaimType.HYPOTHESIS,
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
    )

    rendered = render_slack_response(BotResponse(answer=answer, sources=(source,), intent_label="app_notification"))

    assert "*Notification Check*" in rendered
    assert "app and OS notification paths" not in rendered
    assert "*Next check:*" in rendered
    assert "*Try this:*" in rendered
    assert "*Why:*" in rendered
    assert "*Escalate if:*" in rendered
    assert ":large_green_circle:" not in rendered
    assert "*Do this*" not in rendered
    assert "*Internal source*" not in rendered
    assert "*Internal sources*" not in rendered
    assert "https://confluence" not in rendered
    assert SECTION_DIVIDER not in rendered
