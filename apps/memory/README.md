# Compass Memory

Memory 独立管理用户偏好、阶段性例外、行动、决策、分析经验和别名。近期问题留在 Agent 的会话消息表。Agent 使用经过身份验证的租户、工作区和用户信息，通过内部 HTTP 接口访问中长期记忆。

## 本地启动

在仓库根目录参照 [.env.example](../../.env.example) 填写 `MEMORY_PROVISION_DATABASE_URL`、`MEMORY_MIGRATION_DATABASE_URL` 和 `MEMORY_DATABASE_URL`。三条连接指向同一个支持 pgvector 的 PostgreSQL 17 实例。为 Agent、Web 和 Memory 设置相同的随机 `MEMORY_INTERNAL_TOKEN`，并为 Agent 和 Web 服务端指定 `MEMORY_API_URL=http://127.0.0.1:8103`。不要把真实令牌或角色密码提交到仓库。

```sh
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm db:sql:check -F memory
pnpm dev -F memory
```

也可以运行 `docker compose -f deploy/compose/compose.yaml --profile memory up --build -d --wait memory`。一次性迁移容器完成后才启动服务。Compose 默认令牌和密码仅适合隔离的本机教学环境。生产环境分开注入三类凭据，服务进程只需要运行连接与内部令牌。

## 契约和验证

- `GET /healthz` 检查进程。`GET /readyz` 核对运行角色、业务表、迁移版本和向量扩展。就绪返回 `stage=foundation`，缺少依赖返回 503。
- `/internal/v1/memory` 下有 `GET /preload`、`POST /search`、`GET /recall/{id}`、`GET /items`、`POST /items`、`PATCH /items/{id}`、`GET /settings`、`PUT /settings` 和 `DELETE /items/{id}`。请求必须带 `X-Compass-Internal-Token`、`X-Compass-Tenant-Id`、`X-Compass-Workspace-Id` 和 `X-Compass-User-Id`。浏览器不持有这些服务凭据。
- 新写入仅本人可见，旧工作区数据保留并隔离。中期条目未指定有效天数时补 60 天。主动遗忘清零当前条目、关联版本及派生摘要，保留删除回执。原始会话按其自身权限与保留策略管理。
- `pnpm test -F memory` 可离线运行。集成测试只面向本机隔离测试库，设置 `MEMORY_ACCEPTANCE=true`、`MEMORY_TEST_API_URL`、服务令牌及指向同一测试库的运行与迁移连接，再运行 `pnpm test:integration -F memory`。
- 启动 Web、Agent 和 Memory 并准备教学数据后运行 `pnpm smoke --memory`。数据库恢复与升级方法见[专库说明](db/main/README.md)。

## 跨会话检索

Agent 在新 Run 中冻结工具协议和提示词代次。默认预加载仍只读取个人记忆，显式 `shared=true` 允许同工作区共享行。`POST /search` 选择 `mode=hybrid` 后按可见范围与时间窗执行词法、标签和向量三路检索。`GET /recall/{id}` 核验来源并返回可见的一跳版本。历史时点不能恢复已删除内容。个人管理与遗忘保持原归属边界。

查询向量由 Agent 生成，沿用文档 Embedding 配置与 1024 维表示。`COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS` 默认 250，写入期限为 2000 毫秒。无可用凭据或调用失败时回退到正文和标签，Memory 无需模型密钥。`COMPASS_MEMORY_PROACTIVE_EXTENSION_ENABLED=false` 可关闭新 Run 的回答延展。模型只接收经过转义的业务字段，分路名次和融合分保存在后端。

## 个人记忆

从“个人设置 → 我的记忆”按来源、状态、标签和类型筛选。手动编辑自动记录后升级为用户确认。撤销新版本会恢复直接前驱，90 天内后台不能按相同正文重建。用户可主动重新保存。来源会话仍按原会话权限打开。

Agent 在已验证的分析完成后才提炼，使用当前已授权的模型，可能产生额外模型费用。`COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED=false` 全局停用，个人开关独立保存在当前工作区。`COMPASS_MEMORY_EXTRACT_MIN_CONFIDENCE` 最低 0.85，`COMPASS_MEMORY_EXTRACT_MAX_ITEMS` 取 1 或 2。后台任务随进程退出而止，写入失败最多重试 3 次。关闭提炼仍可手动添加或在对话中主动交代。

## 记忆运维

工作区管理员从记忆管理进入总览与资产、全链路观测、异常与改进。浏览器只调用 Web BFF，服务端核验权限后再委派身份。评测写入使用单独的 `evaluation_writer` 角色。固定集按实际题数展示，尚未采样的指标留空。

Memory 用 `AGENT_API_URL` 回调 Agent（默认 `http://127.0.0.1:8102`）。补建向量需要可用的嵌入模型，关联原任务的回放还需该会话及当前权限。依赖不可用时授权事务回滚，恢复后可重试。维护可在管理页手工触发，自动巡检由服务端控制。

主动遗忘调用 `DELETE /internal/v1/memory/items/{id}`。只有误写撤销带 `?undo=true`，用于撤销可撤回的当前版本。真删后的指纹在 90 天内阻止自动重抽，不用于还原原文。升级、备份与恢复见[数据库说明](db/main/README.md)。
