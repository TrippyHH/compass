"""本地契约用例。跨租户持久化与恢复另走隔离库集成测试。"""

import pytest
from compass_memory.main import PREFIX, app
from fastapi.testclient import TestClient


def test_database_is_required_for_readiness(monkeypatch):
    monkeypatch.delenv("MEMORY_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "invalid://not-used-by-memory")
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {
            "status": "ok",
            "service": "compass-memory",
            "stage": "foundation",
        }
        result = client.get("/readyz")
        assert result.status_code == 503
        assert result.json() == {"detail": "memory_unavailable"}


def test_authentication_precedes_body_and_scope(monkeypatch):
    monkeypatch.delenv("MEMORY_INTERNAL_TOKEN", raising=False)
    with TestClient(app) as client:
        path = PREFIX + "/items"
        headers = {"X-Compass-Internal-Token": "local-test"}
        assert client.post(path, headers=headers, content="{").status_code == 401
        monkeypatch.setenv("MEMORY_INTERNAL_TOKEN", "local-test")
        assert client.post(path, headers=headers, content="{").status_code == 403
        for key in ("User", "Workspace", "Tenant"):
            headers["X-Compass-" + key + "-Id"] = "synthetic"
        duplicated = [*headers.items(), ("X-Compass-User-Id", "other")]
        assert client.post(path, headers=duplicated, json={}).status_code == 403


@pytest.mark.parametrize(
    "invalid",
    [
        {"content": "  "},
        {"content": "净" * 501},
        {"memory_type": "unknown"},
        {"scope_level": "workspace"},
        {"user_id": "other"},
        {"entity_tags": ["\x00"]},
        {"valid_days": -1},
        {"valid_days": False},
    ],
)
def test_invalid_write_has_no_echo_or_database_access(monkeypatch, invalid):
    monkeypatch.setenv("MEMORY_INTERNAL_TOKEN", "local-test")
    headers = {"X-Compass-Internal-Token": "local-test"}
    for key in ("User", "Workspace", "Tenant"):
        headers["X-Compass-" + key + "-Id"] = "synthetic"
    with TestClient(app) as client:
        data = {"memory_type": "user_preference", "content": "敏感正文", **invalid}
        result = client.post(PREFIX + "/items", headers=headers, json=data)
        assert result.status_code == 422
        assert result.json() == {"detail": "invalid_memory_request"}
