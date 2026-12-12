---
feature: 970-runtime-stability-p0
stage: prd
status: review
created_at: 2026-12-11
updated_at: 2026-12-11
---

# Agent Runtime 来源复核与控制并发稳定性改进 — 产品需求文档

## 1. 背景与目标

### 1.1 背景

在 Compass Agent 本地端到端运行诊断中（基线快照 `lesson-23-checkpoint-20261122` / `98bda8b`），围绕普通业务分析、数据库开放 SQL 查询、多轮追问以及运行中暂停/终止等核心路径，实测定位到两个直接导致主流程中断或控制操作失效的 P0 稳定性缺陷：

1. **P0-1：来源权限复核链路异常、全量 SQL 重放放大与误报 `model_failed`**
   - 开放 SQL 查询产生 `semantic_open` 来源引用后，在跨平台（尤其 Windows）异步复核时 100% 触发数据库异步驱动异常并被静默吞为 `403 source_access_denied`，最终向用户和监控系统误报为 `model_failed`。
   - 即便在非 Windows 平台，每次模型步骤、路由检查与 SSE 增量投影都会全量重放用户原始 SQL 并校验结果集摘要，带来严重的查询放大，且底层数据更新或未显式排序时会导致合法分析与历史消息回看被误拒绝。
   - 多轮对话累积 `source_refs` 超过 64 条时，回退逻辑会生成缺少必要时效字段的 `transient` 引用，导致后续轮次持续复核失败。
2. **P0-2：运行中暂停（`pause`）与终止（`cancel`）高频触发 `409 version_conflict`**
   - 运行态每 50ms 触发的流式进度落盘会持续递增 `run.version`（单次 40s 分析可达 32–42 个版本）。
   - 控制面指令对 `pause` 与 `cancel` 强依赖与最新 `run.version` 严格相等，导致用户或调用方在点击暂停/终止时（甚至提交后 400ms 内）即遭遇 `409 version_conflict`，控制操作难以可靠收敛。

### 1.2 目标与成功指标

| 目标维度 | 基线现状 | 改进目标 |
|---|---|---|
| 核心业务分析任务成功率（含开放 SQL 与多轮追问） | 触发 `semantic_open` 的 SQL 分析在 Windows 下 0% 成功（100% 失败为 `model_failed`） | 评测集正常主路径任务成功率达到 100%，不因复核机制缺陷中断 |
| 来源复核异常分类与收敛 | 驱动/连接异常被误判为 `403 source_access_denied` 并落库为 `model_failed` | 真实权限缺失返回 `403`/权限原因码；驱动/连接不可用明确收敛为 `503 source_authorization_unavailable`；落库与展示均不误报为 `model_failed` |
| 来源复核数据库查询开销与稳定性 | 每步全量重跑用户 SQL，数据变动即误拒绝 | 复核仅验证连接有效性、归属关系与只读对象/列权限，不执行全量数据扫描，对数据行更新保持稳定 |
| 运行中 `pause` / `cancel` 控制成功率 | 提交后 400ms 即频繁触发 `409 version_conflict` | 在进度持续推进期间，`pause` / `cancel` 一次请求即成功或幂等收敛（目标冲突率 0%），且严格保留 `resume` 乐观锁与终态保护 |

### 1.3 范围与非目标

**本次范围（In Scope）**：
- 修复来源权限复核在跨平台运行环境下的异步执行稳定性与异常分类边界。
- 重构 `semantic_open` 复核机制：去除全量数据 SQL 重放与易变结果指纹比对，保留真实只读权限与连接版本校验。
- 修复多轮对话 `source_refs` 超过上限后的合并与降级逻辑，消除无效 `transient` 毒化。
- 修正来源权限与校验不可用错误在 Run 终态归因与持久化 `reason_code` 中的误报问题（不破坏既有公开 API 契约）。
- 优化运行中 `pause` / `cancel` 的版本校验与幂等收敛语义，使其不受进度刷新版本号漂移干扰，同时维持 `resume`、审批与非法状态跃迁的严格一致性校验。
- 建立覆盖正常主路径与故障/边界场景的可复现评测集，量化对比基线与修复后的稳定性指标。

**非目标（Out of Scope）**：
- 不变更数据库 Schema，不新增数据库迁移脚本。
- 不修改现有公开 HTTP API 路径与破坏性 Schema（保持 `expectedVersion` 请求字段与既有 `RunError` 枚举兼容）。
- 不处理 P1/P2 级别的非阻塞问题（如空 SSE 心跳优化、前端交互重构、Scheduler 调度策略改造、Prompt 调优等）。

---

## 2. 用户与场景

