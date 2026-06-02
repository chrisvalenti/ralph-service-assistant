#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import json
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
DEFAULT_URL = "https://fleet.example.com"


def main() -> int:
    parser = argparse.ArgumentParser(description="Save FleetDM read-only API settings without printing secrets.")
    parser.add_argument("--url", default=DEFAULT_URL, help="Fleet server URL.")
    parser.add_argument("--token", help="Fleet API token. If omitted, prompts without echo.")
    parser.add_argument("--skip-check", action="store_true", help="Save settings without validating the token.")
    args = parser.parse_args()

    token = args.token or getpass.getpass("Paste Fleet API token (hidden): ")
    if not token.strip():
        raise SystemExit("Fleet API token is required.")

    if not args.skip_check:
        _validate_token(args.url, token)

    env = _read_env()
    env["ENABLE_FLEETDM_RETRIEVAL"] = "true"
    env["FLEETDM_BASE_URL"] = args.url.rstrip("/")
    env["FLEETDM_API_TOKEN"] = token.strip()
    env.setdefault("FLEETDM_TIMEOUT_SECONDS", "8")
    _write_env(env)

    print(f"Saved FleetDM settings to {ENV_FILE}")
    print("Token was not printed. Restart Ralph to use FleetDM retrieval.")
    return 0


def _validate_token(url: str, token: str) -> None:
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/fleet/me",
        headers={"Authorization": f"Bearer {token.strip()}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Fleet API token validation failed with HTTP {exc.code}.") from None
    except urllib.error.URLError as exc:
        raise SystemExit(f"Fleet API validation could not reach the server: {exc.reason}") from None
    if not isinstance(data, dict):
        raise SystemExit("Fleet API validation returned an unexpected response.")


def _read_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _write_env(values: dict[str, str]) -> None:
    ordered = list(values)
    for key in ("ENABLE_FLEETDM_RETRIEVAL", "FLEETDM_BASE_URL", "FLEETDM_API_TOKEN", "FLEETDM_TIMEOUT_SECONDS"):
        if key not in ordered:
            ordered.append(key)
    ENV_FILE.write_text("\n".join(f"{key}={values.get(key, '')}" for key in ordered) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
