"""显式向已迁移的本机 Agent 数据库写入一个公共演练预置。"""

import argparse
import os

from compass_agent.plugins.presets import sync_builtin_presets
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


def seed(engine, port=8128):
    return sync_builtin_presets(
        engine,
        [
            {
                "slug": "lesson28_calendar",
                "name": "标准日历",
                "summary": "本机演练数据，可按日期查询星期和 ISO 周次。",
                "endpoint": f"http://127.0.0.1:{port}/standard/mcp",
                "authType": "none",
            }
        ],
    )


def seed_cloud(engine):
    """只登记公开只读服务地址，个人接入时才握手。"""
    return sync_builtin_presets(
        engine,
        [
            {
                "slug": "microsoft_learn",
                "name": "Microsoft Learn",
                "summary": "检索 Microsoft 公开技术文档，调用时将查询发送到外部服务。",
                "endpoint": "https://learn.microsoft.com/api/mcp",
                "authType": "none",
            }
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8128)
    parser.add_argument("--cloud", action="store_true", help="改用 Microsoft Learn 公共文档 MCP")
    args = parser.parse_args()
    if not os.getenv("DATABASE_URL"):
        parser.error("请显式指定本机 Agent 的 DATABASE_URL")
    url = make_url(os.environ["DATABASE_URL"])
    # 只允许向本机实验环境登记本机端点，避免把回环地址发布给共享环境。
    if url.host not in {"127.0.0.1", "localhost", "::1"} or "host" in url.query:
        parser.error("演练脚本仅供本地使用")
    engine = create_engine(url)
    try:
        if args.cloud:
            seed_cloud(engine)
            print("已登记 Microsoft Learn 文档 MCP。")
        else:
            seed(engine, args.port)
            print("已同步本机演练预置「标准日历」。")
    finally:
        engine.dispose()
