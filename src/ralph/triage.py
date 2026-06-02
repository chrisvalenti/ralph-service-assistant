from __future__ import annotations

import re

from ralph.hostnames import extract_host_identifier


RESOLUTION_TERMS = (
    "resolved",
    "fixed",
    "that worked",
    "it worked",
    "all set",
    "we are good",
    "we're good",
    "close this",
    "done",
)


def is_resolution_update(text: str) -> bool:
    compact = _compact(text)
    if len(compact) > 120:
        return False
    return any(term in compact for term in RESOLUTION_TERMS)


def guided_follow_up_question(ticket_text: str, intent_label: str | None, fallback_reason: str | None = None) -> str:
    text = _compact(ticket_text)
    if fallback_reason == "ambiguous access target" or intent_label == "access_issue":
        return _access_question(text)
    if intent_label == "endpoint_power_boot":
        return _boot_question(text)
    if intent_label == "device_lookup":
        return "Send the username or email address, and I’ll list the user’s Fleet devices."
    if intent_label == "device_health":
        return _device_health_question(text)
    if intent_label == "codex_health":
        return "Ask about your own local Codex, SSH, MCP, or connector health. I will not inspect another user's Codex runtime."
    if intent_label == "identity_access":
        return _identity_question(text)
    if intent_label == "network_access":
        return _network_question(text)
    if intent_label == "endpoint_performance":
        return _performance_question(text)
    if intent_label == "app_notification":
        return _notification_question(text)
    if intent_label == "endpoint_peripheral":
        return _peripheral_question(text)
    if intent_label == "document_access":
        return _document_question(text)
    if intent_label == "data_platform":
        return _data_platform_question(text)
    if intent_label == "service_management":
        return "Send the ticket number and affected service; I’ll use that to find the right KB, owner, or next diagnostic step."
    if intent_label == "simple_question":
        return "I don’t have an internal source for that yet. Add the app, service, or team name and I’ll narrow the answer."
    if fallback_reason == "no relevant source match":
        return "Give me the exact symptom or error and what has already been tried; I’ll keep narrowing from there."
    return "Send the affected system, exact error, and user impact; I’ll keep the thread context and take the next pass."


def resolution_acknowledgement() -> str:
    return "Marked this thread as resolved. Send a new issue whenever you want me to start a fresh triage."


def _boot_question(text: str) -> str:
    if not _has_any(text, ("light", "fan", "display", "keyboard", "charging", "charger", "adapter", "power sign", "no power")):
        return "First check: does the device show any power signs, like lights, fan, display, keyboard backlight, or charging LED?"
    if not _has_any(text, ("logo", "bitlocker", "recovery", "spinner", "blue screen", "bsod", "login", "black screen", "safe mode")):
        return "Where does it stop: no display, vendor logo, BitLocker/recovery, Windows spinner, blue screen, black screen, or login?"
    if not _has_host_identifier(text) and not _has_any(text, ("thinkpad", "dell", "alienware", "mac", "desktop", "laptop")):
        return "Send the hostname or device model if you have it, and I’ll check the device record too."
    return "What changed recently: BIOS/firmware update, Windows update, dock/charger change, travel, or hardware work?"


def _access_question(text: str) -> str:
    if not _has_any(text, ("login", "vpn", "globalprotect", "wifi", "wi-fi", "file", "sharepoint", "onedrive", "app", "site", "compliance", "browser")):
        return "What access is lost: login, VPN, app/site, Wi-Fi, device compliance, or file/share access?"
    if not _has_any(text, ("error", "denied", "403", "401", "timeout", "blocked", "locked", "screenshot")):
        return "What exact error or screen does the user see?"
    return "Is this one user/device or multiple users, and when did it start?"


def _device_health_question(text: str) -> str:
    if not _has_host_identifier(text):
        return "Send the hostname or device name, and I’ll pull the Fleet health record."
    return "What should I focus on for that device: performance, compliance, CVEs, uptime/reboot, access, or boot/power?"


