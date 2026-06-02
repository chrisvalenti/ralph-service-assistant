from __future__ import annotations

from ralph.config import Settings


def render_runtime_status(settings: Settings) -> str:
    checks = [
        ("Slack bot token", bool(settings.slack_bot_token)),
        ("Socket Mode app token", bool(settings.slack_app_token)),
        ("Slack-to-Glean identity map", bool(settings.slack_to_glean_map)),
        ("FleetDM retrieval", settings.fleetdm_configured),
        ("CLI retrieval", settings.cli_retrieval_configured),
        ("Glean API retrieval", settings.glean_configured),
        ("Internal LLM gateway", settings.llm_configured),
        ("Answer context budget", settings.answer_context_source_limit > 0 and settings.answer_context_total_chars > 0),
        ("Extractive answer fallback", settings.enable_extractive_answer_fallback),
        ("Conversation context", settings.conversation_context_enabled),
        ("Safe learning signals", settings.learning_signals_enabled),
    ]
    lines = [f"*{settings.bot_display_name} status:*"]
    for label, ok in checks:
        marker = "OK" if ok else "Missing"
        lines.append(f"- {label}: {marker}")

    if not settings.cli_retrieval_configured and not settings.glean_configured:
        lines.append("")
        lines.append("I can collect issue context and ask follow-up questions now, but source-backed remediation needs CLI retrieval or Glean API retrieval configured.")
    elif not settings.llm_configured:
        lines.append("")
        lines.append("I can retrieve sources and answer extractively now. The internal LLM gateway is still needed for fuller structured synthesis.")

    return "\n".join(lines)


def render_help_text(bot_display_name: str = "Ralph") -> str:
    return "\n".join(
        [
            f"*{bot_display_name} is up and ready*",
            "Yep, I’m running and ready to help with device health, access issues, troubleshooting, software questions, and source-backed next steps.",
            "",
            "*How to work with me*",
            "- Send the affected system, exact error, user impact, timestamp, and recent changes.",
            "- I’ll ask focused follow-up questions and keep context in the same DM/thread while we triage.",
            "- You can paste Polo or NVbot diagnostic output; I’ll treat it as context and validate fixes against sources.",
            "- Codex, SSH, and MCP health checks are requester-local only; I will not inspect another user's Codex runtime.",
            "- I route by intent first so I can search fewer sources, respond faster, and keep the answer clean.",
            "- I log redacted source gaps for review so the knowledge base can grow safely.",
            "- I will not recommend a fix unless accessible sources support it.",
            "- Use `status` to see whether retrieval and answer generation are configured.",
        ]
    )
