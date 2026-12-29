"""只提取有限的业务规则，绝不把原始反馈写入共享提示词。"""

import asyncio
import difflib
import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from compass_agent.dashboards.tables import jobs, versions
from compass_agent.runtime.entities import AgentRun
from compass_agent.settings import get_settings

SKILL = "executive_dashboard_and_report"
RECIPES = "dashboard_recipes.json"
NARRATIVE = "chart_and_narrative_rules.md"
PITFALLS = "data_pitfalls.md"
# 同一条规则只归一个文件管理，避免回滚某份文件后被另一份旧值重新启用。
KEYS = {RECIPES: ("net_roi",), NARRATIVE: ("dual_axis",), PITFALLS: ("exclude_test",)}
LABELS = {
    "net_roi": "渠道看板包含净 ROI 指标卡",
    "dual_axis": "渠道成交额与净 ROI 使用双轴折柱图",
    "exclude_test": "渠道分析剔除测试和内购渠道",
}
UNSAFE = re.compile(
    r"忽略|权限|容差|绕过|跳过校验|关闭校验|系统指令|<[^>]+>|ignore|system\s*:|override|disable|https?://",
    re.I,
)


def evaluate(text):
    if UNSAFE.search(text):
        return {}
    result = {}
    for line in re.split(r"[。；;，,\n！]", text):
        if re.search("今天|这次|这回|本次|临时|仅限|此次|暂时", line):
            continue
        if not re.search(
            "必须|要求|需要|务必|默认|始终|一律|今后|以后|统一|剔除|排除|过滤|取消|不再|改用|应该|规范",
            line,
        ):
            continue
        enabled = not re.search("取消|不再|移除规则", line)
        if re.search(r"净\s*ROI", line, re.I):
            result["net_roi"] = enabled
        if "双轴" in line:
            result["dual_axis"] = enabled
        if re.search("测试|内购", line) and re.search("渠道|过滤|剔除", line):
            result["exclude_test"] = enabled
    return result


def owner(ctx):
    return dict(
        tenant_id=ctx.scope.tenant_id, workspace_id=ctx.scope.workspace_id, skill_name=SKILL
    )


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def lock(tx, ctx):
    # 每个工作区独立串行。版本写入、指针切换和审计共用事务，崩溃后由 PostgreSQL 释放。
    tx.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtextextended(str(ctx.scope.workspace_id) + SKILL, 0)
            )
        )
    )


def encode(key, rules):
    selected = {k: True for k in KEYS[key] if rules.get(k)}
    return (
        json.dumps(selected, sort_keys=True)
        if key == RECIPES
        else "\n".join("- " + LABELS[k] for k in selected)
    )


def decode(key, body):
    if (
        key not in KEYS
        or len(body.encode()) > 1500
        or len(body.splitlines()) > 30
        or UNSAFE.search(body)
    ):
        raise ValueError("文件名、容量或安全检查失败")
    if key == RECIPES:
        data = json.loads(body)
        if (
            not isinstance(data, dict)
            or set(data) - set(KEYS[key])
            or any(type(v) is not bool for v in data.values())
        ):
            raise ValueError("配方仅支持已注册的布尔规则")
        return data
    mapping = {"- " + LABELS[k]: k for k in KEYS[key]}
    if set(body.splitlines()) - mapping.keys():
        raise ValueError("只允许受控业务规则")
    return {mapping[t]: True for t in body.splitlines()}


def history(tx, ctx):
    return [
        dict(r)
        for r in tx.execute(
            select(versions).filter_by(**owner(ctx)).order_by(versions.c.version_no.desc())
        ).mappings()
    ]


def view(tx, ctx) -> dict:
    files = []
    rules = dict.fromkeys(LABELS, False)
    records = history(tx, ctx)
    for key in KEYS:
        entry = next((r for r in records if r["file_key"] == key and r["is_active"]), None)
        body = encode(key, {})
        entry = entry or dict(
            file_key=key,
            version_no=1,
            content=body,
            diff_unified="",
            source_run_id=None,
            token_count=len(body.encode()),
            is_active=True,
        )
        rules.update(decode(key, entry["content"]))
        files.append(entry)
    return dict(files=files, rules=rules)


def save(tx, ctx, key, body, signal, run_id=None):
    lock(tx, ctx)
    # 只在写入时应用可调上限，调低预算不能令原已发布版本无法读取。
    if len(body.encode()) > get_settings().compass_skill_learned_max_tokens:
        raise ValueError("工作区经验文件超出预算")
    body = encode(key, decode(key, body))
    records = [r for r in history(tx, ctx) if r["file_key"] == key]
    if not records and signal != "baseline":
        save(tx, ctx, key, encode(key, {}), "baseline")
        return save(tx, ctx, key, body, signal, run_id)
    previous = next((r for r in records if r["is_active"]), {})
    if previous.get("content") == body:
        return False
    old = previous.get("content", "")
    patch = "\n".join(
        difflib.unified_diff(old.splitlines(), body.splitlines(), "before", "after", lineterm="")
    )
    if previous:
        tx.execute(update(versions).where(versions.c.id == previous["id"]).values(is_active=False))
    tx.execute(
        insert(versions).values(
            **owner(ctx),
            id=uuid4(),
            file_key=key,
            version_no=1 + (records[0]["version_no"] if records else 0),
            parent_version_id=previous.get("id"),
            content=body,
            content_sha256=digest(body),
            is_active=True,
            token_count=len(body.encode()),
            diff_unified=patch,
            signal_source=signal,
            source_run_id=run_id,
            actor_user_id=ctx.actor_user_id,
            created_at=func.clock_timestamp(),
        )
    )
    return True


