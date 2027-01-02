"""L33 业务验收，使用真实 HTTP 服务和同一台本机 PostgreSQL 的独立测试库。"""

import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg import sql

pytestmark = pytest.mark.skipif(
    os.getenv("MEMORY_ACCEPTANCE") != "true", reason="仅在显式配置的 Memory 本机测试库执行"
)
PREFERENCE = "user_preference"
EXCEPTION = "business_exception"
EMPLOYEE = "X-Compass-User-Id"
TENANT = "X-Compass-Tenant-Id"
SPACE = "X-Compass-Workspace-Id"


@pytest.fixture
def case():
    # 禁止把过期、撤销和权限实验指向业务库。每条用例独立生成租户、空间和用户。
    url = os.environ["MEMORY_TEST_API_URL"]
    assert re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", url)
    dsn = os.environ["MEMORY_MIGRATION_DATABASE_URL"]
    target = urlsplit(dsn)
    assert target.hostname == "127.0.0.1" and target.username == "compass_memory_migrator"
    assert re.fullmatch(r"/compass_memory_test_[a-z0-9_]+", target.path)
    headers = {key: str(uuid4()) for key in [TENANT, SPACE, EMPLOYEE]}
    headers["X-Compass-Internal-Token"] = os.environ["MEMORY_INTERNAL_TOKEN"]
    with (
        psycopg.connect(dsn, autocommit=True) as db,
        httpx.Client(base_url=url, trust_env=False, timeout=10) as client,
    ):

        def call(method, path, data=None, *, scope=None, expected=(200, 201)):
            response = client.request(
                method, "/internal/v1/memory/" + path, json=data, headers=headers | (scope or {})
            )
            assert response.status_code in expected, f"{method} /{path} → {response.status_code}"
            return response.json()

        yield call, db, headers[TENANT]


def write(kind, content, **extra):
    return {"memory_type": kind, "content": content, "source_run_id": str(uuid4()), **extra}


def select(call, **params):
    return call("GET", "items?" + urlencode(params))["items"]


def test_explicit_preference_and_evidence_are_kept_separate(case):
    call, _, _ = case
    saved = call("POST", "items", write(PREFERENCE, "记住我关注扣除退款后的净毛利口径"))
    assert (saved["operation"], saved["source_type"], saved["version"]) == ("ADD", "explicit", 1)
    assert saved["scope_level"] == "user" and saved["confidence"] == 1
    trace = write(
        "decision_trace",
        "2026-10 华东毛利下降的历史归因",
        source_type="implicit_run",
        confidence=0.92,
        evidence_snippet="2026-10 查证渠道成本上升",
        entity_tags=["region:华东", "region:华东"],
        idempotency_key=uuid4().hex,
    )
    item = call("POST", "items", trace)
    assert item["entity_tags"] == ["region:华东"]
    assert item["evidence_snippet"] == trace["evidence_snippet"]
    assert select(call, source_run_id=trace["source_run_id"])[0]["id"] == item["id"]
    preload = call("GET", "preload")
    assert [row["id"] for row in preload["user_preferences"]] == [saved["id"]]
    assert preload["active_business_context"] == []
    assert item["id"] not in str(preload)
    assert call("POST", "search", {"query": "历史归因"})["items"][0]["id"] == item["id"]


@pytest.mark.parametrize(
    ("text", "cutoff"),
    [
        ("Q4 华南仓搬迁至年底前", "2026-12-31T23:59:59Z"),
        ("本月底完成新仓交接", "2026-10-31T23:59:59Z"),
        ("Q2 期间装修", "2026-06-30T23:59:59Z"),
        ("未来 5 天切换物流", "2026-10-20T07:30:00Z"),
        ("上个月系统升级", "2026-09-30T23:59:59Z"),
    ],
)
def test_validity_uses_conversation_clock(case, text, cutoff):
    call, _, _ = case
    body = write(EXCEPTION, text, reference_time="2026-10-15T07:30:00Z")
    row = call("POST", "items", body)
    assert datetime.fromisoformat(row["valid_to"]) == datetime.fromisoformat(cutoff)
    assert datetime.fromisoformat(row["valid_from"]) < datetime.fromisoformat(cutoff)


