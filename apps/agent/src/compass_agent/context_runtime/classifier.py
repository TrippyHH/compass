"""Prepare the actual decision or generation request for the durable identify stage."""

import asyncio
from hashlib import sha256
from types import SimpleNamespace

from compass_agent.context_runtime.model_step import model_limits, observe, observe_failure
from compass_agent.context_runtime.pipeline import canonical, exact, input_budget
from compass_agent.context_runtime.source_access import check_run_sources, read_capabilities
from compass_agent.execution_context import execution_path
from compass_agent.harness.context import ContextLimit
from compass_agent.llm.policy import OutputLimits
from compass_agent.models.errors import ModelError
from compass_agent.prompt_assets import use_prompts
from compass_agent.routing.intent import decision_input, flash_input
from compass_agent.schemas import CallResponse, GenerateInput


async def call_classifier(
    journal, service, command, context, role, provider_id, value, deadline, budget
):
    binding = journal.context_binding
    root = getattr(service.models, "root_observation", None)
    view = await asyncio.to_thread(service.models.repository.get, provider_id)
    route = SimpleNamespace(
        limits=view.generation_profile.effective_limits if view.generation_profile else None,
        vendor=view.vendor,
        model=view.api_model,
        provider_id=view.id,
        binding_version=view.binding_version,
    )
    from time import monotonic
    from uuid import uuid5

    from compass_agent.context_ops.recorder import record
    from compass_agent.context_runtime.pipeline import collect
    from compass_agent.context_security.guard import ContextSecurityGuard
    from compass_agent.observability.context_spans import active_projection

    started = monotonic()
    projection = {}
    frame = {}
    fresh = False

    def build(tx):
        generate = value.kind == "generate"
        paths = [
            "shared/fragments/base.md",
            "shared/stages/identify.md",
            "support/routing/deliverable.md",
            "support/routing/classify-flash-managed.md"
            if generate
            else "support/routing/classify-jev.md",
            "support/routing/scenes.json",
        ]
        if generate:
            paths.extend(("shared/fragments/output-json.md", "shared/fragments/output-schema.md"))
        files = exact(tx, binding, paths)
        bodies = {p.path: p.body.rstrip("\n") for p in files}
        limit = OutputLimits().visible_input_bytes
        method = "decision_wire_bytes"
        if generate:
            limits = model_limits(route, budget)
            limit = min(limit, input_budget(limits, value.max_tokens))
            method = "utf8_upper_bound"
        elif budget:
            limits = model_limits(route, budget)
            limit = min(limit, input_budget(limits, 0))
            method = "utf8_upper_bound"
        checked = ContextSecurityGuard().enforce(collect(command.input.messages), context.scope)
        original = [i.message for i in checked.items]
        projection["checked"] = checked
        offset = 0
        transforms = []
        before = None
        facts = getattr(journal, "prompt_facts", None)
        with use_prompts(bodies):
            while True:
                material = command.input.model_copy(update={"messages": original[offset:]})
                request = (
                    flash_input(material, managed=True, facts=facts)
                    if generate
                    else decision_input(material, managed=True, facts=facts)
                )
                prefix = bodies["shared/fragments/base.md"] + "\n"
                wire_extra = 0
                if isinstance(request, GenerateInput):
                    from compass_agent.llm.litellm_chat import output_message

                    request.messages[0].content = prefix + (request.messages[0].content or "")
                    wire_extra = len(canonical(output_message(request))) + 8
                else:
                    question = request.questions["scene"]
                    question.instructions = prefix + str(question.instructions)
                data = request.model_dump(mode="json")
                size = len(canonical(data)) + wire_extra + 32
                if before is None:
                    before = size
                if transforms:
                    transforms[-1]["after"] = size
                if size <= limit:
                    break
                following = next(
                    (i for i in range(offset + 1, len(original)) if original[i].role == "user"),
                    None,
                )
                if following is None:
                    raise ContextLimit()
                transforms.append({"group": str(offset), "before": size})
                offset = following

        projection["duration"] = int((monotonic() - started) * 1000)
        receipt = {
            "generation": binding["generation"],
            "phase": "identify",
            "scene": None,
            "task": None,
            "policyVersion": binding["policyVersion"],
            "scopeProfile": binding["scopeProfile"],
            "classifier": role,
            "runId": str(journal.run_id),
            "stepKey": f"{execution_path.get()}/{role}",
            "tools": [],
            "skills": [],
            "excluded": [],
            "metrics": [],
            "files": [f.receipt() for f in files],
            "selections": [
                {
                    "item": str(i),
                    "decision": "omitted" if i < offset else "selected",
                    "reason": "budget"
                    if i < offset
                    else "required"
                    if i == len(original) - 1
                    else "in_budget",
                }
                for i in range(len(original))
            ],
            "compactions": transforms,
            "budget": {
                "before": before,
                "after": size,
                "limit": limit,
                "method": method,
            },
            "requestDigest": sha256(canonical(data)).hexdigest(),
        }
        return {
            "input": {
                "provider": str(provider_id),
                "binding": view.binding_version,
                "request": data,
            },
            "receipt": receipt,
        }

    def receive(saved, existed):
        nonlocal fresh
        fresh = not existed
        frame.update(saved)
        if (
            frame["receipt"]["generation"] != binding["generation"]
            or frame["receipt"]["classifier"] != role
            or frame["input"]["provider"] != str(provider_id)
            or frame["input"]["binding"] != view.binding_version
        ):
            raise ModelError("model_binding_changed", 409)

    async def revalidate():
        grants = await read_capabilities(journal)
        if not grants.get("analysis") or not grants.get("model"):
            raise ModelError("forbidden", 403)
        # 与 model_step 保持一致：仅允许同一存活执行 epoch 内的 transient 引用通过复核，
        # 跨 epoch 恢复时会因 epoch 不匹配继续拒绝。
        await asyncio.to_thread(check_run_sources, journal, context, epoch=journal.epoch)
        observe(root, frame["receipt"], restored=not fresh)

    async def dispatch():
        prepared = type(value).model_validate(frame["input"]["request"])
        data = None
        if fresh and projection.get("checked"):
            receipt = {
                **frame["receipt"],
                "task": role,
                "scene": "identify",
                "policyDigest": binding["policyDigest"],
            }
            data = record(
                journal.store,
                context,
                journal.run_id,
                uuid5(command.call_id, role) if hasattr(command, "call_id") else None,
                receipt,
                projection["checked"],
                projection["duration"],
                root,
            )
        token = active_projection.set(data)
        try:
            return await service._dispatch(
                command,
                context,
                role,
                provider_id,
                prepared,
                deadline,
                "classifier",
                view.binding_version,
                None,
                budget,
            )
        finally:
            active_projection.reset(token)

    try:
        return await journal.call(
            "classifier",
            f"{execution_path.get()}/{role}",
            {},
            dispatch,
            CallResponse,
            frame_factory=build,
            receive_frame=receive,
            revalidate=revalidate,
            yield_boundary=False,
        )
    except (ContextLimit, ModelError) as error:
        observe_failure(root, binding, "identify", error)
        raise


def classification_history(groups, question):
    """分类只需要最近问答。裁剪这个副本不会永久删除主模型可选的原始轮次。"""
    remaining = 32768 - len(question.encode())
    selected = []
    for group in reversed(groups[-12:]):
        pair = (group.messages[0], group.messages[-1])
        cost = len(canonical([m.model_dump(exclude_none=True) for m in pair]))
        if cost > remaining:
            break
        remaining -= cost
        selected.append(pair)
    return [msg for pair in reversed(selected) for msg in pair]
