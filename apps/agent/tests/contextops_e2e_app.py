"""供浏览器验收单独启动的回环服务。退出 pytest 时由 targets 回收一次性库。"""

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
import uvicorn
from compass_agent.api.contextops import router
from compass_agent.main import app
from compass_agent.models.errors import ModelError
from compass_agent.observability.observer import Observer
from compass_agent.runtime.durable_service import CurrentAccess
from compass_agent.runtime.store import RuntimeStore
from compass_agent.settings import Settings
from cryptography.fernet import Fernet
from fastapi import FastAPI
from sqlalchemy import create_engine

from .contextops_fixture import seed, viewer
from .test_contextops_integration import logical
from .test_database_tools_integration import db
from .test_database_tools_integration import targets as targets


@pytest.mark.skipif(os.getenv("COMPASS_CONTEXTOPS_E2E") != "1", reason="仅在隔离教学环境运行")
def test_serve_contextops(targets):
    # 使用真实 Web 复权，保留生产路由及错误映射。测试数据与密钥不进入开发库。
    url, _ = targets("contextops_ui")
    db.migrate()
    cfg = Settings(
        compass_model_encryption_key=Fernet.generate_key().decode(),
        compass_observability_capture_content=False,
    )
    engine = create_engine(url)
    try:
        store = RuntimeStore(engine, Fernet.generate_key().decode(), settings=cfg)
        seed(store, viewer(3), failed=True)
        ctx = viewer(2)
        owner = Observer(cfg)
        try:
            with owner.root(uuid4(), ctx, capture_content=False) as root:
                _, _, projection = seed(store, ctx, root=root)
                asyncio.run(logical(root, projection, ctx))
        finally:
            owner.shutdown()
        service = FastAPI()
        service.state.durable_runtime = SimpleNamespace(store=store, access=CurrentAccess(cfg))
        service.include_router(router)
        service.add_exception_handler(ModelError, app.exception_handlers[ModelError])
        uvicorn.run(service, host="127.0.0.1", port=8297, access_log=False)
    finally:
        engine.dispose()
