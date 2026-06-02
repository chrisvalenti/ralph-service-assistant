# Add Ralph To Slack Quickly

Use this path for a private pilot. It uses Socket Mode so you do not need a public HTTPS endpoint first.

## 1. Create The Slack App

1. Go to [Your Slack Apps](https://api.slack.com/apps).
2. Select **Create New App**.
3. Choose **From an app manifest**.
4. Pick the target workspace.
5. Paste `ops/slack-app-manifest.socket-mode.yaml`.
6. Create the app.

If the app already exists, open **App Manifest**, paste `ops/slack-app-manifest.socket-mode.yaml`, save changes, then reinstall the app after the manifest update.

Slack has separate **JSON** and **YAML** manifest editor tabs. Paste `ops/slack-app-manifest.socket-mode.yaml` only on the **YAML** tab. If the **JSON** tab is selected, paste `ops/slack-app-manifest.socket-mode.json` instead.

The manifest must create `/ralph`. If Slack later says the command is not valid, the manifest was not saved/reinstalled or the command was not created in that workspace.

## Current Basic Information Screen Checklist

From **Basic Information**:

- Under **Display Information**, set app name to `Ralph`.
- Set short description to `Find likely fixes, docs, owners, and next steps for support issues`.
- Upload the Ralph icon if it is not already shown.
- Under **App-Level Tokens**, select **Generate Token and Scopes**.
- Name the token `ralph-socket`.
- Add the `connections:write` scope.
- Generate the token and save the `xapp-...` value as `SLACK_APP_TOKEN`.

Do not paste Slack tokens or secrets into chat, tickets, or source control.

## 2. Add The App-Level Token

1. In the Slack app settings, go to **Basic Information**.
2. Under **App-Level Tokens**, generate a token with:
   - `connections:write`
3. Save the generated `xapp-...` token as `SLACK_APP_TOKEN`.

## 3. Install To Workspace

1. Go to **OAuth & Permissions**.
2. Confirm the bot scopes include `commands`, `chat:write`, `app_mentions:read`, `im:history`, `users:read`, `users:read.email`, `files:read`, `mpim:history`, and `channels:history`.
3. Select **Install to Workspace** or **Request to Install** if admin approval is required.
4. Copy the **Bot User OAuth Token** beginning with `xoxb-`.
5. Save it as `SLACK_BOT_TOKEN`.

## 4. Add The Icon

Go to **Basic Information > Display Information** and upload the Ralph icon image.

## 5. Configure Local Pilot Environment

Create `.env` from `.env.example` and set at minimum:

```bash
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...
SLACK_SIGNING_SECRET=not-needed-for-socket-mode
ALLOWED_SLACK_CHANNELS=
SLACK_TO_GLEAN_MAP_JSON={"UYOURSLACKID":"your.email@example.com"}
ENABLE_SLACK_IDENTITY_LOOKUP=true
```

Leaving `ALLOWED_SLACK_CHANNELS` empty is acceptable for a short dev smoke test. Use channel IDs for any real pilot. `ENABLE_SLACK_IDENTITY_LOOKUP=true` lets Ralph resolve internal tester emails from Slack so `check my system` works for users beyond the static map.

## 6. Start The Bot In Socket Mode

After dependencies are installed:

```bash
python3 scripts/ralph_runtime.py start
python3 scripts/ralph_runtime.py status
```

If Glean or the internal LLM is not configured yet, Ralph should still prove Slack connectivity by posting a safe fallback instead of a source-backed fix. The Ralph supervisor keeps Watchman alive, and Watchman restarts Socket Mode when it is missing or fails smoke checks.

For an always-on Linux pilot host, install the supervisor as a user service after local startup is validated:

```bash
python3 scripts/ralph_runtime.py stop-supervisor
python3 scripts/install_ralph_user_service.py --install --enable
```

## 7. Invite And Test

For a broad tester pilot, org-readiness only makes the app eligible for Enterprise Grid deployment. It does not automatically make the app searchable or usable in every workspace. A Slack Org Admin still needs to add/approve Ralph for the target workspace(s).

Slack can keep the original internal bot username after a rename. For example, token checks may still show an older username such as `demo_app60`. That is not the user-facing name users should see. The visible/searchable pieces are:

- **Basic Information > Display Information > App name**: `Ralph`
- **App Home > Bot/App display name**: `Ralph`
- **App Manifest** saved from `ops/slack-app-manifest.socket-mode.yaml`
- **Install App** reinstalled or re-approved after the name, App Home, scopes, events, or slash commands change
- **Org/workspace deployment** completed for every tester workspace

For Enterprise Grid rollout, send the Slack admin to the app workspace-add page for the Ralph app and ask them to grant it to the tester workspace(s). If the app ID or enterprise ID changes, replace those URL parts:

```text
https://app.slack.com/manage/E04MHQAEP1A/integrations/profile/A0B32JBBTQE/workspaces/add
```

Fast tester path:

1. In Slack app settings, confirm **Enable org-readiness** is on.
2. Ask a Slack Org Admin to add Ralph to the tester workspace, starting with `NVIDIA Internal`.
3. Reinstall the app after changing org-readiness, scopes, App Home, slash commands, or event subscriptions.
4. Have testers verify the slash command first:

```text
/ralph what is ZTNA?
```

If Slack says `/ralph is not a valid command`, the app is not installed/approved in that tester's workspace yet, or the app was not reinstalled after the command was added.

If users cannot find Ralph by searching Slack, use `/ralph` for the first test and confirm with the Slack admin that the app was granted to that user's workspace. DM/app search only works after the app is installed/granted in the workspace and App Home messages are enabled.

For personal DM, open Slack and search for the app:

```text
Ralph
```

Open the app, click the **Messages** tab, and send:

```text
INC123 login failing after password reset with account lock error
```

You can also send:

```text
status
```

```text
help
```

Ralph keeps short in-memory context in the same DM/thread so users can add details over multiple messages.

For channels, Slack requires the app to be present in the channel before it can read/respond to mentions. In the pilot channel:

```text
/invite @Ralph
```

Then test:

```text
@Ralph INC123 login failing after password reset with account lock error
```

Also test the slash command:

```text
/ralph INC123 login failing after password reset with account lock error
```

If Slack says the command is not valid, return to **App Manifest**, paste `ops/slack-app-manifest.socket-mode.yaml`, save, and reinstall the app. Do not add a Request URL for the Socket Mode pilot.

Expected pilot behavior:

- Ralph posts one short working notice, then edits that same Slack message into the final answer.
- If enterprise CLI retrieval finds sources, it returns source-backed extractive guidance.
- If FleetDM is authenticated and the request includes a hostname, it can include read-only device health context.
- If the internal LLM gateway is not configured, it avoids full synthesis and cites retrieved snippets directly.
- If no source supports the issue, it returns a safe fallback.
- CLI retrieval fans out across the configured read-only sources in parallel and is restricted to read-only search commands.

## 8. Move From Pilot To Production

For production, deploy the container internally and use `ops/slack-app-manifest.yaml` with HTTPS request URLs instead of Socket Mode.
