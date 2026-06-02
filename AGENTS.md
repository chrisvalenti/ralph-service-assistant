# Ralph Agent Instructions

Ralph is an AI-powered Slack service desk assistant for diagnostics, fleet status, and user support. This repository is the source of truth for Ralph's code, prompts, tests, and operational docs.

## Coding Standards

- Preserve the existing Python style and keep changes small.
- Prefer deterministic routing, filters, and renderers before adding broad LLM behavior.
- Keep Slack responses short, operational, and issue-specific.
- Do not claim Ralph can automate or repair systems unless the code actually implements that behavior.
- Update or add tests for every response-engine, retrieval, Slack-flow, or security change.
- Update `docs/build_journal.md` for meaningful build, behavior, or operational changes.

## Safety Rules

- FleetDM access must remain read-only.
- Do not add endpoint file access, secret access, or cross-user local inspection.
- Do not perform repair actions without explicit approval and a reviewed implementation.
- Do not expose internal logs, tokens, file paths, raw retrieved snippets, or implementation details in Slack responses.
- Keep external communication actions approval-gated.

## Secret Handling

- Never commit `.env`, token files, logs, PID files, or credential dumps.
- Store real credentials only in `.env` for local development or in an approved secret manager for production.
- Use `.env.example` for placeholders only.
- If a token appears in a terminal screenshot or log, assume it must be revoked and rotated.

## Testing Expectations

Run at least:

```bash
pytest
```

For response-engine work, also run focused tests around:

- `tests/test_pipeline.py`
- `tests/test_renderer.py`
- `tests/test_outgoing_quality.py`
- `tests/test_slack_app_flow.py`
- `tests/test_fleetdm.py`

## Deployment Assumptions

Ralph currently supports local Socket Mode, FastAPI HTTP events, container packaging, and local Guardian/Watchman supervision scripts. Production deployment should use an approved internal runtime, approved secret storage, structured logs, and a clear owner/on-call path.

## Accuracy Rules

Separate current code capabilities from future recommendations. Do not overstate connector coverage, model training, self-healing, ticket writes, or endpoint repair unless the implementation and tests prove it.
