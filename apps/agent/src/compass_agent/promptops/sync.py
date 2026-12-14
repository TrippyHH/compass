"""PromptOps 资产显式同步与源码导出 CLI（遵循 ASSET_MODEL_UPDATE.md）。

典型用法：
1. 仅刷新源码中的代码权威工具 JSON 与场景 JSON（不改动数据库）：
   ``python -m compass_agent.promptops.sync --write-sources``
2. 预览数据库与当前随包资产的收敛/升级差异（默认只读）：
   ``python -m compass_agent.promptops.sync``
3. 停服后备份并原子提交资产整理，同时在无活跃租约时重置部署策略指纹：
   ``python -m compass_agent.promptops.sync --apply --reset-runtime-policy``
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from compass_agent.promptops.catalog import (
    bundled_files,
    code_scenes,
    code_tool_definitions,
    current_policy_digest,
    default_tool_examples,
    validate_asset_body,
)
from compass_agent.promptops.entities import (
    PromptFile,
    PromptGeneration,
    PromptHead,
    PromptVersion,
)
from compass_agent.promptops.errors import PromptOpsError
from compass_agent.promptops.layout import (
    POLICY_VERSION,
    is_legacy_manifest,
    load_legacy_layout,
    set_json_member,
)
from compass_agent.promptops.paths import canonical_hash, portable_key, sha256_text
from compass_agent.promptops.structured import build_tool_asset_from_definition
from compass_agent.runtime.entities import AgentRunJob
from compass_agent.scheduler.entities import RuntimeControl
from compass_agent.settings import Settings

# CLI 系统维护操作使用的固定逻辑操作人 UUID
SYNC_SYSTEM_ACTOR_ID = UUID("00000000-0000-4000-8000-000000000975")


def _prompts_source_dir() -> Path:
    """定位源码仓库内 ``apps/agent/src/compass_agent/prompts`` 目录。"""
    return Path(__file__).resolve().parent.parent / "prompts"


def write_authoritative_sources(prompts_dir: Path | None = None) -> list[str]:
    """将代码权威 ToolSpec Schema 与 40 场景固定属性导出到源码 JSON，保留既有描述与示例。"""
    root = prompts_dir or _prompts_source_dir()
    written: list[str] = []

    tools_dir = root / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    examples_map = default_tool_examples()
    tools = code_tool_definitions()

    for tool_name, definition in sorted(tools.items()):
        target = tools_dir / f"{tool_name}.json"
        asset = build_tool_asset_from_definition(
            definition, examples=examples_map.get(tool_name, [])
        )
        # 若源码中已存在该工具 JSON，保留其可编辑描述、参数注释与调用示例
        if target.is_file():
            try:
                existing = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    if (
                        isinstance(existing.get("description"), str)
                        and existing["description"].strip()
                    ):
                        asset["description"] = existing["description"]
                    if isinstance(existing.get("examples"), list):
                        asset["examples"] = existing["examples"]
                    existing_props = (
                        existing.get("parameters", {}).get("properties", {})
                        if isinstance(existing.get("parameters"), dict)
                        else {}
                    )
                    target_props = asset.get("parameters", {}).get("properties", {})
                    if isinstance(existing_props, dict) and isinstance(target_props, dict):
                        for prop_name, prop_schema in target_props.items():
                            old_prop = existing_props.get(prop_name)
                            if (
                                isinstance(old_prop, dict)
                                and isinstance(prop_schema, dict)
                                and isinstance(old_prop.get("description"), str)
                                and old_prop["description"].strip()
                            ):
                                prop_schema["description"] = old_prop["description"]
            except json.JSONDecodeError:
                pass
        rendered = json.dumps(asset, ensure_ascii=False, indent=2) + "\n"
        target.write_text(rendered, encoding="utf-8", newline="\n")
        written.append(f"tools/{tool_name}.json")

    # 导出 40 场景聚合 JSON（固定路由属性来自 routing/scenes.json，保留已维护的描述和识别示例）
    scenes_target = root / "support" / "routing" / "scenes.json"
    scenes_target.parent.mkdir(parents=True, exist_ok=True)
    existing_scenes_by_id: dict[str, dict[str, Any]] = {}
    if scenes_target.is_file():
        try:
            existing_raw = json.loads(scenes_target.read_text(encoding="utf-8"))
            for item in existing_raw.get("scenes", []):
                if isinstance(item, dict) and isinstance(item.get("scene_id"), str):
                    existing_scenes_by_id[item["scene_id"]] = item
        except json.JSONDecodeError:
            pass

    merged_scenes: list[dict[str, Any]] = []
    for code_scene in code_scenes():
        sid = str(code_scene["scene_id"])
        prev = existing_scenes_by_id.get(sid, {})
        entry = dict(code_scene)
        if isinstance(prev.get("name"), str) and prev["name"].strip():
            entry["name"] = prev["name"]
        if isinstance(prev.get("description"), str) and prev["description"].strip():
            entry["description"] = prev["description"]
        prev_examples = prev.get("examples")
        entry["examples"] = (
            [str(x) for x in prev_examples if isinstance(x, str) and x.strip()]
            if isinstance(prev_examples, list)
            else []
        )
        merged_scenes.append(entry)

    scenes_payload = {
        "version": POLICY_VERSION,
        "scenes": merged_scenes,
    }
    scenes_target.write_text(
        json.dumps(scenes_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    written.append("support/routing/scenes.json")
    return written


@dataclass(frozen=True)
class SyncPlan:
    """数据库资产收敛同步计算结果（用于预览与 --apply 提交）。"""

    already_synced: bool
    had_legacy_layout: bool
    conflicts: tuple[str, ...]
    validation_errors: tuple[str, ...]
    target_active_bodies: dict[str, str]
    target_draft_bodies: dict[str, str]
    new_versions: tuple[tuple[str, int], ...]
    preserved_online_paths: tuple[str, ...]
    migrated_draft_paths: tuple[str, ...]


def _load_active_bodies(
    session: Session, head: PromptHead
) -> tuple[dict[str, int], dict[str, str]]:
    if head.generation is None:
        return {}, {}
    gen = session.get(PromptGeneration, head.generation)
    if gen is None or not isinstance(gen.manifest, dict) or not gen.manifest:
        return {}, {}
    manifest = {str(k): int(v) for k, v in gen.manifest.items()}
    from sqlalchemy import tuple_

    keys = list(manifest.items())
    rows = session.scalars(
        select(PromptVersion).where(tuple_(PromptVersion.path, PromptVersion.version).in_(keys))
    ).all()
    by_key = {(row.path, int(row.version)): row.body for row in rows}
    bodies = {p: by_key[(p, v)] for p, v in manifest.items() if (p, v) in by_key}
    return manifest, bodies


def compute_sync_plan(session: Session) -> SyncPlan:
    """计算数据库当前状态向最新随包资产结构收敛的无损迁移计划。"""
    head = session.get(PromptHead, 1)
    if head is None:
        raise PromptOpsError("prompt_head_missing", 503)

    active_manifest, active_bodies = _load_active_bodies(session, head)
    had_legacy = is_legacy_manifest(active_manifest)
    existing_files = {row.path: row for row in session.scalars(select(PromptFile)).all()}
    bundled = bundled_files()
    legacy_layout = load_legacy_layout()

    # 按新资产路径反查其对应的旧拆分成员路径
    legacy_by_asset: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for legacy_path, spec in legacy_layout.items():
        asset_path = str(spec["asset"])
        keys = tuple(str(k) for k in spec.get("keys", ()))
        legacy_by_asset.setdefault(asset_path, []).append((legacy_path, keys))

    conflicts: list[str] = []
    validation_errors: list[str] = []
    target_active_bodies: dict[str, str] = {}
    target_draft_bodies: dict[str, str] = {}
    preserved_online: list[str] = []
    migrated_drafts: list[str] = []

    # 先保留数据库里未被 legacy_layout 淘汰的纯在线自定义路径
    legacy_paths_set = set(legacy_layout)
    for path, body in active_bodies.items():
        if path not in bundled and path not in legacy_paths_set:
            target_active_bodies[path] = body
            row = existing_files.get(path)
            if row is not None and row.draft_body is not None:
                target_draft_bodies[path] = row.draft_body

    for path, bfile in sorted(bundled.items()):
        existing = existing_files.get(path)
        legacy_members = legacy_by_asset.get(path, [])

        if legacy_members and path not in active_bodies:
            # 从旧拆分路径聚合成员：已发布在线修改覆盖源码对应成员，未发布草稿转为新资产草稿
            active_obj = json.loads(bfile.body)
            draft_obj = json.loads(bfile.body)
            has_online_override = False
            has_member_draft = False

            for legacy_path, member_keys in legacy_members:
                lrow = existing_files.get(legacy_path)
                lactive = active_bodies.get(legacy_path)
                if lrow is None:
                    continue
                if lactive is not None:
                    # 若线上发布版本相对上次导入基线发生过人工修改，则覆盖新结构对应成员
                    if lrow.last_import_body is None or lactive != lrow.last_import_body:
                        set_json_member(active_obj, member_keys, lactive)
                        set_json_member(draft_obj, member_keys, lactive)
                        has_online_override = True
                if lrow.draft_body is not None:
                    set_json_member(draft_obj, member_keys, lrow.draft_body)
                    has_member_draft = True

            final_active = json.dumps(active_obj, ensure_ascii=False, indent=2) + "\n"
            target_active_bodies[path] = final_active
            if has_online_override:
                preserved_online.append(path)
            if has_member_draft:
                target_draft_bodies[path] = (
                    json.dumps(draft_obj, ensure_ascii=False, indent=2) + "\n"
                )
                migrated_drafts.append(path)
            continue

        # 现有收敛路径或全新路径的同步规则
        current_active = active_bodies.get(path)
        if existing is None or current_active is None:
            target_active_bodies[path] = bfile.body
            if existing is not None and existing.draft_body is not None:
                target_draft_bodies[path] = existing.draft_body
                migrated_drafts.append(path)
            continue

        base_body = existing.last_import_body
        if current_active == bfile.body:
            target_active_bodies[path] = current_active
        elif base_body is not None and bfile.body == base_body:
            # 源码未变、线上有发布修改 -> 保留线上修改
            target_active_bodies[path] = current_active
            preserved_online.append(path)
        elif base_body is not None and current_active == base_body:
            # 线上未改、源码更新 -> 采用源码新正文
            target_active_bodies[path] = bfile.body
        else:
            # 源码与线上同时改动同一现有资产 -> 拒绝覆盖，要求先手工合并
            conflicts.append(path)
            target_active_bodies[path] = current_active

        if existing.draft_body is not None:
            target_draft_bodies[path] = existing.draft_body
            migrated_drafts.append(path)

    # 校验全部目标资产正文合法性
    for path, body in sorted(target_active_bodies.items()):
        issues = validate_asset_body(path, body, policy_version=POLICY_VERSION)
        for issue in issues:
            validation_errors.append(f"{path}: [{issue.code}] {issue.message}")

    # 计算需要分配新版本的路径（逐路径复用相同正文版本）
    new_versions: list[tuple[str, int]] = []
    for path, body in sorted(target_active_bodies.items()):
        if active_bodies.get(path) != body:
            row = existing_files.get(path)
            next_ver = (int(row.max_version) + 1) if row is not None else 1
            new_versions.append((path, next_ver))

    current_gen = (
        session.get(PromptGeneration, head.generation) if head.generation is not None else None
    )
    target_policy_digest = current_policy_digest(POLICY_VERSION)
    same_manifest_keys = set(active_manifest) == set(target_active_bodies)
    already_synced = (
        not conflicts
        and not validation_errors
        and current_gen is not None
        and same_manifest_keys
        and not new_versions
        and not had_legacy
        and current_gen.policy_version == POLICY_VERSION
        and current_gen.policy_digest == target_policy_digest
    )

    return SyncPlan(
        already_synced=already_synced,
        had_legacy_layout=had_legacy,
        conflicts=tuple(sorted(conflicts)),
        validation_errors=tuple(validation_errors),
        target_active_bodies=target_active_bodies,
        target_draft_bodies=target_draft_bodies,
        new_versions=tuple(new_versions),
        preserved_online_paths=tuple(sorted(preserved_online)),
        migrated_draft_paths=tuple(sorted(migrated_drafts)),
    )


def _write_backup(session: Session, backup_dir: Path) -> Path:
    """在修改前将全部 PromptOps 表导出为 0600 权限的 JSON 备份文件。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = backup_dir / f"promptops-backup-{stamp}.json"

    head = session.get(PromptHead, 1)
    files = session.scalars(select(PromptFile).order_by(PromptFile.path.asc())).all()
    versions = session.scalars(
        select(PromptVersion).order_by(PromptVersion.path.asc(), PromptVersion.version.asc())
    ).all()
    generations = session.scalars(
        select(PromptGeneration).order_by(PromptGeneration.id.asc())
    ).all()

    payload = {
        "exportedAt": datetime.now(UTC).isoformat(),
        "head": (
            {
                "id": int(head.id),
                "generation": int(head.generation) if head.generation is not None else None,
                "lastSnapshotNo": int(head.last_snapshot_no),
            }
            if head is not None
            else None
        ),
        "files": [
            {
                "path": f.path,
                "origin": f.origin,
                "editRev": int(f.edit_rev),
                "maxVersion": int(f.max_version),
                "activeEpoch": int(f.active_epoch),
                "draftBody": f.draft_body,
                "draftBaseVersion": (
                    int(f.draft_base_version) if f.draft_base_version is not None else None
                ),
                "draftBaseEpoch": int(f.draft_base_epoch)
                if f.draft_base_epoch is not None
                else None,
                "lastImportBody": f.last_import_body,
                "lastImportHash": f.last_import_hash,
                "updatedBy": str(f.updated_by),
                "updatedAt": f.updated_at.isoformat(),
            }
            for f in files
        ],
        "versions": [
            {
                "path": v.path,
                "version": int(v.version),
                "body": v.body,
                "byteCount": int(v.byte_count),
                "sha256": v.sha256,
                "createdBy": str(v.created_by),
                "createdAt": v.created_at.isoformat(),
                "note": v.note,
            }
            for v in versions
        ],
        "generations": [
            {
                "id": int(g.id),
                "parentId": int(g.parent_id) if g.parent_id is not None else None,
                "manifest": g.manifest,
                "manifestDigest": g.manifest_digest,
                "policyVersion": g.policy_version,
                "policyDigest": g.policy_digest,
                "action": g.action,
                "snapshotNo": int(g.snapshot_no) if g.snapshot_no is not None else None,
                "restoredFromId": int(g.restored_from_id)
                if g.restored_from_id is not None
                else None,
                "createdBy": str(g.created_by),
                "createdAt": g.created_at.isoformat(),
                "note": g.note,
            }
            for g in generations
        ],
    }

    encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    # 使用低层描述符确保文件创建时即收紧权限（POSIX 上严格 0600）
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(out_path, flags, 0o600)
    try:
        os.write(fd, encoded)
    finally:
        os.close(fd)
    try:
        os.chmod(out_path, 0o600)
    except OSError:
        pass
    return out_path


