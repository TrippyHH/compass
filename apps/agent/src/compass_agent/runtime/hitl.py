"""Versioned human decisions and generic execution receipts."""

from datetime import timedelta
from uuid import UUID, uuid4, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import (
    AgentAction,
    AgentStep,
    AgentWait,
)
from compass_agent.runtime.private_state import digest
from compass_agent.runtime.store import now, settled_nodes
from compass_agent.schemas import PublicApproval, WaitView


def action_id(wait):
    if wait.kind == "reconciliation" and wait.expectation.get("actionId"):
        return UUID(wait.expectation["actionId"])
    return uuid5(wait.id, f"action:{wait.proposal_revision}")


def _clock_reached(clock, expires_at):
    """兼容 PostgreSQL datetime 与 SQLite 测试时钟字符串的等待过期比较。"""
    if expires_at is None:
        return False
    if isinstance(clock, str):
        from datetime import datetime

        clock = datetime.fromisoformat(clock)
    if clock.tzinfo is not None and expires_at.tzinfo is None:
        clock = clock.replace(tzinfo=None)
    elif clock.tzinfo is None and expires_at.tzinfo is not None:
        expires_at = expires_at.replace(tzinfo=None)
    return clock >= expires_at


def approval_event(wait, *, reason=None, semantic_payload_override=None):
    proposal = wait.public_proposal or {}
    semantic_kind = proposal.get("semanticKind")
    semantic_payload = (
        semantic_payload_override
        if semantic_payload_override is not None
        else proposal.get("semanticPayload")
    )
    value = PublicApproval(
        waitId=str(wait.id),
        proposalId=str(wait.proposal_id),
        proposalRevision=wait.proposal_revision,
        proposalDigest=wait.proposal_sha256,
        actionId=str(action_id(wait)),
        kind=wait.kind,
        status=wait.status,
        summary=proposal["summary"],
        expiresAt=wait.expires_at.isoformat() if wait.expires_at else None,
        decisionId=str(wait.decision_id) if wait.decision_id else None,
        reasonCode=reason,
        semanticKind=semantic_kind,
        semanticPayload=semantic_payload,
    )
    return {
        "type": "view.upsert",
        "payload": {
            "objectId": str(wait.id),
            "revision": 1 if wait.status == "pending" else 2,
            "kind": "approval",
            "value": value.model_dump(mode="json", by_alias=True),
        },
    }


