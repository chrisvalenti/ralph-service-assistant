import pytest
import getpass

from ralph.identity import IdentityMapper
from ralph.models import Claim, ClaimType, Confidence, SlackRequestContext, Source, StructuredAnswer
from ralph.pipeline import RalphPipeline
from ralph.conversation import ConversationMemory
from ralph.context_budget import SourceBudget


class FakeRetriever:
    def __init__(self, sources):
        self.sources = sources
        self.called = False

    async def search(self, query, glean_identity):
        self.called = True
        self.query = query
        self.glean_identity = glean_identity
        return self.sources


class FollowupDeviceLookupRetriever:
    def __init__(self):
        self.queries = []

    async def search(self, query, glean_identity):
        self.queries.append(query)
        if query.lower().startswith("devices for cvalenti"):
            return (
                Source(
                    id="fleetdm_user_devices_1",
                    title="Fleet devices for cvalenti@nvidia.com",
                    url="https://fleet.example/hosts/manage?query=cvalenti",
                    snippet='{"lookup":"cvalenti@nvidia.com","count":1,"devices":[{"hostname":"NV-PF5NX157","status":"online","platform":"windows","model":"ThinkPad X1","serial":"PF5NX157","last_seen":"now"}]}',
                    authority="FleetDMUserDevices",
                ),
            )
        return ()


class DisplayDeviceHealthRetriever:
    def __init__(self):
        self.queries = []

    async def search(self, query, glean_identity):
        self.queries.append(query)
        if "nv-pf5nx157" in query.lower():
            return (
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
            )
        return (
            Source(
                id="src_1",
                title="Internal - Dell Laptop Display Issues",
                url="https://confluence.example/display",
                snippet="Troubleshoot external monitor flicker by checking dock, cable, refresh rate, and driver state.",
                authority="confluence",
            ),
        )


class DeviceSelectionRetriever:
    def __init__(self):
        self.queries = []

    async def search(self, query, glean_identity):
        self.queries.append(query)
        lowered = query.lower()
        if "fleet host id 13379" in lowered:
            return (
                Source(
                    id="fleetdm_1",
                    title="Fleet device health - X4LPJQ6DRX",
                    url="https://fleet.example/hosts/13379",
                    snippet="Fleet host: X4LPJQ6DRX; status: offline; platform: darwin; OS: macOS; model: MacBookPro18,1; failing policies: 0; critical failing policies: 0",
                    authority="FleetDM",
                ),
            )
        if "c5gxmwvck6" in lowered or "fleet host id 43" in lowered:
            return (
                Source(
                    id="fleetdm_c5",
                    title="Fleet device health - C5GXMWVCK6",
                    url="https://fleet.example/hosts/43",
                    snippet="Fleet host: C5GXMWVCK6; status: online; platform: darwin; OS: macOS 26.5; model: Mac15,12; failing policies: 0; critical failing policies: 0",
                    authority="FleetDM",
                ),
            )
        if "what are my systems" in lowered or "my systems" in lowered:
            return (
                Source(
                    id="fleetdm_user_devices_cvalenti",
                    title="Fleet devices for cvalenti@nvidia.com",
                    url="https://fleet.example/hosts/manage?query=cvalenti%40nvidia.com",
                    snippet=(
                        '{"lookup":"cvalenti@nvidia.com","count":2,"devices":['
                        '{"hostname":"C5GXMWVCK6","url":"https://fleet.example/hosts/43","status":"online","platform":"apple","model":"Mac15,12","serial":"C5GXMWVCK6","last_seen":"2026-06-02T17:21:04Z"},'
                        '{"hostname":"omni-lsn-eczfg","url":"https://fleet.example/hosts/44","status":"online","platform":"ubuntu","model":"m8i.xlarge","serial":"ec28247f-35d8-a91c-1137-0de7ca887940","last_seen":"2026-06-02T17:21:08Z"}'
                        "]}"
                    ),
                    authority="FleetDMUserDevices",
                ),
            )
        if "check the health of my device" in lowered:
            return (
                Source(
                    id="fleetdm_user_devices_1",
                    title="Fleet devices for rudys@nvidia.com",
                    url="https://fleet.example/hosts/manage?query=rudys%40nvidia.com",
                    snippet=(
                        '{"lookup":"rudys@nvidia.com","count":2,"devices":['
                        '{"hostname":"nvdif6xtcybkuf8","url":"https://fleet.example/hosts/13378","status":"online","platform":"windows","model":"m7i.xlarge","serial":"ec238f78-08be-a4d1-edb2-155bba3f0c71","last_seen":"2026-05-19T19:21:35Z"},'
                        '{"hostname":"X4LPJQ6DRX","url":"https://fleet.example/hosts/13379","status":"offline","platform":"darwin","model":"MacBookPro18,1","serial":"X4LPJQ6DRX","last_seen":"2026-05-19T19:12:56Z"}'
                        "]}"
                    ),
                    authority="FleetDMUserDevices",
                ),
            )
        if "devices for apple" in lowered:
            raise AssertionError("Apple selection must not become a global Fleet user/device search")
        return ()


