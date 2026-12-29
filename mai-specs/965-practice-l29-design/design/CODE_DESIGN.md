# 第 29 课｜供评审代码设计附录（CODE_DESIGN）

> Feature：967 | 所属主方案：[TECH_DESIGN.md](TECH_DESIGN.md) | 关联专题：[SKILL_SOP_AND_TUNING.md](SKILL_SOP_AND_TUNING.md) | 状态：设计示意（待评审后进入实施）

[返回主技术方案](TECH_DESIGN.md) ｜ [返回需求简报](../BRIEF.md)

本附录提供 [TECH_DESIGN.md](TECH_DESIGN.md) 中五个核心高风险模块的代表性代码设计，用于审查并发幂等性、只读隔离边界、Prefix Cache 恒定不变量、路径穿越防护与权限复核语义。所有代码片段均为设计示意，实施阶段须补齐完整单元测试与集成验证。

---

## 1. 不可变代次原子同步器与 NAS 只读挂载

**对应文件**：
- 拟新增：`apps/agent/src/compass_agent/skills/bundle_sync.py`
- 拟修改：`deploy/sandbox/ganesha.py`、`apps/agent/src/compass_agent/tools/sandbox/client.py`

**重点审查问题**：
1. 两个以上 Agent Worker 同时处理绑定同一新发布 `PromptGeneration` 的请求时，是否会出现读到未写完的 `SKILL.md` 或因 `FileExistsError` 失败？
2. OpenSandbox 容器是否有任何途径篡改 `/mnt/skills` 下的内置技能资产，或被 `collector.py clean("/workspace")` 误清空？

```python
# 拟新增：apps/agent/src/compass_agent/skills/bundle_sync.py（设计示意）
from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from sqlalchemy.orm import Session

from compass_agent.promptops.reader import PromptReader

SKILL_PREFIX = "skills/"
READY_MARKER = ".ready.json"


def generation_dir_name(generation: int, manifest_digest: str) -> str:
    return f"g{generation}_{manifest_digest[:12]}"


def _fsync_tree(directory: Path) -> None:
    for root, dirs, files in os.walk(directory):
        root_path = Path(root)
        for filename in files:
            fd = os.open(root_path / filename, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        dir_fd = os.open(root_path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


class SkillBundleSyncer:
    """Materialize immutable PromptGeneration skill trees onto namespace-partitioned local/NAS storage."""

    def __init__(self, bundle_root: Path) -> None:
        # Namespace-partitioned root: builtin/ today; market/ and tenant/ reserved for future marketplace expansion
        self.generations_root = bundle_root / "builtin"
        self._verified_dirs: set[str] = set()

    def ensure_materialized(self, tx: Session, generation: int) -> Path:
        info = PromptReader.describe(tx, generation)
        dir_name = generation_dir_name(generation, info.manifest_digest)
        target = self.generations_root / dir_name

        # Fast path: O(1) memory hit + marker check without locking
        if dir_name in self._verified_dirs and (target / READY_MARKER).is_file():
            return target
        if self._verify_ready_marker(target, generation, info.manifest_digest):
            self._verified_dirs.add(dir_name)
            return target

        self.generations_root.mkdir(parents=True, exist_ok=True)
        published = PromptReader.published_paths(tx, generation)
        skill_paths = tuple(sorted(p for p in published if p.startswith(SKILL_PREFIX)))
        loaded = PromptReader.load_exact(tx, generation, skill_paths) if skill_paths else ()

        staging = self.generations_root / f".staging_{dir_name}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        staging.mkdir(parents=True, exist_ok=False)
        try:
            checksums: dict[str, dict[str, object]] = {}
            for item in loaded:
                rel = item.path.removeprefix(SKILL_PREFIX)
                dest = (staging / rel).resolve()
                if staging.resolve() not in dest.parents:
                    raise ValueError(f"Unsafe skill relative path: {item.path}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                raw = item.body.encode("utf-8")
                dest.write_bytes(raw)
                os.chmod(dest, 0o444)
                checksums[rel] = {
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "bytes": len(raw),
                    "version": item.version,
                }
            marker = {
                "generation": generation,
                "manifestDigest": info.manifest_digest,
                "files": checksums,
            }
            (staging / READY_MARKER).write_text(
                json.dumps(marker, sort_keys=True, ensure_ascii=False), encoding="utf-8"
            )
            _fsync_tree(staging)
            try:
                os.replace(staging, target)
            except OSError:
                # Another replica materialized the exact immutable generation concurrently
                if not self._verify_ready_marker(target, generation, info.manifest_digest):
                    raise
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

        parent_fd = os.open(self.generations_root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
        self._verified_dirs.add(dir_name)
        return target

    @staticmethod
    def _verify_ready_marker(target: Path, generation: int, manifest_digest: str) -> bool:
        marker_file = target / READY_MARKER
        if not marker_file.is_file():
            return False
        try:
            payload = json.loads(marker_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return (
            payload.get("generation") == generation
            and payload.get("manifestDigest") == manifest_digest
        )
```

