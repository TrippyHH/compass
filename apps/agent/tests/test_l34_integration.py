"""真实持久化边界。未发出的模型输入可以重建，消息引用必须同步更新。"""

import asyncio
from uuid import UUID

from compass_agent.runtime.entities import AgentAttempt, AgentMessage, AgentStep
from compass_agent.runtime.journal import ExecutionJournal
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from tests.test_database_tools_integration import targets as targets
from tests.test_l27_acceptance_integration import replica
from tests.test_l32_integration import memory_case as memory_case
from tests.test_l32_integration import submit


def test_refresh_only_unsent_model_input(memory_case):
    engine, actor = memory_case

    async def scenario():
        async with replica(engine, Fernet.generate_key().decode()) as runtime:
            run = submit(runtime, actor, "核验恢复时的有效性")
            await runtime.publisher.flush(run)
            epoch = runtime.store.claim(run, runtime.boot_id)
            await runtime.publisher.flush(run)

            def worker():
                return ExecutionJournal(runtime.store, runtime.publisher, run, epoch)

            key = "root/model:pending"

            def prepare(journal, text):
                def build(tx):
                    return {"input": {"request": {"messages": [{"role": "user", "content": text}]}}}

                return journal.prepare(
                    "model", key, {}, None, frame_factory=build, receive_frame=lambda *_: None
                )

            step, attempt, _ = prepare(worker(), "已经撤回的记忆")
            resumed = worker()
            assert not resumed.has_step(key)
            assert prepare(resumed, "只保留当前问题") == (step, attempt, None)
            with Session(engine) as tx:
                record = tx.get(AgentAttempt, attempt)
                stored = tx.get(AgentStep, step)
                assert record and stored and stored.prepared_context
                private = runtime.store.private
                frame = private.open(run, "model-frame", stored.prepared_context)
                metadata = private.open(run, "attempt-input", record.input_content)
                assert metadata["requestDigest"] == stored.input_sha256
                assert metadata["inputMessageRefs"] == record.receipt["inputMessageRefs"]
                message = tx.get(AgentMessage, UUID(metadata["inputMessageRefs"][0]))
                assert (
                    message
                    and message.private_content
                    and private.open(run, "context-message", message.private_content)
                    == frame["input"]["request"]["messages"][0]
                )
                assert "已经撤回" not in str(frame) and "只保留当前问题" in str(frame)
            # 写入派发意图后即冻结，接管者不能再把它当成尚未发送的请求。
            resumed.dispatched(attempt)
            assert worker().has_step(key)

    asyncio.run(scenario())
