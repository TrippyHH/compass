from compass_agent.memory.tools import TYPES, build


def registration(client, question):
    return build(
        "memory_save",
        "仅在用户明确要求时保存一条记忆。不同类型逐条保存，成功后告知结果。",
        {
            "content": {
                "type": "string",
                "minLength": 1,
                "maxLength": 500,
                "description": "精炼后的记忆正文",
            },
            "memory_type": {
                "type": "string",
                "enum": TYPES,
                "description": "业务例外、行动、偏好、决策、经验或别名",
            },
            "scope_level": {
                "type": "string",
                "enum": ["user", "workspace"],
                "description": "默认个人，明确要求共享才使用工作区",
            },
            "valid_days": {
                "type": "integer",
                "minimum": 0,
                "maximum": 3650,
                "description": "有效天数，中期默认 60 天，长期可填 0",
            },
            "entity_tags": {
                "type": "array",
                "maxItems": 8,
                "items": {"type": "string", "minLength": 1, "maxLength": 80},
                "description": "用于召回的实体或领域标签",
            },
        },
        ["content", "memory_type", "scope_level"],
        client,
        question,
    )
