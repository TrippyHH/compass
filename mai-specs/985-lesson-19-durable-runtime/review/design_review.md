# 985 方案评审

> 对象：[TECH_DESIGN](../design/TECH_DESIGN.md)｜需求：[PRD](../spec/PRD.md)｜日期：2026-12-06

## 结论

**有条件通过（PostgreSQL 持久化切片）**。Session/Message/Run/Wait、列表/详情、同 Session 追问与决定收口可运行；Redis Streams、Checkpoint/Resume、Attempt 全量、审批后接续未交付，不能宣称 AC-01～AC-08、AC-11～AC-19 完成。

## 发现

| 优先级 | 发现 | 影响 | 处理 |
| --- | --- | --- | --- |
| P1 | 无 Redis Streams/Outbox | 运行中刷新、断线重连、发布失败补发不成立 | 明确未交付；终态才批量写库 |
| P1 | 无 Checkpoint/Resume/Retry | 进程重启不能接续原 Run；Approve 不恢复 | 不伪造；后续单独切片 |
| P1 | 无 Step/Attempt/模型调用全量持久化 | AC-01、AC-13 不成立 | 仅保存 Run 终态/事件 |
| P1 | HITL 只记录决定，没有动作执行/效果幂等 | AC-03/04/06 部分 | 决定接口标注“接续未启用” |
| P2 | 同 requestId 拒绝重复而非重放 | AC-09/10 幂等语义不完整 | 返回 request_conflict；后续接持久重放 |
| P2 | 历史列表未做稳定地址/分页 | AC-09/18 部分 | 最近 50 个，按更新时间 |
| P2 | Web 历史加载无浏览器验收 | 刷新 UI 未完成验收 | 构建/路由测试通过，浏览器待验 |

## 复核条件

1. 交付说明与测试计划逐项列出未满足 AC。
2. 禁止把“决定后收口”描述为“执行了实际副作用或接续原执行位置”。
3. 未跑 Redis/重启/真实旧库升级前保持待验。

## AC 摘要

| AC | 状态 |
| --- | --- |
| AC-09/10 | 部分：Session/Message/Run 持久、列表/详情/回放；无权威历史/同 request 重放 |
| AC-14 | 部分：Plan/Budget/Verifier 在 result/events 中保留；无 Checkpoint |
| AC-15/16 | 部分：Workflow/工具事件可回放；无草稿/资源回执完整持久化 |
| AC-17/19 | 未交付：Redis/Outbox/投影补偿 |
| AC-01～08、11～13、18 | 未完整 |