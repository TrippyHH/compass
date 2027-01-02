"""近期问题归 Agent 所有。Redis 不参与持久化，也不能成为可见性的依据。"""

import json
import logging
import re
from collections import deque
from itertools import groupby
from threading import Lock
from uuid import UUID

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from compass_agent.memory.client import MemoryClientScope
from compass_agent.runtime.entities import AgentMessage, AgentRun, AgentSession

logger = logging.getLogger(__name__)
MAX_SINGLE_PROMPT_CHARS = 240
MANAGEMENT = re.compile(
    r"记住|记一下|帮我记|保存.{0,5}记忆|忘掉|忘记|遗忘|删除.{0,10}记忆|"
    r"\b(?:remember|forget)\b",
    re.I,
)
BLOCK = re.compile(
    r"^\s*(?:[|+]|[-\d]{4}[-/]|(?:INFO|WARN|ERROR|DEBUG)\b|at\s|\w+\s*[,，\t])"
    r"|(?:\|.*\||\t.*\t|,.*,)",
    re.I,
)


def compact_user_prompt(raw: str) -> str | None:
    # 记忆管理指令不能借近期问题再次带回已软删的内容。
    if MANAGEMENT.search(raw):
        return None
    text = re.sub(r"```.*?(?:```|$)", " [含代码/数据片段] ", raw, flags=re.S)
    chunks = []
    for is_block, group in groupby(text.splitlines(), lambda line: bool(BLOCK.search(line))):
        lines = list(group)
        chunks.extend(["[含代码/数据片段]"] if is_block and len(lines) >= 4 else lines)
    text = " ".join(" ".join(chunks).split())
    if len(text) < 4 or text.lower().rstrip("。!！") in {
        "好的",
        "收到",
        "谢谢",
        "继续",
        "ok",
        "okay",
        "明白",
        "知道了",
        "谢谢你",
        "非常感谢",
    }:
        return None
    return text if len(text) <= MAX_SINGLE_PROMPT_CHARS else text[:180] + "…" + text[-55:]


def cache_key(scope: MemoryClientScope):
    return f"compass:recent_prompts:{scope.tenant}:{scope.workspace}:{scope.user}"


def cache(url, password=""):
    return redis.Redis.from_url(
        url,
        password=password or None,
        socket_connect_timeout=0.25,
        socket_timeout=0.25,
        retry=Retry(NoBackoff(), 0),
    )


def invalidate_on_commit(tx, settings, context):
    if (
        not getattr(settings, "memory_internal_token", "")
        or context.purpose != "chat"
        or context.scope.kind != "tenant"
        or not context.scope.workspace_id
    ):
        return
    key = cache_key(MemoryClientScope.from_context(context))

    # 先提交再失效，避免其他实例在提交前用旧库内容回填。
    def invalidate(_):
        try:
            with cache(
                settings.compass_redis_url, settings.compass_redis_password.get_secret_value()
            ) as connection:
                connection.delete(key)
        except (redis.RedisError, ValueError, OSError):
            logger.warning("recent_prompts_redis_bypass op=delete")

    event.listen(tx, "after_commit", invalidate, once=True)


# 只保留进程内近一千次观察的用户标识、数量和命中状态，不在统计中复制问题正文。

_samples = deque(maxlen=1000)
_samples_lock = Lock()


def record_window(scope, count, hit):
    with _samples_lock:
        _samples.append((scope, count, hit))


def window_stats(scope):
    with _samples_lock:
        records = [
            (s.user, n, h)
            for s, n, h in _samples
            if (s.tenant, s.workspace) == (scope.tenant, scope.workspace)
        ]
    last = {user: n for user, n, _ in records}
    return {
        "users": len(last),
        "samples": len(records),
        "mean_items": sum(last.values()) / len(last) if last else None,
        "hit_rate": 100 * sum(h for _, _, h in records) / len(records) if records else None,
    }


def recent_prompts(
    engine, scope: MemoryClientScope, redis_url: str, current_run: UUID, password=""
):
    key = cache_key(scope)
    with Session(engine) as db:
        source = (
            select(AgentMessage.id)
            .join(AgentRun, AgentRun.id == AgentMessage.run_id)
            .join(AgentSession, AgentSession.id == AgentRun.session_id)
            .where(
                AgentSession.tenant_id == UUID(scope.tenant),
                AgentSession.workspace_id == UUID(scope.workspace),
                AgentSession.owner_user_id == UUID(scope.user),
                AgentSession.deleted_at.is_(None),
                AgentSession.session_type == "chat",
                AgentMessage.channel == "conversation",
                AgentMessage.role == "user",
                AgentMessage.status == "completed",
                AgentMessage.run_id != current_run,
            )
            .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
            .limit(40)
        )
        # 只用 ID 序列验证版本。即使 DEL 时 Redis 离线或并发回填旧缓存，也不复用已删内容。
        ids = list(db.scalars(source))
        if not ids:
            record_window(scope, 0, False)
            return []
        version = [str(x) for x in ids]
        try:
            with cache(redis_url, password) as connection:
                raw = connection.get(key)
                if isinstance(raw, (str, bytes)):
                    data = json.loads(raw)
                    if (
                        isinstance(data, dict)
                        and data.get("version") == version
                        and isinstance(items := data.get("items"), list)
                        and all(isinstance(v, str) and len(v) <= 240 for v in items)
                    ):
                        record_window(scope, len(items[:12]), True)
                        return items[:12]
        except (redis.RedisError, ValueError, OSError):
            logger.warning("recent_prompts_redis_bypass op=get")
        texts = dict(
            db.execute(
                select(AgentMessage.id, AgentMessage.public_content).where(AgentMessage.id.in_(ids))
            ).all()
        )
        items = []
        for identifier in ids:
            if text := compact_user_prompt((texts.get(identifier) or {}).get("text", "")):
                items.append(text)
                if len(items) >= 15:
                    break
        try:
            with cache(redis_url, password) as connection:
                connection.set(
                    key,
                    json.dumps({"version": version, "items": items}, ensure_ascii=False),
                    ex=600,
                )
        except (redis.RedisError, ValueError, OSError):
            logger.warning("recent_prompts_redis_bypass op=set")
        record_window(scope, len(items[:12]), False)
        return items[:12]
