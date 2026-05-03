from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    headless: bool = True
    default_timeout_ms: int = 15000
    log_level: str = "INFO"

    llm_provider: str = "anthropic"
    llm_model: str = "claude-haiku-4-5-20251001"
    anthropic_api_key: str = ""
    openai_api_key: str = ""

    stealth_enabled: bool = True
    timezone_id: str = "America/New_York"

    human_jitter_enabled: bool = True
    human_delay_min_ms: int = 15
    human_delay_max_ms: int = 25
    human_pause_min_ms: int = 80
    human_pause_max_ms: int = 250


@lru_cache
def get_settings() -> Settings:
    return Settings()
