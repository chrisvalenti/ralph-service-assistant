from ralph.config import Settings
from ralph.status import render_help_text, render_runtime_status


def test_runtime_status_does_not_include_secret_values():
    settings = Settings(
        slack_bot_token="xoxb-secret",
        slack_app_token="xapp-secret",
        slack_to_glean_map_json='{"U123":"person@example.com"}',
        cli_retrieval_allowed_identities="person@example.com",
        glean_base_url="https://glean.example",
        glean_api_token="glean-secret",
        enable_fleetdm_retrieval=False,
        fleetdm_base_url="",
        fleetdm_api_token="",
        internal_llm_gateway_url="https://llm.example",
        internal_llm_api_token="llm-secret",
    )

    rendered = render_runtime_status(settings)

    assert "*Ralph status:*" in rendered
    assert "OK" in rendered
    assert "FleetDM retrieval: Missing" in rendered
    assert "Safe learning signals: OK" in rendered
    assert "xoxb-secret" not in rendered
    assert "glean-secret" not in rendered
    assert "llm-secret" not in rendered


def test_help_text_describes_collaborative_triage():
    rendered = render_help_text()

    assert "*Ralph is up and ready*" in rendered
    assert "*How to work with me*" in rendered
    assert "follow-up questions" in rendered
    assert "same DM/thread" in rendered
    assert "Polo" in rendered
    assert "intent" in rendered
    assert "knowledge base can grow safely" in rendered
    assert "will not recommend a fix unless accessible sources support it" in rendered
