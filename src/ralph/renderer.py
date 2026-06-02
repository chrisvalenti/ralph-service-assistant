from __future__ import annotations

from datetime import datetime, timezone
import json
import re

from ralph.hostnames import extract_host_identifier
from ralph.models import BotResponse, ClaimType, Confidence, Source
from ralph.source_policy import (
    is_external_source,
    is_internal_source,
    is_low_trust_external_source,
    is_trusted_external_source,
    order_sources_internal_first,
)
from ralph.system_standards import driver_update_guidance


SECTION_DIVIDER = "────────────────────"


def render_slack_response(response: BotResponse) -> str:
    if response.intent_label == "resolution_update":
        claims = [claim for claim in response.answer.claims if claim.allowed]
        message = _clean_claim(claims[0].claim) if claims else "Marked this thread as resolved."
        return f"*Resolved*\n{message}"

    if response.intent_label == "device_lookup":
        user_devices_source = _fleet_user_devices_source(response.sources)
        if user_devices_source:
            return _render_fleet_user_devices_response(user_devices_source)
        if response.fallback_reason in {"insufficient ticket detail", "no relevant source match", "retrieval failed", "identity mapping missing"}:
            return _render_user_devices_missing(response)

    if response.intent_label == "device_health":
        fleet_source = _fleet_source(response.sources)
        if fleet_source:
            return _render_fleet_health_response(fleet_source, response.context_text)
        if _device_health_missing_record(response):
            return _render_device_health_missing(response)

    if response.intent_label == "codex_health":
        codex_source = _codex_health_source(response.sources)
        if codex_source:
            return _render_codex_health_response(codex_source)

    answer = response.answer
    sources = {source.id: source for source in response.sources}

    if response.intent_label == "simple_question":
        return _render_quick_answer(response, sources)

    if _is_guided_issue(response):
        return _render_guided_issue_response(response, sources)

    sections: list[str] = [f"*{_render_title(response)}*"]
    possible_causes = _claims_by_type(answer.claims, ClaimType.HYPOTHESIS)
    steps = _claims_by_type(answer.claims, ClaimType.RECOMMENDED_STEP)
    questions = _claims_by_type(answer.claims, ClaimType.QUESTION)
    escalations = _claims_by_type(answer.claims, ClaimType.ESCALATION)

    if response.fallback_reason:
        sections.append(_render_fallback_status(response.fallback_reason))

    if possible_causes:
        sections.append(":mag: *What I found*\n" + _render_claims(possible_causes, sources))

    if steps:
        sections.append(":white_check_mark: *Do this*\n" + _render_numbered_claims(steps, sources))

    source_section = _render_source_sections(_cited_sources(answer.claims, sources))
    if source_section:
        sections.append(source_section)

    owner = answer.escalation_owner
    if owner or escalations:
        escalation_lines = _render_claims(escalations, sources) if escalations else f"- Escalate to {owner} with the ticket context."
        sections.append(":arrow_up: *Escalation*\n" + escalation_lines)

    if questions:
        sections.append(":question: *Need from you*\n" + _render_claims(questions[:2], sources))

    return "\n\n".join(sections)


def _render_quick_answer(response: BotResponse, sources: dict[str, Source]) -> str:
    answer = response.answer
    claims = _claims_by_type(answer.claims, ClaimType.HYPOTHESIS) or _claims_by_type(answer.claims, ClaimType.RECOMMENDED_STEP)
    sections = ["*Quick Answer*"]
    if response.fallback_reason:
        sections.append(_render_fallback_status(response.fallback_reason))
    if claims:
        sections.append(_clean_claim(claims[0].claim, max_chars=360))
    questions = _claims_by_type(answer.claims, ClaimType.QUESTION)
    if questions:
        sections.append(":question: *Need from you*\n" + _render_claims(questions[:1], sources))
    source_section = _render_source_sections(_cited_sources(answer.claims, sources))
    if source_section:
        sections.append(source_section)
    return "\n\n".join(sections)


def _render_guided_issue_response(response: BotResponse, sources: dict[str, Source]) -> str:
    answer = response.answer
    title = _render_title(response)
    causes = _claims_by_type(answer.claims, ClaimType.HYPOTHESIS)
    steps = _claims_by_type(answer.claims, ClaimType.RECOMMENDED_STEP)
    questions = _claims_by_type(answer.claims, ClaimType.QUESTION)
    escalations = _claims_by_type(answer.claims, ClaimType.ESCALATION)
    cited_sources = _cited_sources(answer.claims, sources)
    context_text = response.context_text or ""

    fleet_source = _fleet_source(response.sources)
    fleet_issue_response = _render_fleet_issue_continuation(fleet_source, context_text, response.intent_label)
    if fleet_issue_response:
        return fleet_issue_response

    display_response = _render_display_issue_response(response, title, context_text)
    if display_response:
        return display_response

    steps = _drop_claims_that_repeat_known_context(steps, response.intent_label, context_text)
    questions = _drop_claims_that_repeat_known_context(questions, response.intent_label, context_text)

    sections: list[str] = [f"*{title}*"]

    next_check = _render_next_check(response, questions, escalations, sources)
    if next_check:
        sections.append("*Next check:*\n" + next_check)

    if steps:
        sections.append("*Try this:*\n" + _render_priority_steps(steps, sources))

    why = _render_why(causes, response.fallback_reason, cited_sources)
    if why:
        sections.append("*Why:*\n" + why)

    escalate = _render_escalate_if(response, escalations)
    if escalate:
        sections.append("*Escalate if:*\n" + escalate)

    return "\n\n".join(section for section in sections if section.strip())


