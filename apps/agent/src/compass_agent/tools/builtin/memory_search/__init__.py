from compass_agent.memory.tools import TYPES, build


def registration(client, question):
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
