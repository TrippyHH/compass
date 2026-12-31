"""memory/main 供应、Alembic 迁移和可复现 SQL 交付入口。"""

import argparse
import io
import os
import re
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[1] / "db/main"
BASE = "0001_memory_foundation"
HEAD = "0002_write_pipeline_evolution"
MIGRATOR = "compass_memory_migrator"
RUNTIME = "compass_memory_runtime"
MARK = "compass:memory/main"
FILES = {
    "0000": ROOT / "sql/bootstrap.sql",
    BASE: ROOT / f"sql/upgrades/{BASE}__{HEAD}.sql",
}


def connection(name: str) -> URL:
    url = make_url(os.environ[name])
    if url.drivername not in ("postgresql", "postgresql+psycopg") or not url.host:
        raise ValueError("Memory 只接受显式 PostgreSQL 地址")
    return url.set(drivername="postgresql")


def target() -> URL:
    url = connection("MEMORY_MIGRATION_DATABASE_URL")
    if url.username != MIGRATOR or not re.fullmatch(
        r"compass_memory(?:_[a-z0-9_]+)?", url.database or ""
    ):
        raise ValueError("请指定 Memory 专库与迁移角色")
    return url


def provision(url: URL) -> None:
    admin = connection("MEMORY_PROVISION_DATABASE_URL")
    runtime = connection("MEMORY_DATABASE_URL")
    if (
        runtime.username != RUNTIME
        or runtime.database != url.database
        or any((v.host, v.port or 5432) != (url.host, url.port or 5432) for v in (admin, runtime))
    ):
        raise ValueError("三类连接必须对应同一实例，运行与迁移连接须指向同库")
    name = sql.Identifier(str(url.database))
    with psycopg.connect(admin.render_as_string(hide_password=False), autocommit=True) as db:
        db.execute("SELECT pg_advisory_lock(hashtext('compass:memory:provision'))")
        existing = db.execute(
            "SELECT pg_get_userbyid(datdba),shobj_description(oid,'pg_database') "
            "FROM pg_database WHERE datname=%s",
            (url.database,),
        ).fetchone()
        if existing and existing != (MIGRATOR, MARK):
            raise ValueError("拒绝接管非 Memory 所有的现有库")
        for role in (url, runtime):
            if not role.password:
                raise ValueError("需要独立数据库密码")
            row = db.execute(
                "SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls "
                "OR NOT rolcanlogin OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=r.oid) "
                "FROM pg_roles r WHERE rolname=%s",
                (role.username,),
            ).fetchone()
            if row and row[0]:
                raise ValueError("已有角色权限超出 Memory 范围")
            if not row:
                db.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(str(role.username)), sql.Literal(role.password)
                    )
                )
        if not existing:
            db.execute(sql.SQL("CREATE DATABASE {} OWNER compass_memory_migrator").format(name))
            db.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(MARK)))
        db.execute(
            sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC, compass_memory_runtime").format(name)
        )
        db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO compass_memory_runtime").format(name))
    # 扩展需要管理员权限，应用与日常迁移都不持有管理员密码。
    with psycopg.connect(
        admin.set(database=url.database).render_as_string(hide_password=False)
    ) as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC, compass_memory_runtime")
        db.execute("GRANT USAGE ON SCHEMA public TO compass_memory_runtime")


def config() -> Config:
    cfg = Config(output_buffer=io.StringIO())
    cfg.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    return cfg


def delivery(start="0000", write=False) -> str:
    cfg = config()
    command.upgrade(cfg, HEAD if start == "0000" else f"{start}:{HEAD}", sql=True)
    assert isinstance(cfg.output_buffer, io.StringIO)
    script = (
        "\n".join(line.rstrip() for line in cfg.output_buffer.getvalue().strip().splitlines())
        + "\n"
    )
    file = FILES[start]
    if write:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(script, encoding="utf8", newline="\n")
    elif not file.exists() or file.read_text(encoding="utf8") != script:
        raise ValueError("Memory SQL 交付漂移，请运行 db:sql")
    return script


def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["provision", "migrate", "sql", "sql:check", "apply-sql", "downgrade"]
    )
    parser.add_argument("--from", dest="start")
    parser.add_argument("--to")
    args = parser.parse_args()
    if args.action in {"sql", "sql:check"}:
        for start in FILES:
            delivery(start, args.action == "sql")
        return
    url = target()
    if args.action == "provision":
        provision(url)
        return
    engine = create_engine(url.set(drivername="postgresql+psycopg"))
    with engine.begin() as db:
        db.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('compass:memory:migrate'))")
        if db.exec_driver_sql(
            "SELECT current_user, shobj_description(oid,'pg_database') FROM pg_database "
            "WHERE datname=current_database() AND datdba=current_user::regrole"
        ).first() != (MIGRATOR, MARK):
            raise ValueError("请先供应独立 Memory 库")
        cfg = config()
        cfg.attributes["connection"] = db
        if args.action == "migrate":
            command.upgrade(cfg, HEAD)
        elif args.action == "downgrade":
            if args.to not in {"base", BASE}:
                raise ValueError("请明确指定需要回退的版本")
            command.downgrade(cfg, args.to)
        else:
            start = {"empty": "0000", "0001": BASE}.get(args.start, args.start)
            if start not in FILES or args.to != HEAD:
                raise ValueError("无此迁移区间")
            script = delivery(start)
            current = ["0000"]
            if db.exec_driver_sql("SELECT to_regclass('public.alembic_version')").scalar():
                current = list(
                    db.exec_driver_sql("SELECT version_num FROM public.alembic_version").scalars()
                )
            if current == [HEAD]:
                print("already_applied")
                return
            if current != [start]:
                raise ValueError("起始版本不匹配")
            # 外层已在事务锁内，剥除离线脚本自己的事务边界，避免提前释放锁。
            db.exec_driver_sql(script.strip().removeprefix("BEGIN;").removesuffix("COMMIT;"))
    engine.dispose()


if __name__ == "__main__":
    run()
