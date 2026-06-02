import pytest

from ralph.llm import ExtractiveAnswerGenerator, FallbackAnswerGenerator, InternalLLMAnswerGenerator
from ralph.models import ClaimType, Confidence, Source


@pytest.mark.asyncio
async def test_extractive_answer_generator_uses_only_cited_sources():
    source = Source(
        id="src_1",
        title="Password KB",
        url="https://docs.example/password",
        snippet="If the account is locked after password reset, wait five minutes and re-authenticate.",
        owner_team="IAM",
    )

    answer = await ExtractiveAnswerGenerator().generate("account locked", (source,))

    assert answer.confidence == Confidence.MEDIUM
    assert answer.claims[0].type == ClaimType.RECOMMENDED_STEP
    assert answer.claims[0].source_ids == ("src_1",)
    assert "wait five minutes" in answer.claims[0].claim
    assert "Relevant documented guidance" not in answer.claims[0].claim
    assert "Use the linked guidance" not in answer.claims[0].claim


@pytest.mark.asyncio
async def test_fallback_answer_generator_uses_extractive_when_llm_missing():
    source = Source(
        id="src_1",
        title="Password KB",
        url="https://docs.example/password",
        snippet="Reset password using the documented portal.",
    )
    generator = FallbackAnswerGenerator(
        InternalLLMAnswerGenerator(gateway_url="", api_token=""),
        ExtractiveAnswerGenerator(),
    )

    answer = await generator.generate("account locked", (source,))

    assert answer.claims[0].source_ids == ("src_1",)


@pytest.mark.asyncio
async def test_extractive_answer_generator_asks_for_details_on_vague_access():
    source = Source(
        id="src_1",
        title="GlobalProtect Runbook",
        url="https://docs.example/globalprotect",
        snippet="Restart PanGPS when GlobalProtect is not connected.",
    )

    answer = await ExtractiveAnswerGenerator().generate("Users Mac laptop lost access", (source,))

    assert answer.confidence == Confidence.NEEDS_MORE_EVIDENCE
    assert answer.claims[0].type == ClaimType.QUESTION
    assert "What access is lost" in answer.claims[0].claim
    assert not answer.claims[0].source_ids