class HumanDecisions:
    def __init__(self, store):
        self.store = store

    def wait(self, run_id, epoch, result, private_proposal=None):
        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, run_id)
            clock = tx.scalar(select(func.clock_timestamp()))
            self.store.require_epoch(run, epoch)
            if run.status == "cancelling":
                raise ModelError("run_stopped", 409)
            proposal = result.proposal.model_dump(mode="json", by_alias=True)
            # 若私有提案中携带语义等待扩展字段，将其公开视图结构安全透传至 public_proposal
            if isinstance(private_proposal, dict) and private_proposal.get("semanticKind"):
                proposal = {
                    **proposal,
                    "semanticKind": private_proposal["semanticKind"],
                    "semanticPayload": private_proposal.get("semanticPayload"),
                }
            node_key = f"{result.node_key}:{result.proposal.proposal_id}"
            step = tx.scalar(
                select(AgentStep).where(AgentStep.run_id == run.id, AgentStep.node_key == node_key)
            )
            if step is None:
                step = AgentStep(
                    id=uuid5(run.id, node_key),
                    run_id=run.id,
                    node_key=node_key,
                    kind="control",
                    ordinal=(
                        tx.scalar(
                            select(func.max(AgentStep.ordinal)).where(AgentStep.run_id == run.id)
                        )
                        or 0
                    )
                    + 1,
                    status="waiting",
                    revision=1,
                    definition_snapshot={"continuation": result.continuation},
                    input_sha256=digest(proposal),
                    created_at=now(),
                )
                tx.add(step)
                tx.flush()
            if run.checkpoint_no is None:
                raise ModelError("checkpoint_missing", 409)
            wait = AgentWait(
                id=UUID(result.wait_id),
                run_id=run.id,
                step_id=step.id,
                checkpoint_no=run.checkpoint_no,
                kind="approval",
                proposal_id=UUID(result.proposal.proposal_id),
                proposal_revision=1,
                proposal_sha256=digest(proposal),
                public_proposal=proposal,
                private_proposal=self.store.private.seal(
                    run.id,
                    "proposal",
                    private_proposal or proposal,
                ),
                expectation={
                    "continuation": result.continuation,
                    "owner": str(session.owner_user_id),
                },
                status="pending",
                created_at=clock,
                expires_at=clock + timedelta(minutes=15),
            )
            tx.add(wait)
            run.status, run.execution_epoch, run.cleanup_status = "waiting", None, "confirmed"
            self.store.outbox(tx, session, run, [approval_event(wait)])

    def is_schedule_approval(self, wait):
        if wait.kind != "approval" or not wait.private_proposal:
            return False
        snapshot = self.store.private.open(wait.run_id, "proposal", wait.private_proposal)
        return snapshot.get("kind") == "schedule_owner"

    def is_semantic_wait(self, wait):
        """判断等待项是否属于第 22 课语义口径选择/草稿/修订所有者确认。"""
        if wait.kind != "approval":
            return False
        if isinstance(wait.public_proposal, dict) and wait.public_proposal.get("semanticKind"):
            return True
        if wait.private_proposal:
            snapshot = self.store.private.open(wait.run_id, "proposal", wait.private_proposal)
            return bool(snapshot.get("semanticKind"))
        return False

    def assert_confirmation_scope(self, session, wait, context):
        if self.is_schedule_approval(wait):
            if session.owner_user_id != context.actor_user_id or session.deleted_at:
                raise ModelError("not_found", 404)
            return "schedule"
        if self.is_semantic_wait(wait):
            if session.owner_user_id != context.actor_user_id or session.deleted_at:
                raise ModelError("not_found", 404)
            return "semantic"
        return False

    def read_private_wait(self, run_id, wait_id, context):
        """只读解封指定语义等待项的私有载荷与归属会话 ID，供实时刷新选项与决策校验。"""
        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, run_id, context)
            wait = tx.get(AgentWait, wait_id)
            if wait is None or wait.run_id != run.id:
                raise ModelError("not_found", 404)
            snapshot = (
                self.store.private.open(wait.run_id, "proposal", wait.private_proposal)
                if wait.private_proposal
                else {}
            )
            return session.id, str(action_id(wait)), wait.status, snapshot

    def preflight_semantic_decision(self, run_id, command, context):
        """调用外部 Web 语义写接口前的前置 CAS、摘要、幂等与过期校验。

        - 若命令或 decision_id 已幂等处理，直接返回缓存回执，绝不重复写 Web；
        - 若等待已过期，原子关闭等待并记录命令回执返回，杜绝过期请求在 Web 留下幽灵草稿；
        - 校验通过时返回 `(None, session_id, action_id_str, private_snapshot)`。
        """
        payload = {
            "kind": "decision",
            "runId": str(run_id),
            **command.model_dump(mode="json", by_alias=True),
        }
        with self.store.transaction(admission=True) as tx:
            old = self.store.command(tx, context, command.request_id, payload)
            session, run = self.store.lock(tx, run_id, context)
            if context.scope.kind != "tenant" or (session.tenant_id, session.workspace_id) != (
                context.scope.tenant_id,
                context.scope.workspace_id,
            ):
                raise ModelError("not_found", 404)
            if old:
                return old.response, None, None, None
            wait = tx.scalar(
                select(AgentWait)
                .where(AgentWait.id == command.wait_id, AgentWait.run_id == run_id)
                .with_for_update()
            )
            if wait is None:
                raise ModelError("not_found", 404)
            self.assert_confirmation_scope(session, wait, context)
            if (wait.proposal_id, wait.proposal_revision, wait.proposal_sha256) != (
                command.proposal_id,
                command.proposal_revision,
                command.proposal_digest,
            ):
                raise ModelError("proposal_conflict", 409)
            if wait.decision_id == command.decision_id:
                if wait.decider_user_id != context.actor_user_id or wait.status != (
                    "approved" if command.decision == "approve" else "rejected"
                ):
                    raise ModelError("decision_conflict", 409)
                receipt = wait.expectation.get("decisionReceipt") or {
                    "runId": str(run.id),
                    "sessionId": str(session.id),
                    "version": run.version,
                    "status": run.status,
                    "code": None,
                }
                return receipt, None, None, None
            if run.version != command.expected_version:
                raise ModelError("version_conflict", 409)
            if run.status != "waiting" or wait.status != "pending" or wait.kind != "approval":
                raise ModelError("decision_conflict", 409)
            clock = tx.scalar(select(func.clock_timestamp()))
            if _clock_reached(clock, wait.expires_at):
                self.close_wait(tx, session, run, wait, "expired", "approval_expired")
                receipt = {
                    "runId": str(run.id),
                    "sessionId": str(session.id),
                    "version": run.version,
                    "status": run.status,
                    "code": "approval_expired",
                }
                wait.expectation = {**wait.expectation, "decisionReceipt": receipt}
                self.store.record_command(
                    tx,
                    context,
                    command.request_id,
                    "decision",
                    payload,
                    session.id,
                    run.id,
                    receipt,
                )
                return receipt, None, None, None
            snapshot = (
                self.store.private.open(wait.run_id, "proposal", wait.private_proposal)
                if wait.private_proposal
                else {}
            )
            return None, session.id, str(action_id(wait)), snapshot

    def authorization_kind(self, run_id, wait_id, context):
        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, run_id)
            if context.scope.kind != "tenant" or (session.tenant_id, session.workspace_id) != (
                context.scope.tenant_id,
                context.scope.workspace_id,
            ):
                raise ModelError("not_found", 404)
            wait = tx.get(AgentWait, wait_id)
            if wait is None or wait.run_id != run.id:
                raise ModelError("not_found", 404)
            return self.assert_confirmation_scope(session, wait, context)

    def get(self, run_id, wait_id, context, *, may_approve=False):
        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, run_id, None if may_approve else context)
            if context.scope.kind != "tenant" or (session.tenant_id, session.workspace_id) != (
                context.scope.tenant_id,
                context.scope.workspace_id,
            ):
                raise ModelError("not_found", 404)
            wait = tx.get(AgentWait, wait_id)
            if wait is None or wait.run_id != run_id:
                raise ModelError("not_found", 404)
            self.assert_confirmation_scope(session, wait, context)
            actions = []
            if wait.status == "pending" and (
                wait.expires_at is None
                or wait.expires_at > tx.scalar(select(func.clock_timestamp()))
            ):
                if wait.kind == "approval":
                    if may_approve:
                        actions.append("approve")
                    if session.owner_user_id == context.actor_user_id:
                        actions.append("reject")
                elif (
                    wait.kind == "reconciliation" and session.owner_user_id == context.actor_user_id
                ):
                    actions.append("reconcile")
            return WaitView.model_validate(
                {
                    **approval_event(wait)["payload"]["value"],
                    "runVersion": run.version,
                    "allowedActions": actions,
                }
            )

    def close_wait(self, tx, session, run, wait, status, reason):
        wait.status, wait.decided_at = status, now()
        step = tx.get(AgentStep, wait.step_id)
        step.status, step.finished_at = "canceled", now()
        run.status, run.finished_at, run.execution_epoch = "completed", now(), None
        run.reason_code, run.cleanup_status = reason, "confirmed"
        from compass_agent.runtime.entities import AgentMessage
        from compass_agent.runtime.store import message_snapshot

        assistant = tx.scalar(
            select(AgentMessage).where(
                AgentMessage.run_id == run.id,
                AgentMessage.channel == "conversation",
                AgentMessage.role == "assistant",
            )
        )
        message = message_snapshot(assistant)
        message["revision"] += 1
        message["status"] = "completed"
        message["content"] = {
            **message["content"],
            "text": wait.public_proposal["summary"]
            + ("\n\n已拒绝本次动作。" if status == "rejected" else "\n\n确认已过期，动作未执行。"),
        }
        self.store.outbox(
            tx,
            session,
            run,
            [
                approval_event(wait, reason=reason),
                {"type": "message.upsert", "payload": message},
                *settled_nodes(run, "canceled"),
            ],
        )

    def decide(
        self,
        run_id,
        command,
        context,
        *,
        may_approve,
        boot_id=None,
        semantic_decision=None,
    ):
        if command.decision == "approve" and not may_approve:
            raise ModelError("forbidden", 403)
        payload = {
            "kind": "decision",
            "runId": str(run_id),
            **command.model_dump(mode="json", by_alias=True),
        }
        with self.store.transaction(admission=True) as tx:
            old = self.store.command(tx, context, command.request_id, payload)
            session, run = self.store.lock(tx, run_id, None if may_approve else context)
            if context.scope.kind != "tenant" or (session.tenant_id, session.workspace_id) != (
                context.scope.tenant_id,
                context.scope.workspace_id,
            ):
                raise ModelError("not_found", 404)
            if old:
                return old.response
            wait = tx.scalar(
                select(AgentWait)
                .where(AgentWait.id == command.wait_id, AgentWait.run_id == run_id)
                .with_for_update()
            )
            if wait is None:
                raise ModelError("not_found", 404)
            self.assert_confirmation_scope(session, wait, context)
            if (wait.proposal_id, wait.proposal_revision, wait.proposal_sha256) != (
                command.proposal_id,
                command.proposal_revision,
                command.proposal_digest,
            ):
                raise ModelError("proposal_conflict", 409)
            if wait.decision_id == command.decision_id:
                if wait.decider_user_id != context.actor_user_id or wait.status != (
                    "approved" if command.decision == "approve" else "rejected"
                ):
                    raise ModelError("decision_conflict", 409)
                return wait.expectation.get("decisionReceipt") or {
                    "runId": str(run.id),
                    "sessionId": str(session.id),
                    "version": run.version,
                    "status": run.status,
                    "code": None,
                }
            if run.version != command.expected_version:
                raise ModelError("version_conflict", 409)
            if run.status != "waiting" or wait.status != "pending" or wait.kind != "approval":
                raise ModelError("decision_conflict", 409)
            clock = tx.scalar(select(func.clock_timestamp()))
            expired = _clock_reached(clock, wait.expires_at)
            if expired:
                self.close_wait(tx, session, run, wait, "expired", "approval_expired")
            elif command.decision == "reject":
                wait.decision_id, wait.decider_user_id = command.decision_id, context.actor_user_id
                self.close_wait(tx, session, run, wait, "rejected", "approval_rejected")
            else:
                wait.status, wait.decision_id, wait.decider_user_id, wait.decided_at = (
                    "approved",
                    command.decision_id,
                    context.actor_user_id,
                    now(),
                )
                gate = tx.get(AgentStep, wait.step_id)
                gate.status, gate.finished_at = "completed", now()
                gate.revision += 1
                is_semantic = self.is_semantic_wait(wait)
                if is_semantic and semantic_decision is not None:
                    # 将用户已核验的语义决定随私有提案一并密封，供原 Run 恢复执行时幂等消费
                    opened = (
                        self.store.private.open(run.id, "proposal", wait.private_proposal)
                        if wait.private_proposal
                        else {}
                    )
                    wait.private_proposal = self.store.private.seal(
                        run.id,
                        "proposal",
                        {**opened, "semanticDecision": semantic_decision},
                    )
                tx.add(
                    AgentAction(
                        id=action_id(wait),
                        run_id=run.id,
                        wait_id=wait.id,
                        step_id=wait.step_id,
                        proposal_sha256=wait.proposal_sha256,
                        state="applied" if is_semantic else "pending",
                        receipt=semantic_decision if is_semantic else None,
                        created_at=now(),
                        updated_at=now(),
                    )
                )
                run.status, run.execution_epoch, run.recovery_status = "running", uuid4(), "ready"
                run.owner_boot_id = boot_id or run.owner_boot_id
                run.reason_code = "approval_accepted"
                events = [approval_event(wait)]
                if self.store.scheduler:
                    events.append(self.store.scheduler.enqueue(tx, session, run))
                self.store.outbox(tx, session, run, events)
            receipt = {
                "runId": str(run.id),
                "sessionId": str(session.id),
                "version": run.version,
                "status": run.status,
                "code": "approval_expired" if expired else None,
            }
            wait.expectation = {**wait.expectation, "decisionReceipt": receipt}
            self.store.record_command(
                tx, context, command.request_id, "decision", payload, session.id, run.id, receipt
            )
            return receipt

    def expire(self):
        with Session(self.store.engine) as tx:
            ids = tx.scalars(
                select(AgentWait.id)
                .where(
                    AgentWait.status == "pending",
                    AgentWait.kind == "approval",
                    AgentWait.expires_at <= func.clock_timestamp(),
                )
                .limit(100)
            ).all()
        changed = []
        for identifier in ids:
            with self.store.transaction() as tx:
                wait = tx.get(AgentWait, identifier)
                session, run = self.store.lock(tx, wait.run_id)
                tx.refresh(wait)
                if (
                    run.status == "waiting"
                    and wait.status == "pending"
                    and wait.expires_at <= tx.scalar(select(func.clock_timestamp()))
                ):
                    self.close_wait(tx, session, run, wait, "expired", "approval_expired")
                    changed.append(run.id)
        return changed

    def approved(self, run_id):
        with Session(self.store.engine, expire_on_commit=False) as tx:
            action = tx.scalar(
                select(AgentAction)
                .where(AgentAction.run_id == run_id)
                .order_by(AgentAction.created_at.desc())
                .limit(1)
            )
            if action is None:
                return None
            wait = tx.get(AgentWait, action.wait_id)
            assert wait is not None
            return action, wait

    def approvals(self, run_id):
        with Session(self.store.engine, expire_on_commit=False) as tx:
            return tx.scalars(
                select(AgentWait)
                .where(
                    AgentWait.run_id == run_id,
                    AgentWait.kind == "approval",
                    AgentWait.status == "approved",
                )
                .order_by(AgentWait.created_at)
            ).all()

    def require_reconciliation(self, run_id):
        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, run_id)
            action = tx.scalar(
                select(AgentAction)
                .where(AgentAction.run_id == run_id, AgentAction.state.in_(["pending", "unknown"]))
                .order_by(AgentAction.created_at.desc())
                .limit(1)
            )
            if action is None or run.checkpoint_no is None:
                return
            if tx.scalar(
                select(AgentWait.id).where(
                    AgentWait.run_id == run_id, AgentWait.status == "pending"
                )
            ):
                return
            original = tx.get(AgentWait, action.wait_id)
            assert original is not None
            action.state = "unknown"
            wait = AgentWait(
                id=uuid4(),
                run_id=run_id,
                step_id=action.step_id,
                checkpoint_no=run.checkpoint_no,
                kind="reconciliation",
                proposal_id=original.proposal_id,
                proposal_revision=original.proposal_revision,
                proposal_sha256=original.proposal_sha256,
                public_proposal={"summary": "上次执行结果待核对。"},
                private_proposal=original.private_proposal,
                expectation={"actionId": str(action.id), "continuation": "reconciliation"},
                status="pending",
                created_at=now(),
                expires_at=None,
            )
            tx.add(wait)
            if run.status != "cancelling":
                run.status = "waiting"
            run.recovery_status, run.cleanup_status, run.reason_code = (
                "required",
                "unconfirmed",
                "execution_unknown",
            )
            self.store.outbox(tx, session, run, [approval_event(wait)])

    def await_external(self, run_id, epoch, step_id, event_type, correlation_key, payload_schema):
        """Trusted workflow port: the expected event and schema are frozen by server code."""
        from jsonschema import Draft202012Validator

        Draft202012Validator.check_schema(payload_schema)
        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, run_id)
            self.store.require_epoch(run, epoch)
            if run.checkpoint_no is None:
                raise ModelError("checkpoint_missing", 409)
            step = tx.get(AgentStep, step_id)
            if step is None or step.run_id != run_id:
                raise ModelError("not_found", 404)
            identifier = uuid4()
            expectation = {
                "eventType": event_type,
                "correlationKey": correlation_key,
                "schema": payload_schema,
                "continuation": "external_event",
            }
            wait = AgentWait(
                id=identifier,
                run_id=run_id,
                step_id=step_id,
                checkpoint_no=run.checkpoint_no,
                kind="external_event",
                proposal_id=identifier,
                proposal_revision=1,
                proposal_sha256=digest(expectation),
                public_proposal={"summary": "等待外部事件确认。"},
                private_proposal=self.store.private.seal(run_id, "proposal", expectation),
                expectation=expectation,
                status="pending",
                created_at=now(),
                expires_at=now() + timedelta(days=1),
            )
            tx.add(wait)
            step.status = "waiting"
            run.status, run.execution_epoch, run.cleanup_status = "waiting", None, "confirmed"
            self.store.outbox(tx, session, run, [approval_event(wait)])
            return wait.id

    def external_event(self, run_id, event, *, boot_id):
        from jsonschema import Draft202012Validator

        from compass_agent.schemas import TrustedContext

        payload = {
            "kind": "external_event",
            "runId": str(run_id),
            **event.model_dump(mode="json", by_alias=True),
        }
        with self.store.transaction(admission=True) as tx:
            session, run = self.store.lock(tx, run_id)
            context = TrustedContext.model_validate(run.config_snapshot["context"])
            previous = self.store.command(tx, context, event.event_id, payload)
            if previous:
                return previous.response
            wait = tx.get(AgentWait, event.wait_id)
            if wait is None or wait.run_id != run_id or wait.kind != "external_event":
                raise ModelError("not_found", 404)
            if wait.status != "pending" or run.status != "waiting":
                raise ModelError("event_conflict", 409)
            expected = wait.expectation
            if (event.event_type, event.correlation_key) != (
                expected["eventType"],
                expected["correlationKey"],
            ):
                raise ModelError("event_mismatch", 409)
            if not Draft202012Validator(expected["schema"]).is_valid(event.payload):
                raise ModelError("validation_failed", 422)
            wait.status, wait.decision_id = "approved", event.event_id
            wait.decider_user_id, wait.decided_at = session.owner_user_id, now()
            wait.private_proposal = self.store.private.seal(run_id, "proposal", {"event": payload})
            run.status, run.execution_epoch, run.owner_boot_id = "running", uuid4(), boot_id
            run.reason_code, run.recovery_status = "external_event_accepted", "ready"
            events = [approval_event(wait)]
            if self.store.scheduler:
                events.append(self.store.scheduler.enqueue(tx, session, run))
            self.store.outbox(tx, session, run, events)
            result = {
                "runId": str(run_id),
                "sessionId": str(session.id),
                "version": run.version,
                "status": run.status,
                "code": None,
            }
            self.store.record_command(
                tx, context, event.event_id, "external_event", payload, session.id, run_id, result
            )
            return result

    def external_result(self, run_id, epoch, step_id):
        with self.store.transaction() as tx:
            _, run = self.store.lock(tx, run_id)
            self.store.require_epoch(run, epoch)
            wait = tx.scalar(
                select(AgentWait).where(
                    AgentWait.run_id == run_id,
                    AgentWait.step_id == step_id,
                    AgentWait.kind == "external_event",
                    AgentWait.status == "approved",
                )
            )
            if wait is None:
                return None
            return self.store.private.open(run_id, "proposal", wait.private_proposal)["event"]

    def reconcile(self, run_id, command, context):
        payload = {
            "kind": "reconcile",
            "runId": str(run_id),
            **command.model_dump(mode="json", by_alias=True),
        }
        with self.store.transaction(admission=True) as tx:
            previous = self.store.command(tx, context, command.request_id, payload)
            session, run = self.store.lock(tx, run_id, context)
            if previous:
                return previous.response
            wait, action = (
                tx.get(AgentWait, command.wait_id),
                tx.get(AgentAction, command.action_id),
            )
            if (
                wait is None
                or action is None
                or wait.run_id != run_id
                or action.run_id != run_id
                or wait.proposal_sha256 != action.proposal_sha256
            ):
                raise ModelError("not_found", 404)
            if run.version != command.expected_version:
                raise ModelError("version_conflict", 409)
            if run.status not in {"waiting", "paused", "cancelling"}:
                raise ModelError("state_conflict", 409)
            code = "effect_unconfirmed"
            if action.receipt is not None and action.state == "applied":
                action.state, action.updated_at = "applied", now()
                if run.status != "cancelling":
                    run.status, run.reason_code, run.recovery_status = (
                        "paused",
                        "effect_confirmed",
                        "ready",
                    )
                code = "effect_confirmed"
                if wait.kind == "reconciliation" and wait.status == "pending":
                    wait.status, wait.decided_at = "canceled", now()
            events = []
            if self.store.scheduler and code == "effect_confirmed" and run.status != "cancelling":
                events.append(self.store.scheduler.enqueue(tx, session, run))
            self.store.outbox(tx, session, run, events)
            result = {
                "runId": str(run.id),
                "sessionId": str(session.id),
                "version": run.version,
                "status": run.status,
                "code": code,
            }
            self.store.record_command(
                tx, context, command.request_id, "reconcile", payload, session.id, run.id, result
            )
            return result