def _render_display_issue_response(response: BotResponse, title: str, context_text: str) -> str:
    if response.intent_label != "endpoint_peripheral" or not _is_display_issue(context_text):
        return ""
    target = _display_target(context_text)
    if not target:
        return ""

    fleet_source = _fleet_source(response.sources)
    fleet_context = _fleet_issue_context_line(fleet_source) if fleet_source else ""
    host_known = bool(_has_host_identifier(context_text))
    if target == "external":
        next_check = (
            f"- {fleet_context} Since the flicker is on the external monitor, isolate the display path first."
            if fleet_context
            else "- Check the Fleet/device record for recent display driver, dock, reboot, or hardware signals."
            if host_known
            else "- Send the hostname so I can check device health, GPU/display driver state, and dock context."
        )
        steps = [
            "Reseat the cable/dock and test a direct laptop-to-monitor connection or a different cable/port.",
            "Set the monitor to a supported refresh rate/resolution; temporarily disable HDR or variable refresh if enabled.",
            "If it started after an update or dock change, reboot once and retest before escalating.",
        ]
        why = "- External-only flicker usually points to the cable, dock, port path, refresh-rate mismatch, or GPU/display driver state."
        escalate = "- It reproduces with another cable/dock/monitor, affects the built-in screen too, or the device record shows driver/hardware errors."
    elif target == "built-in":
        next_check = (
            f"- {fleet_context} Since this is on the built-in panel, check display driver, OS update, and reboot state next."
            if fleet_context
            else "- Check the Fleet/device record for display driver, OS update, reboot, and hardware signals."
            if host_known
            else "- Send the hostname so I can check display driver, OS update, reboot, and hardware signals."
        )
        steps = [
            "Reboot once, then confirm whether flicker starts before login or only after the desktop loads.",
            "Check OS/display driver updates and test with the external monitor disconnected.",
        ]
        why = "- Built-in-screen flicker points more toward panel, GPU/display driver, OS update, or power-state behavior."
        escalate = "- Flicker appears before login, persists after reboot, or the device record shows display or hardware errors."
    else:
        next_check = (
            f"- {fleet_context} Since both displays are involved, check GPU/display driver, OS update, and reboot state next."
            if fleet_context
            else "- Check the Fleet/device record for GPU/display driver, OS update, reboot, and hardware signals."
            if host_known
            else "- Send the hostname so I can check GPU/display driver, OS update, reboot, and hardware signals."
        )
        steps = [
            "Reboot once and retest with only the built-in display, then only the external monitor.",
            "Update OS/display drivers and remove the dock from the path while testing.",
        ]
        why = "- Flicker on both displays is more likely GPU/display driver, OS update, or hardware path than a single monitor cable."
        escalate = "- Both displays keep flickering after reboot and driver/update checks, or Fleet shows hardware/driver failures."

    return "\n\n".join(
        section
        for section in (
            f"*{title if title != 'Device Issue' else 'Display / Dock Troubleshooting'}*",
            "*Next check:*\n" + next_check,
            "*Try this:*\n" + "\n".join(f"{index}. {step}" for index, step in enumerate(steps, start=1)),
            "*Why:*\n" + why,
            "*Escalate if:*\n" + escalate,
            _fleet_reporting_footer_from_source(fleet_source) if fleet_source else "",
        )
        if section
    )


def _render_guided_fallback(response: BotResponse, cited_sources: tuple[Source, ...]) -> str:
    reason = response.fallback_reason or ""
    if reason == "retrieval failed":
        return "I could not pull a verified path yet. I can still narrow it with the next detail."
    if reason == "no relevant source match":
        if cited_sources:
            return "I found related material, but nothing close enough to call a fix yet."
        return "I do not have enough matching guidance to call the fix yet."
    if reason == "validation gate failed":
        return "I need one more detail before I can give the clean path."
    if reason in {"insufficient ticket detail", "ambiguous access target"}:
        return _render_fallback_status(reason)
    if reason == "conflicting or superseded sources detected":
        return "The sources do not agree, so I am not choosing a fix yet."
    return _render_fallback_status(reason)


def _render_why(claims, fallback_reason: str | None, cited_sources: tuple[Source, ...]) -> str:
    if claims:
        return "- " + _clean_claim(claims[0].claim, max_chars=220)
    if fallback_reason in {"insufficient ticket detail", "ambiguous access target"}:
        return "- The issue is missing the detail that determines the right path."
    if fallback_reason == "retrieval failed":
        return "- I could not verify the path from available context yet."
    if fallback_reason == "no relevant source match":
        return "- I do not have enough relevant context to call a fix yet."
    if cited_sources:
        return "- The retrieved context points to a focused next check, not a confirmed fix yet."
    return ""


def _meaning_signal(response: BotResponse, causes, steps) -> str:
    if response.fallback_reason:
        return ":large_yellow_circle:"
    if causes and not steps:
        return ":large_yellow_circle:"
    return ":large_green_circle:"


def _render_priority_steps(claims, sources: dict[str, Source]) -> str:
    lines = []
    for index, claim in enumerate(claims[:3], start=1):
        lines.append(f"{index}. {_clean_claim(claim.claim, max_chars=220)}")
    return "\n".join(lines)


def _drop_claims_that_repeat_known_context(claims, intent_label: str | None, context_text: str):
    if not context_text:
        return claims
    return [
        claim
        for claim in claims
        if not _claim_repeats_known_context(claim.claim, intent_label, context_text)
    ]


def _claim_repeats_known_context(claim_text: str, intent_label: str | None, context_text: str) -> bool:
    claim = claim_text.lower()
    context = context_text.lower().replace("built in", "built-in")
    if intent_label == "endpoint_peripheral" and _display_target(context):
        repeated_display = (
            "which display is affected",
            "confirm whether the flicker is on",
            "built-in display, an external monitor, or both",
            "built-in screen, external monitor, or both",
            "whether it affects the built-in",
        )
        return any(phrase in claim for phrase in repeated_display)
    if intent_label == "app_notification" and any(platform in context for platform in (" mac", "macos", " windows")):
        return "which platform is affected" in claim
    return False


def _render_next_check(response: BotResponse, questions, escalations, sources: dict[str, Source]) -> str:
    if questions:
        return f"- {_clean_claim(questions[0].claim, max_chars=220)}"
    elif response.intent_label == "endpoint_power_boot":
        return "- Verify whether the device shows power signs and where startup stops."
    elif response.intent_label == "endpoint_peripheral":
        return "- Verify the affected device, exact error, and whether it fails on built-in hardware, external hardware, or both."
    elif response.intent_label == "endpoint_performance":
        return "- Verify the hostname, time window, and whether CPU, memory, disk, heat, or battery is the symptom."
    elif response.intent_label == "network_access":
        return "- Verify the network path, exact connection state, location, and whether this is one device or multiple users."
    elif response.intent_label == "app_notification":
        return "- Verify the app, platform, Focus/DND state, alert volume, and selected output device."
    elif response.intent_label == "access_issue":
        return "- Verify what access is lost and the exact error the user sees."
    elif response.intent_label == "document_access":
        return "- Verify the exact file/site link, expected access, and permission error."
    elif response.intent_label == "data_platform":
        return "- Verify the workspace, job/query/table, exact error, and time window."
    elif response.intent_label == "service_management":
        return "- Verify the ticket number, affected service, and current assignment group."
    elif response.intent_label == "runbook_lookup":
        return "- Verify the service or runbook area before choosing a fix."

    if response.sources:
        return "- Verify the user-visible result after the first action, then continue from that state."

    return ""


