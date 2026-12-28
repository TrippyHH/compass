"""每个 Run 独立的只读索引与有序发现记录。检索结果不能扩大注册表的权限。"""

import hashlib
import math
import re
from collections import Counter, defaultdict
from time import perf_counter

from compass_agent.tools.contracts import McpBinding, RegisteredTool, json_bytes


def tokens(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()
    for part in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text):
        if part.isascii() or len(part) < 2:
            yield part
        else:
            yield from (part[i : i + 2] for i in range(len(part) - 1))


def encoded(definitions):
    return json_bytes([d.model_dump() for d in definitions])


class SearchPool:
    def __init__(self, entries: tuple[RegisteredTool, ...], servers, modes, settings):
        self.mode = settings.compass_tool_search_mode
        self.items = {}
        self.activated = []
        self.labels = {}
        self.aliases = defaultdict(list)
        self.index = defaultdict(list)
        self.examples = {}
        self.sizes = {}
        self.hint = ""
        self.digest = ""
        self.slots = self.remaining = 0
        auto = [
            e.definition
            for e in entries
            if isinstance(e.binding, McpBinding)
            and modes.get(str(e.binding.connection_id), "auto") == "auto"
        ]
        overflow = (
            len(auto) > settings.compass_tool_search_eager_limit
            or len(encoded(auto)) > settings.compass_tool_search_eager_bytes
        )
        counts = {}
        for entry in sorted(entries, key=lambda e: e.name):
            b = entry.binding
            if not isinstance(b, McpBinding) or not entry.definition:
                continue
            server = servers[b.connection_id]
            remote = b.remote_name
            name = entry.name
            label = f"{server}/{remote}"
            self.labels[name] = label
            mode = modes.get(str(b.connection_id), "auto")
            if self.mode == "off" or (
                self.mode != "always" and not (mode == "deferred" or mode == "auto" and overflow)
            ):
                continue
            summary = entry.definition.function.description[:240]
            self.items[name] = dict(
                toolName=name, remoteName=remote, serverName=server, summary=summary
            )
            self.sizes[name] = len(json_bytes(entry.definition.model_dump())) + 1
            for alias in (name, remote, label):
                self.aliases[alias.casefold()].append(name)
            self.examples.setdefault(server, []).append(remote)
            # 工具名的权重高于描述，避免长文档中的重复词淹没短名称。
            counts[name] = Counter(
                [*tokens(remote)] * 3 + [*tokens(server)] * 2 + list(tokens(summary))
            )
        avg = sum(c.total() for c in counts.values()) / max(1, len(counts))
        for name, words in counts.items():
            norm = 1.2 * (0.25 + 0.75 * words.total() / max(1, avg))
            for term, freq in words.items():
                self.index[term].append((name, 2.2 * freq / (freq + norm)))
        if self.items:
            self.hint = (
                "按需工具目录（仅作索引，调用 tool_search 后使用返回的 toolName）"
                + json_bytes(self.available()).decode()
            )

    def available(self):
        return [
            {"serverName": k, "examples": sorted(set(v))[:3]}
            for k, v in sorted(self.examples.items())
        ]

    def rank(self, query):
        if query.startswith("select:"):
            return list(
                dict.fromkeys(
                    n
                    for s in query[7:].split(",")
                    for n in self.aliases.get(s.strip().casefold(), ())
                )
            )
        scores = Counter()
        for term in sorted(set(tokens(query))):
            hits = self.index.get(term, ())
            idf = math.log((len(self.items) + 1) / (len(hits) + 0.5))
            for name, score in hits:
                scores[name] += idf * score
        return [n for n, _ in scores.most_common(10)]

    def observe(self, definitions):
        # 从模型实际收到的帧计算余量。恢复时同样经过这里，不能从 256 个候选直接推算。
        self.slots = 32 - len(definitions)
        self.remaining = 65536 - len(encoded(definitions))

    def restore(self, payload):
        # 已提交的工具回执是恢复依据。重复回放不能改变激活顺序或重复扣减预算。
        for match in payload.get("matches", []):
            name = match["toolName"]
            if name in self.items and name not in self.activated:
                self.activated.append(name)
                self.slots -= 1
                self.remaining -= self.sizes[name]

    def find(self, query, limit=5):
        start = perf_counter()
        hits = self.rank(query)[:limit]
        matches = []
        for name in hits:
            if name not in self.activated and (
                self.slots <= 0 or self.remaining < self.sizes[name]
            ):
                continue
            matches.append(self.items[name])
            self.restore({"matches": [self.items[name]]})
        result: dict = dict(
            matchKind="exact_select" if query.startswith("select:") else "bm25",
            elapsedMs=round((perf_counter() - start) * 1000, 3),
        )
        if not hits:
            result.update(
                status="empty",
                reason="no_match",
                availableServers=self.available(),
                nextAction="换关键词，或使用 select:服务名/工具名",
            )
        elif not matches:
            result.update(
                status="budget_exceeded",
                remainingSlots=self.slots,
                remainingBytes=self.remaining,
                nextAction="复用已激活工具或委派 sub_agent",
            )
        else:
            result.update(status="activated", matches=matches)
        return result

    def trace(self, visible, trace):
        base = [d for d in visible if d.function.name not in self.items]
        if not self.digest:
            self.digest = hashlib.sha256(encoded(base) + self.hint.encode()).hexdigest()
        full = (
            len(encoded([d for d in base if d.function.name != "tool_search"]))
            + sum(self.sizes.values())
            + 3
        ) // 4
        saved = max(0, full - trace["declaration_tokens"])
        trace.update(
            tool_search_active=True,
            tool_search_mode=self.mode,
            deferred_universe_count=len(self.items),
            activated_deferred_count=len(visible) - len(base),
            full_declaration_tokens=full,
            saved_declaration_tokens=saved,
            token_saving_ratio=saved / max(1, full),
            prefix_digest=self.digest,
        )
