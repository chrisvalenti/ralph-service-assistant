# Slack Setup Execution Checklist

Use this checklist to get Ralph responding in Slack as fast as possible.

## Current State

- Slack app shell exists.
- Icon is uploaded.
- Local repo has a Socket Mode runner.
- Local repo does not include live Slack tokens.

## What Must Happen In Slack UI

These actions expose secrets and must be done in the Slack app admin page:

1. **Basic Information > Display Information**
   - App name: `Ralph`
   - Short description: `Find likely fixes, docs, owners, and next steps for support issues`
2. **App Home**
   - Bot/App display name: `Ralph`
   - Messages tab: on
   - Users can send messages: on
3. **Basic Information > App-Level Tokens**
   - Generate token named `ralph-socket`
   - Add scope `connections:write`
   - Save the generated `xapp-...` value as `SLACK_APP_TOKEN`
4. **App Manifest**
   - If the editor is on **YAML**, paste `ops/slack-app-manifest.socket-mode.yaml`
   - If the editor is on **JSON**, paste `ops/slack-app-manifest.socket-mode.json`
   - Save changes
   - Confirm **Slash Commands** shows `/ralph`
   - Confirm **Event Subscriptions** includes `app_mention` and `message.im`
   - Leave Request URL blank for the Socket Mode pilot
5. **Install App** or **OAuth & Permissions**
   - Install or request install
   - Save the Bot User OAuth Token `xoxb-...` as `SLACK_BOT_TOKEN`
6. Reinstall the app after manifest/scope/event/name changes.

Slack may keep the original internal bot username after a rename. Treat user-facing discovery as fixed only when the Slack UI shows `Ralph` in the app profile and users in the target workspace can open the app or run `/ralph`.

## If The Manifest Editor Is Stuck

Skip the manifest editor and create the slash command manually:

1. Go to **Socket Mode** and confirm it is **On**.
2. Go to **Slash Commands**.
3. Select **Create New Command**.
4. Set **Command** to `/ralph`.
5. Leave **Request URL** blank for Socket Mode if Slack allows it.
6. Set **Short Description** to `Find likely fixes, docs, owners, and next steps for support issues`.
7. Set **Usage Hint** to `<ticket text, error, symptom, or incident context>`.
8. Save, then go to **Install App** and reinstall/request approval.

Also confirm:

- **OAuth & Permissions** has `commands`, `chat:write`, `app_mentions:read`, `im:history`, `users:read`, `users:read.email`, `files:read`, `mpim:history`, and `channels:history`.
- **Event Subscriptions** includes `app_mention`, `message.im`, `message.mpim`, and `message.channels`.
- **App Home** has the Messages tab on and allows users to send messages.

## Easiest Local Start

Run one command:

```bash
python3 start_here.py
```

Paste the `xapp-...` token and `xoxb-...` token into the terminal prompts. The tokens are hidden while you paste. The script saves `.env`, validates setup, and starts the bot.

Then in Slack:

```text
Open Ralph -> Messages
INC123 login failing after password reset
```

For channel mentions, Slack requires the app to be in that channel first:

```text
/invite @Ralph
@Ralph INC123 login failing after password reset
```

For the first smoke test, it is acceptable to leave `ALLOWED_SLACK_CHANNELS` empty. For any real pilot, set it to specific Slack channel IDs.
