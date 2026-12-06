"""Run-scoped tool registry with immutable declarations and policies."""

from __future__ import annotations

from compass_agent.schemas import ToolDefinition

from .contracts import ToolSpec


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self.frozen = False

    def register(self, spec: ToolSpec) -> None:
        if self.frozen:
            raise ValueError("tool registry is frozen")
        name = spec.name
        if name in self._specs:
            raise ValueError(f"duplicate tool: {name}")
        self._specs[name] = spec

    def freeze(self) -> None:
        self.frozen = True

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def require(self, name: str) -> ToolSpec:
        spec = self.get(name)
        if spec is None:
            raise KeyError(name)
        return spec

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self._specs)

    def definitions(self) -> list[ToolDefinition]:
        return [spec.definition for spec in self._specs.values()]


__all__ = ["ToolRegistry"]
