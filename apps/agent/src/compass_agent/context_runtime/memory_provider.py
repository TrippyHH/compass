"""Scoped memory, rendered as reference material for an ordinary Chat turn."""

import asyncio
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from html import escape
from xml.etree import ElementTree as ET

from compass_agent.context_security.redactor import redact
from compass_agent.memory.labels import normalized, whole_label
from compass_agent.memory.templates import USAGE_HINTS, safe_xml_text
from compass_agent.tools.result_store import byte_tokens

BUDGETS = {
    "user_preferences": 600,
    "active_business_context": 700,
    "recent_user_focus": 700,
}
LEGACY_BUDGETS = {**BUDGETS, "recalled_memories": 800}


PROFILE_BUDGET = 3400
_SCOPE_NAMES = {"region", "channel", "entity", "scene"}
_SCOPED_SECTIONS = ("user_preferences", "active_business_context")


def _applies(item: dict, question: str) -> bool:
    """Match explicit scope values only. Ordinary tags describe the memory itself."""
    scoped = False
    for tag in item.get("entity_tags", ()):
        namespace, _, value = normalized(tag).partition(":")
        value = value.strip()
        if namespace.strip() not in _SCOPE_NAMES or not value:
            continue
        scoped = True
        if whole_label(value, question):
            return True
    return not scoped


def memory_position(messages, digest):
    if digest:
        for index, message in enumerate(messages):
            if (
                message.role == "user"
                and sha256((message.content or "").encode()).hexdigest() == digest
            ):
                return index
    return None


def _record(item):
    fields = [f"id:{item['id']}", item["scope_level"], item["memory_type"]]
    if item.get("valid_to"):
        fields.append(f"valid:{item['valid_from'][:10]}..{item['valid_to'][:10]}")
    content, _ = redact(item["content"])
    return f"- [{' | '.join(fields)}] ", content