def test_parallel_delivery_and_isolation(case):
    call, db, tenant = case
    # 三个调用同时投递同一追踪事件，验证应用级查重和数据库唯一索引的组合效果。
    payload = write(
        "decision_trace",
        "2026-10 华东渠道成本上涨带来毛利压力",
        source_type="implicit_goal",
        confidence=0.93,
        evidence_snippet="2026-10 查证渠道成本同比上涨",
        idempotency_key=uuid4().hex,
    )
    ready = Barrier(3, timeout=10)

    def deliver(_):
        ready.wait()
        return call("POST", "items", payload)

    with ThreadPoolExecutor(max_workers=3) as pool:
        deliveries = list(pool.map(deliver, range(3)))
    assert sorted(x["operation"] for x in deliveries) == ["ADD", "NOOP", "NOOP"]
    rows = db.execute(
        "SELECT id FROM memory_items WHERE tenant_id=%s AND source_run_id=%s",
        (tenant, payload["source_run_id"]),
    ).fetchall()
    assert len(rows) == 1
    original = str(rows[0][0])
    assert {reply["id"] for reply in deliveries} == {original}
    # 同一租户中伪造另一个人的键，不得读回原条目。另一个租户使用相同键不冲突。
    for key in (EMPLOYEE, SPACE):
        response = call(
            "POST",
            "items",
            payload | {"content": "2026-10 其他上下文的归因"},
            scope={key: str(uuid4())},
            expected=(200, 403, 409),
        )
        assert original not in str(response) and payload["content"] not in str(response)
    other = call("POST", "items", payload, scope={TENANT: str(uuid4())})
    assert other["operation"] == "ADD" and other["id"] != original


def test_preference_change_undo_and_explicit_reentry(case):
    call, db, _ = case
    v1 = call("POST", "items", write(PREFERENCE, "汇报先看全国大盘"))
    v2 = call("POST", "items", write(PREFERENCE, "我只管华东区，先给动作清单"))
    assert (v2["operation"], v2["version"], v2["superseded_id"]) == ("SUPERSEDE", 2, v1["id"])
    assert [x["id"] for x in call("GET", "preload")["user_preferences"]] == [v2["id"]]

    def state(item):
        return db.execute(
            "SELECT status,superseded_by::text,invalidated_at IS NOT NULL,content_hash "
            "FROM memory_items WHERE id=%s",
            (item["id"],),
        ).fetchone()

    old = state(v1)
    assert old and old[:3] == ("superseded", v2["id"], True)

    # 置信度达到抽取门槛，才能证明拦截来自来源权威保护。
    def implicit(text):
        return call(
            "POST",
            "items",
            write(
                PREFERENCE,
                text,
                source_type="implicit_run",
                confidence=0.91,
                evidence_snippet=text,
                idempotency_key=uuid4().hex,
            ),
        )

    blocked = implicit("汇报先看全国大盘")
    assert (blocked["operation"], blocked["rejected_reason"]) == ("NOOP", "authority_protected")
    assert [x["id"] for x in select(call)] == [v2["id"]]
    before = state(v2)
    undo = call("DELETE", "items/" + v2["id"] + "?undo=true")
    assert (undo["deleted_count"], undo["deleted_ids"], undo["restored_id"]) == (
        1,
        [v2["id"]],
        v1["id"],
    )
    restored, deleted = state(v1), state(v2)
    assert restored and restored[:3] == ("active", None, False)
    assert before and before[3] and deleted == ("deleted", None, True, before[3])
    assert [x["id"] for x in call("GET", "preload")["user_preferences"]] == [v1["id"]]
    blocked = implicit(v2["content"])
    assert (blocked["operation"], blocked["rejected_reason"]) == ("NOOP", "revoked_by_user")
    retry = call("POST", "items", write(PREFERENCE, v2["content"]))
    assert retry["operation"] == "SUPERSEDE" and retry["id"] != v2["id"]


