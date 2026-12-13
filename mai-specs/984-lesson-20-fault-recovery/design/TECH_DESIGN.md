# 第 20 课：异步 Runtime 与故障恢复技术设计

> Profile：standard。需求来源：[PRD](../spec/PRD.md)，AC-01～AC-11。此设计按 Compass 当前分支代码重新建立；上游代码不作为实现来源。设计仍在实施中，未执行的验收不继承需求材料内的历史结果。

## 当前分支事实

- `apps/agent/src/compass_agent/run_api.py` 在请求中调用 `DurableRuns.start` 后立即创建进程内 runner；SSE 断开只停止观察，不会请求停止 Run。
- `runtime/store.py` 保留旧 Run JSON 快照兼容，同时新增独立 Run Event 表和序号；Worker 目前没有执行协议。
- `runtime/control.py` 的注册表只在单进程内协调运行与容量。
- `apps/worker` 仅等待退出信号；没有 Agent 依赖、任务消费者或队列协议。
- Agent 自有 PostgreSQL 迁移由 `apps/agent/migrations` 管理。Web 只通过 HTTP 与 Agent 交互。

## 目标架构与不变量

Agent PostgreSQL 是 Run、Job、Attempt、Checkpoint、事件及占用统计的权威。提交事务原子写入用户消息、Run、Job 与初始事件，成功后返回 Run ID。Worker 以独立服务凭据调用 Agent Worker API；Agent 使用数据库行锁和 `SKIP LOCKED` 分配工作。每次 grant 带随机 token、boot ID、递增 epoch 与 lease expiry。heartbeat、推进、效果核对和释放均在数据库事务中校验 token/epoch/expiry；过期执行者不能写新 checkpoint、事件或终态。

需要接管的 Job 与执行中 Job 均计入容量。租户准入在受锁保护的同一事务中检查运行上限、排队上限和预算；锁定单个候选 Session 不得阻塞其他租户。结果未知的外部动作保留 Action 记录和占用并阻断自动重放。人工等待释放执行槽；有效决定将同一 Run 入队。取消优先阻止新动作，已经产生的效果仍须记录。

RunEvent 以 Run 内单调递增序号持久化，历史与实时订阅读取同一事件表；游标限定 Run 并在每次请求重新鉴权。Web BFF 不持有执行真相。公开事件由服务端权限过滤后生成，历史、实时和重连使用同一投影。`finalAnswer.started` 与成功提交的 `finalAnswer` 是结构化回答阶段标识，旁白文本不触发阶段切换。

相同 `request_id` 且请求输入完全相同的客户端重试，复用已存在 Run 并按持久化事件序号回放/跟随；请求内容变化或跨所有者复用相同编号时返回冲突。此能力降低接收回执丢失后的重复 Run 风险，但不构成 Worker 异步执行或崩溃恢复。

## 建议数据库对象

迁移 0006 新增 `analysis_job`；迁移 0007 新增 `analysis_run_event`；迁移 0008 新增 `analysis_attempt` 与 `analysis_checkpoint`；迁移 0009 保存经过 Agent DTO 校验的 Job 输入；迁移 0010 增加显式 `dispatchable` 标记。同步入口保留 Job 记录但不允许 Worker 领取，避免与进程内执行双重消费。内部 Worker API 有独立服务身份和显式启用开关，提供 claim/heartbeat/advance/finish；PostgreSQL 租约比较使用数据库时钟，advance 在事务中围栏并原子追加事件和带 schema_version 的 checkpoint，finish 同样校验 Lease 并提交 Run 终态。Agent 用户 SSE 每次读取都重新验证 Run 所有者。顺序执行器在轮次边界序列化消息、工具证据、模型续接标识、预算和产物。同一 Run 的 Worker 强杀接管已在独立进程与 PostgreSQL 中验证。Workflow 节点恢复仍待验证。

AgentExecutor 已提供版本化轮次 Checkpoint。已完成的模型与工具轮次保存消息、用量、工具证据、计划和产物。恢复时重新读取原 Provider 的当前配置并核对绑定版本与零售范围，然后进入下一轮。Checkpoint 含内部模型上下文，用户事件接口不应返回它。内置 Worker 驱动调用 Agent 内部执行接口，Agent 将每轮事件与 Checkpoint 在同一围栏事务中提交。Workflow 分支、轮次中的动作核对及租户治理仍需完成。外键只在 Agent 自有 schema 内，租户身份使用服务端可信上下文。

每个表的 ORM 与 Alembic 源同步维护。迁移仅新增，不改写 0001～0005 历史；升级前既有 Run 不自动派发。完整 SQL 与增量 SQL 按 `docs/database-migrations.md` 的 Agent 数据库规范生成并复核。

