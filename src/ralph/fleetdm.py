from __future__ import annotations

import logging
import json
import re
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse

import httpx

from ralph.device_subject import DeviceSubjectScope, classify_device_subject
from ralph.hostnames import device_selector_tokens, extract_host_identifier, is_likely_host_identifier
from ralph.logging import audit, text_fingerprint
from ralph.models import Source
from ralph.polo import parse_polo_observation


class FleetDMRetrievalError(RuntimeError):
    pass


class FleetDMReadOnlyGuardError(FleetDMRetrievalError):
    pass


FLEETDM_READ_ONLY_METHOD = "GET"
FLEETDM_ALLOWED_PATH_PATTERNS = (
    re.compile(r"^/api/v1/fleet/me$"),
    re.compile(r"^/api/v1/fleet/hosts$"),
    re.compile(r"^/api/v1/fleet/hosts/[0-9]+$"),
    re.compile(r"^/api/v1/fleet/hosts/identifier/[^/]+$"),
    re.compile(r"^/api/v1/fleet/hosts/[0-9]+/health$"),
)
FLEETDM_HOSTS_QUERY_ALLOWED_PARAMS = {
    "query",
    "per_page",
    "page",
    "order_key",
    "device_mapping",
    "populate_users",
    "populate_software",
    "populate_policies",
    "disable_failing_policies",
}
DEFAULT_EMAIL_DOMAIN = "nvidia.com"


class FleetDMRetriever:
    def __init__(
        self,
        base_url: str,
        api_token: str,
        timeout_seconds: float = 8.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.timeout_seconds = timeout_seconds
        self.client = client
        self.logger = logging.getLogger(__name__)

    async def search(self, query: str, glean_identity: str) -> tuple[Source, ...]:
        if not self.base_url or not self.api_token:
            return ()

        identifiers = extract_host_identifiers(query)
        user_queries = extract_user_lookup_queries(query, glean_identity)
        if not identifiers and not user_queries:
            audit(self.logger, "fleetdm_retrieval_skipped", query_hash=text_fingerprint(query), reason="no_host_or_user_identifier")
            return ()

        audit(
            self.logger,
            "fleetdm_retrieval_started",
            query_hash=text_fingerprint(query),
            identifier_count=len(identifiers),
            user_lookup_count=len(user_queries),
        )
        close_client = False
        client = self.client
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout_seconds)
            close_client = True

        try:
            sources = []
            if user_queries and not identifiers:
                source = await self._user_devices_source(client, user_queries, 1)
                if source is not None:
                    sources.append(source)
            for index, identifier in enumerate(identifiers[:3], start=len(sources) + 1):
                source = await self._host_source(client, identifier, index)
                if source is not None:
                    sources.append(source)
            audit(self.logger, "fleetdm_retrieval_finished", query_hash=text_fingerprint(query), source_count=len(sources))
            return tuple(sources)
        except httpx.HTTPError as exc:
            audit(self.logger, "fleetdm_retrieval_failed", query_hash=text_fingerprint(query), error_type=type(exc).__name__)
            raise FleetDMRetrievalError("FleetDM retrieval failed.") from exc
        finally:
            if close_client:
                await client.aclose()

    async def _user_devices_source(self, client: httpx.AsyncClient, user_queries: tuple[str, ...], index: int) -> Source | None:
        headers = {"Authorization": f"Bearer {self.api_token}", "Accept": "application/json"}
        seen_host_ids: set[str] = set()
        devices: list[dict[str, str]] = []
        used_query = user_queries[0]
        for user_query in user_queries[:2]:
            params = {
                "query": user_query,
                "page": "0",
                "per_page": "10",
                "order_key": "hostname",
                "device_mapping": "true",
                "populate_users": "true",
                "populate_software": "false",
                "populate_policies": "false",
                "disable_failing_policies": "true",
            }
            url = f"{self.base_url}/api/v1/fleet/hosts?{urlencode(params)}"
            response = await _read_only_get(client, url, headers)
            if response.status_code == 404:
                continue
            response.raise_for_status()
            hosts = _hosts_from_response(response.json())
            if hosts:
                used_query = user_query
            for host in hosts:
                host_id = _first_text(host.get("id"))
                key = host_id or _first_text(host.get("hostname"), host.get("computer_name"), host.get("display_name"))
                if not key or key in seen_host_ids:
                    continue
                seen_host_ids.add(key)
                devices.append(_device_summary(host, self.base_url))
            if devices:
                break

        if not devices:
            return None

        snippet = json.dumps(
            {
                "lookup": used_query,
                "count": len(devices),
                "devices": devices,
            },
            separators=(",", ":"),
        )
        return Source(
            id=f"fleetdm_user_devices_{index}",
            title=f"Fleet devices for {used_query}",
            url=f"{self.base_url}/hosts/manage?{urlencode({'query': used_query})}",
            snippet=snippet,
            authority="FleetDMUserDevices",
            accessible=True,
        )

    async def _host_source(self, client: httpx.AsyncClient, identifier: str, index: int) -> Source | None:
        headers = {"Authorization": f"Bearer {self.api_token}", "Accept": "application/json"}
        fleet_host_id = _fleet_host_id_identifier(identifier)
        if fleet_host_id:
            host_url = f"{self.base_url}/api/v1/fleet/hosts/{fleet_host_id}"
        else:
            host_url = f"{self.base_url}/api/v1/fleet/hosts/identifier/{quote(identifier, safe='')}"
        response = await _read_only_get(client, host_url, headers)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        host_data = response.json()
        host = _unwrap(host_data, "host")
        if not host:
            return None

        health = {}
        host_id = host.get("id")
        if host_id:
            health_url = f"{self.base_url}/api/v1/fleet/hosts/{host_id}/health"
            health_response = await _read_only_get(client, health_url, headers)
            if health_response.status_code < 400:
                health = _unwrap(health_response.json(), "health")

        hostname = _first_text(host.get("hostname"), host.get("computer_name"), identifier)
        title = f"Fleet device health - {hostname}"
        ui_url = f"{self.base_url}/hosts/{host_id}" if host_id else self.base_url
        snippet = _summarize_host(host, health)
        return Source(
            id=f"fleetdm_{index}",
            title=title,
            url=ui_url,
            snippet=snippet,
            owner_team=_first_text(host.get("team_name")),
            freshness=_first_text(health.get("updated_at"), host.get("updated_at"), host.get("seen_time")) or None,
            authority="FleetDM",
            accessible=True,
        )