def _render_escalate_if(response: BotResponse, escalations) -> str:
    if escalations:
        return f"- {_clean_claim(escalations[0].claim, max_chars=220)}"
    if response.answer.escalation_owner:
        return f"- Local checks fail or impact is urgent; route to {response.answer.escalation_owner} with the thread context."

    defaults = {
        "endpoint_power_boot": "- No power signs, repeated recovery failures, or BitLocker/recovery blocks remain after the first checks.",
        "endpoint_peripheral": "- The issue affects built-in and external hardware, or device health shows a driver/hardware failure.",
        "endpoint_performance": "- Resource pressure, overheating, or disk pressure persists after the first cleanup/restart path.",
        "app_notification": "- App and OS notification settings are correct but alerts still fail, especially for multiple users.",
        "network_access": "- Multiple users are affected, VPN/DNS/routing is failing, or the user cannot reach required corporate resources.",
        "access_issue": "- The exact error points to permissions, identity, compliance, or service ownership outside the help-desk path.",
        "identity_access": "- Password/MFA/account state checks do not restore access or multiple users are affected.",
        "document_access": "- The user should have access but permissions still deny after owner/share checks.",
        "data_platform": "- The failure is a production job, shared dashboard, data freshness, or permissions issue outside first-line support.",
        "service_management": "- The ticket is high-impact, recurring, or lacks a clear owner after lookup.",
        "runbook_lookup": "- The runbook conflicts with current service ownership or does not match the symptom.",
        "general_service_desk": "- The issue is high-impact, recurring, security-sensitive, or needs an owning team decision.",
    }
    return defaults.get(response.intent_label or "", "")


def _claims_by_type(claims, claim_type: ClaimType):
    return [claim for claim in claims if claim.allowed and claim.type == claim_type]


def _is_guided_issue(response: BotResponse) -> bool:
    return response.intent_label in {
        "endpoint_power_boot",
        "access_issue",
        "identity_access",
        "network_access",
        "endpoint_peripheral",
        "endpoint_performance",
        "app_notification",
        "document_access",
        "runbook_lookup",
        "service_management",
        "data_platform",
        "general_service_desk",
    }


def _render_claims(claims, sources: dict[str, Source]) -> str:
    lines = []
    for claim in claims:
        lines.append(f"- {_clean_claim(claim.claim)}")
    return "\n".join(lines)


def _render_numbered_claims(claims, sources: dict[str, Source]) -> str:
    lines = []
    for index, claim in enumerate(claims[:3], start=1):
        lines.append(f"{index}. {_clean_claim(claim.claim)}")
    return "\n".join(lines)


def _render_citations(source_ids: tuple[str, ...], sources: dict[str, Source]) -> str:
    links = []
    for source_id in source_ids:
        source = sources.get(source_id)
        if source and source.url:
            links.append(f"<{source.url}|{source.title}>")
    if not links:
        return ""
    return "(" + ", ".join(links) + ")"


def _render_sources(sources: tuple[Source, ...]) -> str:
    return _render_source_lines(sources)


def _render_source_sections(sources: tuple[Source, ...]) -> str:
    ordered_sources = order_sources_internal_first(sources)
    internal_sources = tuple(source for source in ordered_sources if is_internal_source(source))
    external_sources = tuple(
        source for source in ordered_sources
        if is_external_source(source) and is_trusted_external_source(source) and not is_low_trust_external_source(source)
    )

    sections: list[str] = []
    internal_lines = _render_source_lines(internal_sources)
    if internal_lines:
        sections.append(":link: *Internal sources*\n" + internal_lines)
        return "\n\n".join(sections)

    external_lines = _render_source_lines(external_sources)
    if external_lines:
        label = "Trusted vendor reference"
        sections.append(f":link: *{label}*\n" + external_lines)

    return "\n\n".join(sections)


def _render_compact_source_section(sources: tuple[Source, ...]) -> str:
    ordered_sources = order_sources_internal_first(sources)
    internal_sources = tuple(source for source in ordered_sources if is_internal_source(source))
    external_sources = tuple(
        source for source in ordered_sources
        if is_external_source(source) and is_trusted_external_source(source) and not is_low_trust_external_source(source)
    )
    selected = (internal_sources or external_sources)[:1]
    lines = _render_source_lines(selected)
    if not lines:
        return ""
    label = "Internal source" if internal_sources else "Trusted source"
    return f":link: *{label}*\n{lines}"


def _render_source_lines(sources: tuple[Source, ...]) -> str:
    unique_by_url: dict[str, Source] = {}
    for source in sources:
        if source.url:
            unique_by_url.setdefault(source.url, source)

    lines = []
    for source in tuple(unique_by_url.values())[:3]:
        lines.append(f"- <{source.url}|{source.title}>")
    return "\n".join(lines)


def _join_with_dividers(sections: list[str]) -> str:
    cleaned = [section for section in sections if section.strip()]
    return f"\n\n{SECTION_DIVIDER}\n\n".join(cleaned)


def _render_fleet_health_response(source: Source, context_text: str = "") -> str:
    issue_response = _render_fleet_issue_continuation(source, context_text, "device_health")
    if issue_response:
        return issue_response

    fields = _fleet_fields(source)
    host = fields.get("fleet host") or _first_host((source,)) or "device"
    platform = _title_value(fields.get("platform"))
    os_value = fields.get("os")
    model = fields.get("model")
    status = fields.get("status")

    sections = [
        f":computer: *System Health - {host}*",
        _fleet_intro(host, model, platform, status),
    ]

    warnings = _fleet_warning_lines(fields)
    sections.append(":warning: *Warnings*\n" + "\n".join(warnings or ["- No Fleet health warnings returned."]))

    good_news = _fleet_good_news_lines(fields)
    if good_news:
        sections.append(":white_check_mark: *Good News*\n" + "\n".join(good_news))

    recommendations = _fleet_recommendation_lines(fields, bool(warnings))
    sections.append(":clipboard: *Recommendations*\n" + "\n".join(recommendations))

    source_line = f":link: *Source*\n- <{source.url}|FleetDM device record>"
    if source.freshness:
        source_line += f"\n- Last Fleet update: {_format_timestamp(source.freshness)}"
    sections.append(source_line)

    sections.append(_fleet_reporting_footer(host, model, platform, os_value, status))

    return _join_with_dividers(sections)


