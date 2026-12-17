# 逐课联调配置

准备工程时只做起点测试。下表供你在接入真实服务时按需查看，新增开关、迁移和命令在你的工程完成对应开发后才可用。

| 课次   | 联调时核对                                                                                                                                            |
| ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| 11～14 | 先接入可用模型，再检查路由绑定、并发配置和可观测采集。第 14 课完成版用 [独立环境说明](../pre-lesson-14-setup.md)。                                    |
| 15～18 | 核对受限只读连接、服务令牌、工具执行权限和沙箱挂载。只导入普通 SQL 样本时还要准备授权发布库。                                                         |
| 19～20 | 检查 Redis、持久状态密钥和进程端口。第 19 课用 pnpm dev，第 20 课实现启动入口后才能使用 pnpm start。                                                  |
| 21～23 | 在 PromptOps 发布需要的快照，装入语义教学包并配置工作区授权。文档检索另查 pgvector 和 Embedding。                                                     |
| 24     | 沿用 COMPASS_CONTEXT_RUNTIME_ENABLED。新增 COMPASS_CONTEXT_OPTIMIZATION_ENABLED 和 COMPASS_CONTEXT_RESULTS_ROOT，使用独立可写目录，核对模型输入窗口。 |
| 25～27 | 核对目标持久化、上下文安全策略、快照密钥和工具授权。                                                                                                  |
| 28～30 | 核对 MCP 连接、Skill 发布版本、只读挂载及工作区产物目录。                                                                                             |
| 31     | 独立配置 MCP Gateway 的数据库、密钥和 8105 端口。                                                                                                     |
| 32～34 | 检查 Memory 独立数据库、内部令牌和就绪探针。异步抽取、个人开关与检索模型按课开启。                                                                    |
| 35     | 完成对应开发后，在隔离的 Memory 测试库中按课程资料执行 [MemoryOps 联调与复验](memoryops.md)。                                                         |
| 36     | [EvalOps 取样与复验](evalops.md)覆盖真实任务入库、特征字典与跨工作区权限检查。                                                                        |
| 37     | 先升级 Web 至 `0014_evalops_sets`，按[评测集构建与复验](eval-datasets.md)用已有候选建集，导入专项题包时另备授权材料。                                 |

[应用库隔离](database-isolation.md) · [零售数据](retail-data.md) · [模型接入](model-providers.md)

## 相关专题

专题面向已实现对应功能的工程。请按当前版本判断可用命令。

- [第 15 课 · Agent Run](../../lesson-15-agent-run.md)
- [第 16 课 · 受控自主执行](../../lesson-16-controlled-autonomy.md)
- [第 18 课 · 工具运行](../../lesson-18-tool-runtime.md)
- [第 19 课 · 持久运行](../../lesson-19-durable-runtime.md)
- [第 20 课 · 生产运行](../../lesson-20-production-runtime.md)
- [第 21 课 · 上下文装配](../../lesson-21-context-runtime.md)

## 分版本核对配置与数据库变化

下表取老师相邻公开版本的差异，列出新增环境变量和带迁移文件的应用。首次连通先核对已有能力。配置项的值和是否必填请在个人工程内决定。历史标签留到实现后核对。

| 交付课次 | 环境模板新增项                                                                                                                                                                                                                                                                                                                                    | 涉及迁移的应用 |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------- |
| 24       | `COMPASS_CONTEXT_OPTIMIZATION_ENABLED`、`COMPASS_CONTEXT_RESULTS_ROOT`                                                                                                                                                                                                                                                                            | 沿用           |
| 25       | 沿用                                                                                                                                                                                                                                                                                                                                              | agent          |
| 26       | `COMPASS_CONTEXTOPS_MCP_ENABLED`、`COMPASS_CONTEXT_SECURITY_MODE`、`COMPASS_CONTEXT_SNAPSHOT_TTL_DAYS`                                                                                                                                                                                                                                            | agent          |
| 27       | 沿用                                                                                                                                                                                                                                                                                                                                              | agent          |
| 28       | 沿用                                                                                                                                                                                                                                                                                                                                              | agent          |
| 29       | `COMPASS_SOURCE_ACCESS_RECHECK_ENABLED`                                                                                                                                                                                                                                                                                                           | agent          |
| 30       | 沿用                                                                                                                                                                                                                                                                                                                                              | agent          |
| 31       | `MCP_GATEWAY_ALLOWED_ORIGINS`、`MCP_GATEWAY_DATABASE_URL`、`MCP_GATEWAY_ENCRYPTION_KEY`、`MCP_GATEWAY_LOCAL_FIXTURE_ORIGINS`、`MCP_GATEWAY_MIGRATION_DATABASE_URL`、`MCP_GATEWAY_PORT`、`MCP_GATEWAY_PROVISION_DATABASE_URL`、`MCP_GATEWAY_PUBLIC_URL`、`MCP_GATEWAY_REDTEAM_SIMULATION_ENABLED`、`MCP_GATEWAY_SERVICE_SECRET`、`MCP_GATEWAY_URL` | mcp-gateway    |
| 32       | `COMPASS_MEMORY_INTERNAL_TOKEN`、`MEMORY_DATABASE_URL`、`MEMORY_MIGRATION_DATABASE_URL`、`MEMORY_PROVISION_DATABASE_URL`                                                                                                                                                                                                                          | memory         |
| 33       | `COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED`、`COMPASS_MEMORY_EXTRACT_MAX_ITEMS`、`COMPASS_MEMORY_EXTRACT_MIN_CONFIDENCE`                                                                                                                                                                                                                               | memory         |
| 34       | `COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS`、`COMPASS_MEMORY_ENABLED`、`COMPASS_MEMORY_PROACTIVE_EXTENSION_ENABLED`                                                                                                                                                                                                                                  | agent、memory  |
| 35       | `COMPASS_MEMORY_CONSOLIDATION_INTERVAL_HOURS`、`COMPASS_MEMORY_JEV_ENABLED`、`COMPASS_MEMORY_JEV_TIMEOUT_MS`、`COMPASS_MEMORY_MAINTENANCE_ENABLED`、`COMPASS_MEMORY_MAINTENANCE_INTERVAL_SECONDS`、`COMPASS_MEMORY_POISON_BLOCK_ENABLED`                                                                                                          | memory         |
| 36       | 沿用 Web 与 Agent 的内部服务凭证，无新增环境变量。                                                                                                                                                                                                                                                                                                |
| 37       | 环境模板沿用。专项复核另挂载 `COMPASS_EVALOPS_MATERIALS`，导入脚本单独读取 `COMPASS_EVALOPS_SESSION`。                                                                                                                                                                                                                                            | web            |
