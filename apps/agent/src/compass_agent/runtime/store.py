"""Short PostgreSQL transactions for Session, Run and critical publication boundaries."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select, text
from sqlalchemy.orm import Session, object_session

from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import (
    AgentArtifact,
    AgentCommand,
    AgentMessage,
    AgentOutbox,
    AgentRun,
    AgentSession,
)
from compass_agent.runtime.private_state import PrivateState, digest
from compass_agent.runtime.public_projection import reduce_packet, stream_position
from compass_agent.schemas import (
    AgentPacket,
    AnalysisHistoryTurn,
    AnalysisRunInput,
    RunConstraints,
    RunPublicSnapshot,
    SessionSubmit,
    TrustedContext,
)

if TYPE_CHECKING:
    from compass_agent.runtime.run_scheduler import RunScheduler

TERMINAL = {"completed", "failed", "canceled"}


def now() -> datetime:
    return datetime.now(UTC)


def public_run(run: AgentRun) -> dict:
    return RunPublicSnapshot.model_validate(
        {
            "ordinal": run.ordinal,
            "version": run.version,
            "status": run.status,
            "reasonCode": run.reason_code,
            "recoveryStatus": run.recovery_status,
            "cleanupStatus": run.cleanup_status,
        }
    ).model_dump(mode="json", by_alias=True)


def message_snapshot(message: AgentMessage) -> dict:
    return {
        "messageId": str(message.id),
        "ordinal": message.ordinal,
        "role": message.role,
        "revision": message.revision,
        "status": message.status,
        "content": message.public_content,
    }


def settled_nodes(run, status):
    events = []
    for obj in run.public_view["objects"].values():
        if obj["kind"] != "execution.node" or obj["value"]["status"] not in {
            "running",
            "preparing",
            "waiting",
        }:
            continue
        value = deepcopy(obj)
        value["revision"] += 1
        value["value"].update(
            status=status,
            revision=value["revision"],
            endedAtMs=max(int(now().timestamp() * 1000), value["value"]["startedAtMs"]),
        )
        events.append({"type": "view.upsert", "payload": value})
    return events


def owner_filter(context: TrustedContext):
    if context.scope.kind != "tenant" or context.purpose != "chat":
        raise ModelError("forbidden", 403)
    return (
        AgentSession.tenant_id == context.scope.tenant_id,
        AgentSession.workspace_id == context.scope.workspace_id,
        AgentSession.owner_user_id == context.actor_user_id,
    )


class RuntimeStore:
    def __init__(self, engine, key: str):
        self.engine = engine
        self.private = PrivateState(key)
        self.ready = False
        self.scheduler: RunScheduler | None = None

    @contextmanager
    def transaction(self, *, admission=False):
        with Session(self.engine, expire_on_commit=False) as tx, tx.begin():
            if admission and self.scheduler:
                self.scheduler.admission(tx)
            yield tx

    def lock(self, tx, run_id: UUID, context: TrustedContext | None = None):
        session_id = tx.scalar(select(AgentRun.session_id).where(AgentRun.id == run_id))
        query = select(AgentSession).where(AgentSession.id == session_id)
        if context is not None:
            query = query.where(*owner_filter(context))
        session = tx.scalar(query.with_for_update())
        if session is None:
            raise ModelError("not_found", 404)
        run = tx.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
        if run is None:
            raise ModelError("not_found", 404)
        return session, run

    def read_run(self, run_id: UUID, context: TrustedContext | None = None) -> AgentRun:
        with Session(self.engine, expire_on_commit=False) as tx:
            query = select(AgentRun).join(AgentSession).where(AgentRun.id == run_id)
            if context is not None:
                query = query.where(*owner_filter(context))
            run = tx.scalar(query)
            if run is None:
                raise ModelError("not_found", 404)
            return run

    def command(self, tx, context, request_id, payload):
        if context.scope.kind != "tenant":
            raise ModelError("forbidden", 403)
        identity = [
            str(context.scope.tenant_id),
            str(context.scope.workspace_id),
            str(context.actor_user_id),
            str(request_id),
        ]
        lock_id = int(digest(identity)[:16], 16) - 2**63
        tx.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_id})
        previous = tx.scalar(
            select(AgentCommand).where(
                AgentCommand.tenant_id == context.scope.tenant_id,
                AgentCommand.workspace_id == context.scope.workspace_id,
                AgentCommand.actor_user_id == context.actor_user_id,
                AgentCommand.request_id == request_id,
            )
        )
        if previous is not None and previous.request_sha256 != digest(payload):
            raise ModelError("request_conflict", 409)
        return previous

    @staticmethod
    def record_command(tx, context, request_id, kind, payload, session_id, run_id, response):
        tx.add(
            AgentCommand(
                id=uuid4(),
                tenant_id=context.scope.tenant_id,
                workspace_id=context.scope.workspace_id,
                actor_user_id=context.actor_user_id,
                request_id=request_id,
                session_id=session_id,
                run_id=run_id,
                kind=kind,
                request_sha256=digest(payload),
                response=response,
                created_at=now(),
            )
        )

    def outbox(self, tx, session, run, events, *, operation_id=None):
        from compass_agent.runtime.public_visibility import public_event

        events = [public_event(event) for event in events]
        if self.scheduler:
            events = self.scheduler.synchronize(tx, session, run, events)
        run.version += 1
        session.version += 1
        session.updated_at = now()
        identifier = uuid4()
        timestamp = now().isoformat()
        packets = []
        for index, event in enumerate(
            [*events, {"type": "run.upsert", "payload": public_run(run)}]
        ):
            packet = {
                "packetId": str(uuid5(identifier, str(index))),
                "runId": str(run.id),
                "seq": None,
                "requestId": str(run.request_id),
                "occurredAt": timestamp,
                "event": event,
            }
            AgentPacket.model_validate(packet)
            packets.append(packet)
        payload = {"protocolVersion": 2, "packets": packets}
        box = AgentOutbox(
            id=identifier,
            run_id=run.id,
            run_version=run.version,
            request_id=run.request_id,
            operation_id=operation_id or identifier,
            operation_sha256=digest(payload),
            payload=payload,
            created_at=now(),
        )
        tx.add(box)
        return box

    def submit(self, command: SessionSubmit, context: TrustedContext, imported_history=None):
        if context.scope.kind != "tenant":
            raise ModelError("forbidden", 403)
        payload = command.model_dump(mode="json", by_alias=True)
        if command.constraints == RunConstraints():
            payload.pop("constraints")
        with self.transaction(admission=True) as tx:
            old = self.command(tx, context, command.request_id, payload)
            if old:
                return old.response
            if not self.ready:
                raise ModelError("runtime_unavailable", 503)
            if self.scheduler:
                self.scheduler.require_capacity(tx, context.scope.tenant_id)
            session = None
            if command.session_id:
                session = tx.scalar(
                    select(AgentSession)
                    .where(AgentSession.id == command.session_id, *owner_filter(context))
                    .with_for_update()
                )
                if session is None:
                    raise ModelError("not_found", 404)
            if session is None:
                session = AgentSession(
                    id=uuid4(),
                    tenant_id=context.scope.tenant_id,
                    workspace_id=context.scope.workspace_id,
                    owner_user_id=context.actor_user_id,
                    title=command.question.strip()[:40],
                    session_type="chat",
                    version=1,
                    context_start_ordinal=1,
                    created_at=now(),
                    updated_at=now(),
                )
                tx.add(session)
                tx.flush()
            last = tx.scalar(
                select(AgentRun)
                .where(AgentRun.session_id == session.id)
                .order_by(AgentRun.ordinal.desc())
                .limit(1)
            )
            if last and (
                last.status not in TERMINAL
                or last.public_view["run"]["status"] not in TERMINAL
                or tx.scalar(
                    select(AgentOutbox.id)
                    .where(AgentOutbox.run_id == last.id, AgentOutbox.delivered_at.is_(None))
                    .limit(1)
                )
            ):
                raise ModelError("session_busy", 409)
            run_id = uuid4()
            config = {
                "command": payload,
                "context": context.model_dump(mode="json"),
                "schemaVersion": 1,
            }
            if imported_history:
                config["importedHistory"] = imported_history
            run = AgentRun(
                id=run_id,
                session_id=session.id,
                request_id=command.request_id,
                ordinal=1 if last is None else last.ordinal + 1,
                status="created",
                version=1,
                projected_seq="0-0",
                recovery_status="ready",
                cleanup_status="none",
                config_snapshot=config,
                public_view={},
                created_at=now(),
                active_ms=0,
            )
            run.public_view = {"schemaVersion": 1, "run": public_run(run), "objects": {}}
            tx.add(run)
            tx.flush()
            messages = []
            for ordinal, role, content, status in [
                (1, "user", command.question, "completed"),
                (2, "assistant", "", "streaming"),
            ]:
                message = AgentMessage(
                    id=uuid5(run.id, role),
                    run_id=run.id,
                    ordinal=ordinal,
                    channel="conversation",
                    role=role,
                    status=status,
                    revision=1,
                    public_content={"text": content, "artifactIds": []},
                    created_at=now(),
                    updated_at=now(),
                )
                tx.add(message)
                messages.append({"type": "message.upsert", "payload": message_snapshot(message)})
            if self.scheduler:
                messages.append(self.scheduler.enqueue(tx, session, run, initial=True))
            self.outbox(tx, session, run, messages, operation_id=command.request_id)
            response = {
                "sessionId": str(session.id),
                "runId": str(run.id),
                "streamUrl": f"/v1/analysis/runs/{run.id}/events",
            }
            self.record_command(
                tx, context, command.request_id, "submit", payload, session.id, run.id, response
            )
            return response

    def history_command(self, run_id):
        with Session(self.engine) as tx:
            run = tx.get(AgentRun, run_id)
            assert run is not None
            session = tx.get(AgentSession, run.session_id)
            assert session is not None
            history = []
            for old in reversed(
                tx.scalars(
                    select(AgentRun)
                    .where(
                        AgentRun.session_id == session.id,
                        AgentRun.ordinal >= session.context_start_ordinal,
                        AgentRun.ordinal < run.ordinal,
                        AgentRun.status == "completed",
                    )
                    .order_by(AgentRun.ordinal.desc())
                    .limit(12)
                ).all()
            ):
                messages = tx.scalars(
                    select(AgentMessage)
                    .where(AgentMessage.run_id == old.id, AgentMessage.channel == "conversation")
                    .order_by(AgentMessage.ordinal)
                ).all()
                if (
                    len(messages) == 2
                    and messages[1].public_content
                    and messages[1].public_content["text"]
                ):
                    assert messages[0].public_content is not None
                    history.append(
                        AnalysisHistoryTurn(
                            question=messages[0].public_content["text"],
                            answer=messages[1].public_content["text"],
                        )
                    )
            data = dict(run.config_snapshot["command"])
            data.pop("sessionId", None)
            while (
                history
                and len(
                    "\n".join(
                        [data["question"], *(v for h in history for v in (h.question, h.answer))]
                    ).encode()
                )
                > 32768
            ):
                history.pop(0)
            data["history"] = (
                history
                if session.context_start_ordinal > 1
                else history or run.config_snapshot.get("importedHistory", [])
            )
            return AnalysisRunInput.model_validate(data)

    def pending(self, run_id=None):
        with Session(self.engine, expire_on_commit=False) as tx:
            query = (
                select(AgentOutbox)
                .join(AgentRun, AgentRun.id == AgentOutbox.run_id)
                .where(AgentOutbox.delivered_at.is_(None), AgentRun.recovery_status != "blocked")
            )
            if run_id:
                query = query.where(AgentOutbox.run_id == run_id)
            return tx.scalars(query.order_by(AgentOutbox.created_at, AgentOutbox.run_version)).all()

    def progress(self, run_id, epoch, events):
        with self.transaction() as tx:
            session, run = self.lock(tx, run_id)
            self.require_epoch(run, epoch)
            return self.outbox(tx, session, run, events).id

    def require_epoch(self, run, epoch):
        if (
            epoch is None
            or run.execution_epoch != epoch
            or run.status not in {"running", "cancelling"}
        ):
            raise ModelError("execution_fenced", 409)
        if self.scheduler:
            tx = object_session(run)
            if tx is None:
                with self.transaction() as tx:
                    _, current = self.lock(tx, run.id)
                    self.scheduler.require_execution(tx, current, epoch)
            else:
                self.scheduler.require_execution(tx, run, epoch)

    def claim(self, run_id, boot_id):
        if self.scheduler:
            raise ModelError("worker_required", 409)
        with self.transaction() as tx:
            session, run = self.lock(tx, run_id)
            if run.status not in {"created", "paused"} or run.recovery_status == "blocked":
                raise ModelError("resume_blocked", 409)
            if run.execution_epoch:
                raise ModelError("execution_owned", 409)
            run.execution_epoch = uuid4()
            run.owner_boot_id = boot_id
            run.status = "running"
            run.started_at = run.started_at or now()
            run.reason_code = None
            run.recovery_status = "ready"
            self.outbox(tx, session, run, [])
            return run.execution_epoch

    def project(self, run_id, entries):
        if not entries:
            return
        with self.transaction() as tx:
            _, run = self.lock(tx, run_id)
            entries = [
                (seq, row)
                for seq, row in entries
                if stream_position(seq) > stream_position(run.projected_seq)
            ]
            if not entries:
                return
            rows = tx.scalars(
                select(AgentMessage).where(
                    AgentMessage.run_id == run.id, AgentMessage.channel == "conversation"
                )
            ).all()
            messages = {str(m.id): message_snapshot(m) for m in rows}
            view = deepcopy(run.public_view)
            for seq, row in entries:
                packet = dict(row["packet"], seq=seq)
                reduce_packet(view, messages, packet)
            if (
                len(
                    __import__("json")
                    .dumps({"view": view, "messages": messages}, ensure_ascii=False)
                    .encode()
                )
                > 4 * 1024 * 1024
            ):
                raise ModelError("run_content_limit", 409)
            for message in rows:
                value = messages[str(message.id)]
                message.public_content, message.revision, message.status = (
                    value["content"],
                    value["revision"],
                    value["status"],
                )
                message.updated_at = now()
            run.public_view, run.projected_seq = view, entries[-1][0]
            for seq, row in entries:
                if row.get("outboxId") and row["batchIndex"] == row["batchSize"] - 1:
                    box = tx.get(AgentOutbox, UUID(row["outboxId"]))
                    if box is None or box.run_id != run_id:
                        raise ModelError("projection_outbox_missing", 409)
                    box.last_stream_id, box.delivered_at = seq, now()

    def finish(
        self,
        run_id,
        epoch,
        status,
        *,
        answer=None,
        reason=None,
        events=(),
        cleanup="confirmed",
        drafts=(),
    ):
        with self.transaction() as tx:
            session, run = self.lock(tx, run_id)
            self.require_epoch(run, epoch)
            if run.status == "cancelling":
                status = "canceled" if cleanup == "confirmed" else "cancelling"
            run.status, run.reason_code, run.cleanup_status = status, reason, cleanup
            run.execution_epoch = None
            if status in TERMINAL:
                run.finished_at = now()
                events = [
                    *events,
                    *settled_nodes(
                        run,
                        "completed"
                        if status == "completed"
                        else "canceled"
                        if status == "canceled"
                        else "failed",
                    ),
                ]
            if status == "completed" and drafts:
                from compass_agent.runtime.resources import draft_event

                for draft in drafts:
                    tx.add(draft)
                events = [*events, *(draft_event(draft) for draft in drafts)]
                session.session_type = "workflow"
                session.workflow_key = str(drafts[-1].id)
            assistant = tx.scalar(
                select(AgentMessage).where(
                    AgentMessage.run_id == run.id,
                    AgentMessage.role == "assistant",
                    AgentMessage.channel == "conversation",
                )
            )
            assert assistant is not None
            value = message_snapshot(assistant)
            value["revision"] += 1
            value["status"] = "completed" if status == "completed" else "incomplete"
            if answer is not None:
                value["content"] = {**value["content"], "text": answer}
            value["content"]["artifactIds"] = [
                str(v)
                for v in tx.scalars(select(AgentArtifact.id).where(AgentArtifact.run_id == run.id))
            ]
            self.outbox(tx, session, run, [*events, {"type": "message.upsert", "payload": value}])

    def record_active_time(self, run_id, epoch, duration_ms):
        with self.transaction() as tx:
            _, run = self.lock(tx, run_id)
            # The owner clears the epoch at a durable boundary before releasing its task.
            if run.execution_epoch in {None, epoch}:
                run.active_ms = max(run.active_ms, duration_ms)

    def recover_boot(self, boot_id):
        with Session(self.engine) as tx:
            ids = tx.scalars(
                select(AgentRun.id).where(AgentRun.status.in_(["running", "created", "cancelling"]))
            ).all()
        for identifier in ids:
            with self.transaction() as tx:
                session, run = self.lock(tx, identifier)
                if run.owner_boot_id == boot_id:
                    continue
                if run.recovery_status == "blocked":
                    continue
                if run.status != "cancelling":
                    run.status = "paused"
                run.execution_epoch = None
                run.recovery_status = "required"
                run.reason_code = "process_interrupted"
                self.outbox(tx, session, run, [])

    def blocked(self, run_id, reason):
        with self.transaction() as tx:
            session, run = self.lock(tx, run_id)
            if run.status not in TERMINAL:
                run.recovery_status = "blocked"
                run.reason_code = reason
                if run.status == "running":
                    run.status = "paused"
                run.execution_epoch = None
                # This recovery-only projection has no Redis successor. Message reload
                # exposes the blocked state at the last confirmed cursor.
                run.version += 1
                session.version += 1
                run.public_view = {**run.public_view, "run": public_run(run)}

    def artifact(self, run_id, artifact_id, context):
        self.read_run(run_id, context)
        with Session(self.engine, expire_on_commit=False) as tx:
            item = tx.scalar(
                select(AgentArtifact).where(
                    AgentArtifact.run_id == run_id, AgentArtifact.id == artifact_id
                )
            )
            if item is None:
                raise ModelError("not_found", 404)
            if (
                __import__("hashlib").sha256(item.content).hexdigest() != item.sha256
                or len(item.content) != item.size_bytes
            ):
                raise ModelError("artifact_corrupt", 409)
            return item
