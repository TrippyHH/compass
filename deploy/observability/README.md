# 本地调用观测栈（Langfuse）

本目录说明第 14 课的独立 Langfuse 部署。它只服务本机开发与课堂验收，不承诺生产 HA、自动告警或计费能力。2026-12-02 已在本机 Docker Desktop 上完成 4.75.0 六服务启动（Web 与四类存储 healthy，Worker 运行但无 HTTP 健康端点）、管理员登录、项目 Key、真实 OTLP 入库、停止/重启保留卷与离线缓存启动验证。

## 1. 组成与端口

| 服务                  | 镜像（固定 tag@digest）                                                                    | 存储卷                   | 宿主端口              |
| --------------------- | ------------------------------------------------------------------------------------------ | ------------------------ | --------------------- |
| `langfuse-web`        | `langfuse/langfuse:4.75.0@sha256:23378ae8…`                                                | 无（使用下方四类存储）   | `127.0.0.1:8104:3000` |
| `langfuse-worker`     | `langfuse/langfuse-worker:4.75.0@sha256:5fd09700…`                                         | 无                       | 不映射                |
| `langfuse-postgres`   | `postgres:17.2@sha256:3267c505…`                                                           | `langfuse-postgres-data` | 不映射                |
| `langfuse-clickhouse` | `clickhouse/clickhouse-server:26.3.62.3@sha256:de3e47c6…`                                  | data / logs 两个卷       | 不映射                |
| `langfuse-redis`      | `redis:7.4.2@sha256:fbdbaea4…`                                                             | `langfuse-redis-data`    | 不映射                |
| `langfuse-minio`      | `cgr.dev/chainguard/minio:latest-dev@sha256:b9fcc8e7…`（Chainguard 发行，避免旧 Hub 标签） | `langfuse-minio-data`    | 不映射                |

- 完整栈 6 个服务，全部位于 `observability` profile；普通 Compass 部署不会启动它们。
- 使用独立 Compose 项目名 `compass-observability`，但加入共享网络 `compass_default`，因此 Agent 容器可用 `http://langfuse-web:3000` 上报。
- PostgreSQL / ClickHouse / Redis / MinIO 的账号、密码、卷和迁移均由该栈自己管理；Compass 业务库不保存观测数据，也不与其共享账号。
- 官方建议至少 4 核 / 16 GiB；这是资源规划参考，不是已验证的最低硬件。首次部署记录本机实际分配。

## 2. 初始化

```powershell
pnpm observability init
```

生成三个仅本机可读的文件（POSIX 权限 0600；Windows 上位于被 Git 忽略的 `work/`）：

| 文件                           | 内容                                                                                        |
| ------------------------------ | ------------------------------------------------------------------------------------------- |
| `work/observability/stack.env` | 数据库/Cache/MinIO 密码、`SALT`、`ENCRYPTION_KEY`、`NEXTAUTH_SECRET`、项目 Key 与管理员密码 |
| `work/observability/agent.env` | Agent 所需：启用、采样、内部 ingest 地址、项目 Key、环境；local 正文采集默认开启            |
| `work/observability/web.env`   | Web 固定公开项目入口 `http://127.0.0.1:8104/project/<project-id>`                           |

- `init` 在任一目标已存在时拒绝覆盖，不打印任何 secret。
- 这些文件已被 `work/` 忽略，禁止提交；不要复用上游示例中的 CHANGEME 密钥。
- 不修改 `stack.env` 时可直接重复启动，数据保留。

## 3. 启动与停止

```powershell
pnpm observability up       # docker compose --profile observability up -d --wait
pnpm observability status   # 容器、健康状态与端口
pnpm observability logs     # 最近 200 行；可加服务名，例如 langfuse-web
pnpm observability down     # 只停止观测服务，保留全部卷
```

- `up` 会先确认 8104 未被其他进程占用（本栈已在运行时跳过检查），不停止或重建业务应用。
- `down` 不删除卷；没有默认 reset，也不调用 `down -v`。需要彻底重置时由操作者显式删除对应卷。
- 停止观测栈后，Agent 的后台导出会失败并按设计降级；模型调用、取消与结果提交不受影响。