```python
# 拟修改：deploy/sandbox/ganesha.py 关键增量（只读导出 /skills，下设 builtin/ 命名空间分区，与可写 /slots 物理隔离）
skills_export = Path("/exports/skills")
(skills_export / "builtin").mkdir(parents=True, exist_ok=True)
os.chown(skills_export, 1000, 1000)
config += f'''EXPORT {{ Export_Id = 900; Path = "{skills_export}"; Pseudo = "/skills";
 Access_Type = RO; Squash = All_Squash; Anonymous_uid = 1000; Anonymous_gid = 1000;
 Protocols = 4; Transports = TCP; SecType = sys; FSAL {{ Name = VFS; }} }}\n'''
```

---

## 2. 多维可见性裁剪与三级渐进式加载核心逻辑

**对应文件**：
- 拟新增：`apps/agent/src/compass_agent/skills/naming.py`、`skills/runtime.py`、`tools/builtin/load_skill/__init__.py`
- 拟修改：`apps/agent/src/compass_agent/context_runtime/tool_assembly.py`、`pipeline.py`

**重点审查问题**：
1. 面向未来市场扩展的 `<namespace>:<slug>` 命名归一化是否确保内建短名直通且绝不被外部重名劫持？
2. 租户 `scope_profile` 与用户硬权限是否在 `/` 手动指定、场景路由和模型自发 `load_skill(skill_id, path?)` 三条入口前均得到无差别强制执行？
3. 同一个工作循环中调用 `load_skill(skill_id, path?)` 后，历史首条 `system` 消息字节是否保持恒定以保护 Prefix Cache？同 Run 重复读取同一 L3 文件是否被有效去重？