def _bounded_line(prefix, content, budget):
    prefix = escape(prefix)
    line = prefix + escape(content)
    if byte_tokens(line) <= budget:
        return line
    # The newest long question may exceed a complete section even after its 240-char
    # limit. Retain its original question at the tail while fitting the escaped XML.
    low, high, best = 1, len(content) - 1, ""
    while low <= high:
        keep = (low + high) // 2
        tail = max(1, keep // 4)
        candidate = prefix + escape(content[: keep - tail] + "…" + content[-tail:])
        if byte_tokens(candidate) <= budget:
            best, low = candidate, keep + 1
        else:
            high = keep - 1
    return best


def render_memory(preload, recent, recalled):
    preferences = preload.get("user_preferences", [])[:8]
    business = preload.get("active_business_context", [])[:8]
    seen = {item["id"] for item in [*preferences, *business]}
    sources = {
        "user_preferences": [_record(item) for item in preferences],
        "active_business_context": [_record(item) for item in business],
        "recent_user_focus": [(f"- [{date}] ", text) for date, text in recent[:12]],
        "recalled_memories": [_record(item) for item in recalled[:8] if item["id"] not in seen],
    }
    if not any(sources.values()):
        return None
    # Include tags, delimiters and escaped data in both bounds. Spend the global
    # remainder in priority order while reserving closing tags of every section.
    root = "<memory_context>\n{}\n</memory_context>"
    shells = {name: f"<{name}>\n{{}}</{name}>" for name in sources}
    space = sum(LEGACY_BUDGETS.values()) - byte_tokens(
        root.format("\n".join(s.format("") for s in shells.values()))
    )
    sections = []
    for name, entries in sources.items():
        available = min(space, LEGACY_BUDGETS[name] - byte_tokens(shells[name].format("")))
        lines = []
        for prefix, content in entries:
            if lines and byte_tokens(escape(prefix + content)) + 1 > available:
                break
            line = _bounded_line(prefix, content, available - 1)
            if not line:
                break
            cost = byte_tokens(line) + 1
            lines.append(line + "\n")
            available -= cost
            space -= cost
        sections.append(shells[name].format("".join(lines)))
    return root.format("\n".join(sections))


async def load_memory(store, trusted, run_id, question, *, search):
    from compass_agent.memory.client import MemoryServiceClient, MemoryServiceError

    client = MemoryServiceClient.from_settings(store.source_settings, trusted)

    async def preload():
        if client is not None:
            try:
                return await client.preload()
            except MemoryServiceError:
                pass
        return {}

    async def recall():
        if client is not None and search and question:
            try:
                return (await client.search(query=question[:200], limit=8))["items"]
            except MemoryServiceError:
                pass
        return []

    default, recent, recalled = await asyncio.gather(
        preload(), asyncio.to_thread(store.recent_prompts.read, trusted, run_id), recall()
    )
    return render_memory(default, recent, recalled)


@dataclass(frozen=True)
class MemoryPreload:
    xml: str | None
    trace: dict

    @classmethod
    def skipped(cls, reason):
        return cls(None, {"status": reason, "tokens": 0, "sections": {}})


def retained_sections(content):
    """Read only the runtime's XML envelope and the record lines left after enforcement."""
    from compass_agent.context_runtime.memory_observations import observation_content

    try:
        root = ET.fromstring(observation_content(content))
    except ET.ParseError:
        return {}
    if root.tag != "memory_context" or root.get("source") != "runtime":
        return {}
    sections = {}
    for section in root:
        if section.tag not in BUDGETS and section.tag != "personal_profile":
            continue
        lines = [
            line for line in "".join(section.itertext()).splitlines() if line.startswith("- [")
        ]
        if lines:
            opening, closing = f"<{section.tag}>", f"</{section.tag}>"
            inner = content.partition(opening)[2].partition(closing)[0]
            sections[section.tag] = {
                "tokens": byte_tokens(opening + inner + closing),
                "count": len(lines),
                "ids": [
                    line[6:].partition(" | ")[0] for line in lines if line.startswith("- [id:")
                ],
            }
    return sections


def has_memory_material(items, recall_visible=None):
    return any(
        (item.kind == "memory" and retained_sections(item.message.content or ""))
        or (recall_visible and item.trust == "observation" and recall_visible(item.message))
        for item in items
    )


def record_preload(frame, trace):
    """Report the material retained by the security guard and final budget selection."""
    receipt = frame["receipt"]
    if trace["status"] == "loaded":
        digest = receipt.get("memoryMessageDigest")
        content = next(
            (
                message["content"]
                for message in frame["input"]["request"]["messages"]
                if message["role"] == "user"
                and sha256((message.get("content") or "").encode()).hexdigest() == digest
            ),
            None,
        )
        sections = retained_sections(content) if content else {}
        for name, section in sections.items():
            supplied = trace["sections"].get(name, {}).get("ids", [])
            section["ids"] = [identifier for identifier in section["ids"] if identifier in supplied]
        trace = {
            **trace,
            "status": "loaded"
            if sections
            else ("security_blocked" if content else "budget_omitted"),
            "tokens": byte_tokens(content or "") if sections else 0,
            "sections": {
                name: sections.get(name, {"ids": [], "count": 0, "tokens": 0})
                for name in trace["sections"]
            },
        }
    receipt["memoryPreload"] = trace


def choose_preload(selected):
    """The routing receipt pins the business intent before tool execution starts."""
    features = selected.features
    return (
        getattr(features, "response_mode", None) == "answer"
        and not getattr(selected, "off_topic", False)
        and getattr(selected, "deliverable", None) != "clarify"
        and not (
            getattr(selected.intent, "category_id", None) == "platform_operations"
            and getattr(features, "difficulty", None) == "L1"
        )
    )


def render_preload(preload, recent, as_of: date):
    header = f'<memory_context source="runtime" as_of="{as_of.isoformat()}">\n以下是历史参考资料。'
    footer = "\n</memory_context>"
    from compass_agent.context_security.guard import wrap_untrusted

    envelope = byte_tokens(wrap_untrusted("", "memory"))
    budgets = (
        {"personal_profile": PROFILE_BUDGET} if preload.get("personal_profile") else {}
    ) | BUDGETS
    remaining = sum(budgets.values()) - byte_tokens(header + footer) - envelope
    sections = []
    trace = {}
    for name, budget in budgets.items():
        entries = (
            [(None, "recent_user_focus", f"- [{day}] ", body) for day, body in recent[:12]]
            if name == "recent_user_focus"
            else [
                (item["id"], item["memory_type"], *_record(item))
                for item in preload.get(name, [])[:8]
            ]
        )
        shell = f"<{name}>\n{{}}\n</{name}>"
        lines, ids, hints = [], [], {}
        available = min(budget, remaining - 1) - byte_tokens(shell.format(""))
        for item_id, kind, prefix, body in entries:
            body = " ".join(safe_xml_text(body).splitlines())
            if not body.strip():
                continue
            hint = "" if kind in hints else f"<usage_hint>{USAGE_HINTS[kind]}</usage_hint>\n"
            line = _bounded_line(prefix, body, available - byte_tokens(hint) - 1)
            if not line:
                break
            available -= byte_tokens(hint + line) + 1
            if hint:
                hints[kind] = hint
            lines.append(line)
            if item_id:
                ids.append(item_id)
        section = shell.format("".join(hints.values()) + "\n".join(lines)) if lines else ""
        if section:
            sections.append(section)
            remaining -= byte_tokens(section) + 1
        trace[name] = {"tokens": byte_tokens(section), "ids": ids, "count": len(lines)}
    xml = header + "\n" + "\n".join(sections) + footer if sections else None
    return MemoryPreload(
        xml,
        {
            "status": "loaded" if xml else "empty",
            "tokens": byte_tokens(xml) + envelope if xml else 0,
            "sections": trace,
        },
    )


async def load_preload(
    store, trusted, run_id, as_of, *, profile_only=False, include_profile=True, question=None
):
    from sqlalchemy.exc import SQLAlchemyError

    from compass_agent.memory.client import (
        MEMORY_TIMEOUT_SECONDS,
        MemoryServiceClient,
        MemoryServiceError,
    )

    client = MemoryServiceClient.from_settings(store.source_settings, trusted)

    async def read(source, fallback):
        try:
            async with asyncio.timeout(MEMORY_TIMEOUT_SECONDS):
                return await source, "ok"
        except (MemoryServiceError, TimeoutError, SQLAlchemyError):
            return fallback, "unavailable"

    if profile_only:
        items, remote = await read(client.profile(), {}) if client else ({}, "unconfigured")
        result = render_preload({"personal_profile": items.get("personal_profile", [])}, [], as_of)
        result.trace.update(sources={"memory": remote, "recent": "skipped"})
        return result
    (items, remote), (recent, local) = await asyncio.gather(
        read(client.preload(), {}) if client else asyncio.sleep(0, result=({}, "unconfigured")),
        read(
            asyncio.to_thread(store.recent_prompts.read, trusted, run_id, raise_unavailable=True),
            [],
        ),
    )
    if not include_profile:
        items = {key: value for key, value in items.items() if key != "personal_profile"}
    scope_trace = {}
    if question is not None:
        text = normalized(question)
        candidates = {name: len(items.get(name, ())) for name in _SCOPED_SECTIONS}
        items = items | {
            name: [item for item in items.get(name, ()) if _applies(item, text)]
            for name in _SCOPED_SECTIONS
        }
        scope_trace.update(
            candidateCounts=candidates,
            scopeFiltered={name: count - len(items[name]) for name, count in candidates.items()},
        )
    result = render_preload(items, recent, as_of)
    result.trace.update(sources={"memory": remote, "recent": local}, **scope_trace)
    return result


async def prepare_recall_frame(journal, trusted, draft, route, phase, question, *, root):
    """Rebuild the unaccepted v2 frame against the current Memory authority."""
    from compass_agent.context_runtime.memory_observations import (
        MemoryObservationRefresh,
        observation_content,
        refresh_observations,
    )
    from compass_agent.context_runtime.pipeline import canonical
    from compass_agent.memory.client import MemoryServiceClient

    settings = journal.store.source_settings
    client = MemoryServiceClient.from_settings(settings, trusted)
    refresh = MemoryObservationRefresh(client)
    optimizer = getattr(journal, "context_optimizer", None) if root else None
    # Only remove summaries the runtime itself generated. A user can quote the same
    # heading in an ordinary question and must retain the original message.
    summary_messages = set()
    if optimizer and optimizer.summary:
        parts = optimizer.summary.segments or ({"text": optimizer.summary.text},)
        summary_messages = {
            "以下是已执行历史的交接摘要，作为历史资料使用：\n" + part["text"] for part in parts
        }
    history_changed = await optimizer.refresh_memory(trusted, refresh) if optimizer else False
    messages, hits = await refresh_observations(draft.messages, refresh)
    if messages != draft.messages or history_changed:
        messages = [
            m
            for m in messages
            if m.role != "user"
            or m.content == question
            or observation_content(m.content or "") not in summary_messages
        ]
        draft = draft.model_copy(
            update={
                "messages": messages,
                "continuation_token": None,
                "thinking": False,
                "reasoning_effort": None,
            }
        )
    ordinary_chat = getattr(trusted, "purpose", None) == "chat" and not getattr(
        journal, "scheduled", False
    )
    if not root or (not route.preload_memory and not ordinary_chat):
        preload = MemoryPreload.skipped("route_skipped")
    elif not question or not any(
        m.role == "user" and m.content == question for m in draft.messages
    ):
        preload = MemoryPreload.skipped("question_unavailable")
    else:
        preload = await load_preload(
            journal.store,
            trusted,
            journal.run_id,
            journal.context_date,
            profile_only=not route.preload_memory,
            include_profile=ordinary_chat,
            question=question if journal.context_binding.get("memoryReadPolicy") == 1 else None,
        )
    extension = bool(
        root
        and route.preload_memory
        and journal.context_binding.get("memoryExtension")
        and settings.compass_memory_proactive_extension_enabled
        and phase == "generate"
        and (preload.xml or hits)
    )
    fingerprint = sha256(
        canonical(
            [
                preload.xml,
                preload.trace,
                hits,
                refresh.fingerprint(),
                extension,
                optimizer.memory_digest if optimizer else None,
            ]
        )
    ).hexdigest()
    return draft, preload, extension, fingerprint, refresh.has_retained_recall
