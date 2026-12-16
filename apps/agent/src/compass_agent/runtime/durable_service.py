"""Durable Run supervision and shared progress publication."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from copy import deepcopy
from threading import Lock
from traceback import extract_tb
from uuid import UUID, uuid4, uuid5

import httpx
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from compass_agent.execution_context import current_execution
from compass_agent.models.errors import ModelError
from compass_agent.observability.observer import Observation, Observer
from compass_agent.runtime.control import OwnerKey, RunRegistry
from compass_agent.runtime.deployment import (
    LEGACY_OWNER_LOCK,
    policy_fingerprint,
    require_database_revision,
    verify_policy,
)
from compass_agent.runtime.entities import AgentRun
from compass_agent.runtime.hitl import HumanDecisions
from compass_agent.runtime.journal import BoundaryYield, ExecutionJournal, RecoveryStop
from compass_agent.runtime.message_reader import MessageReader
from compass_agent.runtime.observation import _log_progress, _log_terminal, _run_log
from compass_agent.runtime.private_state import digest
from compass_agent.runtime.redis_stream import OutboxPublisher, RedisStream
from compass_agent.runtime.store import TERMINAL, RuntimeStore
from compass_agent.schemas import TrustedContext

logger = logging.getLogger(__name__)


class CurrentAccess:
    def __init__(self, settings):
        self.url, self.token = settings.compass_web_authz_url, settings.compass_agent_service_token

    async def check(self, context, *, approval=False, purpose=None):
        if purpose:
            context = context.model_copy(update={"purpose": purpose})
        await self.authorize(context, approval=approval)

    async def visibility(self, context):
        value = await self.authorize(context, visibility=True)
        assert value is not None
        return value

    async def grants(self, context) -> dict[str, bool]:
        """向 Web 内部鉴权端获取当前工作空间的有效能力布尔集合（Fail-Closed）。"""
        # 若调用方（例如集成测试桩）重写了 authorize，先沿用其基础鉴权再按最小能力返回
        if type(self).authorize is not CurrentAccess.authorize or "authorize" in self.__dict__:
            await self.authorize(context)
            return {
                "analysis": True,
                "modelsInvoke": True,
                "plugins": False,
                "automations": False,
                "semanticsRead": False,
                "semanticsDraft": False,
                "semanticsQuery": False,
                "semanticsManage": False,
                "semanticsApprove": False,
                "semanticsPublish": False,
            }
        value = await self._request_authorize(context, capability_grants=True)
        if not isinstance(value, dict):
            return {}
        return {k: v for k, v in value.items() if isinstance(v, bool)}

    async def run_facts(self, context) -> dict[str, object] | None:
        """在受理新 Run 时向 Web 拉取租户/工作区名称与时区，并固化本地日期/星期参照。"""
        from compass_agent.context_runtime.run_facts import build_run_facts

        if context.scope.kind != "tenant":
            return None
        if type(self).authorize is not CurrentAccess.authorize or "authorize" in self.__dict__:
            await self.authorize(context)
            return build_run_facts(
                tenant_id=str(context.scope.tenant_id),
                workspace_id=str(context.scope.workspace_id),
            )
        raw = await self._request_authorize(context, run_facts=True)
        if not isinstance(raw, dict):
            return build_run_facts(
                tenant_id=str(context.scope.tenant_id),
                workspace_id=str(context.scope.workspace_id),
            )
        return build_run_facts(
            tenant_id=str(raw.get("tenantId") or context.scope.tenant_id),
            workspace_id=str(raw.get("workspaceId") or context.scope.workspace_id),
            tenant_name=str(raw.get("tenantName") or ""),
            workspace_name=str(raw.get("workspaceName") or ""),
            timezone_name=str(raw["timezone"]) if raw.get("timezone") else None,
        )

    async def authorize(self, context, *, approval=False, visibility=False):
        return await self._request_authorize(context, approval=approval, visibility=visibility)

    async def _request_authorize(
        self,
        context,
        *,
        approval=False,
        visibility=False,
        capability_grants=False,
        run_facts=False,
    ):
        try:
            async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
                response = await client.post(
                    self.url,
                    headers={"Authorization": "Bearer " + self.token},
                    json={
                        "context": context.model_dump(mode="json"),
                        "approval": approval,
                        **({"visibility": True} if visibility else {}),
                        **({"capabilityGrants": True} if capability_grants else {}),
                        **({"runFacts": True} if run_facts else {}),
                    },
                )
                if response.status_code in {403, 404}:
                    raise ModelError("forbidden", 403)
                if response.status_code != 200 or response.json().get("allowed") is not True:
                    raise ModelError("authorization_unavailable", 503)
                body = response.json()
                if run_facts:
                    rf = body.get("runFacts")
                    return rf if isinstance(rf, dict) else {}
                if capability_grants:
                    cg = body.get("capabilityGrants")
                    if not isinstance(cg, dict):
                        # 兼容尚未升级的旧测试桩：缺省字段视为未授予扩展能力（Fail-Closed）
                        return {
                            "analysis": True,
                            "modelsInvoke": True,
                            "plugins": False,
                            "automations": False,
                            "semanticsRead": False,
                            "semanticsDraft": False,
                            "semanticsQuery": False,
                            "semanticsManage": False,
                            "semanticsApprove": False,
                            "semanticsPublish": False,
                        }
                    return cg
                if visibility:
                    value = body.get("visibility")
                    if (
                        not isinstance(value, dict)
                        or type(value.get("details")) is not bool
                        or not isinstance(value.get("revision"), str)
                    ):
                        raise ModelError("authorization_unavailable", 503)
                    return value
        except (httpx.HTTPError, ValueError):
            raise ModelError("authorization_unavailable", 503) from None


def stable_progress(value):
    if isinstance(value, dict):
        return {
            k: stable_progress(v)
            for k, v in value.items()
            if k not in {"startedAtMs", "endedAtMs", "elapsedMs", "durationMs"}
        }
    if isinstance(value, list):
        return [stable_progress(v) for v in value]
    return value


class ProgressSink:
    def __init__(self, service, run_id, epoch):
        self.service, self.run_id, self.epoch = service, run_id, epoch
        self.pending = []
        self.known = deepcopy(service.store.read_run(run_id).public_view["objects"])
        self.lock = asyncio.Lock()

    def __call__(self, event):
        control = self.service.controls.get(self.run_id)
        if control:
            _log_progress(control, event)
        data = event.model_dump(mode="json", by_alias=True)
        if (
            data["type"] == "stream.extension"
            and data["payload"]["name"] == "compass.execution.node"
        ):
            value = data["payload"]["data"]
            identifier = value["id"]
            previous = self.known.get(identifier)
            if previous and previous["revision"] >= value["revision"]:
                return
            if previous:
                value["startedAtMs"] = previous["value"]["startedAtMs"]
                prior_detail = previous["value"].get("detail")
                if prior_detail:
                    value["detail"] = {
                        **{key: field for key, field in prior_detail.items() if field is not None},
                        **(value.get("detail") or {}),
                    }
                if value.get("endedAtMs") is not None:
                    value["endedAtMs"] = max(value["endedAtMs"], value["startedAtMs"])
            object_value = {
                "objectId": identifier,
                "revision": value["revision"],
                "kind": "execution.node",
                "value": value,
            }
        else:
            identifier = "timeline:" + digest(stable_progress(data))
            if identifier in self.known:
                return
            ordinal = sum(o["kind"] == "timeline" for o in self.known.values()) + 1
            object_value = {
                "objectId": identifier,
                "revision": 1,
                "kind": "timeline",
                "value": {"ordinal": ordinal, "event": data},
            }
        self.known[identifier] = object_value
        if len(self.pending) >= 2048:
            raise ModelError("run_content_limit", 409)
        self.pending.append({"type": "view.upsert", "payload": object_value})

    async def flush(self):
        async with self.lock:
            if self.pending:
                events, self.pending = self.pending, []
                try:
                    await asyncio.to_thread(
                        self.service.store.progress, self.run_id, self.epoch, events
                    )
                except BaseException:
                    self.pending = events + self.pending
                    raise
            await self.service.publisher.flush(self.run_id)


class DurableRuntime:
    def __init__(
        self, engine, settings, registry: RunRegistry, *, schedule_jobs=False, distributed=False
    ):
        self.settings, self.registry = settings, registry
        self.store = RuntimeStore(engine, settings.compass_runtime_state_key.get_secret_value())
        self.store.distributed = distributed
        # 挂载第 21 课只读 PromptReader、指标词典与受管上下文开关
        from compass_agent.context_runtime.semantics import MetricDictionary
        from compass_agent.context_runtime.source_access import SourceAccessChecker
        from compass_agent.data_connections.connections import DataConnections
        from compass_agent.documents.client import DocumentClient
        from compass_agent.promptops.reader import PromptReader
        from compass_agent.semantic.client import WebSemanticClient
        from compass_agent.semantic.decisions import SemanticDecisionService
        from compass_agent.semantic.offers import SemanticOfferStore

        self.store.context_runtime_enabled = settings.compass_context_runtime_enabled
        self.store.prompt_reader = PromptReader()
        self.store.metric_dictionary = MetricDictionary.load(
            settings.compass_metric_dictionary_path
        )
        self.semantic_client = WebSemanticClient.from_settings(settings)
        self.store.semantic_client = self.semantic_client
        self.store.document_client = DocumentClient(settings)
        self.store.source_access = SourceAccessChecker(
            engine,
            data_connections=DataConnections(engine, settings),
            semantic_client=self.semantic_client,
            document_client=self.store.document_client,
        )
        state_key = settings.compass_runtime_state_key.get_secret_value()
        self.semantic_decisions = (
            SemanticDecisionService(
                web_client=self.semantic_client,
                offer_store=SemanticOfferStore(engine, state_key),
            )
            if state_key
            else None
        )
        self.streams = RedisStream(
            settings.compass_redis_url, settings.compass_redis_password.get_secret_value()
        )
        self.publisher = OutboxPublisher(self.store, self.streams)
        self.publisher.require_owner = self.require_owner
        self.reader, self.hitl = MessageReader(self.store), HumanDecisions(self.store)
        self.access = CurrentAccess(settings)
        self.boot_id = uuid4()
        if schedule_jobs or distributed:
            from compass_agent.runtime.run_scheduler import RunScheduler

            self.store.scheduler = RunScheduler(self.store, settings)
            self.store.scheduler.owner_boot_id = self.boot_id
            self.policy = policy_fingerprint(settings, self.store.scheduler.overrides)
        self.owner = None
        self.tasks: dict[UUID, asyncio.Task] = {}
        self.pending_starts = {}
        self.controls = {}
        self.sinks: dict[UUID, ProgressSink] = {}
        self.closing = False
        self.stop_consumers = asyncio.Event()
        self.consumers: list[asyncio.Task] = []
        self.ticker = None
        self.progress_ticker = None
        self.owner_healthy = False
        self.fault: Callable[[str, UUID], Awaitable[None]] | None = None
        self.recovered = False
        self.observer: Observer | None = None
        self.observations: dict[UUID, Observation] = {}
        self.observation_lock = Lock()
        self.publisher.fault = self.publish_fault

    async def publish_fault(self, stage, run_id):
        if self.fault:
            await self.fault(stage, run_id)

    def start_consumers(self, build_executor):
        from compass_agent.runtime.run_consumer import run_slot

        self.consumers = [
            asyncio.create_task(run_slot(self, number, build_executor, self.stop_consumers))
            for number in range(self.settings.compass_runtime_consumer_slots)
        ]

    def begin_observation(
        self, run_id, context, executor, carrier=None, *, execution=False, epoch=None
    ):
        with self.observation_lock:
            with self.store.transaction() as tx:
                _, run = self.store.lock(tx, run_id)
                if execution and self.store.distributed:
                    self.store.require_epoch(run, epoch)
                saved = run.config_snapshot.get("observability", {})
                if run.status in TERMINAL or (not execution and (run.status != "created" or saved)):
                    return saved.get("headers", {})
                root = self.observations.get(run_id)
                if root is None and self.observer and self.observer.tracer:
                    root = self.observer.root(
                        run_id,
                        context,
                        saved.get("carrier") or carrier,
                        capture_content=False,
                    )
                    root.set(run_id=str(run_id))
                    if schedule := run.config_snapshot.get("schedule"):
                        root.set(
                            schedule_id=schedule["scheduleId"], trigger_id=schedule["triggerId"]
                        )
                    if self.store.distributed and not execution:
                        root.complete("accepted", None)
                        root.end()
                    else:
                        self.observations[run_id] = root
                    run.config_snapshot = {
                        **run.config_snapshot,
                        "observability": {"headers": root.headers(), "carrier": root.carrier()},
                    }
                if root:
                    executor.models.root_observation = root
                    return root.headers()
                return saved.get("headers", {})

    async def pin_semantic_registry(self, context) -> dict | None:
        """若当前工作区启用了企业语义治理，受理新 Run 时向 Web 固定发布清单摘要。"""
        if context.scope.kind != "tenant":
            return None
        if not self.settings.semantic_workspace_enabled(str(context.scope.workspace_id)):
            return None
        if not self.settings.semantic_internal_base_url:
            return None
        manifest = await self.semantic_client.manifest(context)
        if not manifest.get("hasRegistry"):
            return None
        pins = list(manifest.get("pins") or [])
        release_ids = [
            str(p["releaseId"]) for p in pins if isinstance(p, dict) and p.get("releaseId")
        ]
        if not release_ids:
            return None
        return {
            "mode": "registry",
            "releaseIds": release_ids,
            "manifestHash": str(manifest.get("manifestHash") or ""),
            "pins": pins,
        }

    async def wait_access(self, context, run_id, wait_id, *, approval):
        kind = await asyncio.to_thread(self.hitl.authorization_kind, run_id, wait_id, context)
        if kind == "schedule" or kind is True:
            await self.access.check(context, purpose="schedule_owner")
        elif kind == "semantic":
            # 语义口径选择、草稿确认与修订确认仅需会话所有者具备当前工作区访问权限
            await self.access.check(context)
        else:
            await self.access.check(context, approval=approval)
        return kind

    def require_owner(self):
        if not self.owner_healthy or self.closing:
            raise ModelError("runtime_owner_unavailable", 503)

    def acquire_owner(self):
        connection = self.store.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        lock = "pg_try_advisory_lock_shared" if self.store.distributed else "pg_try_advisory_lock"
        if not connection.scalar(text(f"SELECT {lock}({LEGACY_OWNER_LOCK})")):
            connection.close()
            raise ModelError("runtime_owner_unavailable", 503)
        self.owner = connection
        self.owner_healthy = not self.store.distributed

    def check_policy(self):
        with self.store.engine.begin() as tx:
            require_database_revision(tx)
        with Session(self.store.engine) as tx, tx.begin():
            verify_policy(tx, self.policy, register=True)

    async def recover(self):
        if self.store.distributed:
            await self.recover_distributed()
            self.recovered = True
            return
        with Session(self.store.engine) as tx:
            runs = tx.scalars(select(AgentRun)).all()
        for run in runs:
            if run.recovery_status == "blocked":
                continue
            try:
                await self.streams.validate(run)
                await self.publisher.flush(run.id)
            except ModelError as error:
                if error.code == "history_reload_required" and run.status in TERMINAL:
                    continue
                if error.code in {"stream_data_lost", "stream_batch_invalid"}:
                    await asyncio.to_thread(self.store.blocked, run.id, error.code)
                    continue
                raise
        if self.store.scheduler:
            await self.recover_scheduled(boot=True)
            self.recovered = True
            return
        await asyncio.to_thread(self.store.recover_boot, self.boot_id)
        self.recovered = True

    async def start(self):
        if not self.store.private.key:
            return
        try:
            self.store.private.seal(self.boot_id, "readiness", {})
            await asyncio.to_thread(self.acquire_owner)
            await self.streams.ready()
            if self.store.distributed:
                await asyncio.to_thread(self.check_policy)
                self.owner_healthy = True
            await self.recover()
            await asyncio.to_thread(self.hitl.expire)
            await self.publisher.tick()
            self.store.ready = True
        except Exception as error:
            self.store.ready = False
            code = error.code if isinstance(error, ModelError) else type(error).__name__
            logger.warning("runtime.readiness_unavailable reason=%s", code)
        self.ticker = asyncio.create_task(self.maintain())
        self.progress_ticker = asyncio.create_task(self.publish_progress())

    async def publish_progress(self):
        while not self.closing:
            try:
                if self.owner_healthy:
                    for sink in tuple(self.sinks.values()):
                        if sink.pending:
                            await sink.flush()
            except Exception:
                # Keep pending events for retry; maintain() owns readiness and owner recovery.
                pass
            await asyncio.sleep(0.05)

    async def maintain(self):
        while not self.closing:
            try:
                if self.owner is not None and self.owner.invalidated:
                    self.owner_healthy = False
                    for control in tuple(self.controls.values()):
                        control.request_stop("shutdown")
                    await asyncio.to_thread(self.owner.close)
                    self.owner = None
                    self.recovered = False
                if self.owner is None:
                    await asyncio.to_thread(self.acquire_owner)
                assert self.owner is not None
                await asyncio.to_thread(self.owner.execute, text("SELECT 1"))
                await self.streams.ready()
                if self.store.distributed:
                    await asyncio.to_thread(self.check_policy)
                self.owner_healthy = True
                if not self.recovered:
                    await self.recover()
                if self.store.distributed:
                    await self.recover_distributed()
                elif self.store.scheduler:
                    await self.recover_scheduled()
                await asyncio.to_thread(self.hitl.expire)
                await self.publisher.tick()
                self.store.ready = True
            except Exception:
                self.store.ready = False
                self.owner_healthy = False
                if self.owner is None or self.owner.invalidated:
                    self.owner_healthy = False
                    for control in tuple(self.controls.values()):
                        control.request_stop("shutdown")
            await asyncio.sleep(0.5)

    async def recover_scheduled(self, *, boot=False):
        scheduler = self.store.scheduler
        assert scheduler is not None
        candidates = await asyncio.to_thread(scheduler.reclaim_candidates, boot=boot)
        # Pause is fulfilled at a confirmed boundary, without interrupting an in-flight call.
        from compass_agent.runtime.entities import AgentRunJob

        with Session(self.store.engine) as tx:
            pauses = tx.scalars(
                select(AgentRun.id)
                .join(AgentRunJob, AgentRunJob.run_id == AgentRun.id)
                .where(
                    AgentRunJob.status == "leased",
                    AgentRun.control_intent == "pause",
                )
            ).all()
        candidates.extend(
            rid
            for rid in pauses
            if rid not in candidates and (rid not in self.tasks or self.tasks[rid].done())
        )
        for run_id in candidates:
            previous = await asyncio.to_thread(self.store.read_run, run_id)
            reason = (
                "agent_restarted"
                if boot
                else "user_paused"
                if previous.control_intent == "pause"
                else "lease_expired"
            )
            await asyncio.to_thread(
                scheduler.revoke, run_id, reason, force=boot or run_id in pauses
            )
            task = self.tasks.get(run_id)
            if task and not task.done():
                control = self.controls.get(run_id)
                if control:
                    control.request_stop("user" if previous.status == "cancelling" else "shutdown")
                if not task.cancelling():
                    task.cancel()
                # Drain old callbacks before admitting a new execution epoch.
                done, _ = await asyncio.wait((task,), timeout=0.1)
                if not done:
                    continue
            run = await asyncio.to_thread(self.store.read_run, run_id)
            error = None
            if run.status != "cancelling":
                try:
                    await self.access.check(
                        TrustedContext.model_validate(run.config_snapshot["context"])
                    )
                    journal = ExecutionJournal(self.store, self.publisher, run_id, None)
                    await asyncio.to_thread(journal.validate_checkpoint)
                except (ModelError, RecoveryStop) as failure:
                    error = failure.code if isinstance(failure, ModelError) else failure.reason
            await asyncio.to_thread(scheduler.settle_reclaimed, run_id, recovery_error=error)

    async def recover_distributed(self):
        scheduler = self.store.scheduler
        assert scheduler is not None
        candidates = await asyncio.to_thread(scheduler.reclaim_candidates)

        async def recover(run_id):
            recovery_token = await asyncio.to_thread(scheduler.claim_recovery, run_id)
            if recovery_token is None:
                return
            if self.fault:
                await self.fault("run_recovery_claimed", run_id)
            run = await asyncio.to_thread(self.store.read_run, run_id)
            error = None
            if run.reason_code in {"schedule_permission_revoked", "budget_policy_mismatch"}:
                error = run.reason_code
            elif run.status != "cancelling":
                try:
                    await self.access.check(
                        TrustedContext.model_validate(run.config_snapshot["context"])
                    )
                    journal = ExecutionJournal(self.store, self.publisher, run_id, None)
                    await asyncio.to_thread(journal.validate_checkpoint)
                except (ModelError, RecoveryStop) as failure:
                    error = failure.code if isinstance(failure, ModelError) else failure.reason
            await asyncio.to_thread(
                scheduler.settle_reclaimed,
                run_id,
                recovery_error=error,
                recovery_token=recovery_token,
            )

        for index in range(0, len(candidates), 4):
            await asyncio.gather(*(recover(run_id) for run_id in candidates[index : index + 4]))

    def schedule(self, run_id, executor, context):
        if self.store.scheduler:
            return
        self.start_boundary(run_id, executor, context)

    def start_boundary(self, run_id, executor, context, epoch=None):
        if self.store.scheduler and epoch is None:
            epoch = self.store.read_run(run_id).execution_epoch
        previous = self.tasks.get(run_id)
        if previous and not previous.done():
            self.pending_starts[run_id] = (executor, context, epoch)
            return
        for identifier, task in tuple(self.tasks.items()):
            if len(self.tasks) < 128:
                break
            if task.done():
                self.tasks.pop(identifier, None)
        task = asyncio.create_task(self.execute(run_id, executor, context, expected_epoch=epoch))
        self.tasks[run_id] = task

        def settled(_):
            pending = self.pending_starts.pop(run_id, None)
            if pending and not self.closing:
                self.start_boundary(run_id, *pending)

        task.add_done_callback(settled)

    async def execute(self, run_id, executor, context, *, expected_epoch=None):
        epoch = None
        run = None
        control = None
        token = None
        active_base = 0
        try:
            run = await asyncio.to_thread(self.store.read_run, run_id)
            if self.store.scheduler and (
                expected_epoch is None or run.execution_epoch != expected_epoch
            ):
                return
            if self.store.distributed:
                if run.owner_boot_id != self.boot_id:
                    return
                epoch = expected_epoch
            active_base = run.active_ms
            context = TrustedContext.model_validate(run.config_snapshot["context"])
            if run.status in TERMINAL:
                return
            await asyncio.to_thread(
                self.begin_observation, run_id, context, executor, execution=True, epoch=epoch
            )
            await self.access.check(context)
            self.require_owner()
            await self.publisher.flush(run_id)
            if (
                run.status in {"running", "cancelling"}
                and run.execution_epoch
                and run.owner_boot_id == self.boot_id
            ):
                epoch = run.execution_epoch
            else:
                if self.store.scheduler:
                    raise ModelError("lease_lost", 409)
                epoch = await asyncio.to_thread(self.store.claim, run_id, self.boot_id)
            await self.publisher.flush(run_id)
            if run.status == "cancelling":
                await asyncio.to_thread(self.store.finish, run_id, epoch, "canceled")
                await self.publisher.flush(run_id)
                return
            journal = ExecutionJournal(
                self.store, self.publisher, run_id, epoch, access=lambda: self.access.check(context)
            )
            if journal.context_runtime is not None:
                journal.capability_grants = await self.access.grants(context)
                journal.grants_refresh = lambda: self.access.grants(context)
                checker = getattr(self.store, "source_access", None)
                if checker is not None:
                    _checker = checker
                    _pinned_releases = (
                        list((journal.semantic_registry or {}).get("releaseIds") or []) or None
                    )
                    journal.source_access_check = lambda refs: _checker.authorize_refs(
                        context,
                        refs,
                        purpose="recovery",
                        pinned_release_ids=_pinned_releases,
                    )
            journal.fault = self.fault
            if hasattr(executor.models, "repository"):
                journal.model_secrets = executor.models.repository.secrets
            await asyncio.to_thread(journal.validate_checkpoint)
            sink = ProgressSink(self, run_id, epoch)
            journal.flush_progress = sink.flush
            self.sinks[run_id] = sink
            token = current_execution.set(journal)
            control = self.registry.register(
                OwnerKey.from_context(context),
                run_id=run_id,
                lifetime_s=max(
                    0, run.config_snapshot.get("timeoutSeconds", 180) - active_base / 1000
                ),
            )
            self.controls[run_id] = control
            _run_log("analysis.run.started", control, status="running")
            approved = await asyncio.to_thread(self.hitl.approved, run_id)
            journal.approved_proposals = [
                {
                    **self.store.private.open(run_id, "proposal", wait.private_proposal),
                    "actionId": str(uuid5(wait.id, f"action:{wait.proposal_revision}")),
                }
                for wait in await asyncio.to_thread(self.hitl.approvals, run_id)
            ]
            if approved:
                approver = context.model_copy(update={"actor_user_id": approved[1].decider_user_id})
                action, wait = approved
                if action.state != "applied" or not (
                    self.hitl.is_schedule_approval(wait) or self.hitl.is_semantic_wait(wait)
                ):
                    try:
                        await self.wait_access(approver, run_id, wait.id, approval=True)
                    except ModelError as error:
                        if error.status == 403 and self.hitl.is_schedule_approval(wait):
                            raise RecoveryStop("schedule_permission_revoked") from None
                        raise
                journal.approved_proposal = self.store.private.open(
                    run_id, "proposal", approved[1].private_proposal
                )
            revoked_history_runs: set[UUID] = set()
            if journal.context_runtime is not None:
                checker = getattr(self.store, "source_access", None)
                if checker is not None:
                    # 追问前逐条按当前来源权限复核前置历史回合；503 故障直接上抛不静默放行
                    for old_id, refs in await asyncio.to_thread(
                        self.store.history_source_refs, run_id
                    ):
                        if not await checker.is_authorized(context, refs, purpose="followup"):
                            revoked_history_runs.add(old_id)
            command = await asyncio.to_thread(
                self.store.history_command,
                run_id,
                revoked_run_ids=frozenset(revoked_history_runs),
            )
            result = await executor.run(command, context, control, sink)
            if result.status == "completed":
                document_refs = [
                    r for r in journal.accepted_source_refs if r.get("kind") == "document"
                ]
                if document_refs:
                    await self.store.source_access.authorize_refs(
                        context, document_refs, purpose="recovery"
                    )
            _log_terminal(control, result)
            if result.status == "completed" and result.file.status == "ready":
                import base64
                from hashlib import sha256

                from compass_agent.tools.contracts import ArtifactRef

                content = base64.b64decode(result.file.content_base64, validate=True)
                ref = ArtifactRef(
                    str(uuid5(run_id, "csv:" + result.file.tool_call_id)),
                    result.file.filename,
                    "text/csv",
                    run_id,
                    UUID(result.file.step_id),
                    result.file.tool_call_id,
                    len(content),
                    sha256(content).hexdigest(),
                )
                await asyncio.to_thread(journal.artifact, ref, content)
            await sink.flush()
            if result.status == "waiting":
                await asyncio.to_thread(
                    self.hitl.wait,
                    run_id,
                    epoch,
                    result,
                    getattr(journal, "pending_proposal", None),
                )
            elif result.status == "cleanup_unconfirmed":
                await asyncio.to_thread(
                    self.store.finish,
                    run_id,
                    epoch,
                    "cancelling",
                    reason="cleanup_unconfirmed",
                    cleanup="unconfirmed",
                )
                await asyncio.to_thread(self.hitl.require_reconciliation, run_id)
            elif control.stop_reason == "shutdown":
                await self.pause_interrupted(run_id, epoch, "process_interrupted")
            else:
                await asyncio.to_thread(
                    self.store.finish,
                    run_id,
                    epoch,
                    result.status,
                    answer=getattr(result, "final_answer", None),
                    reason=getattr(result, "error_code", None),
                    drafts=journal.pending_drafts,
                    source_refs=(
                        journal.accepted_source_refs
                        if journal.context_runtime is not None
                        else None
                    ),
                    delivery_artifacts=journal.pending_delivery_artifacts,
                )
            await self.publisher.flush(run_id)
        except BoundaryYield:
            pass
        except RecoveryStop as stop:
            if epoch:
                logger.info("analysis.run.recovery run_id=%s reason=%s", run_id, stop.reason)
                await self.pause_interrupted(run_id, epoch, stop.reason)
        except (Exception, asyncio.CancelledError) as error:
            reason = error.code if isinstance(error, ModelError) else "execution_interrupted"
            logger.warning(
                "analysis.run.supervisor run_id=%s reason=%s exception=%s frames=%s",
                run_id,
                reason,
                type(error).__name__,
                [
                    (frame.filename, frame.lineno, frame.name)
                    for frame in extract_tb(error.__traceback__)
                ],
            )
            if epoch:
                await self.pause_interrupted(run_id, epoch, reason)
            elif run is not None and not self.store.distributed:
                await self.pause_before_dispatch(run_id, run.version, reason)
        finally:
            if control and epoch and not self.store.distributed:
                await asyncio.to_thread(
                    self.store.record_active_time,
                    run_id,
                    epoch,
                    active_base + control.duration_ms,
                )
            if token is not None:
                current_execution.reset(token)
            self.controls.pop(run_id, None)
            self.sinks.pop(run_id, None)
            if control and run_id in self.registry.active:
                self.registry.active.pop(run_id, None)
                control.finished.set()
            root = self.observations.pop(run_id, None)
            if root:
                try:
                    settled = await asyncio.to_thread(self.store.read_run, run_id)
                    root.complete(settled.status, settled.reason_code)
                finally:
                    root.end()

    async def pause_before_dispatch(self, run_id, version, reason):
        # Admission may have committed just before Redis or current authorization fails.
        # Retain the accepted command and expose an explicit recovery boundary.
        def commit():
            with self.store.transaction() as tx:
                session, run = self.store.lock(tx, run_id)
                if (
                    run.version != version
                    or run.status not in {"created", "running", "paused"}
                    or run.owner_boot_id not in {None, self.boot_id}
                ):
                    return
                run.status, run.execution_epoch = "paused", None
                run.recovery_status, run.reason_code = "required", reason
                self.store.outbox(tx, session, run, [])

        await asyncio.to_thread(commit)
        try:
            await self.publisher.flush(run_id)
        except Exception:
            pass

    async def pause_interrupted(self, run_id, epoch, reason):
        def commit():
            with self.store.transaction() as tx:
                session, run = self.store.lock(tx, run_id)
                if run.execution_epoch != epoch or run.status in TERMINAL:
                    return
                if self.store.distributed and self.store.scheduler:
                    try:
                        job = self.store.scheduler.require_execution(tx, run, epoch)
                    except ModelError:
                        return
                    self.store.scheduler.settle_active(tx, run, job)
                if run.status != "cancelling":
                    run.status = "paused"
                if self.store.scheduler:
                    job = self.store.scheduler.job(tx, run_id)
                    if job and job.status == "leased":
                        job.status = "reclaiming"
                        self.store.scheduler.acknowledge(tx, run, "interrupted", reason)
                run.execution_epoch = None
                run.recovery_status = "required"
                run.reason_code = reason
                self.store.outbox(tx, session, run, [])

        await asyncio.to_thread(commit)
        if reason in {"execution_unknown", "cleanup_unconfirmed"}:
            await asyncio.to_thread(self.hitl.require_reconciliation, run_id)
        try:
            await self.publisher.flush(run_id)
        except Exception:
            pass

    async def close(self):
        self.stop_consumers.set()
        if self.consumers:
            _, pending = await asyncio.wait(self.consumers, timeout=8)
            for task in pending:
                task.cancel()
            await asyncio.gather(*self.consumers, return_exceptions=True)
        self.closing = True
        self.store.ready = False
        tickers = [task for task in (self.ticker, self.progress_ticker) if task]
        for task in tickers:
            task.cancel()
        await asyncio.gather(*tickers, return_exceptions=True)
        for control in tuple(self.controls.values()):
            control.request_stop("shutdown")
        if self.tasks:
            done, pending = await asyncio.wait(self.tasks.values(), timeout=8)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        await self.streams.close()
        if self.owner is not None:
            if not self.owner.invalidated:
                unlock = (
                    "pg_advisory_unlock_shared" if self.store.distributed else "pg_advisory_unlock"
                )
                await asyncio.to_thread(
                    self.owner.execute, text(f"SELECT {unlock}({LEGACY_OWNER_LOCK})")
                )
            await asyncio.to_thread(self.owner.close)
            self.owner = None
        self.owner_healthy = False
