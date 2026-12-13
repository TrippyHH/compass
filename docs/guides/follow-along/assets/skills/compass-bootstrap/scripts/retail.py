"""Check or load the verified Compass teaching dataset on local Compose PG17."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from base import stream_digest

DB = "compass_retail"
MARK = "compass-bootstrap:diagnostic-v3-20261019"
SHA256 = "8e346ada16611941df2bc5d6e96dd57121d1f0cf70e9df10bf21505fca6b11c9"
EXPECTED = {
    "orders": {"101": 102606, "102": 4181, "103": 4268},
    "spu": 160,
    "sku": 1280,
    "assets": 27,
    "materials": 2,
    "release": 1,
}

SERVER = f"""
SELECT json_build_object(
 'local', current_database()='compass' AND current_user='compass'
   AND current_setting('server_version_num')::int / 10000=17
   AND NOT pg_is_in_recovery(),
 'target', (SELECT CASE WHEN pg_get_userbyid(datdba)<>'compass' THEN 'foreign'
                 WHEN shobj_description(oid,'pg_database')='{MARK}' THEN 'managed'
                 ELSE 'existing' END FROM pg_database WHERE datname='{DB}'))
"""
LAYOUT = """
SELECT json_build_object(
 'target', current_database()='compass_retail' AND current_user='compass',
 'empty', NOT EXISTS (SELECT FROM pg_namespace WHERE nspname !~ '^pg_'
                         AND nspname NOT IN ('information_schema','public'))
   AND NOT EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace)
   AND NOT EXISTS (SELECT FROM pg_proc WHERE pronamespace='public'::regnamespace)
   AND NOT EXISTS (SELECT FROM pg_type WHERE typnamespace='public'::regnamespace)
   AND NOT EXISTS (SELECT FROM pg_event_trigger)
   AND NOT EXISTS (SELECT FROM pg_extension WHERE extname<>'plpgsql'),
 'tables', count(*),
 'required', count(*) FILTER (WHERE relname IN
   ('dataset_release','order_header','spu','sku','course_asset')))
FROM pg_class WHERE relnamespace=to_regnamespace('retail_course') AND relkind='r'
"""
COUNTS = """
SELECT json_build_object(
 'orders', (SELECT json_object_agg(tenant_id, n) FROM (
    SELECT tenant_id, count(*) n FROM retail_course.order_header GROUP BY tenant_id
 ) orders),
 'spu', (SELECT count(*) FROM retail_course.spu),
 'sku', (SELECT count(*) FROM retail_course.sku),
 'assets', (SELECT count(*) FROM retail_course.course_asset),
 'materials', (SELECT count(*) FROM retail_course.course_asset
    WHERE asset_path IN ('reference.sql','dictionary.md') AND content<>''),
 'release', (SELECT count(*) FROM retail_course.dataset_release
    WHERE release_id='diagnostic-v3-20261019'))
