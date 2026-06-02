from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class IdentityMappingError(RuntimeError):
    pass


@dataclass(frozen=True)
class IdentityMapper:
    slack_to_glean: dict[str, str]
    enable_slack_identity_lookup: bool = True

    async def resolve(self, slack_user_id: str, slack_client: Any | None = None) -> str:
        if slack_user_id in self.slack_to_glean:
            return self.slack_to_glean[slack_user_id]

        if self.enable_slack_identity_lookup and slack_client is not None:
            try:
                user_info = await slack_client.users_info(user=slack_user_id)
            except Exception as exc:
                raise IdentityMappingError(
                    "Slack user profile lookup failed. Confirm the app has users:read and users:read.email scopes."
                ) from exc
            email = _email_from_slack_user_info(user_info)
            if email and _is_internal_nvidia_email(email):
                return email.lower()

        raise IdentityMappingError(
            "Slack user is not mapped to a Glean identity. Configure SLACK_TO_GLEAN_MAP_JSON "
            "or approve Slack identity lookup scopes."
        )


def _email_from_slack_user_info(user_info: Any) -> str:
    if not hasattr(user_info, "get"):
        return ""
    user = user_info.get("user", {})
    if not isinstance(user, dict):
        return ""
    profile = user.get("profile", {})
    if not isinstance(profile, dict):
        return ""
    email = profile.get("email")
    return str(email).strip() if email else ""


def _is_internal_nvidia_email(email: str) -> bool:
    return email.lower().endswith("@nvidia.com")
