from functools import lru_cache
from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    database_url: str = "postgresql+psycopg://compass:compass_local_only@127.0.0.1:55432/compass"
    compass_routing_jev_provider_id: UUID | None = None
    compass_routing_flash_provider_id: UUID | None = None
    compass_routing_pro_provider_id: UUID | None = None
    compass_routing_mode: str = "jev_with_flash"
    compass_demo_enabled: bool = False
    compass_agent_service_token: str = ""
    compass_model_encryption_key: str = ""
    compass_model_allowed_origins: str = "https://api.deepseek.com"


@lru_cache
def get_settings() -> Settings:
    return Settings()
