# 0006 · 持久会话与 HITL 记录

日期：2026-12-06。状态：active。依据：第 19 课 [PRD](../../mai-specs/985-lesson-19-durable-runtime/spec/PRD.md) 与[方案](../../mai-specs/985-lesson-19-durable-runtime/design/TECH_DESIGN.md)。

## 背景

第 15–18 课的会话、消息和 Run 主要存在浏览器/进程内存，刷新或重启后丢失；Course PRD 还要求 Redis Streams、Checkpoint、Resume 和审批后接续。当前分支无 Redis 运行依赖，也没有恢复执行所需的 Step/Attempt/Checkpoint。

## 决策

1. Agent 主库新增四表：Session、Message、Run、Wait；Run 终态批量写 result/events，避免逐事件 SQL 行。
2. Run 启动写 Session/用户消息/Run；RunWaiting 写等待点；completed 写助手消息。
3. 会话列表/详情按 owner/tenant/workspace 隔离；最近 50 个，无稳定 URL/分页。
4. 决定接口只记录 approve/reject，不接续原 Run、不执行动作；重复同决定幂等、相反决定冲突、过期标记 expired。
5. 不引入 Redis Streams/Outbox/Checkpoint/Resume/Attempt；这些是明确后续切片，不得用本实现冒充。
6. 持久化启动失败不阻断实时 SSE，但本 Run 不进入历史；由日志监控。

## 影响

- 新增 Agent 0005 迁移；SQL 由 db:sql 生成。
- 运行中刷新只能看到已终态记录；断线不补投影。
- Web 历史列表按点击加载，回放 events；无权威服务端历史/上下文重置。
- 审批卡片只展示状态，批准不会自动继续分析。

## 验证

Agent 273 passed / 2 skipped；Web 89 passed；真 PostgreSQL 动态 Run completed、预算 wait/approve 记录通过。Redis、重启接续、旧库升级、浏览器与动作执行待验。
