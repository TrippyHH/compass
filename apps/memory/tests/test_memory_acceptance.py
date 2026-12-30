"""L32 记忆业务验收。仅在显式开启的本机专库运行，通过真实 HTTP 边界核对。"""

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import psycopg
import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("MEMORY_ACCEPTANCE") != "true", reason="需要本机独立 Memory 测试库与运行服务"
)
PREFIX = "/internal/v1/memory"
TOKEN = "X-Compass-Internal-Token"
TENANT = "X-Compass-Tenant-Id"
WORKSPACE = "X-Compass-Workspace-Id"
USER = "X-Compass-User-Id"
PREFERENCE = "user_preference"
EXCEPTION = "business_exception"


def nonce():
    return str(uuid4())


def ids(items):
    return {item["id"] for item in items}


@dataclass
class Api:
    client: httpx.Client
    headers: dict[str, str]
    db: psycopg.Connection
    fixture: psycopg.Connection

    def call(self, method, path, body=None, code=(200,), headers=None):
        reply = self.client.request(
            method,
            PREFIX + path,
            headers=headers if headers is not None else self.headers,
            json=body,
        )
        assert reply.status_code in code, f"{method} {path} 收到 {reply.status_code}"
        for marker in ("Traceback", "postgresql://", self.headers[TOKEN]):
            assert marker not in reply.text, "服务响应含不应返回的信息"
        return reply.json()

    def save(self, kind, text, **fields):
        item = self.call(
            "POST",
            "/items",
            {"memory_type": kind, "content": text, **fields},
            (200, 201),
        )
        assert item["status"] == "active"
        assert item["content"] == text
        assert item["memory_type"] == kind
        assert item["scope_level"] == fields.get("scope_level", "user")
        assert item["id"]
        return item

    def search(self, query, headers=None, **fields):
        return self.call("POST", "/search", {"query": query, **fields}, headers=headers)["items"]

    def preload(self, headers=None):
        return self.call("GET", "/preload", headers=headers)

    def forget(self, item, headers=None, code=(200,)):
        return self.call("DELETE", "/items/" + item["id"], headers=headers, code=code)


@pytest.fixture
def api():
    # 拒绝对共享环境写入，客户端和 SQL 连接必须能看见同一条随机样本。
    url = os.environ["MEMORY_TEST_API_URL"]
    assert re.fullmatch("http://127[.]0[.]0[.]1:[0-9]+", url)
    dsn = os.environ["MEMORY_DATABASE_URL"]
    target = urlsplit(dsn)
    assert target.hostname == "127.0.0.1"
    assert re.fullmatch("/compass_memory_test_[a-z0-9_]+", target.path)
    headers = {TENANT: nonce(), WORKSPACE: nonce(), USER: nonce()}
    headers[TOKEN] = os.environ["MEMORY_INTERNAL_TOKEN"]
    migration = os.environ["MEMORY_MIGRATION_DATABASE_URL"]
    owner = urlsplit(migration)
    assert (owner.hostname, owner.port, owner.path) == (target.hostname, target.port, target.path)
    assert owner.username == "compass_memory_migrator"
    with (
        psycopg.connect(migration, autocommit=True) as fixture,
        httpx.Client(base_url=url, trust_env=False, timeout=8) as client,
        psycopg.connect(dsn, autocommit=True) as db,
    ):
        assert client.get("/readyz").json()["stage"] == "foundation"
        pair = db.execute("select current_database(), current_user").fetchone()
        assert pair == (target.path[1:], "compass_memory_runtime")
        yield Api(client, headers, db, fixture)


def test_authentication_precedes_business_validation(api):
    # 认证和作用域检查覆盖四个接口，不能依赖客户端主动补齐。
    body = {"memory_type": PREFERENCE, "content": "仅用于本次隔离验收"}
    for method, path, data in (
        ("GET", "/preload", None),
        ("POST", "/search", {"query": "隔离"}),
        ("POST", "/items", body),
        ("DELETE", "/items/" + nonce(), None),
    ):
        for missing in (TOKEN, TENANT, WORKSPACE, USER):
            incomplete = api.headers.copy()
            del incomplete[missing]
            expected = 401 if missing == TOKEN else 403
            api.call(method, path, data, (expected,), incomplete)
        api.call(method, path, data, (401,), api.headers | {TOKEN: nonce()})
    assert api.search("隔离") == []
    api.call("POST", "/items", body | {"tenant_id": nonce()}, (400, 422))


