from ralph.security import redact_secrets


def test_redacts_slack_token_and_assignment_secret():
    result = redact_secrets("token=xoxb-1234567890abcdef password=hunter222")

    assert "xoxb-" not in result.text
    assert "hunter222" not in result.text
    assert "assignment_secret" in result.findings
    assert "slack_token" in result.findings


def test_redacts_bearer_token():
    result = redact_secrets("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456")

    assert "abcdefghijklmnopqrstuvwxyz" not in result.text
    assert "bearer_token" in result.findings
