#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ralph.identity import IdentityMapper
from ralph.models import Claim, ClaimType, Confidence, SlackRequestContext, Source, StructuredAnswer
from ralph.pipeline import RalphPipeline
from ralph.renderer import render_slack_response
from ralph.security import redact_secrets
from ralph.validators import evidence_safety_gate


class FakeRetriever:
    async def search(self, query: str, glean_identity: str) -> tuple[Source, ...]:
        return (
            Source(
                id="src_1",
                title="Login Runbook",
                url="https://confluence.nvidia.com/display/IT/Login",
                snippet="For login failures after password reset, verify account lock status first.",
                owner_team="IAM",
                authority="confluence",
            ),
        )


class FakeGenerator:
    async def generate(self, ticket_text: str, sources: tuple[Source, ...]) -> StructuredAnswer:
        return StructuredAnswer(
            claims=(
                Claim(
                    claim="Verify account lock status using the documented IAM runbook.",
                    type=ClaimType.RECOMMENDED_STEP,
                    source_ids=("src_1",),
                    confidence=Confidence.HIGH,
                    allowed=True,
                ),
            ),
            confidence=Confidence.HIGH,
            escalation_owner="IAM",
        )


async def main() -> int:
    redacted = redact_secrets("INC123 token=xoxb-1234567890abcdef password=hunter222")
    assert "xoxb-" not in redacted.text
    assert "hunter222" not in redacted.text

    unsupported = StructuredAnswer(
        claims=(Claim(claim="Restart the service.", type=ClaimType.RECOMMENDED_STEP, allowed=True),),
        confidence=Confidence.HIGH,
    )
    gate = await evidence_safety_gate(unsupported, ())
    assert not gate.ok

    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        FakeRetriever(),
        FakeGenerator(),
    )
    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="C123",
            text="INC123 login failing after password reset with account lock error",
            response_mode="ephemeral",
        )
    )
    rendered = render_slack_response(response)
    assert response.fallback_reason is None
    assert "Verify account lock status" in rendered
    assert "https://confluence.nvidia.com/display/IT/Login" not in rendered

    secret_response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="C123",
            text="INC123 login failing token=supersecret12345",
            response_mode="ephemeral",
        )
    )
    assert secret_response.fallback_reason == "secret-like input detected"

    print("manual core checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