def _identity_question(text: str) -> str:
    if not _has_any(text, ("app", "service", "vpn", "slack", "jira", "confluence", "databricks", "windows", "sso", "okta", "duo")):
        return "Which app or service is the user trying to access?"
    if not _has_any(text, ("error", "locked", "blocked", "denied", "mfa", "duo", "password", "reset")):
        return "What exact login/MFA/password error does the user see?"
    return "Is this after a password reset, MFA change, new device, or account unlock?"


def _network_question(text: str) -> str:
    if not _has_any(text, ("vpn", "globalprotect", "wifi", "wi-fi", "ztna", "proxy", "wired", "ethernet")):
        return "Which network path is failing: VPN/GlobalProtect, Wi-Fi, wired, proxy, or ZTNA?"
    if not _has_any(text, ("error", "timeout", "disconnect", "cannot connect", "blocked")):
        return "What exact network error or connection state does the user see?"
    return "Where is the user working from, and are other users affected?"


def _performance_question(text: str) -> str:
    if not _has_host_identifier(text):
        return "Send the hostname so I can check current endpoint health and performance context."
    if not _has_any(text, ("cpu", "memory", "ram", "disk", "hot", "overheat", "fan", "battery", "slow", "sluggish", "process")):
        return "What symptom should I focus on: CPU, memory, heat, fan, battery, disk, or general slowness?"
    if not _has_any(text, ("now", "last", "today", "minutes", "hours", "started", "after")):
        return "When did it start, and what was the user doing when it happened?"
    return "Do you want me to pull the current health snapshot or look for recent process/resource spikes next?"


def _notification_question(text: str) -> str:
    if not _has_any(text, ("outlook", "teams", "slack", "zoom", "webex", "chrome", "edge", "safari", "mail")):
        return "Which app is missing notification sounds or alerts?"
    if not _has_any(text, ("mac", "macos", "windows", "ios", "android")):
        return "Which platform is affected: Mac or Windows?"
    if not _has_any(text, ("focus", "do not disturb", "dnd", "sound", "volume", "permission", "notification")):
        return "Has the user checked Focus/DND, app notification settings, and OS notification permission?"
    return "If it is still silent, send whether the app is running and which output device is selected."


def _peripheral_question(text: str) -> str:
    if _has_any(text, ("screen", "black screen", "flicker", "flickering", "display", "monitor")):
        if not _has_any(text, ("built-in", "builtin", "external", "dock", "docking", "both", "login", "boot", "after login")):
            return "Which display is affected: built-in laptop screen, external monitor, or both? If you have it, include the hostname too."
        if not _has_host_identifier(text):
            return "Send the hostname so I can check device health, display/driver context, and recent endpoint state."
    if not _has_host_identifier(text):
        return "Send the hostname so I can check the device record and match the right endpoint steps."
    if not _has_any(text, ("error", "code", "not detected", "missing", "privacy", "driver", "device manager", "teams", "zoom", "webex")):
        return "What exact error does the user see, and which app or device is failing?"
    if not _has_any(text, ("reboot", "restart", "device manager", "privacy", "driver", "update")):
        return "Has the user already restarted, checked privacy permissions, or reset the device in Device Manager?"
    return "Do you want me to pull current device health and recent endpoint context next?"


def _document_question(text: str) -> str:
    if not _has_any(text, ("http", "sharepoint", "onedrive", "teams", "file", "folder", "site")):
        return "Send the file, folder, or site URL and the access level the user expects."
    return "What exact permission error does the user see, and can anyone else open the same link?"


def _data_platform_question(text: str) -> str:
    if not _has_any(text, ("workspace", "dashboard", "table", "job", "cluster", "warehouse", "query")):
        return "Which Databricks workspace, dashboard, table, job, cluster, or warehouse is affected?"
    return "What exact error or failing job/query link should I use for the next pass?"


def _compact(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("won't", "wont").replace("can't", "cannot")).strip()


def _has_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def _has_host_identifier(text: str) -> bool:
    return bool(extract_host_identifier(text))
