from __future__ import annotations

from datetime import datetime
import importlib.util
from pathlib import Path
import sys
from zoneinfo import ZoneInfo


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "overnight_validation_loop.py"
SPEC = importlib.util.spec_from_file_location("overnight_validation_loop", SCRIPT)
overnight = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = overnight
SPEC.loader.exec_module(overnight)


def test_compute_until_epoch_rolls_to_next_day_when_time_has_passed():
    tz = ZoneInfo("America/Los_Angeles")
    now = datetime(2026, 5, 20, 12, 0, tzinfo=tz)

    target_epoch = overnight.compute_until_epoch("10:00", now=now)
    target = datetime.fromtimestamp(target_epoch, tz)

    assert target.year == 2026
    assert target.month == 5
    assert target.day == 21
    assert target.hour == 10
    assert target.minute == 0


def test_sanitize_output_redacts_tokens_and_secrets():
    raw = "xoxb-abc123 xapp-def456 Bearer verysecret token=abc password=hunter2 api_key=value"

    cleaned = overnight.sanitize_output(raw)

    assert "xoxb-" not in cleaned
    assert "xapp-" not in cleaned
    assert "Bearer verysecret" not in cleaned
    assert "hunter2" not in cleaned
    assert cleaned.count("[REDACTED]") >= 4


def test_lane_state_uses_three_strike_rule_and_keeps_running():
    state = overnight.LaneState()
    failure = overnight.LaneResult("response_judges", False, "bad response", 10, "critical")
    success = overnight.LaneResult("response_judges", True, "fixed", 10)

    assert state.observe(failure, three_strike_threshold=3) is False
    assert state.observe(failure, three_strike_threshold=3) is False
    assert state.observe(failure, three_strike_threshold=3) is True
    assert state.flag_count == 1
    assert state.consecutive_failures == 0

    assert state.observe(success, three_strike_threshold=3) is False
    assert state.last_ok is True


def test_failure_hint_is_specific_for_device_lane():
    result = overnight.LaneResult("device_fleet_followups", False, "Apple became global search", 10, "critical")

    hint = overnight.failure_hint("device_fleet_followups", result)

    assert "ConversationMemory" in hint
    assert "Fleet host URL" in hint