class FakeGenerator:
    def __init__(self, answer):
        self.answer = answer

    async def generate(self, ticket_text, sources):
        return self.answer


class RecordingGenerator:
    def __init__(self):
        self.calls = []

    async def generate(self, ticket_text, sources):
        self.calls.append((ticket_text, sources))
        return StructuredAnswer(
            claims=(
                Claim(
                    claim="Use the source-backed login runbook for the next diagnostic step.",
                    type=ClaimType.RECOMMENDED_STEP,
                    source_ids=(sources[0].id,),
                    confidence=Confidence.MEDIUM,
                    allowed=True,
                ),
            ),
            confidence=Confidence.MEDIUM,
        )


class FailingGenerator:
    def __init__(self):
        self.called = False

    async def generate(self, ticket_text, sources):
        self.called = True
        raise AssertionError("answer generator should not be called")


class FakeLearningRecorder:
    def __init__(self):
        self.records = []

    def record(self, logger, **kwargs):
        self.records.append(kwargs)


class SlackIdentityClient:
    def __init__(self, emails):
        self.emails = emails

    async def users_info(self, user):
        return {
            "ok": True,
            "user": {
                "id": user,
                "profile": {
                    "email": self.emails.get(user, ""),
                    "real_name": self.emails.get(user, user),
                },
                "name": user.lower(),
            },
        }


@pytest.mark.asyncio
async def test_pipeline_returns_supported_answer():
    source = Source(
        id="src_1",
        title="Login Runbook",
        url="https://confluence.nvidia.com/display/IT/Login",
        snippet="For login failures after password reset, verify account lock status first.",
        owner_team="IAM",
        authority="confluence",
    )
    answer = StructuredAnswer(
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
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        FakeRetriever((source,)),
        FakeGenerator(answer),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="C123",
            text="INC123 login failing after password reset with account lock error",
            response_mode="ephemeral",
        )
    )

    assert response.fallback_reason is None
    assert response.answer.claims[0].source_ids == ("src_1",)


@pytest.mark.asyncio
async def test_pipeline_blocks_secret_like_input():
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        FakeRetriever(()),
        FakeGenerator(StructuredAnswer()),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="C123",
            text="INC123 login failing token=supersecret12345",
            response_mode="ephemeral",
        )
    )

    assert response.fallback_reason == "secret-like input detected"


@pytest.mark.asyncio
async def test_pipeline_falls_back_when_identity_missing():
    pipeline = RalphPipeline(
        IdentityMapper({}),
        FakeRetriever(()),
        FakeGenerator(StructuredAnswer()),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U404",
            channel_id="C123",
            text="INC123 login failing after password reset with account lock error",
            response_mode="ephemeral",
        )
    )

    assert response.fallback_reason == "identity mapping missing"
    assert "Admin setup needed" in response.answer.source_gaps[0]


