from __future__ import annotations

import re
from dataclasses import dataclass

from ralph.hostnames import extract_host_identifier
from ralph.polo import parse_polo_observation


@dataclass(frozen=True)
class IntentProfile:
    label: str
    search_query: str
    source_names: tuple[str, ...]
    follow_up_prompt: str


def analyze_intent(text: str) -> IntentProfile:
    compact = _compact(text)
    lowered = compact.lower().replace("won't", "wont").replace("can't", "cannot")
    polo = parse_polo_observation(compact)

    if _looks_codex_health_request(lowered):
        return IntentProfile(
            label="codex_health",
            search_query=_query(compact, "local codex health ssh mcp app server connector diagnostics"),
            source_names=("codex_local",),
            follow_up_prompt="Ask about your own local Codex, SSH, or MCP health. I will not inspect another user's Codex runtime.",
        )

    if _looks_user_device_lookup(lowered):
        return IntentProfile(
            label="device_lookup",
            search_query=_query(compact, "fleetdm user device inventory endpoint owner systems laptops computers"),
            source_names=("fleetdm",),
            follow_up_prompt="Send the username or email address so I can list that user's Fleet devices.",
        )

    if _looks_omnistation_request(lowered):
        return IntentProfile(
            label="device_health",
            search_query=_query(compact, "fleetdm omnistation linux vdi workstation uptime disk cpu memory network codex ssh mcp health"),
            source_names=("fleetdm", "glean"),
            follow_up_prompt="Send the OmniStation hostname if you have more than one, and I’ll check the matching Fleet health record.",
        )

    if _has_network_issue(lowered):
        return IntentProfile(
            label="network_access",
            search_query=_query(compact, "vpn globalprotect wifi wireless local network lan dns routing default gateway connectivity troubleshooting"),
            source_names=("fleetdm", "glean", "rovo", "confluence"),
            follow_up_prompt="Confirm the network path, exact error or connection state, location/VPN state, affected service, whether others are impacted, and timestamp.",
        )

    if _has_app_notification_issue(lowered):
        return IntentProfile(
            label="app_notification",
            search_query=_query(compact, "application notification sound macos windows outlook teams slack notification permissions focus do not disturb alert volume troubleshooting"),
            source_names=("fleetdm", "glean", "rovo", "confluence"),
            follow_up_prompt="Send the app, platform, whether Focus/DND is on, notification setting state, sound/output state, and whether the app is running.",
        )

    if _has_endpoint_performance_issue(lowered):
        return IntentProfile(
            label="endpoint_performance",
            search_query=_query(compact, "endpoint performance cpu memory disk thermal overheating fan battery process health fleetdm troubleshooting"),
            source_names=("fleetdm", "glean", "rovo", "confluence"),
            follow_up_prompt="Send the hostname, time window, symptom (CPU, memory, heat, fan, battery, disk, or slowness), and whether the user is actively impacted.",
        )

    if _has_endpoint_peripheral_issue(lowered):
        return IntentProfile(
            label="endpoint_peripheral",
            search_query=_query(compact, "endpoint display screen monitor camera webcam microphone audio bluetooth dock driver privacy settings device manager troubleshooting"),
            source_names=("fleetdm", "glean", "rovo", "confluence"),
            follow_up_prompt="Send the hostname, exact error, affected app or device, and whether a reboot or Device Manager reset was already tried.",
        )

    if _looks_simple_work_question(lowered):
        return IntentProfile(
            label="simple_question",
            search_query=_query(compact, "internal FAQ definition service desk quick answer runbook"),
            source_names=("glean", "sharepoint", "rovo", "confluence"),
            follow_up_prompt="I can answer that quickly; add the app, service, or team name if you want me to narrow it.",
        )

    if (
        not _has_boot_power_issue(lowered)
        and (
            polo.is_polo_like
            or _has_host_identifier(compact)
            or _has_any(lowered, ("polo", "system health", "device health", "uptime", "cpu idle", "memory used", "disk used", "top processes", "crashes", "cve", "compliance passing"))
        )
    ):
        return IntentProfile(
            label="device_health",
            search_query=_query(polo.search_terms() or compact, "windows endpoint health uptime reboot edge cve compliance device posture crash report top processes"),
            source_names=("fleetdm", "glean"),
            follow_up_prompt="Send the hostname or device name and what you want checked: health, access, performance, compliance, or boot/power.",
        )

    if _has_boot_power_issue(lowered):
        return IntentProfile(
            label="endpoint_power_boot",
            search_query=_query(compact, "windows boot startup repair safe mode no power laptop desktop troubleshooting"),
            source_names=("glean",),
            follow_up_prompt="Confirm whether the device has power signs (lights/fan/display), whether Windows starts at all, the exact screen or error, device model, user impact, and recent updates or hardware changes.",
        )

    if _has_any(lowered, ("login", "log in", "signin", "sign in", "password", "mfa", "account locked", "locked out", "sso", "okta", "duo", "credential")):
        return IntentProfile(
            label="identity_access",
            search_query=_query(compact, "login password reset account locked mfa sso troubleshooting"),
            source_names=("glean",),
            follow_up_prompt="Confirm the app/service, exact login error, whether password reset or MFA changed recently, scope of impact, timestamp, and what access path the user is using.",
        )

    if _has_any(lowered, ("sharepoint", "onedrive", "file share", "document library", "teams file", "permission denied")):
        return IntentProfile(
            label="document_access",
            search_query=_query(compact, "sharepoint onedrive document access permissions troubleshooting"),
            source_names=("glean", "sharepoint"),
            follow_up_prompt="Confirm the file/site URL, permission error, expected access level, whether others can open it, and whether access changed recently.",
        )

    if _has_any(lowered, ("confluence", "wiki", "runbook", "rovo", "atlassian")):
        return IntentProfile(
            label="runbook_lookup",
            search_query=_query(compact, "confluence runbook wiki troubleshooting owner escalation"),
            source_names=("glean", "rovo", "confluence"),
            follow_up_prompt="Confirm the service name, exact symptom, runbook or wiki area if known, environment, and whether this is a new incident or recurring issue.",
        )

    if _has_network_issue(lowered):
        return IntentProfile(
            label="network_access",
            search_query=_query(compact, "vpn globalprotect wifi wireless local network lan dns routing default gateway connectivity troubleshooting"),
            source_names=("fleetdm", "glean", "rovo", "confluence"),
            follow_up_prompt="Confirm the network path, exact error or connection state, location/VPN state, affected service, whether others are impacted, and timestamp.",
        )

    if _has_endpoint_peripheral_issue(lowered):
        return IntentProfile(
            label="endpoint_peripheral",
            search_query=_query(compact, "endpoint camera webcam microphone audio bluetooth dock monitor driver privacy settings device manager troubleshooting"),
            source_names=("fleetdm", "glean", "rovo", "confluence"),
            follow_up_prompt="Send the hostname, exact error, affected app or device, and whether a reboot or Device Manager reset was already tried.",
        )

    if _has_any(lowered, ("lost access", "access issue", "access problem", "no access", "cannot access", "unable to access")):
        return IntentProfile(
            label="access_issue",
            search_query=_query(compact, "access issue troubleshooting service desk app device compliance owner escalation"),
            source_names=("fleetdm", "glean", "sharepoint", "rovo", "confluence"),
            follow_up_prompt="What access is lost: login, VPN, app, Wi-Fi, device compliance, or file/site access? Include the exact error or screenshot.",
        )

    if _has_any(lowered, ("servicenow", "snow", "incident", "ritm", "kb", "knowledge article", "catalog item")):
        return IntentProfile(
            label="service_management",
            search_query=_query(compact, "servicenow knowledge article incident troubleshooting service desk"),
            source_names=("glean", "rovo", "confluence"),
            follow_up_prompt="Confirm the ticket number, affected service, exact symptom, user impact, timestamp, and any known assignment group or related KB.",
        )

    if _has_any(lowered, ("databricks", "dashboard", "sql", "warehouse", "genie", "nvbot", "table", "query", "cluster", "job failed")):
        return IntentProfile(
            label="data_platform",
            search_query=_query(compact, "databricks sql warehouse dashboard query job troubleshooting nvbot"),
            source_names=("glean", "rovo", "confluence"),
            follow_up_prompt="Confirm the workspace, dashboard/table/job name, exact error, timestamp, query or job link if available, and whether this is data freshness, access, or execution failure.",
        )

    if _has_any(lowered, ("device", "laptop", "computer", "workstation", "machine", "macbook", "mac laptop", "windows laptop", "hostname")):
        return IntentProfile(
            label="device_health",
            search_query=_query(compact, "endpoint health device posture compliance uptime disk fleetdm troubleshooting"),
            source_names=("fleetdm", "glean"),
            follow_up_prompt="Send the hostname or device name and what you want checked: health, access, performance, compliance, or boot/power.",
        )

    return IntentProfile(
        label="general_service_desk",
        search_query=_query(compact, "service desk troubleshooting runbook owner escalation"),
        source_names=("glean", "rovo", "confluence", "sharepoint"),
        follow_up_prompt="Confirm the affected system, exact error, user impact, timestamp, what changed recently, and what has already been tried.",
    )


