# Knowledge Source Strategy

Ralph should learn operationally through retrieval, not by silently training on conversations.

## Approved Pattern

- Use Glean first for permission-aware enterprise search.
- Prefer internal NVIDIA/Fleet/ServiceNow/Confluence/SharePoint/Glean sources before vendor or public-web references.
- Treat external/vendor links as secondary reference material. If an internal source supports the answer, show the internal source and hide vendor/public links from the normal Slack reply.
- Show external/vendor links only when no internal source supports the answer, and label them as trusted vendor references that still need internal process verification.
- When external docs are needed for platform troubleshooting, prefer official platform docs before generic web sources:
  - Windows issues: Microsoft Support or Microsoft Learn
  - Mac/macOS issues: Apple Support
- Block low-trust external sources such as public wikis, forums, generic blogs, and community answer pages from normal remediation evidence.
- Do not make high-confidence remediation claims from external-only evidence.
- Treat NVbot knowledge as a source only through approved, auditable paths:
  - Glean-indexed NVbot runbooks or knowledge articles
  - approved NVbot API/export if one exists
  - curated service desk source packs reviewed by an owner
- Treat Polo output as diagnostic context when pasted by a user or retrieved through an approved source path.
- Use Polo's response style as a usability reference for concise health summaries, warnings, good signals, and next actions.
- Cite every source link that supports a claim.
- Keep the no-proof-no-fix gate in place for every remediation step.

## Not Allowed

- Do not scrape private NVbot DMs or Slack history without an approved source path.
- Do not copy another bot's unsourced answer as proof.
- Do not treat Polo or NVbot generated text as remediation proof unless the underlying source or approved diagnostic record is accessible and cited.
- Do not store raw user ticket text beyond configured in-memory conversation context.
- Do not recommend fixes from memory alone.
- Do not silently train on unresolved Slack conversations or convert chat text into new runbook truth.

## Current Runtime Behavior

Ralph can now:

- respond in Slack DMs and `/ralph`
- keep short in-memory context within the same DM/thread
- classify the user's intent locally before retrieval so vague asks can be clarified before source lookup
- choose an interaction mode for each message:
  - quick answer for simple work questions
  - guided triage for active support issues
  - resolution acknowledgement when the user says the issue is fixed
- ignore prior DM/thread context when it would change the current request's intent or reuse an old device for a new issue
- keep DM/thread context during active triage, then clear it when the user marks the issue fixed/resolved
- fan out across configured read-only source systems in parallel once the request is specific enough
- rank retrieved evidence with internal sources first and external/vendor references second
- budget answer context before generation so only the strongest few snippets are sent forward
- skip answer generation for structured Fleet device-list and system-health cards
- prefer official Microsoft docs for Windows external fallback and official Apple Support docs for Mac/macOS external fallback
- drop untrusted external web pages from retrieved evidence before answer generation
- recognize pasted Polo-style system health output as device-health diagnostic context
- render Fleet-backed device health checks in a Polo-style card with compact warnings, good signals, recommendations, formatted timestamps, and the Fleet source link
- retrieve from local permissioned enterprise CLIs for the approved local pilot identity
- answer `help`
- answer `status`
- ask follow-up questions when issue detail is missing
- ask the single next best follow-up question instead of dumping a long intake checklist
- answer simple work questions briefly with internal sources first
- record redacted learning signals for source gaps without retaining raw ticket text
- surface setup gaps when Glean or LLM configuration is missing

Configured CLI retrieval sources:

- `glean-cli`
- `sharepoint-cli`
- `confluence-cli`
- `rovo-cli`

Configured direct read-only API retrieval sources:

- FleetDM/Fleet API host lookup and device health, when `ENABLE_FLEETDM_RETRIEVAL=true`

Optional/conditional CLI retrieval sources:

- `databricks-cli` only after a read-only retrieval path is approved. Ralph does not start Genie conversations as runtime retrieval because that creates conversation artifacts.
- ServiceNow direct MCP through a future read-only runtime bridge; ServiceNow KBs are already available through Glean when indexed and permissioned

Runtime CLI retrieval is restricted to read-only allowlisted commands:

- `glean-cli search`
- `sharepoint-cli search`
- `confluence-cli page find`
- `rovo-cli --json search`

Arbitrary shell commands are not accepted as retrieval sources.

FleetDM retrieval is also read-only. It may call:

- `GET /api/v1/fleet/me`
- `GET /api/v1/fleet/hosts?query=<user>&per_page<=10`
- `GET /api/v1/fleet/hosts/identifier/:identifier`
- `GET /api/v1/fleet/hosts/:id/health`

The FleetDM retriever contains a read-only request guard that rejects every other method/path before dispatch.
The user-device lookup path is limited to 10 Fleet hosts and allowlisted query parameters only.

It must not call Fleet endpoints that execute scripts, lock, unlock, wipe, install/uninstall software, rotate secrets, modify hosts, access endpoint files, browse endpoint filesystems, or run live queries.

ServiceNow `KB0021722` is the tracked IT Systems Standard source for model/manufacturer routing. Watchman flags it when the cached state is stale or outdated so operators know the standards source needs owner review.

## Safe Learning Loop

Ralph grows through a review loop:

1. Detect the issue intent quickly.
2. Retrieve from approved read-only sources.
3. Answer only with cited evidence.
4. When no evidence exists, log a redacted learning signal with the query hash, intent label, outcome, cited source count, and source-gap category.
5. A human owner reviews recurring gaps and adds or updates the real knowledge source in Glean, ServiceNow, Confluence, SharePoint, or another approved corpus.

This makes the bot improve over time without treating unsourced Slack messages as truth.

## Response Standard

Slack answers should be short enough for a service desk agent, manager, or executive to scan quickly:

- title the issue plainly
- state only what was found
- give the next action only when source-backed
- ask for one or two missing details when a fix is not verified
- show only the source links that support the answer
- avoid confidence labels, internal blocker details, and long source dumps in normal replies

Answer-generation context is deliberately smaller than retrieval context. Ralph may retrieve several permissioned sources, but the response engine trims that to the best 1-3 compact excerpts before any LLM-backed synthesis. This keeps runtime token use low, reduces noise, and makes the no-proof-no-fix gates easier to enforce.

Every answer is checked by these gates before posting:

- evidence and safety
- intent fit
- source precedence
- quality and consistency
- source hygiene
- source reputation
- simplicity
- presentation polish
- tone

Fleet-backed system-health cards are only used for device-health/system-health requests. They must not answer a separate boot, power, or access ticket simply because the previous conversation mentioned a device. Presentation-polish gates block raw telemetry dumps, noisy link lists, and Slack responses that look like internal debug output.

Broad Slack channel mining is not an approved learning source. Polo/NVbot examples may be used when pasted by a user or supplied through an approved review corpus.

Ralph still needs these integrations for fuller structured synthesis:

- `INTERNAL_LLM_GATEWAY_URL`
- `INTERNAL_LLM_API_TOKEN`

## Test Flow

In Slack:

```text
status
```

Then:

```text
help
```

Then test multi-turn issue intake in the same DM/thread:

```text
login issue after password reset
```

Follow up:

```text
error says account locked, affects one user, started today
```

Expected until Glean/LLM are configured:

- the bot keeps the issue context
- the bot asks useful follow-up questions
- the bot uses CLI-retrieved source links when available
- the bot answers extractively from retrieved snippets when the internal LLM gateway is not configured
- the bot does not invent unsupported remediation