def _render_fleet_issue_continuation(source: Source | None, context_text: str, intent_label: str | None) -> str:
    if source is None or not context_text:
        return ""

    family = _fleet_issue_family(intent_label, context_text)
    if not family:
        return ""

    if family == "display":
        return _render_fleet_display_continuation(source, context_text)
    if family == "boot":
        return _render_fleet_boot_continuation(source)
    if family == "performance":
        return _render_fleet_performance_continuation(source, context_text)
    if family == "notification":
        return _render_fleet_notification_continuation(source, context_text)
    if family == "network":
        return _render_fleet_network_continuation(source, context_text)
    if family == "access":
        return _render_fleet_access_continuation(source, context_text)
    return ""


def _render_fleet_display_continuation(source: Source, context_text: str) -> str:
    target = _display_target(context_text)
    if not target:
        return ""

    fleet_context = _fleet_issue_context_line(source)
    footer = _fleet_reporting_footer_from_source(source)
    vendor_step = _fleet_driver_update_step(source, "display")

    if target == "external":
        next_check = f"- {fleet_context} Since the flicker is on the external monitor, isolate the display path first."
        steps = [
            "Bypass the dock and connect directly to the monitor, or try a known-good cable/port.",
            "Set the monitor to native resolution at 60 Hz; temporarily disable HDR or variable refresh if enabled.",
            vendor_step or "Reboot once if this started after a dock, Windows, BIOS, or display-driver update.",
        ]
        why = "- External-only flicker usually points to the cable, dock, port, refresh-rate, or display-driver path before the laptop panel itself."
        escalate = "- It reproduces with a known-good cable/monitor, affects the built-in display too, or Fleet later shows display driver/hardware failures."
    elif target == "built-in":
        next_check = f"- {fleet_context} Since this is on the built-in panel, check driver, OS update, and reboot state first."
        steps = [
            "Reboot once, then note whether flicker starts before login or only after Windows loads.",
            "Disconnect external displays/docks and retest the built-in panel by itself.",
            vendor_step or "Check OS/display driver updates before treating this as panel hardware.",
        ]
        why = "- Built-in-panel flicker points more toward display driver, OS update, power state, or panel hardware."
        escalate = "- It flickers before login, persists after reboot/update checks, or Fleet later shows display driver/hardware failures."
    else:
        next_check = f"- {fleet_context} Since both displays are involved, check GPU/display driver and OS state first."
        steps = [
            "Reboot once and retest with only the built-in display, then only the external monitor.",
            "Remove the dock from the path and check Windows/display driver updates.",
            vendor_step or "Capture when the flicker starts: pre-login, after login, after sleep, or under load.",
        ]
        why = "- Flicker on both displays is more likely GPU/display driver, OS update, or hardware path than one monitor cable."
        escalate = "- Both displays keep flickering after reboot and driver/update checks, or Fleet later shows hardware/driver failures."

    return "\n\n".join(
        section
        for section in (
            "*Display / Dock Troubleshooting*",
            "*Next check:*\n" + next_check,
            "*Try this:*\n" + "\n".join(f"{index}. {step}" for index, step in enumerate(steps, start=1)),
            "*Why:*\n" + why,
            "*Escalate if:*\n" + escalate,
            footer,
        )
        if section
    )


def _render_fleet_boot_continuation(source: Source) -> str:
    fleet_context = _fleet_issue_context_line(source)
    footer = _fleet_reporting_footer_from_source(source)
    return _render_operational_card(
        "Boot / Power Troubleshooting",
        f"- {fleet_context} Use that as timeline context, then verify where startup actually stops.",
        (
            "Check power signs first: charging LED, fan, keyboard backlight, and whether the display lights at all.",
            "If it powers on but Windows will not load, try one clean reboot and note the exact stop point: logo, spinner, BitLocker, recovery, blue screen, or black screen.",
            "Remove docks/peripherals and AC-cycle the device before moving to recovery or hardware escalation.",
        ),
        "- Fleet can confirm the device's last known state, but the visible boot stage determines whether this is power, firmware, Windows, or hardware.",
        "- No power signs, repeated recovery/BitLocker blocks, pre-login black screen, or the device stays offline after power checks.",
        footer,
    )


def _render_fleet_performance_continuation(source: Source, context_text: str) -> str:
    fleet_context = _fleet_issue_context_line(source)
    footer = _fleet_reporting_footer_from_source(source)
    symptom = _performance_symptom(context_text)
    vendor_step = _fleet_driver_update_step(source, "performance")
    if symptom == "thermal":
        next_check = f"- {fleet_context} Check heat, fan, battery, and top processes next."
        steps = (
            "Have the user close heavy apps they are not using and keep the laptop on a hard surface.",
            "Check top CPU/memory consumers and whether the fan or heat spike started after an update, docking change, or video call.",
            vendor_step or "Restart if uptime is high or the device feels sluggish after the first cleanup.",
        )
        why = "- Heat usually follows CPU/GPU load, blocked airflow, battery charging, or stale driver/power state."
    else:
        next_check = f"- {fleet_context} Check the active resource pressure before guessing at hardware."
        steps = (
            "Check top CPU and memory consumers for the reported time window.",
            "Verify disk free space and whether the user is on battery, docked, or in a video call.",
            "Restart only after capturing the active culprit if the issue is happening right now.",
        )
        why = "- Slowness is usually process pressure, memory pressure, disk pressure, update activity, or stale uptime before hardware."
    return _render_operational_card(
        "Performance Check",
        next_check,
        steps,
        why,
        "- Resource pressure stays high after closing the culprit apps, disk is low, thermal throttling persists, or multiple users report the same behavior.",
        footer,
    )