@pytest.mark.asyncio
async def test_pipeline_uses_conversation_context_for_followup_details():
    source = Source(
        id="src_1",
        title="Login Runbook",
        url="https://confluence.nvidia.com/display/IT/Login",
        snippet="For login failures after password reset, verify account lock status first.",
        authority="confluence",
    )
    retriever = FakeRetriever((source,))
    answer = StructuredAnswer(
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
    )
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        retriever,
        FakeGenerator(answer),
        conversation_memory=ConversationMemory(),
    )

    first = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="after reset",
            response_mode="dm",
            thread_ts="111.222",
        )
    )
    second = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Error says account locked and affects one user",
            response_mode="dm",
            thread_ts="111.222",
        )
    )

    assert first.fallback_reason == "insufficient ticket detail"
    assert second.fallback_reason is None
    assert "after reset" in retriever.query
    assert "Error says account locked" in retriever.query


@pytest.mark.asyncio
async def test_pipeline_falls_back_when_sources_are_not_relevant():
    noisy_source = Source(
        id="src_1",
        title="SK Test SW - PSIRT Bug",
        url="https://bugs.example/1",
        snippet="Internal bug metadata unrelated to Windows boot triage.",
    )
    learning = FakeLearningRecorder()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        FakeRetriever((noisy_source,)),
        FakeGenerator(StructuredAnswer()),
        learning_recorder=learning,
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="C123",
            text="Users windows system won't turn on or boot",
            response_mode="ephemeral",
        )
    )

    assert response.fallback_reason == "no relevant source match"
    assert "power signs" in response.answer.claims[0].claim
    assert learning.records[0]["intent_label"] == "endpoint_power_boot"
    assert learning.records[0]["outcome"] == "no relevant source match"


@pytest.mark.asyncio
async def test_pipeline_asks_before_retrieval_for_ambiguous_access_issue():
    retriever = FakeRetriever(
        (
            Source(
                id="src_1",
                title="GlobalProtect Runbook",
                url="https://docs.example/globalprotect",
                snippet="Restart PanGPS when GlobalProtect is not connected.",
            ),
        )
    )
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        retriever,
        FakeGenerator(
            StructuredAnswer(
                claims=(
                    Claim(
                        claim="Restart PanGPS.",
                        type=ClaimType.RECOMMENDED_STEP,
                        source_ids=("src_1",),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                )
            )
        ),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Users Mac laptop lost access",
            response_mode="dm",
        )
    )

    assert response.fallback_reason == "ambiguous access target"
    assert response.intent_label == "access_issue"
    assert "What access is lost" in response.answer.claims[0].claim
    assert not retriever.called


@pytest.mark.asyncio
async def test_pipeline_does_not_let_prior_device_health_context_hijack_boot_ticket():
    fleet_source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-DYBT2Z3",
        url="https://fleet.example/hosts/1",
        snippet="Fleet host: NV-DYBT2Z3; status: online; vulnerable software: Microsoft Edge",
        authority="FleetDM",
    )
    retriever = FakeRetriever((fleet_source,))
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        retriever,
        FakeGenerator(StructuredAnswer()),
        conversation_memory=ConversationMemory(),
    )

    first = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="System Health - NV-DYBT2Z3",
            response_mode="dm",
            thread_ts="111.222",
        )
    )
    second = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Users windows system won't turn on or boot",
            response_mode="dm",
            thread_ts="111.222",
        )
    )

    assert first.intent_label == "device_health"
    assert second.intent_label == "endpoint_power_boot"
    assert second.fallback_reason == "no relevant source match"
    assert "NV-DYBT2Z3" not in retriever.query


@pytest.mark.asyncio
async def test_pipeline_turns_username_followup_in_device_thread_into_device_lookup():
    retriever = FollowupDeviceLookupRetriever()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "cvalenti@nvidia.com"}),
        retriever,
        FailingGenerator(),
        conversation_memory=ConversationMemory(),
    )

    first = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Why am I experiencing a flickering black screen?",
            response_mode="dm",
            thread_ts="111.222",
        )
    )
    second = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="external monitor",
            response_mode="dm",
            thread_ts="111.222",
        )
    )
    third = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="cvalenti",
            response_mode="dm",
            thread_ts="111.222",
        )
    )

    assert first.intent_label == "endpoint_peripheral"
    assert second.intent_label == "endpoint_peripheral"
    assert third.intent_label == "device_lookup"
    assert third.sources[0].authority == "FleetDMUserDevices"
    assert any(query.lower().startswith("devices for cvalenti") for query in retriever.queries)