### 事件上传桶

MinIO 容器启动前会在数据卷中创建 `langfuse` 与 `langfuse-media` 目录桶，Langfuse 无需额外 init 服务。若升级前已存在不含该目录的旧卷，先停止栈并备份卷，再按 MinIO 日志确认桶已创建；不要把凭据写进命令历史或提交记录。

## 4. 连接 Compass

1. 打开 `http://127.0.0.1:8104`，用 `stack.env` 中的管理员邮箱与密码登录。
2. 项目应由 `LANGFUSE_INIT_PROJECT_*` 自动创建；如未创建，在 Langfuse 新建项目并把新 Key 写回 `stack.env` 与 `agent.env`。
3. Docker 部署：`deploy/compose/compose.yaml` 的 `agent` 与 `web` 通过可选 `env_file` 读取 `work/observability/*.env`；随后执行 `pnpm deploy agent`、`pnpm deploy web`。
4. 本机开发：把 `agent.env` 的观测键复制到根 `.env`，并把 `COMPASS_LANGFUSE_BASE_URL` 改为 `http://127.0.0.1:8104`；Web 使用 `web.env` 的 `COMPASS_LANGFUSE_PROJECT_URL`。
5. 验收：平台“Agent 与能力 → 模型路由”页出现“调用观测”小节；“打开 Langfuse”使用新标签页且 `noopener noreferrer`。

## 5. 健康与自诊断

- Web 健康检查：`GET http://127.0.0.1:8104/api/public/health`（容器内执行）。
- Compass 状态接口：`GET /v1/models/observability`，只返回当前实例的队列深度/容量、丢弃与失败计数、最近导出结果；重启后计数归零，不能当作审计或历史完整性证明。
- 队列、批次与网络参数是代码常量：512 span、64/批、1 秒调度、HTTP 2 秒；关闭验证上限 33 秒，整机 Agent grace period 45 秒。
- “导出已启用”只表示本地配置，不表示 Langfuse 健康；最近实际导出结果才反映网络故障。

## 6. 数据、备份与升级

- 初期数据保留至操作者显式清理；首版没有定时删除或保留期自动化。
- 清理或升级前先备份。最低建议：
  - PostgreSQL：`pg_dump` 到新文件；
  - ClickHouse：对 `default` 库做受控备份或快照；
  - MinIO：备份 `langfuse-minio-data` 卷；
  - 保留 `stack.env`（含加密密钥；丢失后历史敏感字段不可解密）。
- 升级 Langfuse：记录新镜像 tag@digest，先备份，再单独执行原生迁移并演练恢复；数据库已升级时不只回退镜像，应恢复到新卷后切换并保留故障卷。
- 禁止默认删除卷；禁止把 `work/observability` 复制到共享环境。

## 7. 排障

| 现象                                  | 检查                                                                                  |
| ------------------------------------- | ------------------------------------------------------------------------------------- |
| 8104 无法访问                         | `pnpm observability status`；`pnpm observability logs langfuse-web`                   |
| Agent 状态显示 `failure` / 队列积压   | 确认 base URL、项目 Key、网络 `compass_default`；模型调用应继续正常                   |
| 页面无“打开 Langfuse”                 | 检查 `COMPASS_LANGFUSE_PROJECT_URL` 是否为非根路径的 http(s) 地址                     |
| Trace 无事件上传                      | 检查 MinIO 健康与 `langfuse` 桶；查看 `logs langfuse-worker`                          |
| Web 持续 unhealthy / 迁移报 Zookeeper | 确认 `CLICKHOUSE_CLUSTER_ENABLED=false`；单节点不需要 Zookeeper，查看迁移日志         |
| Redis 一直 starting                   | 健康检查依赖容器内 `LANGFUSE_REDIS_PASSWORD`；需要 `environment` 注入而不仅是 command |
| 费用/用量显示“未提供”                 | 属于未知样本，不是零；检查模型价格与用量完整性                                        |

本机 HTTP 例外仅限 loopback 与 Compose 服务名。远程部署必须使用 HTTPS，且不得从浏览器输入任意跳转地址。