```python
# 拟新增：apps/agent/src/compass_agent/skills/runtime.py（含命名归一化与单工具 L2/L3 加载，设计示意）
from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from compass_agent.context_runtime.source_access import read_private, save_private
from compass_agent.skills.package import SkillManifest, load_generation_manifests
from compass_agent.tools.errors import ActionableToolError, ActionableToolRejected

MAX_ACTIVE_SKILLS_PER_RUN = 2
SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
SUBPATH_RE = re.compile(r"^(references|templates|scripts)/[a-z0-9_]+(\.[a-z0-9]+)?$")
RESERVED_SLUG_PREFIXES = (
    "builtin_", "compass_", "system_", "market_", "plugin_", "tenant_", "user_", "mcp_", "workflow_"
)
FUTURE_NAMESPACES = frozenset({"market", "tenant", "user"})


def normalize_skill_id(raw_id: str) -> str:
    """Normalize bare builtin slug or qualified '<namespace>:<slug>' into canonical ID."""
    token = raw_id.strip()
    namespace, slug = ("builtin", token) if ":" not in token else token.split(":", 1)
    if namespace in FUTURE_NAMESPACES:
        raise ActionableToolRejected(
            ActionableToolError(
                "skill_namespace_unsupported",
                "permission_denied",
                f"命名空间 '{namespace}:' 为后续插件市场预留能力。",
                field="skill_id",
                next_action="请仅使用当前工作区已启用的 'builtin:' 内置技能。",
            )
        )
    if namespace != "builtin" or not SLUG_RE.fullmatch(slug) or slug.startswith(RESERVED_SLUG_PREFIXES):
        raise ActionableToolRejected(
            ActionableToolError(
                "invalid_skill_identifier",
                "fix_arguments",
                "技能标识格式不合法。",
                field="skill_id",
                next_action="请从系统提示词 available_skills 中复制合法内置技能标识。",
            )
        )
    return f"builtin:{slug}"


@dataclass(frozen=True, slots=True)
class SkillEligibilityResult:
    eligible: dict[str, SkillManifest]
    excluded: tuple[tuple[str, str], ...]
    slash_preloaded: tuple[str, ...]
    scene_hinted: tuple[str, ...]
    l1_catalog_markdown: str


def resolve_eligible_skills(
    manifests: dict[str, SkillManifest],
    *,
    scope_profile: str,
    task: str,
    scene_id: str,
    caller_role: str,
    capability_grants: frozenset[str],
    requested_skill_ids: tuple[str, ...],
) -> SkillEligibilityResult:
    if caller_role == "subagent":
        return SkillEligibilityResult(
            {}, tuple((k, "subagent_role") for k in manifests), (), (), ""
        )

    eligible: dict[str, SkillManifest] = {}
    excluded: list[tuple[str, str]] = []

    for canonical_id, spec in sorted(manifests.items()):
        if scope_profile not in spec.allowed_scopes:
            excluded.append((canonical_id, "scope_profile"))
            continue
        if not set(spec.required_capabilities).issubset(capability_grants):
            excluded.append((canonical_id, "permission"))
            continue
        eligible[canonical_id] = spec

    normalized_requests: list[str] = []
    for raw in requested_skill_ids:
        cid = raw if ":" in raw else f"builtin:{raw}"
        if cid in eligible and cid not in normalized_requests:
            normalized_requests.append(cid)
    slash_preloaded = tuple(normalized_requests[:MAX_ACTIVE_SKILLS_PER_RUN])

    scene_hinted = tuple(
        cid
        for cid, spec in eligible.items()
        if cid not in slash_preloaded
        and task in spec.applicable_tasks
        and scene_id in spec.auto_hint_scenes
    )

    if not eligible:
        return SkillEligibilityResult(eligible, tuple(excluded), (), (), "")

    lines = ["## 可用内置场景技能（<available_skills>）"]
    for cid, spec in eligible.items():
        lines.append(
            f"- `{spec.slug}`（全限定 `{cid}` · {spec.title}）：{spec.summary} 触发边界：{spec.when_to_use}"
        )
    if scene_hinted:
        joined = ", ".join(f'`{eligible[cid].slug}`' for cid in scene_hinted)
        lines.append(
            f"\n> 场景路由提示：当前任务高度匹配 {joined}，若需开展多维原因排查请首轮调用 `load_skill`。"
        )
    return SkillEligibilityResult(
        eligible=eligible,
        excluded=tuple(excluded),
        slash_preloaded=slash_preloaded,
        scene_hinted=scene_hinted,
        l1_catalog_markdown="\n".join(lines),
    )


def execute_load_skill_sync(
    journal, tx, run, exec_path: str, skill_id: str, sub_path: str | None = None
) -> dict[str, object]:
    canonical_id = normalize_skill_id(skill_id)
    entry_state = read_private(journal.store, tx, run.id, f"skills/v1/work-entry/{exec_path}") or {}
    eligible_ids: list[str] = entry_state.get("eligible_ids", [])
    generation: int = entry_state["generation"]
    manifests = load_generation_manifests(tx, generation)

    if canonical_id not in eligible_ids or canonical_id not in manifests:
        raise ActionableToolRejected(
            ActionableToolError(
                "skill_not_available",
                "fix_arguments",
                "目标技能不在当前工作区可见池内。",
                field="skill_id",
                candidates=tuple(manifests[i].slug for i in eligible_ids if i in manifests)[:8],
                next_action="请从系统提示词 available_skills 中选择获准的内置技能标识，或直接用现有查询工具作答。",
            )
        )

    state_key = f"skills/v1/activated/{exec_path}"
    active_state = read_private(journal.store, tx, run.id, state_key) or {
        "activated": [],
        "read_refs": {},
        "completion_retried": False,
    }
    activated: list[str] = list(active_state["activated"])
    spec = manifests[canonical_id]

    if canonical_id not in activated and len(activated) >= MAX_ACTIVE_SKILLS_PER_RUN:
        raise ActionableToolRejected(
            ActionableToolError(
                "skill_activation_limit",
                "permission_denied",
                f"单次运行最多同时激活 {MAX_ACTIVE_SKILLS_PER_RUN} 个内置技能。",
                field="skill_id",
                candidates=tuple(activated),
                next_action="请继续完成已激活技能的分析流程。",
            )
        )

    # Mode 1: Omit `path` -> L2 SKILL.md activation + directory listing
    if not sub_path or not sub_path.strip():
        if canonical_id in activated:
            return {
                "status": "already_active",
                "skillId": canonical_id,
                "slug": spec.slug,
                "generation": generation,
                "availableFiles": list(spec.reference_files),
                "nextAction": "该技能已在当前轮次激活，请直接按已加载规程推进，需要子手册时传入 path 参数。",
            }
        activated.append(canonical_id)
        active_state["activated"] = activated
        save_private(journal.store, tx, run, state_key, active_state, [])
        return {
            "status": "activated",
            "skillId": canonical_id,
            "slug": spec.slug,
            "title": spec.title,
            "generation": generation,
            "body": spec.body_markdown,
            "availableFiles": list(spec.reference_files),
            "sandboxMountPath": f"/mnt/skills/builtin/{spec.generation_dir}/{spec.slug}",
            "recommendedTools": list(spec.recommended_tools),
            "nextAction": "请先执行第 1 步锁定指标口径，随后调用 load_skill(skill_id, path='references/...') 读取唯一匹配的参考手册。",
        }

    # Mode 2: Provide `path` -> L3 sub-resource read with strict whitelist & run-level dedup
    normalized = sub_path.strip().lstrip("/")
    if not SUBPATH_RE.fullmatch(normalized) or normalized not in spec.files_by_relpath:
        raise ActionableToolRejected(
            ActionableToolError(
                "invalid_skill_path",
                "fix_arguments",
                "子资源路径不在该技能包白名单内。",
                field="path",
                candidates=tuple(spec.files_by_relpath.keys())[:8],
                next_action="请从 candidates 中选择合法的 references/*.md 或 templates/*.md。",
            )
        )

    if canonical_id not in activated:
        activated.append(canonical_id)
        active_state["activated"] = activated

    read_map: dict[str, list[str]] = dict(active_state.get("read_refs", {}))
    already = list(read_map.get(canonical_id, []))
    if normalized in already:
        return {
            "status": "already_loaded_in_run",
            "skillId": canonical_id,
            "path": normalized,
            "nextAction": "该参考手册已在本轮前序步骤完整加载，请直接依据已有算式与排查树继续执行，避免重复消耗上下文。",
        }

    already.append(normalized)
    read_map[canonical_id] = already
    active_state["read_refs"] = read_map
    save_private(journal.store, tx, run, state_key, active_state, [])
    return {
        "status": "loaded",
        "skillId": canonical_id,
        "path": normalized,
        "content": spec.files_by_relpath[normalized],
    }
```

