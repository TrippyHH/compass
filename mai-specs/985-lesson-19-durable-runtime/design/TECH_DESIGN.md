# 第 19 课 · 持久运行与 HITL（本仓库适配）

> Feature 985｜来源：[PRD](../spec/PRD.md)｜基线：Agent 0004、第 18 课工具执行｜状态：MVP 持久化切片

## 1. 范围与差异

课程方案要求 Session、Message、Run/Step/Attempt、Checkpoint、Redis Streams、Outbox、HITL 接续和完整重启恢复。当前分支只有内存 Run/浏览器状态；本切片先交付 **PostgreSQL 持久投影 + 会话读取 + 人工决定记录**，不伪造 Redis/Checkpoint/Resume。

```mermaid
flowchart LR
  A["POST /runs"] --> B["analysis_session + user message + analysis_run"]
  B --> C["执行/SSE"]
  C --> D["analysis_run result + events + assistant message"]
  D --> E["RunWaiting → analysis_wait"]
  E --> F["GET sessions / detail"]
  F --> G["Web 历史列表 + 事件回放"]
  E --> H["POST decision → approved/rejected"]
```

## 2. 数据设计（Agent 0005）

| 表 | 关键字段 |
| --- | --- |
| `analysis_session` | session_id、tenant/workspace/owner、title、status、时间 |
| `analysis_message` | message_id、session_id、role、content、sequence、meta |
| `analysis_run` | run_id、session_id、request_id 唯一、question、status、result JSON、events JSON |
| `analysis_wait` | wait_id、run_id 唯一、status、proposal/approval JSON、message、expires_at、decision |

迁移 `0005_durable_runtime.py`；完整/增量 SQL 由 `pnpm db:sql -F agent` 生成。索引覆盖 owner/updated、session/sequence、run status、wait expiry。

## 3. 写入与读取

- `start_run` 在登记 Run 后调用 `DurableRuns.start`：同 requestId 本切片拒绝重复起 Run（不重放）。
- `_produce` 收集有界事件；终态调用 `finish` 写 status/result/events、助手消息和等待点。
- 事件保存 `RunPacketEvent` JSON，最多 500 条；完整工具观察/模型输入不公开存储。
- `GET /v1/analysis/sessions` 返回当前主体最近 50 个；详情返回消息与 Run 事件。
- Web 从会话列表加载详情，用同一 `applyRunEvent` reducer 回放工具/计划/审批/终态。

## 4. HITL

等待点保存 proposal/approval、30 分钟期限。决定接口：

```json
POST /v1/analysis/runs/{run_id}/decision
{"decision":"approve"}
→ {"status":"approved","message":"已批准，执行接续尚未在本切片启用。"}
```

- 拒绝/批准只消费一次；相反决定返回 409；过期返回错误并标记 expired。
- 决定后把原 Run 收口为 completed，写入最终助手消息；审批不重跑已完成步骤，也不执行真实副作用。
- **限制**：没有动作执行/效果幂等、权限复核或 Checkpoint 接续；批准只表示分支关闭。
- 等待期间资源已由执行器释放；Web 展示决定结果。

## 5. 刷新与恢复

- 刷新后 Web 读取 Session 列表，点击历史会话回放持久事件与终态；不触发模型/工具/Workflow。
- 新一轮请求携带 RunStarted 返回的 session_id；Agent 从消息表构建历史，并复用同一 Session。
- 进程重启后 PostgreSQL 数据可读，但 **活跃 Run/流/Checkpoint 不恢复**；Redis Streams 与 Outbox 未交付。
- 事件只在终态批量写库，运行中刷新可能看不到未提交进度；这是本切片的明确限制。

## 6. 验证与未交付

| 项 | 状态 |
| --- | --- |
| Session/Message/Run/Wait 存储 | 通过（SQLite/真 PostgreSQL） |
| 会话列表/详情 | 通过 |
| 动态 Run 持久 + 历史读取 | 通过 |
| 预算 RunWaiting + 批准记录 | 通过 |
| 决定重复/冲突/过期 | 单测（冲突/幂等） |
| Web 历史列表/事件回放 | 构建与路由测试；浏览器待验 |
| Redis Streams/Outbox | 未交付 |
| Checkpoint/Resume/Retry/Attempt | 未交付 |
| 审批后接续/效果幂等 | 未交付 |
| 权威服务端历史/上下文重置 | 未交付 |