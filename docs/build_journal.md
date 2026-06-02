# Ralph Build Journal

## 2026-06-01

- Organized Ralph into a clean repository layout for `ralph-service-assistant`.
- Added packaging metadata, dependency files, environment example, Git ignore rules, architecture docs, and migration report.
- Preserved current Slack/Fleet/retrieval behavior while moving scripts under `scripts/`.

## 2026-06-02

- Fixed Fleet hostname parsing for Slack-linked hostnames, serial-style hostnames, and copied device-list blocks.
- Added a shared hostname parser used by intent routing, device subject classification, Fleet retrieval, relevance filtering, response rendering, validators, triage, and outgoing quality checks.
- Added regressions for `C5GXMWVCK6`, Slack `<url|hostname>` links, and copied Fleet device blocks so Ralph checks the selected device instead of falling back to generic service desk prompts.
- Synced the fix to the live `/home/cvalenti/Ralph` runtime and restarted the socket-mode worker.