@pytest.mark.asyncio
async def test_pipeline_preserves_display_issue_context_when_hostname_selected():
    retriever = DisplayDeviceHealthRetriever()
    generator = RecordingGenerator()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "cvalenti@nvidia.com"}),
        retriever,
        generator,
        conversation_memory=ConversationMemory(),
    )

    first = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="Why am I experiencing a flickering black screen?",
            response_mode="dm",
            thread_ts="111.222",
        )
    )
    second = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="external monitor",
            response_mode="dm",
            thread_ts="111.222",
        )
    )
    third = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="NV-PF5NX157",
            response_mode="dm",
            thread_ts="111.222",
        )
    )

    assert first.intent_label == "endpoint_peripheral"
    assert second.intent_label == "endpoint_peripheral"
    assert third.intent_label == "endpoint_peripheral"
    assert third.sources[0].authority == "FleetDM"
    assert "flickering black screen" in third.context_text
    assert "external monitor" in third.context_text
    assert "NV-PF5NX157" in third.context_text
    assert len(generator.calls) == 1


@pytest.mark.asyncio
async def test_pipeline_resolution_update_clears_thread_context():
    source = Source(
        id="src_1",
        title="Login Runbook",
        url="https://confluence.nvidia.com/display/IT/Login",
        snippet="For login failures after password reset, verify account lock status first.",
        authority="confluence",
    )
    retriever = FakeRetriever((source,))
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        retriever,
        FakeGenerator(
            StructuredAnswer(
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
            )
        ),
        conversation_memory=ConversationMemory(),
    )
    base = dict(user_id="U123", channel_id="D123", response_mode="dm", thread_ts="111.222")

    await pipeline.run(SlackRequestContext(text="login issue after password reset", **base))
    resolved = await pipeline.run(SlackRequestContext(text="that worked", **base))
    followup = await pipeline.run(SlackRequestContext(text="error says account locked", **base))

    assert resolved.intent_label == "resolution_update"
    assert "resolved" in resolved.answer.claims[0].claim.lower()
    assert "login issue after password reset" not in retriever.query
    assert "error says account locked" in retriever.query
    assert followup.fallback_reason is None


@pytest.mark.asyncio
async def test_pipeline_short_circuits_fleet_health_without_answer_generator():
    fleet_source = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/42",
        snippet="Fleet host: NV-PF5NX157; status: online; platform: windows; OS: Windows 11 Enterprise; model: ThinkPad X1 Carbon; disk available: 76%; failing policies: 0; critical failing policies: 0",
        authority="FleetDM",
    )
    generator = FailingGenerator()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        FakeRetriever((fleet_source,)),
        generator,
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="System Health - NV-PF5NX157",
            response_mode="dm",
        )
    )

    assert response.fallback_reason is None
    assert response.intent_label == "device_health"
    assert response.sources == (fleet_source,)
    assert not generator.called


@pytest.mark.asyncio
async def test_pipeline_routes_requester_current_device_issue_to_device_picker():
    fleet_devices = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for cvalenti@nvidia.com",
        url="https://fleet.example/hosts/manage?query=cvalenti%40nvidia.com",
        snippet='{"lookup":"cvalenti@nvidia.com","count":2,"devices":[{"hostname":"NV-PF5NX157","status":"online","platform":"windows","model":"ThinkPad","serial":"PF5NX157"},{"hostname":"C5GXMWVCK6","status":"offline","platform":"darwin","model":"Mac15,12","serial":"C5GXMWVCK6"}]}',
        authority="FleetDMUserDevices",
    )
    generator = FailingGenerator()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "cvalenti@nvidia.com"}),
        FakeRetriever((fleet_devices,)),
        generator,
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="my laptop is overheating",
            response_mode="dm",
        )
    )

    assert response.intent_label == "device_lookup"
    assert response.sources == (fleet_devices,)
    assert not generator.called