def test_settings_filters_manual_correction_and_renewal(case):
    call, db, _ = case
    assert call("GET", "settings")["auto_extract_enabled"] is True
    implicit = write(
        "entity_alias",
        "大本营是指杭州总部",
        source_type="implicit_run",
        confidence=0.9,
        entity_tags=["org:总部"],
        evidence_snippet="请记住大本营就是杭州总部",
        idempotency_key=uuid4().hex,
    )
    item = call("POST", "items", implicit)
    temp = call("POST", "items", write(EXCEPTION, "物流线路临时调整", entity_tags=["ops:物流"]))
    filters = {
        "memory_type": "entity_alias",
        "source_type": "implicit_run",
        "tag": "org:总部",
        "q": "杭州",
    }
    assert [row["id"] for row in select(call, **filters)] == [item["id"]]
    for field, wrong in [
        ("memory_type", EXCEPTION),
        ("source_type", "explicit"),
        ("tag", "ops:物流"),
        ("q", "线路"),
    ]:
        assert select(call, **(filters | {field: wrong})) == []
    fixed = call("PATCH", "items/" + item["id"], {"content": "大本营是指杭州滨江总部"})
    assert fixed["source_type"] == "manual_ui" and fixed["confidence"] == 1
    assert [row["id"] for row in select(call, source_type="manual_ui")] == [fixed["id"]]
    protected = call(
        "POST", "items", implicit | {"source_run_id": str(uuid4()), "idempotency_key": uuid4().hex}
    )
    assert (
        protected["operation"] == "NOOP" and protected["rejected_reason"] == "authority_protected"
    )
    # 直接改变此案例的时间窗模拟自然到期，不改系统时间。
    db.execute(
        """UPDATE memory_items SET valid_from=now()-interval '2 days',
                  valid_to=now()-interval '1 day' WHERE id=%s""",
        (temp["id"],),
    )
    assert [row["id"] for row in select(call, status_group="expired")] == [temp["id"]]
    assert call("GET", "preload")["active_business_context"] == []
    path = "items/" + temp["id"]
    call(
        "PATCH", path, {"reactivate": True, "valid_to": "2001-01-01T00:00:00Z"}, expected=(400, 422)
    )
    expiry = datetime.now(UTC) + timedelta(days=15)
    renewed = call("PATCH", path, {"reactivate": True, "valid_to": expiry.isoformat()})
    assert renewed["status"] == "active" and renewed["superseded_id"] == temp["id"]
    assert datetime.fromisoformat(renewed["valid_to"]) == expiry
    assert [row["id"] for row in call("GET", "preload")["active_business_context"]] == [
        renewed["id"]
    ]
    assert select(call, status_group="expired") == []
    disabled = call("PUT", "settings", {"auto_extract_enabled": False})
    assert not disabled["auto_extract_enabled"] and disabled["updated_at"]
    assert call("GET", "settings")["auto_extract_enabled"] is False
    for key in (EMPLOYEE, SPACE, TENANT):
        assert call("GET", "settings", scope={key: str(uuid4())})["auto_extract_enabled"] is True


def test_transaction_boundaries_and_concurrent_versions(case):
    call, db, tenant = case
    first = call("POST", "items", write(PREFERENCE, "汇报先看全国大盘"))

    def inject(status, action):
        # 只在隔离库内针对本条记录制造第二步失败，确认第一步也随事务回滚。
        name = sql.Identifier("rollback_" + uuid4().hex)
        db.execute(
            sql.SQL(
                "ALTER TABLE memory_items ADD CONSTRAINT {} CHECK (id<>{} OR status<>{}) NOT VALID"
            ).format(name, sql.Literal(first["id"]), sql.Literal(status))
        )
        try:
            action()
        finally:
            db.execute(sql.SQL("ALTER TABLE memory_items DROP CONSTRAINT {}").format(name))

    inject(
        "superseded",
        lambda: call("POST", "items", write(PREFERENCE, "先给动作清单"), expected=(503,)),
    )
    assert [x["id"] for x in select(call)] == [first["id"]]
    second = call("POST", "items", write(PREFERENCE, "先给动作清单"))
    inject(
        "active", lambda: call("DELETE", "items/" + second["id"] + "?undo=true", expected=(503,))
    )
    assert [x["id"] for x in select(call)] == [second["id"]]
    barrier = Barrier(3)

    def change(number):
        barrier.wait()
        return call("POST", "items", write(PREFERENCE, f"每次汇报先给动作清单，格式{number}"))

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(change, range(3)))
    assert sorted(x["version"] for x in results) == [3, 4, 5]
    assert [x["version"] for x in select(call)] == [5]
    assert db.execute(
        "SELECT count(*) FROM memory_items WHERE tenant_id=%s", (tenant,)
    ).fetchone() == (5,)


