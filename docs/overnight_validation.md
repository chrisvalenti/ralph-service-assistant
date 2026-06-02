# Ralph Overnight Validation

This repo includes a dev-only overnight validator for Ralph:

```bash
python3 scripts/overnight_validation_loop.py --until-local 10:00
```

The validator is intentionally local and read-only for external systems. It does not send Slack messages, post to Teams, send Outlook mail, publish app changes, upload files, or submit marketplace changes.

It writes only local validation artifacts under:

- `logs/overnight_validation/status.json`
- `logs/overnight_validation/events.jsonl`
- `logs/overnight_validation/learning_queue.jsonl`

## Validation Lanes

- `watchman_runtime`: checks Ralph runtime, connectors, Slack live scopes, Fleet read-only guard, and response smoke tests.
- `scenario_contracts`: fast inline checks for intent routing, source mismatch blocking, display follow-up progress, Fleet continuation, and source-blob blocking.
- `device_fleet_followups`: device picker, Fleet URL, platform selection, other-user, and ownership regressions.
- `conversation_followups`: Slack thread follow-up, duplicate suppression, and edit-in-place response flow.
- `response_judges`: outgoing quality gates, renderer shape, source-blob protection, and concise response contract.
- `source_security_readonly`: relevance, validators, secret redaction, read-only CLI/Fleet, and requester-local Codex boundaries.
- `full_pytest_suite`: periodic full regression suite.

## Three-Strike Rule

Each lane keeps running after a failure. If the same lane fails three consecutive times, the validator appends an entry to `learning_queue.jsonl` with:

- lane name
- failure reason
- sanitized output
- suggested diagnosis path

The loop then continues. One bad scenario must not stop overnight testing.

## Cost And Safety

The loop favors cheap deterministic checks. Targeted lanes run each iteration; the full suite runs every sixth iteration by default. Pytest is launched with cache writes disabled and Python bytecode writes disabled.

Watchman uses read-only connector probes. Local self-heal is disabled unless `--watchman-self-heal` is explicitly provided.
