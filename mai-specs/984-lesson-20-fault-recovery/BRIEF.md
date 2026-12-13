# 984: 第 20 课：异步 Runtime 与故障恢复

| 项 | 值 |
|---|---|
| Phase | dev |
| Profile | standard |
| 优先级 | P1 |
| 负责人 | hujianlei |
| 目标日期 | 待填 |
| 涉及子系统 | agent,worker,web |

## 一句话描述

实现异步任务接收、Worker 执行、租约接管、租户资源治理和运行事件恢复。

## 背景

当前分支第 19 课已持久化 Session/Message/Run/HITL，但仍由请求进程同步执行；Worker 尚无消费者。按当前代码重建第 20 课异步 Runtime 闭环。

## 关键决策

以 [PRD](spec/PRD.md) AC-01～AC-11 为唯一验收来源；代码和设计只根据本仓库当前分支重新核对，不将输入材料中的实现描述、评审状态或验收记录视为本分支证据。Agent PostgreSQL 是 Run/租约/Checkpoint/事件的唯一权威；Web 仅经 Agent HTTP；Worker 仅使用 Agent 专用 Worker API。任务提交事务持久化 Run 与包含已校验输入的 Job；只有异步接单明确标记的 Job 可被 Worker 领取，避免当前同步 Runner 双重消费。已有实现新增 Job/Lease、Attempt、Checkpoint 表、内部 Worker claim/heartbeat/advance/finish API 与数据库 fenced advance、Agent 鉴权游标 SSE、Web BFF 和 Chat 续接；Run 实际执行仍在请求进程内，checkpoint 尚未承载/恢复 AgentExecutor 状态，Worker 客户端/消费者、租户公平、外部副作用核对和真实 Worker 接管仍待实现。

## 有效来源与阶段

- 需求：[PRD](spec/PRD.md)，AC-01～AC-11。
- 实施设计：[TECH_DESIGN](design/TECH_DESIGN.md)，以本分支代码基线重建。
- 业务验收：[TEST_PLAN](test/TEST_PLAN.md)。
- [设计评审](review/design_review.md)记录当前阻断项；代码评审与故障报告须按本分支实现继续补充；输入文档所载“已通过”均不作为本 Feature 的证据。

## 本次代码基线

Agent 现有 `analysis_run` 持久化状态/结果/兼容事件快照；Run 执行仍由请求进程的 `RunRegistry` 持有。Feature 新增 `analysis_job`、`analysis_run_event`、`analysis_attempt` 和 `analysis_checkpoint`，并为 checkpoint/event 推进增加 Lease 围栏；Worker 还没有消费者，checkpoint 状态没有 AgentExecutor 恢复器，也没有租户持久配额。

## 上下文索引

- [素材索引](context/_INDEX.md)
