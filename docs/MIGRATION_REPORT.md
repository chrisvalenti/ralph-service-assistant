# Migration Report

## Current Project State

The active Ralph code has been organized into a clean repository layout:

- `src/ralph/`: application package
- `tests/`: pytest suite
- `scripts/`: local setup, validation, Guardian, Watchman, and runtime helpers
- `docs/`: runbooks, architecture, and response-engine guidance
- `ops/`: Slack app manifests and systemd template
- `assets/`: Slack icon asset

The live VDI runtime folder was not deleted or modified as part of this repository cleanup.

## Files Moved Or Reorganized

- Python package code was placed under `src/ralph/`.
- Operational scripts were placed under `scripts/`.
- Slack manifests and service templates were placed under `ops/`.
- Documentation was placed under `docs/`.
- Image assets were placed under `assets/`.

## Secrets And Configuration Findings

- Runtime secrets are expected in `.env`, which is ignored by Git.
- `.env.example` contains placeholders only.
- Slack, FleetDM, Glean, CLI retrieval, and LLM gateway settings are environment-driven through `src/ralph/config.py`.
- FleetDM code includes an explicit read-only request guard.
- No real credentials should be committed. Any token shown in screenshots or terminal history should be revoked and rotated.

## Risks

- The GitHub repository shown by the owner is public. Avoid committing proprietary runbook content, internal URLs, secrets, or customer/user data.
- CLI retrieval behavior depends on authenticated local CLIs and may vary across developer machines.
- Socket Mode and Slack event behavior require matching Slack app scopes and installation state.
- Production deployment needs approved secret storage, monitoring, and ownership.

## Technical Debt

- Some docs still describe VDI-first local operations; production docs should be refined once the hosting target is chosen.
- Watchman/Guardian scripts are useful local supervision, but should not be mistaken for full production self-healing.
- Response-engine quality depends on test coverage and source relevance rules; continue expanding regression tests from real failures.

## Human Review Needed

- Confirm which docs are safe for the public GitHub repository.
- Confirm Slack scopes and org deployment settings.
- Confirm approved FleetDM token scope is read-only.
- Confirm the production LLM gateway and secret manager.
- Confirm whether this repo should remain public or be moved to a private/internal GitHub organization.

## Recommended Next Steps

1. Run the full test suite.
2. Review `ops/` manifests against the installed Slack app.
3. Add production deployment documentation after the runtime target is selected.
4. Keep adding response regression tests for every bad Slack response discovered in testing.