async def _read_only_get(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> httpx.Response:
    _assert_read_only_fleet_request(FLEETDM_READ_ONLY_METHOD, url)
    return await client.get(url, headers=headers)


def _assert_read_only_fleet_request(method: str, url: str) -> None:
    parsed = urlparse(url)
    if method.upper() != FLEETDM_READ_ONLY_METHOD:
        raise FleetDMReadOnlyGuardError("FleetDM integration only permits read-only GET requests.")
    if not any(pattern.match(parsed.path) for pattern in FLEETDM_ALLOWED_PATH_PATTERNS):
        raise FleetDMReadOnlyGuardError(f"FleetDM path is not on the read-only allowlist: {parsed.path}")
    if parsed.path == "/api/v1/fleet/hosts":
        _assert_safe_hosts_query(parsed.query)


def _assert_safe_hosts_query(query_string: str) -> None:
    params = parse_qs(query_string, keep_blank_values=True)
    unknown = set(params) - FLEETDM_HOSTS_QUERY_ALLOWED_PARAMS
    if unknown:
        raise FleetDMReadOnlyGuardError(f"FleetDM hosts query includes non-allowlisted parameters: {', '.join(sorted(unknown))}")
    query_values = params.get("query") or []
    if len(query_values) != 1 or not query_values[0].strip():
        raise FleetDMReadOnlyGuardError("FleetDM host list lookup requires a non-empty query parameter.")
    per_page = _int_param(params.get("per_page", ["10"])[0])
    if per_page is None or per_page < 1 or per_page > 10:
        raise FleetDMReadOnlyGuardError("FleetDM host list lookup is limited to 10 results.")
    if (params.get("order_key") or ["hostname"])[0] not in {"hostname", "display_name", "seen_time"}:
        raise FleetDMReadOnlyGuardError("FleetDM host list lookup has a non-allowlisted order_key.")


def extract_host_identifiers(text: str) -> tuple[str, ...]:
    observation = parse_polo_observation(text)
    candidates: list[str] = []
    if observation.device_name:
        candidates.append(observation.device_name)

    candidates.extend(_fleet_host_id_identifiers(text))
    host = extract_host_identifier(text)
    if host:
        candidates.append(host)
    candidates.extend(token for token in device_selector_tokens(text) if is_likely_host_identifier(token))

    deduped: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        normalized = candidate.strip(" .,:;()[]")
        if not normalized or normalized.lower().startswith("cve-"):
            continue
        key = normalized.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(normalized)
    return tuple(deduped)


def _fleet_host_id_identifiers(text: str) -> list[str]:
    identifiers: list[str] = []
    for match in re.finditer(r"https?://\S+", text):
        url = match.group(0).strip(" <>).,;")
        parsed = urlparse(url)
        host_match = re.search(r"/hosts/([0-9]+)(?:$|[/?#])", parsed.path + ("?" if parsed.query else ""))
        if host_match:
            identifiers.append(f"fleet_host_id:{host_match.group(1)}")
    identifiers.extend(
        f"fleet_host_id:{match.group(1)}"
        for match in re.finditer(r"\bfleet\s+host\s+(?:id\s+)?([0-9]{2,})\b", text, flags=re.IGNORECASE)
    )
    return identifiers


def _fleet_host_id_identifier(identifier: str) -> str:
    compact = identifier.strip()
    if compact.startswith("fleet_host_id:"):
        value = compact.split(":", 1)[1].strip()
        return value if value.isdigit() else ""
    return compact if compact.isdigit() else ""


def extract_user_lookup_queries(text: str, requester_identity: str = "") -> tuple[str, ...]:
    lowered = text.lower()
    wants_own_devices = any(phrase in lowered for phrase in ("my devices", "my systems", "my laptops", "my computers", "my machines"))
    subject = classify_device_subject(text, requester_identity)
    candidates: list[str] = []
    if subject.scope in {DeviceSubjectScope.REQUESTER_CURRENT, DeviceSubjectScope.REQUESTER_OMNISTATION, DeviceSubjectScope.REQUESTER_OWNED} and requester_identity:
        candidates.append(requester_identity)
    elif subject.scope == DeviceSubjectScope.OTHER_USER and subject.target_user:
        candidates.append(subject.target_user)
    elif wants_own_devices and requester_identity:
        candidates.append(requester_identity)

    email_matches = [match.group(0) for match in re.finditer(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)]
    candidates.extend(email for email in email_matches if email not in candidates)
    if not email_matches:
        patterns = (
            r"(?:systems|devices|laptops|computers|machines)\s+(?:for|under|assigned to|belonging to)\s+([A-Za-z][A-Za-z0-9._-]+)",
            r"(?:the\s+)?(?:user|username|employee)(?!')\s+(?:is\s+)?([A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?)",
            r"how many\s+(?:systems|devices|laptops|computers|machines)\s+does\s+([A-Za-z][A-Za-z0-9._-]+)\s+have",
            r"@([A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+){0,2})",
            r"([A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?)'s\s+(?:systems|devices|laptops|computers|machines)",
            r"([A-Za-z][A-Za-z0-9._-]+(?:\s+[A-Za-z][A-Za-z0-9._-]+)?)'s\s+(?:device|system|laptop|computer|machine|mac|macbook|pc|windows)",
        )
        for pattern in patterns:
            candidates.extend(match.group(1) for match in re.finditer(pattern, text, flags=re.IGNORECASE))

    normalized: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        value = _normalize_user_lookup(candidate)
        if not value:
            continue
        values = (value,) if "@" in value or " " in value else (f"{value}@{DEFAULT_EMAIL_DOMAIN}", value)
        for item in values:
            key = item.lower()
            if key in seen:
                continue
            seen.add(key)
            normalized.append(item)
    return tuple(normalized[:3])


def _summarize_host(host: dict[str, Any], health: dict[str, Any]) -> str:
    parts = [
        f"Fleet host: {_first_text(host.get('hostname'), host.get('computer_name'), 'unknown')}",
        f"status: {_first_text(host.get('status'), 'unknown')}",
        f"platform: {_first_text(host.get('platform'), host.get('platform_like'), 'unknown')}",
        f"OS: {_first_text(host.get('os_version'), health.get('os_version'), 'unknown')}",
    ]
    model = _first_text(host.get("hardware_model"), host.get("hardware_version"))
    if model:
        parts.append(f"model: {model}")
    uptime = host.get("uptime")
    if isinstance(uptime, str) and uptime:
        parts.append(f"uptime: {uptime}")
    if host.get("percent_disk_space_available") is not None:
        parts.append(f"disk available: {host.get('percent_disk_space_available')}%")
    failing_count = health.get("failing_policies_count")
    if failing_count is not None:
        parts.append(f"failing policies: {failing_count}")
    critical_count = health.get("failing_critical_policies_count")
    if critical_count is not None:
        parts.append(f"critical failing policies: {critical_count}")

    policy_lines = []
    for policy in health.get("failing_policies") or []:
        if not isinstance(policy, dict):
            continue
        name = _first_text(policy.get("name"))
        resolution = _first_text(policy.get("resolution"))
        if name and resolution:
            policy_lines.append(f"{name}: {resolution}")
        elif name:
            policy_lines.append(name)
    if policy_lines:
        parts.append("failing policy guidance: " + " | ".join(policy_lines[:3]))

    vulnerable = []
    for software in health.get("vulnerable_software") or []:
        if not isinstance(software, dict):
            continue
        name = _first_text(software.get("name"))
        version = _first_text(software.get("version"))
        if name:
            vulnerable.append(f"{name} {version}".strip())
    if vulnerable:
        parts.append("vulnerable software: " + ", ".join(vulnerable[:5]))

    health_flags = _health_flags_from_policies(policy_lines, vulnerable)
    if health_flags:
        parts.append("health flags: " + ", ".join(health_flags[:6]))

    return "; ".join(parts)


def _health_flags_from_policies(policy_lines: list[str], vulnerable: list[str]) -> list[str]:
    flags: list[str] = []
    text = " | ".join((*policy_lines, *vulnerable)).lower()
    categories = (
        ("driver/update", ("driver", "bios", "firmware", "update", "supportassist", "vantage", "command update")),
        ("battery/power", ("battery", "power", "sleep", "hibernate")),
        ("display/audio", ("display", "graphics", "gpu", "monitor", "dock", "audio", "sound", "camera", "microphone")),
        ("network/vpn", ("network", "wifi", "wi-fi", "vpn", "globalprotect", "dns")),
        ("storage", ("disk", "storage", "free space")),
        ("security/compliance", ("cve", "vulnerab", "encryption", "firewall", "antivirus", "crowdstrike", "defender")),
    )
    for label, needles in categories:
        if any(needle in text for needle in needles):
            flags.append(label)
    return flags


def _hosts_from_response(data: dict[str, Any]) -> list[dict[str, Any]]:
    hosts = data.get("hosts") if isinstance(data, dict) else None
    if isinstance(hosts, list):
        return [host for host in hosts if isinstance(host, dict)]
    return []


def _device_summary(host: dict[str, Any], base_url: str) -> dict[str, str]:
    host_id = _first_text(host.get("id"))
    hostname = _first_text(host.get("hostname"), host.get("computer_name"), host.get("display_name"), "unknown")
    return {
        "hostname": hostname,
        "url": f"{base_url}/hosts/{host_id}" if host_id else base_url,
        "status": _first_text(host.get("status"), "unknown"),
        "platform": _first_text(host.get("platform"), host.get("platform_like"), "unknown"),
        "model": _first_text(host.get("hardware_model"), host.get("hardware_version")),
        "serial": _first_text(host.get("hardware_serial")),
        "os": _first_text(host.get("os_version")),
        "last_seen": _first_text(host.get("seen_time"), host.get("updated_at")),
        "team": _first_text(host.get("team_name"), host.get("fleet_name")),
        "owner": _owner_from_host(host),
    }


def _owner_from_host(host: dict[str, Any]) -> str:
    for key in ("device_mapping", "users"):
        values = host.get(key)
        if not isinstance(values, list):
            continue
        for value in values:
            if not isinstance(value, dict):
                continue
            email = _first_text(value.get("email"), value.get("username"))
            if email:
                return email
    return ""


def _normalize_user_lookup(candidate: str) -> str:
    value = candidate.strip(" \t\n\r.,:;()[]<>")
    if not value:
        return ""
    if value.lower().startswith("the "):
        return ""
    blocked = {"this", "that", "the", "a", "an", "user", "username", "device", "devices", "systems", "system"}
    if value.lower() in blocked:
        return ""
    if value.lower().startswith(("nv-", "desktop-", "omni-")):
        return ""
    return value


def _int_param(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _unwrap(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    return value if isinstance(value, dict) else data


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if value is not None and not isinstance(value, (dict, list, tuple)):
            return str(value).strip()
    return ""
