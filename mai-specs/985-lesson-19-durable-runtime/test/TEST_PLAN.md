# 985 测试与验收计划

## 已执行

| 场景 | 用例 | 结果 |
| --- | --- | --- |
| Session/用户消息/Run 启动 | `test_start_and_finish_completed_run` | 通过 |
| 终态/助手消息/事件 | `test_start_and_finish_completed_run` | 通过 |
| 等待点批准幂等/冲突 | `test_wait_decision_is_idempotent_and_conflicts` | 通过 |
| 跨 owner 拒绝 | `test_other_owner_cannot_read_session` | 通过 |
| Web 会话列表 BFF | `analysis-run.test.ts` | 通过 |
| 真 PostgreSQL 动态 Run | 服务 Run `3bfc551c-267e-43da-a8de-76107fa66f1b` | completed，session `6985a254-7d56-418b-9723-2b874feae716` |
| 真 PostgreSQL 预算等待/批准 | Run `5b2d7677-af26-4e26-8e7f-7d018c128bd3` | waiting → approved |
| Session 列表/详情 | 真服务 `GET /v1/analysis/sessions` | 200，2 条；detail 200 |

## AC 状态

| AC | 状态 | 说明 |
| --- | --- | --- |
| AC-09/10 | 部分 | 持久列表/详情/事件回放；未验证权威历史与同 request 重放 |
| AC-11 | 未交付 | 无 Redis/重连游标 |
| AC-12 | 未交付 | 服务端历史/上下文重置未接 |
| AC-13 | 未交付 | 无 Attempt 表 |
| AC-14 | 部分 | Plan/Budget/Verifier 在 result/events |
| AC-15/16 | 部分 | 事件可回放；草稿/资源回执未完整 |
| AC-17/19 | 未交付 | Redis/Outbox |
| AC-01～08、18 | 未完整 | 见评审 |

## 待验

1. 浏览器刷新/历史选择/审批卡/390px。
2. Redis Streams、断线续流、Checkpoint/Resume、进程重启接续。
3. 旧库 0004→0005、权限、备份恢复。
4. 审批后动作执行与 Action ID 幂等。
