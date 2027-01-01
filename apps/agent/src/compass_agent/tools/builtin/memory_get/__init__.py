from compass_agent.memory.tools import AS_OF, build


def registration(client, question):
    return build(
        "memory_get",
        "已知记忆 ID 或核实原始摘录、来源与上一版时优先使用。"
        "只用记录返回的 UUID，历史查询沿用搜索的 as_of。"
        "只读历史资料，禁止查询实时经营数据。历史结论须另行查数验证。",
        {"memory_id": {"type": "string", "description": "已知的记忆 UUID"}, "as_of": AS_OF},
        ["memory_id"],
        client,
        question,
    )
