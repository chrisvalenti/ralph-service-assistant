from ralph.context_budget import SourceBudget, budget_sources_for_answer, direct_render_sources, source_context_stats
from ralph.models import Source


def test_budget_sources_trims_count_and_snippets():
    sources = tuple(
        Source(
            id=f"src_{index}",
            title=f"Internal runbook {index}",
            url=f"https://confluence.nvidia.com/display/IT/{index}",
            snippet=("Windows boot troubleshooting and startup repair guidance. " * 20),
            authority="confluence",
        )
        for index in range(1, 5)
    )

    budgeted = budget_sources_for_answer(
        "endpoint_power_boot",
        sources,
        SourceBudget(source_limit=2, snippet_max_chars=90, total_snippet_chars=150),
    )

    assert 1 <= len(budgeted) <= 2
    assert [source.id for source in budgeted] == ["src_1"]
    assert len(budgeted[0].snippet) <= 90
    assert budgeted[0].url == sources[0].url
    assert budgeted[0].snippet.endswith("...")


def test_direct_render_sources_selects_structured_fleet_data():
    fleet_health = Source(
        id="fleetdm_1",
        title="Fleet device health - NV-PF5NX157",
        url="https://fleet.example/hosts/1",
        snippet="Fleet host: NV-PF5NX157; status: online",
        authority="FleetDM",
    )
    user_devices = Source(
        id="fleetdm_user_devices_1",
        title="Fleet devices for cvalenti",
        url="https://fleet.example/hosts/manage?query=cvalenti",
        snippet='{"lookup":"cvalenti","devices":[]}',
        authority="FleetDMUserDevices",
    )

    assert direct_render_sources("device_health", (fleet_health, user_devices)) == (fleet_health,)
    assert direct_render_sources("device_lookup", (fleet_health, user_devices)) == (user_devices,)
    for intent_label in (
        "endpoint_power_boot",
        "endpoint_peripheral",
        "endpoint_performance",
        "app_notification",
        "network_access",
        "access_issue",
    ):
        assert direct_render_sources(intent_label, (fleet_health, user_devices)) == (fleet_health,)


def test_source_context_stats_includes_token_estimate():
    stats = source_context_stats(
        (
            Source(
                id="src_1",
                title="Internal FAQ",
                url="https://confluence.nvidia.com/display/IT/FAQ",
                snippet="x" * 400,
                authority="confluence",
            ),
        )
    )

    assert stats["source_count"] == 1
    assert stats["snippet_chars"] == 400
    assert stats["estimated_context_tokens"] >= 100
