# 968 · ContextOps 与上下文安全实施记录

[需求简报](BRIEF.md) · [设计评审](review/design_review.md) · [业务验收](test/ACCEPTANCE_REPORT.md) · [代码评审](review/code_review.md)

## 范围和基线

个人 `practice/L26` 起点为 `practice/L25@dc87c6ecb41ad9f566359ab0aa9ec01b202994fb`。仅用[课程 PRD](spec/PRD.md)和[课程设计](design/TECH_DESIGN.md)确定目标。沿用 L24 的整轮选择、压缩、按来源复核和原件回读，保留 L25 的目标绑定、加密账本、调用计量与调度协议。个人实现没有合入官方代码。

## 一次调用如何留下证据

1. [安全入口](../../apps/agent/src/compass_agent/context_security/guard.py)识别来源与角色，先判断租户和工作区，再检查伪造角色、指令注入及密钥。对低信任材料额外识别个人信息。结构化字段按叶值处理，保留用户本次合法查询主键与工具请求配对。快照写入和 Badcase 自由文本还会经过[持久化脱敏](../../apps/agent/src/compass_agent/context_security/redactor.py)。
2. [装配](../../apps/agent/src/compass_agent/context_runtime/pipeline.py)将原候选与最终窗口分离。选择和压缩剔除的整轮有独立序号，安全判定及所有来源随快照保存，候选正文不会写进步骤回执。摘要按来源分组，派生结果取最低信任和来源并集。给直接分类调用绑定发布包内的逻辑成员，防止 JEV 模板随资产合并而丢失。
3. [模型步骤](../../apps/agent/src/compass_agent/context_runtime/model_step.py)和分类入口仅在新编译时提交投影。恢复已接受步骤时复用已记录结果。调用号缺失时仍保留步骤关联。用 ContextVar 关联真实逻辑调用，在 finally 中复位。[遥测](../../apps/agent/src/compass_agent/observability/context_spans.py)传递固定的五段漏斗、计数、策略摘要与引用，业务 Run 禁止内容捕获。
4. [异步记录器](../../apps/agent/src/compass_agent/context_ops/recorder.py)最多容纳 128 个任务。队列满或写失败累计诊断，安全日志只含规则、动作、类型和次数。快照经独立派生密钥、gzip 与 Fernet 保护，读时核验摘要和引用。阶段概览可短暂落后，读取正文时审计必须先独立提交。
5. [查询](../../apps/agent/src/compass_agent/context_ops/queries.py)从会话所有者和可信范围取数，统计按 Run、会话或候选明确分母。空分母返回空值。[快照](../../apps/agent/src/compass_agent/context_ops/snapshots.py)每次重新校验来源，读取失败不会返回正文。[离线回放](../../apps/agent/src/compass_agent/context_ops/replay.py)冻结历史判决与成本边界，仅重算预算、整组去留和口径保留，绝不重调模型或工具。Token 使用 UTF-8 字节上界。
6. [Web BFF](../../apps/web/src/server/http/contextops-handler.ts)只转发登记路由，每次从会话重建身份，校验输入与输出并禁止缓存。成员按 `chat` 只看本人，平台管理员通过工作区内的 `contextops_admin` 复核。只读 MCP 支持受限一小时 Bearer，逐次验权并审计。四个工具共享控制台查询，均不提供明文快照。
7. [Web 控制台](../../apps/web/src/features/contextops/)支持回答深链、三轨与阶段切换、漏斗、策略与异常下钻、审计和 Badcase。管理操作对成员隐藏，直接访问由服务端拒绝。旧记录没有摘要时保留基础步骤。

## 数据库交付与回退

| 事项 | 本课处理 |
| --- | --- |
| 所有权 | 仅 `agent/main`，PostgreSQL 17。`web/main` 无迁移，Web 不连接 Agent 库 |
| 迁移与产物 | [0019 至 0020](../../apps/agent/migrations/versions/0020_context_ops.py)、[完整 SQL](../../apps/agent/db/main/sql/bootstrap.sql)、[增量](../../apps/agent/db/main/sql/upgrades/0019__0020.sql)与[清单](../../apps/agent/db/main/sql/manifest.json)。保留旧区间，从 0001 至 0019 各提供一份到 0020 的升级 |
| 数据与权限 | `context_decision_summary`、`context_snapshot`、`context_security_event`、`context_badcase`。运行账号不改写审计，调度账号按 TTL 清理。快照默认 14 天、摘要默认 30 天 |
| 上线 | 先备份库和两类密钥，停止旧写入。用 `pnpm db:migrate -F agent` 或清单指定的受管 SQL 升级。核对旧账本与权限，再启 Agent、消费者、Scheduler 和 Web，检查 readiness 与 smoke |
| 回退 | 冻结新写入，保留 0020 现场。将升级前备份恢复到单独 0019 库，使用匹配版本和原密钥验证账本、运行与审批。核对升级后新写入的差异后再切换，禁止原地改版本号 |

## 可复验入口

- 从仓库根运行 `pnpm contracts:check`、`pnpm db:sql:check -F agent`、`pnpm check` 和 `pnpm build`。隔离 PostgreSQL、Redis 和沙箱准备参照 [Agent 说明](../../apps/agent/README.md)。专项可执行 `uv run --locked pytest apps/agent/tests/test_contextops.py apps/agent/tests/test_contextops_integration.py`。
- 浏览器需已初始化的 Web 教学测试库和独立 `AGENT_TEST_*`。两端设置相同的 `COMPASS_AGENT_SERVICE_TOKEN`，指定 `WEB_TEST_PORT=8296`、`AGENT_API_URL=http://127.0.0.1:8297`、`COMPASS_WEB_AUTHZ_URL=http://127.0.0.1:8296/api/internal/analysis/authorize`、`COMPASS_CONTEXTOPS_E2E=1`，按本机配置提供 `WEB_TEST_DATABASE_URL` 和 `WEB_TEST_PASSWORD`。先运行 `uv run --locked pytest -s apps/agent/tests/contextops_e2e_app.py`，再运行 `pnpm --dir apps/web exec playwright test contextops.spec.ts`。首次开发构建可预热 Web 内部授权路由，或使用已构建的测试 Web。退出夹具后回收临时 Agent 库。
- 遥测联调使用本机 Langfuse。旧部署需同步 Web 项目 URL 至 Agent，未启用时链接置灰。外部模型、真实用户数据和生产负载均不属于本次演练。
