from datetime import UTC, datetime, timedelta
from uuid import uuid4

from compass_agent.models.entities import ModelCall, ModelProvider
from compass_agent.runtime.scheduler import JobScheduler
from compass_agent.runtime.store import DurableRuns
from compass_agent.schemas import TenantScope, TrustedContext
from sqlalchemy.orm import Session


def test_usage_filters_same_tenant_other_workspace_and_unknown_tokens(engine) -> None:
    scope = TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4())
    context = TrustedContext(actor_user_id=uuid4(), scope=scope, purpose="manage")
    neighbor = context.model_copy(
        update={"scope": scope.model_copy(update={"workspace_id": uuid4()})}
    )
    assert isinstance(neighbor.scope, TenantScope)
    durable = DurableRuns(engine)
    for owner in (context, context, neighbor):
        durable.start(
            owner, run_id=uuid4(), request_id=uuid4(), question="统计样本", dispatchable=True
        )
    scheduler = JobScheduler(engine)
    assert scheduler.claim("worker", "boot") is not None

    provider_id = uuid4()
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        session.add(
            ModelProvider(
                id=provider_id,
                catalog_id="fixture",
                vendor="fixture",
                api_model="fixture",
                alias="usage-fixture",
                kind="llm",
                adapter="litellm_chat",
            )
        )
        session.flush()
        for workspace_id, usage in (
            (scope.workspace_id, {"input_tokens": 200, "output_tokens": 100}),
            (scope.workspace_id, {"input_tokens": 40, "output_tokens": None}),
            (neighbor.scope.workspace_id, {"input_tokens": 900, "output_tokens": 900}),
        ):
            session.add(
                ModelCall(
                    call_id=uuid4(),
                    provider_id=provider_id,
                    config_version=1,
                    binding_version=1,
                    requested_model="fixture",
                    purpose="chat",
                    actor_user_id=context.actor_user_id,
                    tenant_id=scope.tenant_id,
                    workspace_id=workspace_id,
                    started_at=now,
                    deadline_at=now + timedelta(seconds=1),
                    finished_at=now,
                    status="completed",
                    usage=usage,
                )
            )
    usage = durable.workspace_usage(context, 1, 100)
    assert (usage.queued, usage.occupied, usage.waiting) == (1, 1, 0)
    assert usage.first_claim_count == 1
    assert usage.first_claim_mean_wait_ms is not None
    assert usage.occupied_slot_seconds > 0
    assert (usage.model_calls, usage.known_tokens, usage.unknown_usage_calls) == (2, 300, 1)
    assert usage.estimated_cost_micros == 30
    assert durable.workspace_usage(context, 1, 0).estimated_cost_micros is None
