"""Application-owned admission, configuration, task ownership and durable call metadata."""

import asyncio
import logging
from datetime import UTC, datetime

from pydantic import SecretStr
from starlette.concurrency import run_in_threadpool

from compass_agent.llm.admission import ExecutionGate
from compass_agent.llm.contracts import (
    ExecutionRequest,
    GenerationOutput,
    ProviderAccess,
    RuntimeCancelled,
)
from compass_agent.llm.executor import ReliableExecutor
from compass_agent.llm.litellm_chat import LiteLLMChatAdapter
from compass_agent.llm.policy import CallPolicy, LogicalPolicy
from compass_agent.llm.runtime import Runtime
from compass_agent.llm.systemone_decision import SystemOneDecisionAdapter
from compass_agent.models.errors import ModelError
from compass_agent.models.secrets import ModelContinuationCodec
from compass_agent.schemas import CallResponse

logger = logging.getLogger(__name__)


def create_runtime(secrets, transport_factory=None):
    return Runtime(
        {
            "litellm_chat": LiteLLMChatAdapter(ModelContinuationCodec(secrets), transport_factory),
            "systemone_decision": SystemOneDecisionAdapter(transport_factory),
        }
    )


def to_response(result):
    response = CallResponse(
        execution=result.execution,
        call_id=result.call_id,
        provider_id=result.provider_id,
        config_version=result.config_version,
        requested_model=result.requested_model,
        status=result.status,
        duration_ms=result.duration_ms,
        kind=result.output.kind,
        usage=result.usage,
        validation=result.validation,
        response_model=result.response_model,
        upstream_request_id=result.upstream_request_id,
        finish_reason=result.finish_reason,
        error_code=result.error.code if result.error else None,
        upstream_outcome_unknown=result.upstream_outcome_unknown,
    )
    if isinstance(result.output, GenerationOutput):
        response.text = result.output.text
        response.tool_calls = list(result.output.tool_calls)
        response.continuation_token = result.output.continuation_token
    else:
        response.answers = result.output.answers
        response.raw_response = result.output.raw_response
    return response