"""


class Blocked(Exception):
    def __init__(self, reason, status="protected"):
        super().__init__(reason)
        self.status = status


def command(args, step, *, stdin=None, env=None):
    """Never forward Docker output, connection strings or SQL errors to the UI."""
    proc = subprocess.run(
        args,
        env=env,
        check=False,
        stdin=stdin or subprocess.DEVNULL,
        stdout=subprocess.PIPE if stdin is None else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if proc.returncode:
        raise Blocked(step, "failed")
    return (proc.stdout or b"").decode().strip()


def local_service(project_name, port, confirmed_id):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project_name) or not 1 <= port <= 65535:
        raise Blocked("请核对选定的 Compose 项目与端口")
    host = os.environ.get("DOCKER_HOST")
    if host and os.environ.get("DOCKER_CONTEXT"):
        raise Blocked("请先消除 DOCKER_HOST 与 DOCKER_CONTEXT 的歧义")
    host = host or command(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        "无法检查 Docker 上下文",
    )
    if not re.fullmatch(r"unix:///[^\r\n]+|npipe:////\./pipe/[\w.-]+", host):
        raise Blocked("只允许本机 Docker socket 或本机命名管道")
    docker = ["docker", "--host", host]
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("DOCKER_CONTEXT", "DOCKER_HOST")
    }
    cid = command(
        [
            *docker,
            "ps",
            "-q",
            "--no-trunc",
            "--filter",
            f"label=com.docker.compose.project={project_name}",
            "--filter",
            "label=com.docker.compose.service=postgres",
        ],
        "无法检查 Compose 服务",
        env=env,
    )
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise Blocked("需要选定项目中唯一且运行中的 postgres 容器")
    if confirmed_id is not None and cid != confirmed_id:
        raise Blocked("容器与确认目标不同，请重新探测并确认")
    fmt = (
        '[{{json (index .Config.Labels "com.docker.compose.project")}},'
        '{{json (index .Config.Labels "com.docker.compose.service")}},'
        "{{json .Config.Image}},{{json .State.Health.Status}},"
        '{{json (index .NetworkSettings.Ports "5432/tcp")}}]'
    )
    meta = command(
        [*docker, "inspect", "--type", "container", "--format", fmt, cid],
        "无法核对容器身份和端口",
        env=env,
    )
    project, service, image, health, ports = json.loads(meta)
    if (
        (project, service, health) != (project_name, "postgres", "healthy")
        or not re.fullmatch(r"pgvector/pgvector:pg17(?:@sha256:[a-f0-9]{64})?", image)
        or ports != [{"HostIp": "127.0.0.1", "HostPort": str(port)}]
    ):
        raise Blocked("请核对 Compass 容器、PG17 镜像、健康状态和选定的本机端口")

    def psql(db, sql=None, *, source=None, write=False):
        opts = ["-i"] if source else []
        if not write:
            opts.extend(["-e", "PGOPTIONS=-c default_transaction_read_only=on"])
        args = [
            *docker,
            "exec",
            *opts,
            cid,
            "psql",
            "-X",
            "-w",
            "-qAt",
            "-h",
            "/var/run/postgresql",
            "-p",
            "5432",
            "-U",
            "compass",
            "-d",
            db,
            "-v",
            "ON_ERROR_STOP=1",
        ]
        if sql:
            args.extend(["-c", sql])
        message = (
            "导入中断，先重新 check 核实事务是否已提交"
            if source
            else "建库或标记失败，请先检查已有库"
            if write
            else "数据库只读查询失败"
        )
        result = command(args, message, stdin=source, env=env)
        return None if write else json.loads(result)

    return psql


def inspect_db(psql):
    info = psql("compass", SERVER)
    if not info["local"]:
        raise Blocked("课程管理库、账号或 PG17 版本不符")
    if info["target"] is None:
        return "missing", None
    if info["target"] == "foreign":
        raise Blocked("已有零售库归属不明，已保留")
    state = psql(DB, LAYOUT)
    if not state["target"]:
        raise Blocked("零售库连接与目标不符")
    if state["empty"]:
        if info["target"] == "managed":
            return "empty", None
        raise Blocked("已有空库未经本工具标记，保留原状")
    if state["tables"] != 72 or state["required"] != 5:
        raise Blocked("已有库缺少课程要求的表，已保留原状", "incomplete")
    counts = psql(DB, COUNTS)
    if counts != EXPECTED:
        raise Blocked("已有库的表、数据或版本不符，已保留原状", "incomplete")
    return "ready", {
        "tables": state["tables"],
        "orders_total": sum(counts["orders"].values()),
        **counts,
    }


def run(base, action, project, port, confirmed_id):
    if (
        not base.is_absolute()
        or base.name != ".compass-base"
        or base.is_symlink()
        or (action == "import" and not base.is_dir())
    ):
        raise Blocked("请提供独立 .compass-base 目录的绝对路径")
    if action == "import" and not confirmed_id:
        raise Blocked("导入前须选定实例并传入 --confirm-container 完整容器 ID")
    psql = local_service(project, port, confirmed_id)
    status, counts = inspect_db(psql)
    if status != "ready":
        if action != "import":
            raise Blocked("缺少零售库或已标记的空库待导入", status)
        path = base / "data/retail/compass-retail.sql"
        if (
            path.resolve() != base.resolve() / "data/retail/compass-retail.sql"
            or not path.is_file()
        ):
            raise Blocked("需要基础目录内已解压的普通 SQL 文件")
        with path.open("rb") as source:
            if stream_digest(source) != SHA256:
                raise Blocked("零售 SQL 摘要与课程版本不符，原文件已保留")
            source.seek(0)
            if status == "missing":
                psql(
                    "compass",
                    f"CREATE DATABASE {DB} TEMPLATE template0 ENCODING 'UTF8'",
                    write=True,
                )
                psql("compass", f"COMMENT ON DATABASE {DB} IS '{MARK}'", write=True)
            if inspect_db(psql)[0] != "empty":
                raise Blocked("目标库状态发生变化，先重新 check")
            psql(DB, source=source, write=True)
        status, counts = inspect_db(psql)
        if status != "ready":
            raise Blocked("导入后未通过校验", "incomplete")
        status = "imported"
    return {"ok": True, "status": status, "database": DB, "counts": counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "import"))
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--confirm-container")
    args = parser.parse_args()
    try:
        report = run(args.base, args.action, args.project, args.port, args.confirm_container)
    except Blocked as exc:
        report = {"ok": False, "database": DB, "status": exc.status, "reason": str(exc)}
    except (ValueError, OSError, KeyError, TypeError):
        report = {
            "ok": False,
            "database": DB,
            "status": "failed",
            "reason": "检查本机 Docker、文件权限与查询结果",
        }
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
