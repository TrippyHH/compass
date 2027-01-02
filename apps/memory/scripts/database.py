"""memory/main 供应、Alembic 迁移和可复现 SQL 交付入口。"""

import argparse
import hashlib
import io
import json
import os
import re
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from compass_memory.schema import OPS_READY, VECTOR_READY
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[1] / "db/main"
BASE = "0001_memory_foundation"
PREVIOUS = "0002_write_pipeline_evolution"
HYBRID = "0003_hybrid_search_indexes"
HEAD = "0004_memoryops_governance"
VERSIONS = ("0000", BASE, PREVIOUS, HYBRID, HEAD)
MIGRATOR = "compass_memory_migrator"
RUNTIME = "compass_memory_runtime"
MARK = "compass:memory/main"
FILES = {
    ("0000", HEAD): ROOT / "sql/bootstrap.sql",
    ("0000", BASE): ROOT / f"sql/upgrades/0000__{BASE}.sql",
    (BASE, PREVIOUS): ROOT / f"sql/upgrades/{BASE}__{PREVIOUS}.sql",
    (PREVIOUS, HYBRID): ROOT / f"sql/upgrades/0002__{HYBRID}.sql",
    (HYBRID, HEAD): ROOT / f"sql/upgrades/0003__{HEAD}.sql",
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


def delivery(start, end, write=False) -> str:
    cfg = config()
    command.upgrade(cfg, end if start == "0000" else f"{start}:{end}", sql=True)
    assert isinstance(cfg.output_buffer, io.StringIO)
    script = (
        "\n".join(line.rstrip() for line in cfg.output_buffer.getvalue().strip().splitlines())
        + "\n"
    )
    file = FILES[start, end]
    # 历史增量一经交付即冻结，重新生成时也只比较。
    if write and end == HEAD:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(script, encoding="utf8", newline="\n")
    elif not file.exists() or file.read_text(encoding="utf8") != script:
        raise ValueError("Memory SQL 交付漂移，请运行 db:sql")
    return script


def verify_delivery(write=False):
    hashes = {}
    for (start, end), file in FILES.items():
        delivery(start, end, write)
        hashes[file.relative_to(ROOT).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    for revision in VERSIONS[1:]:
        source = ROOT / f"migrations/versions/{revision}.py"
        hashes[source.relative_to(ROOT).as_posix()] = hashlib.sha256(
            source.read_text(encoding="utf8").encode()
        ).hexdigest()
    manifest = ROOT / "sql/manifest.json"
    data = json.dumps({"head": HEAD, "sha256": hashes}, indent=2) + "\n"
    if write:
        manifest.write_text(data, encoding="utf8", newline="\n")
    elif manifest.read_text(encoding="utf8") != data:
        raise ValueError("Memory 交付摘要不一致")


def check_revision(db, revision):
    if revision == "0000":
        return
    objects = ["memory_items", "ix_memory_active_scope"]
    if revision in (PREVIOUS, HYBRID, HEAD):
        objects += [
            "memory_user_settings",
            "memory_entity_tags_gin",
            "memory_superseded_by_idx",
            "memory_tenant_idempotency_uk",
            "memory_deleted_hash_idx",
        ]
    if revision == HEAD and not db.exec_driver_sql("SELECT " + OPS_READY).scalar():
        raise ValueError("MemoryOps 治理结构或授权不完整")
    if revision in (HYBRID, HEAD):
        if not db.exec_driver_sql("SELECT " + VECTOR_READY).scalar():
            raise ValueError("Memory 向量索引缺失或定义不正确")
    for name in objects:
        if not db.exec_driver_sql("SELECT to_regclass(%s)", ("public." + name,)).scalar():
            raise ValueError("Memory 缺少对象 " + name)
    dimension = db.exec_driver_sql(
        "SELECT atttypmod FROM pg_attribute WHERE attrelid='public.memory_items'::regclass "
        "AND attname='embedding'"
    ).scalar()
    if dimension != (1024 if revision in (HYBRID, HEAD) else 1536):
        raise ValueError("Memory 向量维度与版本不符")


def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["provision", "migrate", "sql", "sql:check", "apply-sql", "downgrade"]
    )
    parser.add_argument("--from", dest="start")
    parser.add_argument("--to")
    args = parser.parse_args()
    if args.action in {"sql", "sql:check"}:
        verify_delivery(args.action == "sql")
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
        verify_delivery()
        current = "0000"

        def read_version():
            rows = list(
                db.exec_driver_sql("SELECT version_num FROM public.alembic_version").scalars()
            )
            if len(rows) > 1 or (rows and rows[0] not in VERSIONS[1:]):
                raise ValueError("未知迁移版本")
            return rows[0] if rows else "0000"

        if db.exec_driver_sql("SELECT to_regclass('public.alembic_version')").scalar():
            current = read_version()
        check_revision(db, current)
        destination = args.to or HEAD
        if args.action == "migrate":
            if destination not in VERSIONS[1:] or VERSIONS.index(destination) < VERSIONS.index(
                current
            ):
                raise ValueError("无效升级目标")
            command.upgrade(cfg, destination)
        elif args.action == "downgrade":
            if args.to not in {"base", BASE, PREVIOUS, HYBRID}:
                raise ValueError("请明确指定需要回退的版本")
            command.downgrade(cfg, args.to)
            destination = "0000" if args.to == "base" else args.to
        else:
            start = {"empty": "0000", "0001": BASE, "0002": PREVIOUS, "0003": HYBRID}.get(
                args.start, args.start
            )
            if (
                start not in VERSIONS
                or args.to not in VERSIONS[1:]
                or VERSIONS.index(start) >= VERSIONS.index(destination)
            ):
                raise ValueError("无此迁移区间")
            if current == destination:
                print("already_applied")
                return
            if start != current:
                raise ValueError("起始版本不匹配")
            # 整段升级共用外层事务与迁移锁，各增量只跨一版。
            while current != destination:
                end = VERSIONS[VERSIONS.index(current) + 1]
                script = delivery(current, end)
                db.exec_driver_sql(script.strip().removeprefix("BEGIN;").removesuffix("COMMIT;"))
                current = read_version()
                if current != end:
                    raise ValueError("增量未到达预期版本")
                check_revision(db, current)
        if read_version() != destination:
            raise ValueError("迁移终点不匹配")
        check_revision(db, destination)
    engine.dispose()


if __name__ == "__main__":
    run()
