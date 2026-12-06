# 985: 第 19 课：完整运行持久化与 Human in the Loop

> Feature 985｜Profile standard｜状态：持久化/HITL 决策切片已实现；Redis Streams、Checkpoint 接续未交付。

| 项 | 值 |
|---|---|
| Phase | review |
| Profile | standard |
| 优先级 | P1 |
| 负责人 | hujianlei |
| 目标日期 | 待填 |
| 涉及子系统 | agent,web |

## 一句话描述

把分析 Session、用户/助手消息、Run 终态、执行事件和人工等待写入 Agent 主库，提供会话列表/详情与批准/拒绝记录，并让刷新后重新打开历史会话。

## 有效来源

- 需求：[PRD](spec/PRD.md)（FR-01～FR-16、AC-01～AC-19）。
- 适配方案：[TECH_DESIGN](design/TECH_DESIGN.md)（当前分支无 Redis Streams/完整 Checkpoint）。
- 评审：[design_review](review/design_review.md)、[code_review](review/code_review.md)。
- 测试：[TEST_PLAN](test/TEST_PLAN.md)、实施：[IMPLEMENTATION](IMPLEMENTATION.md)。

## 关键决策

- Agent 主库新增 `analysis_session`、`analysis_message`、`analysis_run`、`analysis_wait`（迁移 0005）。
- Run 启动时写 Session/用户消息/Run；终态写 result、执行事件和助手消息；`RunWaiting` 写等待点。
- `GET /v1/analysis/sessions`、详情和 `POST /runs/{id}/decision` 提供只读历史与批准/拒绝记录；Web 增加会话列表和事件回放。
- 不引入 Redis Streams、完整 Checkpoint、Resume/Retry、Attempt 全量持久化和权威服务端历史；这些仍未交付。

## 当前验收

Agent 存储/API 单测、Web 会话路由测试、真实 PostgreSQL 服务验证：动态 Run 完成并生成 Session，预算 Run 等待→批准后收口，同一 Session 追问生成第二个 Run，列表/详情可读。Redis/Checkpoint/重启接续与完整 UI 语义待验。