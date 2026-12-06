from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    database_url: str = "postgresql+psycopg://compass:compass_local_only@127.0.0.1:55432/compass"
    compass_demo_enabled: bool = False
    # Trusted BFF service identity; model routes are unavailable when unset.
    compass_agent_service_token: str = ""
    # Protects provider credentials and tool-continuation payloads (Fernet envelope).
    compass_model_encryption_key: str = ""
    # Exact HTTPS origins allowed for provider endpoints; comma separated.
    compass_model_allowed_origins: str = "https://api.deepseek.com,https://api.typesafe.ai"
    compass_model_allow_local_http: bool = True
    # Lesson 12 routing: classification mode and the Provider bound to each role.
    compass_routing_mode: Literal["jev_with_flash", "flash_only"] = "jev_with_flash"
    compass_routing_jev_provider_id: str = ""
    compass_routing_flash_provider_id: str = ""
    compass_routing_pro_provider_id: str = ""
    # Lesson 13 process-shared execution capacity: K provider slots, N logical calls.
    compass_execution_capacity: int = 8
    compass_execution_inflight: int = 32
    # Lesson 14 observation: disabled by default; enabled without a backend degrades to
    # an unconfigured NoOp instead of blocking startup. Invalid values fail startup only
    # when observation is explicitly enabled.
    compass_observability_enabled: bool = False
    compass_observability_sample_ratio: float = 1.0
    compass_langfuse_base_url: str = ""
    compass_langfuse_public_key: str = ""
    compass_langfuse_secret_key: str = ""
    compass_observability_environment: str = "local"
    # Unset keeps the environment default: content capture on for local, off elsewhere.
    compass_observability_capture_content: bool | None = None
    # Empty generates a random instance id once per process start.
    compass_observability_instance_id: str = ""
    # Lesson 15 Retail Run binding: one exact Web tenant/workspace pair, one
    # published release and its restricted read-only role. Empty disables tools.
    compass_retail_run_scope: str = ""
    compass_retail_run_readonly_dsn: SecretStr = SecretStr("")
    # 第 16 课受控自主执行：Run 级硬上限与单次执行超时。
    compass_autonomy_max_tool_calls: int = 40
    compass_autonomy_token_budget: int = 160_000
    compass_autonomy_cost_budget_micros: int = 500_000
    compass_autonomy_micros_per_1k_tokens: int = 0
    compass_autonomy_execution_timeout_s: float = 45.0
    compass_autonomy_handoff_on: str = "evidence_conflict"
    compass_adhoc_max_rows: int = 50
    compass_adhoc_max_bytes: int = 4096
    # 第 18 课：Python 分析优先走 OpenSandbox；默认关闭以保持无 Docker 的单元测试可运行。
    compass_sandbox_enabled: bool = False
    compass_sandbox_domain: str = "localhost:8080"
    compass_sandbox_image: str = "python:3.12"
    compass_sandbox_timeout_s: int = 30
    compass_sandbox_ready_timeout_s: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
