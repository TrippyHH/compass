# 984 第 20 课代码评审

## 总体结论

**修改后重新审查。** 当前分支已落地持久 Job、Lease/Attempt/Checkpoint、内部 Worker API、事件游标及 Web 续接基础；但 PRD 的异步执行与跨进程恢复主路径仍未接通，AC-01、AC-03 至 AC-11 均不能据现有证据判定通过。此结论针对当前工作区，不是上游分支比较。

## 范围与证据

- 当前基线：HEAD `88ddb2c9c43f3a6813ade6789daabccf4689286f`；审查范围为该提交上的全部 staged、unstaged 和未跟踪改动，Feature 984 文件及其 Agent、Worker、Web、迁移和 Compose 依赖。上游代码未参与实现或审查。
- Agent lint 与 Pyright 通过；包含同 request ID 重放与 handoff 状态映射的新代码后，全量测试最终重跑为 283 passed、2 skipped。此前 Windows 并行压力下 `test_python_analysis_timeout_is_rejected` 曾偶发观测到 `tool_failed`；隔离重跑及随后串行全量重跑通过。Worker 消费协调代码 lint、Pyright 通过，测试 4 passed、2 skipped（Windows 原生信号测试按项目 WSL2 约定跳过）。
- `pnpm contracts:check`、`pnpm db:sql:check -F agent`、Compose 配置检查、Prettier 检查和 `git diff --check` 通过。
- `pnpm db:migrate -F agent` 因 PostgreSQL connection timeout 失败，未执行迁移、重复 seed 或 smoke。SQL 生成一致性不替代真实数据库迁移验证。
- SDD 业务测试计划中的 AC-01～AC-11 暂无真实验收结果。

## 关键发现

### [P1] Worker 通用消费循环没有连接 AgentExecutor 恢复驱动

- **证据**：`apps/worker/src/compass_worker/consumer.py` 已有 claim/heartbeat/handler/finish 协调，但要求 `COMPASS_WORKER_HANDLER=module:callable`；仓库未提供 AgentExecutor 的符合接口的恢复 handler。`apps/agent/src/compass_agent/run_api.py:446` 仍调用 `_start_root`，默认 Job `dispatchable=False`。
- **影响**：Worker 容器默认不会领取任务，Run 仍由 Agent 请求进程执行；Agent 进程退出会中断执行，AC-01、AC-04 不成立。通用消费框架测试未验证真实分析驱动。
- **最小修复与复验**：定义 AgentExecutor 可恢复步骤与持久化输入/输出协议，实现实际 handler 并将接单改为仅持久化后返回；在 PostgreSQL 下用两个真实 Worker 进程完成强杀接管、旧 Worker 迟到提交拒绝及结果核对。

### [P1] Checkpoint 尚未保存 AgentExecutor 可恢复状态

- **证据**：`apps/agent/src/compass_agent/runtime/scheduler.py` 的 checkpoint primitive 接受通用 JSON，尚无 AgentExecutor 状态导入/导出或 schema 兼容恢复器。
- **影响**：Lease fencing 能拒绝陈旧 Worker 写入，却不能使新 Worker 从已完成步骤继续；AC-04/05 的恢复和副作用幂等要求未满足。
- **最小修复与复验**：明确可恢复边界和版本化状态结构，纳入已完成分析结果与稳定 Action ID；对模型/工具步骤中断、未知动作结果和 checkpoint 版本升级做注入测试。

### [P1] 租户资源治理与审批重新入队未实现

- **证据**：当前新增持久表没有租户并发、排队及预算占用；`apps/agent/src/compass_agent/runtime/store.py:604` 的 `decide` 将 Run 直接收口为 completed，并把 Job 标为 done。
- **影响**：审批不能释放后复用调度容量并继续同一 Run；没有租户隔离、公平准入或预算停止机制，AC-03/07 不成立。
- **最小修复与复验**：在 owner DB 事务中实现配额占用、释放与背压，令有效审批只消费一次并将原 Run 重新排队；以两个租户并发、重复审批回调和预算耗尽测试验证。

### [P1] 用户可见事件缺少明确的最终回答阶段契约

- **证据**：完成结果提交最终回答，但事件 DTO 尚无 `finalAnswer.started` 与成功提交的结构化阶段；Chat 不能只凭状态区分过程旁白与最终回答。
- **影响**：重连、重复投递和未提交答案场景无法严格满足 AC-11；Timeline 的跨层模型/工具 Trace 关联和故障矩阵也未交付。
- **最小修复与复验**：为回答阶段定义可持久续接的事件与去重规则，完成权限一致的历史/实时展示，再按正常、断线、失败、取消四类路径验收。

## 待验证事项

- PostgreSQL 下迁移空库、从 0005 升级、`SKIP LOCKED` 并发领取和 `clock_timestamp()` TTL 接管；当前环境连接超时。
- 真正的异步接单、AgentExecutor Worker handler 与 checkpoint 恢复、租户治理、审批续排、最终回答 UI、Timeline 与 AC-01～AC-11 Failure Matrix。
- Agent 全量测试重跑，确认并行运行下超时用例的稳定性；随后运行数据库迁移、幂等 seed 与 smoke。

## 复审条件

完成以上 P1 主路径后，先在 PostgreSQL 上跑迁移与双 Worker 故障接管，再对照 PRD 更新每条 AC 的实际证据和失败结果；不要以通用 checkpoint 原语或合成单元测试代替跨进程验收。