def test_tenant_workspace_user_and_shared_scope(api):
    private = api.save(PREFERENCE, "华东区个人偏好先给动作清单")
    shared = api.save(EXCEPTION, "华东区共享仓库暂时关闭", scope_level="workspace")
    assert ids(api.search("华东区")) == {private["id"], shared["id"]}
    for key in (TENANT, WORKSPACE, USER):
        outsider = api.headers | {key: nonce()}
        # 同工作区的另一位用户可以读共享条目，跨租户或工作区两类都看不到。
        expected = {shared["id"]} if key == USER else set()
        assert ids(api.search("华东区", outsider)) == expected
        preload = api.preload(outsider)
        assert preload["user_preferences"] == []
        assert ids(preload["active_business_context"]) == expected
        api.forget(private, outsider, code=(404,))
        api.forget(shared, outsider, code=(404,))
    assert ids(api.search("华东区")) == {private["id"], shared["id"]}
    api.forget(private)
    api.forget(private, code=(404,))
    assert ids(api.search("华东区")) == {shared["id"]}
    assert api.preload()["user_preferences"] == []
    row = api.db.execute(
        "select status from public.memory_items where id=%s", (private["id"],)
    ).fetchone()
    assert row == ("deleted",)
    api.forget(shared)
    assert api.search("华东区") == []


def test_allowed_types_and_validation(api):
    for kind, tier in (
        ("user_preference", "long_term"),
        ("decision_trace", "long_term"),
        ("analytical_heuristic", "long_term"),
        ("entity_alias", "long_term"),
        ("business_exception", "mid_term"),
        ("action_tracking", "mid_term"),
    ):
        item = api.save(kind, "经营分析验收样本 " + kind)
        assert item["memory_tier"] == tier
        if tier == "mid_term":
            assert item["valid_to"]
    api.save(PREFERENCE, "测" * 500)
    for override in (
        {"memory_type": "unsupported"},
        {"content": " "},
        {"content": ""},
        {"content": "测" * 501},
        {"scope_level": "tenant"},
        {"valid_days": -1},
        {"valid_days": 3651},
        {"entity_tags": [str(i) for i in range(9)]},
    ):
        body = {"memory_type": PREFERENCE, "content": "非法记忆样本"} | override
        api.call("POST", "/items", body, (400, 422))
    for override in ({"query": " "}, {"query": ""}, {"limit": 0}, {"limit": 11}):
        api.call("POST", "/search", {"query": "记忆"} | override, (400, 422))
    count = api.db.execute(
        "SELECT count(*) FROM public.memory_items WHERE tenant_id=%s", (api.headers[TENANT],)
    ).fetchone()
    assert count == (7,)


def test_preload_sections_and_expiration(api):
    preferences = [api.save(PREFERENCE, f"偏好样本 {i}") for i in range(10)]
    exceptions = [api.save(EXCEPTION, f"事件样本 {i}") for i in range(10)]
    api.save("entity_alias", "只供检索的别名")
    preload = api.preload()
    assert ids(preload["user_preferences"]) == ids(preferences[-8:])
    assert ids(preload["active_business_context"]) == ids(exceptions[-8:])
    # 直接改变本例的测试状态，分别验证两个时间边界与非 active 枚举值。
    past, future, expired = exceptions[-3:]
    api.fixture.execute(
        """
        UPDATE public.memory_items
        SET valid_from=now()-interval '2 days', valid_to=now()-interval '1 day'
        WHERE id=%s
        """,
        (past["id"],),
    )
    api.fixture.execute(
        "UPDATE public.memory_items SET valid_from=now()+interval '1 day' WHERE id=%s",
        (future["id"],),
    )
    api.fixture.execute(
        "UPDATE public.memory_items SET status='expired' WHERE id=%s", (expired["id"],)
    )
    remaining = ids(exceptions[:-3])
    assert ids(api.preload()["active_business_context"]) == remaining
    assert ids(api.search("事件样本", limit=10)) == remaining
    for item in (past, future, expired):
        api.forget(item, code=(404,))


def test_default_ttl_and_ranked_search(api):
    default = api.save(EXCEPTION, "Q4 华南仓搬迁")
    custom = api.save("action_tracking", "春节前复盘履约", valid_days=21)
    for item, days in ((default, 60), (custom, 21)):
        span = datetime.fromisoformat(item["valid_to"]) - datetime.fromisoformat(item["valid_from"])
        assert abs(span - timedelta(days=days)) < timedelta(seconds=1)
    preference = api.save(
        PREFERENCE,
        "记住我关注扣除退款后的净毛利口径",
        entity_tags=["华东核算"],
        source_run_id=nonce(),
    )
    assert preference["valid_to"] is None
    # 放入多个更新的干扰项。只断言有命中不足以证明真实检索有效。
    for i in range(6):
        api.save("decision_trace", f"西南市场渠道变化背景 {i}")
    for query in ("扣除退款后的净毛利", "核查 净毛利", "华东核算"):
        assert ids(api.search(query, limit=1)) == {preference["id"]}, query
    api.forget(default)
    assert default["id"] not in ids(api.search("华南仓搬迁", limit=10))
    assert ids(api.preload()["user_preferences"]) == {preference["id"]}