def _render_fleet_notification_continuation(source: Source, context_text: str) -> str:
    fleet_context = _fleet_issue_context_line(source)
    footer = _fleet_reporting_footer_from_source(source)
    app = _mentioned_app(context_text) or "the app"
    platform = _mentioned_platform(context_text)
    vendor_step = _fleet_driver_update_step(source, "audio")
    platform_step = (
        f"Check {platform} notification permission for {app}, Focus/DND, alert volume, and selected output device."
        if platform
        else f"Check OS notification permission for {app}, Focus/DND, alert volume, and selected output device."
    )
    return _render_operational_card(
        "Notification Check",
        f"- {fleet_context} For {app} notifications, confirm the app setting and OS setting agree.",
        (
            f"Open {app} notification settings and make sure sound/alerts are enabled.",
            platform_step,
            vendor_step if "sound" in context_text.lower() and vendor_step else f"Quit and reopen {app}, then send one test notification or message.",
        ),
        "- Notification failures usually come from app settings, OS notification permission, Focus/DND, alert volume, or the app not running.",
        "- App and OS settings are correct but notifications still fail, or multiple users report the same notification path.",
        footer,
    )


def _render_fleet_network_continuation(source: Source, context_text: str) -> str:
    fleet_context = _fleet_issue_context_line(source)
    footer = _fleet_reporting_footer_from_source(source)
    if _mentions_vpn(context_text):
        title = "VPN / Network Check"
        next_check = f"- {fleet_context} Check VPN tunnel state, route, DNS, and whether the drop matches sleep/wake or Wi-Fi roaming."
        steps = (
            "Confirm VPN says connected and corporate sites resolve.",
            "Check whether Wi-Fi changed networks, signal is weak, or the device woke from sleep right before the drop.",
            "Disconnect/reconnect VPN once, then capture the timestamp if it drops again.",
        )
        why = "- VPN drops usually come from Wi-Fi roaming, sleep/wake, DNS/routing state, idle timeout, or the VPN client restarting."
        escalate = "- VPN reconnect fails, DNS/routes stay broken after reconnect, or multiple users hit the same gateway or location."
    else:
        title = "Network Check"
        next_check = f"- {fleet_context} Check the network path: Wi-Fi, VPN, DNS, and the exact resource that fails."
        steps = (
            "Confirm Wi-Fi/ethernet is connected and whether VPN is required for the target resource.",
            "Test one internal site and one public site to split internet vs corporate access.",
            "Capture the exact error, location, and whether another device on the same network works.",
        )
        why = "- Network issues need the failing path first: local network, VPN, DNS, routing, or the target service."
        escalate = "- Multiple users are affected, VPN/DNS is broken, or the required corporate resource remains unreachable after reconnect."
    return _render_operational_card(title, next_check, steps, why, escalate, footer)


def _render_fleet_access_continuation(source: Source, context_text: str) -> str:
    fleet_context = _fleet_issue_context_line(source)
    footer = _fleet_reporting_footer_from_source(source)
    return _render_operational_card(
        "Access Check",
        f"- {fleet_context} Check whether this is app permission, identity, VPN, or device posture.",
        (
            "Confirm the exact app/site and the error text the user sees.",
            "Check whether the user is on VPN/corporate network if the app requires it.",
            "If access is device-gated, verify compliance/posture before routing to the app owner.",
        ),
        "- Access issues split fastest by path: identity, permissions, network/VPN, device compliance, or the target app itself.",
        "- The user should have access but is denied after identity/network/posture checks, or more than one user is affected.",
        footer,
    )


def _render_operational_card(
    title: str,
    next_check: str,
    steps: tuple[str, ...],
    why: str,
    escalate: str,
    footer: str = "",
) -> str:
    return "\n\n".join(
        section
        for section in (
            f"*{title}*",
            "*Next check:*\n" + next_check,
            "*Try this:*\n" + "\n".join(f"{index}. {step}" for index, step in enumerate(steps[:3], start=1)),
            "*Why:*\n" + why,
            "*Escalate if:*\n" + escalate,
            footer,
        )
        if section
    )


def _render_fleet_user_devices_response(source: Source) -> str:
    payload = _fleet_user_devices_payload(source)
    lookup = payload.get("lookup") or source.title.removeprefix("Fleet devices for ").strip()
    devices = [device for device in payload.get("devices", []) if isinstance(device, dict)]
    online = [device for device in devices if str(device.get("status", "")).lower() == "online"]
    offline = [device for device in devices if str(device.get("status", "")).lower() != "online"]

    sections = [
        "*Choose a device*",
        f"I found {len(devices)} Fleet device{'s' if len(devices) != 1 else ''} for `{lookup}`. Pick one and I'll check its health.",
    ]

    if online:
        sections.append("*Online devices*\n" + _render_device_list(online))
    if offline:
        sections.append("*Offline devices*\n_Shown for context only._\n" + _render_device_list(offline))
    if not devices:
        sections.append(":question: *Need from you*\n- I did not find Fleet devices for that user. Send the user's email address or exact username.")

    sections.append(f"_FleetDM read-only host search · <{source.url}|Open in Fleet>_")
    return _join_with_dividers(sections)


def _render_user_devices_missing(response: BotResponse) -> str:
    return "\n\n".join(
        [
            "*Choose a device*",
            "I'll check that. Send the username or email address so I can list the user's Fleet devices.",
            ":question: *Need from you*\n- Username or email, for example `cvalenti` or `cvalenti@nvidia.com`.",
        ]
    )


def _render_device_health_missing(response: BotResponse) -> str:
    if response.fallback_reason == "retrieval failed":
        return "\n\n".join(
            [
                ":computer: *System Health*",
                "I could not pull the Fleet health record yet.",
                ":question: *Need from you*\n- Confirm FleetDM auth is active, or paste the device health output.",
            ]
        )
    return "\n\n".join(
        [
            "*Choose a device*",
            "I'll check that. Send the hostname or device name so I can pull the Fleet health record.",
            ":question: *Need from you*\n- Hostname or device name, for example `NV-PF5NX157`.",
        ]
    )


def _cited_sources(claims, sources: dict[str, Source]) -> tuple[Source, ...]:
    cited: list[Source] = []
    seen: set[str] = set()
    for claim in claims:
        for source_id in claim.source_ids:
            source = sources.get(source_id)
            if not source or source_id in seen:
                continue
            seen.add(source_id)
            cited.append(source)
    return tuple(cited)


