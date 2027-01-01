"""隔离 HTTP 服务与 PostgreSQL 下的召回验收，向量轴只用于验证算法边界。"""

from uuid import uuid4

from apps.memory.tests.test_memory_evolution import EMPLOYEE, SPACE, TENANT, write
from apps.memory.tests.test_memory_evolution import case as case

X = [1.0] + [0.0] * 1023
Y = [0.0, 1.0] + [0.0] * 1022
KIND = "analytical_heuristic"


def test_lanes_history_and_isolation(case):
    call, db, _ = case
    a = call("POST", "items", write(KIND, "动销变慢先分解上架和周转", embedding=X))
    b = call("POST", "items", write(KIND, "复核销售", embedding=Y, entity_tags=["滞销"]))
    c = call("POST", "items", write("decision_trace", "库存积压影响周转"))
    payload = dict(query="库存积压 滞销", mode="hybrid", include_trace=True)
    plain = call("POST", "search", payload)
    assert plain["degraded_reason"] == "embedding_unavailable"
    assert {x["id"] for x in plain["items"]} == {b["id"], c["id"]}
    result = call("POST", "search", dict(payload, embedding=X))
    paths = {r["id"]: r["ranks"] for r in result["trace"]["candidates"]}
    assert paths == {a["id"]: {"vector": 1}, b["id"]: {"tag": 1}, c["id"]: {"lexical": 1}}
    assert all("embedding" not in x for x in result["items"])
    for header in (EMPLOYEE, SPACE, TENANT):
        outsider = {header: str(uuid4())}
        denied = call("POST", "search", dict(payload, embedding=X), scope=outsider)
        assert not denied["items"] and a["id"] not in str(denied)
        call("GET", "recall/" + a["id"], scope=outsider, expected=(404,))
    # 创建于历史时点之后的修订，即便继承过去的业务窗也不应穿越。
    db.execute(
        """UPDATE memory_items SET valid_from='2025-09-01',created_at='2025-09-01',
            valid_to='2025-10-01',status='expired' WHERE id=%s""",
        (a["id"],),
    )
    assert not call(
        "POST", "search", dict(payload, embedding=X, memory_types=[KIND], query="动销")
    )["items"]
    past = dict(payload, as_of="2025-09-15T00:00:00Z", embedding=X)
    assert [x["id"] for x in call("POST", "search", past)["items"]] == [a["id"]]
    for when in ["2025-08-31", "2025-10-01"]:
        assert not call("POST", "search", dict(past, as_of=when + "T00:00:00Z"))["items"]
    call("GET", "recall/" + a["id"], expected=(404,))
    endpoint = "recall/" + a["id"] + "?as_of=" + past["as_of"]
    assert call("GET", endpoint)["item"]["id"] == a["id"]
    call("DELETE", "items/" + a["id"])
    call("GET", endpoint, expected=(404,))
    assert not call("POST", "search", past)["items"]


def test_detail_version_security(case):
    call, db, _ = case
    a = call(
        "POST",
        "items",
        write("decision_trace", "满 99 减 20", embedding=X, evidence_snippet="门槛调整"),
    )
    db.execute(
        """UPDATE memory_items SET valid_from='2025-09-01',created_at='2025-09-01'
              WHERE id=%s""",
        (a["id"],),
    )
    b = call("PATCH", "items/" + a["id"], {"content": "满 129 减 20"})
    detail = call("GET", "recall/" + b["id"])
    assert (
        detail["previous"]["id"] == a["id"] and detail["previous"]["evidence_snippet"] == "门槛调整"
    )
    assert db.execute(
        "SELECT embedding IS NULL FROM memory_items WHERE id=%s", (b["id"],)
    ).fetchone() == (True,)
    old = call("GET", "recall/" + a["id"] + "?as_of=2025-09-15T00:00:00Z")
    assert b["id"] not in str(old)
    call("GET", "recall/" + b["id"] + "?as_of=2025-09-15T00:00:00Z", expected=(404,))
    # 人工构造越界链，不能沿指针读到其他用户。
    db.execute("UPDATE memory_items SET user_id=%s WHERE id=%s", (str(uuid4()), a["id"]))
    assert a["id"] not in str(call("GET", "recall/" + b["id"]))


def test_bad_arguments_and_workspace(case):
    call, db, _ = case
    payload = dict(mode="hybrid", query="门店")
    for bad in [
        dict(embedding=[1]),
        dict(embedding=[0] * 1024),
        dict(limit=11),
        dict(as_of="2099-01-01T00:00:00Z"),
        dict(as_of="2025-09-15T01:00:00Z"),
        dict(memory_type=KIND, memory_types=["business_exception"]),
        dict(user_id="fake"),
    ]:
        call("POST", "search", payload | bad, expected=(422,))
    call("GET", f"recall/{uuid4()}?as_of=2099-01-01T00:00:00Z", expected=(422,))
    entry = call("POST", "items", write(KIND, "门店营业", embedding=X))
    updated = call("PATCH", "items/" + entry["id"], {"entity_tags": ["零售"]})
    assert db.execute(
        "SELECT embedding IS NOT NULL FROM memory_items WHERE id=%s", (updated["id"],)
    ).fetchone() == (True,)
    db.execute("UPDATE memory_items SET scope_level='workspace' WHERE id=%s", (updated["id"],))
    for header in (EMPLOYEE, SPACE, TENANT):
        other = {header: str(uuid4())}
        assert bool(call("POST", "search", payload, scope=other)["items"]) == (header == EMPLOYEE)
        call(
            "GET",
            "recall/" + updated["id"],
            scope=other,
            expected=(200,) if header == EMPLOYEE else (404,),
        )
        assert not call("GET", "items", scope=other)["items"]
    assert not call("POST", "search", dict(query="门店", for_forget=True))["items"]
