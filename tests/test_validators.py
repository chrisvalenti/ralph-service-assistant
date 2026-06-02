import pytest

from ralph.models import Claim, ClaimType, Confidence, Source, StructuredAnswer
from ralph.validators import (
    clarification_needed_reason,
    evidence_safety_gate,
    filter_supported_claims,
    intent_fit_gate,
    looks_ambiguous_access_issue,
    presentation_polish_gate,
    run_validation_gates,
    source_reputation_gate,
    safe_fallback,
    source_precedence_gate,
    tone_gate,
)


@pytest.mark.asyncio
async def test_evidence_gate_blocks_unsourced_remediation():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Restart the service.",
                type=ClaimType.RECOMMENDED_STEP,
                confidence=Confidence.HIGH,
                allowed=True,
            ),
        ),
        confidence=Confidence.HIGH,
    )

    result = await evidence_safety_gate(answer, ())

    assert not result.ok
    assert "recommended step lacks source IDs" in result.reasons


def test_filter_supported_claims_drops_missing_source_id():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Restart the service.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("missing",),
                allowed=True,
            ),
        )
    )
    source = Source(id="src_1", title="Runbook", url="https://docs.example/runbook", snippet="...")

    filtered = filter_supported_claims(answer, (source,))

    assert filtered.claims == ()


def test_filter_supported_claims_reorders_internal_sources_first():
    internal = Source(id="internal", title="Runbook", url="https://confluence.nvidia.com/runbook", snippet="Internal.")
    external = Source(id="external", title="Vendor", url="https://vendor.example/runbook", snippet="External.")
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Follow the documented guidance.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("external", "internal"),
                allowed=True,
            ),
        )
    )

    filtered = filter_supported_claims(answer, (external, internal))

    assert filtered.claims[0].source_ids == ("internal", "external")


def test_safe_fallback_contains_no_remediation_step():
    response = safe_fallback((), "no evidence")
    rendered_claims = [claim.claim for claim in response.answer.claims]

    assert any("affected system" in claim for claim in rendered_claims)
    assert not any("restart" in claim.lower() for claim in rendered_claims)


def test_ambiguous_access_needs_target_before_sources():
    assert looks_ambiguous_access_issue("Users Mac laptop lost access")
    assert clarification_needed_reason("Users Mac laptop lost access", "access_issue") == "ambiguous access target"
    assert not looks_ambiguous_access_issue("Users lost access to GlobalProtect with error 403")


def test_generic_vague_issue_needs_clarifying_detail():
    assert clarification_needed_reason("Laptop issue for user", "general_service_desk") == "insufficient ticket detail"
    assert clarification_needed_reason("Laptop will not boot after BIOS update", "endpoint_power_boot") is None
    assert clarification_needed_reason("Camera is not working with error 0xA00F429F", "endpoint_peripheral") is None
    assert clarification_needed_reason("what is ZTNA?", "simple_question") is None


@pytest.mark.asyncio
async def test_validation_runs_answer_judges():
    source = Source(id="src_1", title="Runbook", url="https://confluence.nvidia.com/display/IT/Runbook", snippet="Do the documented step.", authority="confluence")
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Do the documented step.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    gates = await run_validation_gates(answer, (source,), "user cannot log in after password reset")

    assert {gate.gate for gate in gates} == {
        "evidence_safety",
        "intent_fit",
        "source_precedence",
        "quality_consistency",
        "presentation_polish",
        "source_reputation",
        "source_hygiene",
        "simplicity",
        "tone",
    }


@pytest.mark.asyncio
async def test_source_reputation_gate_blocks_untrusted_external_sources():
    source = Source(
        id="src_1",
        title="Random boot blog",
        url="https://example.com/windows-boot",
        snippet="Windows startup repair guidance.",
        authority="web",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use startup repair.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    gate = await source_reputation_gate(answer, (source,))

    assert not gate.ok
    assert "untrusted external source" in gate.reasons[0]


@pytest.mark.asyncio
async def test_source_reputation_gate_allows_official_platform_docs():
    source = Source(
        id="src_1",
        title="Microsoft Support - Windows startup repair",
        url="https://support.microsoft.com/windows/startup-repair",
        snippet="Windows startup repair guidance.",
        authority="web",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use startup repair.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    gate = await source_reputation_gate(answer, (source,))

    assert gate.ok


@pytest.mark.asyncio
async def test_tone_gate_blocks_ai_style_uncertainty():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Maybe this has medium confidence.",
                type=ClaimType.QUESTION,
                allowed=True,
            ),
        )
    )

    gate = await tone_gate(answer)

    assert not gate.ok