---

## 3. 有界完成度核验器

**对应文件**：`apps/agent/src/compass_agent/skills/completion.py`（由 `tools/builtin/final_answer` 交付门禁调用）

**重点审查问题**：是否能确保零大模型额外评审耗时、兼容权限受限降级场景（如 CA-12），且绝对不会引发超过 1 次的死循环打回？

```python
# 拟新增：apps/agent/src/compass_agent/skills/completion.py（设计示意）
from __future__ import annotations

from compass_agent.tools.errors import ActionableToolError, ActionableToolRejected

CHECK_LABELS = {
    "metric_baseline_locked": "尚未调用 resolve_semantics / query_metric 或 database_query 锁定异动指标口径与基线数值",
    "multidimensional_or_mix_decomposed": "尚未执行多维下钻或通过 python_analysis 分离纯率效应与结构移位效应（且无权限受限回执）",
    "cross_source_document_checked": "尚未调用 search_documents 核查同期大促、调价或供应链公告（排除伪相关干扰）",
}


def verify_skill_completion(
    *,
    required_checks: tuple[str, ...],
    completed_tool_receipts: list[dict[str, object]],
    already_retried: bool,
    remaining_steps: int,
    available_tool_names: frozenset[str],
) -> list[str]:
    """Return missing check codes; raise bounded ActionableToolRejected at most once per Run."""
    if not required_checks or already_retried or remaining_steps <= 1:
        return []

    called_ok = {
        str(r["tool_name"])
        for r in completed_tool_receipts
        if r.get("status") in {"ok", "empty"}
    }
    permission_witness = any(
        r.get("reason_code") in {"forbidden", "source_access_denied", "semantic_unbound"}
        for r in completed_tool_receipts
    )
    query_call_count = sum(
        1
        for r in completed_tool_receipts
        if r.get("tool_name") in {"query_metric", "database_query"}
        and r.get("status") == "ok"
    )

    missing: list[str] = []
    for check in required_checks:
        if check == "metric_baseline_locked":
            if not (called_ok & {"resolve_semantics", "query_metric", "database_query"}):
                missing.append(check)
        elif check == "multidimensional_or_mix_decomposed":
            if not (
                "python_analysis" in called_ok
                or query_call_count >= 2
                or permission_witness
            ):
                missing.append(check)
        elif check == "cross_source_document_checked":
            if "search_documents" in available_tool_names and "search_documents" not in called_ok:
                missing.append(check)

    if missing:
        descriptions = [CHECK_LABELS.get(code, code) for code in missing]
        raise ActionableToolRejected(
            ActionableToolError(
                "skill_completion_incomplete",
                "switch_tool",
                "提交最终归因报告前缺少必检分析步骤。",
                candidates=tuple(missing),
                next_action="请先补齐以下必检步骤（仅提示一次）：" + "；".join(descriptions),
            )
        )
    return []
```

