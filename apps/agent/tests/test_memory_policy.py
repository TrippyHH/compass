"""Exercise pinned read/write policies from intent selection through model delivery."""

import json
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest
from compass_agent.context_runtime import pipeline
from compass_agent.context_runtime.contracts import ContextRequest
from compass_agent.context_runtime.semantics import MetricCatalog
from compass_agent.execution_context import current_execution
from compass_agent.memory.binding import POLICY_ASSETS, pin_memory
from compass_agent.models.errors import ModelError
from compass_agent.prompt_assets import raw_factory_text, use_prompts
from compass_agent.promptops.catalog import current_policy, digest_text, usages
from compass_agent.promptops.errors import PromptError
from compass_agent.promptops.reader import GenerationInfo, PromptReader, VersionedPrompt
from compass_agent.promptops.structured import code_definition
from compass_agent.routing.intent import bind_tool_requirements, decision_input, flash_input
from compass_agent.schemas import ChatMessage, GenerateInput, ModelTokenLimits
from compass_agent.tools.assembler import AssemblyInput, assemble_step, should_direct_stream
from compass_agent.tools.catalog import LEGACY_MEMORY_SEARCH, definitions, registrations, selected
from compass_agent.tools.contracts import ToolRejected
from compass_agent.tools.registry import ToolRegistry

from .test_agent_run import CHAT
from .test_memory_tools import catalog, client
from .test_tool_assembly import context, entries, names

READS = {"memory_search", "memory_get"}
WRITES = {"memory_save", "memory_forget"}
APPLICATION = "shared/fragments/memory-application.md"
POLICY = "shared/fragments/memory-policy.md"
LIGHT = AssemblyInput("platform", "business_qa", "SC-01", "query")


def configured(*, read=1, write=1):
    return replace(
        catalog(client(lambda _: pytest.fail("unexpected remote call"))),
        memory_read_policy=read,
        memory_write_policy=write,
    )


def pool(ctx):
    return ToolRegistry(registrations(ctx, lambda _: None)).entries


@pytest.fixture
def generation(monkeypatch):
    version, digest = current_policy()

    def load(_tx, generation, paths):
        assert generation == 7
        return tuple(
            VersionedPrompt(path, 1, digest_text(body), body)
            for path in paths
            if (body := raw_factory_text(path))
        )

    monkeypatch.setattr(
        PromptReader, "describe", lambda *_: GenerationInfo(7, version, digest, "manifest")
    )
    monkeypatch.setattr(PromptReader, "load_exact", load)
    return {
        "generation": 7,
        "policyVersion": version,
        "policyDigest": digest,
        "manifestDigest": "manifest",
        "answerProtocol": 3,
    }


@pytest.mark.parametrize(
    "digest,has_application",
    [
        ("a33c9585a69fabeaf739ff17cc5343b6858ed8836135a9d045f18d4391b229c2", False),
        ("0c4c54d94e1f6d3295b7d71e46d2a75acf4055cce39b419dc9b7bcac5fd28f94", True),
    ],
)
def test_pre_upgrade_generations_keep_their_loading_policy(
    generation, monkeypatch, digest, has_application
):
    version = generation["policyVersion"]
    generation.update(policyDigest=digest, registry=True)
    monkeypatch.setattr(
        PromptReader, "describe", lambda *_: GenerationInfo(7, version, digest, "manifest")
    )
    paths = POLICY_ASSETS if has_application else POLICY_ASSETS - {APPLICATION}
    pin_memory(None, generation, paths, ordinary_chat=True, extension=False)
    assert generation.get("memoryReadPolicy", 0) == int(has_application)
    assert generation.get("memoryWritePolicy", 0) == int(has_application)
    assert pipeline.exact(None, generation, [POLICY])
    assert not pipeline.compatible_policy(version, "0" * 64, registry=True)
    assert not pipeline.compatible_policy("unknown", digest, registry=True)


