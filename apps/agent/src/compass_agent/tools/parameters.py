"""模型参数结构遵循工具设计的字段表。可编辑的说明独立保存在 PromptOps。"""

PARAMETERS = {
    "final_answer": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "mode": {"type": "string", "enum": ["plain", "evidence"]},
            "artifactFormat": {"type": "string", "enum": ["markdown", "csv", "dashboard"]},
        },
        "required": ["mode"],
    },
    "read_tool_result": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "ref": {"type": "string"},
            "cursor": {"type": "string"},
            "offset": {"type": "integer"},
            "limit": {"type": "integer"},
        },
        "required": ["ref"],
    },
    "report_to_parent": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "summary": {"type": "string"},
            "evidenceIds": {"type": "array", "items": {"type": "string"}},
            "gaps": {"type": "array", "items": {"type": "string"}},
            "status": {"type": "string", "enum": ["completed", "partial", "blocked"]},
        },
        "required": ["summary"],
    },
    "search_semantics": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "query": {"type": "string"},
            "kind": {"type": "string", "enum": ["metric", "dimension", "entity", "term"]},
            "cursor": {"type": "string"},
        },
        "required": ["query"],
    },
    "get_metric_definition": {
        "type": "object",
        "additionalProperties": False,
        "properties": {"asset_id": {"type": "string"}},
        "required": ["asset_id"],
    },
    "resolve_semantics": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "mention": {"type": "string"},
            "metric_id": {"type": "string"},
            "start": {"type": "string"},
            "end": {"type": "string"},
            "group_by": {"type": "string"},
            "filters": {"type": "object"},
        },
        "required": ["mention"],
    },
    "query_metric": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "query_ref": {"type": "string", "format": "uuid"},
            "compare_to": {"type": "string"},
            "drilldown_from": {"type": "object"},
        },
        "required": ["query_ref"],
    },
    "database_query": {
        "type": "object",
        "additionalProperties": False,
        "properties": {"sql": {"type": "string"}},
        "required": ["sql"],
    },
    "search_documents": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "query": {"type": "string"},
            "kind": {"type": "string", "enum": ["knowledge", "history", "external"]},
            "businessDate": {"type": "string"},
        },
        "required": ["query"],
    },
    "read_document": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "ref": {"type": "string"},
            "offset": {"type": "integer", "enum": [-1, 0, 1]},
        },
        "required": ["ref"],
    },
    "schedule_read": {
        "type": "object",
        "additionalProperties": False,
        "properties": {"query": {"type": "string"}, "scheduleId": {"type": "string"}},
    },
    "schedule_write": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "scheduleId": {"type": "string"},
            "name": {"type": "string"},
            "question": {"type": "string"},
            "schedule": {"type": "string"},
            "status": {"type": "string", "enum": ["enabled", "paused", "deleted"]},
        },
    },
    "todo_write": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "todos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["step", "status"],
                    "properties": {
                        "step": {"type": "string"},
                        "status": {
                            "type": "string",
                            "enum": ["pending", "in_progress", "done", "skipped"],
                        },
                    },
                },
            }
        },
        "required": ["todos"],
    },
    "python_analysis": {
        "type": "object",
        "additionalProperties": False,
        "properties": {"source_query_id": {"type": "string"}, "code": {"type": "string"}},
        "required": ["source_query_id", "code"],
    },
    "sub_agent": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name", "objective"],
                    "properties": {
                        "name": {"type": "string"},
                        "objective": {"type": "string"},
                        "inputRefs": {"type": "array", "items": {"type": "string"}},
                    },
                },
            }
        },
        "required": ["tasks"],
    },
    "goal": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "action": {"type": "string", "enum": ["propose", "record", "complete", "block"]},
            "objective": {"type": "string"},
            "acceptance": {"type": "array", "items": {"type": "string"}},
            "finding": {"type": "string"},
            "evidenceIds": {"type": "array", "items": {"type": "string"}},
            "acceptanceIndexes": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["action"],
    },
    "create_workflow": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string"},
            "description": {"type": "string"},
            "parameters": {"type": "object"},
            "scriptSource": {"type": "string"},
            "args": {"type": "object"},
        },
        "required": ["name", "description", "parameters", "scriptSource", "args"],
    },
    "discover_semantic_candidates": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "mode": {"type": "string", "enum": ["suggest", "save_draft", "revise"]},
            "spec": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "summary": {"type": "string"},
                    "formula": {"type": "string"},
                    "unit": {"type": "string"},
                    "grain": {"type": "string"},
                },
            },
            "resultRef": {"type": "string"},
            "targetMetric": {"type": "string"},
        },
        "required": ["spec"],
    },
    "review_semantic_change": {
        "type": "object",
        "additionalProperties": False,
        "properties": {"version_id": {"type": "string"}},
        "required": ["version_id"],
    },
    "submit_semantic_change": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "version_id": {"type": "string"},
            "expected_digest": {"type": "string"},
            "note": {"type": "string"},
        },
        "required": ["version_id", "expected_digest", "note"],
    },
}
