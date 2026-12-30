"""Request-local execution ports. Domain modules depend on ports, never the durable store."""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from uuid import uuid4 as random_uuid

# Set only by the authenticated durable execution service, never by an HTTP payload.
current_execution: ContextVar[Any] = ContextVar("durable_execution", default=None)
execution_path: ContextVar[str] = ContextVar("execution_path", default="root")


class BoundaryYield(BaseException):
    """A root call and its worker receipt committed; return at this recovery boundary."""


def uuid4():
    journal = current_execution.get()
    return journal.identifier(execution_path.get()) if journal else random_uuid()


@contextmanager
def execution_scope(name, *, absolute=False):
    token = execution_path.set(name if absolute else f"{execution_path.get()}/{name}")
    try:
        yield
    finally:
        execution_path.reset(token)


async def finish_local_read(read):
    """取消后等待本地来源事务退出。超时不能宣称清理已经完成。"""
    from compass_agent.tools.contracts import PhaseCanceled

    task = asyncio.ensure_future(read)
    try:
        return await asyncio.shield(task)
    except PhaseCanceled:
        raise
    except asyncio.CancelledError:
        done, _ = await asyncio.wait({task}, timeout=8)
        if not done:
            task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
            raise PhaseCanceled(cleanup_confirmed=False) from None
        outcome = (await asyncio.gather(task, return_exceptions=True))[0]
        raise PhaseCanceled(
            cleanup_confirmed=not isinstance(outcome, PhaseCanceled) or outcome.cleanup_confirmed
        ) from None


async def recorded(
    kind,
    key,
    inputs,
    operation,
    result_type,
    *,
    definition=None,
    budget=None,
    settled_on_return=False,
):
    journal = current_execution.get()
    if journal is None:
        return await operation()
    return await journal.call(
        kind,
        f"{execution_path.get()}/{key}",
        inputs,
        operation,
        result_type,
        definition=definition,
        budget=budget,
        **({"settled_on_return": True} if settled_on_return else {}),
    )