---

## 4. Sandbox 多产物采集与血缘权限复核

**对应文件**：`deploy/sandbox/collector.py`、`apps/agent/src/compass_agent/tools/artifacts.py`、`runtime/store.py`

**重点审查问题**：收集多模态产物（`.md`、`.csv`、`.png`、`.json`）时是否严格限制单文件与单步总字节数（对齐 `shared.py` `2 MiB` 采集信封上限）、阻断软硬链接越界，并复用 `store.artifact` 内置 `require_run_sources`？

```python
# 拟修改：deploy/sandbox/collector.py 关键扩展片段（落实评审 F-02，设计示意）
ALLOWED_ARTIFACTS = {
    ".png": ("image/png", 512 * 1024),
    ".csv": ("text/csv", 256 * 1024),
    ".md": ("text/markdown", 256 * 1024),
    ".json": ("application/json", 256 * 1024),
}
MAX_SANDBOX_ARTIFACTS = 4
MAX_STEP_RAW_BYTES = 1200 * 1024


def collect_named_artifacts(exec_dir_fd: int) -> list[dict[str, object]]:
    try:
        art_fd = os.open("artifacts", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=exec_dir_fd)
    except FileNotFoundError:
        return []
    collected: list[dict[str, object]] = []
    total_raw = 0
    try:
        names = sorted(os.listdir(art_fd))
        if len(names) > MAX_SANDBOX_ARTIFACTS:
            raise ValueError("artifact count limit")
        for filename in names:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", filename):
                raise ValueError("invalid artifact filename")
            ext = os.path.splitext(filename)[1].lower()
            if ext not in ALLOWED_ARTIFACTS:
                raise ValueError("unsupported artifact media type")
            media_type, byte_limit = ALLOWED_ARTIFACTS[ext]
            fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=art_fd)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size == 0 or st.st_size > byte_limit:
                    raise ValueError("invalid artifact stat")
                raw = os.read(fd, byte_limit + 1)
                if len(raw) > byte_limit or total_raw + len(raw) > MAX_STEP_RAW_BYTES:
                    raise ValueError("artifact size exceeded")
                total_raw += len(raw)
            finally:
                os.close(fd)
            if ext in {".csv", ".md"}:
                raw.decode("utf-8")  # Strict UTF-8 check
            elif ext == ".json":
                json.loads(raw.decode("utf-8"))
            collected.append(
                {
                    "name": filename,
                    "mediaType": media_type,
                    "dataBase64": base64.b64encode(raw).decode("ascii"),
                }
            )
        return collected
    finally:
        os.close(art_fd)
```

---

## 5. 前端 `/` 技能命令菜单与 ContextOps Skill 观测契约

**对应文件**：
- 拟新增：`apps/web/src/client/analysis-skill-commands.ts`
- 拟修改：`apps/agent/src/compass_agent/context_ops/analytics.py`

```typescript
// 拟新增：apps/web/src/client/analysis-skill-commands.ts（设计示意）
import type { RunConstraints } from "./analysis-run";

export type AvailableSkillItem = {
  id: string;
  title: string;
  slashCommand: string; // 如 "/attribution"
  summary: string;
};

export type SlashMenuOption =
  | { kind: "skill"; item: AvailableSkillItem }
  | { kind: "goal"; slashCommand: "/goal"; title: string; summary: string };

export function filterSlashOptions(
  input: string,
  skills: readonly AvailableSkillItem[],
  selectedSkillIds: readonly string[] = [],
): SlashMenuOption[] {
  if (!/^\/\S*$/u.test(input)) return [];
  const keyword = input.slice(1).trim().toLowerCase();
  const options: SlashMenuOption[] = [];

  for (const skill of skills) {
    if (selectedSkillIds.includes(skill.id)) continue;
    const cmd = skill.slashCommand.replace(/^\//, "").toLowerCase();
    if (
      !keyword ||
      cmd.startsWith(keyword) ||
      skill.id.toLowerCase().includes(keyword) ||
      skill.title.toLowerCase().includes(keyword)
    ) {
      options.push({ kind: "skill", item: skill });
    }
  }
  if (!keyword || "goal".startsWith(keyword) || "目标模式".includes(keyword)) {
    options.push({
      kind: "goal",
      slashCommand: "/goal",
      title: "Goal · 目标模式",
      summary: "设定目标，确认后持续推进",
    });
  }
  return options;
}

export function withSelectedSkill(
  skillId: string,
  constraints?: RunConstraints,
): RunConstraints {
  const prev = constraints?.toolSelection;
  const nextIds = [...new Set([...(prev?.skillIds ?? []), skillId])].slice(0, 2);
  return {
    ...constraints,
    toolSelection: {
      packs: prev?.packs ?? [],
      workflowIds: prev?.workflowIds ?? [],
      mcpServerIds: prev?.mcpServerIds ?? [],
      skillIds: nextIds,
    },
  };
}
```