def _render_title(response: BotResponse) -> str:
    if response.intent_label == "device_health":
        host = _first_host(response.sources)
        if host:
            return f"System Health - {host}"
    if response.intent_label == "endpoint_peripheral":
        source_text = " ".join((source.title + " " + source.snippet).lower() for source in response.sources)
        if "camera" in source_text or "webcam" in source_text:
            return "Camera Troubleshooting"
        if "microphone" in source_text or "audio" in source_text or "speaker" in source_text:
            return "Audio Troubleshooting"
        if "keyboard" in source_text or "input" in source_text or "hid" in source_text:
            return "Keyboard / Input Troubleshooting"
        if "dock" in source_text or "monitor" in source_text or "display" in source_text:
            return "Display / Dock Troubleshooting"
    if response.intent_label == "network_access":
        source_text = " ".join((source.title + " " + source.snippet).lower() for source in response.sources)
        if "globalprotect" in source_text or "vpn" in source_text:
            return "GlobalProtect VPN Diagnostics"
        if "wifi" in source_text or "wi-fi" in source_text or "wireless" in source_text or "nvwrls2" in source_text:
            return "Wi-Fi Connectivity"
        return "Network Diagnostics"
    labels = {
        "endpoint_power_boot": "Boot Issue",
        "access_issue": "Access Issue",
        "identity_access": "Access Issue",
        "network_access": "Network Diagnostics",
        "endpoint_peripheral": "Device Issue",
        "endpoint_performance": "Performance Check",
        "app_notification": "Notification Check",
        "document_access": "Document Access",
        "runbook_lookup": "Runbook Lookup",
        "service_management": "Ticket Check",
        "data_platform": "Data Platform",
        "device_health": "System Health",
        "simple_question": "Quick Answer",
        "resolution_update": "Resolved",
    }
    return labels.get(response.intent_label or "", "Service Desk")


def _render_fallback_status(reason: str) -> str:
    labels = {
        "insufficient ticket detail": "I need a few more details before I can call the fix.",
        "ambiguous access target": "I need one more detail before I can call the fix.",
        "identity mapping missing": "I cannot verify this against your permitted sources yet.",
        "retrieval failed": "I could not check sources for this request.",
        "no relevant source match": "I do not have a verified fix for this yet.",
        "conflicting or superseded sources detected": "The sources do not agree, so I am not choosing a fix.",
        "answer generation failed": "I found sources, but could not turn them into a clean answer.",
        "validation gate failed": "I need one more detail before I can give the clean path.",
        "secret-like input detected": "This looks like it may contain a secret. Remove it before continuing.",
    }
    return labels.get(reason, "I do not have a verified fix for this yet.")


def _device_health_missing_record(response: BotResponse) -> bool:
    return response.intent_label == "device_health" and response.fallback_reason in {"insufficient ticket detail", "no relevant source match", "retrieval failed"}


def _clean_claim(text: str, max_chars: int = 260) -> str:
    cleaned = re.sub(r"<https?://[^|>]+\\|([^>]+)>", r"\1", text)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"\bexternal site:\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = " ".join(cleaned.split()).strip(" -")
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[:max_chars].rsplit(" ", 1)[0].rstrip(".,;:")
    return f"{clipped}..."


def _has_host_identifier(text: str) -> bool:
    return bool(extract_host_identifier(text))


def _is_display_issue(text: str) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in ("black screen", "flicker", "flickering", "display", "monitor", "screen", "dock", "docking"))


def _display_target(text: str) -> str:
    lowered = text.lower().replace("built in", "built-in")
    if any(term in lowered for term in ("both displays", "both screens", "both monitor", "both the built-in", "built-in and external")):
        return "both"
    if any(term in lowered for term in ("external monitor", "external display", "external screen", "dock", "docking")):
        return "external"
    if any(term in lowered for term in ("built-in", "builtin", "laptop screen", "internal display", "internal screen")):
        return "built-in"
    return ""


def _first_host(sources: tuple[Source, ...]) -> str | None:
    for source in sources:
        if source.title.startswith("Fleet device health - "):
            return source.title.removeprefix("Fleet device health - ").strip()
        if "Fleet host:" in source.snippet:
            after = source.snippet.split("Fleet host:", 1)[1].split(";", 1)[0].strip()
            if after:
                return after
    return None


def _fleet_source(sources: tuple[Source, ...]) -> Source | None:
    for source in sources:
        if source.authority == "FleetDM" or source.title.startswith("Fleet device health - "):
            return source
    return None


def _fleet_user_devices_source(sources: tuple[Source, ...]) -> Source | None:
    for source in sources:
        if source.authority == "FleetDMUserDevices":
            return source
    return None


def _codex_health_source(sources: tuple[Source, ...]) -> Source | None:
    for source in sources:
        if source.authority == "CodexLocalHealth":
            return source
    return None


def _render_codex_health_response(source: Source) -> str:
    payload = _codex_health_payload(source)
    if not payload.get("allowed"):
        if payload.get("blocked_reason") == "other_user_requested":
            finding = "I cannot check another user's Codex, SSH, or MCP state."
            next_check = "Ask that user to run the check from their own approved local Codex health source."
        else:
            finding = "Local Codex health is not connected for your Slack identity yet."
            next_check = "Connect a read-only local Codex health source for your own session, then ask me to check Codex health again."
        return _join_with_dividers(
            [
                ":computer: *Codex Health*\nI can only check the Codex runtime tied to your own approved local session.",
                f"*Next check:*\n- {next_check}",
                f"*Why:*\n- {finding}",
                "> Scope: requester-local Codex only. Ralph will not inspect another user's Codex, SSH, or MCP state.",
            ]
        )

    healthy = _codex_health_items(payload, "healthy")
    warnings = _codex_health_items(payload, "warnings")
    critical = _codex_health_items(payload, "critical")
    next_checks = [str(item) for item in payload.get("next_checks", []) if str(item).strip()]

    sections = [
        ":computer: *Codex Health*\nI checked your local Codex runtime, SSH basics, and MCP/app-server listener from this host.",
    ]
    if critical:
        sections.append(":red_circle: *Needs Attention*\n" + "\n".join(critical))
    if healthy:
        sections.append(":large_green_circle: *Healthy*\n" + "\n".join(healthy[:6]))
    if warnings:
        sections.append(":large_yellow_circle: *Watch*\n" + "\n".join(warnings[:5]))
    if next_checks:
        sections.append("*Next check:*\n" + "\n".join(f"- {item}" for item in next_checks[:2]))
    sections.append("> Scope: requester-local Codex only. No other users.")
    return _join_with_dividers(sections)


