from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    log_level: str = "INFO"

    database_url: str
    storage_dir: str = "output"
    scheduler_enabled: bool = True
    crawl_enabled: bool = True
    api_cors_origins: str = ""
    crawl_browser_channel: str = ""
    crawl_browser_cdp_url: str = ""

    telegram_bot_token: SecretStr
    model_name: str
    model_api_key: SecretStr
    search_api_key: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