@pytest.mark.asyncio
async def test_pipeline_resolves_platform_followup_against_prior_device_choices():
    retriever = DeviceSelectionRetriever()
    pipeline = RalphPipeline(
        IdentityMapper({"URUDY": "rudys@nvidia.com"}),
        retriever,
        FailingGenerator(),
        conversation_memory=ConversationMemory(),
    )
    base = dict(user_id="URUDY", channel_id="C123", response_mode="thread", thread_ts="1700000000.000100")

    first = await pipeline.run(SlackRequestContext(text="Check the health of my device", **base))
    second = await pipeline.run(SlackRequestContext(text="Apple", **base))

    assert first.intent_label == "device_lookup"
    assert second.intent_label == "device_health"
    assert second.sources[0].title == "Fleet device health - X4LPJQ6DRX"
    assert "fleet host id 13379" in retriever.queries[-1].lower()
    assert all("devices for apple" not in query.lower() for query in retriever.queries)


@pytest.mark.asyncio
async def test_pipeline_routes_fleet_host_url_to_device_health():
    retriever = DeviceSelectionRetriever()
    pipeline = RalphPipeline(
        IdentityMapper({"URUDY": "rudys@nvidia.com"}),
        retriever,
        FailingGenerator(),
        conversation_memory=ConversationMemory(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="URUDY",
            channel_id="C123",
            text="https://fleet.example.com/hosts/13379",
            response_mode="thread",
            thread_ts="1700000000.000100",
        )
    )

    assert response.intent_label == "device_health"
    assert response.sources[0].title == "Fleet device health - X4LPJQ6DRX"
    assert retriever.queries[-1] == "System Health - Fleet host id 13379"


@pytest.mark.asyncio
async def test_pipeline_routes_serial_style_hostname_to_device_health():
    retriever = DeviceSelectionRetriever()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "cvalenti@nvidia.com"}),
        retriever,
        FailingGenerator(),
        conversation_memory=ConversationMemory(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="C123",
            text="what is my system health for C5GXMWVCK6",
            response_mode="thread",
            thread_ts="1700000000.000100",
        )
    )

    assert response.intent_label == "device_health"
    assert response.sources[0].title == "Fleet device health - C5GXMWVCK6"
    assert "c5gxmwvck6" in retriever.queries[-1].lower()


@pytest.mark.asyncio
async def test_pipeline_resolves_slack_linked_hostname_against_prior_device_choices():
    retriever = DeviceSelectionRetriever()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "cvalenti@nvidia.com"}),
        retriever,
        FailingGenerator(),
        conversation_memory=ConversationMemory(),
    )
    base = dict(user_id="U123", channel_id="C123", response_mode="thread", thread_ts="1700000000.000100")

    first = await pipeline.run(SlackRequestContext(text="what are my systems", **base))
    second = await pipeline.run(SlackRequestContext(text="<https://fleet.example/hosts/43|C5GXMWVCK6>", **base))

    assert first.intent_label == "device_lookup"
    assert second.intent_label == "device_health"
    assert second.sources[0].title == "Fleet device health - C5GXMWVCK6"
    assert "fleet host id 43" in retriever.queries[-1].lower()


@pytest.mark.asyncio
async def test_pipeline_resolves_copied_device_block_against_prior_device_choices():
    retriever = DeviceSelectionRetriever()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "cvalenti@nvidia.com"}),
        retriever,
        FailingGenerator(),
        conversation_memory=ConversationMemory(),
    )
    base = dict(user_id="U123", channel_id="C123", response_mode="thread", thread_ts="1700000000.000100")

    await pipeline.run(SlackRequestContext(text="what are my systems", **base))
    response = await pipeline.run(
        SlackRequestContext(
            text=(
                "C5GXMWVCK6\n"
                "Platform: Apple\n"
                "Model: Mac15,12\n"
                "Serial: C5GXMWVCK6\n"
                "Last online: 2026-06-02T17:22:07Z"
            ),
            **base,
        )
    )

    assert response.intent_label == "device_health"
    assert response.sources[0].title == "Fleet device health - C5GXMWVCK6"
    assert "fleet host id 43" in retriever.queries[-1].lower()