def test_only_complete_verified_ordinary_chat_generations_opt_in(generation):
    assert POLICY_ASSETS <= set(usages()[0])
    for paths, ordinary in (
        (POLICY_ASSETS - {APPLICATION}, True),
        (POLICY_ASSETS - {"support/routing/instructions.json"}, True),
        (POLICY_ASSETS, False),
    ):
        binding = generation.copy()
        pin_memory(None, binding, paths, ordinary_chat=ordinary, extension=False)
        assert binding == generation | {"memoryVersion": 2, "memoryExtension": False}
    invalid = generation | {"manifestDigest": "other"}
    with pytest.raises(ModelError, match="context_policy_unavailable"):
        pin_memory(None, invalid, POLICY_ASSETS, ordinary_chat=True, extension=True)
    assert "memoryReadPolicy" not in invalid and "memoryWritePolicy" not in invalid
    pin_memory(None, generation, POLICY_ASSETS, ordinary_chat=True, extension=False)
    assert generation["memoryReadPolicy"] == generation["memoryWritePolicy"] == 1


def test_generation_cannot_activate_on_corrupt_tool_or_application(generation, monkeypatch):
    original = PromptReader.load_exact

    def damaged(tx, number, paths):
        if set(paths) == POLICY_ASSETS:
            raise PromptError("corrupt_prompt", "校验失败")
        return original(tx, number, paths)

    monkeypatch.setattr(PromptReader, "load_exact", damaged)
    with pytest.raises(PromptError, match="corrupt_prompt"):
        pin_memory(None, generation, POLICY_ASSETS, ordinary_chat=True, extension=True)
    assert "memoryReadPolicy" not in generation


def test_discovery_registration_legacy_and_independent_read_write_rollout():
    ctx = configured()
    assert not definitions(replace(ctx, memory=None))
    assert not definitions(replace(ctx, enabled=frozenset()))
    legacy = selected(replace(ctx, memory_version=1))
    assert {s.name for s in legacy} == WRITES | {"memory_search"}
    assert LEGACY_MEMORY_SEARCH in legacy
    assert names(assemble_step(pool(configured(read=0, write=0)), LIGHT)) == WRITES
    assert names(assemble_step(pool(configured(write=0)), LIGHT)) == READS | WRITES
    tools = pool(ctx)
    assert definitions(ctx) == [t.definition for t in tools.values()]
    for tool in READS | WRITES:
        params = json.loads(raw_factory_text(f"tools/{tool}.json"))["function"]["parameters"]
        assert params == code_definition(tool)["function"]["parameters"]
    assert names(assemble_step(tools, LIGHT)) == READS
    assert names(assemble_step(tools, replace(LIGHT, task="data_analysis"))) == READS
    assert names(assemble_step(pool(configured(read=0, write=0)), LIGHT)) == WRITES


def test_prior_published_parameter_descriptions_survive_runtime_registration():
    path = "tools/memory_search.json"
    old = json.loads(raw_factory_text(path))
    old["function"]["description"] = "历史工具说明"
    old["function"]["parameters"]["properties"]["query"]["description"] = "历史参数说明"
    with use_prompts(lambda key: json.dumps(old) if key == path else raw_factory_text(key)):
        definition = pool(configured(read=0, write=0))["memory_search"].definition
    assert definition is not None
    assert definition.function.description == "历史工具说明"
    assert definition.function.parameters["properties"]["query"]["description"] == "历史参数说明"


@pytest.mark.parametrize("requested", sorted(READS | WRITES))
def test_explicit_actions_route_through_work_and_respect_role_and_phase(requested):
    tools = pool(configured())
    direct = replace(LIGHT, scene_id="SC-41")
    assert should_direct_stream(direct)
    work = replace(
        direct,
        required_tools=frozenset({requested}),
        skill_recommended=frozenset(WRITES),
        runtime_skill_tools=tuple(WRITES),
    )
    assert not should_direct_stream(work)
    result = assemble_step(tools, work)
    assert names(result) == READS | {requested}
    assert not (WRITES - {requested}).intersection(result.deferred_pool)
    for phase in ("identify", "answer_stream"):
        assert not assemble_step(tools, replace(work, phase=phase)).definitions
    assert not assemble_step(tools, replace(work, turn_purpose="verify")).definitions
    assert not assemble_step(tools, replace(work, delivery_only=True)).definitions
    assert names(assemble_step(tools, replace(work, caller_role="subagent"))) == READS
    restricted = replace(work, scope_ceiling=frozenset({"memory_get"}))
    assert names(assemble_step(tools, restricted)) == {"memory_get"}


