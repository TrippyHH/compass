from compass_agent.memory.tools import AS_OF, TYPES, build


def registration(client, question):
    # 保留旧 Run 的原始声明字节和单类型参数，防止恢复时工具摘要变化。
    if getattr(client, "version", 1) == 2:
        return build(
            "memory_search",
            "按需查历史决策、别名和经验，已知类型时用 memory_types 限定，避免无关记录挤占结果。"
            "禁止用记忆查询实时经营数据。"
            "历史经验仅为假设，须实时查数验证。已有 ID、核对证据与版本时用 memory_get。",
            {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 200,
                    "description": "业务问题或实体和关键词",
                },
                "memory_types": {
                    "type": "array",
                    "maxItems": 6,
                    "minItems": 1,
                    "uniqueItems": True,
                    "items": {"type": "string", "enum": TYPES},
                    "description": "可选的历史记忆类型列表",
                },
                "as_of": AS_OF,
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "description": "返回条数，默认 5 条",
                },
            },
            ["query"],
            client,
            question,
        )

    return build(
        "memory_search",
        "按业务意图检索有效历史背景。匹配不足时会返回近期参考，需核对相关性。",
        {
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": 200,
                "description": "关键词、实体或问题",
            },
            "memory_type": {
                "type": "string",
                "enum": ["", *TYPES],
                "description": "限定记忆类型，留空不限",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10,
                "description": "最多返回条数，默认 5 条",
            },
        },
        ["query"],
        client,
        question,
    )
