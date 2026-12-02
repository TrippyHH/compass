"""Observation configuration with explicit validation and safe defaults.

Only server-side settings feed this module: browsers cannot choose the exporter,
credentials, environment or sampling decision. Values that would silently point the
exporter at the wrong place fail startup when observation is explicitly enabled;
a missing backend degrades to an unconfigured NoOp instead of breaking the model
path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

type Environment = Literal["local", "test", "staging", "production", "showcase"]

ENVIRONMENTS: frozenset[str] = frozenset({"local", "test", "staging", "production", "showcase"})
LOCAL_HTTP_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "langfuse-web"})
SERVICE_NAME = "compass-agent"
SERVICE_NAMESPACE = "compass"
SERVICE_VERSION = "0.1.0"
TRACES_PATH = "/api/public/otel/v1/traces"


class ObservabilityConfigError(ValueError):
    """Raised when an explicitly enabled observation configuration cannot be used."""


@dataclass(frozen=True, slots=True)
class ObservabilityConfig:
    enabled: bool = False
    sample_ratio: float = 1.0
    environment: Environment = "local"
    capture_content: bool = False
    base_url: str = ""
    endpoint: str = ""
    public_key: str = ""
    secret_key: str = ""
    instance_id: str = field(default_factory=lambda: str(uuid4()))
    service_name: str = SERVICE_NAME
    service_namespace: str = SERVICE_NAMESPACE
    service_version: str = SERVICE_VERSION

    @property
    def configured(self) -> bool:
        return bool(self.endpoint and self.public_key and self.secret_key)

    @property
    def recording(self) -> bool:
        """Whether spans are actually recorded and exported."""

        return self.enabled and self.configured

    @property
    def mode(self) -> Literal["disabled", "unconfigured", "metadata", "content"]:
        if not self.enabled:
            return "disabled"
        if not self.configured:
            return "unconfigured"
        return "content" if self.capture_content else "metadata"


def traces_endpoint(base_url: str) -> str:
    """Validate a fixed deployment URL and return its full Trace endpoint.

    User name, password, query and fragment are rejected because they would carry
    secrets or turn the exporter into an arbitrary request target. Plain HTTP is
    limited to loopback and the Compose service name; remote backends must use HTTPS.
    """

    value = base_url.strip()
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"}:
        raise ObservabilityConfigError("Langfuse base URL must use http or https")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ObservabilityConfigError("Langfuse base URL must not carry credentials or query")
    if parts.path not in {"", "/"}:
        raise ObservabilityConfigError("Langfuse base URL must be an origin")
    host = (parts.hostname or "").lower()
    if not host:
        raise ObservabilityConfigError("Langfuse base URL needs a host")
    if parts.scheme == "http" and host not in LOCAL_HTTP_HOSTS:
        raise ObservabilityConfigError("Plain HTTP is limited to local Langfuse hosts")
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}{TRACES_PATH}"


def load_config(
    *,
    enabled: bool,
    sample_ratio: float,
    environment: str,
    base_url: str,
    public_key: str,
    secret_key: str,
    capture_content: bool | None,
    instance_id: str,
) -> ObservabilityConfig:
    if environment not in ENVIRONMENTS:
        if enabled:
            raise ObservabilityConfigError("unknown observation environment")
        environment = "local"
    if enabled:
        ratio = float(sample_ratio)
        if not 0.0 <= ratio <= 1.0:
            raise ObservabilityConfigError("sample ratio must be within 0 and 1")
    else:
        ratio = 1.0
    endpoint = ""
    if enabled and base_url.strip():
        endpoint = traces_endpoint(base_url)
    effective_capture = environment == "local" if capture_content is None else bool(capture_content)
    return ObservabilityConfig(
        enabled=bool(enabled),
        sample_ratio=ratio,
        environment=environment,  # type: ignore[arg-type]
        capture_content=effective_capture,
        base_url=base_url.strip() if endpoint else "",
        endpoint=endpoint,
        public_key=public_key.strip(),
        secret_key=secret_key.strip(),
        instance_id=instance_id.strip() or str(uuid4()),
    )
