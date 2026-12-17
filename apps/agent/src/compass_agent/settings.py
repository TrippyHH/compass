from functools import lru_cache
from uuid import UUID

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    database_url: str = "postgresql+psycopg://compass:compass_local_only@127.0.0.1:55432/compass"
    compass_routing_jev_provider_id: UUID | None = None
    compass_routing_flash_provider_id: UUID | None = None
    compass_routing_pro_provider_id: UUID | None = None
    compass_routing_mode: str = "jev_with_flash"
    compass_model_max_concurrency: int = Field(default=8, ge=1, le=64)
    compass_model_max_inflight: int = Field(default=32, ge=1, le=256)
    compass_demo_enabled: bool = False
    compass_agent_service_token: str = ""
    compass_model_encryption_key: str = ""
    compass_model_allowed_origins: str = "https://api.deepseek.com"

    @model_validator(mode="after")
    def execution_limits(self):
        if self.compass_model_max_inflight < self.compass_model_max_concurrency:
            raise ValueError("inflight limit must cover execution capacity")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
