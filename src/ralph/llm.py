from __future__ import annotations

import re
from typing import Any

import httpx

from ralph.intent import analyze_intent
from ralph.models import Claim, ClaimType, Confidence, Source, StructuredAnswer
from ralph.source_policy import is_external_source
from ralph.triage import guided_follow_up_question
from ralph.validators import clarification_needed_reason


class AnswerGenerationError(RuntimeError):
    pass


class InternalLLMAnswerGenerator:
    def __init__(
        self,
        gateway_url: str,
        api_token: str,
        timeout_seconds: float = 12.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.gateway_url = gateway_url
        self.api_token = api_token
        self.timeout_seconds = timeout_seconds
        self.client = client

    async def generate(self, ticket_text: str, sources: tuple[Source, ...]) -> StructuredAnswer:
        if not self.gateway_url or not self.api_token:
            raise AnswerGenerationError("Internal LLM gateway is not configured.")

        payload = {
            "policy": "no_proof_no_fix",
            "source_precedence": "internal_first_external_secondary",
            "source_rules": [
                "Prefer internal NVIDIA/Fleet/ServiceNow/Confluence/SharePoint/Glean sources over external sources.",
                "Use external/vendor sources only as secondary reference material unless no internal source exists.",
                "External sources must be official vendor/platform docs or another trusted product documentation site; avoid forums, wikis, blogs, and generic public pages.",
                "For Windows issues, prefer Microsoft Support or Microsoft Learn when external docs are needed.",
                "For Mac/macOS issues, prefer Apple Support when external docs are needed.",
                "Do not make high-confidence remediation claims from external-only evidence.",
            ],
            "identity": "Ralph is an internal operational support copilot for service desk and help desk agents.",
            "interaction_style": (
                "Answer like a calm senior support teammate. Do not sound like documentation. "
                "For active issues, produce only the shortest useful operational guidance: "
                "one next check, one to three practical actions, short why, and escalation condition. "
                "Do not expose source names, raw URLs, backend health, validation gates, tests, watchmen, or connector mechanics."
            ),
            "device_scope_policy": [
                "Classify device scope before answering: requester current device, requester secondary device, requester OmniStation, another user's device, or unknown.",
                "Codex, SSH, and MCP diagnostics are requester-local only; never inspect another user's local Codex, SSH, MCP, files, tokens, or secrets.",
                "OmniStation requests should use Fleet first and remain read-only unless a repair action is explicitly approved.",
            ],
            "ticket_text": ticket_text,
            "sources": [
                {
                    "id": source.id,
                    "title": source.title,
                    "url": source.url,
                    "snippet": source.snippet,
                    "owner_team": source.owner_team,
                    "freshness": source.freshness,
                    "authority": source.authority,
                }
                for source in sources
            ],
            "output_schema": {
                "claims": [
                    {
                        "claim": "string",
                        "type": "recommended_step | hypothesis | escalation | question",
                        "source_ids": ["src_1"],
                        "confidence": "high | medium | needs_more_evidence",
                        "allowed": True,
                    }
                ],
                "confidence": "high | medium | needs_more_evidence",
                "escalation_owner": "string | null",
                "source_gaps": ["string"],
            },
        }
        headers = {"Authorization": f"Bearer {self.api_token}"}

        close_client = False
        client = self.client
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout_seconds)
            close_client = True

        try:
            response = await client.post(self.gateway_url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            return parse_structured_answer(data)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise AnswerGenerationError("Internal LLM answer generation failed.") from exc
        finally:
            if close_client:
                await client.aclose()


def parse_structured_answer(data: dict[str, Any]) -> StructuredAnswer:
    claims: list[Claim] = []
    for raw_claim in data.get("claims", []):
        claim_type = _enum_or_default(ClaimType, raw_claim.get("type"), ClaimType.QUESTION)
        confidence = _enum_or_default(
            Confidence,
            raw_claim.get("confidence"),
            Confidence.NEEDS_MORE_EVIDENCE,
        )
        source_ids = tuple(str(item) for item in raw_claim.get("source_ids", []) if str(item).strip())
        claims.append(
            Claim(
                claim=str(raw_claim.get("claim", "")).strip(),
                type=claim_type,
                source_ids=source_ids,
                confidence=confidence,
                allowed=bool(raw_claim.get("allowed", False)),
                validation_evidence=raw_claim.get("validation_evidence"),
            )
        )

    return StructuredAnswer(
        claims=tuple(claim for claim in claims if claim.claim),
        confidence=_enum_or_default(
            Confidence,
            data.get("confidence"),
            Confidence.NEEDS_MORE_EVIDENCE,
        ),
        escalation_owner=data.get("escalation_owner"),
        source_gaps=tuple(str(item) for item in data.get("source_gaps", []) if str(item).strip()),
    )


class ExtractiveAnswerGenerator:
    async def generate(self, ticket_text: str, sources: tuple[Source, ...]) -> StructuredAnswer:
        claims: list[Claim] = []
        intent = analyze_intent(ticket_text)
        clarification_reason = clarification_needed_reason(ticket_text, intent.label)
        if clarification_reason:
            return StructuredAnswer(
                claims=(
                    Claim(
                        claim=guided_follow_up_question(ticket_text, intent.label, clarification_reason),
                        type=ClaimType.QUESTION,
                        confidence=Confidence.NEEDS_MORE_EVIDENCE,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.NEEDS_MORE_EVIDENCE,
            )

        if intent.label == "device_lookup" and sources:
            return StructuredAnswer(
                claims=(
                    Claim(
                        claim="Review the Fleet device list and choose the hostname to inspect next.",
                        type=ClaimType.HYPOTHESIS,
                        source_ids=(sources[0].id,),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            )

        if intent.label == "simple_question" and sources:
            source = _first_answer_source(sources)
            excerpt = _short_excerpt(source.snippet, max_chars=220)
            return StructuredAnswer(
                claims=(
                    Claim(
                        claim=_quick_answer_from_source(source, excerpt),
                        type=ClaimType.HYPOTHESIS,
                        source_ids=(source.id,),
                        confidence=Confidence.MEDIUM,
                        allowed=True,
                    ),
                ),
                confidence=Confidence.MEDIUM,
            )

        max_sources = 1 if intent.label == "endpoint_power_boot" else 2
        has_internal_sources = any(not is_external_source(source) for source in sources)
        for source in sources[:max_sources]:
            if has_internal_sources and is_external_source(source):
                continue
            if intent.label == "device_health" and source.authority == "FleetDM":
                claims.extend(_fleet_health_claims(source))
                continue

            excerpt = _short_excerpt(source.snippet)
            if not excerpt:
                continue
            claim = excerpt
            if intent.label == "endpoint_power_boot":
                claim = _boot_step_from_source(source, excerpt)
            elif intent.label == "endpoint_peripheral":
                if not any(existing.type == ClaimType.HYPOTHESIS for existing in claims):
                    claims.append(
                        Claim(
                            claim=_peripheral_meaning_from_source(source),
                            type=ClaimType.HYPOTHESIS,
                            source_ids=(source.id,),
                            confidence=Confidence.MEDIUM,
                            allowed=True,
                        )
                    )
                claim = _peripheral_step_from_source(source, excerpt)
            elif intent.label == "endpoint_performance":
                if not any(existing.type == ClaimType.HYPOTHESIS for existing in claims):
                    claims.append(
                        Claim(
                            claim=_performance_meaning_from_source(source),
                            type=ClaimType.HYPOTHESIS,
                            source_ids=(source.id,),
                            confidence=Confidence.MEDIUM,
                            allowed=True,
                        )
                    )
                claim = _performance_step_from_source(source, excerpt)
            elif intent.label == "network_access":
                if not any(existing.type == ClaimType.HYPOTHESIS for existing in claims):
                    claims.append(
                        Claim(
                            claim=_network_meaning_from_source(source),
                            type=ClaimType.HYPOTHESIS,
                            source_ids=(source.id,),
                            confidence=Confidence.MEDIUM,
                            allowed=True,
                        )
                    )
                claim = _network_step_from_source(source, excerpt)
            elif intent.label == "app_notification":
                if not any(existing.type == ClaimType.HYPOTHESIS for existing in claims):
                    claims.append(
                        Claim(
                            claim=_notification_meaning_from_source(source),
                            type=ClaimType.HYPOTHESIS,
                            source_ids=(source.id,),
                            confidence=Confidence.MEDIUM,
                            allowed=True,
                        )
                    )
                claim = _notification_step_from_source(source, excerpt, ticket_text)
            elif intent.label == "device_health":
                claim = f"Device-health guidance: {excerpt}"
            elif is_external_source(source):
                claim = f"Vendor reference to verify against internal process: {excerpt}"
            if _has_equivalent_claim(claims, claim, ClaimType.RECOMMENDED_STEP):
                continue
            claims.append(
                Claim(
                    claim=claim,
                    type=ClaimType.RECOMMENDED_STEP,
                    source_ids=(source.id,),
                    confidence=Confidence.MEDIUM,
                    allowed=True,
                )
            )
        if intent.label in {
            "endpoint_power_boot",
            "endpoint_peripheral",
            "endpoint_performance",
            "network_access",
            "app_notification",
            "device_health",
        }:
            claims.append(
                Claim(
                    claim=guided_follow_up_question(ticket_text, intent.label),
                    type=ClaimType.QUESTION,
                    confidence=Confidence.NEEDS_MORE_EVIDENCE,
                    allowed=True,
                )
            )

        if not claims:
            return StructuredAnswer(
                confidence=Confidence.NEEDS_MORE_EVIDENCE,
                source_gaps=("Sources were retrieved but did not include usable snippets.",),
            )

        return StructuredAnswer(
            claims=tuple(claims),
            confidence=Confidence.MEDIUM,
            escalation_owner=None,
            source_gaps=(),
        )


class FallbackAnswerGenerator:
    def __init__(self, primary: InternalLLMAnswerGenerator, fallback: ExtractiveAnswerGenerator | None = None) -> None:
        self.primary = primary
        self.fallback = fallback

    async def generate(self, ticket_text: str, sources: tuple[Source, ...]) -> StructuredAnswer:
        try:
            return await self.primary.generate(ticket_text, sources)
        except AnswerGenerationError:
            if self.fallback is None:
                raise
            return await self.fallback.generate(ticket_text, sources)


def _enum_or_default(enum_type: type, value: Any, default: Any) -> Any:
    try:
        return enum_type(value)
    except ValueError:
        return default


def _has_equivalent_claim(claims: list[Claim], claim: str, claim_type: ClaimType) -> bool:
    normalized = _normalize_claim_for_dedupe(claim)
    return any(existing.type == claim_type and _normalize_claim_for_dedupe(existing.claim) == normalized for existing in claims)


def _normalize_claim_for_dedupe(claim: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", claim.lower()).strip()


def _short_excerpt(text: str, max_chars: int = 260) -> str:
    compact = _strip_raw_urls(" ".join(text.split()))
    if not compact:
        return ""
    if len(compact) <= max_chars:
        return compact
    clipped = compact[:max_chars].rsplit(" ", 1)[0].rstrip(".,;:")
    return f"{clipped}..."


def _boot_step_from_source(source: Source, excerpt: str) -> str:
    title = _clean_source_title(source.title)
    body = f"{source.title} {source.snippet}".lower()
    if is_external_source(source):
        return f"Vendor reference to verify against internal process: {excerpt}"
    if any(term in body for term in ("startup repair", "safe mode", "bootrec", "recovery")):
        return f"If the device has power and Windows reaches startup or recovery, use `{title}` for the documented startup repair / safe mode path."
    return f"If the device has power and Windows still will not boot, use `{title}` for the documented boot-triage path."


def _peripheral_step_from_source(source: Source, excerpt: str) -> str:
    body = f"{source.title} {source.snippet}".lower()
    if is_external_source(source):
        return f"Vendor reference to verify against internal process: {excerpt}"
    if any(term in body for term in ("screen", "black screen", "display", "monitor", "flicker", "flickering")):
        return "Confirm whether the flicker is on the built-in display, an external monitor, or both; then check dock/cable path, display settings, graphics driver/update state, and when the flicker starts."
    if "camera" in body or "webcam" in body:
        if any(term in body for term in ("privacy", "permission", "device manager", "troubleshooter", "driver")):
            return "Check app/privacy permission, reset the camera in Device Manager, then validate the driver or camera troubleshooter result."
        return "Follow the documented camera troubleshooting path and capture the exact error if it fails again."
    if "microphone" in body or "audio" in body or "speaker" in body:
        return "Confirm app permission, selected input/output device, and audio driver state."
    if "dock" in body or "monitor" in body or "display" in body:
        return "Reseat the connection, confirm power, then check display selection and driver state."
    return "Follow the documented endpoint-device troubleshooting path and capture the exact failing step."


def _peripheral_meaning_from_source(source: Source) -> str:
    body = f"{source.title} {source.snippet}".lower()
    if any(term in body for term in ("screen", "black screen", "display", "monitor", "flicker", "flickering")):
        return "This looks like a display path issue, but the next step depends on whether it affects the built-in screen, an external monitor, or both."
    if "camera" in body or "webcam" in body:
        return "This lines up with a camera permission, device, driver, or Windows troubleshooter path before treating it as hardware failure."
    if "microphone" in body or "audio" in body or "speaker" in body:
        return "This lines up with app permission, selected audio device, or driver state as the first checks."
    if "dock" in body or "monitor" in body or "display" in body:
        return "This lines up with connection, power, display selection, or driver state as the first checks."
    return "This lines up with endpoint-device state and local configuration as the first checks."


def _performance_step_from_source(source: Source, excerpt: str) -> str:
    body = f"{source.title} {source.snippet}".lower()
    if is_external_source(source):
        return f"Vendor reference to verify against internal process: {excerpt}"
    checks: list[str] = []
    if any(term in body for term in ("cpu", "process", "top process", "resource")):
        checks.append("top CPU processes")
    if any(term in body for term in ("memory", "ram", "swap")):
        checks.append("memory pressure")
    if any(term in body for term in ("disk", "storage")):
        checks.append("disk space and disk pressure")
    if any(term in body for term in ("thermal", "temperature", "overheat", "fan", "hot")):
        checks.append("thermal sensors, fan state, and airflow")
    if any(term in body for term in ("uptime", "reboot", "restart")):
        checks.append("uptime and pending restart")
    if not checks:
        checks.append("current CPU, memory, disk, uptime, and top-process state")
    return f"Check {', '.join(checks[:4])}; then compare the result to what the user was doing when the symptom started."


def _performance_meaning_from_source(source: Source) -> str:
    body = f"{source.title} {source.snippet}".lower()
    if any(term in body for term in ("cpu", "process", "memory", "ram", "swap")):
        return "This lines up with process or resource pressure before treating it as hardware failure."
    if any(term in body for term in ("thermal", "temperature", "overheat", "fan", "hot")):
        return "This lines up with thermal state, background load, uptime, or update posture as the first checks."
    if any(term in body for term in ("battery", "power")):
        return "This lines up with power, battery, and background activity as the first checks."
    return "This lines up with endpoint performance signals that should be checked before escalation."


def _network_step_from_source(source: Source, excerpt: str) -> str:
    body = f"{source.title} {source.snippet}".lower()
    if is_external_source(source):
        return f"Vendor reference to verify against internal process: {excerpt}"
    if any(term in body for term in ("globalprotect", "vpn", "tunnel", "default route", "utun")):
        return "Confirm VPN state, default route, DNS servers, and recent disconnect timing before routing to the network/VPN owner."
    if any(term in body for term in ("wifi", "wi-fi", "wireless", "ssid", "nvwrls2", "nv_visitor")):
        return "Confirm SSID, signal quality, DNS/default route, and whether the device is on corporate Wi-Fi or visitor Wi-Fi."
    if any(term in body for term in ("dns", "resolver", "search domain")):
        return "Confirm DNS resolver/search-domain state and whether the issue is name resolution or network reachability."
    return "Confirm the failing path, connection state, route/DNS state, and whether the issue is isolated to one device."


def _network_meaning_from_source(source: Source) -> str:
    body = f"{source.title} {source.snippet}".lower()
    if any(term in body for term in ("globalprotect", "vpn", "tunnel", "utun")):
        return "This lines up with VPN tunnel, route, or DNS state as the first thing to verify."
    if any(term in body for term in ("wifi", "wi-fi", "wireless", "ssid", "nvwrls2", "nv_visitor")):
        return "This lines up with Wi-Fi selection, signal quality, or corporate-network posture as the first checks."
    if any(term in body for term in ("dns", "resolver")):
        return "This lines up with DNS or name-resolution state before treating it as a service outage."
    return "This lines up with network path, routing, or connectivity state as the first checks."


def _notification_step_from_source(source: Source, excerpt: str, ticket_text: str = "") -> str:
    body = f"{source.title} {source.snippet}".lower()
    request = ticket_text.lower()
    if is_external_source(source):
        return f"Vendor reference to verify against internal process: {excerpt}"
    if "outlook" in body:
        if any(term in request for term in ("mac", "macos")):
            return "On Mac, check System Settings > Notifications > Microsoft Outlook, Outlook Settings > Notifications & Sounds, Focus/DND, and alert output."
        if "windows" in request:
            return "On Windows, check Settings > System > Notifications > Outlook, Focus assist/DND, volume/output, then reopen Outlook."
        return "Check Outlook notification settings, OS notification permission, Focus/DND, alert volume/output, then reopen Outlook."
    if any(term in body for term in ("teams", "slack", "zoom", "webex")):
        return "Check the app notification setting, OS notification permission, Focus/DND, selected output device, and app state before reinstalling."
    return "Check app notification settings, OS notification permission, Focus/DND, alert volume/output, and whether the app is running."


def _notification_meaning_from_source(source: Source) -> str:
    body = f"{source.title} {source.snippet}".lower()
    if "notification settings" in body or "notification setting" in body:
        return "This lines up with app notification settings, alert volume, output device, or OS notification permission."
    if any(term in body for term in ("focus", "do not disturb", "dnd")):
        return "This lines up with Focus/DND or OS notification permission before treating it as an app failure."
    if any(term in body for term in ("sound", "alert", "volume", "output")):
        return "This lines up with app notification settings, alert volume, output device, or OS notification permission."
    return "This lines up with app-level and OS-level notification settings as the first checks."


def _quick_answer_from_source(source: Source, excerpt: str) -> str:
    title = _clean_source_title(source.title)
    if is_external_source(source):
        return f"Vendor reference: {excerpt}"
    return f"{title}: {excerpt}"


def _first_answer_source(sources: tuple[Source, ...]) -> Source:
    internal = [source for source in sources if not is_external_source(source)]
    return (internal or list(sources))[0]


def _clean_source_title(title: str) -> str:
    cleaned = " ".join(title.split()).strip()
    for prefix in ("Internal - ", "Internal: "):
        if cleaned.lower().startswith(prefix.lower()):
            return cleaned[len(prefix):].strip() or cleaned
    return cleaned or "the internal runbook"


def _strip_raw_urls(text: str) -> str:
    without_slack_links = re.sub(r"<https?://[^|>]+\\|([^>]+)>", r"\1", text)
    without_urls = re.sub(r"https?://\S+", "", without_slack_links)
    without_labels = re.sub(r"\bexternal site:\s*", "", without_urls, flags=re.IGNORECASE)
    return " ".join(without_labels.split()).strip(" -")


def _fleet_health_claims(source: Source) -> list[Claim]:
    snippet = " ".join(source.snippet.split())
    has_health_fields = False
    for label in ("status", "platform", "OS", "model", "uptime", "disk available", "failing policies", "critical failing policies", "vulnerable software"):
        value = _field_value(snippet, label)
        if value:
            has_health_fields = True

    claims: list[Claim] = []
    if has_health_fields:
        claims.append(
            Claim(
                claim="Fleet returned current device health details for this host.",
                type=ClaimType.HYPOTHESIS,
                source_ids=(source.id,),
                confidence=Confidence.MEDIUM,
                allowed=True,
            )
        )

    guidance = _field_value(snippet, "failing policy guidance")
    if guidance:
        claims.append(
            Claim(
                claim=guidance,
                type=ClaimType.RECOMMENDED_STEP,
                source_ids=(source.id,),
                confidence=Confidence.MEDIUM,
                allowed=True,
            )
        )
    return claims


def _field_value(text: str, label: str) -> str:
    prefix = f"{label}: "
    start = text.lower().find(prefix.lower())
    if start < 0:
        return ""
    value_start = start + len(prefix)
    rest = text[value_start:]
    value = rest.split(";", 1)[0].strip()
    return _short_excerpt(value, max_chars=180)


def _first_owner(sources: tuple[Source, ...]) -> str | None:
    for source in sources:
        if source.owner_team:
            return source.owner_team
    return None
