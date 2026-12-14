"""随包提示词三路合并导入预览与事务提交（仅写草稿，绝不自动覆盖已发布版本）。

三向核对规则（见 PROMPTOPS_TECH_DESIGN.md §3.4）：
- B = `last_import_body`（上次随包导入基线）
- L = 当前已安装 wheel 中的随包正文
- O = 若存在未发布草稿则取 `draft_body`，否则取当前生效正文
- 包内缺失的文件绝不触发删除在线文件。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from compass_agent.promptops.catalog import (
    BundledFile,
    bundled_files,
    bundled_package_digest,
    validate_asset_body,
)
from compass_agent.promptops.entities import (
    PromptCommand,
    PromptFile,
    PromptGeneration,
    PromptHead,
    PromptVersion,
)
from compass_agent.promptops.errors import PromptOpsError
from compass_agent.promptops.paths import canonical_hash, portable_key, sha256_text, validate_body

ImportKind = Literal["added", "updated", "aligned", "kept_online", "conflict"]
ConflictResolution = Literal["adopt_bundled", "keep_online", "merged"]


@dataclass(frozen=True)
class ImportItemPreview:
    """单条随包资产的三向合并预检结果。"""

    path: str
    kind: ImportKind
    edit_rev: int
    bundled_hash: str
    online_hash: str | None
    base_hash: str | None
    bundled_body: str | None = None
    online_body: str | None = None
    base_body: str | None = None


@dataclass(frozen=True)
class ImportChoice:
    """管理员在导入确认时提交的单文件决策与乐观锁修订号。"""

    path: str
    expected_edit_rev: int
    resolution: ConflictResolution
    merged_body: str | None = None


def _active_bodies(session: Session, head: PromptHead) -> dict[str, tuple[int, str]]:
    """按当前生效清单批量读取 (path, version) 正文，避免全表扫描历史版本。"""
    if head.generation is None:
        return {}
    gen = session.get(PromptGeneration, head.generation)
    if gen is None or not isinstance(gen.manifest, dict) or not gen.manifest:
        return {}
    keys = [(str(path), int(version)) for path, version in gen.manifest.items()]
    rows = session.scalars(
        select(PromptVersion).where(tuple_(PromptVersion.path, PromptVersion.version).in_(keys))
    ).all()
    by_key = {(row.path, int(row.version)): row.body for row in rows}
    result: dict[str, tuple[int, str]] = {}
    for path, version in keys:
        body = by_key.get((path, version))
        if body is not None:
            result[path] = (version, body)
    return result


def classify_import_item(
    bundled: BundledFile,
    existing: PromptFile | None,
    active_body: str | None,
    *,
    include_bodies: bool = False,
) -> ImportItemPreview:
    """对单份随包文件与线上文件执行三路合并分类。"""
    if existing is None:
        return ImportItemPreview(
            path=bundled.path,
            kind="added",
            edit_rev=0,
            bundled_hash=bundled.sha256,
            online_hash=None,
            base_hash=None,
            bundled_body=bundled.body if include_bodies else None,
        )

    online_body = existing.draft_body if existing.draft_body is not None else active_body
    base_body = existing.last_import_body
    online_hash = sha256_text(online_body) if online_body is not None else None
    base_hash = existing.last_import_hash

    if online_body is None:
        kind: ImportKind = "updated"
    elif bundled.body == online_body:
        # 随包与线上完全一致，直接记为已对齐（含初次认领同内容线上文件）
        kind = "aligned"
    elif base_body is None:
        # 线上已有独立内容且缺少导入基线，需人工决策
        kind = "conflict"
    elif bundled.body == base_body:
        # 随包未变、线上有编辑，自动保留线上编辑
        kind = "kept_online"
    elif online_body == base_body:
        # 线上未改、随包已更新，自动采纳为草稿
        kind = "updated"
    else:
        # 随包与线上相对基线均有独立修改，标记三路冲突
        kind = "conflict"

    return ImportItemPreview(
        path=bundled.path,
        kind=kind,
        edit_rev=int(existing.edit_rev),
        bundled_hash=bundled.sha256,
        online_hash=online_hash,
        base_hash=base_hash,
        bundled_body=bundled.body if (include_bodies and kind == "conflict") else None,
        online_body=online_body if (include_bodies and kind == "conflict") else None,
        base_body=base_body if (include_bodies and kind == "conflict") else None,
    )


def preview_bundled_import(
    session: Session,
    *,
    include_conflict_bodies: bool = True,
) -> dict:
    """只读预检随包目录与当前数据库差异，返回包摘要与分组统计。"""
    files = bundled_files()
    pkg_digest = bundled_package_digest(files)
    head = session.get(PromptHead, 1)
    active = _active_bodies(session, head) if head is not None else {}
    existing_map = {row.path: row for row in session.scalars(select(PromptFile)).all()}

    items: list[ImportItemPreview] = []
    counts = {"added": 0, "updated": 0, "aligned": 0, "kept_online": 0, "conflict": 0}
    for path, bundled in sorted(files.items()):
        active_entry = active.get(path)
        item = classify_import_item(
            bundled,
            existing_map.get(path),
            active_entry[1] if active_entry else None,
            include_bodies=include_conflict_bodies,
        )
        counts[item.kind] += 1
        items.append(item)

    return {
        "packageDigest": pkg_digest,
        "total": len(items),
        "counts": counts,
        "items": [
            {
                "path": item.path,
                "kind": item.kind,
                "editRev": item.edit_rev,
                "bundledHash": item.bundled_hash,
                "onlineHash": item.online_hash,
                "baseHash": item.base_hash,
                **(
                    {
                        "bundledBody": item.bundled_body,
                        "onlineBody": item.online_body,
                        "baseBody": item.base_body,
                    }
                    if item.kind == "conflict" and include_conflict_bodies
                    else {}
                ),
            }
            for item in items
        ],
    }


def execute_bundled_import(
    session: Session,
    *,
    package_digest: str,
    choices: list[ImportChoice],
    request_id: UUID,
    actor_id: UUID,
) -> dict:
    """在单事务内按管理员确认的包摘要、修订号与冲突选择执行随包导入（只写草稿）。"""
    files = bundled_files()
    current_digest = bundled_package_digest(files)
    if package_digest != current_digest:
        raise PromptOpsError(
            "import_package_changed",
            409,
            detail={"currentPackageDigest": current_digest},
        )

    input_hash = canonical_hash(
        {
            "action": "import",
            "packageDigest": package_digest,
            "choices": [
                {
                    "path": c.path,
                    "expectedEditRev": c.expected_edit_rev,
                    "resolution": c.resolution,
                    "mergedHash": sha256_text(c.merged_body) if c.merged_body is not None else None,
                }
                for c in sorted(choices, key=lambda x: x.path)
            ],
        }
    )

    # 锁定单例 PromptHead 串行化管理写
    head = session.scalar(select(PromptHead).where(PromptHead.id == 1).with_for_update())
    if head is None:
        raise PromptOpsError("prompt_head_missing", 503)

    # 幂等命令回放检查
    existing_cmd = session.get(PromptCommand, (actor_id, request_id))
    if existing_cmd is not None:
        if existing_cmd.input_hash != input_hash:
            raise PromptOpsError("request_id_conflict", 409)
        return dict(existing_cmd.receipt)

    active = _active_bodies(session, head)
    existing_map = {row.path: row for row in session.scalars(select(PromptFile)).all()}
    existing_portable_keys = {row.portable_key: row.path for row in existing_map.values()}
    choice_map = {c.path: c for c in choices}

    now = datetime.now(UTC)
    adopted = 0
    kept = 0
    skipped = 0
    touched_paths: list[str] = []

    for path, bundled in sorted(files.items()):
        existing = existing_map.get(path)
        active_entry = active.get(path)
        active_ver = active_entry[0] if active_entry else None
        active_body = active_entry[1] if active_entry else None
        preview = classify_import_item(bundled, existing, active_body)
        choice = choice_map.get(path)

        # 核对传入选择对应的文件修订号（文件级乐观锁）
        if choice is not None:
            actual_rev = int(existing.edit_rev) if existing is not None else 0
            if choice.expected_edit_rev != actual_rev:
                raise PromptOpsError(
                    "version_conflict",
                    409,
                    detail={
                        "path": path,
                        "expectedEditRev": choice.expected_edit_rev,
                        "actualEditRev": actual_rev,
                    },
                    current_version=actual_rev,
                )

        if preview.kind == "added":
            if choice is not None and choice.resolution == "keep_online":
                skipped += 1
                continue
            body_to_write = (
                choice.merged_body
                if (
                    choice is not None
                    and choice.resolution == "merged"
                    and choice.merged_body is not None
                )
                else bundled.body
            )
            validate_body(body_to_write)
            asset_issues = validate_asset_body(path, body_to_write)
            if asset_issues:
                from dataclasses import asdict as _asdict

                raise PromptOpsError(
                    asset_issues[0].code,
                    422,
                    detail={"issues": [_asdict(issue) for issue in asset_issues]},
                )
            pkey = portable_key(path)
            if pkey in existing_portable_keys and existing_portable_keys[pkey] != path:
                raise PromptOpsError(
                    "path_conflict",
                    409,
                    detail={"path": path, "conflictWith": existing_portable_keys[pkey]},
                )
            row = PromptFile(
                path=path,
                portable_key=pkey,
                origin="bundled",
                edit_rev=1,
                max_version=0,
                active_epoch=0,
                draft_body=body_to_write,
                draft_base_version=None,
                draft_base_epoch=0,
                last_import_body=bundled.body,
                last_import_hash=bundled.sha256,
                updated_by=actor_id,
                updated_at=now,
            )
            session.add(row)
            adopted += 1
            touched_paths.append(path)
            continue

        assert existing is not None
        if preview.kind == "aligned":
            # 认领一致文件：仅同步 last_import_* 基线，不改动草稿
            if existing.last_import_hash != bundled.sha256:
                existing.last_import_body = bundled.body
                existing.last_import_hash = bundled.sha256
                existing.updated_by = actor_id
                existing.updated_at = now
            kept += 1
            continue

        if preview.kind == "kept_online":
            kept += 1
            continue

        if preview.kind == "updated":
            if choice is not None and choice.resolution == "keep_online":
                existing.last_import_body = bundled.body
                existing.last_import_hash = bundled.sha256
                existing.updated_by = actor_id
                existing.updated_at = now
                kept += 1
                continue
            existing.draft_body = bundled.body
            existing.draft_base_version = active_ver
            existing.draft_base_epoch = int(existing.active_epoch)
            existing.last_import_body = bundled.body
            existing.last_import_hash = bundled.sha256
            existing.edit_rev = int(existing.edit_rev) + 1
            existing.updated_by = actor_id
            existing.updated_at = now
            adopted += 1
            touched_paths.append(path)
            continue

        # 三路冲突项必须由管理员显式提交决策
        if choice is None:
            raise PromptOpsError(
                "import_conflict_unresolved",
                409,
                detail={"path": path},
            )
        if choice.resolution == "keep_online":
            existing.last_import_body = bundled.body
            existing.last_import_hash = bundled.sha256
            existing.updated_by = actor_id
            existing.updated_at = now
            kept += 1
        elif choice.resolution == "adopt_bundled":
            existing.draft_body = bundled.body
            existing.draft_base_version = active_ver
            existing.draft_base_epoch = int(existing.active_epoch)
            existing.last_import_body = bundled.body
            existing.last_import_hash = bundled.sha256
            existing.edit_rev = int(existing.edit_rev) + 1
            existing.updated_by = actor_id
            existing.updated_at = now
            adopted += 1
            touched_paths.append(path)
        else:
            if not choice.merged_body:
                raise PromptOpsError("invalid_prompt_body", 422, detail={"path": path})
            validate_body(choice.merged_body)
            issues = validate_asset_body(path, choice.merged_body)
            if issues:
                raise PromptOpsError(
                    "validation_failed",
                    422,
                    detail={"path": path, "message": issues[0].message},
                )
            existing.draft_body = choice.merged_body
            existing.draft_base_version = active_ver
            existing.draft_base_epoch = int(existing.active_epoch)
            existing.last_import_body = bundled.body
            existing.last_import_hash = bundled.sha256
            existing.edit_rev = int(existing.edit_rev) + 1
            existing.updated_by = actor_id
            existing.updated_at = now
            adopted += 1
            touched_paths.append(path)

    receipt = {
        "action": "import",
        "requestId": str(request_id),
        "packageDigest": current_digest,
        "adopted": adopted,
        "kept": kept,
        "skipped": skipped,
        "paths": touched_paths,
    }
    session.add(
        PromptCommand(
            actor_id=actor_id,
            request_id=request_id,
            action="import",
            input_hash=input_hash,
            receipt=receipt,
            created_at=now,
        )
    )
    return receipt