| 角色 | 核心场景 | 当前痛点 | 期望体验 |
|---|---|---|---|
| 业务分析师（Web UI 用户） | 在工作区发起业务数据查询、开放 SQL 洞察及多轮追问 | 分析执行 30–50 秒后突然失败并提示「模型调用失败」；历史对话或刷新页面后内容异常受限 | 合法权限下稳定输出完整分析结论与历史记录；无权限或数据库不可用时看到准确原因提示 |
| 业务分析师（控制操作） | 在分析耗时较长或提问有误时点击「暂停」或「终止」 | 多次点击仍提示冲突或无法及时停止 | 一次点击即可可靠进入暂停中/终止中状态，重复点击幂等无报错 |
| 平台运维 / 评测工程师 | 排查 Run 失败日志、统计故障分布、通过 API 控制运行任务 | 权限复核或驱动错误全被统计为 `model_failed`，误导排障方向；API 侧 `pause`/`cancel` 极易 409 | 落库 `reason_code` 与诊断日志准确区分模型错误、权限拒绝与权限核验不可用；API 控制稳定可预测 |

---

## 3. 功能需求

### FR-01：跨平台异步来源复核稳定性与错误边界收敛

- **描述**：来源权限复核链路（包括 `semantic_open` 与 `semantic_result` 见证复核）必须在 Linux、macOS 与 Windows 环境下均可稳定执行异步数据库核验，不得因平台默认事件循环差异导致复核崩溃。
- **异常收敛规则**：
  - 仅当明确发生权限不足、对象/列/Schema 不存在、连接绑定撤销或版本变更、租户/角色范围不匹配时，判定为来源不可访问（`403 source_access_denied` 及对应细分子原因码）。
  - 当发生数据库驱动接口错误、连接不可用、网络抖动或核验超时等基础设施异常时，必须记录告警日志并向上抛出可识别的临时不可用错误（`503 source_authorization_unavailable`），严禁静默吞并并伪装为 `403`。

### FR-02：非放大型 `semantic_open` 只读权限复核（含 RLS 行级分层守卫）

- **描述**：对开放 SQL 产生的 `semantic_open` 来源引用进行复核时，必须验证：
  1. Offer 记录存在且类型、归属 `run_id`、`session_id` 与当前 `actor_user_id` 一致；
  2. 原数据连接仍在当前工作区有效且 `revision` 未变更；
  3. 原只读 SELECT 语句仍通过只读 AST 校验，且当前只读连接角色对所涉及的 Schema、表与列仍具备 `SELECT` 权限（含数据库身份校验）；
  4. **RLS 行级权限分层校验**：若引用表均未启用行级安全（`row_security_active = false`），直接执行零行权限计划检查；若存在启用 RLS 的表（`row_security_active = true`），则必须同时校验标准 RLS 守卫策略（如 `sec.allowed` / `retail_course.allowed`）下的当前租户与区域范围（`all_regions` / `region_ids`）仍完全覆盖原查询时的 RLS 见证范围；对于未知自定义 RLS 策略或缺少 RLS 见证的历史 Offer，遵循默认拒绝（fail-closed）原则。
- **稳定性约束**：复核过程不得全量重放用户业务 SQL 或依赖结果集内容摘要（`fingerprint`）进行等价比对，确保底层业务数据实时新增/更新或 SQL 未显式排序时不会误拒绝合法结果；同时历史轮次或列表接口遇单条 `503` 权限核验不可用时须按条降级隔离，不得拖垮无关新对话。

### FR-03：多轮对话 `source_refs` 合并与安全降级

- **描述**：当单轮或多轮继承的来源引用数量增长时，系统应优先对同连接、同版本、同角色的 `metadata` 与 `retail` 引用做去重合并（合并引用表与列集合），减少无意义的引用膨胀。
- **边界保护**：当非默认条目总数仍超过上限（64 条）触发降级为 `transient` 时，必须保留当前有效的 `epoch` 与 `capturedAt` 时效元数据，确保在有效期内可正常通过同运行轮次复核，不会生成永久失效的毒化引用。

### FR-04：来源类失败原因准确归因与落库

- **描述**：当 Run 因 `source_access_denied`、`source_authorization_unavailable` 或 `context_access_changed` 失败时：
  - Run 终态错误码不得归类为 `model_failed`（使用兼容契约的 `internal_error`），且持久化至 `agent_runs.reason_code` 与诊断事件的细粒度原因码必须准确反映真实根因（如 `database_access_denied`、`source_access_denied`、`source_authorization_unavailable`、`context_access_changed`）。
  - Web 前端基于既有 `sourceAccessNotice` 映射无需修改契约即可向用户呈现准确中文提示。

### FR-05：运行中 `pause` / `cancel` 版本漂移容错与幂等收敛

- **描述**：
  - 保留既有控制接口请求结构（继续接收 `expectedVersion`）及基于 `command_id` 的请求幂等能力。
  - 当 Run 处于合法可暂停（`running`）或可终止（非终态）状态时，若客户端传入的 `expectedVersion` 满足 `1 <= expectedVersion <= run.version`，应允许执行 `pause` / `cancel`，不再因流式进度落盘引起的 `run.version` 递增而返回 `409 version_conflict`。
  - 当 Run 已经处于 `running` 且 `control_intent == "pause"`（针对 `pause`）或已经处于 `cancelling`（针对 `cancel`）时，重复下发对应控制指令应直接幂等返回当前回执，不报错且不重复制造冗余状态抖动。
  - 以下边界必须严格保持拒绝语义：
    - `expectedVersion > run.version`（超前版本号）→ 返回 `409 version_conflict`；
    - Run 已进入终态（`completed` / `failed` / `canceled` / `cleanup_unconfirmed`）→ 返回 `409 run_terminal`；
    - 非 `running` 状态发起 `pause` → 若版本落后返回 `409 version_conflict`，否则返回 `409 state_conflict`；
    - `resume` 指令及 HITL 审批/对账指令 → 继续强制要求 `expectedVersion == run.version`（严格乐观锁）。

