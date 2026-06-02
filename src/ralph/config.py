from __future__ import annotations

import json
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    bot_display_name: str = "Ralph"

    slack_bot_token: str = ""
    slack_signing_secret: str = ""
    slack_app_token: str = ""
    allowed_slack_channels: str = ""

    glean_base_url: str = ""
    glean_api_token: str = ""
    glean_search_path: str = "/api/v1/search"
    glean_result_limit: int = 6

    enable_cli_retrieval: bool = True
    cli_retrieval_sources: str = "glean,sharepoint,confluence,rovo"
    cli_retrieval_result_limit: int = 3
    cli_retrieval_timeout_seconds: float = 6.0
    cli_retrieval_allowed_identities: str = ""

    enable_fleetdm_retrieval: bool = False
    fleetdm_base_url: str = ""
    fleetdm_api_token: str = ""
    fleetdm_timeout_seconds: float = 8.0

    slack_to_glean_map_json: str = Field(default="{}", validation_alias="SLACK_TO_GLEAN_MAP_JSON")
    enable_slack_identity_lookup: bool = True

    internal_llm_gateway_url: str = ""
    internal_llm_api_token: str = ""
    internal_llm_timeout_seconds: float = 12.0
    enable_extractive_answer_fallback: bool = True
    answer_context_source_limit: int = 3
    answer_context_snippet_max_chars: int = 650
    answer_context_total_chars: int = 1600

    conversation_context_enabled: bool = True
    conversation_context_ttl_seconds: int = 1800
    conversation_context_max_messages: int = 6
    learning_signals_enabled: bool = True
    learning_signals_max: int = 1000

    block_on_input_secrets: bool = True
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def allowed_channel_set(self) -> set[str]:
        return {item.strip() for item in self.allowed_slack_channels.split(",") if item.strip()}

    @property
    def slack_to_glean_map(self) -> dict[str, str]:
        if not self.slack_to_glean_map_json.strip():
            return {}
        try:
            parsed = json.loads(self.slack_to_glean_map_json)
        except json.JSONDecodeError:
            return {}
        return {str(key): str(value) for key, value in parsed.items()}

    @property
    def llm_configured(self) -> bool:
        return bool(self.internal_llm_gateway_url and self.internal_llm_api_token)

    @property
    def glean_configured(self) -> bool:
        return bool(self.glean_base_url and self.glean_api_token)

    @property
    def cli_retrieval_configured(self) -> bool:
        return self.enable_cli_retrieval and bool(self.cli_retrieval_sources.strip()) and bool(self.cli_retrieval_allowed_identities.strip())

    @property
    def fleetdm_configured(self) -> bool:
        return self.enable_fleetdm_retrieval and bool(self.fleetdm_base_url and self.fleetdm_api_token)


@lru_cache
def get_settings() -> Settings:
    return Settings()