@pytest.mark.asyncio
async def test_extractive_boot_answer_uses_internal_runbook_not_raw_external_url():
    source = Source(
        id="src_1",
        title="Internal - Troubleshooting Windows 10 Boot Issues",
        url="https://confluence.nvidia.com/display/IT/Windows+Boot",
        snippet=(
            "External site: https://www.groovypost.com/howto/fix-windows-10-wont-boot-startup-repair-bootrec/ "
            "This will restart the machine and enable starting in safe mode for further troubleshooting."
        ),
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("Users windows system won't turn on or boot", (source,))

    claim = answer.claims[0].claim
    assert "https://" not in claim
    assert "External site" not in claim
    assert "Troubleshooting Windows 10 Boot Issues" in claim
    assert "startup repair / safe mode path" in claim


@pytest.mark.asyncio
async def test_extractive_camera_answer_turns_source_into_clear_action():
    source = Source(
        id="src_1",
        title="Internal Camera Troubleshooting",
        url="https://confluence.nvidia.com/display/IT/Camera",
        snippet="For camera errors, check privacy permissions, reset the camera in Device Manager, and run the Windows camera troubleshooter.",
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("Camera is not working with error 0xA00F429F", (source,))

    claim = answer.claims[0].claim
    assert answer.claims[0].source_ids == ("src_1",)
    assert "permission" in claim
    assert "hardware failure" in claim
    assert answer.claims[1].source_ids == ("src_1",)
    assert "privacy permission" in answer.claims[1].claim
    assert "Device Manager" in answer.claims[1].claim
    assert answer.claims[-1].type == ClaimType.QUESTION


@pytest.mark.asyncio
async def test_extractive_display_answer_does_not_dump_source_summary():
    source = Source(
        id="src_1",
        title="NVIDIA-HCL SRO Site Support Runbook V1.1",
        url="https://confluence.nvidia.com/display/IT/SRO",
        snippet=(
            "This article contains general overview about Major Incident Management process, "
            "Internal - Service Desk Major Incident Management Process - KB0020201 # Boot Issues "
            "(Blue Screen, Black Screen, Crashing)."
        ),
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("Why am I experience a flickering black screen?", (source,))
    rendered_claims = " ".join(claim.claim for claim in answer.claims)

    assert "This article contains" not in rendered_claims
    assert "Major Incident Management" not in rendered_claims
    assert any(claim.type == ClaimType.QUESTION for claim in answer.claims)
    assert "Which display is affected" in rendered_claims


@pytest.mark.asyncio
async def test_extractive_performance_answer_turns_source_into_clear_action():
    source = Source(
        id="src_1",
        title="Internal Endpoint Performance Runbook",
        url="https://confluence.nvidia.com/display/IT/Endpoint+Performance",
        snippet="For CPU spikes, check top processes, memory pressure, disk space, uptime, and thermal sensors.",
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("why my laptop used a lot of CPU for the last 10 mins?", (source,))

    assert answer.claims[0].type == ClaimType.HYPOTHESIS
    assert answer.claims[0].source_ids == ("src_1",)
    assert "resource pressure" in answer.claims[0].claim
    assert answer.claims[1].type == ClaimType.RECOMMENDED_STEP
    assert "top CPU processes" in answer.claims[1].claim
    assert "memory pressure" in answer.claims[1].claim
    assert answer.claims[-1].type == ClaimType.QUESTION


@pytest.mark.asyncio
async def test_extractive_network_answer_turns_source_into_clear_action():
    source = Source(
        id="src_1",
        title="Internal GlobalProtect VPN Runbook",
        url="https://confluence.nvidia.com/display/IT/GlobalProtect",
        snippet="Check VPN tunnel state, default route, DNS servers, and recent disconnect timing.",
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("why can I not connect to other systems on my local network?", (source,))

    assert "VPN tunnel" in answer.claims[0].claim
    assert "default route" in answer.claims[1].claim
    assert "DNS servers" in answer.claims[1].claim


@pytest.mark.asyncio
async def test_extractive_app_notification_answer_turns_source_into_clear_action():
    source = Source(
        id="src_1",
        title="Internal Outlook Notification Runbook",
        url="https://confluence.nvidia.com/display/IT/Outlook+Notifications",
        snippet="Check Outlook notification settings, macOS notification permission, Focus mode, alert sound volume, and output device.",
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("Outlook stopped producing sounds for notifications", (source,))

    assert answer.confidence == Confidence.NEEDS_MORE_EVIDENCE
    assert answer.claims[0].type == ClaimType.QUESTION
    assert answer.claims[0].claim == "Which platform is affected: Mac or Windows?"


@pytest.mark.asyncio
async def test_extractive_app_notification_answer_turns_mac_source_into_clear_action():
    source = Source(
        id="src_1",
        title="Internal Outlook Notification Runbook",
        url="https://confluence.nvidia.com/display/IT/Outlook+Notifications",
        snippet="Check Outlook notification settings, macOS notification permission, Focus mode, alert sound volume, and output device.",
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("Outlook stopped producing sounds for notifications on Mac", (source,))

    assert "notification settings" in answer.claims[0].claim
    assert "Microsoft Outlook" in answer.claims[1].claim
    assert "Focus/DND" in answer.claims[1].claim
    assert "On Mac" in answer.claims[1].claim
    assert answer.claims[-1].type == ClaimType.QUESTION
    assert "If it is still silent" in answer.claims[-1].claim


@pytest.mark.asyncio
async def test_extractive_app_notification_answer_dedupes_repeated_steps():
    source_1 = Source(
        id="src_1",
        title="Internal Outlook Notification Runbook",
        url="https://confluence.nvidia.com/display/IT/Outlook+Notifications",
        snippet="Check Outlook notification settings, macOS notification permission, Focus mode, alert sound volume, and output device.",
        authority="confluence",
    )
    source_2 = Source(
        id="src_2",
        title="Internal Outlook Alerts KB",
        url="https://confluence.nvidia.com/display/IT/Outlook+Alerts",
        snippet="Check Outlook notification settings, macOS notification permission, Focus mode, alert sound volume, and output device.",
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("Outlook stopped producing sounds for notifications on Mac", (source_1, source_2))

    steps = [claim for claim in answer.claims if claim.type == ClaimType.RECOMMENDED_STEP]
    assert len(steps) == 1
    assert steps[0].source_ids == ("src_1",)


@pytest.mark.asyncio
async def test_extractive_answer_skips_external_sources_when_internal_source_exists():
    internal = Source(
        id="internal",
        title="Internal VPN Runbook",
        url="https://confluence.nvidia.com/display/IT/VPN",
        snippet="Refresh the internal VPN profile using the approved support workflow.",
        authority="confluence",
    )
    external = Source(
        id="external",
        title="Vendor VPN Reference",
        url="https://vendor.example/vpn",
        snippet="Reset the VPN client from the vendor console.",
        authority="web",
    )

    answer = await ExtractiveAnswerGenerator().generate("VPN login failing with error 403", (internal, external))

    assert [claim.source_ids for claim in answer.claims if claim.source_ids] == [("internal",)]
    assert "vendor" not in " ".join(claim.claim.lower() for claim in answer.claims)


@pytest.mark.asyncio
async def test_extractive_simple_question_returns_short_hypothesis_answer():
    source = Source(
        id="internal",
        title="ZTNA FAQ",
        url="https://confluence.nvidia.com/display/IT/ZTNA",
        snippet="ZTNA is the access model used to verify user, device, and session posture before allowing access to internal apps.",
        authority="confluence",
    )

    answer = await ExtractiveAnswerGenerator().generate("what is ZTNA?", (source,))

    assert answer.claims[0].type == ClaimType.HYPOTHESIS
    assert answer.claims[0].source_ids == ("internal",)
    assert "ZTNA FAQ" in answer.claims[0].claim
    assert "verify user, device, and session posture" in answer.claims[0].claim
