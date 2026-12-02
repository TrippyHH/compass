"""Bounded, credential-filtered content capture for sampled Attempts.

Content capture is opt-in: production environments keep it off and export only the
allow-listed metadata. When it is on, each side is limited to 16 KiB, known
credential shapes are replaced before serialisation and provider-internal fields
(private reasoning, continuation tokens, raw kwargs) are never part of the preview.
"""

from __future__ import annotations

import json
import re

from compass_agent.llm.contracts import DecisionOutput, GenerationOutput, ModelOutput
from compass_agent.schemas import ChatMessage, DecisionInput, GenerateInput, ToolCall

MAX_CONTENT_BYTES = 16 * 1024
TRUNCATION_MARKER = "\n[truncated]"

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-[A-Za-z0-9_-]{8,}"), "[redacted]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [redacted]"),
    (
        re.compile(
            r"(?i)(api[_-]?key|secret|password|passwd|token)\s*[:=]\s*\"?[A-Za-z0-9._~+/=-]{6,}"
        ),
        r"\1=[redacted]",
    ),
    (re.compile(r"(?i)(x-compass-context|authorization)\s*[:=]\s*\S+"), r"\1=[redacted]"),
)


def redact_text(value: str) -> str:
    text = value
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _finite_json(value: object) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return "{}"


def _truncate(text: str) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= MAX_CONTENT_BYTES:
        return text
    budget = max(0, MAX_CONTENT_BYTES - len(TRUNCATION_MARKER.encode("utf-8")))
    preview = encoded[:budget]
    # Never split a multi-byte character at the budget boundary.
    while preview and (preview[-1] & 0xC0) == 0x80:
        preview = preview[:-1]
    return preview.decode("utf-8", errors="ignore") + TRUNCATION_MARKER


def _messages(messages: list[ChatMessage]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for message in messages:
        item: dict[str, object] = {"role": message.role}
        if message.content is not None:
            item["content"] = message.content
        if message.tool_calls:
            item["tool_calls"] = [
                {"name": call.function.name, "arguments": call.function.arguments}
                for call in message.tool_calls
            ]
        if message.tool_call_id:
            item["tool_call_id"] = message.tool_call_id
        items.append(item)
    return items


def _tools(tools: list) -> list[dict[str, object]]:
    return [
        {
            "name": tool.function.name,
            "description": tool.function.description,
            "parameters": tool.function.parameters,
        }
        for tool in tools
    ]


def capture_input(value: GenerateInput | DecisionInput) -> str | None:
    try:
        if isinstance(value, GenerateInput):
            payload: dict[str, object] = {
                "kind": "generate",
                "messages": _messages(value.messages),
                "stream": value.stream,
                "thinking": value.thinking,
                "reasoning_effort": value.reasoning_effort,
                "tools": _tools(value.tools),
                "output_format": value.output_format,
                "output_schema": value.output_schema,
                "max_tokens": value.max_tokens,
                # A continuation token is a short-lived credential, never a preview field.
                "has_continuation": bool(value.continuation_token),
            }
        else:
            payload = {
                "kind": "decision",
                "state": value.state,
                "questions": {
                    key: question.model_dump(mode="json", exclude_none=True)
                    for key, question in value.questions.items()
                },
            }
        return _truncate(redact_text(_finite_json(payload)))
    except Exception:
        return None


def _tool_calls(calls: tuple[ToolCall, ...]) -> list[dict[str, object]]:
    return [{"name": call.function.name, "arguments": call.function.arguments} for call in calls]


def capture_output(output: ModelOutput) -> str | None:
    try:
        if isinstance(output, GenerationOutput):
            payload: dict[str, object] = {
                "text": output.text,
                "tool_calls": _tool_calls(output.tool_calls),
            }
        elif isinstance(output, DecisionOutput):
            payload = {
                "answers": {
                    key: answer.model_dump(mode="json", exclude_none=True)
                    for key, answer in output.answers.items()
                }
            }
        else:
            return None
        return _truncate(redact_text(_finite_json(payload)))
    except Exception:
        return None
