"""在发送前封装记忆。偏好优先，任何一组都不能借用另一组的配额。"""

import asyncio
import re
from xml.sax.saxutils import escape

from compass_agent.memory.recent_prompts import recent_prompts
from compass_agent.prompt_assets import factory_text

SECTION_BUDGETS = {
    "user_preferences": 600,
    "active_business_context": 700,
    "recent_user_focus": 700,
    "recalled_memories": 800,
}
TOTAL_MEMORY_TOKEN_BUDGET = 2800
POLICY = factory_text("shared/fragments/memory-policy.md")


def analytical(question):
    return bool(
        re.search(
            r"分析|归因|复盘|经营|走势|趋势|同比|环比|异动|原因|回顾|查找|翻查|"
            r"之前|上次|历史|记忆|还记得|决策|偏好|别名|回忆",
            question,
        )
    )


def cost(text):
    # 与个人 L24 的 canonical 字节计量一致。把一个 UTF-8 字节作为保守上界。
    from compass_agent.context_runtime.pipeline import canonical

    return len(canonical(text))


def clean(value):
    return escape(re.sub(r"[\x00-\x1f]+", " ", str(value)))


def pack(groups):
    blocks = []
    opening, closing = "<memory_context>\n", "\n</memory_context>"
    seen = set()
    for name, limit in SECTION_BUDGETS.items():
        lines = []
        if name == "recalled_memories":
            # 先为外层标签留出空间，避免最后一条超长导致整个召回区被丢弃。
            prefix = opening + "\n".join(blocks) + "\n"
            limit = min(limit, TOTAL_MEMORY_TOKEN_BUDGET - cost(prefix + closing))

        def wrap(rows, section=name):
            return f"<{section}>\n" + "\n".join(rows) + f"\n</{section}>"

        for row in groups.get(name, [])[: 12 if name == "recent_user_focus" else 8]:
            if isinstance(row, str):
                line = "- " + clean(row)
                key = row
            else:
                key = row["id"]
                line = f"- [{clean(key)} | {clean(row['memory_type'])}"
                if row.get("valid_to"):
                    line += " | 截至 " + clean(row["valid_to"])[:10]
                line += "] " + clean(row["content"])
            if key in seen:
                continue
            # 长条目缩到剩余空间。始终保留完整标签与 XML 转义实体。
            if cost(wrap([*lines, line])) > limit:
                lo, hi = 0, len(line)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if cost(wrap([*lines, line[:mid] + "…"])) <= limit:
                        lo = mid
                    else:
                        hi = mid - 1
                line = re.sub(r"&[^;]*$", "", line[:lo]) + "…"
                if len(line) <= 3 or (not isinstance(row, str) and "] " not in line):
                    break
            lines.append(line)
            seen.add(key)
        blocks.append(wrap(lines))
    return opening + "\n".join(blocks) + closing


class MemoryContextProvider:
    def __init__(self, client, store, run_id):
        self.client = client
        self.store = store
        self.run_id = run_id

    async def load(self, question):
        async def optional(call):
            try:
                async with asyncio.timeout(1.5):
                    return await call
            except Exception:
                # 不把连接串或用户正文写到错误日志，取消信号仍向上冒泡。
                return None

        pending = [
            optional(self.client.preload()),
            optional(
                asyncio.to_thread(
                    recent_prompts,
                    self.store.engine,
                    self.client.scope,
                    self.store.source_settings.compass_redis_url,
                    self.run_id,
                    self.store.source_settings.compass_redis_password.get_secret_value(),
                )
            ),
        ]
        if analytical(question):
            pending.append(optional(self.client.search(question[:200], limit=8)))
        preload, recent, *recall = await asyncio.gather(*pending)
        try:
            return pack(
                {
                    **(preload or {}),
                    "recent_user_focus": recent or [],
                    "recalled_memories": ((recall[0] or {}).get("items", []) if recall else []),
                }
            )
        except (KeyError, IndexError, TypeError, AttributeError, ValueError):
            return pack({})
