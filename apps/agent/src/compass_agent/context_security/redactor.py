"""在线保留业务键，持久化时额外处理个人信息和嵌套 JSON。"""

import json
import re
from datetime import datetime
from typing import Any

CREDENTIAL = re.compile(
    r"(?i)(?:api[_ -]?key|secret|password|passwd|authorization"
    r"|(?:access[_-]?|refresh[_-]?)?token|密钥|密码)"
)
BUSINESS = re.compile(
    r"(?i)(?:order[_ -]?(?:id|no)|sku[_ -]?id|product[_ -]?id"
    r"|tracking[_ -]?no|订单号|商品编号|运单号)[\s:：=\"']*$"
)
SECRET = re.compile(
    rf"(?i)(?P<label>(?:{CREDENTIAL.pattern[4:]})[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?+|\bbearer\s+|(?:postgres(?:ql)?|mysql|redis)://[^@\s:]+:)(?!\[REDACTED:|bearer\s)[^\s\"',;}}\]@，。]+"
    r"|\b(?:sk-|ghp_|github_pat_)[a-z0-9_\-]{6,}"
)
PII = re.compile(
    r"(?P<email>[\w.+%-]{1,64}@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})"
    r"|(?<![a-zA-Z0-9])(?:(?P<identity_number>\d{17}[0-9Xx])|(?P<phone>1[3-9]\d{9}))(?![a-zA-Z0-9])"
)
MASK = "[REDACTED:SECRET]"


def identity(text):
    try:
        datetime.strptime(text[6:14], "%Y%m%d")
    except ValueError:
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    return (
        "10X98765432"[sum(int(n) * w for n, w in zip(text[:17], weights, strict=True)) % 11]
        == text[-1].upper()
    )


def clean(text, hits, *, pii=True, key=""):
    if CREDENTIAL.fullmatch(key) and text and text != MASK:
        hits.append("secret")
        return MASK

    def hide(m):
        hits.append("secret")
        return (m["label"] or "") + MASK

    def mask(m):
        rule = m.lastgroup
        if rule != "email" and (
            BUSINESS.fullmatch(key) or BUSINESS.search(text[max(0, m.start() - 60) : m.start()])
        ):
            return m[0]
        if rule == "identity_number" and not identity(m[0]):
            return m[0]
        hits.append(rule)
        return f"[REDACTED:{rule.upper()}]"

    text = SECRET.sub(hide, text)
    return PII.sub(mask, text) if pii else text


def sanitize(value, hits, *, pii=True, key="", depth=0) -> Any:
    # 数据库工具可能返回整数手机号，必须识别对应的列，不能在 JSON 字节上直接替换。
    if depth > 48:
        return "[REDACTED:DEPTH]"

    def visit(item, label=""):
        return sanitize(item, hits, pii=pii, key=label, depth=depth + 1)

    if isinstance(value, dict):
        columns = value.get("columns")
        result = {}
        for k, v in value.items():
            label = clean(k, hits, pii=pii)
            if k == "rows" and isinstance(columns, list) and isinstance(v, list):
                result[label] = [
                    [
                        visit(cell, str(columns[i]) if i < len(columns) else "")
                        for i, cell in enumerate(row)
                    ]
                    if isinstance(row, list)
                    else visit(row)
                    for row in v
                ]
            else:
                result[label] = visit(v, k)
        return result
    if isinstance(value, list):
        return [visit(v, key) for v in value]
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                data = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                new = visit(data, key)
                if new != data:
                    return json.dumps(new, ensure_ascii=False, separators=(",", ":"))
                return value
        return clean(value, hits, pii=pii, key=key)
    if type(value) is int:
        new = clean(str(value), hits, pii=pii, key=key)
        return value if new == str(value) else new
    return value


def storage_value(value):
    return sanitize(value, [])
