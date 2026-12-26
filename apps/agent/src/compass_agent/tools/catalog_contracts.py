"""Static tool declarations shared by discovery and per-Run registration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from compass_agent.schemas import ToolDefinition
from compass_agent.tools.contracts import InProcessBinding, RegisteredTool, ToolPolicy
from compass_agent.tools.registry import bounded_payload, parse_arguments

if TYPE_CHECKING:
    from compass_agent.documents.service import DocumentTools
    from compass_agent.scheduler.service import ScheduleService
    from compass_agent.semantic.service import RegistryTools


@dataclass(frozen=True)
class CatalogContext:
    enabled: frozenset[str]
    database: bool = False
    sandbox: bool = False
    workflow: bool = False
    schedules: ScheduleService | None = None
    schedule_effect: Callable | None = None
    semantics: RegistryTools | None = None
    documents: DocumentTools | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: Literal["builtin", "business"]
    capability: str
    internal_definition: Callable[[CatalogContext], ToolDefinition | None]
    available: Callable[[CatalogContext], bool]
    parallel_safe: bool = False
    orchestrates: bool = False
    factory: Callable[[], RegisteredTool] | None = None
    context_factory: Callable[[CatalogContext], RegisteredTool] | None = None

    @property
    def governance(self):
        from compass_agent.tools.assembler import RULES

        return RULES[self.name]

    def definition(self, context):
        import json
        from copy import deepcopy

        from compass_agent.prompt_assets import raw_factory_text
        from compass_agent.tools.parameters import PARAMETERS

        # 结构由代码限定，在线只能覆盖描述，不能改写执行约束。
        doc = json.loads(raw_factory_text(f"tools/{self.name}.json"))["function"]

        def annotate(target, source):
            if "description" in source:
                target["description"] = source["description"]
            for key, item in target.get("properties", {}).items():
                annotate(item, source.get("properties", {}).get(key, {}))
            if "items" in target:
                annotate(target["items"], source.get("items", {}))

        params = deepcopy(PARAMETERS[self.name])
        annotate(params, doc["parameters"])
        return ToolDefinition.model_validate(
            {
                "function": {
                    "name": self.name,
                    "description": doc["description"],
                    "parameters": params,
                }
            }
        )

    def normalize_input(self, args, context):
        from compass_agent.tools.normalize import normalize

        return normalize(self.name, args, context)

    def register(self, context: CatalogContext, handler: Callable) -> RegisteredTool:
        if self.context_factory is not None:
            entry = self.context_factory(context)
        elif self.factory is not None:
            entry = self.factory()
        else:
            entry = RegisteredTool(
                self.name,
                self.definition(context),
                ToolPolicy(),
                InProcessBinding(handler(self.name), orchestrates=self.orchestrates),
                parse_arguments,
                lambda args, execution: execution.require_running(),
                bounded_payload,
                parallel_safe=self.parallel_safe,
            )
        if entry.definition:
            from compass_agent.promptops.structured import enrich_definition

            entry = replace(entry, definition=enrich_definition(self.definition(context)))
        return entry