def _codex_health_payload(source: Source) -> dict:
    try:
        data = json.loads(source.snippet)
    except json.JSONDecodeError:
        return {"allowed": False}
    return data if isinstance(data, dict) else {"allowed": False}


def _codex_health_items(payload: dict, key: str) -> list[str]:
    lines: list[str] = []
    items = payload.get(key, [])
    if not isinstance(items, list):
        return lines
    for item in items:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label", "")).strip()
        detail = str(item.get("detail", "")).strip()
        if label and detail:
            lines.append(f"- *{label}:* {detail}")
        elif label:
            lines.append(f"- *{label}*")
    return lines


def _fleet_fields(source: Source) -> dict[str, str]:
    fields: dict[str, str] = {}
    for part in source.snippet.split(";"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        key = " ".join(key.strip().lower().split())
        value = value.strip()
        if key and value:
            fields[key] = value
    return fields


def _fleet_driver_update_step(source: Source, issue_family: str = "") -> str:
    fields = _fleet_fields(source)
    guidance = driver_update_guidance(fields.get("model"), fields.get("platform"))
    if not guidance:
        return ""
    if guidance.startswith("Run ") and " for " in guidance:
        tool_path = guidance.split(" for ", 1)[0]
        if issue_family == "display":
            return f"{tool_path} for BIOS, graphics/display, and dock firmware updates."
        if issue_family == "audio":
            return f"{tool_path} for audio, chipset, and OS driver updates."
    if issue_family == "audio":
        return guidance.replace("graphics, audio, network", "audio, chipset, network")
    if issue_family == "display":
        return guidance.replace("graphics, audio, network", "graphics, display, dock")
    return guidance


def _fleet_user_devices_payload(source: Source) -> dict:
    try:
        data = json.loads(source.snippet)
    except json.JSONDecodeError:
        return {"lookup": source.title.removeprefix("Fleet devices for ").strip(), "devices": []}
    return data if isinstance(data, dict) else {"devices": []}


def _fleet_issue_context_line(source: Source | None) -> str:
    if source is None:
        return ""
    fields = _fleet_fields(source)
    host = fields.get("fleet host") or _first_host((source,)) or "device"
    status = fields.get("status", "").strip().lower()
    model = fields.get("model", "").strip()
    platform = _title_value(fields.get("platform")) or ""
    failing = _int_value(fields.get("failing policies", ""))
    critical = _int_value(fields.get("critical failing policies", ""))

    facts: list[str] = []
    if status:
        facts.append(status)
    if failing == 0 and critical == 0:
        facts.append("no failing policy signals")

    device = f"`{host}`"
    detail = " · ".join(part for part in (model, platform) if part)
    if detail and facts:
        return f"Fleet shows {device} is {' with '.join(facts)} ({detail})."
    if detail:
        return f"Fleet shows {device} ({detail})."
    if facts:
        return f"Fleet shows {device} is {' with '.join(facts)}."
    return f"Fleet shows {device}."


def _fleet_reporting_footer_from_source(source: Source | None) -> str:
    if source is None:
        return ""
    fields = _fleet_fields(source)
    host = fields.get("fleet host") or _first_host((source,)) or "device"
    platform = _title_value(fields.get("platform"))
    os_value = fields.get("os")
    model = fields.get("model")
    status = fields.get("status")
    return _fleet_reporting_footer(host, model, platform, os_value, status)


def _fleet_issue_family(intent_label: str | None, context_text: str) -> str:
    lowered = context_text.lower().replace("won't", "wont").replace("can't", "cannot")
    if _is_display_issue(context_text) and _display_target(context_text):
        return "display"
    if intent_label == "endpoint_power_boot" or _has_boot_power_terms(lowered):
        return "boot"
    if intent_label == "endpoint_performance" or _has_performance_terms(lowered):
        return "performance"
    if intent_label == "app_notification" or _has_notification_terms(lowered):
        return "notification"
    if intent_label == "network_access" or _has_network_terms(lowered):
        return "network"
    if intent_label == "access_issue" or _has_access_terms(lowered):
        return "access"
    return ""


def _has_boot_power_terms(text: str) -> bool:
    return any(
        term in text
        for term in (
            "wont turn on",
            "will not turn on",
            "no power",
            "power on",
            "boot",
            "startup",
            "bitlocker",
            "recovery",
            "blue screen",
            "bsod",
        )
    )


def _has_performance_terms(text: str) -> bool:
    return any(
        term in text
        for term in (
            "slow",
            "sluggish",
            "cpu",
            "memory",
            "ram",
            "disk",
            "overheating",
            "thermal",
            "hot",
            "fan",
            "battery",
            "performance",
        )
    )


def _has_notification_terms(text: str) -> bool:
    return any(term in text for term in ("notification", "alert", "sound", "badge", "toast"))


def _has_network_terms(text: str) -> bool:
    return any(
        term in text
        for term in (
            "vpn",
            "globalprotect",
            "wi-fi",
            "wifi",
            "wireless",
            "network",
            "dns",
            "routing",
            "local network",
            "nvwrls2",
            "nv_visitor",
            "disconnect",
            "connection",
        )
    )


def _has_access_terms(text: str) -> bool:
    return any(
        term in text
        for term in (
            "access",
            "permission",
            "denied",
            "forbidden",
            "unauthorized",
            "cannot reach",
            "cannot open",
            "lost access",
        )
    )


def _performance_symptom(text: str) -> str:
    lowered = text.lower()
    if any(term in lowered for term in ("overheating", "thermal", "hot", "fan", "battery")):
        return "thermal"
    return "resource"


def _mentioned_app(text: str) -> str:
    lowered = text.lower()
    apps = (
        ("outlook", "Outlook"),
        ("teams", "Teams"),
        ("slack", "Slack"),
        ("zoom", "Zoom"),
        ("webex", "Webex"),
        ("chrome", "Chrome"),
        ("edge", "Edge"),
        ("safari", "Safari"),
        ("mail", "Mail"),
    )
    for needle, label in apps:
        if needle in lowered:
            return label
    return ""


def _mentioned_platform(text: str) -> str:
    lowered = text.lower()
    if "macos" in lowered or re.search(r"\bmac\b", lowered):
        return "macOS"
    if "windows" in lowered or re.search(r"\bpc\b", lowered):
        return "Windows"
    return ""


def _mentions_vpn(text: str) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in ("vpn", "globalprotect", "anyconnect", "ztna"))


