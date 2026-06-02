from __future__ import annotations

from urllib.parse import urlparse

from ralph.models import Source


INTERNAL_AUTHORITIES = {
    "confluence",
    "databricks",
    "fleetdm",
    "fleetdmuserdevices",
    "jira",
    "rovo",
    "servicenow",
    "sharepoint",
}

INTERNAL_DOMAIN_SUFFIXES = (
    "nvidia.com",
    "nvidia.sharepoint.com",
    "servicenow.example.com",
    "nvidia.atlassian.net",
    "nvidiaenterprise.slack.com",
    "nvda.com",
)

WINDOWS_OFFICIAL_DOC_HOSTS = (
    "support.microsoft.com",
    "learn.microsoft.com",
)

APPLE_OFFICIAL_DOC_HOSTS = (
    "support.apple.com",
)

LENOVO_OFFICIAL_DOC_HOSTS = (
    "pcsupport.lenovo.com",
    "support.lenovo.com",
    "download.lenovo.com",
)

DELL_OFFICIAL_DOC_HOSTS = (
    "www.dell.com",
    "dell.com",
    "support.dell.com",
    "dl.dell.com",
)

TRUSTED_EXTERNAL_DOMAIN_SUFFIXES = (
    *WINDOWS_OFFICIAL_DOC_HOSTS,
    *APPLE_OFFICIAL_DOC_HOSTS,
    *LENOVO_OFFICIAL_DOC_HOSTS,
    *DELL_OFFICIAL_DOC_HOSTS,
    "docs.microsoft.com",
    "docs.github.com",
    "support.google.com",
    "support.slack.com",
    "support.atlassian.com",
    "docs.atlassian.com",
    "docs.databricks.com",
    "docs.servicenow.com",
    "help.salesforce.com",
    "docs.fleetdm.com",
    "fleetdm.com",
    "help.okta.com",
    "support.okta.com",
    "duo.com",
    "support.duo.com",
    "docs.paloaltonetworks.com",
    "knowledgebase.paloaltonetworks.com",
    "support.paloaltonetworks.com",
)

LOW_TRUST_EXTERNAL_DOMAIN_SUFFIXES = (
    "wikipedia.org",
    "wikihow.com",
    "quora.com",
    "reddit.com",
    "medium.com",
    "blogspot.com",
    "wordpress.com",
    "groovypost.com",
)



def is_internal_source(source: Source) -> bool:
    authority = (source.authority or "").strip().lower()
    hostname = urlparse(source.url).hostname or ""
    hostname = hostname.lower()

    if _is_internal_hostname(hostname):
        return True
    if authority in INTERNAL_AUTHORITIES:
        return True
    return False


def is_external_source(source: Source) -> bool:
    return bool(source.url) and not is_internal_source(source)


def is_trusted_external_source(source: Source) -> bool:
    if not is_external_source(source):
        return False
    hostname = (urlparse(source.url).hostname or "").lower()
    return _hostname_in(hostname, TRUSTED_EXTERNAL_DOMAIN_SUFFIXES) and not is_low_trust_external_source(source)


def is_low_trust_external_source(source: Source) -> bool:
    if not is_external_source(source):
        return False
    hostname = (urlparse(source.url).hostname or "").lower()
    return _hostname_in(hostname, LOW_TRUST_EXTERNAL_DOMAIN_SUFFIXES)


def order_sources_internal_first(sources: tuple[Source, ...], platform_hint: str | None = None) -> tuple[Source, ...]:
    indexed = list(enumerate(sources))
    indexed.sort(key=lambda item: (0 if is_internal_source(item[1]) else 1, official_vendor_rank(item[1], platform_hint), item[0]))
    return tuple(source for _, source in indexed)


def order_source_ids_internal_first(source_ids: tuple[str, ...], sources_by_id: dict[str, Source], platform_hint: str | None = None) -> tuple[str, ...]:
    indexed = [(index, source_id, sources_by_id.get(source_id)) for index, source_id in enumerate(source_ids)]
    indexed.sort(key=lambda item: (0 if item[2] and is_internal_source(item[2]) else 1, official_vendor_rank(item[2], platform_hint) if item[2] else 99, item[0]))
    return tuple(source_id for _, source_id, _ in indexed)


def official_vendor_rank(source: Source, platform_hint: str | None = None) -> int:
    if is_internal_source(source):
        return 0

    hostname = (urlparse(source.url).hostname or "").lower()
    hint = (platform_hint or "").strip().lower()
    is_microsoft = _hostname_in(hostname, WINDOWS_OFFICIAL_DOC_HOSTS)
    is_apple = _hostname_in(hostname, APPLE_OFFICIAL_DOC_HOSTS)
    is_lenovo = _hostname_in(hostname, LENOVO_OFFICIAL_DOC_HOSTS)
    is_dell = _hostname_in(hostname, DELL_OFFICIAL_DOC_HOSTS)
    is_trusted = _hostname_in(hostname, TRUSTED_EXTERNAL_DOMAIN_SUFFIXES)
    is_low_trust = _hostname_in(hostname, LOW_TRUST_EXTERNAL_DOMAIN_SUFFIXES)

    if is_low_trust:
        return 50

    if hint == "windows":
        if is_microsoft:
            return 0
        if is_apple:
            return 3
    elif hint in {"mac", "macos", "apple"}:
        if is_apple:
            return 0
        if is_microsoft:
            return 3
    elif hint == "lenovo":
        if is_lenovo:
            return 0
    elif hint == "dell":
        if is_dell:
            return 0
    else:
        if is_microsoft or is_apple or is_lenovo or is_dell:
            return 1

    return 2 if is_trusted else 20


def _is_internal_hostname(hostname: str) -> bool:
    if not hostname:
        return False
    return any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in INTERNAL_DOMAIN_SUFFIXES)


def _hostname_in(hostname: str, suffixes: tuple[str, ...]) -> bool:
    return bool(hostname) and any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in suffixes)
