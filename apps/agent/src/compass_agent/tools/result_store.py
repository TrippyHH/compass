"""工具原件的存取与有界展示。这里只接收已由运行时核准的目录和清单。"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, BinaryIO

from compass_agent.execution_context import current_execution
from compass_agent.tools.contracts import ToolRejected, json_bytes

# 与 Context Runtime 一样，以序列化后 UTF-8 字节数保守估算 token 上界。
INLINE = 2048
RECEIPT = 512
PAGE = 2048
MAX_BYTES = 32 * 1024 * 1024
REF = re.compile(r"results/r_([a-f0-9]{32})_([a-f0-9]{32})\.jsonl")


class Spool:
    """先缓存短结果，跨过阈值时连同已读前缀切换到私有临时文件。"""

    def __init__(self, directory: Path):
        self.directory = directory
        self.buffer = bytearray()
        self.size = 0
        self.hasher = hashlib.sha256()
        self.tmp = None
        self.failed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.tmp is not None:
            # 写盘失败时 close 也可能再次报错，保留工具本身已成功的状态。
            with suppress(OSError):
                self.tmp.close()
            with suppress(OSError):
                Path(self.tmp.name).unlink(missing_ok=True)

    def _start(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.tmp = NamedTemporaryFile(
            mode="w+b", dir=self.directory, prefix=".result-", suffix=".tmp", delete=False
        )
        self.tmp.write(self.buffer)
        self.buffer.clear()

    def append(self, chunk: bytes):
        self.size += len(chunk)
        if self.size > MAX_BYTES:
            self.failed = True
        if self.failed:
            return
        self.hasher.update(chunk)
        try:
            if self.size > INLINE and self.tmp is None:
                self._start()
            if self.tmp is None:
                self.buffer.extend(chunk)
            else:
                self.tmp.write(chunk)
        except OSError:
            # 工具执行已成功。即使磁盘不可用也不能改写其状态或重试外部动作。
            self.failed = True

    def publish(self, name: str):
        if self.failed:
            raise OSError("result_unavailable")
        if self.tmp is None:
            self._start()
        file = self.tmp
        assert file is not None
        file.flush()
        os.fsync(file.fileno())
        file.close()
        with open(file.name, "rb") as saved:
            if hashlib.file_digest(saved, "sha256").digest() != self.hasher.digest():
                raise OSError("result_digest_mismatch")
        # 临时文件与目标同卷，其他 Worker 不可能读到半截原件。
        os.replace(file.name, self.directory / name)


def preview(status, kind, count, complete, sample, columns, ref):
    """先为状态、数量、完整性、定位符留空间，再试放字段和前五条样本。"""
    unit = {"table": "returnedRows", "list": "returnedItems"}.get(kind, "returnedChars")
    out = {"status": status, "format": kind, unit: count, "complete": complete}
    if ref:
        out["ref"] = ref
    else:
        out["reason"] = "result_unavailable"
    if kind == "table":
        out["truncated"] = not complete
        if len(json_bytes({**out, "columns": columns})) <= RECEIPT - 96:
            out["columns"] = columns
        else:
            out["columnsOmitted"] = True
    if kind in {"list", "table"}:
        rows: list[Any] = []
        for item in sample[:5]:
            if len(json_bytes({**out, "preview": [*rows, item]})) <= RECEIPT:
                rows.append(item)
                continue
            if not rows:
                # 第一行可能就是超长字段。回执明确标注节选，完整 JSON 仍按原顺序回读。
                out["excerpted"] = True
                excerpt = json_bytes(item).decode()[:128]
                while len(json_bytes({**out, "preview": [excerpt]})) > RECEIPT and excerpt:
                    excerpt = excerpt[:-1]
                rows.append(excerpt)
            break
        out["preview"] = rows
    else:
        excerpt = sample[:128]
        while excerpt and len(json_bytes({**out, "excerpt": excerpt})) > RECEIPT:
            excerpt = excerpt[:-1]
        out["excerpt"] = excerpt
    return out


def index_for(context):
    journal = current_execution.get()
    if "read_tool_result" in context.visible_names and getattr(journal, "context_binding", None):
        return getattr(journal, "results", None)
    return None


def _externalize(index, context, receipt, raw):
    payload = receipt.payload
    complete = not (
        isinstance(payload, dict)
        and (
            payload.get("truncated")
            or payload.get("complete") is False
            or payload.get("nextOffset") is not None
        )
    )
    with Spool(index.directory) as spool:
        if isinstance(payload, list):
            kind, count, sample = "list", len(payload), payload[:5]
            for item in payload:
                spool.append(json_bytes(item) + b"\n")
        else:
            kind = "text" if isinstance(payload, str) else "json"
            sample = payload if isinstance(payload, str) else raw.decode()
            count = len(sample)
            spool.append(sample.encode())
        ref = index.publish(context, spool, kind, count, complete, receipt.source_deps)
    return replace(receipt, payload=preview(receipt.status, kind, count, complete, sample, [], ref))


async def govern(receipt, context, name):
    # 数据库已经在游标层处理，读页自身也有预算，避免反复生成“引用的引用”。
    # 技能规程已经由发布门禁限制长度。截成原件摘要会丢失正文、分支与恢复标识。
    if receipt.status not in {"ok", "empty"} or name in {"read_tool_result", "load_skill"}:
        return receipt
    # v2 记忆只含限长的白名单 XML。通用摘要会截断标签，也会把已删除的正文留在原件库。
    # 旧版 items 回执沿用原策略，所有回执仍须通过 64 KiB 的统一校验。
    if (
        name in {"memory_search", "memory_get"}
        and isinstance(receipt.payload, dict)
        and set(receipt.payload) == {"xml"}
    ):
        return receipt
    # 检索协议的资料与指标先经过各自的证据核验，禁止在验签前丢掉字段。
    if context.search_dispatch and name != "database_query":
        return receipt
    index = index_for(context)
    if index is None:
        return receipt
    try:
        raw = json_bytes(receipt.payload)
    except (ValueError, TypeError, RecursionError):
        # 非法结果仍由统一校验器拒绝，不把序列化失败误报为外部工具执行状态未知。
        return receipt
    if len(raw) <= INLINE:
        return receipt
    return await asyncio.to_thread(_externalize, index, context, receipt, raw)


def _cursor(key: bytes, ref: str, offset: int, part: int) -> str:
    # 签名把页内进度绑定在原件上。客户端无法自行指定任意文件或片段起点。
    position = f"{offset:x}.{part:x}"
    mac = hmac.new(key, f"{ref}/{position}".encode(), "sha256").hexdigest()[:32]
    return f"{position}.{mac}"


def page(file: BinaryIO, manifest, args, key: bytes):
    ref = manifest["ref"]
    count = manifest["returnedCount"]
    offset, part = args.get("offset", 0), 0
    if cursor := args.get("cursor"):
        if not re.fullmatch(r"[0-9a-f]{1,12}\.[0-9a-f]{1,12}\.[0-9a-f]{32}", cursor):
            raise ToolRejected("invalid_cursor")
        start, fragment, _ = cursor.split(".")
        offset, part = int(start, 16), int(fragment, 16)
        if not hmac.compare_digest(cursor, _cursor(key, ref, offset, part)):
            raise ToolRejected("invalid_cursor")
    limit = min(args.get("limit", PAGE), PAGE)
    if offset > count:
        raise ToolRejected("invalid_parameters")
    kind = manifest["format"]

    def packet(data, end, fragment=0):
        more = end < count
        value = {
            "ref": ref,
            "range": {"start": offset, "end": end},
            "data": data,
            "nextCursor": _cursor(key, ref, end, fragment) if more else None,
            "complete": not more,
            "sourceComplete": manifest["complete"],
            "format": kind,
        }
        if fragment or part:
            value["fragment"] = {"start": part, "end": part + len(data)}
        if kind == "table" and len(json_bytes(manifest["columns"])) <= 512:
            value["columns"] = manifest["columns"]
        return value

    def fit_text(text, make):
        # 转义符与中文的字节成本不同，二分寻找能完整装入一页的最长字符前缀。
        low, high = 0, min(len(text), PAGE)
        while low < high:
            mid = (low + high + 1) // 2
            if len(json_bytes(make(text[:mid]))) <= PAGE:
                low = mid
            else:
                high = mid - 1
        if not low and text:
            raise ToolRejected("result_unavailable")
        return make(text[:low])

    if kind in {"json", "text"}:
        text = file.read().decode()
        return fit_text(text[offset : offset + limit], lambda s: packet(s, offset + len(s)))
    for _ in range(offset):
        file.readline()
    rows = []
    for _ in range(min(limit, count - offset)):
        line = file.readline().decode().removesuffix("\n")
        row = json.loads(line)
        if part or len(json_bytes(packet([*rows, row], offset + len(rows) + 1))) > PAGE:
            if rows:
                break

            # 单行太大时按 JSON 原文分片。读完最后一片才把行号加一。
            length = len(line)

            def fragment_page(text, length=length):
                end = part + len(text)
                value = packet(text, offset + 1) if end == length else packet(text, offset, end)
                value["fragment"] = {"start": part, "end": end}
                return value

            return fit_text(line[part:], fragment_page)
        rows.append(row)
    return packet(rows, offset + len(rows))
