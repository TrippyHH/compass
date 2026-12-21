"""只对保留的工作副本剪枝，分段交接全部成功后才替换快照。"""

import json

from compass_agent.context_runtime.history import dependencies
from compass_agent.context_runtime.pipeline import FRAME_BYTE_LIMIT, input_budget
from compass_agent.llm.continuation import canonical
from compass_agent.runtime.private_state import digest
from compass_agent.schemas import ChatMessage, GenerateInput


def measure(value, extra=0):
    data = value.model_dump(mode="json", exclude_none=True, exclude={"continuation_token"})
    return len(canonical(data)) + 8 * len(value.messages) + extra


def prune(message):
    data = message.model_dump(mode="json", exclude_none=True)
    if message.role == "tool":
        try:
            payload = json.loads(message.content or "")
        except ValueError:
            return data
        # 已经有原件时只省去重复样例。错误、关键值和没有回读途径的数据保留。
        if isinstance(payload, dict) and payload.get("ref") and payload.get("format"):
            for key in ("preview", "excerpt", "data"):
                if key in payload and len(canonical(payload[key])) > 512:
                    payload[key + "Omitted"] = True
                    del payload[key]
            data["content"] = payload
    return data


def summary_message(snapshot):
    return ChatMessage(
        role="user",
        content=canonical(
            {
                "source": "historySummary",
                "coveredTurns": len(snapshot["selectedGroupIds"]),
                "handover": snapshot["text"],
            }
        ).decode(),
    )


def recent_turns(groups, selected_ids, budget):
    # 只回填从最新轮向前连续的完整原文，最新轮过大时允许一轮都不回填。
    tail = []
    for group in reversed(groups):
        if group.id not in selected_ids:
            break
        cost = sum(
            len(canonical(m.model_dump(mode="json", exclude_none=True))) + 9 for m in group.messages
        )
        if cost > budget:
            break
        budget -= cost
        tail.append(group)
    return tail[::-1]


def _request(policy, question, previous, parts, output):
    content = {
        "currentQuestion": question,
        "previousSummary": previous,
        "groups": parts,
        "outputTokenBudget": output,
        "targetSummaryTokens": min(768, max(1, output // 2)),
    }
    return GenerateInput(
        messages=[
            ChatMessage(role="system", content=policy),
            ChatMessage(role="user", content=canonical(content).decode()),
        ],
        max_tokens=output,
        thinking=False,
        stream=False,
    )


async def compact(
    calls,
    groups,
    *,
    question,
    policy,
    limits,
    capacity,
    profile_limit=None,
    profile_input=None,
    previous=None,
    omitted=(),
):
    # 每个权限域单独摘要，不能把上个域的交接带进下个域的模型请求。
    domains: dict[str, list] = {}
    for group in groups:
        domains.setdefault(digest(group.source_deps), []).append(group)
    if len(domains) > 1:
        segments = {}
        for key, subset in domains.items():
            segment = await compact(
                calls,
                subset,
                question=question,
                policy=policy,
                limits=limits,
                capacity=capacity,
                profile_limit=profile_limit,
                profile_input=profile_input,
                previous=(previous or {}).get("segments", {}).get(key),
                omitted=omitted,
            )
            if not segment:
                return None
            segments[key] = segment
        return {
            "segments": segments,
            "text": "\n".join(s["text"] for s in segments.values()),
            "sourceDeps": dependencies(groups),
            "minTrustLevel": "observation",
            "selectedGroupIds": [g.id for g in groups],
            "omittedGroupIds": list(omitted),
            "coveredRanges": [r for g in groups for r in g.ranges],
            "attemptRefs": [ref for s in segments.values() for ref in s["attemptRefs"]],
            "prunedBytes": sum(s["prunedBytes"] for s in segments.values()),
        }
    caps = [2048, capacity // 10]
    caps.extend(n for n in (limits.max_output_tokens, profile_limit) if n is not None)
    output = min(caps)
    if output < 1 or not groups:
        return None
    limit = min(FRAME_BYTE_LIMIT, input_budget(limits, output))
    if profile_input is not None:
        limit = min(limit, profile_input - 32)
    if limit <= 0:
        return None
    hashes = {g.id: g.content_hash for g in groups}
    version = digest([question, policy, output, limit])
    old = previous or {}
    # 使用范围差集而非最大轮号。已覆盖内容或权限改变，不能沿用含旧数据的摘要。
    if old.get("version") != version or any(
        hashes.get(k) != v for k, v in old.get("hashes", {}).items()
    ):
        old = {}
    missing = [g for g in groups if g.id not in old.get("hashes", {})]
    if not missing:
        return old
    text: str = old.get("text", "")
    attempts = list(old.get("attemptRefs", []))
    parts = []
    saved = old.get("prunedBytes", 0)
    for group in missing:
        data = [prune(m) for m in group.messages]
        saved += max(0, len(canonical(group.view()["messages"])) - len(canonical(data)))
        parts.append({"groupId": group.id, "messages": data})
    hard_limit = limit
    retries = 0
    while parts:
        # 摘要再短也需要容纳提示词和上一批交接。输出截断只重试当前批，不提交残缺摘要。
        overhead = measure(_request(policy, question, text, [], output))
        limit = min(hard_limit, overhead + max(1024, output * 12 - overhead) // (2**retries))
        # 先按整轮打包。单轮仍过长才拆消息，最后才按字符切分超大单元。
        batch = []
        while (
            parts and measure(_request(policy, question, text, [*batch, parts[0]], output)) <= limit
        ):
            batch.append(parts.pop(0))
        if not batch:
            item = parts.pop(0)
            if "messages" in item:
                units = []
                for pos, m in enumerate(item["messages"]):
                    if m["role"] == "tool" and units and units[-1]["role"] == "assistant":
                        units[-1]["batch"].append(m)
                    else:
                        units.append(
                            {
                                "groupId": item["groupId"],
                                "position": pos,
                                "role": m["role"],
                                "batch": [m],
                            }
                        )
                parts[:0] = units
                continue
            raw = item.get("fragment") or canonical(item.pop("batch")).decode()
            start = item.get("start", 0)
            low, high = 0, min(len(raw), limit)
            while low < high:
                mid = (low + high + 1) // 2
                candidate = {**item, "start": start, "fragment": raw[:mid]}
                if measure(_request(policy, question, text, [candidate], output)) <= limit:
                    low = mid
                else:
                    high = mid - 1
            if not low:
                return None
            batch = [{**item, "start": start, "fragment": raw[:low]}]
            if low < len(raw):
                parts.insert(0, {**item, "start": start + low, "fragment": raw[low:]})
        result = await calls.summarize(
            _request(policy, question, text, batch, output), digest([version, hashes, batch, text])
        )
        if result.get("reason") == "truncated" and retries < 2:
            parts[:0] = batch
            retries += 1
            continue
        retries = 0
        text = (result.get("text") or "").strip()
        if not text:
            return None
        attempts.append(result["attempt"])
    return {
        "minTrustLevel": "observation",
        "text": text,
        "hashes": hashes,
        "version": version,
        "queryHash": digest(question),
        "promptVersion": digest(policy),
        "selectedGroupIds": list(hashes),
        "omittedGroupIds": list(omitted),
        "sourceDeps": dependencies(groups),
        "coveredRanges": [r for g in groups for r in g.ranges],
        "attemptRefs": attempts,
        "prunedBytes": saved,
    }
