"""第 28 课：使用独立 PostgreSQL 17 库验收插件市场迁移、授权与恢复。"""

import hashlib
import json
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import psycopg
import pytest
from compass_agent.models.errors import ModelError
from compass_agent.models.secrets import SecretStore
from compass_agent.tools.mcp.repository import McpRepository
from cryptography.fernet import Fernet
from sqlalchemy import create_engine

from .test_database_tools_integration import db, pg_tool, schema
from .test_database_tools_integration import targets as targets


@dataclass(frozen=True)
class LegacyConnection:
    owner: tuple[UUID, UUID, UUID]
    identifier: UUID
    key: str = field(repr=False)
    ciphertext: str = field(repr=False)

    @property
    def purpose(self):
        # 固定旧版凭据域，防止新代码同时改变写入和读取规则而漏掉兼容性回归。
        return "mcp:" + ":".join(map(str, (*self.owner, self.identifier)))


def insert_connection(runtime):
    owner = uuid4(), uuid4(), uuid4()
    identifier = uuid4()
    key = Fernet.generate_key().decode()
    purpose = "mcp:" + ":".join(map(str, (*owner, identifier)))
    ciphertext = SecretStore(key).seal(purpose, {"token": "synthetic-l28"})
    # 显式使用旧列写入。新 ORM 无法代表 0020/0021 时的连接，也会掩盖数据库默认值错误。
    with psycopg.connect(db.dsn(runtime)) as tx:
        tx.execute(
            """
            INSERT INTO mcp_connection (
                id, tenant_id, workspace_id, actor_user_id, revision, name, transport,
                auth_type, endpoint, token_ciphertext, enabled, required, max_inflight, tools
            ) VALUES (
                %s,%s,%s,%s,7,'零售','streamable_http','bearer','https://mcp.invalid/',%s,
                true,false,2,'{"selected_tools":["stock"],"tool_policies":[]}'
            )
            """,
            (identifier, *owner, ciphertext),
        )
    return LegacyConnection(owner, identifier, key, ciphertext)


def assert_preserved(runtime, legacy, *, upgraded):
    with psycopg.connect(db.dsn(runtime)) as tx:
        row = tx.execute(
            """SELECT tenant_id,workspace_id,actor_user_id,revision,enabled,tools,token_ciphertext
            FROM mcp_connection WHERE id=%s""",
            (legacy.identifier,),
        ).fetchone()
        assert row and row[:5] == (*legacy.owner, 7, True)
        assert row[5] == {"selected_tools": ["stock"], "tool_policies": []}
        assert row[6] == legacy.ciphertext
        store = SecretStore(legacy.key)
        assert store.open(row[6], legacy.purpose) == {"token": "synthetic-l28"}
        with pytest.raises(ModelError):
            store.open(row[6], "mcp:" + ":".join(map(str, (*legacy.owner, uuid4()))))
        if not upgraded:
            return
        assert tx.execute(
            """SELECT source,catalog_item_id,loading_mode,check_status,last_check_json
            FROM mcp_connection WHERE id=%s""",
            (legacy.identifier,),
        ).fetchone() == ("custom", None, "auto", "passed", None)
    # 补验真实运行仓储，确认升级后新查询能读取原连接且仍隔离用户。
    engine = create_engine(runtime)
    try:
        repository = McpRepository(engine, legacy.key)
        (loaded,) = repository.load(legacy.owner)
        assert loaded.id == legacy.identifier and loaded.token.get_secret_value() == "synthetic-l28"
        assert not repository.load((*legacy.owner[:2], uuid4()))
    finally:
        engine.dispose()


def test_empty_native_and_sql_match(targets):
    snapshots = []
    for mode in ("native", "sql"):
        runtime, migration = targets("empty_" + mode)
        assert db.migrate(mode=mode, start="empty") == "applied"
        with psycopg.connect(db.dsn(runtime)) as tx:
            assert tx.info.server_version // 10000 == 17
            assert tx.execute("SELECT count(*) FROM plugin_catalog_item").fetchone() == (0,)
        snapshots.append(schema(migration))
    assert snapshots[0] == snapshots[1]
    assert snapshots[0][-1] == [("0024",)]


@pytest.mark.parametrize("start", ["0020", "0021", "0022", "0023"])
def test_upgrade_preserves_mcp_credentials_and_rejects_wrong_start(targets, start):
    snapshots = []
    for mode in ("native", "sql"):
        runtime, migration = targets(f"upgrade_{start}_{mode}")
        assert db.migrate(target="0020") == "applied"
        legacy = insert_connection(runtime)
        if start in ("0021", "0022", "0023"):
            before = schema(migration)
            assert db.migrate(start="0020", target="0021") == "applied"
            # 个人基线的桥接版本只更新版本账本，业务结构和授权均须原样保留。
            assert before[:-1] == schema(migration)[:-1]
        if start >= "0022":
            assert db.migrate(start="0021", target=start) == "applied"
        with pytest.raises(db.DatabaseError, match="starting"):
            db.migrate(start="0019")
        with pytest.raises(db.DatabaseError, match="range"):
            db.migrate(target="9999")
        assert schema(migration)[-1] == [(start,)]
        assert_preserved(runtime, legacy, upgraded=start >= "0022")
        assert db.migrate(mode=mode, start=start) == "applied"
        assert db.migrate() == "already_applied"
        assert_preserved(runtime, legacy, upgraded=True)
        snapshots.append(schema(migration))
    assert snapshots[0] == snapshots[1]
    assert snapshots[0][-1] == [("0024",)]


