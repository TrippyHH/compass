from compass_agent.memory.tools import build


def registration(client, question):
    return build(
        "memory_forget",
        "仅按用户明确要求遗忘本人的记忆。仅选 ID 或用户原话关键词，有歧义先澄清。",
        {
            "memory_id": {
                "type": "string",
                "description": "已确认的精确记忆 ID，与 query 二选一",
            },
            "query": {
                "type": "string",
                "maxLength": 200,
                "description": "用于唯一定位原记录的原文关键词",
            },
        },
        [],
        client,
        question,
    )
