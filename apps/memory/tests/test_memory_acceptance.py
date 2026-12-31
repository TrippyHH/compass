"""L32 已有契约回归与 L33 个人作用域验收。仅在显式开启的本机专库运行，通过真实 HTTP 边界核对。"""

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
    # 认证和作用域检查覆盖全部接口，不能依赖客户端主动补齐。
    body = {"memory_type": PREFERENCE, "content": "仅用于本次隔离验收"}
    for method, path, data in (
        ("GET", "/preload", None),
        ("POST", "/search", {"query": "隔离"}),
        ("POST", "/items", body),
        ("GET", "/items", None),
        ("PATCH", "/items/" + nonce(), {"content": "改写测试"}),
        ("DELETE", "/items/" + nonce(), None),
        ("GET", "/settings", None),
        ("PUT", "/settings", {"auto_extract_enabled": False}),
    ):
        for missing in (TOKEN, TENANT, WORKSPACE, USER):
            incomplete = api.headers.copy()
            del incomplete[missing]
            expected = 401 if missing == TOKEN else 403
            api.call(method, path, data, (expected,), incomplete)
        api.call(method, path, data, (401,), api.headers | {TOKEN: nonce()})
    assert api.search("隔离") == []
    api.call("POST", "/items", body | {"tenant_id": nonce()}, (400, 422))


def test_tenant_workspace_user_and_legacy_scope(api):
    private = api.save(PREFERENCE, "华东区个人偏好先给动作清单")
    api.call(
        "POST",
        "/items",
        {"memory_type": EXCEPTION, "content": "华东区共享仓库暂时关闭", "scope_level": "workspace"},
        (422,),
    )
    # 仅用迁移角色模拟 L32 存量的共享行。L33 个人接口不可将旧共享数据当成本人的记录。
    shared = api.fixture.execute(
        """
        INSERT INTO public.memory_items
            (tenant_id,workspace_id,user_id,scope_level,memory_tier,memory_type,content,valid_to,content_hash)
        VALUES (%s,%s,%s,'workspace','mid_term','business_exception',%s,
                now()+interval '1 day',repeat('a',32))
        RETURNING id
        """,
        (api.headers[TENANT], api.headers[WORKSPACE], api.headers[USER], "华东区旧共享仓库"),
    ).fetchone()
    assert shared
    assert ids(api.search("华东区")) == {private["id"]}
    assert api.preload()["active_business_context"] == []
    assert ids(api.call("GET", "/items")["items"]) == {private["id"]}
    for key in (TENANT, WORKSPACE, USER):
        outsider = api.headers | {key: nonce()}
        assert api.search("华东区", outsider) == []
        assert api.call("GET", "/items", headers=outsider)["items"] == []
        preload = api.preload(outsider)
        assert preload["user_preferences"] == preload["active_business_context"] == []
        api.call("PATCH", "/items/" + private["id"], {"content": "不应保存"}, (403,), outsider)
        api.forget(private, outsider, code=(403,))
    assert api.search("华东区")[0]["content"] == private["content"]
    api.call("DELETE", "/items/" + str(shared[0]), code=(403, 404))
    api.forget(private)
    api.forget(private, code=(404,))
    assert api.search("华东区") == []
    assert api.preload()["user_preferences"] == []
    rows = api.db.execute(
        "SELECT scope_level, status FROM memory_items WHERE tenant_id=%s ORDER BY scope_level",
        (api.headers[TENANT],),
    ).fetchall()
    assert rows == [("user", "deleted"), ("workspace", "active")]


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
    preferences = [api.save(PREFERENCE, nonce(), entity_tags=[nonce()]) for _ in range(10)]
    exceptions = [api.save(EXCEPTION, nonce(), entity_tags=[nonce()]) for _ in range(10)]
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
    assert ids(api.search("事件样本", memory_type=EXCEPTION, limit=10)) == remaining
    # L33 用户可清理已过期记忆，列表既覆盖时间自然到期，也覆盖显式 expired。
    assert ids(api.call("GET", "/items?status_group=expired")["items"]) == ids([past, expired])
    for item in (past, expired):
        assert api.forget(item)["deleted_count"] == 1


def test_default_ttl_and_ranked_search(api):
    default = api.save(EXCEPTION, "华南仓搬迁")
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
        api.save("decision_trace", nonce(), entity_tags=[f"channel:{i}"])
    for query in ("扣除退款后的净毛利", "核查 净毛利", "华东核算"):
        assert ids(api.search(query, limit=1)) == {preference["id"]}, query
    api.forget(default)
    assert default["id"] not in ids(api.search("华南仓搬迁", limit=10))
    assert ids(api.preload()["user_preferences"]) == {preference["id"]}
