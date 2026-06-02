import importlib.util
from pathlib import Path


def _load_validate_module():
    module_path = Path(__file__).resolve().parents[1] / "scripts" / "validate_slack_setup.py"
    spec = importlib.util.spec_from_file_location("validate_slack_setup", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_live_slack_scope_check_blocks_missing_scope(monkeypatch):
    validate = _load_validate_module()
    scopes = tuple(scope for scope in validate.SLACK_REQUIRED_BOT_SCOPES if scope != "channels:history")
    monkeypatch.setattr(
        validate,
        "_run_slack_bot_auth_test",
        lambda token, timeout: {
            "returncode": 0,
            "timeout": False,
            "error": "",
            "scope_probe_available": True,
            "scopes": scopes,
        },
    )

    ok, label, detail = validate._check_live_slack_bot_scopes("xoxb-test")

    assert not ok
    assert label == "live Slack bot scopes"
    assert "channels:history" in detail


def test_live_slack_scope_check_passes_all_scopes(monkeypatch):
    validate = _load_validate_module()
    monkeypatch.setattr(
        validate,
        "_run_slack_bot_auth_test",
        lambda token, timeout: {
            "returncode": 0,
            "timeout": False,
            "error": "",
            "scope_probe_available": True,
            "scopes": validate.SLACK_REQUIRED_BOT_SCOPES,
        },
    )

    ok, label, detail = validate._check_live_slack_bot_scopes("xoxb-test")

    assert ok
    assert label == "live Slack bot scopes"
    assert "all required scopes" in detail

def test_missing_live_scope_action_names_followup_impact():
    validate = _load_validate_module()

    action = validate._missing_live_scope_action(
        [(False, "live Slack bot scopes", "missing approved live scopes: channels:history")]
    )

    assert "channels:history" in action
    assert "channel/thread follow-ups" in action
