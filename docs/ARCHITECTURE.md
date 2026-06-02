# Ralph Architecture

## System Overview

Ralph is a Python Slack bot built with Slack Bolt and FastAPI. The app receives Slack requests, normalizes and redacts input, maps Slack users to retrieval identities, retrieves relevant context from configured sources, validates the answer, and renders a short Slack response.

## Slack Event Flow

1. Slack sends a slash command, app mention, DM, MPIM message, or allowlisted channel thread follow-up.
2. `src/ralph/slack_app.py` acknowledges or accepts the event through Slack Bolt.
3. Ralph deduplicates the request with `RecentRequestGate`.
4. Ralph posts a short working message when useful.
5. `RalphPipeline` processes the request.
6. The final response is rendered and checked by `outgoing_quality`.
7. Ralph edits the working message with the final response. If editing fails, it posts a fallback response.

## Fleet / Status Check Flow

1. `intent.py` identifies device lookup, device health, or device-related support intent.
2. `fleetdm.py` extracts hostnames, Fleet host IDs, or user lookup terms.
3. Fleet requests are guarded by an explicit read-only allowlist:
   - HTTP method must be `GET`.
   - Fleet API paths must match approved host/health lookup paths.
   - host list query parameters are restricted.
4. Fleet records are converted into `Source` objects.
5. Deterministic renderers convert Fleet device context into Slack-ready guidance.

## Main Components

- `config.py`: environment-driven settings.
- `main.py`: FastAPI app and dependency wiring.
- `socket_mode.py`: Socket Mode runner.
- `slack_app.py`: Slack event handlers, dedupe, working-message flow.
- `pipeline.py`: input normalization, identity mapping, retrieval, validation, and final response composition.
- `fleetdm.py`: read-only FleetDM integration.
- `cli_retrieval.py`: local enterprise CLI retrieval wrapper.
- `retrieval.py`: optional Glean API retrieval.
- `llm.py`: internal LLM gateway and extractive fallback.
- `validators.py`: evidence and safety validation gates.
- `outgoing_quality.py`: final response quality gate.
- `renderer.py`: Slack response rendering.
- `watchman.py`, `scripts/ralph_guardian.py`, `scripts/ralph_runtime.py`: local runtime health/supervision tooling.

## External Dependencies

- Slack API and Slack Bolt.
- FleetDM API, optional and read-only.
- Enterprise CLIs such as Glean, SharePoint, Confluence/Rovo, depending on local authentication.
- Optional Glean API.
- Optional internal LLM gateway.

## Data Flow

Slack message -> input redaction -> intent detection -> conversation context -> identity mapping -> retrieval -> relevance filtering -> source budgeting -> answer generation or deterministic rendering -> validation gates -> outgoing quality gate -> Slack response.

## Known Limitations

- Local learning signals are not model training.
- Guardian/Watchman scripts provide local supervision, not a full production SRE platform.
- CLI retrieval depends on local CLI authentication and availability.
- FleetDM health is limited to the fields exposed by the configured read-only API endpoints.
- Slack behavior depends on scopes, app installation state, and channel membership/allowlists.
- The code currently avoids autonomous remediation and write actions.

## Future Migration Considerations

- Move secrets to an approved production secret manager.
- Package the app as a managed internal service or container.
- Add central structured logging and alerting.
- Add a formal review queue for failed response gates.
- Consider migration into an internal Console/platform if that becomes the standard hosting, auth, observability, and deployment path.
- Introduce approved write actions only behind explicit approval gates, audit logging, and tests.