def apply_sync(
    engine: Engine,
    *,
    backup_dir: Path,
    reset_runtime_policy: bool = False,
    note: str = "promptops.sync 资产结构收敛同步",
    actor_id: UUID = SYNC_SYSTEM_ACTOR_ID,
) -> dict[str, Any]:
    """执行受备份保护的单事务资产收敛同步（幂等；冲突或活跃租约存在时拒绝提交）。"""
    sessions = sessionmaker(engine, expire_on_commit=False)
    bundled = bundled_files()

    # 先只读检查冲突与校验错误，并写出 0600 备份
    with sessions() as session:
        preview = compute_sync_plan(session)
        if preview.conflicts:
            raise PromptOpsError(
                "sync_dual_conflict",
                409,
                detail={"conflicts": list(preview.conflicts)},
            )
        if preview.validation_errors:
            raise PromptOpsError(
                "sync_validation_failed",
                422,
                detail={"errors": list(preview.validation_errors)},
            )
        backup_path = _write_backup(session, backup_dir)

    with sessions.begin() as session:
        head = session.scalar(select(PromptHead).where(PromptHead.id == 1).with_for_update())
        if head is None:
            raise PromptOpsError("prompt_head_missing", 503)

        if reset_runtime_policy:
            # 有效执行租约存在时拒绝重置部署策略指纹
            active_leases = session.scalars(
                select(AgentRunJob.run_id).where(AgentRunJob.status.in_(("leased", "reclaiming")))
            ).all()
            if active_leases:
                raise PromptOpsError(
                    "active_execution_leases_exist",
                    409,
                    detail={"activeLeaseCount": len(active_leases)},
                )
            ctrl = session.get(RuntimeControl, "execution")
            if ctrl is not None:
                ctrl.policy_sha256 = None

        plan = compute_sync_plan(session)
        if plan.conflicts:
            raise PromptOpsError(
                "sync_dual_conflict",
                409,
                detail={"conflicts": list(plan.conflicts)},
            )
        if plan.validation_errors:
            raise PromptOpsError(
                "sync_validation_failed",
                422,
                detail={"errors": list(plan.validation_errors)},
            )
        if plan.already_synced:
            return {
                "status": "already_synced",
                "backupPath": str(backup_path),
                "generation": int(head.generation) if head.generation is not None else None,
                "snapshotNo": int(head.last_snapshot_no) if head.last_snapshot_no > 0 else None,
                "resetRuntimePolicy": reset_runtime_policy,
            }

        active_manifest, active_bodies = _load_active_bodies(session, head)
        now = datetime.now(UTC)
        new_manifest: dict[str, int] = {}
        changed_paths: list[str] = []

        for path, body in sorted(plan.target_active_bodies.items()):
            file_row = session.get(PromptFile, path)
            bfile = bundled.get(path)
            if file_row is None:
                file_row = PromptFile(
                    path=path,
                    portable_key=portable_key(path),
                    origin="bundled" if bfile is not None else "online",
                    edit_rev=1,
                    max_version=0,
                    active_epoch=0,
                    draft_body=None,
                    draft_base_version=None,
                    draft_base_epoch=None,
                    last_import_body=bfile.body if bfile is not None else None,
                    last_import_hash=bfile.sha256 if bfile is not None else None,
                    updated_by=actor_id,
                    updated_at=now,
                )
                session.add(file_row)
                session.flush()
            elif bfile is not None:
                file_row.last_import_body = bfile.body
                file_row.last_import_hash = bfile.sha256

            if path in active_manifest and active_bodies.get(path) == body:
                new_manifest[path] = active_manifest[path]
            else:
                next_ver = int(file_row.max_version) + 1
                session.add(
                    PromptVersion(
                        path=path,
                        version=next_ver,
                        body=body,
                        byte_count=len(body.encode("utf-8")),
                        sha256=sha256_text(body),
                        created_by=actor_id,
                        created_at=now,
                        note=note,
                    )
                )
                file_row.max_version = next_ver
                file_row.active_epoch = int(file_row.active_epoch) + 1
                file_row.edit_rev = int(file_row.edit_rev) + 1
                file_row.updated_by = actor_id
                file_row.updated_at = now
                new_manifest[path] = next_ver
                changed_paths.append(path)

            # 迁移未发布草稿到对应新资产，保留独立发布步骤
            draft_body = plan.target_draft_bodies.get(path)
            if draft_body is not None and file_row.draft_body != draft_body:
                file_row.draft_body = draft_body
                file_row.draft_base_version = new_manifest[path]
                file_row.draft_base_epoch = int(file_row.active_epoch)
                file_row.edit_rev = int(file_row.edit_rev) + 1
                file_row.updated_by = actor_id
                file_row.updated_at = now

        next_snap_no = int(head.last_snapshot_no) + 1
        policy_digest = current_policy_digest(POLICY_VERSION)
        gen = PromptGeneration(
            parent_id=head.generation,
            manifest=new_manifest,
            manifest_digest=canonical_hash(new_manifest),
            policy_version=POLICY_VERSION,
            policy_digest=policy_digest,
            action="all",
            snapshot_no=next_snap_no,
            restored_from_id=None,
            created_by=actor_id,
            created_at=now,
            note=note,
        )
        session.add(gen)
        session.flush()
        head.generation = int(gen.id)
        head.last_snapshot_no = next_snap_no

        return {
            "status": "applied",
            "backupPath": str(backup_path),
            "generation": int(gen.id),
            "snapshotNo": next_snap_no,
            "changedPaths": changed_paths,
            "preservedOnlinePaths": list(plan.preserved_online_paths),
            "migratedDraftPaths": list(plan.migrated_draft_paths),
            "resetRuntimePolicy": reset_runtime_policy,
        }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m compass_agent.promptops.sync",
        description="PromptOps 资产源码导出与数据库收敛同步工具",
    )
    parser.add_argument(
        "--write-sources",
        action="store_true",
        help="从代码权威 ToolSpec 与场景目录刷新源码 JSON（不改动数据库）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="执行备份并在单事务内提交数据库资产收敛同步（默认仅预览）",
    )
    parser.add_argument(
        "--reset-runtime-policy",
        action="store_true",
        help="在无有效执行租约时清空 agent_runtime_control.policy_sha256",
    )
    parser.add_argument(
        "--backup-dir",
        default="work/promptops-assets-upgrade",
        help="提交前备份目录（默认 work/promptops-assets-upgrade）",
    )
    parser.add_argument(
        "--note",
        default="promptops.sync 资产结构收敛同步",
        help="新版本与快照记录的发布说明",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    result: dict[str, Any] = {}
    if args.write_sources:
        written = write_authoritative_sources()
        result["writtenSources"] = written
        if not args.apply and not args.reset_runtime_policy:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

    settings = Settings()  # type: ignore[call-arg]
    engine = create_engine(settings.database_url)
    try:
        if not args.apply:
            with Session(engine) as session:
                plan = compute_sync_plan(session)
            result["mode"] = "preview"
            result["alreadySynced"] = plan.already_synced
            result["hadLegacyLayout"] = plan.had_legacy_layout
            result["newVersions"] = [{"path": p, "nextVersion": v} for p, v in plan.new_versions]
            result["preservedOnlinePaths"] = list(plan.preserved_online_paths)
            result["migratedDraftPaths"] = list(plan.migrated_draft_paths)
            result["conflicts"] = list(plan.conflicts)
            result["validationErrors"] = list(plan.validation_errors)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1 if (plan.conflicts or plan.validation_errors) else 0

        applied = apply_sync(
            engine,
            backup_dir=Path(args.backup_dir),
            reset_runtime_policy=args.reset_runtime_policy,
            note=args.note,
        )
        result["mode"] = "apply"
        result.update(applied)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except PromptOpsError as exc:
        print(
            json.dumps(
                {"error": exc.code, "status": exc.status, "detail": exc.detail},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