---

## 4. 业务规则与非功能需求

### 4.1 业务规则（BR）

- **BR-01（安全不降级）**：取消全量 SQL 重放后，撤销用户/连接表级或列级 `SELECT` 权限、变更数据连接 `revision`、或跨用户读取他人 Offer，必须立即在下次复核时被拒绝（0 秒缓存滞后）。
- **BR-02（契约向后兼容）**：本次改进不修改数据库表结构，不破坏 `contracts/*.json` 与现有 Web/Agent 接口字段，不破坏 `resume` 与 HITL 的严格乐观锁保护。
- **BR-03（真实模型错误隔离）**：真正的上游模型异常（如限流、超时、模型不可用、上游 5xx）仍按原映射规则归类为 `model_rate_limited` / `model_unavailable` / `model_failed`，不受本次错误分类调整影响。
- **BR-04（评测可复现）**：评测脚本与用例清单需固化在仓库中，可在基线代码与修复后代码上执行同一套用例并产出可对比的结构化结果。

### 4.2 非功能需求（NFR）

- **NFR-01（性能与扫描边界）**：复核阶段不再全量重放用户业务 SQL。非 RLS 表通过 `WHERE false` 实现 0 业务行扫描；RLS 启用表通过「`tenant` 元数据 / `geo_area` 地理维表（仅区域受限角色）+ `WHERE false`」实现业务事实表 0 行扫描（仅在缺少 `geo_area` 维表的自定义库中才回退扫描 `order_header`），避免对数十万行事实表做全表重算。
- **NFR-02（跨平台可靠性）**：在 Windows（Python 3.12+ / psycopg3）与 Linux/macOS 下行为一致，自动化测试覆盖所有关键故障路径。
- **NFR-03（可观测性）**：驱动/连接导致的权限核验不可用需输出结构化警告日志（包含异常类型，不含敏感凭证或业务明细数据）。

---

## 5. 验收标准（AC）

| 编号 | 关联需求 | 验收条件（可测试、可判定） |
|---|---|---|
| **AC-01** | FR-01 | 在 Windows 环境下（及模拟 `ProactorEventLoop` 场景下），针对 `semantic_open` 与 `semantic_result` 的来源复核可正常连接 PostgreSQL 完成校验，不再触发 `psycopg.InterfaceError` 导致的误拒绝。 |
| **AC-02** | FR-01 | 当数据库复核抛出 `psycopg.InterfaceError` 或 `psycopg.OperationalError` 时，系统抛出 `503 source_authorization_unavailable` 而非返回 `False` / `403`；当抛出 `InsufficientPrivilege` / `UndefinedTable` / `UndefinedColumn` 时，稳定返回 `False` 并收敛为 `403`。 |
| **AC-03** | FR-02, BR-01 | 对 `retail_course.*` 执行开放 SQL 查询并完成多步骤分析及历史读取时，底层数据表行发生变更不会导致 `verify_open` 失败；同时，一旦连接 `revision` 变化、表/列 `SELECT` 权限被撤销或更换非拥有者账号，复核立即返回拒绝。 |
| **AC-04** | FR-02, NFR-01 | 复核阶段不再调用全量数据查询（0 业务行扫描），同一次 `allows()` 调用内对重复的 `semantic_open` 引用仅核验一次。 |
| **AC-05** | FR-03 | 连续记录超过 64 条同连接/同角色的 `metadata`/`retail` 引用时可正确合并去重；即使非默认引用总数超过 64 条回退为 `transient`，生成的引用包含合法 `epoch` 与 `capturedAt`，在同轮有效期内 `allows()` 返回 `True`。 |
| **AC-06** | FR-04, BR-03 | 当 Run 因 `source_access_denied` 或 `source_authorization_unavailable` 失败时，`RunFailed.errorCode` 为 `internal_error`（非 `model_failed`），且 `agent_runs.reason_code` 与诊断事件准确记录具体来源错误码；真实模型失败仍记录 `model_failed`。 |
| **AC-07** | FR-05 | Run 在运行中持续产生进度更新（`run.version` 推进至 `>= 3`）时，携带过期但合法的 `expectedVersion = 1` 发起 `pause` 或 `cancel` 均返回 `200/202` 成功；重复发起 `pause`/`cancel` 幂等收敛；同时 `expectedVersion > run.version`、终态 Run、非 `running` 态 `pause` 以及过期版本 `resume` 均按规则返回对应 `409`。 |
| **AC-08** | BR-04 | 运行包含 8 个核心/边界用例的自动化评测集（基线 vs 修复后），修复后主路径任务成功率、控制指令成功率与异常收敛率均较基线显著提升，且 `apps/agent` 的 `lint`、`typecheck` 与 `test` 全部通过。 |