@pytest.mark.asyncio
async def test_intent_fit_gate_blocks_fleet_health_for_boot_ticket():
    source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-DYBT2Z3",
        url="https://fleet.example/hosts/1",
        snippet="Fleet host: NV-DYBT2Z3; status: online; vulnerable software: Edge",
        authority="FleetDM",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Device is online in Fleet.",
                type=ClaimType.HYPOTHESIS,
                source_ids=("fleetdm_1",),
                allowed=True,
            ),
        )
    )

    gate = await intent_fit_gate(answer, (source,), "Users windows system won't turn on or boot")

    assert not gate.ok
    assert "boot/power ticket" in gate.reasons[0]


@pytest.mark.asyncio
async def test_presentation_polish_gate_blocks_raw_telemetry_dump():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="status: online; platform: windows; os: Windows; model: PC; disk: 76%; policies: 0; vulnerable: Edge",
                type=ClaimType.HYPOTHESIS,
                allowed=True,
            ),
        )
    )

    gate = await presentation_polish_gate(answer)

    assert not gate.ok


@pytest.mark.asyncio
async def test_presentation_polish_gate_blocks_raw_url_in_claim():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use https://vendor.example/runbook for the fix.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                allowed=True,
            ),
        )
    )

    gate = await presentation_polish_gate(answer)

    assert not gate.ok
    assert "raw URL" in gate.reasons[0]


@pytest.mark.asyncio
async def test_presentation_polish_gate_blocks_linked_guidance_placeholder():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use the linked guidance: Camera Troubleshooting - restart the device.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    gate = await presentation_polish_gate(answer)

    assert not gate.ok
    assert "claim hides the action behind linked guidance" in gate.reasons


@pytest.mark.asyncio
async def test_presentation_polish_gate_blocks_source_summary_blob():
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim=(
                    "NVIDIA-HCL SRO Site Support Runbook V1.1: This article contains general overview "
                    "about Major Incident Management process, Internal - Service Desk Major Incident Management Process."
                ),
                type=ClaimType.HYPOTHESIS,
                source_ids=("src_1",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    gate = await presentation_polish_gate(answer)

    assert not gate.ok
    assert "claim reads like a source summary instead of an answer" in gate.reasons


@pytest.mark.asyncio
async def test_source_precedence_gate_blocks_external_when_internal_source_exists():
    internal = Source(
        id="internal",
        title="Internal VPN Runbook",
        url="https://confluence.nvidia.com/display/IT/VPN",
        snippet="Internal VPN remediation.",
        authority="confluence",
    )
    external = Source(
        id="external",
        title="Vendor VPN Reference",
        url="https://vendor.example/vpn",
        snippet="Vendor VPN remediation.",
        authority="web",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use the vendor remediation.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("external",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        )
    )

    gate = await source_precedence_gate(answer, (external, internal))

    assert not gate.ok
    assert "internal source is available" in gate.reasons[0]


@pytest.mark.asyncio
async def test_source_precedence_gate_allows_medium_vendor_reference_when_no_internal_source_exists():
    external = Source(
        id="external",
        title="Vendor VPN Reference",
        url="https://vendor.example/vpn",
        snippet="Vendor VPN remediation.",
        authority="web",
    )
    answer = StructuredAnswer(
        claims=(
            Claim(
                claim="Use the vendor remediation.",
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=("external",),
                confidence=Confidence.MEDIUM,
                allowed=True,
            ),
        ),
        confidence=Confidence.MEDIUM,
    )

    gate = await source_precedence_gate(answer, (external,))

    assert gate.ok
