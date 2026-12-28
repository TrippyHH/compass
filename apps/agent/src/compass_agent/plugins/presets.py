"""由显式种子入口调用，导入模块不写库。"""

from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent.plugins.entities import PluginCatalogItem


def sync_builtin_presets(engine, presets):
    ids = []
    with Session(engine) as tx, tx.begin():
        for spec in presets:
            identifier = uuid5(NAMESPACE_URL, "compass:mcp:" + spec["slug"])
            item = tx.scalar(
                select(PluginCatalogItem)
                .where(PluginCatalogItem.id == identifier)
                .with_for_update()
            )
            now = datetime.now(UTC)
            if not item:
                item = PluginCatalogItem(
                    id=identifier,
                    slug=spec["slug"],
                    source="builtin_preset",
                    visibility="platform_public",
                    name=spec["name"],
                    summary=spec["summary"],
                    endpoint=spec["endpoint"],
                    auth_type=spec.get("authType", "none"),
                    status="published",
                    discovered_tools_json=spec.get("discoveredTools", []),
                    revision=1,
                    created_by_user_id=UUID(int=0),
                    created_at=now,
                    updated_at=now,
                )
                tx.add(item)
                tx.flush()
            # 重复运行不能恢复已下架条目或替换已接入用户信任的地址。
            ids.append(identifier)
    return ids
