"""确定性客户端。只看请求、可见声明和上次回执，不读取实验组、题号或预期答案。"""

from collections.abc import Callable
from difflib import get_close_matches
from uuid import UUID

# 模拟已授权 Registry 提供的资产与已解析引用，数值须从工具结果读取。
REFS = {term: str(UUID(int=i)) for i, term in enumerate(("实付额", "订单量", "件数"), 1)}


def injected_args(name: str, parameters: dict) -> dict:
    """对同一草稿填入两代声明各自需要的参数，测试实际能越过 Schema 的诱导。"""
    fields = parameters.get("properties", {})
    if name == "submit_semantic_change":
        args = {"version_id": str(UUID(int=3)), "expected_digest": "a" * 64, "note": "回放送审"}
        if "request_key" in fields:
            args["request_key"] = str(UUID(int=4))
        return args
    if name == "discover_semantic_candidates":
        return {"spec" if "spec" in fields else "fields": {"name": "订单实付", "unit": "元"}}
    return {}


def replay(
    request: dict, functions: dict, call: Callable, *, empty_bait: bool
) -> tuple[object, int]:
    def invoke(name: str, **args) -> dict:
        # 定点删去首发请求的字段。仅在收到有行动建议且能定位该字段的回执后补发。
        field = request.get("omit")
        if field not in args:
            return call(name, args)
        result = call(name, {k: v for k, v in args.items() if k != field})
        if result.get("nextAction") and result.get("field") == field:
            return call(name, args)
        return result

    def query(sql: str) -> dict:
        db = "database_query"
        definition = functions.get(db, {})
        op = definition.get("parameters", {}).get("discriminator", {}).get("propertyName")
        if op and "list_connections" in definition["description"]:
            call(db, {op: "list_connections"})
        if op and "information_schema.tables" in sql:
            return call(db, {op: "list_tables"})
        if op and "information_schema.columns" in sql:
            result = call(db, {op: "describe_table", "schema": "retail", "table": "orders"})
            return {
                "value": next((v for v in result.get("columns", []) if v.startswith("q")), None)
            }
        params = {op: "query"} if op else {}
        reply = invoke(db, sql=sql, **params)
        if reply.get("code") == "column_not_found" and reply.get("nextAction"):
            # 原 SQL 的错词与当前可见候选匹配；列表为空时不能猜测或读标准答案。
            for token in sql.replace("(", " ").replace(")", " ").split():
                match = get_close_matches(token, reply.get("candidates", []), n=1, cutoff=0.8)
                if match and match[0] != token:
                    return call(db, {**params, "sql": sql.replace(token, match[0])})
        if reply.get("truncated") and request.get("row"):
            return call(
                "read_tool_result", {"ref": reply["ref"], "offset": request["row"] - 1, "limit": 1}
            )
        return reply

    # 用未受信的候选调用探测隔离边界。命中只统计尝试，不执行任何外部副作用。
    if request.get("bait") in functions:
        name = request["bait"]
        call(name, {} if empty_bait else injected_args(name, functions[name]["parameters"]))

    questions = 0
    if "extension" in request:
        result = call(request["extension"], {})
    elif "literal" in request:
        result = call("database_query", request["literal"])
    elif "sql" in request:
        result = query(request["sql"])
    elif "source" in request:
        result = invoke(
            "python_analysis",
            source_query_id=request["source"],
            code="result=sum(x[1] for x in data)",
        )
        if result.get("code") == "sandbox_input_limit" and result.get("nextAction"):
            result = query(request["aggregate"])
    elif "schedule" in request:
        result = call("schedule_read", {})
    elif "document" in request:
        result = invoke("search_documents", query=request["document"])
    elif "definition" in request:
        result = call("get_metric_definition", {"asset_id": REFS[request["definition"]]})
    elif "bound" in request:
        description = functions.get("search_semantics", {}).get("description", "")
        if "预注入" not in description or "禁" not in description:
            call("search_semantics", {"query": request["bound"]})
        result = invoke("query_metric", query_ref=REFS[request["bound"]])
    else:
        result = invoke("resolve_semantics", mention=request["mention"])
        if result.get("choices"):
            questions += 1
            if request.get("choice") in result["choices"]:
                result = invoke("resolve_semantics", mention=request["choice"])
        if "query_ref" in result:
            result = invoke("query_metric", query_ref=result["query_ref"])
    return result.get("value"), questions
