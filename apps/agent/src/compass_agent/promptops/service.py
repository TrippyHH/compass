"""PromptOps 后台管理写服务与只读查询服务。

核心职责与一致性边界（见 PROMPTOPS_TECH_DESIGN.md §3 与 ASSET_MODEL_UPDATE.md）：
- 所有管理写操作（草稿保存、历史还原草稿、导入、发布、恢复）均通过锁定单例
  ``prompt_head(id=1)`` 串行化提交，并与 ``prompt_command(actor_id, request_id)`` 同事务落库；
- 草稿写入强制双重 CAS（``expected_edit_rev`` + ``base_epoch``）及 ``portable_key`` 碰撞拦截；
- 单文件发布确认摘要仅锁定目标文件与消费关系，不锁全局 Head，允许不同文件并行独立发布；
- 整体发布与整库恢复颁发递增快照号 ``S001/S002/...``，旧格式快照恢复时自动转换为当前资产结构；
- 启动卡片投影（``starter_cards``）严格走 ``PromptReader`` 只读已提交代次，绝不读取草稿或任意路径。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from compass_agent.promptops.catalog import (
    allowed_variables_for_path,
    bundled_files,
    code_tool_definitions,
    current_policy_digest,
    registered_usages,
    required_paths,
    title_for_asset,
    usages_for_path,
    validate_asset_body,
)
from compass_agent.promptops.entities import (
    PromptCommand,
    PromptFile,
    PromptGeneration,
    PromptHead,
    PromptVersion,
)
from compass_agent.promptops.errors import IncompleteGeneration, PromptOpsError
from compass_agent.promptops.imports import (
    ImportChoice,
    execute_bundled_import,
    preview_bundled_import,
)
from compass_agent.promptops.layout import (
    POLICY_VERSION,
    is_legacy_manifest,
    resolve_member_ref,
    set_json_member,
)
from compass_agent.promptops.paths import (
    canonical_hash,
    normalize_path,
    portable_key,
    sha256_text,
    validate_body,
)
from compass_agent.promptops.reader import PromptReader
from compass_agent.promptops.structured import render_tool_description
from compass_agent.promptops.template import TemplateIssue, extract_variables, render_template

ReleaseAction = Literal["file", "all", "restore"]
StarterPurpose = Literal["chat", "test"]

# 公开模型测试启动卡片白名单路径（与 catalog.py 保持一致）
_MODEL_STARTER_PATHS: tuple[str, ...] = (
    "support/starters/models/intent-routing.json",
    "support/starters/models/escalation.json",
    "support/starters/models/severity.json",
    "support/starters/models/multi-question.json",
)
_MODEL_DEFAULTS_PATH = "support/starters/models/generation-defaults.json"
_CHAT_STARTERS_PATH = "support/starters/analysis.json"
_SEMANTIC_STARTERS_PATH = "support/starters/semantic-analysis.json"


def format_snapshot_label(snapshot_no: int | None) -> str | None:
    """将整库快照序号格式化为面向管理员的 S001 风格编号。"""
    if snapshot_no is None:
        return None
    return f"S{snapshot_no:03d}"


def asset_kind_for_path(path: str) -> str:
    """根据规范路径判定前端编辑器模式（Markdown 或四类结构化 JSON）。"""
    if path.startswith("tools/") and path.endswith(".json"):
        return "tool_json"
    if path == "support/routing/scenes.json":
        return "scenes_json"
    if path.startswith("support/starters/") and path.endswith(".json"):
        return "starter_json"
    if path.endswith(".json"):
        return "grouped_json"
    return "markdown"


def _serialize_issue(issue: TemplateIssue) -> dict[str, Any]:
    return {
        "path": issue.path,
        "code": issue.code,
        "message": issue.message,
        "line": issue.line,
        "column": issue.column,
    }


def _serialize_usage(entry: Any) -> dict[str, Any]:
    return {
        "path": entry.path,
        "consumer": entry.consumer,
        "label": entry.label,
        "kind": entry.kind,
        "variables": list(entry.variables),
        "required": entry.required,
    }


def _serialize_variable(spec: Any) -> dict[str, Any]:
    return {
        "name": spec.name,
        "type": spec.value_type,
        "required": spec.required,
        "default": spec.default,
        "maxLength": spec.max_length,
        "description": spec.description,
        "sample": spec.sample,
    }


@dataclass(frozen=True)
class ReleaseTarget:
    """发布或恢复预览/提交的判别目标。"""

    kind: ReleaseAction
    path: str | None = None
    snapshot_no: int | None = None


@dataclass(frozen=True)
class _PlannedNewVersion:
    path: str
    next_version: int
    body: str
    byte_count: int
    sha256: str
    ensure_file_origin: str | None = None


@dataclass(frozen=True)
class _DraftCheck:
    path: str
    edit_rev: int
    draft_base_version: int | None
    draft_base_epoch: int
    actual_active_epoch: int
    actual_active_version: int | None


@dataclass(frozen=True)
class _ReleasePlan:
    """纯计算产出的发布/恢复执行计划，由 preview 与 commit 共享。"""

    target: ReleaseTarget
    confirmation_hash: str
    policy_version: str
    policy_digest: str
    head_generation: int | None
    last_snapshot_no: int
    snapshot_no: int | None
    restored_from_id: int | None
    final_manifest: dict[str, int]
    new_versions: tuple[_PlannedNewVersion, ...]
    drafts_to_consume: tuple[str, ...]
    draft_checks: tuple[_DraftCheck, ...]
    changed_paths: tuple[str, ...]
    no_change: bool
    issues: tuple[TemplateIssue, ...]
    candidate_changes: tuple[dict[str, Any], ...]
    diff_vs_snapshot: dict[str, Any]
    affected_usages: tuple[dict[str, Any], ...]
    converted_from_legacy: bool = False


class PromptOpsService:
    """PromptOps 管理端核心领域服务（仅面向平台管理员 API 与同步脚本）。"""

    def __init__(self, engine: Engine, reader: PromptReader | None = None) -> None:
        self._engine = engine
        self._sessions = sessionmaker(engine, expire_on_commit=False)
        self._reader = reader or PromptReader()

    @property
    def reader(self) -> PromptReader:
        return self._reader

    # ------------------------------------------------------------------
    # 内部查询辅助
    # ------------------------------------------------------------------

    def _lock_head(self, session: Session) -> PromptHead:
        head = session.scalar(select(PromptHead).where(PromptHead.id == 1).with_for_update())
        if head is None:
            raise PromptOpsError("prompt_head_missing", 503)
        return head

    def _read_head(self, session: Session) -> PromptHead:
        head = session.get(PromptHead, 1)
        if head is None:
            raise PromptOpsError("prompt_head_missing", 503)
        return head

    def _generation_row(self, session: Session, generation: int | None) -> PromptGeneration | None:
        if generation is None:
            return None
        return session.get(PromptGeneration, generation)

    def _latest_snapshot(self, session: Session, head: PromptHead) -> PromptGeneration | None:
        if head.last_snapshot_no <= 0:
            return None
        return session.scalar(
            select(PromptGeneration).where(PromptGeneration.snapshot_no == head.last_snapshot_no)
        )

    def _active_manifest(self, session: Session, head: PromptHead) -> dict[str, int]:
        gen = self._generation_row(session, head.generation)
        if gen is None or not isinstance(gen.manifest, dict):
            return {}
        return {str(k): int(v) for k, v in gen.manifest.items()}

    def _load_versions_map(
        self,
        session: Session,
        keys: set[tuple[str, int]],
    ) -> dict[tuple[str, int], PromptVersion]:
        if not keys:
            return {}
        # 分批查询或按路径集合过滤后精配，同时兼容 SQLite 与 PostgreSQL
        paths = sorted({path for path, _ in keys})
        rows = session.scalars(select(PromptVersion).where(PromptVersion.path.in_(paths))).all()
        return {
            (row.path, int(row.version)): row
            for row in rows
            if (row.path, int(row.version)) in keys
        }

    def _draft_status(
        self,
        row: PromptFile,
        active_manifest: Mapping[str, int],
    ) -> str:
        if row.draft_body is None:
            return "none"
        active_ver = active_manifest.get(row.path)
        if row.draft_base_epoch != row.active_epoch or row.draft_base_version != active_ver:
            return "stale"
        if active_ver is None:
            return "new"
        return "draft"

    def _check_idempotency(
        self,
        session: Session,
        actor_id: UUID,
        request_id: UUID,
        input_hash: str,
    ) -> dict[str, Any] | None:
        cmd = session.get(PromptCommand, (actor_id, request_id))
        if cmd is None:
            return None
        if cmd.input_hash != input_hash:
            raise PromptOpsError("request_id_conflict", 409)
        return dict(cmd.receipt)

    def _record_command(
        self,
        session: Session,
        *,
        actor_id: UUID,
        request_id: UUID,
        action: str,
        input_hash: str,
        receipt: dict[str, Any],
        now: datetime,
    ) -> None:
        session.add(
            PromptCommand(
                actor_id=actor_id,
                request_id=request_id,
                action=action,
                input_hash=input_hash,
                receipt=receipt,
                created_at=now,
            )
        )

    # ------------------------------------------------------------------
    # 只读查询：树、详情、历史、快照、回执、启动卡片
    # ------------------------------------------------------------------

    def tree(
        self,
        *,
        prefix: str | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """按目录前缀或关键词游标分页列举提示词资产元数据（不返回大段正文）。"""
        capped_limit = max(1, min(limit, 500))
        norm_prefix = (prefix or "").strip().strip("/")
        query_lower = (q or "").strip().casefold()

        with self._sessions() as session:
            head = self._read_head(session)
            active_manifest = self._active_manifest(session, head)
            all_files = session.scalars(select(PromptFile).order_by(PromptFile.path.asc())).all()
            # 批量读取生效正文以提取可读标题（无草稿时用生效正文首行/title 字段）
            active_keys = {(p, v) for p, v in active_manifest.items()}
            active_versions = self._load_versions_map(session, active_keys)

            draft_count = 0
            filtered: list[dict[str, Any]] = []
            for row in all_files:
                if row.draft_body is not None:
                    draft_count += 1
                if norm_prefix and not (
                    row.path == norm_prefix or row.path.startswith(f"{norm_prefix}/")
                ):
                    continue
                active_ver = active_manifest.get(row.path)
                body_for_title = row.draft_body
                if body_for_title is None and active_ver is not None:
                    ver_row = active_versions.get((row.path, active_ver))
                    body_for_title = ver_row.body if ver_row is not None else ""
                title = title_for_asset(row.path, body_for_title or "")
                if query_lower and (
                    query_lower not in row.path.casefold() and query_lower not in title.casefold()
                ):
                    continue
                usages = usages_for_path(row.path)
                filtered.append(
                    {
                        "path": row.path,
                        "title": title,
                        "origin": row.origin,
                        "assetKind": asset_kind_for_path(row.path),
                        "activeVersion": active_ver,
                        "maxVersion": int(row.max_version),
                        "activeEpoch": int(row.active_epoch),
                        "editRev": int(row.edit_rev),
                        "draftStatus": self._draft_status(row, active_manifest),
                        "usageStatus": "active" if usages else "unwired",
                        "usageCount": len(usages),
                        "updatedAt": row.updated_at.isoformat(),
                    }
                )

            total = len(filtered)
            if cursor:
                filtered = [item for item in filtered if item["path"] > cursor]
            page = filtered[:capped_limit]
            next_cursor = page[-1]["path"] if len(filtered) > capped_limit else None

            return {
                "items": page,
                "nextCursor": next_cursor,
                "total": total,
                "hasBaseline": head.generation is not None,
                "headGeneration": int(head.generation) if head.generation is not None else None,
                "latestSnapshotNo": int(head.last_snapshot_no)
                if head.last_snapshot_no > 0
                else None,
                "latestSnapshotLabel": format_snapshot_label(
                    int(head.last_snapshot_no) if head.last_snapshot_no > 0 else None
                ),
                "draftCount": draft_count,
            }

    def file_detail(self, path: str, *, version: int | None = None) -> dict[str, Any]:
        """读取单个资产详情（当前工作区草稿+生效版，或指定不可变历史版本）。"""
        norm_path = normalize_path(path)
        with self._sessions() as session:
            head = self._read_head(session)
            active_manifest = self._active_manifest(session, head)
            row = session.get(PromptFile, norm_path)
            active_ver = active_manifest.get(norm_path)
            active_ver_row = (
                session.get(PromptVersion, (norm_path, active_ver))
                if active_ver is not None
                else None
            )

            viewing_row: PromptVersion | None = None
            if version is not None:
                if version <= 0:
                    raise PromptOpsError("invalid_version", 422)
                viewing_row = session.get(PromptVersion, (norm_path, version))
                if viewing_row is None:
                    raise PromptOpsError("prompt_version_not_found", 404)
            elif row is None:
                raise PromptOpsError("prompt_file_not_found", 404)

            if viewing_row is not None:
                body = viewing_row.body
                body_sha = viewing_row.sha256
                readonly = True
            else:
                assert row is not None
                if row.draft_body is not None:
                    body = row.draft_body
                elif active_ver_row is not None:
                    body = active_ver_row.body
                else:
                    # 曾经退出生效且无草稿时，回退展示最新历史版本只供查阅
                    latest = session.scalar(
                        select(PromptVersion)
                        .where(PromptVersion.path == norm_path)
                        .order_by(PromptVersion.version.desc())
                        .limit(1)
                    )
                    body = latest.body if latest is not None else ""
                body_sha = sha256_text(body) if body else None
                readonly = False

            kind = asset_kind_for_path(norm_path)
            usages = usages_for_path(norm_path)
            allowed_vars = allowed_variables_for_path(norm_path)
            code_schema: dict[str, Any] | None = None
            if kind == "tool_json":
                tool_name = norm_path.removeprefix("tools/").removesuffix(".json")
                defn = code_tool_definitions().get(tool_name)
                if defn is not None:
                    code_schema = {
                        "toolName": defn.function.name,
                        "parameters": defn.function.parameters,
                    }

            issues = validate_asset_body(norm_path, body) if body else []
            return {
                "path": norm_path,
                "title": title_for_asset(norm_path, body),
                "origin": row.origin if row is not None else "online",
                "assetKind": kind,
                "readonly": readonly,
                "viewingVersion": int(viewing_row.version) if viewing_row is not None else None,
                "viewingMeta": (
                    {
                        "version": int(viewing_row.version),
                        "sha256": viewing_row.sha256,
                        "byteCount": int(viewing_row.byte_count),
                        "createdBy": str(viewing_row.created_by),
                        "createdAt": viewing_row.created_at.isoformat(),
                        "note": viewing_row.note,
                    }
                    if viewing_row is not None
                    else None
                ),
                "body": body,
                "sha256": body_sha,
                "activeVersion": active_ver,
                "activeBody": active_ver_row.body if active_ver_row is not None else None,
                "activeSha256": active_ver_row.sha256 if active_ver_row is not None else None,
                "maxVersion": int(row.max_version) if row is not None else 0,
                "activeEpoch": int(row.active_epoch) if row is not None else 0,
                "editRev": int(row.edit_rev) if row is not None else 0,
                "draftStatus": self._draft_status(row, active_manifest)
                if row is not None
                else "none",
                "draftBody": row.draft_body if row is not None else None,
                "draftBaseVersion": (
                    int(row.draft_base_version)
                    if (row is not None and row.draft_base_version is not None)
                    else None
                ),
                "draftBaseEpoch": (
                    int(row.draft_base_epoch)
                    if (row is not None and row.draft_base_epoch is not None)
                    else None
                ),
                "usageStatus": "active" if usages else "unwired",
                "usages": [_serialize_usage(u) for u in usages],
                "variables": [_serialize_variable(spec) for spec in allowed_vars.values()],
                "codeSchema": code_schema,
                "issues": [_serialize_issue(issue) for issue in issues],
                "updatedAt": row.updated_at.isoformat() if row is not None else None,
                "updatedBy": str(row.updated_by) if row is not None else None,
            }

    def history(
        self,
        path: str,
        *,
        cursor: int | None = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        """按版本倒序分页查询单个文件的不可变发布历史。"""
        norm_path = normalize_path(path)
        capped = max(1, min(limit, 100))
        with self._sessions() as session:
            head = self._read_head(session)
            active_ver = self._active_manifest(session, head).get(norm_path)
            stmt = select(PromptVersion).where(PromptVersion.path == norm_path)
            if cursor is not None:
                stmt = stmt.where(PromptVersion.version < cursor)
            rows = session.scalars(
                stmt.order_by(PromptVersion.version.desc()).limit(capped + 1)
            ).all()
            page = rows[:capped]
            next_cursor = int(page[-1].version) if len(rows) > capped else None
            return {
                "path": norm_path,
                "activeVersion": active_ver,
                "items": [
                    {
                        "path": item.path,
                        "version": int(item.version),
                        "byteCount": int(item.byte_count),
                        "sha256": item.sha256,
                        "createdBy": str(item.created_by),
                        "createdAt": item.created_at.isoformat(),
                        "note": item.note,
                        "isActive": active_ver == int(item.version),
                    }
                    for item in page
                ],
                "nextCursor": next_cursor,
            }

    def snapshots(self, *, cursor: int | None = None, limit: int = 30) -> dict[str, Any]:
        """按快照号倒序分页查询全部整库快照（S001/S002/...）。"""
        capped = max(1, min(limit, 100))
        with self._sessions() as session:
            head = self._read_head(session)
            stmt = select(PromptGeneration).where(PromptGeneration.snapshot_no.is_not(None))
            if cursor is not None:
                stmt = stmt.where(PromptGeneration.snapshot_no < cursor)
            rows = session.scalars(
                stmt.order_by(PromptGeneration.snapshot_no.desc()).limit(capped + 1)
            ).all()
            page = rows[:capped]
            next_cursor = (
                int(page[-1].snapshot_no)
                if len(rows) > capped and page[-1].snapshot_no is not None
                else None
            )

            restored_ids = {
                int(row.restored_from_id) for row in page if row.restored_from_id is not None
            }
            restored_map: dict[int, int | None] = {}
            if restored_ids:
                restored_rows = session.scalars(
                    select(PromptGeneration).where(PromptGeneration.id.in_(restored_ids))
                ).all()
                restored_map = {
                    int(r.id): (int(r.snapshot_no) if r.snapshot_no is not None else None)
                    for r in restored_rows
                }

            return {
                "headGeneration": int(head.generation) if head.generation is not None else None,
                "latestSnapshotNo": int(head.last_snapshot_no)
                if head.last_snapshot_no > 0
                else None,
                "items": [
                    {
                        "snapshotNo": int(row.snapshot_no or 0),
                        "label": format_snapshot_label(int(row.snapshot_no or 0)),
                        "generation": int(row.id),
                        "parentId": int(row.parent_id) if row.parent_id is not None else None,
                        "action": row.action,
                        "restoredFromId": (
                            int(row.restored_from_id) if row.restored_from_id is not None else None
                        ),
                        "restoredFromSnapshotNo": (
                            restored_map.get(int(row.restored_from_id))
                            if row.restored_from_id is not None
                            else None
                        ),
                        "manifestDigest": row.manifest_digest,
                        "policyVersion": row.policy_version,
                        "policyDigest": row.policy_digest,
                        "fileCount": len(row.manifest) if isinstance(row.manifest, dict) else 0,
                        "isLegacyLayout": is_legacy_manifest(
                            {str(k): int(v) for k, v in row.manifest.items()}
                        ),
                        "isCurrent": head.generation == row.id,
                        "createdBy": str(row.created_by),
                        "createdAt": row.created_at.isoformat(),
                        "note": row.note,
                    }
                    for row in page
                ],
                "nextCursor": next_cursor,
            }

    def snapshot_detail(
        self,
        snapshot_no: int,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """分页查看某个整库快照的完整文件版本清单，并附相对当前生效版的差异摘要。"""
        if snapshot_no <= 0:
            raise PromptOpsError("invalid_snapshot_no", 422)
        capped = max(1, min(limit, 500))
        with self._sessions() as session:
            row = session.scalar(
                select(PromptGeneration).where(PromptGeneration.snapshot_no == snapshot_no)
            )
            if row is None:
                raise PromptOpsError("prompt_snapshot_not_found", 404)
            head = self._read_head(session)
            active_manifest = self._active_manifest(session, head)
            snap_manifest = {str(k): int(v) for k, v in row.manifest.items()}
            sorted_paths = sorted(snap_manifest)
            total = len(sorted_paths)
            if cursor:
                sorted_paths = [p for p in sorted_paths if p > cursor]
            page_paths = sorted_paths[:capped]
            next_cursor = page_paths[-1] if len(sorted_paths) > capped else None

            diff = self._manifest_diff(active_manifest, snap_manifest)
            return {
                "snapshotNo": int(row.snapshot_no or snapshot_no),
                "label": format_snapshot_label(int(row.snapshot_no or snapshot_no)),
                "generation": int(row.id),
                "action": row.action,
                "manifestDigest": row.manifest_digest,
                "policyVersion": row.policy_version,
                "policyDigest": row.policy_digest,
                "isLegacyLayout": is_legacy_manifest(snap_manifest),
                "isCurrent": head.generation == row.id,
                "createdBy": str(row.created_by),
                "createdAt": row.created_at.isoformat(),
                "note": row.note,
                "total": total,
                "items": [
                    {
                        "path": p,
                        "version": snap_manifest[p],
                        "currentVersion": active_manifest.get(p),
                        "changedFromCurrent": active_manifest.get(p) != snap_manifest[p],
                    }
                    for p in page_paths
                ],
                "nextCursor": next_cursor,
                "diffFromCurrent": diff,
            }

    def get_command(self, *, actor_id: UUID, request_id: UUID) -> dict[str, Any]:
        """按 (actor_id, request_id) 查询当前管理员已落库的命令回执。"""
        with self._sessions() as session:
            cmd = session.get(PromptCommand, (actor_id, request_id))
            if cmd is None:
                raise PromptOpsError("prompt_command_not_found", 404)
            return {
                "requestId": str(cmd.request_id),
                "action": cmd.action,
                "createdAt": cmd.created_at.isoformat(),
                "receipt": dict(cmd.receipt),
            }

    def starter_cards(self, *, purpose: StarterPurpose) -> dict[str, Any]:
        """通过 PromptReader 从当前已提交代次返回白名单业务启动卡片（严禁读取草稿）。"""
        with self._sessions() as session:
            generation = self._reader.pin_current(session)
            if purpose == "chat":
                (prompt,) = self._reader.load_exact(session, generation, (_CHAT_STARTERS_PATH,))
                payload = json.loads(prompt.body)
                groups: list[dict[str, Any]] = []
                # 优先前置第 22 课语义治理课堂卡片（兼容尚未包含该文件的 L21 历史快照）
                try:
                    (sem_prompt,) = self._reader.load_exact(
                        session, generation, (_SEMANTIC_STARTERS_PATH,)
                    )
                    sem_payload = json.loads(sem_prompt.body)
                    if isinstance(sem_payload.get("groups"), list):
                        groups.extend(sem_payload["groups"])
                except IncompleteGeneration:
                    pass
                if isinstance(payload.get("groups"), list):
                    groups.extend(payload["groups"])
                cards: list[dict[str, Any]] = []
                for group in groups:
                    gid = str(group.get("id", ""))
                    gtitle = str(group.get("title", ""))
                    for card in group.get("cards", []):
                        cards.append(
                            {
                                "id": str(card.get("id", "")),
                                "title": str(card.get("title", "")),
                                "text": str(card.get("text", "")),
                                "groupId": gid,
                                "groupTitle": gtitle,
                                "constraints": card.get("constraints"),
                            }
                        )
                return {
                    "purpose": "chat",
                    "generation": generation,
                    "savedWorkflowTemplate": str(payload.get("saved-workflow", "")),
                    "groups": groups,
                    "cards": cards,
                }

            all_paths = (*_MODEL_STARTER_PATHS, _MODEL_DEFAULTS_PATH)
            prompts = self._reader.load_exact(session, generation, all_paths)
            by_path = {item.path: json.loads(item.body) for item in prompts}
            presets = [by_path[path] for path in _MODEL_STARTER_PATHS]
            defaults = by_path[_MODEL_DEFAULTS_PATH]
            cards = [
                {
                    "id": str(item.get("id", "")),
                    "title": str(item.get("title", "")),
                    "text": str(item.get("state", "")),
                    "description": str(item.get("description", "")),
                }
                for item in presets
            ]
            return {
                "purpose": "test",
                "generation": generation,
                "presets": presets,
                "generationDefaults": defaults,
                "cards": cards,
            }

    # ------------------------------------------------------------------
    # 草稿写入与试填预览
    # ------------------------------------------------------------------

    def save_draft(
        self,
        *,
        path: str,
        body: str,
        expected_edit_rev: int,
        base_epoch: int,
        request_id: UUID,
        actor_id: UUID,
    ) -> dict[str, Any]:
        """保存或新建单文件草稿（双重 CAS 校验，工具/场景 JSON 阻断非法结构篡改）。"""
        norm_path = normalize_path(path)
        byte_count = validate_body(body)
        if expected_edit_rev < 0 or base_epoch < 0:
            raise PromptOpsError("invalid_cas_bounds", 422)

        # AC-A4：工具与场景结构化资产在保存阶段即严格拒绝不可变结构或非法示例修改
        issues = validate_asset_body(norm_path, body)
        kind = asset_kind_for_path(norm_path)
        if kind in {"tool_json", "scenes_json"} and issues:
            raise PromptOpsError(
                issues[0].code,
                422,
                detail={
                    "path": norm_path,
                    "issues": [_serialize_issue(i) for i in issues],
                    "message": issues[0].message,
                },
            )

        body_sha = sha256_text(body)
        input_hash = canonical_hash(
            {
                "action": "save_draft",
                "path": norm_path,
                "bodySha256": body_sha,
                "expectedEditRev": expected_edit_rev,
                "baseEpoch": base_epoch,
            }
        )

        with self._sessions.begin() as session:
            head = self._lock_head(session)
            cached = self._check_idempotency(session, actor_id, request_id, input_hash)
            if cached is not None:
                return cached

            active_manifest = self._active_manifest(session, head)
            active_ver = active_manifest.get(norm_path)
            now = datetime.now(UTC)

            row = session.get(PromptFile, norm_path)
            pkey = portable_key(norm_path)
            if row is None:
                # 校验跨平台大小写/归一化碰撞
                collision = session.scalar(
                    select(PromptFile).where(PromptFile.portable_key == pkey)
                )
                if collision is not None:
                    raise PromptOpsError(
                        "path_case_collision",
                        409,
                        detail={"path": norm_path, "existingPath": collision.path},
                    )
                if expected_edit_rev != 0 or base_epoch != 0:
                    raise PromptOpsError(
                        "version_conflict",
                        409,
                        detail={
                            "path": norm_path,
                            "expectedEditRev": expected_edit_rev,
                            "actualEditRev": 0,
                            "actualActiveEpoch": 0,
                        },
                        current_version=0,
                    )
                row = PromptFile(
                    path=norm_path,
                    portable_key=pkey,
                    origin="online",
                    edit_rev=1,
                    max_version=0,
                    active_epoch=0,
                    draft_body=body,
                    draft_base_version=None,
                    draft_base_epoch=0,
                    last_import_body=None,
                    last_import_hash=None,
                    updated_by=actor_id,
                    updated_at=now,
                )
                session.add(row)
            else:
                if int(row.edit_rev) != expected_edit_rev:
                    raise PromptOpsError(
                        "version_conflict",
                        409,
                        detail={
                            "path": norm_path,
                            "expectedEditRev": expected_edit_rev,
                            "actualEditRev": int(row.edit_rev),
                            "actualActiveEpoch": int(row.active_epoch),
                            "activeVersion": active_ver,
                        },
                        current_version=int(row.edit_rev),
                    )
                if int(row.active_epoch) != base_epoch:
                    active_row = (
                        session.get(PromptVersion, (norm_path, active_ver))
                        if active_ver is not None
                        else None
                    )
                    raise PromptOpsError(
                        "base_changed",
                        409,
                        detail={
                            "path": norm_path,
                            "expectedBaseEpoch": base_epoch,
                            "actualActiveEpoch": int(row.active_epoch),
                            "actualEditRev": int(row.edit_rev),
                            "activeVersion": active_ver,
                            "activeBody": active_row.body if active_row is not None else None,
                        },
                        current_version=int(row.edit_rev),
                    )
                row.draft_body = body
                row.draft_base_version = active_ver
                row.draft_base_epoch = int(row.active_epoch)
                row.edit_rev = int(row.edit_rev) + 1
                row.updated_by = actor_id
                row.updated_at = now

            receipt = {
                "action": "save_draft",
                "requestId": str(request_id),
                "path": norm_path,
                "editRev": int(row.edit_rev),
                "draftBaseVersion": (
                    int(row.draft_base_version) if row.draft_base_version is not None else None
                ),
                "draftBaseEpoch": int(row.draft_base_epoch or 0),
                "draftStatus": self._draft_status(row, active_manifest),
                "sha256": body_sha,
                "byteCount": byte_count,
                "issues": [_serialize_issue(i) for i in issues],
            }
            self._record_command(
                session,
                actor_id=actor_id,
                request_id=request_id,
                action="save_draft",
                input_hash=input_hash,
                receipt=receipt,
                now=now,
            )
            return receipt

    def draft_from_version(
        self,
        *,
        path: str,
        version: int,
        expected_edit_rev: int,
        base_epoch: int,
        request_id: UUID,
        actor_id: UUID,
    ) -> dict[str, Any]:
        """从指定历史不可变版本恢复正文至草稿（不直接生效，需管理员复核后发布）。"""
        norm_path = normalize_path(path)
        if version <= 0 or expected_edit_rev < 0 or base_epoch < 0:
            raise PromptOpsError("invalid_version", 422)

        input_hash = canonical_hash(
            {
                "action": "draft_from_version",
                "path": norm_path,
                "version": version,
                "expectedEditRev": expected_edit_rev,
                "baseEpoch": base_epoch,
            }
        )

        with self._sessions.begin() as session:
            head = self._lock_head(session)
            cached = self._check_idempotency(session, actor_id, request_id, input_hash)
            if cached is not None:
                return cached

            ver_row = session.get(PromptVersion, (norm_path, version))
            if ver_row is None:
                raise PromptOpsError("prompt_version_not_found", 404)
            row = session.get(PromptFile, norm_path)
            if row is None:
                raise PromptOpsError("prompt_file_not_found", 404)

            active_manifest = self._active_manifest(session, head)
            active_ver = active_manifest.get(norm_path)
            if int(row.edit_rev) != expected_edit_rev:
                raise PromptOpsError(
                    "version_conflict",
                    409,
                    detail={
                        "path": norm_path,
                        "expectedEditRev": expected_edit_rev,
                        "actualEditRev": int(row.edit_rev),
                        "actualActiveEpoch": int(row.active_epoch),
                    },
                    current_version=int(row.edit_rev),
                )
            if int(row.active_epoch) != base_epoch:
                raise PromptOpsError(
                    "base_changed",
                    409,
                    detail={
                        "path": norm_path,
                        "expectedBaseEpoch": base_epoch,
                        "actualActiveEpoch": int(row.active_epoch),
                        "actualEditRev": int(row.edit_rev),
                        "activeVersion": active_ver,
                    },
                    current_version=int(row.edit_rev),
                )

            now = datetime.now(UTC)
            row.draft_body = ver_row.body
            row.draft_base_version = active_ver
            row.draft_base_epoch = int(row.active_epoch)
            row.edit_rev = int(row.edit_rev) + 1
            row.updated_by = actor_id
            row.updated_at = now

            receipt = {
                "action": "draft_from_version",
                "requestId": str(request_id),
                "path": norm_path,
                "sourceVersion": version,
                "editRev": int(row.edit_rev),
                "draftBaseVersion": active_ver,
                "draftBaseEpoch": int(row.active_epoch),
                "draftStatus": self._draft_status(row, active_manifest),
                "sha256": ver_row.sha256,
            }
            self._record_command(
                session,
                actor_id=actor_id,
                request_id=request_id,
                action="draft_from_version",
                input_hash=input_hash,
                receipt=receipt,
                now=now,
            )
            return receipt

    def render_preview(
        self,
        *,
        path: str,
        body: str | None = None,
        version: int | None = None,
        variables: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """无副作用试填预览：校验模板与结构化资产，不写库、不调模型。"""
        norm_path = normalize_path(path)
        source_body = body
        if source_body is None:
            with self._sessions() as session:
                if version is not None:
                    ver_row = session.get(PromptVersion, (norm_path, version))
                    if ver_row is None:
                        raise PromptOpsError("prompt_version_not_found", 404)
                    source_body = ver_row.body
                else:
                    row = session.get(PromptFile, norm_path)
                    if row is None:
                        raise PromptOpsError("prompt_file_not_found", 404)
                    if row.draft_body is not None:
                        source_body = row.draft_body
                    else:
                        head = self._read_head(session)
                        active_ver = self._active_manifest(session, head).get(norm_path)
                        if active_ver is None:
                            raise PromptOpsError("prompt_version_not_found", 404)
                        active_row = session.get(PromptVersion, (norm_path, active_ver))
                        if active_row is None:
                            raise PromptOpsError("prompt_version_not_found", 404)
                        source_body = active_row.body

        assert source_body is not None
        allowed = allowed_variables_for_path(norm_path)
        issues = validate_asset_body(norm_path, source_body)
        kind = asset_kind_for_path(norm_path)
        used_vars: list[str] = []

        # 合并样例默认值与调用方试填值（仅限本次预览请求）
        merged_values: dict[str, str] = {
            name: (spec.sample or spec.default or "") for name, spec in allowed.items()
        }
        if variables:
            for key, value in variables.items():
                merged_values[str(key)] = str(value)

        rendered: str | None = None
        if kind == "tool_json":
            if not issues:
                parsed = json.loads(source_body)
                rendered = render_tool_description(parsed)
        elif norm_path.endswith(".json"):
            if not issues:
                parsed = json.loads(source_body)
                render_errors: list[TemplateIssue] = []

                def _render_obj(node: Any) -> Any:
                    if isinstance(node, str):
                        names, _ = extract_variables(node, path=norm_path)
                        for n in names:
                            if n not in used_vars:
                                used_vars.append(n)
                        try:
                            return render_template(node, merged_values, allowed, path=norm_path)
                        except PromptOpsError as exc:
                            render_errors.append(
                                TemplateIssue(norm_path, exc.code, str(exc.detail or exc.code))
                            )
                            return node
                    if isinstance(node, dict):
                        return {k: _render_obj(v) for k, v in node.items()}
                    if isinstance(node, list):
                        return [_render_obj(item) for item in node]
                    return node

                rendered_obj = _render_obj(parsed)
                issues.extend(render_errors)
                if not render_errors:
                    rendered = json.dumps(rendered_obj, ensure_ascii=False, indent=2)
        else:
            names, _ = extract_variables(source_body, path=norm_path)
            used_vars = list(names)
            if not issues:
                try:
                    rendered = render_template(source_body, merged_values, allowed, path=norm_path)
                except PromptOpsError as exc:
                    issues.append(
                        TemplateIssue(
                            norm_path,
                            exc.code,
                            str(
                                exc.detail.get("first")
                                if isinstance(exc.detail, dict)
                                else exc.code
                            )
                            or exc.code,
                        )
                    )

        return {
            "path": norm_path,
            "assetKind": kind,
            "valid": len(issues) == 0,
            "rendered": rendered,
            "usedVariables": used_vars,
            "variables": [_serialize_variable(spec) for spec in allowed.values()],
            "appliedValues": {name: merged_values.get(name, "") for name in used_vars},
            "issues": [_serialize_issue(i) for i in issues],
        }

    # ------------------------------------------------------------------
    # 随包导入（委托给 imports.py）
    # ------------------------------------------------------------------

    def import_preview(self, *, include_conflict_bodies: bool = True) -> dict[str, Any]:
        """只读预检当前安装 wheel 随包资产与数据库草稿/生效版的差异。"""
        with self._sessions() as session:
            return preview_bundled_import(session, include_conflict_bodies=include_conflict_bodies)

    def commit_import(
        self,
        *,
        package_digest: str,
        choices: list[ImportChoice],
        request_id: UUID,
        actor_id: UUID,
    ) -> dict[str, Any]:
        """按管理员确认的包摘要与三向冲突决策，将随包更新写入草稿（不直接发布）。"""
        with self._sessions.begin() as session:
            return execute_bundled_import(
                session,
                package_digest=package_digest,
                choices=choices,
                request_id=request_id,
                actor_id=actor_id,
            )

    # ------------------------------------------------------------------
    # 发布与整库恢复（preview 与 commit 共享同一 _compute_plan）
    # ------------------------------------------------------------------

    def _manifest_diff(
        self,
        base_manifest: Mapping[str, int],
        target_manifest: Mapping[str, int],
    ) -> dict[str, Any]:
        added = sorted(set(target_manifest) - set(base_manifest))
        removed = sorted(set(base_manifest) - set(target_manifest))
        updated = [
            {
                "path": p,
                "fromVersion": base_manifest[p],
                "toVersion": target_manifest[p],
            }
            for p in sorted(set(base_manifest).intersection(target_manifest))
            if base_manifest[p] != target_manifest[p]
        ]
        return {
            "added": [{"path": p, "toVersion": target_manifest[p]} for p in added],
            "removed": [{"path": p, "fromVersion": base_manifest[p]} for p in removed],
            "updated": updated,
        }

    def _compute_plan(
        self, session: Session, head: PromptHead, target: ReleaseTarget
    ) -> _ReleasePlan:
        """在只读预览或加锁事务内计算确定性发布/恢复计划与 confirmation_hash。"""
        active_gen = self._generation_row(session, head.generation)
        active_manifest = self._active_manifest(session, head)
        latest_snap = self._latest_snapshot(session, head)
        latest_snap_manifest = (
            {str(k): int(v) for k, v in latest_snap.manifest.items()}
            if latest_snap is not None
            else {}
        )

        if target.kind == "file":
            return self._plan_file_release(
                session, head, active_gen, active_manifest, latest_snap_manifest, target
            )
        if target.kind == "all":
            return self._plan_all_release(
                session,
                head,
                active_gen,
                active_manifest,
                latest_snap,
                latest_snap_manifest,
                target,
            )
        if target.kind == "restore":
            return self._plan_restore(session, head, active_manifest, latest_snap_manifest, target)
        raise PromptOpsError("invalid_release_action", 422)

    def _plan_file_release(
        self,
        session: Session,
        head: PromptHead,
        active_gen: PromptGeneration | None,
        active_manifest: dict[str, int],
        latest_snap_manifest: dict[str, int],
        target: ReleaseTarget,
    ) -> _ReleasePlan:
        if head.generation is None or active_gen is None:
            raise PromptOpsError("initial_release_required", 422)
        if not target.path:
            raise PromptOpsError("invalid_prompt_path", 422)
        norm_path = normalize_path(target.path)
        row = session.get(PromptFile, norm_path)
        if row is None:
            raise PromptOpsError("prompt_file_not_found", 404)

        active_ver = active_manifest.get(norm_path)
        active_row = (
            session.get(PromptVersion, (norm_path, active_ver)) if active_ver is not None else None
        )
        policy_version = active_gen.policy_version
        policy_digest = active_gen.policy_digest
        usages = usages_for_path(norm_path, policy_version)

        issues: list[TemplateIssue] = []
        draft_checks: list[_DraftCheck] = []
        drafts_to_consume: list[str] = []

        if row.draft_body is not None:
            candidate_body = row.draft_body
            drafts_to_consume.append(norm_path)
            draft_checks.append(
                _DraftCheck(
                    path=norm_path,
                    edit_rev=int(row.edit_rev),
                    draft_base_version=(
                        int(row.draft_base_version) if row.draft_base_version is not None else None
                    ),
                    draft_base_epoch=int(row.draft_base_epoch or 0),
                    actual_active_epoch=int(row.active_epoch),
                    actual_active_version=active_ver,
                )
            )
            if row.draft_base_epoch != row.active_epoch or row.draft_base_version != active_ver:
                issues.append(
                    TemplateIssue(
                        norm_path,
                        "base_changed",
                        "草稿所基于的生效版本已变更，请先核对差异并重新保存草稿",
                    )
                )
        elif active_row is not None:
            candidate_body = active_row.body
        else:
            raise PromptOpsError("no_draft_to_release", 422, detail={"path": norm_path})

        issues.extend(validate_asset_body(norm_path, candidate_body, policy_version=policy_version))

        candidate_sha = sha256_text(candidate_body)
        new_versions: list[_PlannedNewVersion] = []
        final_manifest = dict(active_manifest)
        changed_paths: list[str] = []
        candidate_changes: list[dict[str, Any]] = []

        if active_row is not None and active_row.body == candidate_body:
            no_change = True
            candidate_changes.append(
                {
                    "path": norm_path,
                    "fromVersion": active_ver,
                    "toVersion": active_ver,
                    "unchanged": True,
                }
            )
        else:
            no_change = False
            next_ver = int(row.max_version) + 1
            new_versions.append(
                _PlannedNewVersion(
                    path=norm_path,
                    next_version=next_ver,
                    body=candidate_body,
                    byte_count=len(candidate_body.encode("utf-8")),
                    sha256=candidate_sha,
                )
            )
            final_manifest[norm_path] = next_ver
            changed_paths.append(norm_path)
            candidate_changes.append(
                {
                    "path": norm_path,
                    "fromVersion": active_ver,
                    "toVersion": next_ver,
                    "unchanged": False,
                }
            )

        # 单发确认摘要仅绑定目标文件与当时消费关系（不锁全局 Head），允许其他文件并行独立单发
        confirmation_hash = canonical_hash(
            {
                "action": "file",
                "path": norm_path,
                "editRev": int(row.edit_rev),
                "activeVersion": active_ver,
                "activeEpoch": int(row.active_epoch),
                "draftBaseVersion": (
                    int(row.draft_base_version) if row.draft_base_version is not None else None
                ),
                "draftBaseEpoch": (
                    int(row.draft_base_epoch) if row.draft_base_epoch is not None else None
                ),
                "candidateSha256": candidate_sha,
                "policyVersion": policy_version,
                "policyDigest": policy_digest,
                "usages": sorted((u.consumer, u.label, u.variables) for u in usages),
            }
        )

        return _ReleasePlan(
            target=ReleaseTarget(kind="file", path=norm_path),
            confirmation_hash=confirmation_hash,
            policy_version=policy_version,
            policy_digest=policy_digest,
            head_generation=int(head.generation),
            last_snapshot_no=int(head.last_snapshot_no),
            snapshot_no=None,
            restored_from_id=None,
            final_manifest=final_manifest,
            new_versions=tuple(new_versions),
            drafts_to_consume=tuple(drafts_to_consume),
            draft_checks=tuple(draft_checks),
            changed_paths=tuple(changed_paths),
            no_change=no_change,
            issues=tuple(issues),
            candidate_changes=tuple(candidate_changes),
            diff_vs_snapshot=self._manifest_diff(latest_snap_manifest, final_manifest),
            affected_usages=tuple(_serialize_usage(u) for u in usages),
        )

    def _plan_all_release(
        self,
        session: Session,
        head: PromptHead,
        active_gen: PromptGeneration | None,
        active_manifest: dict[str, int],
        latest_snap: PromptGeneration | None,
        latest_snap_manifest: dict[str, int],
        target: ReleaseTarget,
    ) -> _ReleasePlan:
        policy_version = POLICY_VERSION
        policy_digest = current_policy_digest(policy_version)
        draft_rows = session.scalars(
            select(PromptFile)
            .where(PromptFile.draft_body.is_not(None))
            .order_by(PromptFile.path.asc())
        ).all()

        active_versions = self._load_versions_map(
            session, {(p, v) for p, v in active_manifest.items()}
        )

        issues: list[TemplateIssue] = []
        draft_checks: list[_DraftCheck] = []
        drafts_to_consume: list[str] = []
        new_versions: list[_PlannedNewVersion] = []
        final_manifest = dict(active_manifest)
        changed_paths: list[str] = []
        candidate_changes: list[dict[str, Any]] = []
        candidate_bodies: dict[str, str] = {p: ver.body for (p, _), ver in active_versions.items()}

        draft_summary_for_hash: list[dict[str, Any]] = []
        for row in draft_rows:
            assert row.draft_body is not None
            active_ver = active_manifest.get(row.path)
            active_row = active_versions.get((row.path, active_ver)) if active_ver else None
            draft_sha = sha256_text(row.draft_body)
            drafts_to_consume.append(row.path)
            draft_checks.append(
                _DraftCheck(
                    path=row.path,
                    edit_rev=int(row.edit_rev),
                    draft_base_version=(
                        int(row.draft_base_version) if row.draft_base_version is not None else None
                    ),
                    draft_base_epoch=int(row.draft_base_epoch or 0),
                    actual_active_epoch=int(row.active_epoch),
                    actual_active_version=active_ver,
                )
            )
            draft_summary_for_hash.append(
                {
                    "path": row.path,
                    "editRev": int(row.edit_rev),
                    "draftBaseVersion": (
                        int(row.draft_base_version) if row.draft_base_version is not None else None
                    ),
                    "draftBaseEpoch": int(row.draft_base_epoch or 0),
                    "draftSha256": draft_sha,
                }
            )
            if row.draft_base_epoch != row.active_epoch or row.draft_base_version != active_ver:
                issues.append(
                    TemplateIssue(
                        row.path,
                        "base_changed",
                        "草稿基线已过期，请先重新核对并保存后再整体发布",
                    )
                )

            candidate_bodies[row.path] = row.draft_body
            if active_row is not None and active_row.body == row.draft_body:
                candidate_changes.append(
                    {
                        "path": row.path,
                        "fromVersion": active_ver,
                        "toVersion": active_ver,
                        "unchanged": True,
                    }
                )
            else:
                next_ver = int(row.max_version) + 1
                new_versions.append(
                    _PlannedNewVersion(
                        path=row.path,
                        next_version=next_ver,
                        body=row.draft_body,
                        byte_count=len(row.draft_body.encode("utf-8")),
                        sha256=draft_sha,
                    )
                )
                final_manifest[row.path] = next_ver
                changed_paths.append(row.path)
                candidate_changes.append(
                    {
                        "path": row.path,
                        "fromVersion": active_ver,
                        "toVersion": next_ver,
                        "unchanged": False,
                    }
                )

        # 检查当前代码策略要求的所有必需路径齐全
        req = required_paths(policy_version)
        missing_req = sorted(req - set(final_manifest))
        for mp in missing_req:
            issues.append(
                TemplateIssue(mp, "missing_required_path", f"缺少运行必需的提示词资产：{mp}")
            )

        # 首发或策略升级校验全部生效路径，常规整体发布校验所有草稿及必需路径
        paths_to_validate = (
            sorted(final_manifest)
            if (
                active_gen is None
                or active_gen.policy_version != policy_version
                or active_gen.policy_digest != policy_digest
            )
            else sorted(set(drafts_to_consume) | (req & set(final_manifest)))
        )
        for p in paths_to_validate:
            body_text = candidate_bodies.get(p)
            if body_text is not None:
                issues.extend(validate_asset_body(p, body_text, policy_version=policy_version))

        # 仅有单发差异或策略变更也能形成新快照；与最近快照完全一致且无升版时返回原快照
        same_as_latest_snapshot = (
            head.generation is not None
            and latest_snap is not None
            and not new_versions
            and final_manifest == latest_snap_manifest
            and latest_snap.policy_version == policy_version
            and latest_snap.policy_digest == policy_digest
        )
        no_change = same_as_latest_snapshot
        next_snapshot_no = None if no_change else int(head.last_snapshot_no) + 1

        # 汇总受影响的使用位置
        all_usages_by_path: dict[str, list[Any]] = {}
        for u in registered_usages(policy_version):
            all_usages_by_path.setdefault(u.path, []).append(u)
        affected: list[dict[str, Any]] = []
        for p in sorted(set(changed_paths) | set(drafts_to_consume)):
            for u in all_usages_by_path.get(p, ()):
                affected.append(_serialize_usage(u))

        confirmation_hash = canonical_hash(
            {
                "action": "all",
                "headGeneration": int(head.generation) if head.generation is not None else None,
                "lastSnapshotNo": int(head.last_snapshot_no),
                "policyVersion": policy_version,
                "policyDigest": policy_digest,
                "drafts": draft_summary_for_hash,
                "finalManifestDigest": canonical_hash(final_manifest),
            }
        )

        return _ReleasePlan(
            target=ReleaseTarget(kind="all"),
            confirmation_hash=confirmation_hash,
            policy_version=policy_version,
            policy_digest=policy_digest,
            head_generation=int(head.generation) if head.generation is not None else None,
            last_snapshot_no=int(head.last_snapshot_no),
            snapshot_no=next_snapshot_no,
            restored_from_id=None,
            final_manifest=final_manifest,
            new_versions=tuple(new_versions),
            drafts_to_consume=tuple(drafts_to_consume),
            draft_checks=tuple(draft_checks),
            changed_paths=tuple(sorted(changed_paths)),
            no_change=no_change,
            issues=tuple(issues),
            candidate_changes=tuple(candidate_changes),
            diff_vs_snapshot=self._manifest_diff(latest_snap_manifest, final_manifest),
            affected_usages=tuple(affected),
        )

    def _plan_restore(
        self,
        session: Session,
        head: PromptHead,
        active_manifest: dict[str, int],
        latest_snap_manifest: dict[str, int],
        target: ReleaseTarget,
    ) -> _ReleasePlan:
        if target.snapshot_no is None or target.snapshot_no <= 0:
            raise PromptOpsError("invalid_snapshot_no", 422)
        target_gen = session.scalar(
            select(PromptGeneration).where(PromptGeneration.snapshot_no == target.snapshot_no)
        )
        if target_gen is None:
            raise PromptOpsError("prompt_snapshot_not_found", 404)

        snap_manifest = {str(k): int(v) for k, v in target_gen.manifest.items()}
        if canonical_hash(snap_manifest) != target_gen.manifest_digest:
            raise PromptOpsError("prompt_snapshot_corrupted", 503)

        snap_versions = self._load_versions_map(session, {(p, v) for p, v in snap_manifest.items()})
        issues: list[TemplateIssue] = []
        for p, v in sorted(snap_manifest.items()):
            ver_row = snap_versions.get((p, v))
            if ver_row is None or sha256_text(ver_row.body) != ver_row.sha256:
                issues.append(
                    TemplateIssue(
                        p, "snapshot_version_corrupted", f"历史版本 {p}@v{v} 缺失或校验失败"
                    )
                )

        new_versions: list[_PlannedNewVersion] = []
        converted_from_legacy = is_legacy_manifest(snap_manifest)

        if converted_from_legacy:
            # AC-A7：旧格式快照按 legacy_layout 聚合并补齐缺失新资产，原快照不变
            policy_version = POLICY_VERSION
            policy_digest = current_policy_digest(policy_version)
            bundled = bundled_files()
            converted_bodies: dict[str, str] = {p: item.body for p, item in bundled.items()}
            json_buffers: dict[str, dict[str, Any]] = {}

            for legacy_path, legacy_ver in sorted(snap_manifest.items()):
                ver_row = snap_versions.get((legacy_path, legacy_ver))
                if ver_row is None:
                    continue
                ref = resolve_member_ref(legacy_path)
                if ref.member_keys:
                    if ref.asset_path not in json_buffers:
                        base_text = converted_bodies.get(ref.asset_path, "{}")
                        json_buffers[ref.asset_path] = json.loads(base_text)
                    set_json_member(json_buffers[ref.asset_path], ref.member_keys, ver_row.body)
                else:
                    converted_bodies[legacy_path] = ver_row.body

            for asset_path, obj in json_buffers.items():
                converted_bodies[asset_path] = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"

            # 复用与当前库一致的既有版本，或按 max_version + 1 分配新版本
            all_files = {row.path: row for row in session.scalars(select(PromptFile)).all()}
            existing_versions = session.scalars(
                select(PromptVersion).where(PromptVersion.path.in_(sorted(converted_bodies)))
            ).all()
            existing_by_path_sha: dict[tuple[str, str], int] = {
                (v.path, v.sha256): int(v.version) for v in existing_versions
            }

            final_manifest: dict[str, int] = {}
            for p, body_text in sorted(converted_bodies.items()):
                issues.extend(validate_asset_body(p, body_text, policy_version=policy_version))
                sha = sha256_text(body_text)
                reused_ver = existing_by_path_sha.get((p, sha))
                if reused_ver is not None:
                    final_manifest[p] = reused_ver
                else:
                    file_row = all_files.get(p)
                    next_ver = (int(file_row.max_version) + 1) if file_row is not None else 1
                    new_versions.append(
                        _PlannedNewVersion(
                            path=p,
                            next_version=next_ver,
                            body=body_text,
                            byte_count=len(body_text.encode("utf-8")),
                            sha256=sha,
                            ensure_file_origin=(
                                ("bundled" if p in bundled else "online")
                                if file_row is None
                                else None
                            ),
                        )
                    )
                    final_manifest[p] = next_ver
        else:
            # 当前结构快照恢复：校验兼容当前代码策略版本与全部必需路径
            policy_version = target_gen.policy_version
            policy_digest = target_gen.policy_digest
            if policy_version != POLICY_VERSION:
                issues.append(
                    TemplateIssue(
                        "",
                        "incompatible_policy_version",
                        f"当前代码仅支持策略版本 {POLICY_VERSION}，无法恢复 {policy_version}",
                    )
                )
            req = required_paths(POLICY_VERSION)
            missing_req = sorted(req - set(snap_manifest))
            for mp in missing_req:
                issues.append(
                    TemplateIssue(
                        mp, "missing_required_path", f"目标快照缺少当前运行必需路径：{mp}"
                    )
                )
            for p, v in sorted(snap_manifest.items()):
                ver_row = snap_versions.get((p, v))
                if ver_row is not None:
                    issues.extend(
                        validate_asset_body(p, ver_row.body, policy_version=POLICY_VERSION)
                    )
            final_manifest = dict(snap_manifest)

        diff_from_active = self._manifest_diff(active_manifest, final_manifest)
        changed_paths = sorted(
            {
                *(item["path"] for item in diff_from_active["added"]),
                *(item["path"] for item in diff_from_active["removed"]),
                *(item["path"] for item in diff_from_active["updated"]),
            }
        )
        candidate_changes: list[dict[str, Any]] = (
            [
                {
                    "path": item["path"],
                    "fromVersion": None,
                    "toVersion": item["toVersion"],
                    "unchanged": False,
                }
                for item in diff_from_active["added"]
            ]
            + [
                {
                    "path": item["path"],
                    "fromVersion": item["fromVersion"],
                    "toVersion": None,
                    "unchanged": False,
                }
                for item in diff_from_active["removed"]
            ]
            + [
                {
                    "path": item["path"],
                    "fromVersion": item["fromVersion"],
                    "toVersion": item["toVersion"],
                    "unchanged": False,
                }
                for item in diff_from_active["updated"]
            ]
        )

        all_usages_by_path: dict[str, list[Any]] = {}
        for u in registered_usages(POLICY_VERSION):
            all_usages_by_path.setdefault(u.path, []).append(u)
        affected = [
            _serialize_usage(u) for p in changed_paths for u in all_usages_by_path.get(p, ())
        ]

        confirmation_hash = canonical_hash(
            {
                "action": "restore",
                "targetSnapshotNo": int(target_gen.snapshot_no or target.snapshot_no),
                "targetGeneration": int(target_gen.id),
                "headGeneration": int(head.generation) if head.generation is not None else None,
                "lastSnapshotNo": int(head.last_snapshot_no),
                "policyVersion": policy_version,
                "policyDigest": policy_digest,
                "finalManifestDigest": canonical_hash(final_manifest),
                "diff": diff_from_active,
            }
        )

        return _ReleasePlan(
            target=ReleaseTarget(kind="restore", snapshot_no=target.snapshot_no),
            confirmation_hash=confirmation_hash,
            policy_version=policy_version,
            policy_digest=policy_digest,
            head_generation=int(head.generation) if head.generation is not None else None,
            last_snapshot_no=int(head.last_snapshot_no),
            snapshot_no=int(head.last_snapshot_no) + 1,
            restored_from_id=int(target_gen.id),
            final_manifest=final_manifest,
            new_versions=tuple(new_versions),
            drafts_to_consume=(),  # 恢复整库快照保留全部现存草稿
            draft_checks=(),
            changed_paths=tuple(changed_paths),
            no_change=False,
            issues=tuple(issues),
            candidate_changes=tuple(candidate_changes),
            diff_vs_snapshot=self._manifest_diff(latest_snap_manifest, final_manifest),
            affected_usages=tuple(affected),
            converted_from_legacy=converted_from_legacy,
        )

    def release_preview(self, target: ReleaseTarget) -> dict[str, Any]:
        """计算单发、整库发布或恢复的只读预览与确认摘要（不加写锁、不修改数据库）。"""
        with self._sessions() as session:
            head = self._read_head(session)
            plan = self._compute_plan(session, head, target)
            return {
                "action": plan.target.kind,
                "path": plan.target.path,
                "targetSnapshotNo": plan.target.snapshot_no,
                "confirmationHash": plan.confirmation_hash,
                "canCommit": len(plan.issues) == 0,
                "noChange": plan.no_change,
                "convertedFromLegacy": plan.converted_from_legacy,
                "headGeneration": plan.head_generation,
                "nextSnapshotNo": plan.snapshot_no,
                "nextSnapshotLabel": format_snapshot_label(plan.snapshot_no),
                "policyVersion": plan.policy_version,
                "policyDigest": plan.policy_digest,
                "changes": list(plan.candidate_changes),
                "diffVsSnapshot": plan.diff_vs_snapshot,
                "affectedUsages": list(plan.affected_usages),
                "issues": [_serialize_issue(i) for i in plan.issues],
            }

    def commit_release(
        self,
        *,
        target: ReleaseTarget,
        confirmation_hash: str,
        note: str,
        request_id: UUID,
        actor_id: UUID,
    ) -> dict[str, Any]:
        """在单例 Head 行锁内原子提交单文件发布、整体发布或整库恢复。"""
        clean_note = (note or "").strip()
        if len(clean_note) > 500:
            raise PromptOpsError("note_too_long", 422)

        input_hash = canonical_hash(
            {
                "action": f"release:{target.kind}",
                "path": normalize_path(target.path) if target.path else None,
                "snapshotNo": target.snapshot_no,
                "confirmationHash": confirmation_hash,
                "note": clean_note,
            }
        )

        with self._sessions.begin() as session:
            head = self._lock_head(session)
            cached = self._check_idempotency(session, actor_id, request_id, input_hash)
            if cached is not None:
                return cached

            plan = self._compute_plan(session, head, target)

            # 1. 先校验草稿基线是否过期（返回更精确的 base_changed 409）
            for check in plan.draft_checks:
                if (
                    check.draft_base_epoch != check.actual_active_epoch
                    or check.draft_base_version != check.actual_active_version
                ):
                    raise PromptOpsError(
                        "base_changed",
                        409,
                        detail={
                            "path": check.path,
                            "expectedBaseEpoch": check.draft_base_epoch,
                            "actualActiveEpoch": check.actual_active_epoch,
                            "expectedBaseVersion": check.draft_base_version,
                            "actualActiveVersion": check.actual_active_version,
                        },
                    )

            # 2. 核对管理员预览时的确认摘要，防止预览与提交之间发生并发漂移
            if plan.confirmation_hash != confirmation_hash:
                raise PromptOpsError(
                    "review_stale",
                    409,
                    detail={"currentConfirmationHash": plan.confirmation_hash},
                )

            # 3. 拦截任何模板/Schema/必需路径/不兼容快照问题
            if plan.issues:
                raise PromptOpsError(
                    "validation_failed",
                    422,
                    detail={
                        "issues": [_serialize_issue(i) for i in plan.issues],
                        "message": plan.issues[0].message,
                    },
                )

            now = datetime.now(UTC)

            if plan.no_change:
                # 清除与当前生效正文完全一致的已确认草稿并推进 edit_rev
                for p in plan.drafts_to_consume:
                    file_row = session.get(PromptFile, p)
                    if file_row is not None and file_row.draft_body is not None:
                        file_row.draft_body = None
                        file_row.draft_base_version = None
                        file_row.draft_base_epoch = None
                        file_row.edit_rev = int(file_row.edit_rev) + 1
                        file_row.updated_by = actor_id
                        file_row.updated_at = now

                current_snap = (
                    int(head.last_snapshot_no)
                    if (plan.target.kind == "all" and head.last_snapshot_no > 0)
                    else None
                )
                receipt = {
                    "action": plan.target.kind,
                    "requestId": str(request_id),
                    "noChange": True,
                    "generation": int(head.generation) if head.generation is not None else None,
                    "path": plan.target.path,
                    "version": (
                        plan.final_manifest.get(plan.target.path) if plan.target.path else None
                    ),
                    "snapshotNo": current_snap,
                    "snapshotLabel": format_snapshot_label(current_snap),
                    "changedCount": 0,
                    "changedPaths": [],
                }
            else:
                # 插入新版本并同步推进 max_version
                for item in plan.new_versions:
                    file_row = session.get(PromptFile, item.path)
                    if file_row is None:
                        file_row = PromptFile(
                            path=item.path,
                            portable_key=portable_key(item.path),
                            origin=item.ensure_file_origin or "online",
                            edit_rev=1,
                            max_version=0,
                            active_epoch=0,
                            draft_body=None,
                            draft_base_version=None,
                            draft_base_epoch=None,
                            last_import_body=None,
                            last_import_hash=None,
                            updated_by=actor_id,
                            updated_at=now,
                        )
                        session.add(file_row)
                        session.flush()
                    session.add(
                        PromptVersion(
                            path=item.path,
                            version=item.next_version,
                            body=item.body,
                            byte_count=item.byte_count,
                            sha256=item.sha256,
                            created_by=actor_id,
                            created_at=now,
                            note=clean_note,
                        )
                    )
                    file_row.max_version = item.next_version
                    file_row.updated_by = actor_id
                    file_row.updated_at = now

                manifest_digest = canonical_hash(plan.final_manifest)
                gen = PromptGeneration(
                    parent_id=head.generation,
                    manifest=plan.final_manifest,
                    manifest_digest=manifest_digest,
                    policy_version=plan.policy_version,
                    policy_digest=plan.policy_digest,
                    action=plan.target.kind,
                    snapshot_no=plan.snapshot_no,
                    restored_from_id=plan.restored_from_id,
                    created_by=actor_id,
                    created_at=now,
                    note=clean_note,
                )
                session.add(gen)
                session.flush()

                # 推进生效发生变化的路径的 active_epoch 与 edit_rev，触发其他陈旧草稿重新核对
                consumed_set = set(plan.drafts_to_consume)
                changed_set = set(plan.changed_paths)
                for p in sorted(changed_set | consumed_set):
                    file_row = session.get(PromptFile, p)
                    if file_row is None:
                        continue
                    if p in changed_set:
                        file_row.active_epoch = int(file_row.active_epoch) + 1
                    if p in consumed_set:
                        file_row.draft_body = None
                        file_row.draft_base_version = None
                        file_row.draft_base_epoch = None
                    file_row.edit_rev = int(file_row.edit_rev) + 1
                    file_row.updated_by = actor_id
                    file_row.updated_at = now

                head.generation = int(gen.id)
                if plan.snapshot_no is not None:
                    head.last_snapshot_no = plan.snapshot_no

                receipt = {
                    "action": plan.target.kind,
                    "requestId": str(request_id),
                    "noChange": False,
                    "generation": int(gen.id),
                    "path": plan.target.path,
                    "version": (
                        plan.final_manifest.get(plan.target.path) if plan.target.path else None
                    ),
                    "snapshotNo": plan.snapshot_no,
                    "snapshotLabel": format_snapshot_label(plan.snapshot_no),
                    "manifestDigest": manifest_digest,
                    "changedCount": len(plan.changed_paths),
                    "changedPaths": list(plan.changed_paths),
                    "convertedFromLegacy": plan.converted_from_legacy,
                }

            self._record_command(
                session,
                actor_id=actor_id,
                request_id=request_id,
                action=f"release:{plan.target.kind}",
                input_hash=input_hash,
                receipt=receipt,
                now=now,
            )
            return receipt

    def counts_summary(self) -> dict[str, int | None]:
        """返回运行监控与健康诊断所需的基础统计（不泄露正文）。"""
        with self._sessions() as session:
            head = self._read_head(session)
            total_files = session.scalar(select(func.count()).select_from(PromptFile)) or 0
            total_drafts = (
                session.scalar(
                    select(func.count())
                    .select_from(PromptFile)
                    .where(PromptFile.draft_body.is_not(None))
                )
                or 0
            )
            return {
                "headGeneration": int(head.generation) if head.generation is not None else None,
                "lastSnapshotNo": int(head.last_snapshot_no),
                "totalFiles": int(total_files),
                "totalDrafts": int(total_drafts),
            }
