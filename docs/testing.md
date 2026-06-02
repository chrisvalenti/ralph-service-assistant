# Testing Ralph

This guide moves from fastest local checks to a real Slack development app smoke test.

## 1. Dependency-Free Core Check

Use this when the machine does not have `pip`, `venv`, or project dependencies installed.

```bash
python3 scripts/manual_core_check.py
```

This verifies:

- secret-like input is redacted and blocked
- unsourced remediation fails the evidence gate
- source-backed remediation passes the pipeline
- Slack output contains real source hyperlinks

## 2. Unit Tests

Use this in a Python environment with `python3-venv` or another approved dependency manager.

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
```

The unit tests cover:

- Slack command and response rendering pieces
- identity mapping fail-closed behavior
- secret redaction
- no-proof-no-fix validation
- pipeline fallback behavior

## 3. Container Build Check

Use this when Docker can pull base images from Docker Hub.

```bash
docker build -t ralph:test .
```

If the build succeeds, run the service with non-production test values:

```bash
docker run --rm -p 8080:8080 \
  -e SLACK_BOT_TOKEN=xoxb-test \
  -e SLACK_SIGNING_SECRET=test \
  -e GLEAN_BASE_URL=https://glean.example \
  -e GLEAN_API_TOKEN=test \
  -e INTERNAL_LLM_GATEWAY_URL=https://llm.example/generate \
  -e INTERNAL_LLM_API_TOKEN=test \
  ralph:test
```

Then check:

```bash
curl http://localhost:8080/healthz
```

Expected result: JSON with `ok: true` and configuration booleans.

## 4. Slack Dev App Smoke Test

Use a private development Slack app and pilot channel only.

For the fastest setup, use the Socket Mode steps in `docs/slack_quickstart.md`.

1. Create the Slack app from `ops/slack-app-manifest.yaml`.
2. Upload the Ralph icon in Slack app display settings.
3. Install the app to the dev workspace.
4. Configure real dev secrets in the internal secret manager or local `.env`.
5. Expose the local service through an approved HTTPS tunnel or deploy the container to an internal dev environment.
6. Set Slack request URLs to `/slack/events`.
7. Run:

```text
/ralph INC123 login failing after password reset with account lock error
```

Expected behavior:

- Slack acknowledges immediately.
- Ralph posts an ephemeral response.
- Every recommended step has a real source link.
- If sources are weak or missing, it gives questions, gaps, and escalation guidance instead of a fix.

## Current Local Environment Note

On this machine, `python3` is available, but `pip`, `pytest`, and `python3-venv` are not currently available in the base shell. Docker is installed, but the latest build attempt was blocked by a reset while pulling `python:3.12-slim` from Docker Hub.