@pytest.mark.asyncio
async def test_pipeline_answers_greeting_without_generic_ticket_fallback():
    retriever = FakeRetriever(())
    generator = FailingGenerator()
    pipeline = RalphPipeline(
        IdentityMapper({"URUDY": "rudys@nvidia.com"}),
        retriever,
        generator,
        conversation_memory=ConversationMemory(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="URUDY",
            channel_id="C123",
            text="hi",
            response_mode="thread",
            thread_ts="1700000000.000100",
        )
    )

    assert response.intent_label == "simple_question"
    assert response.fallback_reason is None
    assert "I’m here" in response.answer.claims[0].claim
    assert not retriever.called
    assert not generator.called


@pytest.mark.asyncio
async def test_pipeline_answers_bot_identity_without_retrieval():
    retriever = FakeRetriever(())
    generator = FailingGenerator()
    pipeline = RalphPipeline(
        IdentityMapper({"URUDY": "rudys@nvidia.com"}),
        retriever,
        generator,
        conversation_memory=ConversationMemory(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="URUDY",
            channel_id="C123",
            text="who is your maker?",
            response_mode="thread",
            thread_ts="1700000000.000100",
        )
    )

    assert response.intent_label == "simple_question"
    assert response.fallback_reason is None
    assert "internal support copilot" in response.answer.claims[0].claim
    assert not retriever.called
    assert not generator.called


@pytest.mark.asyncio
async def test_pipeline_check_my_system_resolves_requester_from_slack_profile():
    fleet_devices = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for rudys@nvidia.com",
        url="https://fleet.example/hosts/manage?query=rudys%40nvidia.com",
        snippet='{"lookup":"rudys@nvidia.com","count":1,"devices":[{"hostname":"NV-RUDYS01","status":"online","platform":"windows","model":"ThinkPad","serial":"RUDYS01"}]}',
        authority="FleetDMUserDevices",
    )
    retriever = FakeRetriever((fleet_devices,))
    pipeline = RalphPipeline(
        IdentityMapper({}),
        retriever,
        FailingGenerator(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="URUDY",
            channel_id="D123",
            text="Check my system",
            response_mode="dm",
        ),
        slack_client=SlackIdentityClient({"URUDY": "rudys@nvidia.com"}),
    )

    assert response.intent_label == "device_lookup"
    assert response.sources == (fleet_devices,)
    assert retriever.glean_identity == "rudys@nvidia.com"
    assert retriever.query == "Check my system"


@pytest.mark.asyncio
async def test_pipeline_named_user_lookup_runs_even_if_requester_identity_missing():
    fleet_devices = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for rudys@nvidia.com",
        url="https://fleet.example/hosts/manage?query=rudys%40nvidia.com",
        snippet='{"lookup":"rudys@nvidia.com","count":1,"devices":[{"hostname":"NV-RUDYS01","status":"online","platform":"windows","model":"ThinkPad","serial":"RUDYS01"}]}',
        authority="FleetDMUserDevices",
    )
    retriever = FakeRetriever((fleet_devices,))
    pipeline = RalphPipeline(
        IdentityMapper({}, enable_slack_identity_lookup=False),
        retriever,
        FailingGenerator(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="UUNMAPPED",
            channel_id="D123",
            text="The user is rudys",
            response_mode="dm",
        )
    )

    assert response.intent_label == "device_lookup"
    assert response.sources == (fleet_devices,)
    assert retriever.glean_identity == ""
    assert retriever.query == "The user is rudys"


