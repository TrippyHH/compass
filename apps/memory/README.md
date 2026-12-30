# Compass Memory

Memory 独立管理用户偏好、阶段性例外、行动、决策、分析经验和别名。近期问题留在 Agent 的会话消息表。Agent 使用经过身份验证的租户、工作区和用户信息，通过内部 HTTP 接口访问中长期记忆。

## 本地启动

在仓库根目录参照 [.env.example](../../.env.example) 填写 `MEMORY_PROVISION_DATABASE_URL`、`MEMORY_MIGRATION_DATABASE_URL` 和 `MEMORY_DATABASE_URL`。三条连接指向同一个支持 pgvector 的 PostgreSQL 17 实例。为 Agent 和 Memory 设置相同的随机 `MEMORY_INTERNAL_TOKEN`，并为 Agent 指定 `MEMORY_API_URL=http://127.0.0.1:8103`。不要把真实令牌或角色密码提交到仓库。

```sh
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm db:sql:check -F memory
pnpm dev -F memory
```

也可以运行 `docker compose -f deploy/compose/compose.yaml --profile memory up --build -d --wait memory`。一次性迁移容器完成后才启动服务。Compose 默认令牌和密码仅适合隔离的本机教学环境。生产环境分开注入三类凭据，服务进程只需要运行连接与内部令牌。

## 契约和验证

- `GET /healthz` 检查进程。`GET /readyz` 核对运行角色、业务表、迁移版本和向量扩展。就绪返回 `stage=foundation`，缺少依赖返回 503。
- `/internal/v1/memory` 下有 `GET /preload`、`POST /search`、`POST /items` 和 `DELETE /items/{id}`。请求必须带 `X-Compass-Internal-Token`、`X-Compass-Tenant-Id`、`X-Compass-Workspace-Id` 和 `X-Compass-User-Id`。浏览器不持有这些服务凭据。
- 默认仅本人可见。工作区级记录向同空间成员共享，仅创建者可遗忘。中期条目未指定有效天数时补 60 天。删除仅变更记忆状态，不会抹去既有会话历史。
- `pnpm test -F memory` 可离线运行。集成测试只面向本机隔离测试库，设置 `MEMORY_ACCEPTANCE=true`、`MEMORY_TEST_API_URL`、服务令牌及指向同一测试库的运行与迁移连接，再运行 `pnpm test:integration -F memory`。
- 启动 Web、Agent 和 Memory 并准备教学数据后运行 `pnpm smoke --memory`。数据库恢复与升级方法见[专库说明](db/main/README.md)。
