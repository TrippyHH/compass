# 设计评审：第 20 课异步 Runtime 与故障恢复

## 结论

**需要修改，当前方案尚不能支撑 AC-01、AC-04、AC-05、AC-07 和 AC-11 的可实现闭环。** 本评审只依据当前分支代码与本 Feature PRD；不采用上游实现或需求材料携带的评审/验收记录。

## 关键发现

### [P0] Worker 没有可恢复的执行输入和推进协议

- **证据**：`AnalysisJob` 只有 Run/租户/Lease 字段；`DurableRuns.start` 仅保存 question；`JobScheduler.claim` 返回 LeaseGrant，没有 payload、advance 或完成接口。`apps/worker` 目前只等待信号。
- **触发与影响**：即使 Worker 领取 Job，也不能重建 `RunCommand`、可信执行上下文、历史、模型选择或约束，更无法推进 Run。实现人员容易交付“领取成功”却不能执行的空闭环，AC-01/04 无法通过。
- **最小修正**：在 Agent 所有的持久记录内定义有版本的、经过验证的执行输入；由 Agent Worker API 提供受服务身份保护的 claim/heartbeat/advance/finish 协议。Worker 仅持有短期 grant，不能自行声明租户权限。

### [P0] Lease 未保护执行结果、事件和终态提交

- **证据**：调度器只负责领取与心跳；当前 `DurableRuns.append_event`、`finish` 不接收 lease token/epoch，也不校验有效执行者。事件序列按 Run 锁递增，但旧执行者仍可写入。
- **触发与影响**：A 的 Lease 过期并由 B 接管后，A 的迟到事件或终态仍可能提交，违反 BR-05，AC-04/05 的 fencing 断言不成立。
- **最小修正**：所有 Worker 推进写操作须在同一事务锁定 Job 并校验状态、token、epoch 和未过期时间；过期写入返回明确的 lost-lease 结果，不能落事件、checkpoint 或终态。

### [P1] Run 执行仍绑定 Agent HTTP 请求及单进程注册表

- **证据**：`start_run` 仍调用 `_start_root(... _produce(...))`；活动状态在 `RunRegistry`。事件持久化与断线续流已经存在，但没有可恢复 checkpoint/attempt。
- **影响**：浏览器断线可独立于执行；Agent 进程崩溃仍中断运行。现状不满足 PRD 的 Worker crash 接管。
- **最小修正**：接单只做持久化和返回 Run 标识；由 Worker 持有执行循环，并在可恢复边界通过 Agent API 提交进度。先定义 executor 可恢复边界，再拆解 `AgentExecutor`，避免把整段内存协程误称为 checkpoint。

### [P1] 配额、审批让槽与最终回答阶段尚无当前分支实现

- **证据**：没有租户 usage 持久模型；审批状态与新 Job 调度未接合；事件 DTO 没有结构化的最终回答开始/提交阶段，Web 只按 Run 完成结果呈现。
- **影响**：AC-03/07/11 尚无可执行设计与对应状态不变量。
- **最小修正**：在实施设计逐项定义并发/排队占用事务、等待审批时 Job/占用迁移，以及回答开始与成功提交事件的重建语义；不要用旁白文本推断阶段。

## 评审修订要求

1. 明确 Worker API 的 DTO、服务认证、Lease fencing 覆盖的每个写入口和错误语义。
2. 定义可版本化 checkpoint 的最小状态和安全序列化边界；说明 Tool Action 的稳定 ID、结果核对及未知结果策略。
3. 将实现分片调整为先贯通持久输入、Worker step loop、attempt/checkpoint 与 fencing，再接入租户准入、审批、UI 阶段和故障验收。
4. 修正设计中的现状描述：目前浏览器断线不会请求停止；事件是独立表而非仅 JSON 字段；Worker 与 checkpoint 仍不存在。

## 待验证

- PostgreSQL 下真实 `SKIP LOCKED` 并发领取、跨 TTL 接管及旧 epoch 写入拒绝。
- Agent/Worker 两进程运行、Worker 强杀和第二 Worker 恢复同一 Run。
- 迁移空库及既有 0005 升级、派生 SQL 一致性。

## 修订跟踪（2026-12-08）

- **部分解决**：0009 持久化经 Agent 校验的 Job 输入；Worker 内部 API 已提供 claim、heartbeat、advance、finish；advance/finish 在事务中校验 Lease/epoch；新增 Attempt/Checkpoint 表及 fenced primitive 测试。
- **追加修正**：0010 增加 `dispatchable`，同步入口的 Job 不会被 Worker 抢占；租约有效期比较改用 PostgreSQL `clock_timestamp()`。Worker API 默认关闭。
- **仍阻断**：checkpoint 只是泛型 JSON，`AgentExecutor` 尚无状态导入/导出和恢复边界；Worker 没有 HTTP 客户端与消费循环，用户提交仍立即启动 Agent 进程内 Runner。故 AC-01 与 AC-04 仍未通过。
- **仍待设计实现**：租户持久配额与公平调度、有效审批后重新入队、工具结果未知时的 Action 核对、finalAnswer 阶段 DTO 和 Timeline 查询。
- **复评结论**：仍为“需要修改”；上述工作完成后再按当前分支实际证据复评。