async def settle(task, seconds):
    """Bounded cancellation shielding for one already-owned task, never a retry."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    canceled = False
    owner = asyncio.current_task()
    cancellations = owner.cancelling() if owner else 0
    while not task.done() and loop.time() < deadline:
        try:
            await asyncio.wait_for(asyncio.shield(task), max(0, deadline - loop.time()))
        except asyncio.CancelledError:
            # The owned task may itself be canceled (e.g. the disconnect watcher).
            # Only cancellation directed at this caller changes its outcome.
            current = owner.cancelling() if owner else 0
            canceled = canceled or current > cancellations
            cancellations = current
        except Exception:
            break
    return canceled


def consume(task):
    if not task.cancelled():
        task.exception()


class ModelService:
    def __init__(self, repository, runtime=None, *, gate: ExecutionGate):
        self.repository = repository
        self.runtime = runtime or create_runtime(repository.secrets)
        self.gate = gate

    async def prepare(self, call_id, provider_id, request, context, *, deadline=None, grant=None):
        started = asyncio.get_running_loop().time()
        if deadline is not None and deadline <= started:
            raise ModelError("model_timeout", 503)
        policy = CallPolicy(started, min(deadline, started + 180) if deadline else started + 180)
        task = asyncio.create_task(
            run_in_threadpool(
                self.repository.begin,
                call_id,
                provider_id,
                request.model_copy(deep=True),
                context.model_copy(deep=True),
                policy,
                datetime.now(UTC),
                *([grant] if grant is not None else []),
            )
        )
        try:
            async with asyncio.timeout_at(policy.deadline_monotonic):
                return await asyncio.shield(task)
        except (asyncio.CancelledError, TimeoutError) as exc:
            canceled = isinstance(exc, asyncio.CancelledError)
            canceled = await settle(task, 2) or canceled
            if task.done() and not task.cancelled() and task.exception() is None:
                prepared = task.result()
                result = self._initial(prepared, request)
                result.status = "canceled" if canceled else "failed"
                result.error_code = None if result.status == "canceled" else "model_timeout"
                result.duration_ms = max(
                    0, int((asyncio.get_running_loop().time() - started) * 1000)
                )
                canceled = await self._finish(result, False) or canceled
            else:
                task.add_done_callback(consume)
            if canceled:
                raise asyncio.CancelledError() from None
            if isinstance(exc, TimeoutError):
                raise ModelError("model_timeout", 503) from None
            raise

    @staticmethod
    def _initial(prepared, request):
        return CallResponse(
            call_id=prepared.context.call_id,
            provider_id=prepared.spec.provider_id,
            config_version=prepared.spec.config_version,
            status="failed",
            duration_ms=0,
            requested_model=prepared.spec.api_model,
            kind=request.kind,
        )

    async def run(
        self,
        prepared,
        request,
        emit=None,
        disconnect=None,
        *,
        logical_policy: LogicalPolicy | None = None,
    ):
        result = self._initial(prepared, request)
        task = watcher = None
        canceled = False
        sent = False
        try:
            key, params = self.repository.secrets.open_connection(
                prepared.spec.provider_id, prepared.ciphertext
            )
            invocation = ExecutionRequest(
                prepared.context,
                ProviderAccess(prepared.spec, SecretStr(key), params),
                request.model_copy(deep=True),
                prepared.policy,
            )
            task = asyncio.create_task(
                ReliableExecutor(self.runtime, self.gate).execute(
                    invocation, logical_policy or LogicalPolicy(), emit
                )
            )
            if disconnect:

                async def watch():
                    while not await disconnect():
                        await asyncio.sleep(0.05)

                watcher = asyncio.create_task(watch())
                done, _ = await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
                if watcher in done:
                    # A failed disconnect monitor must also terminate its owned invocation.
                    watcher.result()
                    raise asyncio.CancelledError()
            outcome = await asyncio.shield(task)
            sent = outcome.upstream_sent
            result = to_response(outcome)
            if len(result.model_dump_json().encode()) > 2 * 1048576:
                result.status = "failed"
                result.error_code = "response_too_large"
                result.text = ""
                result.tool_calls = []
                result.answers = {}
                result.raw_response = None
                result.continuation_token = None
        except asyncio.CancelledError:
            canceled = True
            result.status = "canceled"
            if task is not None:
                if not task.done():
                    task.cancel()
                await settle(task, prepared.policy.cleanup_timeout_s + 0.1)
                if task.done():
                    try:
                        outcome = task.result()
                        result = to_response(outcome)
                        sent = outcome.upstream_sent
                    except RuntimeCancelled as exc:
                        result = to_response(exc.result)
                        sent = exc.result.upstream_sent
                    except (Exception, asyncio.CancelledError):
                        sent = True
                else:
                    sent = True
                    task.cancel()
                    task.add_done_callback(consume)
                result.status = "canceled"
                result.error_code = None
                result.upstream_outcome_unknown = sent
        except Exception as exc:
            result.error_code = exc.code if isinstance(exc, ModelError) else "internal_error"
            if task is not None:
                sent = True
                task.cancel()
                await settle(task, prepared.policy.cleanup_timeout_s + 0.1)
                task.add_done_callback(consume)
                result.upstream_outcome_unknown = True
        finally:
            if watcher is not None:
                watcher.cancel()
                canceled = await settle(watcher, 0.1) or canceled
                watcher.add_done_callback(consume)
            if not result.duration_ms:
                result.duration_ms = max(
                    0,
                    int(
                        (asyncio.get_running_loop().time() - prepared.policy.started_monotonic)
                        * 1000
                    ),
                )
            if result.status != "completed":
                result.continuation_token = None
            canceled = await self._finish(result, sent) or canceled
        if canceled:
            raise asyncio.CancelledError()
        return result

    async def _finish(self, result, sent):
        task = asyncio.create_task(
            run_in_threadpool(self.repository.finish, result.model_copy(deep=True))
        )
        canceled = await settle(task, 2)
        write_ok = False
        failure_type = "incomplete_transaction"
        if task.done() and not task.cancelled():
            try:
                write_ok = task.result() is True
            except Exception as exc:
                failure_type = type(exc).__name__
        if not write_ok:
            task.add_done_callback(consume)
            result.status = "failed"
            result.error_code = "record_write_failed"
            result.upstream_outcome_unknown = sent
            logger.error(
                "Model metadata write failed; call_id=%s; failure_type=%s",
                result.call_id,
                failure_type,
            )
        if result.status != "completed":
            result.continuation_token = None
        return canceled
