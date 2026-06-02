# Ralph MVP Runbook

## Purpose

Ralph helps service desk users find documented next steps for support issues. It must not invent fixes. If source evidence is missing, it returns clarifying questions, likely owners, source gaps, and escalation guidance.

## Required Secrets

- `SLACK_BOT_TOKEN`
- `SLACK_SIGNING_SECRET`
- `GLEAN_API_TOKEN`
- `INTERNAL_LLM_API_TOKEN`
- `FLEETDM_API_TOKEN` when FleetDM retrieval is enabled

Store all secrets in the internal secret manager. Do not place production secrets in `.env`, source control, chat, or logs.

## Production Configuration

- `ALLOWED_SLACK_CHANNELS`: comma-separated Slack channel IDs where mentions are active.
- `SLACK_TO_GLEAN_MAP_JSON`: optional Slack user ID to Glean identity override map.
- `ENABLE_SLACK_IDENTITY_LOOKUP`: defaults to `true`; uses Slack `users:read` and `users:read.email` scopes to resolve internal tester identities for Fleet/Glean lookup.
- Slack file/group-DM support uses `files:read`, `mpim:history`, and the `message.mpim` event. Ralph treats uploaded Slack files as read-only troubleshooting context and does not expose private file URLs in responses.
- Public-channel thread follow-up support uses `channels:history` and the `message.channels` event. Ralph only processes allowlisted channel threads when the thread was already active with Ralph or the reply is clearly a direct support request.
- `GLEAN_BASE_URL`: company Glean base URL.
- `GLEAN_SEARCH_PATH`: Glean search endpoint path.
- `ENABLE_CLI_RETRIEVAL`: enables local enterprise CLI retrieval for the VDI/pilot.
- `CLI_RETRIEVAL_SOURCES`: comma-separated list such as `glean,sharepoint,confluence,rovo`.
- `CLI_RETRIEVAL_TIMEOUT_SECONDS`: per-source CLI timeout. Keep this low for the Slack pilot; the default is `6`.
- `CLI_RETRIEVAL_ALLOWED_IDENTITIES`: required permission boundary for local CLI retrieval.
- `WATCHMAN_CONNECTOR_SOURCES`: optional connector health roster. Use `slack,fleetdm,glean,sharepoint,confluence,rovo,databricks,servicenow` for the core Ralph pilot. Optional collaboration checks such as `teams`, `outlook_email`, and `outlook_calendar` are supported only when explicitly added.
- `ENABLE_FLEETDM_RETRIEVAL`: enables read-only FleetDM host/device health retrieval.
- `FLEETDM_BASE_URL`: Fleet server URL, for example `https://fleet.example.com`.
- `FLEETDM_API_TOKEN`: Fleet API token. Use a least-privilege read-only/observer token where possible.
- `INTERNAL_LLM_GATEWAY_URL`: approved internal LLM endpoint.
- `ENABLE_EXTRACTIVE_ANSWER_FALLBACK`: allows source-cited extractive answers when the internal LLM gateway is not configured.

CLI retrieval is read-only and restricted to:

- `glean-cli search`
- `sharepoint-cli search`
- `confluence-cli page find`
- `rovo-cli --json search`

Do not add arbitrary command execution as a retrieval source.

Databricks is monitored by Watchman with `databricks-cli health` only when `databricks` is explicitly listed in `WATCHMAN_CONNECTOR_SOURCES` or `CLI_RETRIEVAL_SOURCES`. A locally installed Databricks CLI alone must not block Ralph uptime. Databricks is not used as a runtime retrieval source until a read-only data lookup path is explicitly approved. Do not start Genie conversations or run SQL from the Slack bot without a separate read-only design review.

FleetDM retrieval is read-only and restricted to:

- `GET /api/v1/fleet/me`
- `GET /api/v1/fleet/hosts?query=<user>&per_page<=10`
- `GET /api/v1/fleet/hosts/identifier/:identifier`
- `GET /api/v1/fleet/hosts/:id/health`

This restriction is enforced in code by a FleetDM read-only guard. Any non-`GET` request or any Fleet API path outside that allowlist is blocked before the HTTP request is sent.
Fleet user/device lookup is capped at 10 results and only uses allowlisted query parameters.

Do not add Fleet actions that run scripts, lock, unlock, wipe, install/uninstall software, refetch hosts, rotate secrets, update device mappings, access endpoint files, browse endpoint filesystems, or run live queries.
- `BLOCK_ON_INPUT_SECRETS`: keep `true` unless security approves otherwise.
- `CONVERSATION_CONTEXT_ENABLED`: enables short in-memory same-DM/thread context for collaborative triage.

Codex/SSH/MCP health checks are requester-local only. Ralph may report only from the requester's own approved read-only local Codex health source. It must not inspect another user's Codex runtime, SSH state, MCP servers, or connector state. Any repair action remains approval-gated and separate from the read-only health check.

## FleetDM Auth Helper

Fleet's official CLI is `fleetctl`, but Ralph uses the same Fleet API token directly for read-only host health retrieval. Get the token from Fleet UI **My account > Get API token**, then run:

```bash
python3 scripts/save_fleetdm_env.py
```

The helper stores `ENABLE_FLEETDM_RETRIEVAL=true`, `FLEETDM_BASE_URL`, and `FLEETDM_API_TOKEN` in `.env` without printing the token.