def test_runtime_permissions_and_catalog_constraints(targets):
    runtime, _ = targets("permissions")
    assert db.migrate() == "applied"
    added = insert_connection(runtime)
    with psycopg.connect(db.dsn(runtime)) as tx:
        assert tx.execute("SELECT current_user").fetchone() == ("compass_agent_runtime",)
        assert tx.execute(
            """SELECT source,catalog_item_id,loading_mode,check_status,last_check_json
            FROM mcp_connection WHERE id=%s""",
            (added.identifier,),
        ).fetchone() == ("custom", None, "deferred", "unverified", None)
        assert tx.execute(
            """SELECT has_table_privilege('compass_agent_scheduler','plugin_catalog_item',
                'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')"""
        ).fetchone() == (False,)

        def add_item(tenant):
            identifier = uuid4()
            tx.execute(
                """
                INSERT INTO plugin_catalog_item (
                    id,slug,source,visibility,owner_tenant_id,name,summary,endpoint,auth_type,
                    status,discovered_tools_json,revision,created_by_user_id,created_at,updated_at
                ) VALUES (
                    %s,'retail','submitted',%s,%s,'零售','库存查询','https://mcp.invalid/',
                    'bearer','draft','[]',1,%s,now(),now()
                )
                """,
                (identifier, "tenant_private" if tenant else "platform_public", tenant, uuid4()),
            )
            return identifier

        # 公共目录及不同租户各自拥有 slug 空间，只有同一范围重复才冲突。
        tenant = added.owner[0]
        item = add_item(tenant)
        add_item(uuid4())
        add_item(None)
        for scope in (tenant, None):
            with pytest.raises(psycopg.errors.UniqueViolation), tx.transaction():
                add_item(scope)
        assert tx.execute(
            """UPDATE plugin_catalog_item SET revision=revision+1 WHERE id=%s
            RETURNING revision,asset_type""",
            (item,),
        ).fetchone() == (2, "mcp_remote")
        with pytest.raises(psycopg.errors.CheckViolation), tx.transaction():
            tx.execute("UPDATE plugin_catalog_item SET asset_type='skill_pack'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx.transaction():
            tx.execute("DELETE FROM plugin_catalog_item WHERE id=%s", (item,))
        with pytest.raises(psycopg.errors.ForeignKeyViolation), tx.transaction():
            tx.execute("UPDATE mcp_connection SET source='catalog',catalog_item_id=%s", (uuid4(),))
        assert (
            tx.execute(
                "UPDATE mcp_connection SET source='catalog',catalog_item_id=%s WHERE id=%s",
                (item, added.identifier),
            ).rowcount
            == 1
        )
        assert (
            tx.execute("DELETE FROM mcp_connection WHERE id=%s", (added.identifier,)).rowcount == 1
        )


def test_sql_manifest_covers_all_upgrade_paths():
    manifest = json.loads((db.SQL_ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert (manifest["owner"], manifest["databaseKey"], manifest["to"]) == ("agent", "main", "0024")
    for name in ["bootstrap.sql", *(f"upgrades/{n:04d}__0024.sql" for n in range(1, 24))]:
        assert (
            hashlib.sha256((db.SQL_ROOT / name).read_bytes()).hexdigest() == manifest["files"][name]
        )


@pytest.mark.parametrize("start", ["0021", "0022", "0023"])
def test_restore_old_backup_into_fresh_database(targets, start):
    runtime, source = targets("backup")
    assert db.migrate(target="0021") == "applied"
    legacy = insert_connection(runtime)
    if start >= "0022":
        # 复用同一条历史连接。直接在 0022 新建连接会使用延迟加载的默认策略。
        assert db.migrate(start="0021", target=start) == "applied"
    previous = schema(source, restored=True)
    backup = pg_tool("pg_dump", source)
    assert db.migrate(start=start) == "applied"

    # 旧版恢复必须能独立服务，升级后的源库不能被还原操作覆盖。
    recovered, destination = targets("restore")
    pg_tool("pg_restore", destination, backup)
    assert schema(destination, restored=True) == previous
    assert db.migrate(target=start) == "already_applied"
    assert_preserved(recovered, legacy, upgraded=start >= "0022")
    assert schema(source)[-1] == [("0024",)]
    assert_preserved(runtime, legacy, upgraded=True)
    assert db.migrate(start=start) == "applied"
    assert_preserved(recovered, legacy, upgraded=True)
