# Slack Troubleshooting

Use this when `/ralph` or `@Ralph` does not respond.

## Fast Triage

1. Check whether Slack knows the command:

```text
/ralph Test
```

If Slack says `/ralph is not a valid command`, the backend has not received anything yet. The slash command is not installed in the workspace. Fix the Slack app configuration first:

- Slack app settings -> **App Manifest**
- If the editor is on **YAML**, paste `ops/slack-app-manifest.socket-mode.yaml`
- If the editor is on **JSON**, paste `ops/slack-app-manifest.socket-mode.json`
- Select **Save Changes**
- Go to **Install App**
- Select **Reinstall App** or request approval again

If the manifest editor is stuck or keeps reverting:

- Slack app settings -> **Socket Mode** -> confirm Socket Mode is **On**
- Slack app settings -> **Slash Commands** -> **Create New Command**
- Command: `/ralph`
- Request URL: leave blank for Socket Mode if Slack allows it
- Short description: `Find likely fixes, docs, owners, and next steps for support issues`
- Usage hint: `<ticket text, error, symptom, or incident context>`
- Select **Save**
- Go to **Install App** -> **Reinstall App** or request approval again

If `/ralph` appears under **Slash Commands** but Slack still says it is not valid:

- Go to **Install App** and select **Reinstall App** or **Request to Workspace Install**.
- If approval is required, the command will not work until the workspace admin approves the updated app install.
- Confirm you are testing in the same Slack workspace shown on the Slack API app page.
- After reinstall/approval, reload Slack and retry `/ralph Test`.

Socket Mode does not need a public Request URL. If Slack asks for one while configuring `/ralph`, make sure **Socket Mode** is enabled first or use the App Manifest page instead of manually creating the command.

2. Check the backend:

```bash
curl https://YOUR-RALPH-HOST/healthz
```

Expected: `ok` is `true`, and `slack_configured` is `true`.

3. Check the Slack delivery mode:

For the local Socket Mode pilot:

- **Socket Mode** must be on.
- **Event Subscriptions** must be on.
- **Event Subscriptions Request URL** should be blank/not required.
- **Slash Commands** must show `/ralph`.
- Reinstall the Slack app after changing scopes, event subscriptions, app home, or slash commands.

For the future HTTPS deployment:

- Slash command URL must be `https://YOUR-RALPH-HOST/slack/events`.
- Event Subscriptions request URL must be `https://YOUR-RALPH-HOST/slack/events`.
- Slack must show the URL as verified.

## If `/ralph` Works But `@Ralph` Does Not

- Invite the bot to the channel:

```text
/invite @Ralph
```

- Confirm the channel ID is included in `ALLOWED_SLACK_CHANNELS`.
- For a short dev-only proof, temporarily leave `ALLOWED_SLACK_CHANNELS` empty so every channel is allowed.
- Confirm the app has the `app_mentions:read` and `chat:write` bot scopes.
- Confirm Event Subscriptions includes `app_mention`.

Slack only sends `app_mention` events for conversations where the app is present or where the user invites the app as part of the mention.

## If Direct Messages Do Not Work

Direct messages to the bot are not delivered as `app_mention` events. The app must subscribe to `message.im` and include the `im:history` bot scope.

Also enable the app's Messages tab:

- Slack app settings -> **App Home**
- Turn on **Messages Tab**
- Allow users to send messages in the Messages tab

This repo's manifest now includes:

- `app_mention`
- `message.im`
- `message.mpim`
- `message.channels`
- `app_mentions:read`
- `im:history`
- `mpim:history`
- `channels:history`
- `chat:write`
- `users:read`
- `users:read.email`
- `files:read`
- `features.app_home.messages_tab_enabled: true`
- `features.app_home.messages_tab_read_only_enabled: false`

Do not add `message.app_home` for this MVP. Traditional Slack bot DMs and the App Home Messages tab use `message.im`.

Reinstall the Slack app after applying the manifest update.

## If Users Cannot Find Ralph In Slack Search

First confirm `/ralph Test` works for the user. If the slash command works but search does not, the backend is receiving Slack traffic and the remaining issue is Slack discovery metadata or workspace deployment.

Check the Slack app admin UI:

- **Basic Information > Display Information > App name** is `Ralph`
- **App Home > Bot/App display name** is `Ralph`
- **App Home > Messages tab** is on and users can send messages
- **Install App** has been reinstalled or re-approved after the rename
- On Enterprise Grid, Ralph has been added to that user's workspace, not just marked org-ready

Slack API token checks can still show the original internal bot username after a rename. That alone does not mean the backend is wrong. The practical pass/fail check is whether users in the target workspace can run `/ralph` and open the app profile named `Ralph`.

## If Slack Shows No Events In Backend Logs

Slack is not reaching the backend.

For Socket Mode, check:

- backend process is still running: `ps -p "$(cat .ralph.pid)" -o pid,cmd`
- Socket Mode is on in Slack app settings
- the `xapp-...` token is from the same Slack app and has `connections:write`
- `/ralph` exists under **Slash Commands**
- `app_mention` and `message.im` exist under **Event Subscriptions**
- the app was reinstalled after the latest manifest/scope/event changes

For HTTPS deployment, check:

- public/internal HTTPS routing
- request URL path `/slack/events`
- Slack signing secret
- app installation state
- workspace approval state
- Event Subscriptions enabled

## If Backend Logs Show Events But No Final Answer Appears

Check:

- `SLACK_BOT_TOKEN` is a bot token beginning with `xoxb-`
- the bot has `chat:write`
- the Slack user exists in `SLACK_TO_GLEAN_MAP_JSON`, or Slack identity lookup is enabled with `users:read` and `users:read.email`
- Glean and internal LLM settings are configured
- retrieved sources are accessible to that user
