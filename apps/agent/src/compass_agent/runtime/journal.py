"""Accepted execution results and explicit recovery boundaries, independent of HTTP."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from hashlib import sha256
from time import monotonic
from uuid import UUID, uuid4, uuid5

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from compass_agent.evalops.capture import attach_queries, query_facts
from compass_agent.execution_context import BoundaryYield, execution_path, execution_scope
from compass_agent.llm.continuation import canonical
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import (
    AgentAction,
    AgentArtifact,
    AgentAttempt,
    AgentCheckpoint,
    AgentMessage,
    AgentRun,
    AgentStep,
    AgentToolBinding,
)
from compass_agent.runtime.private_state import digest
from compass_agent.runtime.store import now
from compass_agent.runtime.text_buffer import TextBuffer
from compass_agent.schemas import RUN_STREAM_LIMITS
from compass_agent.tools.contracts import PhaseCanceled, json_bytes

logger = logging.getLogger(__name__)


class RecoveryStop(BaseException):
    """Unwind resource-owning orchestration without converting a paused Run into failure."""

    def __init__(self, reason):
        self.reason = reason


def _cleanup_fields(receipt):
    """Persist resource evidence independently of the protected tool output."""
    if not isinstance(receipt, dict) or receipt.get("cleanup") not in (
        "confirmed",
        "not_started",
        "remote_managed",
        "unconfirmed",
    ):
        return {}
    fields = {"cleanup": receipt["cleanup"]}
    if receipt.get("reason_code") in (
        "sandbox_cleanup_unconfirmed",
        "sandbox_command_unconfirmed",
    ) and receipt.get("execution_id"):
        fields["sandboxExecutionId"] = receipt["execution_id"]
    return fields


def checkpoint_digest(value):
    return digest(
        {
            name: getattr(value, name)
            for name in (
                "schema_version",
                "position",
                "completed_refs",
                "message_refs",
                "tool_binding_refs",
                "artifact_refs",
                "plan_state",
                "budget_state",
                "pending_calls",
            )
        }
        | {
            "verifier": sha256(value.verifier_state).hexdigest(),
            "continuation": sha256(value.continuation_state or b"").hexdigest(),
            "boundary": str(value.boundary_outbox_id),
        }
    )


class ExecutionJournal:
    def __init__(self, store, publisher, run_id, epoch, *, access=None):
        self.store, self.publisher, self.run_id, self.epoch = store, publisher, run_id, epoch
        self.access = access
        self.counters: dict[str, int] = {}
        self.parent: ContextVar[UUID | None] = ContextVar("journal_parent", default=None)
        self.active_attempt: ContextVar[UUID | None] = ContextVar("journal_attempt", default=None)
        self._last_attempt: ContextVar[UUID | None] = ContextVar(
            "journal_last_attempt", default=None
        )
        from compass_agent.models.secrets import SecretStore

        self.model_secrets: SecretStore | None = None
        self.flush_progress: Callable[[], Awaitable[None]] | None = None
        self.pending_proposal = None
        self.approved_proposal: dict | None = None
        self.approved_proposals: list[dict] = []
        self.completed_deliveries: dict[str, int] = {}
        self.fault: Callable[[str, UUID], Awaitable[None]] | None = None
        self.text_message = None
        self.text_lock = asyncio.Lock()
        self.text_buffer: TextBuffer | None = None
        self.pending_drafts = []
        self.active_started = monotonic()
        run = store.read_run(run_id)
        self.goal_id = (run.config_snapshot.get("goal") or {}).get("goalId")
        self.accepted_at = run.created_at
        self.memory_route: tuple[str, str | None] | None = None
        self.memory_saved = False
        self.memory_has_query = False
        self.memory_goal_complete = False
        self.user_question = run.config_snapshot.get("command", {}).get("question", "")
        self.tool_selection = (run.config_snapshot.get("command", {}).get("constraints") or {}).get(
            "toolSelection"
        ) or {}
        self.tool_entries = {}
        self.default_mcp_server_ids: frozenset[UUID] = frozenset()
        self.mcp_loading_modes: dict[UUID, str] = {}
        self.discovered_tools_by_path: dict[str, list[str]] = {}
        self.deferred_universes: dict[str, dict] = {}
        self.deferred_pools: dict[str, dict] = {}
        self.tool_assembly_stats: dict[str, dict] = {}
        self.deferred_catalog_hints: dict[str, str] = {}
        self.settings = getattr(store, "settings", None)
        self.entry_plan_active = False
        self.context_binding = run.config_snapshot.get("contextRuntime")
        self.search_snapshot = run.config_snapshot.get("searchSnapshot")
        self.rebuilding = bool(run.checkpoint_no)
        self.rebuilding_search = bool(self.search_snapshot and run.checkpoint_no)
        self.rebuilt_source_digest: str | None = None
        self.rebuilt_run_source_digest: str | None = None
        self.rebuilt_allowed_digests: set[str] = set()
        self.rebuilt_capabilities_cache: dict | None = None
        self._preloaded_accepted: dict[str, tuple] = {}
        self._preloaded_attempts_by_id: dict[UUID, tuple] = {}
        self._preloaded_continuations: dict = {}
        self._preloaded_messages: dict[UUID, bytes] = {}
        if self.rebuilding:
            with Session(store.engine) as tx:
                for s_row, a_row in tx.execute(
                    select(AgentStep, AgentAttempt)
                    .join(AgentAttempt, AgentStep.accepted_attempt_id == AgentAttempt.id)
                    .where(AgentStep.run_id == run_id)
                ):
                    self._preloaded_accepted[s_row.node_key] = (
                        s_row.id,
                        s_row.kind,
                        s_row.input_sha256,
                        s_row.definition_snapshot,
                        s_row.prepared_context,
                        a_row.id,
                        a_row.output_content,
                        a_row.output_sha256,
                    )
                    self._preloaded_attempts_by_id[a_row.id] = (
                        s_row.kind,
                        s_row.accepted_attempt_id,
                        a_row.run_id,
                        a_row.output_content,
                        a_row.output_sha256,
                    )
                if run.checkpoint_no:
                    cp = tx.get(AgentCheckpoint, (run_id, run.checkpoint_no))
                    if cp and cp.continuation_state:
                        self._preloaded_continuations = store.private.open(
                            run_id, "continuations", cp.continuation_state
                        )
                for m_id, m_priv in tx.execute(
                    select(AgentMessage.id, AgentMessage.private_content).where(
                        AgentMessage.run_id == run_id,
                        AgentMessage.channel == "context",
                        AgentMessage.private_content.is_not(None),
                    )
                ):
                    if m_priv is not None:
                        self._preloaded_messages[m_id] = m_priv
        self.context_phase = "identify"
        self.context_receipts = {}
        self.context_questions = {}
        self.prompt_cache = {}
        self.capabilities: Callable[[], Awaitable[dict]] | None = None
        self.actor_context: Callable[[], Awaitable[dict[str, object]]] | None = None
        from compass_agent.context_runtime.run_facts import facts_for
        from compass_agent.schemas import TrustedContext

        self.prompt_facts = None
        self.context_date = run.created_at.date()
        if (environment := run.config_snapshot.get("promptEnvironment")) is not None:
            self.prompt_facts = facts_for(
                TrustedContext.model_validate(run.config_snapshot["context"]),
                run.created_at,
                environment,
                self.search_snapshot,
            )
            self.context_date = self.prompt_facts.local_date
        if self.search_snapshot:
            from datetime import datetime
            from zoneinfo import ZoneInfo

            self.context_date = (
                datetime.fromisoformat(self.search_snapshot["knownAt"])
                .astimezone(ZoneInfo(self.search_snapshot["timezone"]))
                .date()
            )
        self.scheduled = bool(run.config_snapshot.get("schedule"))
        self.schedule_tools = store.distributed and "budget" in run.config_snapshot
        self.active_base = run.active_ms
        # Preserve the original model request fingerprint when an older Run resumes.
        self.deepseek_thinking = run.config_snapshot.get("deepseekThinking", False)
        self.state_providers = {}
        self.context_results = None
        self.context_optimizer = None
        self.context_accounted_attempts = set()
        if (self.context_binding or {}).get("optimizationVersion") == 1:
            from compass_agent.runtime.context_results import ContextResults

            self.context_results = ContextResults(self)
            from compass_agent.context_runtime.optimizer import ContextOptimizer

            self.context_optimizer = ContextOptimizer(self)

    def business_state(self):
        return {path: provider() for path, provider in self.state_providers.items()}

    def prefetch_prompts(self, paths):
        from compass_agent.context_runtime.pipeline import exact

        missing = [path for path in paths if path not in self.prompt_cache]
        if missing:
            with Session(self.store.engine) as tx:
                self.prompt_cache.update(
                    (file.path, file) for file in exact(tx, self.context_binding, missing)
                )

    def prompt(self, path: str) -> str:
        self.prefetch_prompts((path,))
        return self.prompt_cache[path].body.rstrip("\n")

    @property
    def last_attempt(self):
        return self._last_attempt.get()

    @last_attempt.setter
    def last_attempt(self, value):
        self._last_attempt.set(value)

    def identifier(self, path):
        number = self.counters.get(path, 0) + 1
        self.counters[path] = number
        return uuid5(self.run_id, f"id:{path}:{number}")

    @staticmethod
    def binding_snapshot(tool):
        from dataclasses import asdict

        from compass_agent.tools.contracts import InProcessBinding

        binding = tool.binding
        value = (
            {"environment": "in_process", "orchestrates": binding.orchestrates}
            if isinstance(binding, InProcessBinding)
            else asdict(binding)
            if binding
            else {}
        )
        return TypeAdapter(dict).dump_python(value, mode="json")

    def catalog_declarations(self):
        with Session(self.store.engine) as tx:
            rows = tx.scalars(
                select(AgentToolBinding)
                .where(AgentToolBinding.run_id == self.run_id)
                .order_by(AgentToolBinding.created_at, AgentToolBinding.id)
            ).all()
            if not rows:
                return None
            # Preserve model-visible ordering via the original catalog traversal order.
            rows = sorted(rows, key=lambda row: int(row.binding.get("catalogOrdinal", 0)))
            return {row.alias: (row.declaration, row.binding) for row in rows}

    def freeze_catalog(self, registry, *, asset_names=None):
        from dataclasses import asdict

        asset_names = asset_names or {}
        with self.store.transaction() as tx:
            _, run = self.store.lock(tx, self.run_id)
            self.store.require_epoch(run, self.epoch)
            existing = {
                r.alias: r
                for r in tx.scalars(
                    select(AgentToolBinding).where(AgentToolBinding.run_id == run.id)
                )
            }
            if existing and set(existing) != set(registry.entries):
                raise RecoveryStop("tool_catalog_changed")
            for ordinal, (name, tool) in enumerate(registry.entries.items()):
                declaration = tool.definition.model_dump(mode="json") if tool.definition else {}
                binding, policy = self.binding_snapshot(tool), asdict(tool.policy)
                if name in asset_names:
                    binding["workflowName"] = asset_names[name]
                if name in existing:
                    row = existing[name]
                    previous = {
                        key: value for key, value in row.binding.items() if key != "catalogOrdinal"
                    }
                    if (row.declaration, previous, row.policy) != (declaration, binding, policy):
                        raise RecoveryStop("tool_catalog_changed")
                    continue
                tx.add(
                    AgentToolBinding(
                        id=uuid5(run.id, "binding:" + name),
                        run_id=run.id,
                        catalog_id=registry.catalog_id,
                        alias=name,
                        original_name=binding.get("remote_name", name),
                        source=binding.get("environment", "in_process"),
                        config_ref=binding.get("connection_id"),
                        config_revision=binding.get("revision"),
                        declaration=declaration,
                        schema_sha256=digest(declaration),
                        binding={**binding, "catalogOrdinal": ordinal},
                        policy=policy,
                        created_at=now(),
                    )
                )

    def approves(self, prepared, step_id):
        return self.approved_action(prepared, step_id) is not None

    def approved_action(self, prepared, step_id):
        proposals = self.approved_proposals + (
            [self.approved_proposal] if self.approved_proposal else []
        )
        return next(
            (
                p
                for p in proposals
                if p.get("toolName") == prepared.tool.name
                and digest(p.get("args")) == digest(prepared.args)
                and p.get("callId") == prepared.call_id
                and p.get("stepId") == str(step_id)
            ),
            None,
        )

    def artifact(self, ref, content):
        from compass_agent.runtime.resources import RuntimeResources

        RuntimeResources(self.store).artifact(self, ref, content)

    def draft(self, detail, *, step_id=None):
        from compass_agent.runtime.resources import RuntimeResources

        return RuntimeResources(self.store).offer(self, detail, step_id=step_id)

    async def text_delta(self, value):
        if (
            not value
            or self.scheduled
            or (self.store.scheduler and (self.context_binding or {}).get("answerProtocol", 1) < 3)
        ):
            return
        if (self.context_binding or {}).get("answerProtocol") == 3:
            if self.text_buffer is None:
                from compass_agent.runtime.answer_publication import append_chunk

                attempt_id = self.active_attempt.get()
                if attempt_id is None:
                    raise ModelError("execution_fenced", 409)

                async def write(operation_id, content):
                    from sqlalchemy.exc import DBAPIError

                    for retry in range(2):
                        try:
                            await asyncio.to_thread(
                                append_chunk,
                                self.store,
                                self.run_id,
                                self.epoch,
                                attempt_id,
                                operation_id,
                                content,
                            )
                            break
                        except DBAPIError as error:
                            code = getattr(error.orig, "sqlstate", "") or ""
                            if retry or not (
                                error.connection_invalidated
                                or code.startswith("08")
                                or code in {"40001", "40P01", "55P03", "57014"}
                            ):
                                raise
                            await asyncio.sleep(0.1)
                    self.publisher.notify(self.run_id)

                self.text_buffer = TextBuffer(write)
            self.text_buffer.push(value)
            return
        async with self.text_lock:
            if self.text_message is None:
                with Session(self.store.engine) as tx:
                    message = tx.scalars(
                        select(AgentMessage).where(
                            AgentMessage.run_id == self.run_id,
                            AgentMessage.channel == "conversation",
                            AgentMessage.role == "assistant",
                        )
                    ).one()
                    self.text_message = [
                        str(message.id),
                        message.revision,
                        len((message.public_content or {}).get("text", "").encode()),
                    ]
            run = await asyncio.to_thread(self.store.read_run, self.run_id)
            self.store.require_epoch(run, self.epoch)
            from compass_agent.schemas import RUN_STREAM_LIMITS

            size = self.text_message[2] + len(value.encode())
            if size > RUN_STREAM_LIMITS["answerBytes"]:
                raise ModelError("run_content_limit", 409)
            self.text_message[2] = size
            for start in range(0, len(value), 8192):
                self.text_message[1] += 1
                await self.publisher.delta(
                    self.run_id,
                    {
                        "packetId": str(uuid4()),
                        "runId": str(self.run_id),
                        "seq": None,
                        "requestId": str(run.request_id),
                        "occurredAt": now().isoformat(),
                        "event": {
                            "type": "message.delta",
                            "payload": {
                                "messageId": self.text_message[0],
                                "revision": self.text_message[1],
                                "text": value[start : start + 8192],
                            },
                        },
                    },
                )

    async def flush_text(self, *, abort=False):
        buffer = self.text_buffer
        if buffer is not None:
            try:
                await (buffer.abort() if abort else buffer.finish())
            finally:
                self.text_buffer = None

    async def publish(self):
        if (self.context_binding or {}).get("answerProtocol") == 3 and hasattr(
            self.publisher, "notify"
        ):
            self.publisher.notify(self.run_id)
        else:
            await self.publisher.flush(self.run_id)

    def workflow(self, source, args, *, parent_model_step=None):
        from compass_agent.execution_context import execution_path

        key = str(self.identifier(execution_path.get() + "/workflow"))
        with self.store.transaction() as tx:
            _, run = self.store.lock(tx, self.run_id)
            self.store.require_epoch(run, self.epoch)
            parent = self.parent.get() or (
                uuid5(run.id, "step:root/model:" + str(parent_model_step))
                if parent_model_step is not None
                else None
            )
            snapshot = {
                "source": source,
                "args": args,
                "runnerVersion": 1,
                "clock": {
                    "timeMs": int(run.created_at.timestamp() * 1000),
                    "seed": int(key.replace("-", "")[:8], 16),
                },
            }
            identifier = uuid5(run.id, "workflow:" + key)
            step = tx.get(AgentStep, identifier)
            saved = None
            if step:
                if step.definition_snapshot != snapshot:
                    raise RecoveryStop("workflow_replay_mismatch")
                if step.accepted_attempt_id:
                    attempt = tx.get(AgentAttempt, step.accepted_attempt_id)
                    if attempt is None or attempt.output_content is None:
                        raise RecoveryStop("checkpoint_corrupt")
                    saved = self.store.private.open(
                        run.id, "attempt-output", attempt.output_content
                    )
                    if digest(saved) != attempt.output_sha256:
                        raise RecoveryStop("checkpoint_corrupt")
            else:
                ordinal = (
                    tx.scalar(select(func.max(AgentStep.ordinal)).where(AgentStep.run_id == run.id))
                    or 0
                )
                tx.add(
                    AgentStep(
                        id=identifier,
                        run_id=run.id,
                        parent_step_id=parent,
                        node_key="workflow:" + key,
                        kind="workflow",
                        ordinal=ordinal + 1,
                        status="running",
                        revision=1,
                        definition_snapshot=snapshot,
                        input_sha256=digest(args),
                        created_at=now(),
                    )
                )
            calls = tx.execute(
                select(AgentStep.node_key, AgentAttempt.delivery_no)
                .join(AgentAttempt, AgentStep.accepted_attempt_id == AgentAttempt.id)
                .where(AgentStep.run_id == run.id, AgentStep.node_key.like(f"host:{key}:%"))
                .order_by(AgentAttempt.delivery_no)
            ).all()
            return {
                "key": key,
                "stepId": identifier,
                "snapshot": snapshot,
                "clock": snapshot["clock"],
                "deliveryOrder": [int(row[0].rsplit(":", 1)[1]) for row in calls],
                "saved": saved,
            }

    async def workflow_result(self, workflow, args, result, *, rejection=None):
        prepared = await asyncio.to_thread(
            self.prepare,
            "workflow",
            "workflow:" + workflow["key"],
            args,
            workflow["snapshot"],
        )
        await self.host_result(prepared, result, notify=False, rejection=rejection)

    async def subagent_begin(self, key, prompt, model_step):
        token = None
        if self.parent.get() is None:
            token = self.parent.set(uuid5(self.run_id, "step:root/model:" + str(model_step)))
        try:
            return await asyncio.to_thread(self.prepare, "subagent", key, {"prompt": prompt}, None)
        finally:
            if token is not None:
                self.parent.reset(token)

    def restore_child_observations(self, next_model_id, observations: dict[str, str]):
        """Reuse historical wire text only for key-order differences in this child's batch."""
        key = f"{execution_path.get()}/model:{next_model_id}"
        with Session(self.store.engine) as tx:
            attempt = tx.scalar(
                select(AgentAttempt)
                .join(AgentStep, AgentAttempt.step_id == AgentStep.id)
                .where(
                    AgentStep.run_id == self.run_id,
                    AgentStep.node_key == key,
                    AgentStep.kind == "model",
                )
                .order_by(AgentAttempt.number.desc())
                .limit(1)
            )
            if attempt is None:
                return observations
            saved = self.store.private.open(self.run_id, "attempt-input", attempt.input_content)
            refs = [
                UUID(ref) for ref in saved["inputMessageRefs"][-RUN_STREAM_LIMITS["toolsPerStep"] :]
            ]
            # The next child request ends with the batch's tool replies. Older
            # calls may use the same provider-generated tool call identifiers.
            rows = tx.scalars(
                select(AgentMessage).where(
                    AgentMessage.run_id == self.run_id,
                    AgentMessage.id.in_(refs),
                    AgentMessage.channel == "context",
                )
            )
            by_id = {row.id: row for row in rows}
            restored = dict(observations)
            for ref in reversed(refs):
                row = by_id.get(ref)
                if row is None:
                    raise ModelError("checkpoint_corrupt", 409)
                if row.role != "tool":
                    break
                if row.private_content is None:
                    raise ModelError("checkpoint_corrupt", 409)
                msg = self.store.private.open(self.run_id, "context-message", row.private_content)
                if uuid5(self.run_id, "context:" + digest(msg)) != ref:
                    raise ModelError("checkpoint_corrupt", 409)
                call_id = msg["tool_call_id"]
                old = msg["content"]
                if call_id not in observations or observations[call_id] == old:
                    continue
                if self._same_child_observation(old, observations[call_id]):
                    restored[call_id] = old
            return restored

    @staticmethod
    def _same_child_observation(old: str, canonical_observation: str) -> bool:
        try:
            value = json.loads(old)
            # Both checks are byte-level: disallow duplicates, alternate numeric
            # encodings and non-finite values as well as changes to any JSON value.
            return (
                json_bytes(value).decode() == old
                and canonical(value).decode() == canonical_observation
            )
        except (ValueError, RecursionError):
            return False

    async def host_begin(self, workflow, number, inputs):
        return await asyncio.to_thread(
            self.prepare, "workflow_host", f"host:{workflow}:{number}", inputs, None
        )

    async def external_event(self, key, event_type, correlation_key, payload_schema):
        """A trusted workflow boundary resumes with the accepted event payload."""
        from compass_agent.runtime.hitl import HumanDecisions

        inputs = {
            "eventType": event_type,
            "correlationKey": correlation_key,
            "schema": payload_schema,
        }
        step_id, attempt_id, saved = await asyncio.to_thread(
            self.prepare, "external_event", "external:" + key, inputs, inputs
        )
        if saved is not None:
            return saved["result"]
        decisions = HumanDecisions(self.store)
        accepted = await asyncio.to_thread(
            decisions.external_result, self.run_id, self.epoch, step_id
        )
        if accepted is None:
            await self.gate()
            await asyncio.to_thread(
                decisions.await_external,
                self.run_id,
                self.epoch,
                step_id,
                event_type,
                correlation_key,
                payload_schema,
            )
            await self.publisher.flush(self.run_id)
            raise RecoveryStop("waiting_external_event")
        await self.gate()
        await asyncio.to_thread(self.dispatched, attempt_id)
        await asyncio.to_thread(
            self.accept,
            step_id,
            attempt_id,
            {"result": accepted["payload"], "budget": {}, "continuation": None},
        )
        await self.publisher.flush(self.run_id)
        return accepted["payload"]

    async def host_result(self, prepared, value, *, notify=True, rejection=None):
        step_id, attempt_id, saved = prepared
        wrapped = {"result": value, "budget": {}, "continuation": None}
        if rejection is not None:
            wrapped["rejection"] = rejection
        if saved is not None:
            if digest(saved) != digest(wrapped):
                raise RecoveryStop("workflow_replay_mismatch")
            return
        await asyncio.to_thread(self.dispatched, attempt_id)
        await asyncio.to_thread(self.accept, step_id, attempt_id, wrapped, self.business_state())
        if self.fault and notify:
            await self.fault("host_result_committed", self.run_id)

    async def gate(self):
        if self.flush_progress:
            await self.flush_progress()
        await self.publish()
        run = await asyncio.to_thread(self.store.read_run, self.run_id)
        if run.execution_epoch != self.epoch:
            raise RecoveryStop("execution_fenced")
        if run.status == "cancelling":
            from compass_agent.tools.contracts import StopRequested

            raise StopRequested()
        if run.control_intent == "pause":
            raise RecoveryStop("user_paused")
        if self.access:
            try:
                await self.access()
            except ModelError as error:
                # An admission failure precedes physical dispatch. Carry it through tool
                # and model adapters without manufacturing an unknown external effect.
                raise RecoveryStop(error.code) from None
        self.publisher.require_owner()

    def has_step(self, key, *, accepted_only=False):
        if self.rebuilding and key in self._preloaded_accepted:
            return True
        query = select(AgentStep.id).where(
            AgentStep.run_id == self.run_id, AgentStep.node_key == key
        )
        if accepted_only:
            query = query.where(AgentStep.accepted_attempt_id.is_not(None))
        with Session(self.store.engine) as tx:
            return tx.scalar(query) is not None

    def prepare(
        self,
        kind,
        key,
        inputs,
        definition,
        *,
        frame_factory=None,
        receive_frame=None,
        frame_is_current=None,
    ):
        if self.rebuilding and key in self._preloaded_accepted:
            (
                step_id,
                _step_kind,
                in_sha,
                def_snap,
                prep_ctx,
                att_id,
                out_ctx,
                out_sha,
            ) = self._preloaded_accepted[key]
            if frame_factory is not None:
                assert receive_frame is not None
                if not prep_ctx:
                    raise ModelError("checkpoint_corrupt", 409)
                frame = self.store.private.open(self.run_id, "model-frame", prep_ctx)
                cached_inputs = frame["input"]
                receive_frame(frame, True)
                req_digest = frame.get("inputDigest") or digest(cached_inputs)
            else:
                req_digest = digest(inputs)
            if in_sha == req_digest and def_snap == (definition or {}):
                value = self.store.private.open(self.run_id, "attempt-output", out_ctx)
                if digest(value) != out_sha:
                    raise ModelError("checkpoint_corrupt", 409)
                if kind == "model" and self._preloaded_continuations:
                    value = {
                        **value,
                        "continuation": self._preloaded_continuations.get(str(att_id)),
                    }
                return step_id, att_id, value

        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, self.run_id)
            self.store.require_epoch(run, self.epoch)
            step = tx.scalar(
                select(AgentStep).where(AgentStep.run_id == run.id, AgentStep.node_key == key)
            )
            frame = None
            if frame_factory is not None:
                assert receive_frame is not None
                if step:
                    if not step.prepared_context:
                        raise ModelError("checkpoint_corrupt", 409)
                    frame = self.store.private.open(run.id, "model-frame", step.prepared_context)
                else:
                    frame = frame_factory(tx)
                inputs = frame["input"]
                receive_frame(frame, step is not None)
            request_digest = (
                frame.get("inputDigest") if frame is not None and step else None
            ) or digest(inputs)
            if step:
                if step.input_sha256 != request_digest or step.definition_snapshot != (
                    definition or {}
                ):
                    changes = []
                    if kind == "model" and step.accepted_attempt_id:
                        attempt = tx.get(AgentAttempt, step.accepted_attempt_id)
                        if attempt:
                            refs = attempt.receipt.get("inputMessageRefs", [])
                            messages = inputs.get("request", {}).get("messages", [])
                            changes = [
                                str(index + 1)
                                for index, (ref, message) in enumerate(
                                    zip(refs, messages, strict=False)
                                )
                                if ref != str(uuid5(run.id, "context:" + digest(message)))
                            ]
                            if len(refs) != len(messages):
                                changes.append("count")
                    logger.warning(
                        "analysis.checkpoint.mismatch run_id=%s step_id=%s kind=%s "
                        "input_changed=%s definition_changed=%s message_positions=%s",
                        run.id,
                        step.id,
                        kind,
                        step.input_sha256 != request_digest,
                        step.definition_snapshot != (definition or {}),
                        changes,
                    )
                    raise ModelError("workflow_replay_mismatch", 409)
                if step.accepted_attempt_id:
                    attempt = tx.get(AgentAttempt, step.accepted_attempt_id)
                    value = self.store.private.open(
                        run.id, "attempt-output", attempt.output_content
                    )
                    if digest(value) != attempt.output_sha256:
                        raise ModelError("checkpoint_corrupt", 409)
                    if kind == "model" and run.checkpoint_no:
                        checkpoint = tx.get(AgentCheckpoint, (run.id, run.checkpoint_no))
                        if checkpoint and checkpoint.continuation_state:
                            continuations = self.store.private.open(
                                run.id, "continuations", checkpoint.continuation_state
                            )
                            value = {**value, "continuation": continuations.get(str(attempt.id))}
                    return step.id, attempt.id, value
                self.rebuilding = False
                self.rebuilding_search = False
                self.rebuilt_capabilities_cache = None
                self._preloaded_accepted.clear()
                self._preloaded_attempts_by_id.clear()
                self._preloaded_messages.clear()
                attempts = tx.scalars(
                    select(AgentAttempt)
                    .where(AgentAttempt.step_id == step.id)
                    .order_by(AgentAttempt.number)
                ).all()
                if attempts and attempts[-1].status in {"dispatched", "unknown", "incomplete"}:
                    raise RecoveryStop("execution_unknown")
                if (
                    frame_is_current is not None
                    and frame is not None
                    and not frame_is_current(frame)
                ):
                    # The persisted attempt was prepared against older optional context.
                    # Preserve its private receipt and journal the replacement before dispatch.
                    if any(a.dispatched_at for a in attempts):
                        raise ModelError("context_access_changed", 403)
                    assert frame_factory is not None and receive_frame is not None
                    frame = frame_factory(tx)
                    inputs = frame["input"]
                    request_digest = digest(inputs)
                    step.prepared_context = self.store.private.seal(
                        run.id, "model-frame", {**frame, "inputDigest": request_digest}
                    )
                    step.input_sha256 = request_digest
                    if attempts and attempts[-1].status == "prepared":
                        attempts[-1].status, attempts[-1].finished_at = "canceled", now()
                    tx.flush()
                    receive_frame(frame, False)
                elif attempts and attempts[-1].status == "prepared":
                    attempts[-1].execution_epoch = self.epoch
                    return step.id, attempts[-1].id, None
                number = len(attempts) + 1
            else:
                self.rebuilding = False
                self.rebuilding_search = False
                self.rebuilt_capabilities_cache = None
                self._preloaded_accepted.clear()
                self._preloaded_attempts_by_id.clear()
                self._preloaded_messages.clear()
                step = AgentStep(
                    id=uuid5(run.id, "step:" + key),
                    run_id=run.id,
                    parent_step_id=self.parent.get(),
                    node_key=key,
                    kind=kind,
                    ordinal=(
                        tx.scalar(
                            select(func.max(AgentStep.ordinal)).where(AgentStep.run_id == run.id)
                        )
                        or 0
                    )
                    + 1,
                    status="running",
                    revision=1,
                    definition_snapshot=definition or {},
                    prepared_context=self.store.private.seal(
                        run.id, "model-frame", {**frame, "inputDigest": request_digest}
                    )
                    if frame is not None
                    else None,
                    input_sha256=request_digest,
                    created_at=now(),
                )
                tx.add(step)
                tx.flush()
                number = 1
            attempt = AgentAttempt(
                id=uuid4(),
                run_id=run.id,
                step_id=step.id,
                number=number,
                execution_epoch=self.epoch,
                status="prepared",
                input_content=self.store.private.seal(run.id, "attempt-input", inputs),
                receipt={"actionId": inputs["actionId"]}
                if kind == "tool" and inputs.get("actionId")
                else {},
                budget_receipt={},
                created_at=now(),
            )
            tx.add(attempt)
            tx.flush()
            if kind == "model":
                messages = inputs.get("request", {}).get("messages", [])
                refs = []
                ordinal = (
                    tx.scalar(
                        select(func.max(AgentMessage.ordinal)).where(AgentMessage.run_id == run.id)
                    )
                    or 0
                )
                for message in messages:
                    identifier = uuid5(run.id, "context:" + digest(message))
                    if tx.get(AgentMessage, identifier) is None:
                        ordinal += 1
                        tx.add(
                            AgentMessage(
                                id=identifier,
                                run_id=run.id,
                                step_id=step.id,
                                attempt_id=attempt.id,
                                ordinal=ordinal,
                                channel="context",
                                role=message["role"],
                                status="completed",
                                revision=1,
                                private_content=self.store.private.seal(
                                    run.id, "context-message", message
                                ),
                                created_at=now(),
                                updated_at=now(),
                            )
                        )
                    refs.append(str(identifier))
                attempt.receipt = {"inputMessageRefs": refs}
                attempt.input_content = self.store.private.seal(
                    run.id,
                    "attempt-input",
                    {
                        "requestDigest": request_digest,
                        "inputMessageRefs": refs,
                        "definition": definition or {},
                    },
                )
            return step.id, attempt.id, None

    def dispatched(self, attempt_id):
        self.publisher.require_owner()
        with self.store.transaction() as tx:
            _, run = self.store.lock(tx, self.run_id)
            self.store.require_epoch(run, self.epoch)
            if run.status != "running":
                raise ModelError("run_stopped", 409)
            attempt = tx.get(AgentAttempt, attempt_id)
            attempt.status, attempt.dispatched_at = "dispatched", now()
            if attempt.receipt.get("actionId"):
                action = tx.get(AgentAction, UUID(attempt.receipt["actionId"]))
                if action is None or action.run_id != run.id or action.state != "pending":
                    raise RecoveryStop("action_conflict")
                action.state, action.updated_at = "unknown", now()

    def bind_sandbox(self, tx, run_id, execution_id):
        """Fence a new reservation and save the command ID before remote dispatch."""
        _, run = self.store.lock(tx, self.run_id)
        self.store.require_epoch(run, self.epoch)
        if run.id != run_id or run.status != "running":
            raise ModelError("execution_fenced", 409)
        attempt_id = self.active_attempt.get()
        if attempt_id is None:
            return
        attempt = tx.get(AgentAttempt, attempt_id)
        if attempt is None or attempt.run_id != run.id or attempt.execution_epoch != self.epoch:
            raise ModelError("execution_fenced", 409)
        step = tx.get(AgentStep, attempt.step_id)
        # An enclosing workflow or batch can dispatch several independent tools.
        if step.kind == "tool" and step.definition_snapshot.get("environment") == "sandbox":
            if attempt.status != "dispatched" or attempt.receipt.get("sandboxExecutionId"):
                raise ModelError("attempt_conflict", 409)
            attempt.receipt = {**attempt.receipt, "sandboxExecutionId": str(execution_id)}

    def accept(
        self,
        step_id,
        attempt_id,
        value,
        business_state=None,
        *,
        boundary=False,
        expected_attempt_status="dispatched",
    ):
        self.publisher.require_owner()
        with self.store.transaction() as tx:
            session, run = self.store.lock(tx, self.run_id)
            return self.accept_in_transaction(
                tx,
                session,
                run,
                step_id,
                attempt_id,
                value,
                business_state=business_state,
                boundary=boundary,
                expected_attempt_status=expected_attempt_status,
            )

    def accept_in_transaction(
        self,
        tx,
        session,
        run,
        step_id,
        attempt_id,
        value,
        *,
        business_state=None,
        boundary=False,
        expected_attempt_status="dispatched",
    ):
        states = business_state or {}
        self.store.require_epoch(run, self.epoch)
        step, attempt = tx.get(AgentStep, step_id), tx.get(AgentAttempt, attempt_id)
        if self.store.distributed and self.store.scheduler:
            active_ms = self.store.scheduler.active_at_boundary(
                tx, run, boundary and step.parent_step_id is None
            )
        else:
            run.active_ms = max(
                run.active_ms, self.active_base + int((monotonic() - self.active_started) * 1000)
            )
            active_ms = run.active_ms
        if attempt.status != expected_attempt_status:
            raise ModelError("attempt_conflict", 409)
        continuations = {}
        if run.checkpoint_no:
            previous = tx.get(AgentCheckpoint, (run.id, run.checkpoint_no))
            if previous and previous.continuation_state:
                continuations = self.store.private.open(
                    run.id, "continuations", previous.continuation_state
                )
        if value.get("continuation") is not None:
            continuations[str(attempt.id)] = value["continuation"]
            value = {**value, "continuation": None}
        attach_queries(attempt)
        if step.kind == "tool":
            attempt.receipt = {**_cleanup_fields(value.get("result")), **attempt.receipt}
        attempt.output_content = self.store.private.seal(run.id, "attempt-output", value)
        attempt.output_sha256 = digest(value)
        attempt.status, attempt.finished_at = "completed", now()
        if attempt.receipt.get("actionId"):
            action = tx.get(AgentAction, UUID(attempt.receipt["actionId"]))
            if action is None or action.run_id != run.id:
                raise RecoveryStop("action_conflict")
            result = value["result"]
            action.state = (
                "unknown"
                if result.get("cleanup") == "unconfirmed"
                else "applied"
                if result.get("status") in {"ok", "empty"}
                else "denied"
            )
            action.receipt = {
                "attemptId": str(attempt.id),
                "status": result.get("status"),
                "cleanup": result.get("cleanup"),
                "outputDigest": digest(result),
            }
            action.updated_at = now()
        attempt.budget_receipt = value.get("budget", {})
        attempt.delivery_no = (
            tx.scalar(
                select(func.max(AgentAttempt.delivery_no)).where(AgentAttempt.run_id == run.id)
            )
            or 0
        ) + 1
        step.accepted_attempt_id = attempt.id
        step.status = "failed" if value.get("rejection") else "completed"
        step.finished_at = now()
        step.revision += 1
        box = self.store.outbox(tx, session, run, [])
        tx.flush()
        accepted = tx.scalars(
            select(AgentAttempt).where(
                AgentAttempt.run_id == run.id, AgentAttempt.status == "completed"
            )
        ).all()
        refs = [
            {"stepId": str(a.step_id), "attemptId": str(a.id), "outputDigest": a.output_sha256}
            for a in accepted
        ]
        position = {
            "schemaVersion": 1,
            "nextNode": "journal-replay",
            "lastStepId": str(step.id),
        }
        number = (run.checkpoint_no or 0) + 1
        private = {
            "schemaVersion": 1,
            "accepted": refs,
            "states": {path: state["verifier"] for path, state in states.items()},
        }
        checkpoint = AgentCheckpoint(
            run_id=run.id,
            number=number,
            schema_version=1,
            boundary_outbox_id=box.id,
            position=position,
            completed_refs=refs,
            message_refs=[
                str(v)
                for v in tx.scalars(
                    select(AgentMessage.id).where(
                        AgentMessage.run_id == run.id,
                        (AgentMessage.channel == "conversation")
                        | AgentMessage.attempt_id.is_not(None),
                    )
                )
            ],
            tool_binding_refs=[
                str(v)
                for v in tx.scalars(
                    select(AgentToolBinding.id).where(AgentToolBinding.run_id == run.id)
                )
            ],
            artifact_refs=[
                {"id": str(v.id), "sha256": v.sha256}
                for v in tx.scalars(select(AgentArtifact).where(AgentArtifact.run_id == run.id))
            ],
            plan_state={
                "schemaVersion": 1,
                "states": {path: state["plan"] for path, state in states.items()},
            },
            verifier_state=self.store.private.seal(run.id, "verifier", private),
            continuation_state=self.store.private.seal(run.id, "continuations", continuations),
            budget_state={
                "schemaVersion": 1,
                "activeMs": active_ms,
                "receipts": [{"attemptId": str(v.id), **v.budget_receipt} for v in accepted],
                "states": {path: state["budget"] for path, state in states.items()},
            },
            pending_calls=[
                str(v)
                for v in tx.scalars(
                    select(AgentAttempt.id).where(
                        AgentAttempt.run_id == run.id,
                        AgentAttempt.status.in_(["prepared", "dispatched", "unknown"]),
                    )
                )
            ],
            state_sha256="",
            created_at=now(),
        )
        checkpoint.state_sha256 = checkpoint_digest(checkpoint)
        tx.add(checkpoint)
        run.checkpoint_no = number
        self.last_attempt = attempt.id
        if boundary and self.store.scheduler:
            return self.store.scheduler.accepted_boundary(tx, run, step)
        return False

    def unknown(self, attempt_id, *, sandbox_execution_id=None, cleanup=None):
        with self.store.transaction() as tx:
            _, run = self.store.lock(tx, self.run_id)
            attempt = tx.get(AgentAttempt, attempt_id)
            if attempt is None or attempt.run_id != run.id or attempt.execution_epoch != self.epoch:
                return
            attach_queries(attempt)
            # A late callback cannot undo confirmation by the recovery worker.
            if attempt.status not in {"dispatched", "unknown", "incomplete"}:
                return
            if cleanup and attempt.receipt.get("cleanup") != "confirmed":
                attempt.receipt = {**attempt.receipt, "cleanup": cleanup}
            if sandbox_execution_id and not attempt.receipt.get("sandboxExecutionId"):
                attempt.receipt = {**attempt.receipt, "sandboxExecutionId": sandbox_execution_id}
            if run.execution_epoch == self.epoch and attempt.status == "dispatched":
                attempt.status, attempt.error_code = "unknown", "execution_unknown"

    def confirm_canceled_attempt(self, attempt_id, *, before_dispatch=False):
        # A fenced callback may confirm cleanup, but cannot commit output or a checkpoint.
        with self.store.transaction() as tx:
            _, run = self.store.lock(tx, self.run_id)
            if run.status != "cancelling":
                return
            attempt = tx.get(AgentAttempt, attempt_id)
            if (
                attempt is None
                or attempt.run_id != run.id
                or attempt.execution_epoch != self.epoch
                or attempt.status not in {"prepared", "dispatched", "unknown", "incomplete"}
            ):
                return
            action_id = attempt.receipt.get("actionId")
            if action_id:
                if not before_dispatch:
                    return
                action = tx.get(AgentAction, UUID(action_id))
                if action and action.run_id == run.id and action.state in {"pending", "unknown"}:
                    action.state, action.updated_at = "denied", now()
            attempt.status, attempt.finished_at = "canceled", now()
            attempt.error_code = "user_canceled"
            attempt.receipt = {
                **attempt.receipt,
                "cleanup": "not_started" if before_dispatch else "confirmed",
            }

    async def local_read(self, key, inputs, operation, *, kind="tool", yield_boundary=True):
        step, attempt, saved = await asyncio.to_thread(
            self.prepare, kind, key, inputs, {"environment": "in_process"}
        )
        if saved is not None:
            return saved["result"]
        await self.gate()
        result = await operation()
        state = self.business_state()

        def accept():
            with self.store.transaction() as tx:
                session, run = self.store.lock(tx, self.run_id)
                return self.accept_in_transaction(
                    tx,
                    session,
                    run,
                    step,
                    attempt,
                    {"result": result, "continuation": None, "budget": {}},
                    business_state=state,
                    boundary=yield_boundary,
                    expected_attempt_status="prepared",
                )

        if await asyncio.to_thread(accept):
            raise BoundaryYield()
        return result

    async def call(
        self,
        kind,
        key,
        inputs,
        operation,
        result_type,
        *,
        definition=None,
        budget=None,
        frame_factory=None,
        receive_frame=None,
        frame_is_current=None,
        revalidate=None,
        yield_boundary=True,
        settled_on_return=False,
    ):
        adapter = TypeAdapter(result_type)
        # Read accepted results before pause checks: pure reconstruction consumes no new resources.
        try:
            options = (
                {"frame_factory": frame_factory, "receive_frame": receive_frame}
                if frame_factory is not None
                else {}
            )
            if frame_is_current is not None:
                options["frame_is_current"] = frame_is_current
            step_id, attempt_id, saved = await asyncio.to_thread(
                self.prepare, kind, key, inputs, definition, **options
            )
            budget_fields = ("steps", "tokens", "cost_microusd", "attempts", "unknown_attempts")
            if saved is not None:
                if revalidate:
                    await revalidate()
                self.last_attempt = attempt_id
                already_counted = (
                    kind in {"ctx_select", "ctx_compact"}
                    and attempt_id in self.context_accounted_attempts
                )
                if budget is not None and not already_counted:
                    for name, value in saved.get("budget", {}).items():
                        setattr(budget, name, getattr(budget, name) + value)
                    # Admission can fail without spending anything. Its stop reason
                    # still determines the child delivery and must survive replay.
                    reason = saved.get("budgetStopReason")
                    if (
                        "budgetStopReason" not in saved
                        and isinstance(saved["result"], dict)
                        and saved["result"].get("error_code") == "autonomy_admission_denied"
                    ):
                        # Receipts predating stop-reason persistence retain the
                        # admission failure, but not its token/cost classification.
                        reason = "model_budget_unavailable"
                    if reason is not None:
                        budget.reason = reason
                    if kind in {"ctx_select", "ctx_compact"}:
                        self.context_accounted_attempts.add(attempt_id)
                saved = self.restore_continuation(saved["result"], saved.get("continuation"))
                return adapter.validate_json(__import__("json").dumps(saved))
            await self.gate()
            if revalidate:
                await revalidate()
            before = {name: getattr(budget, name) for name in budget_fields} if budget else {}
        except asyncio.CancelledError:
            # Only local admission and replay ran; the physical dispatch intent has
            # not been committed and operation() has never been invoked.
            raise PhaseCanceled(cleanup_confirmed=True) from None
        # The routing host only combines journaled classifiers and local metadata.
        # Its prepared attempt can be reconstructed until the final route is accepted.
        if kind != "routing_host":
            dispatch = asyncio.create_task(asyncio.to_thread(self.dispatched, attempt_id))
            try:
                await asyncio.shield(dispatch)
            except asyncio.CancelledError:
                try:
                    await dispatch
                except ModelError as error:
                    if error.code not in {"execution_fenced", "lease_lost", "run_stopped"}:
                        raise
                await asyncio.to_thread(
                    self.confirm_canceled_attempt, attempt_id, before_dispatch=True
                )
                raise PhaseCanceled(cleanup_confirmed=True) from None
        parent_token, attempt_token = self.parent.set(step_id), self.active_attempt.set(attempt_id)
        capture_token = query_facts.set((attempt_id, []) if kind == "tool" else None)
        tool_finished = False
        model_finished = False
        cleanup_fields = {}
        accepted = False
        try:
            with execution_scope(key, absolute=True):
                result = await operation()
            if kind == "model":
                await self.flush_text()
            encoded = adapter.dump_python(result, mode="json")
            model_finished = (
                kind == "model"
                and isinstance(encoded, dict)
                and encoded.get("status") == "completed"
                and not encoded.get("error_code")
            )
            if kind == "tool":
                receipt = encoded.get("receipt", encoded) if isinstance(encoded, dict) else encoded
                receipts = receipt if isinstance(receipt, list) else [receipt]
                tool_finished = settled_on_return or all(
                    isinstance(receipt, dict)
                    and receipt.get("cleanup") in {"confirmed", "not_started", "remote_managed"}
                    for receipt in receipts
                )
                cleanup_fields = _cleanup_fields(encoded)
            continuation = None
            if (
                isinstance(encoded, dict)
                and encoded.get("continuation_token")
                and self.model_secrets
            ):
                continuation = self.model_secrets.open(
                    encoded["continuation_token"], "tool_continuation", ttl=900
                )
                encoded["continuation_token"] = None
            encoded = {
                "result": encoded,
                "continuation": continuation,
                "budget": {name: getattr(budget, name) - old for name, old in before.items()},
                **({"budgetStopReason": budget.reason} if budget is not None else {}),
            }
            yielded = await asyncio.to_thread(
                self.accept,
                step_id,
                attempt_id,
                encoded,
                self.business_state(),
                boundary=yield_boundary,
                **({"expected_attempt_status": "prepared"} if kind == "routing_host" else {}),
            )
            accepted = True
            self.last_attempt = attempt_id
            if kind in {"ctx_select", "ctx_compact"} and budget is not None:
                self.context_accounted_attempts.add(attempt_id)
            await self.publish()
            if yielded:
                if self.flush_progress:
                    await self.flush_progress()
                raise BoundaryYield()
            return result
        except BaseException as error:
            if kind == "model":
                try:
                    await self.flush_text(abort=True)
                except Exception as writer_error:
                    # Preserve cancellation/lease semantics while observing the writer failure.
                    logger.warning(
                        "runtime.text_writer_interrupted run_id=%s reason=%s",
                        self.run_id,
                        writer_error.code
                        if isinstance(writer_error, ModelError)
                        else type(writer_error).__name__,
                    )
            if tool_finished or (
                kind == "tool" and isinstance(error, PhaseCanceled) and error.cleanup_confirmed
            ):
                await asyncio.to_thread(self.confirm_canceled_attempt, attempt_id)
            if not accepted:
                await asyncio.shield(
                    asyncio.to_thread(
                        self.unknown,
                        attempt_id,
                        sandbox_execution_id=cleanup_fields.get("sandboxExecutionId"),
                        cleanup=cleanup_fields.get("cleanup"),
                    )
                )
            if type(error) is asyncio.CancelledError and (model_finished or tool_finished):
                raise PhaseCanceled(cleanup_confirmed=True) from None
            raise
        finally:
            try:
                if kind == "model":
                    await self.flush_text(abort=True)
            finally:
                query_facts.reset(capture_token)
                self.parent.reset(parent_token)
                self.active_attempt.reset(attempt_token)

    def validate_checkpoint(self):
        with Session(self.store.engine) as tx:
            run = tx.get(AgentRun, self.run_id)
            assert run is not None
            unknown = tx.scalar(
                select(AgentAttempt.id)
                .join(AgentStep, AgentStep.id == AgentAttempt.step_id)
                .where(
                    AgentAttempt.run_id == run.id,
                    AgentAttempt.status.in_(["dispatched", "unknown", "incomplete"]),
                    AgentStep.kind != "workflow_host",
                )
                .limit(1)
            )
            if unknown:
                raise ModelError("execution_unknown", 409)
            if run.checkpoint_no is None:
                return
            checkpoint = tx.get(AgentCheckpoint, (run.id, run.checkpoint_no))
            if (
                checkpoint is None
                or checkpoint.schema_version != 1
                or checkpoint.state_sha256 != checkpoint_digest(checkpoint)
            ):
                raise ModelError("checkpoint_invalid", 409)
            self.store.private.open(run.id, "verifier", checkpoint.verifier_state)
            if checkpoint.continuation_state:
                self.store.private.open(run.id, "continuations", checkpoint.continuation_state)
            for identifier in checkpoint.message_refs:
                message = tx.get(AgentMessage, UUID(identifier))
                if message is None or message.run_id != run.id:
                    raise ModelError("checkpoint_invalid", 409)
                if message.private_content and message.attempt_id is not None:
                    self.store.private.open(run.id, "context-message", message.private_content)
            for identifier in checkpoint.tool_binding_refs:
                binding = tx.get(AgentToolBinding, UUID(identifier))
                if (
                    binding is None
                    or binding.run_id != run.id
                    or digest(binding.declaration) != binding.schema_sha256
                ):
                    raise ModelError("checkpoint_invalid", 409)
            for ref in checkpoint.artifact_refs:
                artifact = tx.get(AgentArtifact, UUID(ref["id"]))
                if (
                    artifact is None
                    or artifact.run_id != run.id
                    or sha256(artifact.content).hexdigest() != ref["sha256"]
                ):
                    raise ModelError("checkpoint_invalid", 409)
            for ref in checkpoint.completed_refs:
                attempt = tx.get(AgentAttempt, UUID(ref["attemptId"]))
                if (
                    attempt is None
                    or attempt.run_id != run.id
                    or attempt.output_sha256 != ref["outputDigest"]
                ):
                    raise ModelError("checkpoint_invalid", 409)
                value = self.store.private.open(run.id, "attempt-output", attempt.output_content)
                if digest(value) != ref["outputDigest"]:
                    raise ModelError("checkpoint_corrupt", 409)

    def restore_continuation(self, value, continuation):
        if continuation is not None:
            if self.model_secrets is None:
                raise ModelError("runtime_state_invalid", 409)
            value = dict(value)
            value["continuation_token"] = self.model_secrets.seal("tool_continuation", continuation)
        return value
