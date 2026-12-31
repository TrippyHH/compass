"""纯函数负责时间、标签和主题判定；不依据正文拒绝显式保存。"""

import calendar
import hashlib
import re
from datetime import UTC, datetime, timedelta
from heapq import nlargest

from .contracts import MID_TERM, Write


def content_hash(content: str) -> str:
    normalized = " ".join(content.lower().split())
    return hashlib.sha256(normalized.encode()).hexdigest()[:32]


def normalize_tags(tags: list[str]) -> list[str]:
    unique = {}
    for raw in tags:
        tag = raw.strip().lstrip("#＃").strip()
        if tag:
            unique.setdefault(tag.casefold(), tag)
    return list(unique.values())[:8]


def month_end(year, month):
    return datetime(year, month, calendar.monthrange(year, month)[1], 23, 59, 59, tzinfo=UTC)


def normalize_relative_valid_to(text: str, reference_time: datetime) -> datetime | None:
    ref = reference_time.astimezone(UTC)
    if re.search("年底前|今年底|年末前|到年底", text):
        return month_end(ref.year, 12)
    if match := re.search(r"(?i)(?:([12]\d{3})\s*年?\s*)?Q([1-4])(?!\d)", text):
        return month_end(int(match[1] or ref.year), 3 * int(match[2]))
    if "上个月" in text or "上月" in text:
        return ref.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(seconds=1)
    if re.search("本月底|月底前|本月末", text):
        return month_end(ref.year, ref.month)
    if match := re.search(r"未来\s*(\d{1,4})\s*天|(\d{1,4})\s*天内", text):
        return ref + timedelta(days=int(match[1] or match[2]))
    return None


def window(body: Write, now: datetime):
    start = (body.reference_time or now).astimezone(UTC)
    end = body.valid_to
    if not end and body.valid_days:
        end = start + timedelta(days=body.valid_days)
    defaulted = False
    # 归因中的日期描述历史事实，不应把长期归档误算成过期的中期例外。
    if body.memory_type in MID_TERM and not end:
        end = normalize_relative_valid_to(body.content, start)
        if not end:
            defaulted = True
            end = start + timedelta(days=60)
        elif end <= start and re.search("上个月|上月", body.content):
            start = end.replace(day=1, hour=0, minute=0, second=0)
        elif end <= start and re.search(r"[qQ][1-4]", body.content):
            start = end.replace(month=end.month - 2, day=1, hour=0, minute=0, second=0)
    if end and end <= start:
        raise ValueError("有效期必须晚于生效时间")
    return start, end, defaulted


def topic_words(text):
    # 中文按相邻词组匹配，过滤不具备主题含义的常用词。跨词面的汇报顺序可落在同一偏好槽。
    terms = set(re.findall(r"[a-z0-9_]{2,}|[\u3400-\u9fff]{2}", text.lower()))
    return terms - {
        "以后",
        "记住",
        "我的",
        "偏好",
        "样本",
        "默认",
        "请先",
        "希望",
        "需要",
        "每次",
        "只有",
    }


def report_order(text):
    return bool(re.search(r"先看|先给|先说|先列|优先看|先展示|先汇报|看全国大盘|动作清单", text))


def overlap(body: Write, row: dict) -> int:
    if body.memory_type == "decision_trace":
        return 0
    old = row["content"]
    shared = {v.casefold() for v in normalize_tags(body.entity_tags)} & {
        v.casefold() for v in row["entity_tags"]
    }
    if shared:
        return 100 + len(shared)
    if body.memory_type == "user_preference" and report_order(body.content) and report_order(old):
        return 50
    count = len(topic_words(body.content) & topic_words(old))
    return count if count >= 2 else 0


def conflict_candidates(body: Write, rows, digest: str):
    # 不要先截取最近三条再找相似项，否则旧的显式偏好会被无关记录挤掉。
    # 按正文、权威保护、主题相关性取前三，数据库游标逐批供数。
    def priority(row):
        if row["content_hash"] == digest:
            return (3, 0)
        score = overlap(body, row)
        if (
            score
            and body.source_type.startswith("implicit")
            and row["source_type"] in {"explicit", "manual_ui"}
        ):
            return (2, score)
        return (int(bool(score)), score)

    return nlargest(3, rows, key=priority)


def decide_conflict(body: Write, rows: list[dict], digest: str):
    implicit = body.source_type.startswith("implicit")
    for row in rows:
        if row["content_hash"] == digest:
            if implicit and row["source_type"] in {"manual_ui", "explicit"}:
                return "NOOP", row, "authority_protected"
            # 主动接管自动记忆或补充字段时生成一版，重复同一正文不产生新条目。
            if not implicit and (
                row["source_type"].startswith("implicit")
                or (body.entity_tags and normalize_tags(body.entity_tags) != row["entity_tags"])
                or (body.valid_to and body.valid_to != row["valid_to"])
            ):
                return "UPDATE", row, None
            return "NOOP", row, "duplicate_content"
    previous = next((row for row in rows if overlap(body, row)), None)
    if not previous:
        return "ADD", None, None
    if implicit and previous["source_type"] in {"explicit", "manual_ui"}:
        return "NOOP", previous, "authority_protected"
    return "SUPERSEDE", previous, None
