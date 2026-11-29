# 991 实施记录

> 日期：2026-11-29｜Profile：standard｜状态：功能与自动检查完成；浏览器视觉、100 客户端 / 1,000 调用负载与容器部署未执行
> [BRIEF](BRIEF.md) · [PRD](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_13_reliable_model_execution/learning-materials/lesson-13-learning-materials/PRD.md) · [技术方案](../../../agent-engineering-course-kit/chapters/chapter_04_llm_runtime/lesson_13_reliable_model_execution/learning-materials/lesson-13-learning-materials/TECH_DESIGN.md)

## 交付范围

| 区域 | 内容 |
| --- | --- |
| 逻辑调用层 | 新增 `llm/executor.py`：`LogicalRun`、串行尝试、0.1–0.3 秒退避、同一父期限、累计排队、用量汇总、0–2 条执行摘要；只有 429/503 无正文拒绝与确认未发送的连接故障可重试 |
| 并发控制层 | 新增 `llm/admission.py`：`ExecutionGate` 逻辑名额 N、执行槽 K、隔离槽与峰值；取消的等待者不归还他人槽；`RuntimeOverloaded` 在出站前返回 `runtime_overloaded` |
| 单次执行层 | `RuntimeResult` 增加 `cleanup_confirmed`；`CallResources` 记录发送事实、HTTP 状态与清理结果；`runtime.py` 按状态与发送事实计算未知结果并给出 recovery 分类 |
| 适配器 | LiteLLM 与 System One 记录状态码；连接失败在无分片时标记“确认未发送”；流中断、超时与协议错误保持原错误码 |
| 应用层 | `ModelService` 组合 Executor（可注入共享 Gate）；`prepare/run` 接收服务端 `LogicalPolicy`；终态与 `execution` 一起保存；响应/记录返回执行摘要 |
| 路由层 | 主生成 `max_attempts=2`，分类/诊断/决策 `1`；分类、主生成共享既有父期限与阶段期限 |
| 元记录与迁移 | `ModelCall.execution` 可空 JSON；`0003` 迁移、`db-sql.mjs` 与 manifest 登记；`0001 → 0003` 增量与 `bootstrap.sql` 重新生成 |
| 契约 | `AttemptSummary`、`ExecutionSummary` 嵌入调用响应/事件/记录；可靠性目录与事件 Schema 纳入生成链 |
| 根任务生命周期 | 新增 `models/lifecycle.py`：登记路由/诊断/模拟根任务；shutdown 拒绝新根并取消、限时收束 |
| 管理员模拟 | 新增 `reliability/provider.py` 与 `reliability/service.py`：11 场景、隔离 Gate、每进程一场、20 秒 / 20 条上限、取消与隔离；HTTP 接口目录、运行流与停止 |
| Web | BFF 平台鉴权、场景枚举校验、目录/运行/停止代理与可靠性事件中继（唯一 start、递增序号、唯一 final、完整 EOF）；`Agent 与模型` 页新增可靠性面板；Chat 两阶段提交、`result=null` 与执行摘要展示 |
| 配置与文档 | `COMPASS_EXECUTION_CAPACITY` / `COMPASS_EXECUTION_INFLIGHT`；Agent、LLM、数据库与根 README、`.env.example` 同步 |

### 关键行为

1. `CallPolicy` 仍只描述一次 Attempt 并拒绝多尝试/fallback；重试仅在 `ReliableExecutor` 内发生，复用同一 Provider、配置、输入快照与截止时间。
2. 已发送且结果未知、超时、已转发任意 text/tool 分片、认证/输入/Schema 错误、清理未确认与取消都不重试；最坏主生成两次、分类各一次，整轮四次推理。
3. 取槽后先检查剩余期限，到期返回 `deadline_exceeded` / `model_timeout`，不构造非法 `CallPolicy`、不新增 Attempt，并释放自己取得的槽。
4. 清理失败时执行槽不归还并计入 `quarantined`；后续可用容量随之下降。取消的排队者没有释放权限。
5. 用量按字段聚合：任一次已发送尝试缺少该字段即保持 `null`；未产生尝试时三类均为 `null`。
6. 模拟场景复用 `LiteLLMChatAdapter`、`Runtime`、输出校验与 `ReliableExecutor`，以注入的 completion 模拟供应商与 HTTP 故障，不打开套接字、不写 `model_call`。
7. 模拟停止只取消本场子执行；根任务仍可交付唯一 `final`（状态 `canceled`）。断连或 shutdown 则取消根任务与全部子执行。
8. Web 在 `modelRequest` 成功返回（唯一 final + 干净 EOF）后才提交回答；失败片段保留在预览区，下一次请求只带原成功历史与该问题，使用新的 `call_id`。

## 与设计/基线的差异