def test_duplicate_retries_and_field_update(case):
    call, _, _ = case
    implicit = write(
        "decision_trace", "十月毛利下降主要来自退款增长", source_type="implicit_run", confidence=0.9
    )
    deliveries = [call("POST", "items", implicit) for _ in range(3)]
    assert [x["operation"] for x in deliveries] == ["ADD", "NOOP", "NOOP"]
    assert len({x["id"] for x in deliveries}) == 1
    body = write(PREFERENCE, "先看全国大盘")
    previous = call("POST", "items", body)
    updated = call(
        "POST", "items", write(PREFERENCE, body["content"], entity_tags=["#区域", "区域"])
    )
    assert (updated["operation"], updated["superseded_id"], updated["entity_tags"]) == (
        "UPDATE",
        previous["id"],
        ["区域"],
    )
    assert call("DELETE", "items/" + updated["id"] + "?undo=true")["restored_id"] == previous["id"]


def test_feedback_window(case):
    call, db, tenant = case
    content = "我的总部代称是总部东门"

    def incoming():
        return write(
            "entity_alias",
            content,
            source_type="implicit_run",
            confidence=0.99,
            evidence_snippet=content,
            idempotency_key=uuid4().hex,
        )

    first = call("POST", "items", incoming())
    call("DELETE", "items/" + first["id"])
    assert call("POST", "items", incoming())["rejected_reason"] == "revoked_by_user"
    # 只改变新建样本的时间，不碰主机时钟。
    result = db.execute(
        """UPDATE memory_items SET invalidated_at=now()-interval '91 days',
            valid_from=now()-interval '95 days', created_at=now()-interval '95 days'
            WHERE id=%s AND tenant_id=%s""",
        (first["id"], tenant),
    )
    assert result.rowcount == 1
    after = call("POST", "items", incoming())
    assert after["id"] != first["id"] and after["operation"] == "ADD"
    call("DELETE", "items/" + after["id"])
    manual = call("POST", "items", write("entity_alias", content, source_type="manual_ui"))
    assert manual["operation"] == "ADD"


def test_replay_and_tags(case):
    call, db, _ = case
    one = write(
        EXCEPTION,
        "Q4 华南仓搬迁至年底前",
        idempotency_key=uuid4().hex,
        reference_time="2026-10-15T07:30:00Z",
    )
    saved = call("POST", "items", one)
    replay = call("POST", "items", one)
    assert saved["id"] == replay["id"] and replay["operation"] == "NOOP"
    assert db.execute(
        "SELECT valid_to=timestamptz '2026-12-31T23:59:59Z' FROM memory_items WHERE id=%s",
        (saved["id"],),
    ).fetchone() == (True,)
    test = write(EXCEPTION, "未来 7 天停业盘点", reference_time="2026-10-15T07:30:00Z")
    assert call("POST", "items", test)["valid_to"][:19] == "2026-10-22T07:30:00"
    item = call(
        "POST",
        "items",
        write(PREFERENCE, "每次都请用中文", entity_tags=[" #月报 ", "月报", "周报"]),
    )
    assert item["entity_tags"] == ["月报", "周报"] and item["valid_to"] is None


def test_active_forget_purges_predecessors_and_denies_undo(case):
    call, _, _ = case
    first = call("POST", "items", write(PREFERENCE, "先看华北毛利"))
    second = call("POST", "items", write(PREFERENCE, "先看华东毛利"))
    result = call("DELETE", "items/" + second["id"])
    assert set(result["deleted_ids"]) == {first["id"], second["id"]}
    assert result["restored_id"] is None
    assert call("GET", "preload")["user_preferences"] == []
    for key in result["deleted_ids"]:
        call("GET", "recall/" + key, expected=(404,))
    path = "ops/receipts/" + result["receipt_code"]
    call("GET", path, expected=(403,))
    receipt = call("GET", path, scope={"X-Compass-Memory-Role": "workspace_admin"})
    assert receipt["zero_residue_verified"]


def test_audit_idempotency_and_role_separation(case):
    call, _, _ = case
    run = str(uuid4())
    event = dict(
        stage="preload",
        event_type="context_decision",
        event_key="preload",
        outcome="skipped",
        reason_code="simple_qa",
        run_id=run,
        payload_json={"tokens": 0},
    )
    role = "X-Compass-Memory-Role"
    endpoint = "ops/audit/events"
    call("POST", endpoint, {"events": [event]}, scope={role: "workspace_admin"}, expected=(403,))
    for _ in range(2):
        call("POST", endpoint, {"events": [event]}, scope={role: "agent"})
    result = call("GET", "ops/trace/runs/" + run, scope={role: "workspace_admin"})
    assert len(result["events"]) == 1
    assert result["events"][0]["reason_code"] == "simple_qa"
