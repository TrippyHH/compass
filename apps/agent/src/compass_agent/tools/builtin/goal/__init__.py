"""仅提议目标需要本人审批，普通进展按本轮租约核验。"""

import asyncio
from hashlib import sha256
from uuid import uuid5

from pydantic import ValidationError

from compass_agent.execution_context import current_execution, execution_path
from compass_agent.goal.contracts import GOAL_INPUT, Propose
from compass_agent.goal.service import apply
from compass_agent.llm.continuation import canonical
from compass_agent.prompt_assets import tool_text
from compass_agent.schemas import GoalProposal, ToolApprovalProposal, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import ToolSpec
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    InProcessBinding,
    PreparedApproval,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
)
from compass_agent.tools.registry import bounded_payload, parse_arguments

NAME = "goal"


def digest(value):
    return sha256(canonical(value)).hexdigest()


def definition(_):
    return ToolDefinition(
        function=ToolFunction(
            name=NAME,
            description=tool_text(NAME),
            parameters={"type": "object", **GOAL_INPUT.json_schema()},
        )
    )


def authorize(args, context):
    context.require_running()
    if not current_execution.get() or context.caller != "model" or execution_path.get() != "root":
        raise ToolRejected("goal_not_available")
    try:
        GOAL_INPUT.validate_python(args)
    except ValidationError:
        raise ToolRejected("invalid_parameters") from None


async def prepare(args, context):
    request = GOAL_INPUT.validate_python(args)
    if not isinstance(request, Propose):
        return None
    proposal = GoalProposal.model_validate(request.model_dump(exclude={"op"}))
    return PreparedApproval(
        ToolApprovalProposal(
            proposalId=str(uuid5(context.run_id, f"goal:{context.step_id}:{context.call_id}")),
            toolName=NAME,
            toolCallId=context.call_id,
            argumentsDigest=digest(args),
            summary=request.contract.objective,
            goal=proposal,
        ),
        {"kind": "goal_owner"},
    )


async def execute(args, context):
    journal = current_execution.get()
    assert journal
    grant = next(
        (
            p
            for p in journal.approved_proposals
            if p.get("toolName") == NAME
            and p.get("callId") == context.call_id
            and p.get("stepId") == str(context.step_id)
            and digest(p["args"]) == digest(args)
        ),
        None,
    )
    result = await asyncio.to_thread(
        apply, journal, context, GOAL_INPUT.validate_python(args), grant
    )
    return ExecutionReceipt(context.call_id, "ok", "confirmed", result)


def register():
    return RegisteredTool(
        NAME,
        definition(None),
        ToolPolicy("local_artifact"),
        InProcessBinding(execute),
        parse_arguments,
        authorize,
        bounded_payload,
        prepare_approval=prepare,
        local_effect=True,
    )


SPEC = ToolSpec(
    NAME, "builtin", NAME, definition, lambda ctx: NAME in ctx.enabled, factory=register
)
