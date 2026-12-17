"""Private, epoch-fenced admission of memory searches for one execution path."""

import asyncio

from compass_agent.context_runtime.source_access import read_private, upsert_private
from compass_agent.memory.recall import history_instant
from compass_agent.models.errors import ModelError
from compass_agent.runtime.private_state import digest
from compass_agent.tools.errors import ActionableToolError, ActionableToolRejected

MAX_SEARCH_ROUNDS = 2


def search_digest(args: dict) -> str:
    query = " ".join(args["query"].split())
    if not query:
        raise ActionableToolRejected(
            ActionableToolError(
                "invalid_parameters",
                "fix_arguments",
                "检索条件为空。",
                field="query",
                next_action="填写需要核查的约定或对象。",
            )
        )
    return digest(
        {
            "query": query,
            "memory_types": sorted(set(args.get("memory_types") or ())),
            "limit": args.get("limit", 5),
            "as_of": args.get("as_of"),
        }
    )


def _claim(journal, path, step_id, call_id, signature):
    store = journal.store
    key = f"memory/read-rounds/v1/{path}"
    with store.transaction() as tx:
        _, run = store.lock(tx, journal.run_id)
        store.require_epoch(run, journal.epoch)
        # Each key is a model step, including all the calls issued in parallel.
        rounds = read_private(store, tx, run.id, key) or {}
        previous = rounds.get(step_id, {}).get(call_id)
        if previous is not None:
            if previous != signature:
                raise ModelError("execution_replay_mismatch", 409)
            return
        if any(signature in calls.values() for calls in rounds.values()):
            raise ActionableToolRejected(
                ActionableToolError(
                    "duplicate_search",
                    "switch_tool",
                    "本轮对话已经检索过相同条件。",
                    next_action="沿用已有检索结果，仍缺必要条件时只核查缺项或请用户澄清。",
                )
            )
        if step_id not in rounds and len(rounds) >= MAX_SEARCH_ROUNDS:
            raise ActionableToolRejected(
                ActionableToolError(
                    "search_rounds_exhausted",
                    "clarify_with_user",
                    "本轮对话已经完成初查和补查。",
                    next_action="保留已核实的结果，说明仍缺的必要条件并请用户澄清。",
                )
            )
        rounds.setdefault(step_id, {})[call_id] = signature
        upsert_private(store, tx, run, key, rounds, [])


async def claim_search(journal, path, execution, args):
    """Only invoked inside an unaccepted physical receipt, before external I/O."""
    execution.require_running()
    history_instant(args.get("as_of"))
    signature = search_digest(args)
    if execution.search_dispatch:
        # SearchDispatch encloses each physical tool in a per-call journal node.
        path = path.removesuffix(f"/search:{execution.step_id}:{execution.call_id}")
    await asyncio.to_thread(
        _claim, journal, path, str(execution.step_id), execution.call_id, signature
    )
    execution.require_running()
