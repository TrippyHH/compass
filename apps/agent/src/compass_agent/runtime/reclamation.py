"""Resolve physical ownership independently of logical tool outcomes under the Run lock."""

from uuid import UUID

from sqlalchemy import or_, select, update

from compass_agent.models.entities import ModelCall
from compass_agent.runtime.entities import AgentAttempt, AgentStep, ModelAttempt
from compass_agent.tools.sandbox.entities import SandboxAllocation, SandboxExecution


def sandbox_pending(tx, run_id, stop_at):
    # A shared environment survives many Runs. Only shorten this Run's own command
    # deadlines. The sandbox supervisor interrupts by command ID and verifies exit.
    commands = (SandboxExecution.run_id == run_id, SandboxExecution.state != "finished")
    if tx.scalar(select(SandboxExecution.id).where(*commands).limit(1)):
        tx.execute(
            update(SandboxExecution)
            .where(*commands, SandboxExecution.deadline > stop_at)
            .values(deadline=stop_at)
        )
        return True
    if tx.scalar(
        select(SandboxAllocation.id)
        .where(
            SandboxAllocation.run_id == run_id,
            SandboxAllocation.shared.is_(False),
            SandboxAllocation.state.not_in(("released", "retained")),
        )
        .limit(1)
    ):
        return True
    return False


def pending_models(tx, run_id):
    # A reserved request that never entered the transport owns no external resources.
    return frozenset(
        tx.scalars(
            select(ModelAttempt.id)
            .join(ModelCall, ModelCall.call_id == ModelAttempt.call_id)
            .where(
                ModelCall.run_id == run_id,
                ModelAttempt.origin == "live",
                or_(ModelAttempt.sent, ModelAttempt.dispatched_at.is_not(None)),
                or_(ModelAttempt.finished_at.is_(None), ModelAttempt.cleanup_confirmed.is_(False)),
            )
        )
    )


def sandbox_stopped(tx, run_id, identifier):
    try:
        execution_id = UUID(str(identifier))
    except ValueError:
        return False
    command = tx.get(SandboxExecution, execution_id)
    if command is not None:
        return command.run_id == run_id and command.state == "finished"
    allocation = tx.get(SandboxAllocation, execution_id)
    return bool(
        allocation
        and not allocation.shared
        and allocation.run_id == run_id
        and allocation.state in {"retained", "released"}
    )


def tools_stopped(tx, run, *, reviewed, model_settled, now):
    """No receipt is different from a receipt confirming no dispatch."""
    unresolved = AgentAttempt.status.in_(("dispatched", "unknown", "incomplete"))
    attempts = tx.scalars(
        select(AgentAttempt)
        .join(AgentStep, AgentStep.id == AgentAttempt.step_id)
        .where(
            AgentAttempt.run_id == run.id,
            AgentStep.kind.in_(("tool", "mcp", "sandbox")),
            or_(
                unresolved,
                AgentAttempt.receipt["cleanup"].as_string() == "unconfirmed",
                AgentAttempt.receipt["awaitingCleanup"].as_boolean().is_(True),
            ),
        )
    ).all()
    confirmations = []
    late_confirmation = False
    for attempt in attempts:
        receipt = attempt.receipt
        identifier = receipt.get("sandboxExecutionId")
        if identifier:
            if not sandbox_stopped(tx, run.id, identifier):
                return False
            confirmations.append(attempt)
        elif receipt.get("cleanup") in {"confirmed", "not_started", "remote_managed"}:
            late_confirmation |= bool(receipt.get("awaitingCleanup"))
        elif not reviewed:
            return False
    # A bare Run flag (including older journals) needs a matching positive
    # receipt or a scoped operator review, even if no pending rows remain.
    if run.cleanup_status == "unconfirmed" and not (
        reviewed or confirmations or model_settled or late_confirmation
    ):
        return False
    for attempt in attempts:
        if attempt.receipt.get("awaitingCleanup"):
            attempt.receipt = {
                key: value for key, value in attempt.receipt.items() if key != "awaitingCleanup"
            }
    for attempt in confirmations:
        attempt.receipt = {**attempt.receipt, "cleanup": "confirmed"}
        if (
            run.status == "cancelling"
            and attempt.status in ("dispatched", "unknown", "incomplete")
            and not attempt.receipt.get("actionId")
        ):
            attempt.status, attempt.finished_at = "canceled", now
            attempt.error_code = "user_canceled"
    tx.flush()
    return True
