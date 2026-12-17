"""Workflow-only approval boundary; there is no write binding in this lesson."""

from compass_agent.schemas import BudgetProposal
from compass_agent.tools.contracts import RegisteredTool, ToolPolicy, ToolRejected
from compass_agent.tools.registry import bounded_payload, parse_arguments


def budget_proposal_tool():
    def authorize(args, context):
        proposal = BudgetProposal.model_validate(args)
        if context.caller != "workflow" or (proposal.tenant_id, proposal.workspace_id) != tuple(
            str(value) for value in context.owner[:2]
        ):
            raise ToolRejected("tool_scope_denied")

    return RegisteredTool(
        "apply_budget",
        None,
        ToolPolicy("external_write", "required"),
        None,
        parse_arguments,
        authorize,
        bounded_payload,
        lambda args, context: BudgetProposal.model_validate(args),
    )
