"""PromptOps 真实 PostgreSQL 17 集成测试（空库引导、0015->0016 升级、最小权限与并发 CAS）。

仅当显式设置 ``COMPASS_PROMPTOPS_POSTGRES_TEST=true`` 且提供 ``AGENT_TEST_ADMIN_URL`` 时执行；
每次测试创建独立临时库 ``compass_agent_test_promptops_*`` 并在 finally 阶段彻底清理，
绝不改动开发库或教学演示库。
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from compass_agent.promptops.errors import PromptOpsError
from compass_agent.promptops.service import PromptOpsService, ReleaseTarget
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

# 引入受管数据库脚本以直接验证 bootstrap.sql、升级 SQL 与最小权限角色
AGENT_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(AGENT_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_SCRIPTS_DIR))

import database as agent_db  # type: ignore[import-not-found]  # noqa: E402

ACTOR_ADMIN = UUID("11111111-1111-4111-8111-111111111111")

pytestmark = pytest.mark.skipif(
    os.environ.get("COMPASS_PROMPTOPS_POSTGRES_TEST", "").lower() != "true"
    or not os.environ.get("AGENT_TEST_ADMIN_URL"),
    reason="需要显式设置 COMPASS_PROMPTOPS_POSTGRES_TEST=true 与 AGENT_TEST_ADMIN_URL",
)


def _replace_db(
    url: str,
    db_name: str,
    *,
    user: str | None = None,
    password: str | None = None,
) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or "127.0.0.1"
    port = f":{parsed.port}" if parsed.port else ""
    auth_user = user if user is not None else (parsed.username or "postgres")
    auth_pwd = password if password is not None else (parsed.password or "")
    netloc = f"{auth_user}:{auth_pwd}@{host}{port}" if auth_pwd else f"{auth_user}@{host}{port}"
    return urlunsplit((parsed.scheme, netloc, f"/{db_name}", parsed.query, parsed.fragment))


def _drop_temp_db(admin_dsn: str, db_name: str, roles: tuple[str, ...] = ()) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
            (db_name,),
        )
        conn.execute(cast(Any, f'DROP DATABASE IF EXISTS "{db_name}"'))
        for role in roles:
            conn.execute(cast(Any, f'DROP ROLE IF EXISTS "{role}"'))


def test_postgres_bootstrap_least_privilege_and_promptops_workflow():
    admin_url = os.environ["AGENT_TEST_ADMIN_URL"]
    admin_dsn = agent_db.dsn(admin_url)
    suffix = secrets.token_hex(4)
    db_name = f"compass_agent_test_promptops_{suffix}"
    runtime_role = f"promptops_rt_{suffix}"
    scheduler_role = f"promptops_sch_{suffix}"
    role_pwd = f"pwd_{suffix}_Aa1"

    try:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(cast(Any, f'CREATE DATABASE "{db_name}"'))
            conn.execute(cast(Any, f"CREATE ROLE \"{runtime_role}\" LOGIN PASSWORD '{role_pwd}'"))
            conn.execute(cast(Any, f"CREATE ROLE \"{scheduler_role}\" LOGIN PASSWORD '{role_pwd}'"))

        # 1. 使用派生 bootstrap.sql 初始化空库
        bootstrap_sql = (
            Path(__file__).resolve().parents[1] / "db" / "main" / "sql" / "bootstrap.sql"
        ).read_text(encoding="utf-8")
        db_url = _replace_db(admin_url, db_name)
        db_dsn = agent_db.dsn(db_url)
        with psycopg.connect(db_dsn, autocommit=True) as conn:
            conn.execute(cast(Any, bootstrap_sql))
            # 授予受管最小权限（验证不可变表禁止 UPDATE/DELETE、Scheduler 禁止写 prompt_*）
            conn.execute(
                cast(Any, f'GRANT USAGE ON SCHEMA public TO "{runtime_role}", "{scheduler_role}"')
            )
            grants_sql = (
                agent_db.role_grants("0016")
                .replace(agent_db.RUNTIME, f'"{runtime_role}"')
                .replace(agent_db.SCHEDULER, f'"{scheduler_role}"')
            )
            conn.execute(cast(Any, grants_sql))

        # 2. 用最小权限运行账号执行完整导入、首发 S001 与单文件发布
        rt_url = _replace_db(admin_url, db_name, user=runtime_role, password=role_pwd)
        rt_engine = create_engine(rt_url)
        try:
            svc = PromptOpsService(rt_engine)
            imp = svc.import_preview()
            svc.commit_import(
                package_digest=imp["packageDigest"],
                choices=[],
                request_id=uuid4(),
                actor_id=ACTOR_ADMIN,
            )
            rel_preview = svc.release_preview(ReleaseTarget(kind="all"))
            assert rel_preview["canCommit"] is True, rel_preview["issues"]
            s1 = svc.commit_release(
                target=ReleaseTarget(kind="all"),
                confirmation_hash=rel_preview["confirmationHash"],
                note="PG17 S001",
                request_id=uuid4(),
                actor_id=ACTOR_ADMIN,
            )
            assert s1["snapshotNo"] == 1

            # 验证运行账号不得修改或删除不可变历史表
            with rt_engine.connect() as conn:
                for sql in (
                    "UPDATE prompt_version SET body = 'hacked' WHERE version = 1",
                    "DELETE FROM prompt_version",
                    "UPDATE prompt_generation SET note = 'hacked'",
                    "DELETE FROM prompt_command",
                ):
                    with pytest.raises(SQLAlchemyError):
                        conn.execute(text(sql))
                    conn.rollback()

            # 验证双重 CAS 并发冲突
            fin = "tasks/business_report/scenes/weekly/finance.md"
            detail = svc.file_detail(fin)
            svc.save_draft(
                path=fin,
                body=detail["body"] + "\nPG 测试修改 {{period}} {{unit}}\n",
                expected_edit_rev=detail["editRev"],
                base_epoch=detail["activeEpoch"],
                request_id=uuid4(),
                actor_id=ACTOR_ADMIN,
            )
            with pytest.raises(PromptOpsError) as exc_info:
                svc.save_draft(
                    path=fin,
                    body=detail["body"] + "\n过期冲突修改\n",
                    expected_edit_rev=detail["editRev"],
                    base_epoch=detail["activeEpoch"],
                    request_id=uuid4(),
                    actor_id=ACTOR_ADMIN,
                )
            assert exc_info.value.status == 409
        finally:
            rt_engine.dispose()

        # 3. 验证 Scheduler 专用账号无 prompt_* 写入权限
        sch_url = _replace_db(admin_url, db_name, user=scheduler_role, password=role_pwd)
        sch_engine = create_engine(sch_url)
        try:
            with sch_engine.connect() as conn:
                with pytest.raises(SQLAlchemyError):
                    conn.execute(text("UPDATE prompt_head SET last_snapshot_no = 99 WHERE id = 1"))
                conn.rollback()
                with pytest.raises(SQLAlchemyError):
                    conn.execute(
                        text(
                            "INSERT INTO prompt_file (path, portable_key, origin, edit_rev, "
                            "max_version, active_epoch, updated_by, updated_at) "
                            "VALUES ('a.md', 'a.md', 'online', 1, 0, 0, "
                            "'11111111-1111-4111-8111-111111111111', now())"
                        )
                    )
                conn.rollback()
        finally:
            sch_engine.dispose()
    finally:
        _drop_temp_db(admin_dsn, db_name, (runtime_role, scheduler_role))


def test_postgres_0015_to_0016_upgrade_preserves_existing_schema_and_seeds_head():
    admin_url = os.environ["AGENT_TEST_ADMIN_URL"]
    admin_dsn = agent_db.dsn(admin_url)
    suffix = secrets.token_hex(4)
    db_name = f"compass_agent_test_promptops_upg_{suffix}"

    try:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(cast(Any, f'CREATE DATABASE "{db_name}"'))

        db_url = _replace_db(admin_url, db_name)
        db_dsn = agent_db.dsn(db_url)
        sql_dir = Path(__file__).resolve().parents[1] / "db" / "main" / "sql" / "upgrades"

        # 从空库经 Alembic 升至 0015，再执行派生 0015__0016.sql 验证完整升级链路
        upg_engine = create_engine(db_url)
        try:
            with upg_engine.begin() as conn:
                command.upgrade(agent_db.config(conn), "0015")
        finally:
            upg_engine.dispose()

        upgrade_sql = (sql_dir / "0015__0016.sql").read_text(encoding="utf-8")
        with psycopg.connect(db_dsn, autocommit=True) as conn:
            conn.execute(cast(Any, upgrade_sql))
            ver = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            assert ver == ("0016",)
            head = conn.execute(
                "SELECT id, generation, last_snapshot_no FROM prompt_head"
            ).fetchone()
            assert head == (1, None, 0)
            cols = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'agent_step' AND column_name = 'prepared_context' "
                    "UNION ALL "
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'agent_message' AND column_name = 'source_refs'"
                ).fetchall()
            }
            assert cols == {"prepared_context", "source_refs"}
    finally:
        _drop_temp_db(admin_dsn, db_name)
