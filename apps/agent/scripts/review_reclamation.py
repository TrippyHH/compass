"""Offline operations only. Review one fenced Run after independently checking resource exit."""

import argparse
import json
from uuid import UUID

from compass_agent.database import get_engine
from compass_agent.runtime.deployment import require_database_revision
from compass_agent.runtime.entities import AgentRun, AgentRunJob
from compass_agent.runtime.reclamation import pending_models
from compass_agent.runtime.run_scheduler import RunScheduler, StopReview
from compass_agent.runtime.store import RuntimeStore
from compass_agent.settings import get_settings
from sqlalchemy import select


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("--run", type=UUID)
    parser.add_argument("--version", type=int)
    parser.add_argument("--confirm-stopped", action="store_true")
    parser.add_argument("--stopped-model-attempt", action="append", type=UUID, default=[])
    args = parser.parse_args()
    if args.confirm_stopped and (not args.run or not args.version):
        parser.error("Confirmation requires a specific --run and --version.")
    settings = get_settings()
    store = RuntimeStore(get_engine(), settings.compass_runtime_state_key.get_secret_value())
    scheduler = store.scheduler = RunScheduler(store, settings)
    store.distributed = True
    with store.transaction() as tx:
        require_database_revision(tx)
        query = (
            select(
                AgentRun.id,
                AgentRun.version,
                AgentRun.status,
                AgentRunJob.status.label("job"),
                AgentRun.reason_code,
                AgentRunJob.lease_expires_at,
            )
            .join(AgentRunJob, AgentRunJob.run_id == AgentRun.id)
            .where(AgentRunJob.tenant_id == args.tenant)
        )
        query = query.where(
            AgentRun.id == args.run if args.run else AgentRunJob.status == "reclaiming"
        )
        rows = [
            dict(row, pending_models=sorted(pending_models(tx, row["id"])))
            for row in tx.execute(query).mappings()
        ]
    if args.confirm_stopped:
        if not rows or not store.private.key:
            parser.error("Run or runtime state key unavailable.")
        scheduler.settle_reclaimed(
            args.run,
            review=StopReview(args.tenant, args.version, frozenset(args.stopped_model_attempt)),
        )
        with store.transaction() as tx:
            rows = tx.execute(query).mappings().all()
    print(json.dumps([dict(row) for row in rows], default=str))


if __name__ == "__main__":
    main()
