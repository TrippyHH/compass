"""后台判别、观测与主动遗忘的回归约束。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from compass_agent.memory import ops, tools


@pytest.mark.parametrize("mode", ["completed", "timeout", "malformed"])
def test_memory_decision_protocol_and_fallback(mode):
    settings = SimpleNamespace(
        compass_memory_jev_enabled=True,
        compass_routing_jev_provider_id=uuid4(),
        compass_memory_jev_timeout_ms=5 if mode == "timeout" else 500,
    )

    async def decide(*args, **kwargs):
        if mode == "timeout":
            await asyncio.sleep(1)
        probabilities = {"yes": 0.9, "no": 0.1} if mode != "malformed" else {"yes": 1}
        return SimpleNamespace(
            status="completed",
            answers={"corrected": dict(type="choice", choice="yes", probabilities=probabilities)},
        )

    models = SimpleNamespace(prepare=AsyncMock(), run=decide)
    result = asyncio.run(
        ops.judge(
            settings,
            models,
            None,
            {"input": "示例"},
            {"corrected": ("是否纠正", {"yes": "是", "no": "否"})},
        )
    )
    if mode == "completed":
        assert ops.confident(result["corrected"]) == ("yes", 0.9)
    else:
        assert result == {}


def test_observation_omits_raw_inputs_and_distinguishes_skipped():
    client = SimpleNamespace(
        telemetry={"preload": {"skipped": True}}, history={}, request=AsyncMock()
    )
    key = uuid4()
    asyncio.run(ops.observe_supply(client, key))
    events = client.request.await_args.args[-1]["events"]
    assert [(e["run_id"], e["stage"], e["outcome"]) for e in events] == [
        (str(key), "preload", "skipped")
    ]
    client.history["call"] = {
        "path": "search",
        "query": "不应落入审计的顾客原文",
        "selected": [],
        "channels": {"exact": 0},
        "degraded_reason": "embedding_timeout",
    }
    asyncio.run(ops.observe_supply(client, key))
    events = client.request.await_args.args[-1]["events"]
    assert "顾客原文" not in repr(events)
    assert events[-1]["outcome"] == "degraded"
    assert events[-1]["payload_json"]["channel_hits"] == {"exact": 0}


def test_forget_reports_every_scrubbed_version():
    ids = [str(uuid4()), str(uuid4())]
    client = SimpleNamespace(forget=AsyncMock(return_value={"deleted": True, "deleted_ids": ids}))
    result = asyncio.run(tools.execute("memory_forget", client, None, {"memory_id": ids[1]}))
    assert result == dict(deleted_ids=ids, deleted_count=2, restored_id=None)


def test_memory_signal_and_conflict_are_audited_without_replacement(monkeypatch):
    key, run = str(uuid4()), uuid4()
    client = SimpleNamespace(
        telemetry={"preload": {"sections": {"user_preferences": {"ids": [key]}}}},
        request=AsyncMock(return_value={"item": {"content": "重点看华东"}}),
        search=AsyncMock(
            return_value={
                "items": [{"id": key, "source_type": "explicit", "content": "重点看华东"}]
            }
        ),
    )

    def response(choice):
        return SimpleNamespace(choice=choice, probabilities={choice: 0.97, "other": 0.03})

    # 用受控的高置信判别覆盖两条分支，不允许候选越过人工纠正的权限。
    monkeypatch.setattr(
        ops,
        "judge",
        AsyncMock(
            side_effect=[
                {"adherence": response("ignored"), "correction": response("yes")},
                {"safe": response("safe"), "relation": response("contradiction")},
            ]
        ),
    )
    asyncio.run(ops.observe(None, None, None, client, run, "纠正区域", "仅列华北"))
    events = client.request.await_args.args[-1]["events"]
    assert [row["reason_code"] for row in events] == ["adherence_ignored", "implicit_correction"]
    item = SimpleNamespace(content="重点看华北", memory_type="user_preference")
    assert not asyncio.run(ops.judge_write(None, None, None, client, run, item, 1))
    event = client.request.await_args.args[-1]["events"][0]
    assert (event["reason_code"], event["memory_id"], event["outcome"]) == (
        "contradiction",
        key,
        "rejected",
    )
