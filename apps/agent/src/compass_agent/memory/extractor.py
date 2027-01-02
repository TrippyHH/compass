"""在持久终态之后做有界提炼。工具证据与主体均由运行时提供。"""

import asyncio
import json
import logging
import re
from contextvars import Context
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from compass_agent.llm.policy import LogicalPolicy
from compass_agent.memory.client import MemoryUnavailable
from compass_agent.prompt_assets import factory_text
from compass_agent.schemas import ChatMessage, GenerateInput

logger = logging.getLogger(__name__)
ANALYSES = {"data_analysis", "business_report"}
UNIVERSAL = re.compile(
    r"以后|每次|今后|一律|总是|默认|别给我|一直|通常|每逢|每周|每月|永远|我习惯|我偏好|统一称|都叫|都称|平时"
)
DATE = re.compile(
    r"(?:20\d{2}[-年/.]\d{1,2}|20\d{2}年?|[一二三四五六七八九十\d]{1,3}月|[Qq][1-4]|第[一二三四1-4]季度)"
)
CAUSE = re.compile(r"原因|由于|主因|归因|影响|导致|来自|驱动|拖累|贡献|造成|源于|因为|带动")
PROMPT = factory_text("support/memory/extract-run.md")


@dataclass(frozen=True)
class Event:
    run_id: UUID
    session_id: UUID
    reference_time: datetime
    provider_id: UUID
    binding_version: int
    deliverable: str
    question: str
    answer: str
    evidence: tuple[str, ...]
    goal_id: UUID | None = None
    saved: bool = False
    binding: dict | None = None


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    memory_type: str
    content: str = Field(min_length=2, max_length=300)
    confidence: float = Field(strict=True, ge=0, le=1)
    entity_tags: list[str] = Field(default_factory=list, max_length=8)
    evidence_id: str | None = None


def eligible(mode, deliverable, difficulty):
    if mode != "answer" or (difficulty == "L1" and deliverable == "business_qa"):
        return False
    return deliverable in ANALYSES | {"dashboard", "existing"}


def capture(selected, route, state, result, journal):
    try:
        return snapshot(selected, route, state, result, journal)
    except Exception as error:
        logger.warning("memory.snapshot.skipped reason=%s", type(error).__name__)
        return None


def snapshot(selected, route, state, result, journal):
    """调用点已完成验证。仅保留不可变快照，不让后台持有整个执行日志。"""
    if (
        not journal.store.source_settings.compass_memory_async_extract_enabled
        or not journal.memory_client.url
    ):
        return None
    if not eligible(
        selected.features.response_mode, route.deliverable, selected.features.difficulty
    ):
        return None
    if (
        journal.scheduled
        or (getattr(result, "_citations", None) or {}).get("decisionComplete") is False
    ):
        return None
    from compass_agent.context_runtime.delivery import query_observations

    saved = any(
        call.function.name == "memory_save" and receipt.status == "ok"
        for step in state.steps
        for call, receipt in zip(step.tool_calls, step.tool_results, strict=False)
    )
    facts = tuple(query_observations(state)) if route.deliverable in ANALYSES else ()
    if not facts and (saved or not UNIVERSAL.search(journal.user_question)):
        return None
    return Event(
        journal.run_id,
        journal.session_id,
        journal.accepted_at,
        route.provider_id,
        route.binding_version,
        route.deliverable,
        journal.user_question[:4000],
        result.final_answer[:6000],
        facts[:12],
        journal.memory_goal_id,
        saved,
        journal.context_binding if journal.context_binding.get("memoryPrompts") else None,
    )


def candidates(event: Event, raw, settings):
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return
    seen = set()
    for data in raw["items"][:12]:
        try:
            item = Candidate.model_validate(data)
        except ValidationError:
            continue
        if item.confidence < settings.compass_memory_extract_min_confidence:
            continue
        # 模型不能自证。结论必须逐字对应已交付答案和真实查数回执，时间不能凭空补写。
        text = item.content
        if item.memory_type == "decision_trace":
            if (
                event.deliverable not in ANALYSES
                or item.evidence_id not in event.evidence
                or text not in event.answer
                or not DATE.search(text)
                or not CAUSE.search(text)
            ):
                continue
            group = "trace"
        elif item.memory_type in {"user_preference", "entity_alias"}:
            if event.saved or text not in event.question or not UNIVERSAL.search(text):
                continue
            if event.deliverable == "business_report" and (
                item.memory_type != "user_preference"
                or not re.search("汇报|报告|结构|摘要|开头|先列|先写|清单", text)
            ):
                continue
            group = "preference"
        else:
            continue
        if group in seen:
            continue
        seen.add(group)
        yield item
        if len(seen) >= settings.compass_memory_extract_max_items:
            return


