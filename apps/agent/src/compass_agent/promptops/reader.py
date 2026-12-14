"""Runtime 唯一共享只读接口：PromptReader。

安全与一致性契约（见 PROMPTOPS_TECH_DESIGN.md §4.3）：
- Runtime、模型与工具只能持有 PromptReader，绝不直接调用 PromptOps 写服务；
- `pin_current(session)` 在受理事务内读取已提交的 `prompt_head.generation`，为空时 Fail-Closed；
- `load_exact(session, generation, paths)` 校验 `manifest_digest`、必需路径齐全与
  单文件 UTF-8 SHA-256，通过一次批量 SQL 读取全部版本，并缓存不可变 `(path, version, sha256)`；
- `load_logical` / `tool_text` 支持按结构化 JSON 资产透明提取成员，并在旧清单中兼容历史独立路径。
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from compass_agent.promptops.entities import PromptGeneration, PromptHead, PromptVersion
from compass_agent.promptops.errors import (
    IncompatibleGeneration,
    IncompleteGeneration,
    NoPublishedBaseline,
)
from compass_agent.promptops.layout import extract_json_member, resolve_member_ref
from compass_agent.promptops.paths import canonical_hash, sha256_text
from compass_agent.promptops.structured import apply_tool_asset
from compass_agent.schemas import ToolDefinition


@dataclass(frozen=True)
class VersionedPrompt:
    """经过 SHA-256 核验的不可变提示词正文快照。"""

    path: str
    version: int
    sha256: str
    body: str


@dataclass(frozen=True)
class GenerationInfo:
    """已提交代次的核心元信息，随 Run 受理事务持久化到 config_snapshot。"""

    id: int
    policy_version: str
    policy_digest: str
    manifest_digest: str


@dataclass(frozen=True)
class LoadedLogicalPrompt:
    """逻辑提示词解析结果，保留实际物理资产路径与版本号以便观测链路按资产去重。"""

    logical_path: str
    asset_path: str
    version: int
    sha256: str
    text: str


class PromptReader:
    """面向 Runtime、路由、标题、子 Agent 与启动卡片的只读提示词读取器。"""

    def __init__(self, *, max_cache_entries: int = 512) -> None:
        self._max_cache_entries = max_cache_entries
        # 多线程并发读取（to_thread/run_in_threadpool）必须通过可重入锁保护 OrderedDict LRU
        self._lock = threading.RLock()
        # 仅缓存经过摘要校验的不可变记录（generation 元信息与 (path, version) 正文）
        self._gen_cache: OrderedDict[int, tuple[GenerationInfo, dict[str, int]]] = OrderedDict()
        self._ver_cache: OrderedDict[tuple[str, int], VersionedPrompt] = OrderedDict()

    def _put_gen(self, generation: int, info: GenerationInfo, manifest: dict[str, int]) -> None:
        with self._lock:
            self._gen_cache[generation] = (info, manifest)
            self._gen_cache.move_to_end(generation)
            while len(self._gen_cache) > self._max_cache_entries:
                self._gen_cache.popitem(last=False)

    def _put_ver(self, item: VersionedPrompt) -> None:
        key = (item.path, item.version)
        with self._lock:
            self._ver_cache[key] = item
            self._ver_cache.move_to_end(key)
            while len(self._ver_cache) > self._max_cache_entries:
                self._ver_cache.popitem(last=False)

    def _load_generation(
        self,
        session: Session,
        generation: int,
    ) -> tuple[GenerationInfo, dict[str, int]]:
        with self._lock:
            cached = self._gen_cache.get(generation)
            if cached is not None:
                self._gen_cache.move_to_end(generation)
                return cached
        row = session.get(PromptGeneration, generation)
        if row is None or not isinstance(row.manifest, dict):
            raise IncompleteGeneration(generation)
        # 校验清单摘要，防数据库手工篡改
        if canonical_hash(row.manifest) != row.manifest_digest:
            raise IncompleteGeneration(generation)
        manifest: dict[str, int] = {}
        for path, version in row.manifest.items():
            if not isinstance(path, str) or type(version) is not int or version <= 0:
                raise IncompleteGeneration(generation)
            manifest[path] = version
        info = GenerationInfo(
            id=row.id,
            policy_version=row.policy_version,
            policy_digest=row.policy_digest,
            manifest_digest=row.manifest_digest,
        )
        self._put_gen(generation, info, manifest)
        return info, manifest

    def pin_current(self, session: Session) -> int:
        """在调用者当前事务读取已提交的生效代次；尚未首发时 Fail-Closed。"""
        head = session.get(PromptHead, 1)
        if head is None or head.generation is None:
            raise NoPublishedBaseline()
        return int(head.generation)

    def describe(self, session: Session, generation: int) -> GenerationInfo:
        """读取并核验指定代次的策略版本、策略摘要与清单摘要。"""
        info, _ = self._load_generation(session, generation)
        return info

    def manifest_at(self, session: Session, generation: int) -> dict[str, int]:
        """返回指定代次的完整不可变路径版本映射副本。"""
        _, manifest = self._load_generation(session, generation)
        return dict(manifest)

    def load_exact(
        self,
        session: Session,
        generation: int,
        paths: Sequence[str],
    ) -> tuple[VersionedPrompt, ...]:
        """按固定代次精确批量加载指定物理路径的正文并逐条核验 UTF-8 SHA-256。"""
        if not paths:
            return ()
        _, manifest = self._load_generation(session, generation)
        absent = sorted(set(paths).difference(manifest))
        if absent:
            raise IncompatibleGeneration(absent)

        requested_keys = {(path, manifest[path]) for path in paths}
        resolved: dict[tuple[str, int], VersionedPrompt] = {}
        missing_keys: list[tuple[str, int]] = []
        with self._lock:
            for key in requested_keys:
                hit = self._ver_cache.get(key)
                if hit is not None:
                    self._ver_cache.move_to_end(key)
                    resolved[key] = hit
                else:
                    missing_keys.append(key)

        if missing_keys:
            # 一次批量查询取回全部未缓存的 (path, version) 记录，避免 N+1 查询
            rows = session.scalars(
                select(PromptVersion).where(
                    tuple_(PromptVersion.path, PromptVersion.version).in_(missing_keys)
                )
            ).all()
            for row in rows:
                if sha256_text(row.body) != row.sha256:
                    raise IncompleteGeneration(generation)
                item = VersionedPrompt(
                    path=row.path,
                    version=int(row.version),
                    sha256=row.sha256,
                    body=row.body,
                )
                self._put_ver(item)
                resolved[(row.path, int(row.version))] = item

        if set(resolved) != requested_keys:
            raise IncompleteGeneration(generation)
        return tuple(resolved[(path, manifest[path])] for path in paths)

    def load_logical(
        self,
        session: Session,
        generation: int,
        logical_paths: Sequence[str],
    ) -> dict[str, LoadedLogicalPrompt]:
        """按逻辑路径加载提示词文本，自动兼容当前聚合 JSON 资产与历史独立 Markdown 清单。"""
        if not logical_paths:
            return {}
        _, manifest = self._load_generation(session, generation)
        plan: list[tuple[str, str, tuple[str, ...]]] = []
        physical_paths: list[str] = []
        for logical in logical_paths:
            if logical in manifest:
                plan.append((logical, logical, ()))
                physical_paths.append(logical)
                continue
            ref = resolve_member_ref(logical)
            plan.append((logical, ref.asset_path, ref.member_keys))
            physical_paths.append(ref.asset_path)

        unique_physical = tuple(dict.fromkeys(physical_paths))
        loaded = self.load_exact(session, generation, unique_physical)
        by_path = {item.path: item for item in loaded}

        output: dict[str, LoadedLogicalPrompt] = {}
        for logical, asset_path, member_keys in plan:
            prompt = by_path[asset_path]
            if member_keys:
                member = extract_json_member(prompt.body, member_keys, generation=generation)
                if not isinstance(member, str):
                    raise IncompleteGeneration(generation)
                text = member
            else:
                text = prompt.body
            output[logical] = LoadedLogicalPrompt(
                logical_path=logical,
                asset_path=prompt.path,
                version=prompt.version,
                sha256=prompt.sha256,
                text=text,
            )
        return output

    def tool_text(
        self,
        session: Session,
        generation: int,
        tool_name: str,
        code_definition: ToolDefinition,
    ) -> tuple[ToolDefinition, VersionedPrompt]:
        """从固定代次读取工具完整 JSON 资产，并叠加到代码权威 ToolDefinition 上返回。"""
        asset_path = f"tools/{tool_name}.json"
        (prompt,) = self.load_exact(session, generation, (asset_path,))
        try:
            asset = json.loads(prompt.body)
        except json.JSONDecodeError as exc:
            raise IncompleteGeneration(generation) from exc
        if not isinstance(asset, dict) or not isinstance(asset.get("parameters"), dict):
            raise IncompleteGeneration(generation)
        return apply_tool_asset(code_definition, asset), prompt