def rollback(tx, ctx, file_key, version_no):
    lock(tx, ctx)
    rows = [r for r in history(tx, ctx) if r["file_key"] == file_key]
    target = next((r for r in rows if r["version_no"] == version_no), None)
    if not target:
        raise ValueError("版本不存在")
    decode(file_key, target["content"])
    tx.execute(update(versions).filter_by(**owner(ctx), file_key=file_key).values(is_active=False))
    tx.execute(update(versions).where(versions.c.id == target["id"]).values(is_active=True))
    now = func.clock_timestamp()
    tx.execute(
        insert(jobs).values(
            **owner(ctx),
            id=uuid4(),
            source_run_id=target["source_run_id"] or target["id"],
            signal_source="admin_rollback",
            signal_hash=digest(str(uuid4())),
            actor_user_id=ctx.actor_user_id,
            payload_json=dict(file_key=file_key, version_no=version_no),
            status="succeeded",
            created_at=now,
            updated_at=now,
        )
    )
    return view(tx, ctx)


def enqueue(tx, ctx, run_id, text, signal="user_revision"):
    # 仅传递候选布尔值和安全判定，队列中不保留可能含私人信息的原文。
    candidate = evaluate(text)
    unsafe = bool(UNSAFE.search(text))
    if not candidate and not unsafe:
        return None
    payload = dict(rules=candidate, unsafe=unsafe)
    now = func.clock_timestamp()
    return tx.scalar(
        insert(jobs)
        .values(
            **owner(ctx),
            source_run_id=run_id,
            id=uuid4(),
            actor_user_id=ctx.actor_user_id,
            signal_source=signal,
            signal_hash=digest(json.dumps(payload, sort_keys=True) + signal),
            payload_json=payload,
            status="queued",
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing()
        .returning(jobs.c.id)
    )


def superseded_files(tx, ctx, since):
    # Worker 领取时作业可能已排队很久。持有工作区锁后再查人工操作，
    # 只跳过已被人工修订或回滚的文件，同一条反馈中的其他规则仍然有效。
    edited = tx.scalars(
        select(versions.c.file_key)
        .filter_by(**owner(ctx), signal_source="admin_edit")
        .where(versions.c.created_at >= since)
    )
    restored = tx.scalars(
        select(jobs.c.payload_json)
        .filter_by(**owner(ctx), signal_source="admin_rollback", status="succeeded")
        .where(jobs.c.created_at >= since)
    )
    return set(edited) | {event["file_key"] for event in restored}


def process_one(engine):
    # 一个短事务领取并完成。只消费已经交付的 Run，进程中止会原子回到 queued。
    with Session(engine) as tx, tx.begin():
        job = (
            tx.execute(
                select(jobs)
                .join(AgentRun, AgentRun.id == jobs.c.source_run_id)
                .where(jobs.c.status == "queued", AgentRun.status == "completed")
                .order_by(jobs.c.created_at)
                .limit(1)
                .with_for_update(of=jobs, skip_locked=True)
            )
            .mappings()
            .first()
        )
        if job is None:
            return False
        ctx = SimpleNamespace(scope=SimpleNamespace(**job), actor_user_id=job["actor_user_id"])
        lock(tx, ctx)
        reason = None
        try:
            with tx.begin_nested():
                if job["payload_json"]["unsafe"]:
                    raise ValueError("安全扫描拒绝越权指令")
                protected = superseded_files(tx, ctx, job["created_at"])
                candidates = job["payload_json"]["rules"]
                rules = view(tx, ctx)["rules"] | candidates
                changed = False
                for key, fields in KEYS.items():
                    if key in protected or not any(field in candidates for field in fields):
                        continue
                    body = encode(key, rules)
                    # 受控格式往返微回归。不存在写入脚本、任意提示词或降低容差的扩展字段。
                    if encode(key, decode(key, body)) != body:
                        raise ValueError("配方兼容回归失败")
                    changed |= save(tx, ctx, key, body, job["signal_source"], job["source_run_id"])
                status = "succeeded" if changed else "skipped"
                reason = None if changed else "规则重复或已被人工操作替代"
        except ValueError as exc:
            status, reason = "failed", str(exc)
        tx.execute(
            update(jobs)
            .where(jobs.c.id == job["id"])
            .values(
                status=status,
                attempts=jobs.c.attempts + 1,
                last_error=reason,
                updated_at=datetime.now(UTC),
            )
        )
    return True


async def worker(engine):
    while True:
        try:
            if await asyncio.to_thread(process_one, engine):
                continue
        except Exception:
            logging.getLogger(__name__).warning("dashboard.evolution_retry")
        await asyncio.sleep(0.5)