def test_routing_uses_available_declarations_in_both_classifiers():
    journal = SimpleNamespace(context_binding={"toolRequirements": 1})
    token = current_execution.set(journal)
    request = GenerateInput(messages=[ChatMessage(role="user", content="核对当前范围的约定")])
    try:
        for allowed in (READS | WRITES, WRITES, set()):
            supplied = [d for d in definitions(configured()) if d.function.name in allowed]
            bind_tool_requirements(journal, supplied)
            assert set(journal.routing_tools) == allowed
            decision = decision_input(request, managed=True)
            assert set(decision.questions) == {"scene", "deliverable"} | {
                f"tool:{name}" for name in allowed
            }
            schema = flash_input(request, managed=True).output_schema
            assert schema is not None
            field = schema["properties"].get("required_tools")
            if allowed:
                assert set(field["items"]["enum"]) == allowed
                for name in allowed:
                    assert (
                        journal.routing_tools[name]
                        in decision.questions[f"tool:{name}"].instructions
                    )
            else:
                assert field is None
    finally:
        current_execution.reset(token)


def test_core_failure_is_explicit_and_normal_work_keeps_query_and_completion(monkeypatch):
    registry = entries() | pool(configured())
    work = context(strict_core_budget=True)
    first = assemble_step(registry, work)
    second = assemble_step(registry, replace(work, phase="analyze"))
    assert first.trace.prefix_digest == second.trace.prefix_digest
    assert READS | {"query_metric", "database_query", "final_answer"} <= names(first)
    assert not WRITES.intersection(names(first))
    for limit in ("TOOL_CATALOG_LIMIT", "TOOL_DECLARATION_BYTES_LIMIT"):
        with monkeypatch.context() as patch:
            patch.setattr(f"compass_agent.tools.assembler.{limit}", 1)
            with pytest.raises(ToolRejected, match="tool_catalog_limit"):
                assemble_step(registry, work)
            assert not assemble_step(registry, context()).definitions == first.definitions


def test_work_prompts_follow_tool_availability_and_continuations(monkeypatch, generation):
    assert CHAT.scope.kind == "tenant"
    monkeypatch.setattr(pipeline, "sources", lambda *_: {})
    pin_memory(None, generation, POLICY_ASSETS, ordinary_chat=True, extension=False)
    request = ContextRequest(
        "run",
        "work",
        str(CHAT.scope.tenant_id),
        str(CHAT.scope.workspace_id),
        "platform",
        "business_qa",
        "SC-01",
        "query",
        7,
        1,
    )
    draft = GenerateInput(messages=[ChatMessage(role="user", content="核对业务数据")])

    def prepare(current, *, enabled=True, previous=None):
        return pipeline.prepare_input(
            None,
            request,
            generation,
            current,
            ModelTokenLimits(max_input_tokens=98304, max_output_tokens=4096),
            CHAT,
            {"analysis": True, "model": True, "plugins": True},
            MetricCatalog(),
            variables={},
            as_of=date.today(),
            memory_enabled=enabled,
            previous=previous,
        )

    off = prepare(draft, enabled=False)
    preload = prepare(draft)
    both = prepare(
        draft.model_copy(update={"tools": assemble_step(pool(configured()), LIGHT).definitions})
    )
    assert both.request.messages == preload.request.messages
    assert {POLICY, APPLICATION}.isdisjoint(f["path"] for f in off.receipt["files"])
    assert {POLICY, APPLICATION} <= {f["path"] for f in preload.receipt["files"]}
    assert not preload.receipt["tools"] and set(both.receipt["tools"]) == READS
    for name in READS | WRITES:
        assert name not in preload.request.model_dump_json()
    assert "实际检索后再答复" not in preload.request.model_dump_json()
    resumed = prepare(
        both.request.model_copy(update={"continuation_token": "opaque"}), previous=both.receipt
    )
    assert resumed.receipt["files"] == both.receipt["files"]
    assert resumed.request.messages == both.request.messages
    with pytest.raises(ModelError, match="context_access_changed"):
        prepare(draft.model_copy(update={"continuation_token": "opaque"}), previous=both.receipt)