## 实施切片

运行诊断使用独立的 Timeline 路由。Web BFF 核验工作区的 `module.admin.runs` 权限，Agent 再核验租户、工作区和管理用途。时间线使用持久事件游标，并返回 Attempt、模型调用、工具和 Workflow 节点的关联标识。Worker 执行时为每次 Attempt 建立模型观测根，Trace 可用时将其标识随事件提交。Timeline 不依赖观测出口查询数据。

异步审批决定与原 Job 重新入队在同一事务中提交。Worker 领取后读取已保存的决定，并使用新 Lease 提交课堂流程结果。Chat 从审批等待事件的游标续接。预算适配器目前只生成课堂结果，实际预算写入和未知结果核对仍待实现。

租户队列与并发由 Job 状态计算。默认每租户允许 24 条待执行 Job 和 2 个执行槽。通过 `COMPASS_TENANT_RUN_LIMITS` 的 JSON 对象按租户 UUID 覆盖 `queue`、`concurrent`、`run_tokens` 和 `run_cost_micros`。受理、领取和审批续排共享 PostgreSQL 租户事务锁。领取优先选择当前执行占用较少的租户，再按最早可用时间排序。过期 Lease 仍占原槽，接管不增加占用。单 Run 的 Token 和估算费用上限沿顺序执行器的预算规则收口，费用估算依赖服务级费率。工作区管理员可查询当前占槽、平均首次领取时延和窗口内累计占槽。模型费用按配置费率估算，输入或输出 Token 缺失的调用单独计数。真实费用归集和 Workflow 预算仍待接入。

1. **持久接收与准入**：原子创建 Session/Message/Run/Job 和可验证执行输入；重复 request ID 返回既有受理回执；容量背压不留下半条记录。
2. **Worker 协议与租约**：服务身份保护的 claim、heartbeat、advance、finish API；数据库锁下领取；epoch fencing；boot 变更、过期租约、重复投递和 shutdown 收口。HTTP 客户端与可注入 handler 的并发消费协调已实现；AgentExecutor 恢复 handler、lease conflict 与真进程退出验收仍未完成。
3. **恢复执行**：将执行器拆为可持久化边界，checkpoint 与 attempt；安全副作用 action ledger；恢复时区分可重放、已确认和未知效果；审批等待释放槽并可重新入队。
4. **用户查询与事件**：Agent 已提供按所有者鉴权的 Run 状态查询、SSE 游标续接和取消。排队取消与首次领取竞争 Job 行锁。若已领取，取消意图写入 Run，执行者在派发前和运行中检查。有效 Lease 提交取消或清理未确认的终态。若取消后执行者失联，接管者记录清理未确认并保留已提交进度。恢复 API、事件 Timeline 与 Web 状态查询接入仍待完成。
5. **故障验收与运维**：已完成首个 Worker 强杀样本。持续正常负载、重复投递、超时、取消竞态、双租户公平、权限撤销及观测故障按[故障验证记录](../test/FAILURE_MATRIX.md)推进。部署形态见 [ADR 0007](../../../docs/adr/0007-async-runtime-topology.md)。

## 文件责任与验证

- Agent：`runtime/store.py` 及新增调度/租约/事件模块、`run_api.py`、`main.py`、`models/entities.py`、0006 迁移与派生 SQL、Agent 测试。
- Worker：`apps/worker` 包含 Agent API 客户端、并发消费协调、heartbeat、handler 插件入口、shutdown drain 和单测；不跨 app 导入 Agent 源码。实际 AgentExecutor 恢复 handler 仍需完成。
- Web：只通过 BFF 和公开 Agent 契约查询/流事件；更新 Chat 视图及 UI 测试。
- 契约：仅从 Agent Pydantic schema/FastAPI 路由生成，执行 `pnpm contracts` 与 `pnpm contracts:check`。
- 验收依据：[业务测试计划](../test/TEST_PLAN.md)。必须使用 PostgreSQL；Worker/Agent crash、双 Worker、Redis 流故障等场景按 PRD 要求实际执行。Mock 和单测不替代进程验收。

## 设计状态

启用 Worker API 时，分析入口只提交持久队列，SSE 从库中读取事件。Worker 领取、续租并通过内部接口触发 Agent 执行。Agent 使用同一 Lease 提交已完成轮次、事件与终态。顺序执行器的轮次接管已在 PostgreSQL 和两个真实 Worker 进程上验证。外部动作核对、Workflow 恢复、用量查询及完整故障验收仍待完成。
