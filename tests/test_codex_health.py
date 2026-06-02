import json
import os

from ralph.codex_health import build_codex_health_response
from ralph.renderer import render_slack_response


def _payload(response):
    return json.loads(response.sources[0].snippet)


def test_codex_health_allows_only_matching_local_identity(tmp_path):
    codex_root = tmp_path / "codex"
    (codex_root / "tools").mkdir(parents=True)
    (codex_root / "tools" / "codex_lifecycle.py").write_text("# lifecycle\n", encoding="utf-8")
    (codex_root / "tools" / "log_codex_interaction.py").write_text("# logger\n", encoding="utf-8")
    project_root = tmp_path / "project"
    (project_root / "logs").mkdir(parents=True)
    (project_root / ".ralph.pid").write_text(str(os.getpid()), encoding="utf-8")

    response = build_codex_health_response(
        "cvalenti@nvidia.com",
        request_text="how is my Codex session?",
        project_root=project_root,
        codex_root=codex_root,
        local_username="cvalenti",
        env={},
    )

    payload = _payload(response)
    labels = {item["label"] for item in payload["healthy"]}
    assert payload["allowed"] is True
    assert "Codex tools" in labels
    assert "Ralph listener" in labels


def test_codex_health_blocks_non_local_identity(tmp_path):
    response = build_codex_health_response(
        "other@nvidia.com",
        request_text="how is my Codex session?",
        project_root=tmp_path,
        codex_root=tmp_path / "codex",
        local_username="cvalenti",
        env={},
    )

    payload = _payload(response)
    rendered = render_slack_response(response)

    assert payload["allowed"] is False
    assert "not connected for your Slack identity" in rendered
    assert "requester-local Codex only" in rendered


def test_codex_health_blocks_named_other_user_even_for_local_identity(tmp_path):
    response = build_codex_health_response(
        "cvalenti@nvidia.com",
        request_text="check jsmith's Codex and SSH health",
        project_root=tmp_path,
        codex_root=tmp_path / "codex",
        local_username="cvalenti",
        env={},
    )

    payload = _payload(response)
    rendered = render_slack_response(response)

    assert payload["allowed"] is False
    assert payload["blocked_reason"] == "other_user_requested"
    assert "cannot check another user's Codex" in rendered


def test_codex_health_renderer_is_clean_and_local_only():
    response = build_codex_health_response(
        "cvalenti@nvidia.com",
        request_text="codex health",
        local_username="cvalenti",
        env={},
    )

    rendered = render_slack_response(response)

    assert "*Codex Health*" in rendered
    assert "requester-local Codex only" in rendered
    assert "No other users" in rendered
    assert "Confidence" not in rendered
