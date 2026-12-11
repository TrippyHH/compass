---
feature: 970-runtime-stability-p0
type: context
created_at: 2026-12-11
---

# 运行时稳定性诊断实证记录（基线快照 `lesson-23-checkpoint-20261122` / `98bda8b`）

## 1. 复现环境与基线信息

- Git 基线标签：`lesson-23-checkpoint-20261122`（commit `98bda8b`），当前开发分支：`homework/chapter-05`。
- 演示数据与配置：PostgreSQL `compass_retail`（`retail_course` 111,055 条订单）、只读角色 `retail_course_101_ro` / `retail_course_102_ro`、`远山零售 / 经营总部` 工作区、`deepseek-flash` 模型通道、PromptOps S001 快照。

## 2. P0-1 实证：来源权限复核链路异常、全量 SQL 重放放大与误报 `model_failed`

### 2.1 真实运行失败样本

| Run ID | 耗时 | Checkpoint | Version | 落库 `reason_code` | 日志异常定位 |
|---|---|---|---|---|---|
| `def1c0b2-34c2-4843-a1af-90ef17cf6c22` | 45s | 12 | 35 | `model_failed` | `stage=routing exception=ModelError reason=source_access_denied` (`source_access.py:297`) |
| `6a719f3a-b685-4f8b-b466-62e817bff607` | 36s | 12 | 32 | `model_failed` | `source_access_denied` |
| `f961fbc8-58de-4017-9966-8053fee3e253` | 52s | 14 | 42 | `model_failed` | `stage=execution exception=ModelError reason=source_access_denied` (`model_step.py:388 -> source_access.py:297`) |

### 2.2 根因分解

1. **Windows 事件循环兼容性缺陷**：`context_runtime/source_access.py:159` 在 `asyncio.to_thread()` 工作线程中调用 `asyncio.run(verify_open(...))`，`semantic/service.py:559` 调用 `asyncio.run(verify_witness(...))`；Windows 默认使用 `ProactorEventLoop`，导致 `psycopg.AsyncConnection.connect()` 稳定抛出 `psycopg.InterfaceError`。
2. **驱动/连通性异常被吞并误判为 403**：`source_access.py:90-109` (`_verified_read`) 使用 `except psycopg.Error: return False`，将 `InterfaceError`、`OperationalError` 等非权限错误静默转为 `False`（`403 source_access_denied`）；`verify_open()` 间接调用 `query_database_live()` 同样吞掉 `psycopg.Error`。
3. **全量 SQL 重放与结果指纹脆弱性**：`retail_access_refs.py:53` 仅针对 `core.*` 生成 `retail` 见证，导致 `retail_course.*` 及复杂只读 SQL 退化为 `transient -> semantic_open`。随后 `semantic/service.py:615-659` (`verify_open`) 在每次 SSE 投影、模型步与路由边界都全量重跑原始 SQL 并比对 `open_digest(result) == fingerprint`，造成严重数据库查询放大，且底层数据变更或无确定性排序时必然误拒绝。
4. **多轮 `source_refs > 64` 截断毒化**：`source_access.py:84-87` 在超过 64 条引用时重置为 `[{"kind": "transient"}]`，缺失 `epoch` 与 `capturedAt` 字段，导致 `allows()` 永久返回 `False`。
5. **错误码归类失真**：`runtime/service.py:354-359` 将 `source_access_denied` / `source_authorization_unavailable` 经由 `_model_error()` 统一降级为 `RunFailed(errorCode="model_failed")`，导致 `agent_runs.reason_code` 误记为模型失败。

## 3. P0-2 实证：运行中 `pause` / `cancel` 高频触发 `409 version_conflict`

### 3.1 实测现象

- 运行 `6a719f3a-b685-4f8b-b466-62e817bff607` 提交后仅 400ms 发起 `POST /pause`（携带初始 `expectedVersion: 1`），立即返回 `HTTP 409 version_conflict (currentVersion: 3)`。
- 实测 36–52s 的普通业务查询中，由于 `durable_service.py:370-380` 每 50ms 刷新 `ProgressSink` 并经由 `store.outbox()` 递增 `run.version += 1`，单次运行版本号高频推进至 32–42（约 1 次/秒）。

### 3.2 根因定位

- `runtime/commands.py:26-27` 对所有控制指令（`pause` / `cancel` / `resume`）统一强校验 `run.version != command.expected_version`，未区分「进度流式事件带来的版本推进」与「状态机跃迁引起的语义冲突」。
- 前端 `apps/web/src/client/durable-analysis.ts:14-59` 的 2 次重试补丁无法根治高频竞态，且直接调用 API 的客户端无兜底。