@pytest.mark.asyncio
async def test_pipeline_expands_slack_user_mention_before_fleet_lookup():
    fleet_devices = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for rudys@nvidia.com",
        url="https://fleet.example/hosts/manage?query=rudys%40nvidia.com",
        snippet='{"lookup":"rudys@nvidia.com","count":1,"devices":[{"hostname":"NV-RUDYS01","status":"online","platform":"windows","model":"ThinkPad","serial":"RUDYS01"}]}',
        authority="FleetDMUserDevices",
    )
    retriever = FakeRetriever((fleet_devices,))
    pipeline = RalphPipeline(
        IdentityMapper({"UAGENT": "agent@nvidia.com"}),
        retriever,
        FailingGenerator(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="UAGENT",
            channel_id="D123",
            text="<@URUDY>",
            response_mode="dm",
        ),
        slack_client=SlackIdentityClient({"URUDY": "rudys@nvidia.com"}),
    )

    assert response.intent_label == "device_lookup"
    assert retriever.query == "rudys@nvidia.com"
    assert response.sources == (fleet_devices,)


@pytest.mark.asyncio
async def test_pipeline_routes_other_user_device_issue_to_device_picker():
    fleet_devices = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for cvalenti@nvidia.com",
        url="https://fleet.example/hosts/manage?query=cvalenti%40nvidia.com",
        snippet='{"lookup":"cvalenti@nvidia.com","count":1,"devices":[{"hostname":"NV-PF5NX157","status":"online","platform":"windows","model":"ThinkPad","serial":"PF5NX157"}]}',
        authority="FleetDMUserDevices",
    )
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "requester@nvidia.com"}),
        FakeRetriever((fleet_devices,)),
        FailingGenerator(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="cvalenti's laptop is overheating",
            response_mode="dm",
        )
    )

    assert response.intent_label == "device_lookup"
    assert response.sources == (fleet_devices,)


@pytest.mark.asyncio
async def test_pipeline_routes_codex_health_without_enterprise_retrieval():
    retriever = FakeRetriever(())
    pipeline = RalphPipeline(
        IdentityMapper({"U123": f"{getpass.getuser()}@nvidia.com"}),
        retriever,
        FailingGenerator(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="how is my Codex session and SSH health?",
            response_mode="dm",
        )
    )

    assert response.intent_label == "codex_health"
    assert response.sources[0].authority == "CodexLocalHealth"
    assert not retriever.called


@pytest.mark.asyncio
async def test_pipeline_blocks_codex_health_for_non_local_identity():
    retriever = FakeRetriever(())
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "someoneelse@nvidia.com"}),
        retriever,
        FailingGenerator(),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="check cvalenti's Codex health",
            response_mode="dm",
        )
    )

    assert response.intent_label == "codex_health"
    assert response.sources[0].authority == "CodexLocalHealth"
    assert '"allowed": false' in response.sources[0].snippet
    assert not retriever.called


@pytest.mark.asyncio
async def test_pipeline_budgets_answer_sources_before_generation():
    long_snippet = (
        "For login failures after password reset with account lock error, verify the account lock status first. "
        "Use the IAM runbook and capture timestamp, affected app, and whether MFA changed recently. "
        * 8
    )
    sources = tuple(
        Source(
            id=f"src_{index}",
            title=f"Login Runbook {index}",
            url=f"https://confluence.nvidia.com/display/IT/Login{index}",
            snippet=long_snippet,
            owner_team="IAM",
            authority="confluence",
        )
        for index in range(1, 5)
    )
    generator = RecordingGenerator()
    pipeline = RalphPipeline(
        IdentityMapper({"U123": "user@example.com"}),
        FakeRetriever(sources),
        generator,
        answer_source_budget=SourceBudget(source_limit=2, snippet_max_chars=100, total_snippet_chars=160),
    )

    response = await pipeline.run(
        SlackRequestContext(
            user_id="U123",
            channel_id="D123",
            text="INC123 login failing after password reset with account lock error",
            response_mode="dm",
        )
    )

    assert response.fallback_reason is None
    assert len(generator.calls) == 1
    _, answer_sources = generator.calls[0]
    assert len(answer_sources) <= 2
    assert sum(len(source.snippet) for source in answer_sources) <= 160
    assert all(len(source.snippet) <= 100 for source in answer_sources)
    assert len(response.sources) == len(answer_sources)
