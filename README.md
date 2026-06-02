# ralph-service-assistant

AI-powered Slack service desk assistant for diagnostics, fleet status, and user support.

Ralph is an internal Slack bot that helps service desk and help desk agents move support issues forward. It handles Slack mentions, DMs, slash commands, device lookup/health checks, permission-aware retrieval, response validation, and concise support guidance.

## Current Capabilities

- Slack app support through FastAPI request endpoints and Socket Mode.
- `/ralph` slash command, app mentions, direct messages, MPIM messages, and allowlisted channel thread follow-ups.
- Working-message flow: Ralph posts a short "looking up" message, then edits that same message with the final answer.
- Request deduplication to reduce duplicate Slack replies.
- Conversation memory for thread follow-up context and device selection.
- FleetDM read-only host lookup and device-health rendering when configured.
- Enterprise CLI retrieval wrapper for Glean, SharePoint, Confluence/Rovo, and related CLI-backed sources when those CLIs are authenticated locally.
- Optional Glean API retrieval.
- Optional internal LLM gateway, with extractive fallback when the gateway is not configured.
- Response validation gates, source relevance filtering, secret redaction, and output quality fallback.
- Watchman/Guardian scripts for local runtime health checks.

## Not Current Capabilities

Ralph does not currently perform autonomous remediation, write to endpoint devices, update tickets by default, or train a model. Existing "learning" behavior records local response signals for review; it is not continuous model training.

## Local Setup

```bash
cd /path/to/ralph-service-assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Fill `.env` with approved values from your internal secret manager. Do not commit `.env`.

## Required Environment Variables

Minimum Socket Mode setup:

- `SLACK_BOT_TOKEN`
- `SLACK_APP_TOKEN`
- `SLACK_SIGNING_SECRET` may be left unset for Socket Mode-only local runs, but is required for signed HTTP event endpoints.

Common optional integrations:

- `ENABLE_FLEETDM_RETRIEVAL`, `FLEETDM_BASE_URL`, `FLEETDM_API_TOKEN`
- `ENABLE_CLI_RETRIEVAL`, `CLI_RETRIEVAL_SOURCES`, `CLI_RETRIEVAL_ALLOWED_IDENTITIES`
- `GLEAN_BASE_URL`, `GLEAN_API_TOKEN`
- `INTERNAL_LLM_GATEWAY_URL`, `INTERNAL_LLM_API_TOKEN`

## Run Ralph

Socket Mode local run:

```bash
python3 -m ralph.socket_mode
```

HTTP/FastAPI run:

```bash
uvicorn ralph.main:api --host 0.0.0.0 --port 8080
```

Quick-start helper:

```bash
python3 scripts/start_here.py
```

## Test Ralph

```bash
pytest
```

Focused checks:

```bash
pytest tests/test_slack_app_flow.py tests/test_pipeline.py tests/test_fleetdm.py
python3 scripts/manual_core_check.py
```

## Troubleshooting

- `gt` or GitHub commands fail: verify the local GitHub/Graphite auth setup outside Ralph.
- No Slack response: check `SLACK_APP_TOKEN`, `SLACK_BOT_TOKEN`, Slack scopes, event subscriptions, and Socket Mode status.
- Duplicate Slack responses: inspect `RecentRequestGate` behavior and event retries in logs.
- Weak or irrelevant answers: inspect `src/ralph/intent.py`, `src/ralph/relevance.py`, `src/ralph/outgoing_quality.py`, and source retrieval output.
- Fleet lookup fails: confirm `ENABLE_FLEETDM_RETRIEVAL=true`, `FLEETDM_BASE_URL`, token validity, and read-only API access.

## Ownership

This repository is the source of truth for Ralph. Runtime secrets belong in `.env` only for local development and in an approved secret manager for production. Future contributors should update tests and docs with every behavior change.
