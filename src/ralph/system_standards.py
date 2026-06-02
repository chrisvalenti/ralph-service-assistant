from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re


@dataclass(frozen=True)
class SystemStandardsKb:
    number: str
    title: str
    url: str
    workflow_state: str
    published: str
    updated: str
    valid_to: str


@dataclass(frozen=True)
class StandardModel:
    manufacturer: str
    model_family: str
    category: str
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class VendorSupportPath:
    manufacturer: str
    label: str
    url: str
    driver_guidance: str


SYSTEM_STANDARDS_KB = SystemStandardsKb(
    number="KB0021722",
    title="IT Systems Standard",
    url="https://servicenow.example.com/esc?id=kb_article&sysparm_article=KB0021722",
    workflow_state="Outdated",
    published="2025-02-03",
    updated="2025-02-03",
    valid_to="2025-07-21",
)

STANDARD_MODELS: tuple[StandardModel, ...] = (
    StandardModel("Lenovo", "ThinkPad X1 Carbon", "PC laptop - general purpose", ("thinkpad x1 carbon", "x1 carbon")),
    StandardModel("Lenovo", "ThinkPad P16", "PC laptop - accelerated", ("thinkpad p16", "p16 gen")),
    StandardModel("Dell", "Precision 5490", "PC laptop - general purpose", ("precision 5490",)),
    StandardModel("Dell", "Precision 5690", "PC laptop - general purpose", ("precision 5690",)),
    StandardModel("Dell", "Precision 7680", "PC laptop - accelerated", ("precision 7680",)),
    StandardModel("Dell", "OptiPlex 7020", "desktop - general purpose", ("optiplex 7020",)),
    StandardModel("Dell", "Precision 3680", "desktop - general purpose", ("precision 3680",)),
    StandardModel("Dell", "Precision 7875", "desktop - accelerated", ("precision 7875",)),
    StandardModel("Dell", "P2724DEB", "monitor", ("p2724deb",)),
    StandardModel("Dell", "P3424WEB", "monitor", ("p3424web",)),
    StandardModel("Apple", "MacBook Air 13", "Mac laptop - general purpose", ("macbook air", "mac15,", "mac16,")),
    StandardModel("Apple", "MacBook Pro 14", "Mac laptop - general purpose", ("macbook pro 14", "macbookpro", "mac15,", "mac16,")),
    StandardModel("Apple", "MacBook Pro 16", "Mac laptop - general purpose", ("macbook pro 16", "macbookpro", "mac15,", "mac16,")),
    StandardModel("UNI", "UNI 2400R", "desktop - accelerated", ("uni 2400r",)),
)

VENDOR_SUPPORT_PATHS: dict[str, VendorSupportPath] = {
    "Apple": VendorSupportPath(
        "Apple",
        "Apple Support",
        "https://support.apple.com/",
        "Check System Settings > General > Software Update; Apple ships drivers and firmware through macOS updates.",
    ),
    "Dell": VendorSupportPath(
        "Dell",
        "Dell Support",
        "https://www.dell.com/support/home/en-us",
        "Run Dell Command | Update or Dell Support for BIOS, graphics, audio, network, and dock firmware updates.",
    ),
    "Lenovo": VendorSupportPath(
        "Lenovo",
        "Lenovo PC Support",
        "https://pcsupport.lenovo.com/",
        "Run Lenovo Commercial Vantage or Lenovo PC Support for BIOS, graphics, audio, network, and dock firmware updates.",
    ),
    "Microsoft": VendorSupportPath(
        "Microsoft",
        "Microsoft Windows Support",
        "https://support.microsoft.com/windows",
        "Check Windows Update > Advanced options > Optional updates for Microsoft-supplied driver updates.",
    ),
}


def standards_kb_health(today: date | None = None) -> dict[str, str | bool]:
    current_day = today or date.today()
    valid_to = date.fromisoformat(SYSTEM_STANDARDS_KB.valid_to)
    is_current = SYSTEM_STANDARDS_KB.workflow_state.lower() not in {"outdated", "retired"} and valid_to >= current_day
    detail = (
        f"{SYSTEM_STANDARDS_KB.number} {SYSTEM_STANDARDS_KB.title} is current."
        if is_current
        else f"{SYSTEM_STANDARDS_KB.number} {SYSTEM_STANDARDS_KB.title} needs owner review; state={SYSTEM_STANDARDS_KB.workflow_state}, valid_to={SYSTEM_STANDARDS_KB.valid_to}."
    )
    return {
        "number": SYSTEM_STANDARDS_KB.number,
        "title": SYSTEM_STANDARDS_KB.title,
        "url": SYSTEM_STANDARDS_KB.url,
        "workflow_state": SYSTEM_STANDARDS_KB.workflow_state,
        "valid_to": SYSTEM_STANDARDS_KB.valid_to,
        "is_current": is_current,
        "detail": detail,
    }


def standard_model_for(model: str | None, platform: str | None = None) -> StandardModel | None:
    normalized = _normalize_model(model)
    platform_normalized = (platform or "").strip().lower()
    if platform_normalized in {"darwin", "macos", "mac os", "apple"}:
        for item in STANDARD_MODELS:
            if item.manufacturer == "Apple":
                return item

    if not normalized:
        return None

    for item in STANDARD_MODELS:
        if any(keyword in normalized for keyword in item.keywords):
            return item
    return None


def manufacturer_for_model(model: str | None, platform: str | None = None) -> str:
    normalized = _normalize_model(model)
    platform_normalized = (platform or "").strip().lower()
    if platform_normalized in {"darwin", "macos", "mac os", "apple"} or any(term in normalized for term in ("macbook", "mac", "apple")):
        return "Apple"
    if any(term in normalized for term in ("thinkpad", "lenovo")):
        return "Lenovo"
    if any(term in normalized for term in ("dell", "precision", "optiplex", "latitude", "alienware", "xps")):
        return "Dell"
    if "surface" in normalized:
        return "Microsoft"
    match = standard_model_for(model, platform)
    return match.manufacturer if match else ""


def vendor_support_path(model: str | None = None, platform: str | None = None) -> VendorSupportPath | None:
    manufacturer = manufacturer_for_model(model, platform)
    if manufacturer in VENDOR_SUPPORT_PATHS:
        return VENDOR_SUPPORT_PATHS[manufacturer]
    if (platform or "").strip().lower().startswith("win"):
        return VENDOR_SUPPORT_PATHS["Microsoft"]
    return None


def driver_update_guidance(model: str | None = None, platform: str | None = None) -> str:
    support = vendor_support_path(model, platform)
    return support.driver_guidance if support else ""


def _normalize_model(value: str | None) -> str:
    return re.sub(r"[^a-z0-9,]+", " ", (value or "").lower()).strip()
