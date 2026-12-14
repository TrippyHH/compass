"""只读经营指标口径词典装载与受控语义召回（对应 TECH_DESIGN.md §3.1）。

核心不变量：
- 仅从 ``COMPASS_METRIC_DICTIONARY_PATH`` 挂载的只读 JSON 加载，缺省返回空词典（摘要 ``"none"``）；
- 启动时强制校验 ID 唯一性、有效期格式、派生依赖存在性与无环依赖图；
- 匹配时严格按 ``(tenant_id, workspace_id)``、生效时段与授权连接过滤，
  多候选有实质差异时保留歧义供澄清，绝不按字典顺序擅自替用户拍板。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

from compass_agent.context_runtime.contracts import AccessRef, SourceRef
from compass_agent.promptops.paths import canonical_hash

_TOKEN_SPLIT = re.compile(r"[\s,，。、；;：:（）()【】\[\]/|]+")


@dataclass(frozen=True, slots=True)
class MetricEntry:
    """单条经过业务确认的正式指标口径词条。"""

    metric_id: str
    name: str
    aliases: tuple[str, ...]
    definition: str
    subject: str
    grain: str
    unit: str
    aggregation: str
    effective_from: date | None
    effective_to: date | None
    tenant_id: UUID | None
    workspace_id: UUID | None
    binding: str
    comparable_dimensions: tuple[str, ...]
    depends_on: tuple[str, ...]
    version: str


@dataclass(frozen=True, slots=True)
class MetricExclusion:
    """被排除候选指标及确定性排除原因，供观测链路与诊断回放核对。"""

    metric_id: str
    reason: str  # "scope_mismatch" | "expired" | "unauthorized_source" | "dependency_unavailable"


@dataclass(frozen=True, slots=True)
class MetricMatchResult:
    """一次口径召回的结构化结果：明确区分唯一采纳、口径歧义与口径缺口。"""

    status: str  # "adopted" | "ambiguous" | "gap" | "no_dictionary"
    dictionary_digest: str
    adopted: tuple[MetricEntry, ...] = ()
    dependencies: tuple[MetricEntry, ...] = ()
    ambiguous: tuple[MetricEntry, ...] = ()
    excluded: tuple[MetricExclusion, ...] = ()

    def to_data_text(self) -> str:
        """将已采纳或待澄清的指标口径渲染为带来源标记的数据角色说明文本。"""
        if self.status == "adopted" and self.adopted:
            lines = ["[已核实经营指标口径（仅作数据参考，不替代实际查数）]"]
            for entry in (*self.adopted, *self.dependencies):
                lines.append(
                    f"- {entry.name}（metricId={entry.metric_id}，版本={entry.version}）："
                    f"{entry.definition} | 对象={entry.subject} | 粒度={entry.grain} | "
                    f"单位={entry.unit} | 聚合={entry.aggregation}"
                )
            return "\n".join(lines)
        if self.status == "ambiguous" and self.ambiguous:
            lines = ["[检测到多个候选指标口径存在实质差异，请先向用户澄清再下结论]"]
            for entry in self.ambiguous:
                lines.append(
                    f"- {entry.name}（metricId={entry.metric_id}）：{entry.definition} "
                    f"（单位={entry.unit}，粒度={entry.grain}）"
                )
            return "\n".join(lines)
        return ""


def _parse_date(raw: Any) -> date | None:
    if raw is None or raw == "":
        return None
    return date.fromisoformat(str(raw))


def _tokenize(text: str) -> set[str]:
    cleaned = text.strip().casefold()
    if not cleaned:
        return set()
    parts = {part for part in _TOKEN_SPLIT.split(cleaned) if len(part) >= 2}
    # 对中文短语额外补充 2-gram，便于匹配无空格复合业务词
    compact = re.sub(r"\s+", "", cleaned)
    for idx in range(max(0, len(compact) - 1)):
        gram = compact[idx : idx + 2]
        if any("\u4e00" <= ch <= "\u9fff" for ch in gram):
            parts.add(gram)
    return parts


class MetricDictionary:
    """内容寻址（SHA-256）的只读指标口径词典。"""

    def __init__(self, entries: tuple[MetricEntry, ...] = (), digest: str = "none") -> None:
        self._entries = entries
        self._by_id = {entry.metric_id: entry for entry in entries}
        self.digest = digest

    @property
    def empty(self) -> bool:
        return len(self._entries) == 0

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> MetricDictionary:
        """从 JSON 字典构造并执行完整性、依赖存在性与无环校验。"""
        if not isinstance(raw, dict) or not isinstance(raw.get("metrics"), list):
            raise ValueError("指标词典根节点必须包含 metrics 数组")
        entries: list[MetricEntry] = []
        seen_ids: set[str] = set()
        for item in raw["metrics"]:
            if not isinstance(item, dict):
                raise ValueError("指标词条必须为 JSON 对象")
            mid = str(item.get("metricId") or "").strip()
            if not mid or mid in seen_ids:
                raise ValueError(f"指标 ID 缺失或重复：{mid!r}")
            seen_ids.add(mid)
            eff_from = _parse_date(item.get("effectiveFrom"))
            eff_to = _parse_date(item.get("effectiveTo"))
            if eff_from and eff_to and eff_from > eff_to:
                raise ValueError(f"指标 {mid} 生效区间倒置：{eff_from} > {eff_to}")
            scope = item.get("scope") or {}
            tenant_id = UUID(str(scope["tenantId"])) if scope.get("tenantId") else None
            workspace_id = UUID(str(scope["workspaceId"])) if scope.get("workspaceId") else None
            if workspace_id is not None and tenant_id is None:
                raise ValueError(f"指标 {mid} 指定 workspaceId 时必须同时指定 tenantId")

            depends = tuple(
                str(d).strip()
                for d in (
                    *(item.get("dependsOn") or ()),
                    *(
                        [item["numerator"]]
                        if isinstance(item.get("numerator"), str) and item["numerator"]
                        else []
                    ),
                    *(
                        [item["denominator"]]
                        if isinstance(item.get("denominator"), str) and item["denominator"]
                        else []
                    ),
                )
                if str(d).strip()
            )
            entries.append(
                MetricEntry(
                    metric_id=mid,
                    name=str(item.get("name") or "").strip(),
                    aliases=tuple(
                        str(a).strip() for a in (item.get("aliases") or ()) if str(a).strip()
                    ),
                    definition=str(item.get("definition") or "").strip(),
                    subject=str(item.get("subject") or "").strip(),
                    grain=str(item.get("grain") or "").strip(),
                    unit=str(item.get("unit") or "元").strip(),
                    aggregation=str(item.get("aggregation") or "sum").strip(),
                    effective_from=eff_from,
                    effective_to=eff_to,
                    tenant_id=tenant_id,
                    workspace_id=workspace_id,
                    binding=str(item.get("binding") or "").strip(),
                    comparable_dimensions=tuple(
                        str(d).strip()
                        for d in (item.get("comparableDimensions") or ())
                        if str(d).strip()
                    ),
                    depends_on=tuple(dict.fromkeys(depends)),
                    version=str(item.get("version") or "1").strip(),
                )
            )

        by_id = {e.metric_id: e for e in entries}
        # 校验全部派生依赖存在且无环
        visiting: set[str] = set()
        visited: set[str] = set()

        def _dfs(node_id: str) -> None:
            if node_id in visited:
                return
            if node_id in visiting:
                raise ValueError(f"指标词典存在派生依赖环路：{node_id}")
            visiting.add(node_id)
            entry = by_id[node_id]
            for dep in entry.depends_on:
                if dep not in by_id:
                    raise ValueError(f"指标 {node_id} 引用了不存在的依赖指标：{dep}")
                _dfs(dep)
            visiting.remove(node_id)
            visited.add(node_id)

        for mid in sorted(by_id):
            _dfs(mid)

        return cls(entries=tuple(entries), digest=canonical_hash(raw))

    @classmethod
    def load(cls, path: str | Path | None) -> MetricDictionary:
        """从只读文件路径加载指标词典；路径为空时返回空词典（优雅降级）。"""
        raw_path = str(path or "").strip()
        if not raw_path:
            return cls()
        file_path = Path(raw_path)
        if not file_path.is_file():
            raise ValueError(f"指标词典文件不存在：{file_path}")
        payload = json.loads(file_path.read_text(encoding="utf-8"))
        return cls.from_payload(payload)

    def source_ref(self, entry: MetricEntry) -> SourceRef:
        return SourceRef(
            kind="metric", key=entry.metric_id, revision=f"{self.digest[:12]}:{entry.version}"
        )

    def access_ref(self, entry: MetricEntry, tenant_id: UUID, workspace_id: UUID) -> AccessRef:
        return AccessRef(
            tenant_id=str(tenant_id),
            workspace_id=str(workspace_id),
            binding=entry.binding or "metric-dictionary",
            revision=entry.version,
            kind="workspace",
        )

    def _is_eligible(
        self,
        entry: MetricEntry,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        as_of: date | None,
        allowed_bindings: frozenset[str] | None,
    ) -> str | None:
        if entry.tenant_id is not None and entry.tenant_id != tenant_id:
            return "scope_mismatch"
        if entry.workspace_id is not None and entry.workspace_id != workspace_id:
            return "scope_mismatch"
        if as_of is not None:
            if entry.effective_from and as_of < entry.effective_from:
                return "expired"
            if entry.effective_to and as_of > entry.effective_to:
                return "expired"
        if allowed_bindings is not None and entry.binding and entry.binding not in allowed_bindings:
            return "unauthorized_source"
        return None

    def match(
        self,
        query: str,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        as_of: date | None = None,
        allowed_bindings: frozenset[str] | None = None,
    ) -> MetricMatchResult:
        """按范围、有效期、授权连接与名称/词项重合度召回可用口径，显式区分歧义与缺口。"""
        if self.empty:
            return MetricMatchResult(status="no_dictionary", dictionary_digest=self.digest)

        query_lower = query.casefold()
        query_tokens = _tokenize(query)
        excluded: list[MetricExclusion] = []
        exact_hits: list[MetricEntry] = []
        scored_hits: list[tuple[int, str, MetricEntry]] = []

        for entry in sorted(self._entries, key=lambda item: item.metric_id):
            deny_reason = self._is_eligible(
                entry,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                as_of=as_of,
                allowed_bindings=allowed_bindings,
            )
            if deny_reason is not None:
                excluded.append(MetricExclusion(entry.metric_id, deny_reason))
                continue

            # 精确命中名称或别称
            names = (entry.name, *entry.aliases)
            if any(n and n.casefold() in query_lower for n in names):
                exact_hits.append(entry)
                continue

            # 词项重合度补充排序（稳定 ID 打破平局）
            entry_tokens = _tokenize(
                f"{entry.name} {' '.join(entry.aliases)} {entry.subject} {entry.definition}"
            )
            overlap = len(query_tokens.intersection(entry_tokens))
            if overlap >= 2:
                scored_hits.append((overlap, entry.metric_id, entry))

        candidates: list[MetricEntry] = []
        if exact_hits:
            candidates = exact_hits
        elif scored_hits:
            max_score = max(item[0] for item in scored_hits)
            candidates = [item[2] for item in scored_hits if item[0] == max_score]

        if not candidates:
            return MetricMatchResult(
                status="gap",
                dictionary_digest=self.digest,
                excluded=tuple(excluded),
            )

        # 检查派生依赖是否均已授权
        verified: list[MetricEntry] = []
        dep_map: dict[str, MetricEntry] = {}
        for cand in candidates:
            deps_ok = True
            local_deps: list[MetricEntry] = []
            stack = list(cand.depends_on)
            seen_deps: set[str] = set()
            while stack:
                dep_id = stack.pop()
                if dep_id in seen_deps:
                    continue
                seen_deps.add(dep_id)
                dep_entry = self._by_id.get(dep_id)
                if dep_entry is None:
                    deps_ok = False
                    break
                dep_deny = self._is_eligible(
                    dep_entry,
                    tenant_id=tenant_id,
                    workspace_id=workspace_id,
                    as_of=as_of,
                    allowed_bindings=allowed_bindings,
                )
                if dep_deny is not None:
                    deps_ok = False
                    excluded.append(MetricExclusion(cand.metric_id, "dependency_unavailable"))
                    break
                local_deps.append(dep_entry)
                stack.extend(dep_entry.depends_on)
            if deps_ok:
                verified.append(cand)
                for dep in local_deps:
                    dep_map[dep.metric_id] = dep

        if not verified:
            return MetricMatchResult(
                status="gap",
                dictionary_digest=self.digest,
                excluded=tuple(excluded),
            )

        if len(verified) > 1:
            # 若多个候选在单位、对象或定义上存在实质差异，返回歧义让模型澄清，不私自拍板
            signatures = {(c.definition, c.unit, c.grain, c.subject) for c in verified}
            if len(signatures) > 1:
                return MetricMatchResult(
                    status="ambiguous",
                    dictionary_digest=self.digest,
                    ambiguous=tuple(sorted(verified, key=lambda x: x.metric_id)),
                    excluded=tuple(excluded),
                )

        chosen = sorted(verified, key=lambda x: x.metric_id)[0]
        deps_ordered = tuple(dep_map[k] for k in sorted(dep_map) if k != chosen.metric_id)
        return MetricMatchResult(
            status="adopted",
            dictionary_digest=self.digest,
            adopted=(chosen,),
            dependencies=deps_ordered,
            excluded=tuple(excluded),
        )