def _render_device_list(devices: list[dict]) -> str:
    chunks: list[str] = []
    for device in devices[:10]:
        hostname = _device_value(device, "hostname", "unknown")
        host_link = f"<{device.get('url')}|{hostname}>" if device.get("url") else f"`{hostname}`"
        lines = [host_link]
        platform = _platform_label(_device_value(device, "platform"))
        model = _device_value(device, "model")
        serial = _device_value(device, "serial")
        last_seen = _device_value(device, "last_seen")
        status = _device_value(device, "status").lower()
        if platform:
            lines.append(f"*Platform:* {platform}")
        if model:
            lines.append(f"*Model:* {model}")
        if serial:
            lines.append(f"*Serial:* {serial}")
        if last_seen:
            label = "Last online" if status == "online" else "Last seen"
            lines.append(f"*{label}:* {last_seen}")
        chunks.append("\n".join(lines))
    return "\n\n".join(chunks)


def _device_value(device: dict, key: str, default: str = "") -> str:
    value = device.get(key)
    return str(value).strip() if value is not None and str(value).strip() else default


def _fleet_intro(host: str, model: str | None, platform: str | None, status: str | None) -> str:
    details = [item for item in (model, platform, status) if item]
    if details:
        return f"Here's the current Fleet picture for `{host}` · " + " · ".join(details) + "."
    return f"Here's the current Fleet picture for `{host}`."


def _fleet_reporting_footer(host: str, model: str | None, platform: str | None, os_value: str | None, status: str | None) -> str:
    device = " · ".join(part for part in (host, model) if part)
    state = " · ".join(part for part in (platform, os_value, status) if part)
    if device and state:
        return f"> Reporting on *{device}* - {state}"
    if device:
        return f"> Reporting on *{device}*"
    if state:
        return f"> Reporting on {state}"
    return "> Reporting on this request"


def _fleet_warning_lines(fields: dict[str, str]) -> list[str]:
    lines: list[str] = []
    status = fields.get("status", "").lower()
    if status and status != "online":
        lines.append(f"- Device status is `{fields['status']}`.")

    uptime_days = _days_from_text(fields.get("uptime", ""))
    if uptime_days is not None and uptime_days >= 7:
        lines.append(f"- Uptime is {fields['uptime']}. A restart may clear stale state or pending updates.")

    disk_available = _float_value(fields.get("disk available", ""))
    if disk_available is not None and disk_available < 15:
        lines.append(f"- Disk space is low: {fields['disk available']} available.")

    failing = _int_value(fields.get("failing policies", ""))
    if failing:
        lines.append(f"- {failing} Fleet policy check{' is' if failing == 1 else 's are'} failing.")

    critical = _int_value(fields.get("critical failing policies", ""))
    if critical:
        lines.append(f"- {critical} critical Fleet policy check{' is' if critical == 1 else 's are'} failing.")

    vulnerable = fields.get("vulnerable software")
    if vulnerable:
        vulnerable_items = _split_fleet_list(vulnerable)
        label = f"{len(vulnerable_items)} vulnerable software item{'s' if len(vulnerable_items) != 1 else ''}"
        lines.append(f"- {label}: {_clean_claim('; '.join(vulnerable_items[:3]), max_chars=220)}")

    return lines


def _fleet_good_news_lines(fields: dict[str, str]) -> list[str]:
    lines: list[str] = []
    status = fields.get("status")
    if status and status.lower() == "online":
        lines.append("- Online in Fleet")

    platform = _title_value(fields.get("platform"))
    if platform:
        lines.append(f"- Platform: {platform}")

    os_value = fields.get("os")
    if os_value:
        lines.append(f"- OS: {os_value}")

    model = fields.get("model")
    if model:
        lines.append(f"- Model: {model}")

    disk_available = _float_value(fields.get("disk available", ""))
    if disk_available is not None and disk_available >= 15:
        lines.append(f"- Disk: {fields['disk available']} available")

    failing = _int_value(fields.get("failing policies", ""))
    critical = _int_value(fields.get("critical failing policies", ""))
    if failing == 0 and critical == 0:
        lines.append("- Fleet policies: no failing checks reported")

    return lines[:6]


def _fleet_recommendation_lines(fields: dict[str, str], has_warnings: bool) -> list[str]:
    guidance = fields.get("failing policy guidance")
    if guidance:
        return [f"{index}. {_clean_claim(item, max_chars=220)}" for index, item in enumerate(guidance.split(" | ")[:3], start=1)]

    driver_guidance = driver_update_guidance(fields.get("model"), fields.get("platform"))
    if driver_guidance and "driver/update" in fields.get("health flags", ""):
        return [f"1. {driver_guidance}"]

    if fields.get("vulnerable software"):
        return ["1. Review the Fleet vulnerability details and follow the owner-approved update path for the listed software."]

    uptime_days = _days_from_text(fields.get("uptime", ""))
    if uptime_days is not None and uptime_days >= 7:
        return ["1. Schedule a restart when the user can safely pause work."]

    if has_warnings:
        return ["1. Open the Fleet device record and route the failing health item to the owning endpoint team."]

    return ["1. If there is a symptom, send it next: screen, audio, network, power, or performance. I will keep going with this same device."]


def _title_value(value: str | None) -> str | None:
    if not value:
        return None
    return " ".join(part.capitalize() for part in value.split())


def _platform_label(value: str | None) -> str | None:
    if not value:
        return None
    lowered = value.lower()
    if lowered in {"darwin", "macos", "mac os", "apple"}:
        return "Apple"
    if lowered.startswith("win"):
        return "Windows"
    if lowered in {"ubuntu", "linux"}:
        return value.capitalize()
    return _title_value(value)


def _split_fleet_list(value: str) -> list[str]:
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or [value.strip()]


def _format_timestamp(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return parsed.astimezone(timezone.utc).strftime("%b %-d, %Y %H:%M UTC")


def _int_value(value: str) -> int | None:
    match = re.search(r"-?\d+", value)
    if not match:
        return None
    return int(match.group(0))


def _float_value(value: str) -> float | None:
    match = re.search(r"-?\d+(?:\.\d+)?", value)
    if not match:
        return None
    return float(match.group(0))


def _days_from_text(value: str) -> int | None:
    match = re.search(r"(\d+)\s+day", value.lower())
    if not match:
        return None
    return int(match.group(1))