def completed_goal(engine, event):
    from compass_agent.runtime.entities import AgentGoal

    with Session(engine) as tx:
        goal = tx.get(AgentGoal, event.goal_id)
        return bool(
            goal
            and goal.session_id == event.session_id
            and goal.status == "completed"
            and goal.runtime_state.get("completedRunId") == str(event.run_id)
        )


def extraction_prompt(engine, binding):
    from compass_agent.context_runtime.pipeline import exact

    # 与主答复共用固定发布版本。后台读取不会阻塞终态发布。
    with Session(engine) as tx:
        (prompt,) = exact(tx, binding, ["support/memory/extract-run.md"])
        return prompt.body.rstrip("\n")


async def propose(models, context, event, prompt):
    material = {
        "run_id": str(event.run_id),
        "reference_time": event.reference_time.isoformat(),
        "deliverable": event.deliverable,
        "question": event.question,
        "answer": event.answer,
        "evidence_ids": event.evidence,
    }
    request = GenerateInput(
        messages=[
            ChatMessage(role="system", content=prompt),
            ChatMessage(role="user", content=json.dumps(material, ensure_ascii=False)),
        ],
        max_tokens=900,
    )
    prepared = await models.prepare(
        uuid4(),
        event.provider_id,
        request,
        context,
        expected_binding_version=event.binding_version,
        deadline=asyncio.get_running_loop().time() + 12,
    )
    result = await models.run(prepared, request, logical_policy=LogicalPolicy(max_attempts=1))
    return json.loads(result.text) if result.status == "completed" else {}


def idempotency_key(tenant, run_id, text):
    digest = sha256(" ".join(text.lower().split()).encode()).hexdigest()[:32]
    return sha256(f"{tenant}:{run_id}:{digest}".encode()).hexdigest()[:32]


async def extract(runtime, models, context, client, event):
    if event.goal_id and not await asyncio.to_thread(completed_goal, runtime.store.engine, event):
        return
    await runtime.access.check(context)
    if not await client.auto_extract_enabled():
        return
    prompt = (
        await asyncio.to_thread(extraction_prompt, runtime.store.engine, event.binding)
        if event.binding
        else PROMPT
    )
    raw = await propose(models, context, event, prompt)
    from .ops import event as audit_event
    from .ops import judge_write, send

    accepted = list(candidates(event, raw, runtime.store.source_settings))
    await send(
        client,
        event.run_id,
        [
            audit_event(
                "extract",
                "extract_candidates",
                "ok" if accepted else "skipped",
                count=len(accepted),
            )
        ],
    )
    for index, item in enumerate(accepted):
        if not await judge_write(
            runtime.store.source_settings, models, context, client, event.run_id, item, index
        ):
            continue
        vector = {}
        if getattr(client, "version", 1) == 2:
            vector["embedding"], _ = await client.vector(item.content, 2)
        # 只重投同一已过滤的写请求。响应丢失也不会产生新模型费用或重复版本。
        for attempt in range(4):
            try:
                await client.save(
                    event.run_id,
                    **vector,
                    source_session_id=str(event.session_id),
                    scope_level="user",
                    source_type="implicit_goal" if event.goal_id else "implicit_run",
                    reference_time=event.reference_time.isoformat(),
                    idempotency_key=idempotency_key(
                        client.scope.tenant, event.run_id, item.content
                    ),
                    evidence_snippet=item.content,
                    **item.model_dump(exclude={"evidence_id"}),
                )
                break
            except MemoryUnavailable:
                if attempt == 3:
                    logger.warning("memory.write.unavailable run_id=%s", event.run_id)
                    break
                await asyncio.sleep(0.1 * 2**attempt)


async def background(runtime, models, context, client, event):
    try:
        async with asyncio.timeout(30):
            await extract(runtime, models, context, client, event)
    except Exception as error:
        # 正文、提供商响应及内部地址均不可进入运行日志。
        logger.warning(
            "memory.extract.skipped run_id=%s reason=%s", event.run_id, type(error).__name__
        )


def dispatch(runtime, models, context, client, event):
    # 不继承已完成的执行上下文，防止提炼消耗主答复的工具调用额度或继续写主日志。
    job = asyncio.create_task(
        background(runtime, models, context, client, event), context=Context()
    )
    runtime.memory_tasks.add(job)
    job.add_done_callback(runtime.memory_tasks.discard)