## Slack Interaction Helpers

- `status`: shows configured and missing runtime dependencies without exposing secrets.
- `help`: shows expected issue details and no-proof-no-fix behavior.

## Health Check

`GET /healthz` returns service health and dependency configuration status without exposing secrets.

## Watchman Runtime Monitor

Watchman is the local self-healing guard for the Slack bot. It checks:

- Socket Mode process health.
- Slack manifest and token shape.
- Shared Codex app-server listener health for app-backed connectors such as Rovo and ServiceNow.
- Connector health for Slack, FleetDM, Glean, SharePoint, Confluence/Rovo, Databricks, and ServiceNow when configured.
- Optional connector health for Teams, Outlook email, and Outlook calendar when explicitly configured.
- The cached ServiceNow IT Systems Standard source (`KB0021722`) so stale/outdated standards are visible to operators.
- Intent and renderer smoke tests for high-risk response regressions.
- Recent Socket Mode log errors.

Run one check:

```bash
python3 scripts/watchman_monitor.py --once
```

Run Ralph Guardian, which keeps the supervisor alive. The supervisor keeps the 30-second Watchman self-heal loop alive:

```bash
python3 scripts/ralph_guardian.py start
python3 scripts/ralph_guardian.py status
python3 scripts/ralph_runtime.py status
python3 scripts/ralph_runtime.py pulse --liveness-only
```

Use the full pulse check when Ralph is live but not fully ready:

```bash
python3 scripts/ralph_runtime.py pulse
```

The pulse output shows whether Guardian, the supervisor, Watchman, Socket Mode listener, Socket Mode runtime contract, heartbeat freshness, sub-minute configured cadence, recent Watchman event cadence, startup recovery, and Slack/channel follow-up readiness are green. `--liveness-only` is for uptime checks; the full command is for launch readiness. The event-cadence check reads `logs/watchman/events.jsonl` and fails if recent Watchman runs drift beyond one minute.

Run the foreground monitor directly when debugging:

```bash
python3 scripts/watchman_monitor.py --self-heal --interval 30
```

Run as a durable user-level service on an always-on Linux host:

```bash
python3 scripts/install_ralph_user_service.py --print
python3 scripts/ralph_guardian.py stop
python3 scripts/ralph_runtime.py stop-supervisor
python3 scripts/install_ralph_user_service.py --install --enable
systemctl --user status ralph-supervisor.service --no-pager
```

The service uses `Restart=always` and starts `python3 scripts/ralph_guardian.py supervise --interval 30 --max-supervisor-age 90`. Stop terminal-launched Guardian/supervisor processes first so the systemd service is the single owner. Use this or an equivalent production process manager/container scheduler for 24/7 operation; a terminal-launched process cannot survive host sleep or reboot by itself.

If the VDI does not provide a user-systemd bus and cron is blocked, install the desktop-login fallback:

```bash
python3 scripts/install_ralph_xdg_autostart.py --print
python3 scripts/install_ralph_xdg_autostart.py --install
```

This starts `scripts/ralph_guardian.py start --interval 30` whenever the desktop session logs in. It is a VDI fallback, not a production process manager: it will recover Ralph after login, while Guardian keeps the supervisor alive, the supervisor performs the 30-second Watchman health loop, and Watchman keeps Socket Mode alive.

Self-heal is intentionally narrow. Ralph Guardian may restart the supervisor if it is dead or its heartbeat becomes stale. The supervisor may restart Watchman if it is dead or its report becomes stale. Watchman may restart the Socket Mode process if it is dead or if core response smoke tests fail. It may also restore the shared local Codex app-server listener used by Rovo and ServiceNow health checks. It does not silently rewrite source code, change Slack app configuration, send messages, or call write-capable connector commands.

Watchman writes:

- `logs/watchman/status.json`
- `logs/watchman/events.jsonl`
- `.ralph_guardian.pid` for the Guardian recovery loop
- `.ralph_supervisor.pid` for the long-running Ralph supervisor
- `.ralph_watchman.pid` for the Watchman loop

Daily operator report preview:

```bash
python3 scripts/watchman_daily_report.py
```

The daily Slack DM path uses `scripts/watchman_daily_report.py --send-slack --user-id <SLACK_USER_ID>`. Treat it as an external communication action: configure it only after approval, then schedule it for 6 PM weekdays in the production scheduler.

## Failure Behavior

- Missing or vague ticket text: ask for concise missing context.
- Missing identity mapping: ask admin to configure the Slack-to-Glean mapping.
- Glean returns no usable evidence: return source gaps and escalation guidance.
- Sources conflict: present the conflict and escalate instead of choosing a fix.
- Validation fails: return a safe fallback with only retrieved source links.

Normal Slack replies intentionally hide internal setup and validation details. Use `status` or logs for operator diagnostics. User-facing replies should stay short: what was found, what to do, source links, and the one or two details still needed.

## Rollout Checklist

- Create private dev Slack app from `ops/slack-app-manifest.yaml`.
- Upload the Ralph icon in Slack app settings.
- Install app to a pilot workspace/channel.
- Add only pilot channel IDs to `ALLOWED_SLACK_CHANNELS`.
- Configure secrets from the internal secret manager.
- Run `python -m pytest`.
- Confirm slash command acknowledgement is under 3 seconds.
- Confirm source links are accessible to the requesting user.
