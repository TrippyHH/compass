# Worker

独立 Python 后台进程脚手架，分发包 `compass-worker`、导入包 `compass_worker`。从 Compass 根目录执行：

```bash
pnpm dev -F worker
pnpm lint -F worker
pnpm typecheck -F worker
pnpm test -F worker
pnpm build -F worker
```

在 Agent 与 Worker 设置 `COMPASS_WORKER_API_ENABLED=true`，并配置相同的 `COMPASS_WORKER_SERVICE_TOKEN`。Worker 还需配置 `AGENT_API_URL`。内置驱动轮询领取和续租，通过内部接口在 Agent 执行模型和工具。Agent 提交已完成轮次的 Checkpoint 及对应事件，并在 Lease 仍有效时提交终态。Worker 可通过 `COMPASS_WORKER_HANDLER=module:callable` 注入驱动。

`pnpm dev -F worker -- --version` 可查看版本；开发时修改源码后重新启动。执行器必须从受信任 grant 恢复 checkpoint，使用客户端 `advance` 原子提交事件和状态，并返回 Agent 接受的 Run 终态 DTO。执行失败时 Consumer 不伪造终态，停止续租后由 Agent 按 Lease 过期接管。按 [Feature 984 技术设计](../../mai-specs/984-lesson-20-fault-recovery/design/TECH_DESIGN.md) 接入，不跨 app 导入 agent / memory 源码。

业务数据所有权不随执行位置改变。Worker 默认通过 Web / Agent / Memory 的 owner API 提交状态，禁止直连其他 app 的业务表；出现独立持久化需求时按 [全项目数据库规范](../../docs/database-migrations.md)登记自有逻辑库、迁移和 SQL 交付。

运行容器：`docker compose -f deploy/compose/compose.yaml --profile worker up --build -d worker`。容器使用 init 转发信号、非 root 用户运行；`logs worker` 可查看生命周期，`stop worker` 验证正常停止。进程存活只证明消费者进程运行；需确认 handler 已加载、Worker API 已启用并成功领取任务，才能作为消费就绪证据。

运行环境为 macOS / Linux；Windows 使用 WSL2。根 `.env` 由统一任务入口加载；内部 API 使用 `AGENT_API_URL` 与独立的 `COMPASS_WORKER_SERVICE_TOKEN`。