1. 仓库基线为第 12 课：`model_call` 迁移是 `0002`，因此本期新增 `0003`（设计文档写作 `0003 → 0004`）。两者均为“仅加可空 execution”，发布与恢复顺序同构。
2. 设计中的前端 `use-model-call.ts` / `output.tsx` 在本仓库对应 `client/request-scope.ts` 与 `components/analysis-composer.tsx`；未为文件结构重排界面。
3. 模拟供应商通过注入 LiteLLM 适配器的 completion 实现，而非设计示例中的 httpx MockTransport；仍满足无真实厂商访问、复用生产适配器/运行时/执行器与输出校验，HTTP 故障以确定性的状态码与流事件注入。
4. 模拟场景的隔离 Gate 为 K=2 / N=4，并发场景 K=2 / N=5；每场新建、结束丢弃，与普通调用 Gate 不共享。
5. `ExecutionGate` 增加峰值统计供模拟报告展示；生产容量仍由 `COMPASS_EXECUTION_*` 决定，浏览器不可提高。

## 已执行验证

| 检查 | 结果 |
| --- | --- |
| `pnpm lint -F agent` | Ruff 检查与格式检查通过（61 files） |
| `pnpm typecheck -F agent` | Pyright 0 errors, 0 warnings |
| `pnpm test -F agent`（默认） | 150 passed，1 skipped（PostgreSQL 集成未设置连接） |
| `COMPASS_TEST_DATABASE_URL=...compass_agent_l13_integration pytest` | 151 passed，0 skipped；真实 PostgreSQL 约束、调用元数据与新增 `execution` JSON 写入通过 |
| `pnpm lint -F web` | ESLint 0 warning |
| `pnpm typecheck -F web` | `next typegen` + `tsc --noEmit` 通过 |
| `pnpm test -F web` | 13 个文件、56 项通过；新增可靠性中继 5 项（唯一 final、无 final、final 后事件、call_id 不匹配、场景枚举） |
| `pnpm contracts:check` | 生成契约与 Python 源一致 |
| `pnpm build -F agent` | wheel/sdist 构建成功 |
| `pnpm build -F web` | Next.js 16.4.1 生产构建与 TypeScript 通过 |
| `pnpm db:sql:check -F agent` | SQL 与迁移源一致 |
| PostgreSQL 17 空库 bootstrap | `bootstrap.sql` 重放成功；`alembic_version=0003`；`model_call.execution json nullable` |
| PostgreSQL 17 增量 `0001 → 0003` | 两个增量脚本重放成功；版本 0003、列存在 |
| PostgreSQL 17 旧库 `0002 → 0003` | 预置 Provider 与 completed 调用后升级；行保留、`execution IS NULL`；downgrade 再升级同样保留 |
| `db:seed` 幂等与就绪 | 专用库连续两次 seed 成功；`/readyz` 200、`/healthz` 200；无凭据目录请求 401 |
| 就绪检查跟随迁移头 | 0002 库 `/readyz` 503（缺少 `execution`）；升级到 0003 后同一进程返回 200；本地 `compass` 库由 0002 升至 0003，74 条旧调用保留；升级后 3 条真实 Chat 调用 completed 且写入 `execution` |
| `git diff --check` | 通过 |
| 真实 HTTP 冒烟（uvicorn 127.0.0.1:8765） | 目录 11 个场景、`max_calls=20`；recover_429 流依次 `start → 5 progress → final`，尝试摘要与未知汇总用量为 `{}`；演示运行中第二次提交 409 并返回“已有可靠性演示正在运行”；非法场景 422；停止 204 且原流交付 `final / canceled` |

### 可靠性场景实测（服务层）

以 `ReliabilityService` 直接执行 11 个场景（Python 3.13，本机）：

| 场景 | 实测 |
| --- | --- |
| normal | completed，1 次尝试，可提交 1 份，用量已汇总 |
| recover_429 / recover_503 | 2 次尝试，第 2 次 completed，只提交成功正文；首轮无用量使汇总为 null |
| attempts_exhausted | 2 次尝试后 failed，`attempts_exhausted` |
| auth_stop | 1 次尝试，failed，`non_retryable` |
| sent_timeout | 1 次尝试后终止，failed，结果未知与用量 null |
| stream_interrupted | 保留片段，incomplete，不重试、不可提交 |
| schema_reject | 片段保留但结构无效，incomplete，不提交 |
| overload | 12 条调用中 5 条进入、7 条 `overloaded`；峰值执行 2、峰值逻辑 5 |
| cleanup_quarantine | 2 条调用均 `cleanup_unconfirmed`；隔离 2、剩余 0 |
| cancel | 停止后子执行 canceled，可确认清理的容量归还 |

## 未验证项与限制

1. 浏览器视觉与交互验收未执行：面板、窄屏布局、停止按钮与逐条摘要只经类型检查/构建验证，未在真实 Chromium 中截图核对。
2. 100 并发客户端 / 1,000 调用负载与固定受控上游未执行；并发上限由单元/服务层测试与模拟报告覆盖，不能替代生产吞吐结论。
3. 真实厂商故障注入与容器部署未执行；模拟链路不访问真实供应商。
4. 全仓 `pnpm format:check` 仍被既有 `.claude/settings.json` 非 JSON 软链接内容阻断，并列出既有 `apps/web/tests/session-suspend.test.ts` 告警；本次变更文件已单独 Prettier/Ruff 检查。`pnpm test:tooling` 仍有既有 Windows 临时目录与 Turbo 发现失败，未定位到本次改动引入的新失败。
5. 撤销权限在流式执行中不重新校验（沿用现有模型 SSE 边界）；断连与 shutdown 已取消根任务与子执行。