def _compact(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _query(text: str, expansion: str) -> str:
    trimmed = _trim(text)
    if not trimmed:
        return expansion
    return f"{trimmed} {expansion}"


def _has_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def source_names_for_intent(label: str) -> tuple[str, ...]:
    routes = {
        "device_lookup": ("fleetdm",),
        "device_health": ("fleetdm", "glean"),
        "endpoint_power_boot": ("glean",),
        "identity_access": ("glean",),
        "document_access": ("glean", "sharepoint"),
        "runbook_lookup": ("glean", "rovo", "confluence"),
        "network_access": ("fleetdm", "glean", "rovo", "confluence"),
        "app_notification": ("fleetdm", "glean", "rovo", "confluence"),
        "endpoint_performance": ("fleetdm", "glean", "rovo", "confluence"),
        "endpoint_peripheral": ("fleetdm", "glean", "rovo", "confluence"),
        "access_issue": ("fleetdm", "glean", "sharepoint", "rovo", "confluence"),
        "service_management": ("glean", "rovo", "confluence"),
        "data_platform": ("glean", "rovo", "confluence"),
        "codex_health": ("codex_local",),
        "simple_question": ("glean", "sharepoint", "rovo", "confluence"),
        "general_service_desk": ("glean", "rovo", "confluence", "sharepoint"),
    }
    return routes.get(label, ("glean",))


def _has_host_identifier(text: str) -> bool:
    return bool(extract_host_identifier(text))


def _looks_user_device_lookup(text: str) -> bool:
    device_terms = ("systems", "devices", "laptops", "computers", "machines")
    lookup_phrases = (
        "check my system",
        "check my systems",
        "check my device",
        "check my devices",
        "check my laptop",
        "check my laptops",
        "check my computer",
        "check my computers",
        "check my machine",
        "check my machines",
        "check this system",
        "check this device",
        "check this laptop",
        "check this computer",
        "check the health of my device",
        "check the health of my devices",
        "check health of my device",
        "check health of my devices",
        "health of my device",
        "health of my devices",
        "systems for",
        "devices for",
        "laptops for",
        "computers for",
        "machines for",
        "systems under",
        "devices under",
        "assigned to",
        "how many systems",
        "how many devices",
        "what systems",
        "what devices",
        "list systems",
        "list devices",
        "my devices",
        "my systems",
    )
    if any(phrase in text for phrase in lookup_phrases):
        return True
    if re.search(
        r"\bcheck\s+(?:the\s+)?health\s+of\s+(?:my|this|the)\s+(?:system|device|laptop|computer|machine)s?\b",
        text,
    ):
        return True
    if re.fullmatch(r"<?@[A-Z0-9]+>?", text, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"@[A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+){0,2}", text):
        return True
    if re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
        return True
    if re.search(r"\b(?:the\s+)?(?:user|username|employee)(?!')\s+(?:is\s+)?[A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?\b", text):
        return True
    if re.search(r"\bcheck\s+[A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?'s\s+(?:system|device|laptop|computer|machine)\b", text):
        return True
    return "user" in text and any(term in text for term in device_terms)


def _looks_omnistation_request(text: str) -> bool:
    return _has_any(
        text,
        (
            "omnistation",
            "omni station",
            "my linux vdi",
            "linux vdi",
            "always-on linux",
            "always on linux",
            "workstation vdi",
            "codex workstation",
            "linux machine in codex",
            "my dev box",
        ),
    )


def _looks_codex_health_request(text: str) -> bool:
    codex_terms = ("codex", "codec", "codecs")
    health_terms = (
        "ssh",
        "mcp",
        "mpc",
        "app server",
        "app-server",
        "connector",
        "connectors",
        "session",
        "health",
        "error",
        "errors",
        "issue",
        "issues",
        "status",
        "broken",
        "failing",
        "failed",
        "check",
        "how is",
        "working",
    )
    if _has_any(text, codex_terms) and _has_any(text, health_terms):
        return True
    return _has_any(text, ("my ssh", "ssh issue", "ssh issues", "mcp server", "mcp servers", "mpc server", "mpc servers")) and _has_any(text, health_terms)


def _has_boot_power_issue(text: str) -> bool:
    return _has_any(text, ("turn on", "power on", "no power", "no lights", "no fan", "wont boot", "will not boot", "won't boot", "boot", "startup repair", "safe mode", "bsod", "blue screen"))


def _has_endpoint_peripheral_issue(text: str) -> bool:
    peripheral_terms = (
        "camera",
        "webcam",
        "microphone",
        "mic ",
        "audio",
        "speaker",
        "bluetooth",
        "keyboard",
        "trackpad",
        "touchpad",
        "dock",
        "docking station",
        "monitor",
        "display",
        "screen",
        "black screen",
        "flicker",
        "flickering",
        "printer",
        "scanner",
    )
    issue_terms = (
        "not working",
        "doesnt work",
        "doesn't work",
        "cannot",
        "cant",
        "can't",
        "unable",
        "failed",
        "failing",
        "error",
        "fix",
        "missing",
        "not detected",
        "no sound",
        "no audio",
        "repair",
        "troubleshoot",
        "black screen",
        "flicker",
        "flickering",
        "flashing",
    )
    if not _has_any(text, peripheral_terms):
        return False
    return _has_any(text, issue_terms)


def _has_network_issue(text: str) -> bool:
    network_terms = (
        "vpn",
        "globalprotect",
        "anyconnect",
        "ztna",
        "wifi",
        "wi-fi",
        "wireless",
        "ssid",
        "nvwrls2",
        "nv_visitor",
        "local network",
        "lan",
        "dns",
        "default route",
        "default gateway",
        "routing",
        "proxy",
        "internet",
        "network",
    )
    issue_terms = (
        "cannot",
        "can not",
        "cant",
        "can't",
        "unable",
        "connect",
        "disconnect",
        "keeps dropping",
        "timeout",
        "unreachable",
        "not reachable",
        "blocked",
        "access",
        "check",
        "current",
    )
    if _has_any(text, ("connect to other systems", "other systems on my local network")):
        return True
    return _has_any(text, network_terms) and _has_any(text, issue_terms)


def _has_app_notification_issue(text: str) -> bool:
    app_terms = (
        "outlook",
        "teams",
        "slack",
        "zoom",
        "webex",
        "chrome",
        "edge",
        "safari",
        "mail",
        "calendar",
    )
    notification_terms = (
        "notification",
        "notifications",
        "alert",
        "alerts",
        "badge",
        "sound",
        "sounds",
        "silent",
        "not notifying",
        "not producing",
        "focus",
        "do not disturb",
        "dnd",
    )
    issue_terms = (
        "stopped",
        "missing",
        "silent",
        "not",
        "no ",
        "cannot",
        "unable",
        "broken",
        "check",
        "why",
    )
    return _has_any(text, app_terms) and _has_any(text, notification_terms) and _has_any(text, issue_terms)


def _has_endpoint_performance_issue(text: str) -> bool:
    performance_terms = (
        "cpu",
        "memory",
        "ram",
        "disk",
        "swap",
        "slow",
        "sluggish",
        "performance",
        "running hot",
        "overheating",
        "overheat",
        "thermal",
        "fan",
        "battery drain",
        "battery life",
        "resource usage",
        "top process",
        "top processes",
        "processes",
    )
    context_terms = (
        "laptop",
        "mac",
        "windows",
        "machine",
        "system",
        "device",
        "computer",
        "workstation",
        "host",
        "last ",
        "right now",
        "current",
    )
    if _has_any(text, ("system health", "device health")):
        return False
    if _has_any(text, ("used a lot of cpu", "high cpu", "cpu spike", "memory pressure", "disk pressure")):
        return True
    return _has_any(text, performance_terms) and _has_any(text, context_terms)


def _looks_simple_work_question(text: str) -> bool:
    if _has_host_identifier(text) or _has_any(text, ("system health", "device health")):
        return False
    if _has_any(text, ("error", "failing", "failed", "broken", "not working", "down", "cannot", "can not", "unable", "lost access", "wont", "won't", "incident", "ticket", "fix", "repair", "resolve", "troubleshoot", "connect", "disconnect", "stopped", "keeps", "overheating", "cpu", "memory", "notification", "sound", "silent", "keyboard", "screen", "black screen", "flicker", "flickering", "display", "monitor", "local network", "vpn", "wifi", "wi-fi")):
        return False
    question_starts = (
        "what is ",
        "what are ",
        "what does ",
        "who owns ",
        "who is ",
        "where is ",
        "where do i ",
        "how do i ",
        "how does ",
        "can you explain ",
        "explain ",
    )
    if text.endswith("?") and len(text) <= 180:
        return True
    return any(text.startswith(start) for start in question_starts) and len(text) <= 180


def _trim(text: str, max_chars: int = 420) -> str:
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars].rsplit(" ", 1)[0].strip()
    return clipped or text[:max_chars].strip()
