"""结构化资产成员定位与旧格式布局兼容映射。

本模块负责：
1. 读取随包 ``prompts/legacy_layout.json``，将逻辑路径（例如 ``shared/stages/query.md``）
   解析到当前 39 资产结构的实际 JSON 文件与成员键路径；
2. 当 Run 绑定旧格式清单或恢复旧格式快照时，兼容直接按历史路径读取原文；
3. 计算与当前策略、布局和校验契约绑定的确定性 ``policy_digest``。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Any

from compass_agent.promptops.errors import IncompleteGeneration
from compass_agent.promptops.paths import canonical_hash

# 当前 PromptOps 与 Context Runtime 策略版本号
POLICY_VERSION = "l21-v2"


@dataclass(frozen=True)
class MemberRef:
    """逻辑提示词路径对应的物理资产路径及可选 JSON 成员键路径。"""

    logical_path: str
    asset_path: str
    member_keys: tuple[str, ...] = ()


@lru_cache(maxsize=1)
def load_legacy_layout() -> dict[str, dict[str, Any]]:
    """从随包资源加载 legacy_layout.json 成员映射表。"""
    root = resources.files("compass_agent.prompts")
    layout_file = root.joinpath("legacy_layout.json")
    if not layout_file.is_file():
        return {}
    raw = json.loads(layout_file.read_text(encoding="utf-8"))
    members = raw.get("members", {})
    return members if isinstance(members, dict) else {}


def resolve_member_ref(logical_path: str) -> MemberRef:
    """将逻辑路径映射为当前布局中的实际物理资产及 JSON 键路径。"""
    entry = load_legacy_layout().get(logical_path)
    if entry is None:
        return MemberRef(logical_path=logical_path, asset_path=logical_path, member_keys=())
    asset_path = str(entry["asset"])
    keys = tuple(str(part) for part in entry.get("keys", ()))
    return MemberRef(logical_path=logical_path, asset_path=asset_path, member_keys=keys)


def extract_json_member(asset_body: str, keys: tuple[str, ...], *, generation: int = 0) -> Any:
    """从结构化 JSON 正文中按成员键路径提取目标片段。"""
    try:
        cursor: Any = json.loads(asset_body)
    except json.JSONDecodeError as exc:
        raise IncompleteGeneration(generation) from exc
    for key in keys:
        if not isinstance(cursor, dict) or key not in cursor:
            raise IncompleteGeneration(generation)
        cursor = cursor[key]
    return cursor


def set_json_member(target: dict[str, Any], keys: tuple[str, ...], value: Any) -> None:
    """按成员键路径向嵌套 JSON 字典写入历史迁移或快照恢复正文。"""
    cursor = target
    for key in keys[:-1]:
        child = cursor.get(key)
        if not isinstance(child, dict):
            child = {}
            cursor[key] = child
        cursor = child
    cursor[keys[-1]] = value


def is_legacy_manifest(manifest: dict[str, int]) -> bool:
    """判断一份代次清单是否属于拆分收敛前的旧格式布局。"""
    legacy_paths = set(load_legacy_layout())
    return any(path in legacy_paths for path in manifest)


def layout_fingerprint(extra: dict[str, Any]) -> str:
    """计算覆盖策略版本、聚合布局映射与调用方契约的部署策略摘要。"""
    return canonical_hash(
        {
            "policyVersion": POLICY_VERSION,
            "legacyLayout": load_legacy_layout(),
            **extra,
        }
    )