```python
# 拟修改：apps/agent/src/compass_agent/context_ops/analytics.py 扩展 Skill 观测聚合（设计示意）
def skills_overview(self, filters: dto.ContextOpsFilter) -> dto.ContextSkillsOverview:
    with Session(self.store.engine) as tx:
        rows = list(tx.execute(self.query(filters).limit(500)))
        summaries, steps, calls, _ = self.dataset(tx, rows)

        trigger_counts: Counter[str] = Counter()
        l1_runs = l2_runs = l3_runs = first_pass_runs = 0
        per_skill: dict[str, dict[str, list[float] | int]] = {}

        for run, _session in rows:
            run_sums = summaries.get(run.id, [])
            if not run_sums:
                continue
            has_l1 = any(bool((s.decisions_json or {}).get("skillAssembly", {}).get("eligible")) for s in run_sums)
            active_set = {sid for s in run_sums for sid in (s.active_skill_ids or [])}
            modes = {s.skill_trigger_mode for s in run_sums if s.skill_trigger_mode != "none"}
            has_l3 = any(
                bool((s.decisions_json or {}).get("skillAssembly", {}).get("read_refs"))
                for s in run_sums
            )
            retried = any(
                bool((s.decisions_json or {}).get("skillAssembly", {}).get("completion_retried"))
                for s in run_sums
            )
            if has_l1:
                l1_runs += 1
            if active_set:
                l2_runs += 1
                mode = next(iter(modes), "model_auto")
                trigger_counts[mode] += 1
                if has_l3:
                    l3_runs += 1
                if run.status == "completed" and not retried:
                    first_pass_runs += 1
            for sid in active_set:
                bucket = per_skill.setdefault(
                    sid, {"runs": 0, "durations": [], "skill_tokens": [], "retried": 0, "artifacts": 0}
                )
                bucket["runs"] = int(bucket["runs"]) + 1
                if ms := milliseconds(run.created_at, run.completed_at):
                    bucket["durations"].append(ms)  # type: ignore[union-attr]
                bucket["skill_tokens"].append(max((s.skill_tokens for s in run_sums), default=0))  # type: ignore[union-attr]
                if retried:
                    bucket["retried"] = int(bucket["retried"]) + 1
                bucket["artifacts"] = int(bucket["artifacts"]) + sum(
                    1
                    for obj in run.public_view.get("objects", {}).values()
                    if obj.get("kind") == "artifact"
                    and (obj.get("value", {}).get("skillId") == sid)
                )

        return dto.ContextSkillsOverview(
            activated_runs=l2_runs,
            trigger_breakdown=counts(trigger_counts),
            funnel=[
                dto.ContextCount(name="l1_exposed", count=l1_runs),
                dto.ContextCount(name="l2_activated", count=l2_runs),
                dto.ContextCount(name="l3_reference_read", count=l3_runs),
                dto.ContextCount(name="first_pass_completed", count=first_pass_runs),
            ],
            skills=[
                dto.SkillMetricRow(
                    skill_id=sid,
                    activated_runs=int(b["runs"]),
                    avg_duration_ms=round(mean(b["durations"])) if b["durations"] else None,  # type: ignore[arg-type]
                    avg_skill_tokens=round(mean(b["skill_tokens"])) if b["skill_tokens"] else 0,  # type: ignore[arg-type]
                    completion_retry_rate=round(int(b["retried"]) / max(1, int(b["runs"])), 4),
                    artifacts_count=int(b["artifacts"]),
                )
                for sid, b in sorted(per_skill.items())
            ],
        )
```
