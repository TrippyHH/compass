# 第 16 课 · 受控自主执行技术方案

> Feature：988 | 有效需求来源：[PRD](../spec/PRD.md)（FR-01～FR-08、BR-01～BR-06、NFR-01～NFR-02、AC-01～AC-11） | Profile：standard | 模板：`mai-specs/_templates/TECH_DESIGN.tmpl.md` | 代码基线：`87d5b8f`（第 15 课 M1 已交付） | 状态：待评审

> Compass 项目规则：[数据所有权与 SQL 迁移管理规范](../../../docs/database-migrations.md)。本课不新增数据库表与迁移，运行状态只保存在当前 Run 内存中。

## 需求依据与验收

- 需求与 AC 唯一维护位置：[PRD](../spec/PRD.md)。本方案引用编号，不复制验收全文。
- 本课必做：`apps/agent` 同一同步 ReAct 循环中的 Todo 规划、步骤与结论独立验证、AutonomyBudget、StopPolicy、轮次/时限（含不限）/计划开关、受控 Retail 临时查数；`apps/web` 分析 Chat 的计划浮条、临时查数面板、过程摘要、用时、入参/结果预览、渐进回答与商品 SPU 结果。
- 本课不做：跨 Run 持久计划与恢复、人工审批工作流、异步 Worker、并行工具、Sandbox、系统级 Eval。M1 的无计划路径、Retail 只读范围、终止清理与 CSV 契约继续可用。
- 验收映射：AC-01～AC-08 → Agent 运行时与契约；AC-09～AC-11 → Web Chat 与 BFF；AC-08 另要求课堂材料说明范式对照、预算与停止策略。

## 1. 方案概述

### 1.1 设计目标和设计原则

在第 15 课的 `AgentExecutor` 内增加一层 `ControlledRun`，让“模型选动作、Runtime 裁决边界”在同一循环中完成。设计原则：

1. **复用 M1 内核**：Run 入口、SSE 信封、`RunControl`/`RunRegistry`、Retail 只读绑定、`ModelService`/ReliableExecutor、取消与清理都不变；M2 只增加动作类型、检查点与终态信息。
2. **模型负责规划，Runtime 负责裁决**：模型通过 `todo_write` 提交计划与状态转换，Runtime 校验版本、依赖、环和完成条件；验证失败以同 ID 观察回填，模型在同一 Run 内重查或改计划。
3. **硬约束在派发前**：步数、工具次数、Token、费用、期限都在发起模型调用或业务工具前检查；停止后不再派发。
4. **可区分**：计划版本、验证层级、预算维度和停止原因都能从事件与终态定位，课堂材料可据此复现。
5. **进程内 MVP**：计划、预算、验证结果只属于当前 Run；不新增表、不引入图引擎或 Agent SDK。

### 1.2 整体架构

```mermaid
flowchart TD
    Chat["Chat 问题 + 本次约束"] --> API["POST /v1/analysis/runs"]
    API --> Registry["RunRegistry / RunControl"]
    API --> Exec["AgentExecutor.run"]
    Exec --> Loop["同一 ReAct 循环 · 轮次可配/不限"]
    Loop --> Dispatch{"工具分发"}
    Dispatch -->|todo_write| Plan["ControlledRun.plan · 版本/依赖/环"]
    Dispatch -->|retail_sales / retail_catalog / retail_sql| Budget["AutonomyBudget 派发前准入"]
    Budget --> Retail["只读 Retail 连接 · 结果登记"]
    Dispatch -->|submit_analysis| Verify["Verifier · 规则/Schema/工具结果"]
    Plan --> Loop
    Verify -->|通过| Commit["RunControl.commit"]
    Verify -->|失败| Loop
    Retail --> Stop["StopPolicy · 失败/重复/无进展/期限"]
    Stop -->|继续| Loop
    Stop -->|停止| Commit
    Loop -->|普通回答| Publish{"发布条件"}
    Publish -->|通过| Commit
    Publish -->|含待验证金额| Loop
```

新增模块全部位于 `apps/agent/src/compass_agent/runtime/`；Web 侧只消费新增事件与终态字段。

### 1.3 关键决策与 Review 索引

| 决策 | 推荐及理由 | 代价与备选 | 待判断事项/确认状态 | 详情 |
| ---- | ---------- | ---------- | ------------------- | ---- |
| 计划协议放在 `todo_write` 一个工具内，用 `action` 区分 replace/select/complete/skip | 模型只需理解一个工具；版本号统一做乐观并发；观察结果总带当前计划 | 参数略多；备选是多工具，模型更易选错 | 待评审 | §2.1、§2.3.1 |
| 目标完成由 Runtime 规则+Schema+工具结果验证，不引入 LLM 评审 | 与 AC-03 的“验证层级”一致，可复现、可测试、无额外模型成本 | 无法判断叙述质量；留给课堂提示词与人工 | 待评审 | §2.3.2 |
| 关键结论走 `submit_analysis` 的声明式 `claims`，Runtime 对照查询结果逐条核对金额和排名 | 可机械核对，失败可回填具体层级；比自由文本核对可靠 | 模型需要学会生成 claims；提示词承担教学 | 待评审 | §2.3.2 |
| 预算采用“派发前预留、回执后结算”，未知用量保留预留 | 满足 AC-05 的缺失用量准入规则，防止未知用量绕过 Token/费用上限 | 预留估算会略保守；可配置每千 Token 单价为 0 关闭费用限制 | 待评审 | §2.3.3 |
| 停止原因使用固定枚举写入 `RunFailed.stop_reason` / `RunHandoff.reason`，预算耗尽按维度拆分错误码 | 页面和测试可区分超时、连续失败、重复调用、无进展与四类预算 | 终态字段增加，Web 需同步 | 待评审 | §2.1.4、§2.3.4 |
| 计划浮条绝对定位在输入框上方，展开用浮层 | 展开不推挤消息区和输入框，满足 AC-09 的稳定要求 | 需要焦点管理与 Escape 关闭 | 待评审 | §2.3.7 |
| 临时查数同时提供 HTTP 端点与模型工具，共用 `AdhocQueryService` | UI 与模型走同一只读执行与限额；避免两套 SQL 防护 | 模型可直接查数，提示词需约束用途 | 待评审 | §2.3.5、§2.3.6 |

## 2. 详细设计方案

### 2.1 核心结构设计

#### 2.1.1 数据结构设计

**不涉及数据库变化**：计划、预算、验证与停止状态只存在 `ControlledRun` 与 `RunControl` 的生命周期内；终态随 SSE 返回，不做持久化。第 19 课再接入持久恢复。

**ExecutionPlan（新增 `runtime/plan.py`）**

```python
TodoStatus = Literal["pending", "in_progress", "completed", "skipped", "failed"]

@dataclass(slots=True)
class TodoItem:
    id: str                 # ^[A-Za-z][A-Za-z0-9_-]{0,31}$，Run 内稳定
    title: str              # 1..200 字
    depends_on: tuple[str, ...]
    status: TodoStatus = "pending"
    reason: str | None = None      # 跳过/失败原因
    selected_step: int | None = None
    completed_step: int | None = None

@dataclass(slots=True)
class ExecutionPlan:
    version: int = 0
    items: tuple[TodoItem, ...] = ()
    active_id: str | None = None
    history: list[PlanSnapshot]      # 最近 8 个已接受版本，供课堂对照
```

不变量：

- 版本 0 表示尚未接受任何计划；每次被接受的 replace/select/complete/skip 都令 `version += 1`。
- 事项 ID 唯一；`depends_on` 只能指向同一版本中存在的其他事项；依赖图无自环与环。
- `completed/skipped` 是终态；replace 时同 ID 的终态保持，其他事项重置为 `pending`（除非本次仍被选中）。
- 同一时刻最多一个 `in_progress`；脱离计划的业务调用允许存在，但不归属任何事项（M1 直接行动路径）。
- 被拒绝的更新不改变 `version`、事项与 `active_id`，只返回错误观察。

**AutonomyBudget（新增 `runtime/budget.py`）**

```python
@dataclass(frozen=True, slots=True)
class BudgetLimits:
    max_steps: int | None = 20   # None = 不限制轮次
    max_tool_calls: int = 40
    max_tokens: int = 160_000
    max_cost_micros: int = 500_000
    micros_per_1k_tokens: int = 0
    default_max_tokens: int = 4096

@dataclass(slots=True)
class BudgetReservation:
    tokens: int
    cost_micros: int

class AutonomyBudget:
    steps_used: int
    tool_calls_used: int
    tokens_used: int
    cost_micros_used: int
    unknown_usage_calls: int
    def admit_step(self) -> None: ...        # step_budget_exhausted
    def admit_tool(self) -> None: ...        # tool_budget_exhausted
    def reserve_model(self, input_bytes: int) -> BudgetReservation: ...  # token/cost
    def settle_model(self, reservation, usage: ModelUsage | None) -> None
    def snapshot(self) -> BudgetView: ...
```

**Verifier（新增 `runtime/verifier.py`）**

```python
@dataclass(frozen=True, slots=True)
class VerificationResult:
    target: Literal["step", "conclusion"]
    status: Literal["ok", "failed"]
    layer: Literal["rule", "schema", "tool_result"] | None
    reason: str = ""
    reason_code: str | None = None
    claims: tuple[VerifiedClaim, ...] = ()

@dataclass(frozen=True, slots=True)
class Claim:
    kind: Literal["total_amount", "channel_amount", "product_amount", "channel_ranking", "product_ranking"]
    amount_cent: int | None
    channel_code: str | None
    ranking: tuple[str, ...] | None
    period: DateRange
```

**StopPolicy（新增 `runtime/stop_policy.py`）**

```python
@dataclass(frozen=True, slots=True)
class StopConfig:
    max_consecutive_failures: int = 3
    max_identical_calls: int = 2
    max_steps_without_progress: int = 3
    handoff_on: frozenset[str] = frozenset({"evidence_conflict"})

@dataclass(frozen=True, slots=True)
class StopDecision:
    reason: Literal["consecutive_failures", "repeated_call", "no_progress", "manual_review", "execution_timeout"]
    message: str
```

**SSE / 终态契约（修改 `schemas.py`）**

新增事件：

| 事件 | 字段 | 触发 |
| --- | --- | --- |
| `plan.updated` | `accepted: bool`、`plan: PlanView|None`、`message`、`version` | 每次 `todo_write` 被接受或拒绝 |
| `verification.finished` | `target`、`status`、`layer`、`tool_call_id`、`reason` | 事项完成申请与 `submit_analysis` 校验结束 |
| `budget.updated` | `budget: BudgetView` | 每个模型 Step 结算后、拒绝派发时 |

既有事件扩展（向后兼容，均为可选字段）：

- `tool.started.arguments`：经过长度与敏感字段过滤的入参预览（≤2 KiB）。
- `tool.finished.preview`：结果预览（≤1 KiB），用于卡片展开。
- `run.started.plan_mode/max_steps/timeout_seconds`。

终态扩展：

```python
class PlanView(StrictModel):
    version: int
    active_id: str | None
    items: list[PlanItemView]   # id/title/status/depends_on/reason
    total: int
    completed: int

class BudgetView(StrictModel):
    steps_limit: int; steps_used: int
    tool_calls_limit: int; tool_calls_used: int
    tokens_limit: int; tokens_used: int
    cost_micros_limit: int; cost_micros_used: int
    unknown_usage_calls: int

class ProductRow(StrictModel):
    spu_code: str; name: str; channel_code: str
    paid_cent: int; compare_paid_cent: int | None; delta_cent: int | None

class RunCompleted(StrictModel):
    status: Literal["completed"]
    final_answer: str
    file: AnalysisFile
    plan: PlanView | None = None
    budget: BudgetView
    products: list[ProductRow] = []
    verified: list[VerifiedClaimView] = []

class RunFailed(StrictModel):
    status: Literal["failed"]
    error_code: str
    message: str
    stop_reason: str | None = None
    plan: PlanView | None = None
    budget: BudgetView

class RunHandoff(StrictModel):
    status: Literal["handoff"]
    reason: Literal["manual_review"]  # 扩展时保持枚举
    message: str
    plan: PlanView | None
    budget: BudgetView
    verified_steps: list[VerifiedStepView]
    partial_answer: str | None
```

`RunResult` 联合类型与 `AnalysisCancelAlreadyTerminal.terminal_status` 增加 `handoff`；`RunPacket.seq` 与 `RunStepStarted.index` 取消固定上限，以支持不限轮次。


#### 2.1.2 数据流设计

1. `start_run` 校验并入参约束 `plan/maxSteps/timeoutSeconds`；`maxSteps`/`timeoutSeconds` 为 `null` 时表示不限，否则使用正整数。`RunControl` 期限为空即不限总期限；注册 Run 后启动同一生产任务。
2. 执行器组装首轮消息（计划提示词、约束、可用工具），路由与能力判定沿用 M1。工具集合从 1 个扩展为 5 个，仅在 Retail 绑定且工具能力 supported 时挂载。
3. 每步：`budget.admit_step()` → 模型调用（`reserve_model` 预留 → 结算）→ 分支：
   - `todo_write`：`ExecutionPlan.apply(...)`，接受则发 `plan.updated` 与观察，拒绝则同版本 + 错误观察；计划结构性变化才计入进展。`replace` 省略 completed/skipped 事项时按 `plan_item_locked` 拒绝。
   - 业务工具：`budget.admit_tool()` → 计划前置检查（required 且无计划、依赖未满足不派发）→ Retail 查询/临时 SQL → 登记 `RetailQueryResult` 与工具签名 → `StopPolicy.record_tool`。
   - `submit_analysis`：`Verifier.verify_conclusion` → 通过则提交 `RunCompleted`；失败则观察 + `verification.finished`，可继续。
   - 普通文本：`Verifier.verify_plain_answer`；含金额或百分比且本 Run 有 Retail 结果时拒绝发布并把原因注入下一轮；否则提交 `RunCompleted`。
4. 每个派发点之前检查 `RunControl.ensure()` 与 `StopPolicy`；失败按明确错误码提交终态，保留计划快照与预算。
5. `RunControl.commit` 仍是唯一终态写者：停止/清理/超期优先于候选成功结果。

失败路径：

- 模型调用异常/超时：沿用 M1 错误码；新增 `execution_timeout`。
- 预算维度不足：`step_budget_exhausted`、`tool_budget_exhausted`、`token_budget_exhausted`、`cost_budget_exhausted`，不再派发。
- 连续失败/重复调用/无进展：`consecutive_failures`、`repeated_call`、`no_progress`。
- 证据冲突命中人工条件：`RunHandoff`，不再派发。

#### 2.1.3 接口设计

**模型工具（5 个；JSON Schema 随 `GenerateInput.tools` 下发）**

1. `retail_sales`：沿用 M1 参数（dimension/period/compareTo/channelCode）。
2. `todo_write`：
```json
{
  "type": "object",
  "properties": {
    "action": {"type": "string", "enum": ["replace", "select", "complete", "skip"]},
    "expectedVersion": {"type": "integer", "minimum": 0, "maximum": 100},
    "items": {"type": "array", "maxItems": 12, "items": {
      "type": "object",
      "properties": {
        "id": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,31}$"},
        "title": {"type": "string", "minLength": 1, "maxLength": 200},
        "dependsOn": {"type": "array", "maxItems": 8, "items": {"type": "string"}}
      },
      "required": ["id", "title"], "additionalProperties": false
    }},
    "todoId": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,31}$"},
    "reason": {"type": "string", "maxLength": 400}
  },
  "required": ["action", "expectedVersion"],
  "additionalProperties": false
}
```
3. `submit_analysis`：
```json
{
  "type": "object",
  "properties": {
    "conclusion": {"type": "string", "minLength": 1, "maxLength": 8000},
    "claims": {"type": "array", "maxItems": 12, "items": {
      "type": "object",
      "properties": {
        "kind": {"type": "string", "enum": ["total_amount", "channel_amount", "product_amount", "channel_ranking", "product_ranking"]},
        "amountCent": {"type": "integer", "minimum": 0},
        "channelCode": {"type": "string", "pattern": "^[A-Z0-9_]{1,24}$"},
        "ranking": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "period": {"type": "object", "properties": {
          "start": {"type": "string"}, "end": {"type": "string"}
        }, "required": ["start", "end"], "additionalProperties": false}
      },
      "required": ["kind", "period"], "additionalProperties": false
    }},
    "sourceQueryIds": {"type": "array", "minItems": 1, "maxItems": 8, "items": {"type": "string"}}
  },
  "required": ["conclusion", "claims", "sourceQueryIds"],
  "additionalProperties": false
}
```
4. `retail_catalog`：无参数，返回授权 schema 的表与字段。
5. `retail_sql`：`{"sql": "SELECT ...", "maxRows": 1..50}`；只允许单条 SELECT/WITH。

**HTTP（`run_api.py`）**

| 方法与路径 | 入参 | 输出 | 权限/限制 |
| --- | --- | --- | --- |
| `POST /v1/analysis/runs` | 既有字段 + `constraints` | SSE（新增事件） | 沿用 `tenant_chat` |
| `POST /v1/analysis/runs/{id}/cancel` | 无 | ack（terminal_status 增加 handoff） | 沿用所有者校验 |
| `GET /v1/analysis/retail/catalog` | 无 | `RetailCatalog` | 精确绑定租户/空间；未绑定 409 |
| `POST /v1/analysis/retail/query` | `{sql}` | `AdhocQueryResponse` | 单条 SELECT、50 行、4 KiB、5 秒 |

BFF 新增：

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/web/v1/analysis/retail/catalog?tenantId&workspaceId` | 鉴权后转发，no-store |
| `POST /api/web/v1/analysis/retail/query` | 鉴权后转发；入参用 Zod 限制长度 |

**Web 组件接口**

- `AnalysisPlanBar({ plan, phase })`：只读计划快照；进度环、第 N/M 步、当前事项；hover/click/Escape 展开；完成态短暂显示。
- `AnalysisAdhocPanel({ scope, onClose })`：拉取 catalog、编辑 SQL、执行并展示列与行。
- `AnalysisRunTurn` 增加入参/结果预览、用时、渐进回答、商品表。

### 2.2 配置变更

| 配置项 | 当前用途与来源 | 默认值/缺失行为 | 生效时机 |
| --- | --- | --- | --- |
| `compass_autonomy_max_tool_calls` | 业务工具与临时 SQL 次数上限 | `40` | 启动 |
| `compass_autonomy_token_budget` | Run Token 上限 | `160000` | 启动 |
| `compass_autonomy_cost_budget_micros` | Run 费用上限（微美元） | `500000` | 启动 |
| `compass_autonomy_micros_per_1k_tokens` | 费用估算单价；0 表示不启用费用限制 | `0` | 启动 |
| `compass_autonomy_execution_timeout_s` | 单次模型/工具执行超时 | `45` | 启动 |
| `compass_autonomy_handoff_on` | 触发人工移交的验证原因，逗号分隔 | `evidence_conflict` | 启动 |
| `compass_adhoc_max_rows` / `compass_adhoc_max_bytes` | 临时查数结果上限 | `50` / `4096` | 启动 |

沿用 `COMPASS_RETAIL_RUN_SCOPE` 与 `COMPASS_RETAIL_RUN_READONLY_DSN` 作为唯一绑定与只读身份；缺失时工具不挂载、临时查数返回 409。


### 2.3 分模块详细设计

#### 2.3.1 计划状态（`runtime/plan.py`）

`ExecutionPlan.apply(action, expected_version, items, todo_id, reason, step_index)` 是纯函数式状态转换，返回 `(plan, PlanOutcome)`，失败不改原对象：

```python
def apply(self, request: TodoRequest, *, step: int) -> tuple[ExecutionPlan, PlanOutcome]:
    if request.expected_version != self.version:
        return self, PlanOutcome.rejected("plan_version_conflict", "计划已被更新，请读取当前版本后重试。")
    if request.action == "replace":
        return self._replace(request, step)
    item = self._find(request.todo_id)
    if item is None:
        return self, PlanOutcome.rejected("unknown_todo", "计划中没有该事项。")
    if request.action == "select":
        unmet = [dep for dep in item.depends_on if self._status(dep) not in {"completed", "skipped"}]
        if unmet:
            return self, PlanOutcome.rejected("dependency_unmet", f"{item.id} 依赖未完成：{', '.join(unmet)}。")
        if item.status in {"completed", "skipped"}:
            return self, PlanOutcome.rejected("todo_terminal", "已完成或跳过的事项不能再次选择。")
        ...
```

依赖校验：`_replace` 先检查 ID 唯一、依赖存在、无自环，再用三色 DFS 检环；环返回 `plan_cycle`。`complete` 由 `ControlledRun` 先调用 `Verifier.verify_step`，只有通过才写入 `completed`；`skip` 要求非空 `reason` 且依赖满足。

计划修订影响：`replace` 保留同 ID 的 `completed/skipped/reason`；若提交的 items 省略任何 completed/skipped 事项，返回 `plan_item_locked` 并保留原计划（已完成记录不可通过删改丢失）。被移除的进行中事项不产生终态记录，历史快照保留在 `history`（最多 8 个）。

#### 2.3.2 独立验证（`runtime/verifier.py`）

`verify_step`：

1. 规则层：事项必须处于 `in_progress` 且是当前 `active_id`；否则 `layer=rule`。
2. 工具结果层：该事项选中后至少有一条成功（`status=ok`；`empty` 仅在理由中标注）的 `retail_sales/retail_catalog/retail_sql` 结果；中途建立计划时可复用本 Run 已有的成功观察（`run_has_results`），否则 `layer=tool_result`。
3. Schema 层：`submit_analysis` 的 claims 结构校验由 Pydantic 完成；不合法返回 `layer=schema`。

`verify_conclusion(raw_arguments, results)`：

```python
def verify_conclusion(self, arguments: dict, results: dict[str, RetailQueryResult]) -> VerificationResult:
    try:
        payload = SubmitAnalysisPayload.model_validate(arguments)
    except ValidationError:
        return failed("schema", "结论或 claims 结构不符合协议。")
    sources = [results.get(query_id) for query_id in payload.source_query_ids]
    if any(source is None or source.status == "error" for source in sources):
        return failed("rule", "来源查询不存在或未成功，不能作为结论依据。")
    for claim in payload.claims:
        matched = [source for source in sources if same_period(source, claim.period)]
        if not matched:
            return failed("rule", f"没有与 {claim.period} 匹配的来源查询。")
        # 金额/排名逐条对照；不一致返回 tool_result 并指出期望值与实际值。
    if conflict := _conflicting_totals(sources):  # 仅同维度、同时窗、同渠道
        return failed("tool_result", "不同来源对同一指标给出不一致金额。", reason_code="evidence_conflict")
    return ok(claims)
```

`_conflicting_totals` 只在“维度相同、时窗相同”的两个来源之间比较：channel 对 channel 比较总额；product 对 product 先要求 `channel_code` 相同，再按 SPU 比较 `paid_cent`。渠道汇总与商品汇总的总额天然不同，不构成冲突。

普通回答发布条件 `verify_plain_answer(text, has_results)`：本 Run 有成功 Retail 结果且正文出现金额（`\d[\d,]*\.\d{2}\s*元`）或百分比（`\d+(\.\d+)?%`）时拒绝，原因 `verification_required`；否则通过。提示词要求引用数字时使用 `submit_analysis`，因此该规则主要拦截绕过路径。

#### 2.3.3 预算（`runtime/budget.py`）

- 步数在每次模型 Step 前 +1；工具次数在实际执行（含 `retail_sql`）前 +1；被拒绝的未知工具、参数校验失败和计划拒绝不计工具次数。
- 模型调用前按 `max(1024, input_bytes // 2) + default_max_tokens` 预留 Token（UTF-8 中文按 2 字节/Token 保守估算）；费用按 `reserved_tokens * micros_per_1k_tokens / 1000` 预留。回执使用逻辑调用聚合的 `response.usage`（跨 Attempt 已聚合，避免重复计量）；缺失用量保留预留并 `unknown_usage_calls += 1`。
- 准入检查顺序：步数 → 工具 → Token → 费用；触发的维度写入错误码与 `stop_reason`。
- `budget.updated` 每个 Step 结算后发一次；拒绝派发时再发一次当前快照。

#### 2.3.4 停止策略（`runtime/stop_policy.py`）

| 条件 | 触发 | 结果 |
| --- | --- | --- |
| 连续失败 | 连续 3 次工具失败（error）或完成申请被拒 | `failed/consecutive_failures` |
| 重复调用 | 同一工具 + 规范化参数第 3 次出现（在派发前） | `failed/repeated_call` |
| 无进展 | 连续 3 个 Step 没有工具成功、计划结构变化或验证通过 | `failed/no_progress`；仅改写标题/顺序不算进展 |
| 执行超时 | 单次模型/工具执行超过 `execution_timeout_s` | `failed/execution_timeout` |
| 期限 | `RunControl` 到期 | `failed/run_timeout` |
| 人工移交 | 验证失败原因命中 `handoff_on`（默认 `evidence_conflict`） | `handoff/manual_review` |

停止后执行器立即提交终态；后续不再调用模型或工具。计划与预算快照随终态返回。

#### 2.3.5 受控 Retail 临时查数（`runtime/adhoc.py`）

`AdhocQueryService` 复用 `RetailService` 的绑定、DSN 与取消辅助：

- `catalog()`：查询 `information_schema.tables/columns`（仅绑定 schema），最多 40 张表、每表 80 列、总输出 8 KiB；表名与字段名按服务端返回展示。
- `query(sql)`：`_validate_sql` 拒绝非 `SELECT/WITH`、包含 `;`（尾随除外）、注释分隔的额外语句、`into`/`insert/update/delete/drop/alter/create/grant/truncate/copy/call/do/set/reset/vacuum/analyze/merge`、`pg_` 前缀函数；连接阶段设置只读事务、`statement_timeout 5s`、`idle_in_transaction_session_timeout 8s`，核对 `session_user` 与只读状态，`fetchmany(max_rows + 1)` 检测截断；列数 ≤32，单值 ≤200 字，序列化 ≤4 KiB。
- 取消沿用 `cancel_safe`；失败返回类型化错误，不把数据库细节回传浏览器（`query_failed` / `invalid_sql` / `result_limit`）。

#### 2.3.6 执行器与 Run API（`runtime/executor.py`、`runtime/controlled_run.py`、`run_api.py`）

```python
class ControlledRun:
    def __init__(self, *, definition, budget, stop_policy, plan, verifier, emit):
        ...
    async def handle_todo(self, call: ToolCall, step: Step) -> ToolResult: ...
    async def handle_submit(self, call: ToolCall, step: Step) -> ToolResult | RunCompleted: ...
    def check_business(self, call: ToolCall) -> str | None:   # plan_required / stop
        ...
```

执行器循环只保留编排：

```python
while True:
    control.ensure()
    stop = self.stop_policy.before_step()
    if stop: return self.controlled.fail(stop)
    self.budget.admit_step()   # max_steps=None 时不限制；仍受工具/Token/费用/停止约束
    ...
    response = await control.perform(invoke, timeout=self.execution_timeout)
    self.budget.settle_model(reservation, response.usage)
    await emit(BudgetUpdated(budget=self.budget.snapshot()))
    ...
```

工具循环内按工具名分派；`todo_write`/`submit_analysis` 不占业务工具次数，`retail_sales/retail_catalog/retail_sql` 在 `admit_tool` 后执行。

`run_api.py`：

- `constraints` 进入 `RunCommand`；`RunControl(deadline_seconds=constraints.timeout_seconds)`，`null` 表示不限总期限（单次执行仍有 45 秒超时）。
- `RunControl.perform(factory, timeout=...)` 增加显式执行超时：超时先取消内部任务并消费其取消异常，再抛出 `ExecutionTimeout`；该路径不写 `stop_reason`，执行器提交 `RunFailed(error_code="execution_timeout")`。用户取消仍走原 `request_stop` 路径。
- 新端点复用 `tenant_chat` 与 `RetailService.binding_for`；未绑定返回 `retail_unavailable`（409）。
- `AnalysisCancelAlreadyTerminal.terminal_status` 增加 `handoff`。

#### 2.3.7 Web Chat

- `RunTurnState` 增加 `plan`、`budget`、`products`、`verified`、`startedAt`、`finishedAt`、`previewByTool`；新增 `handoff` 阶段与文案。
- `applyRunEvent` 处理 `plan.updated`（覆盖快照）、`verification.finished`（记录最近验证）、`budget.updated`（保存快照），终态时冻结时间。
- `AnalysisPlanBar` 用 `plan.items` 计算进度环（completed / total）与当前事项；hover/focus 打开浮层，click 切换，Escape 关闭；浮层 `position: absolute` 不改变布局。完成态保留 2 秒后隐藏；失败、取消、断流、新 Run 或 `scope` 变化立即清除。
- 临时查数入口放在 Chat 标题区；面板懒加载 catalog，SQL 为空时禁用；结果表用 `rows/columns` 渲染，标注行数、截断和来源 schema。
- `AnalysisRunTurn`：过程标题显示用时；工具卡展开显示 `arguments` 与 `preview`；商品表显示品名 + SPU 编码；回答按字符渐进呈现，`prefers-reduced-motion` 时直接完整显示。

### 2.4 供评审的代码设计（for review check）

**计划版本与依赖（`runtime/plan.py`，拟新增）**

```python
class ExecutionPlan:
    def __init__(self) -> None:
        self.version = 0
        self.items: tuple[TodoItem, ...] = ()
        self.active_id: str | None = None
        self._history: list[PlanSnapshot] = []

    def apply(self, request: TodoRequest, *, step: int) -> tuple["ExecutionPlan", PlanOutcome]:
        if request.expected_version != self.version:
            return self, PlanOutcome.rejected("plan_version_conflict", "计划版本不一致，请重试。")
        if request.action == "replace":
            return self._replace(request.items, step)
        target = next((item for item in self.items if item.id == request.todo_id), None)
        if target is None:
            return self, PlanOutcome.rejected("unknown_todo", "计划中没有该事项。")
        unmet = [dep for dep in target.depends_on if self.status_of(dep) not in {"completed", "skipped"}]
        if unmet and request.action == "select":
            return self, PlanOutcome.rejected("dependency_unmet", f"{target.id} 依赖未完成：{', '.join(unmet)}。")
        # complete 的验证在 ControlledRun；此处只做状态与版本转换。
        return self._transition(target, request, step)
```

审查问题：replace 保留终态是否会让模型通过删除再新增绕开“已完成不可改”；当前规则按 ID 保留，新 ID 视为新事项，是否需要在观察中提示变更成本。

**预算准入与结算（`runtime/budget.py`，拟新增）**

```python
def reserve_model(self, input_bytes: int) -> BudgetReservation:
    estimate = max(1024, input_bytes // 2) + self.limits.default_max_tokens
    if self.tokens_used + self._reserved_tokens + estimate > self.limits.max_tokens:
        raise BudgetExhausted("token_budget_exhausted", "token")
    cost = estimate * self.limits.micros_per_1k_tokens // 1000
    if self.limits.micros_per_1k_tokens and (
        self.cost_micros_used + self._reserved_cost + cost > self.limits.max_cost_micros
    ):
        raise BudgetExhausted("cost_budget_exhausted", "cost")
    ...
    return BudgetReservation(tokens=estimate, cost_micros=cost)

def settle_model(self, reservation, usage) -> None:
    self._reserved_tokens -= reservation.tokens
    self._reserved_cost -= reservation.cost_micros
    if usage is None or usage.input_tokens is None or usage.output_tokens is None:
        self.tokens_used += reservation.tokens
        self.cost_micros_used += reservation.cost_micros
        self.unknown_usage_calls += 1
        return
    actual = usage.input_tokens + usage.output_tokens + (usage.reasoning_tokens or 0)
    self.tokens_used += actual
    self.cost_micros_used += actual * self.limits.micros_per_1k_tokens // 1000
```

审查问题：按 2 字节/Token 的估算偏保守；是否会对 160k 预算下 20 轮 × 4k 输出造成误拒（估算 20×~9k ≈ 180k，可能接近上限）。评审要求边界用例覆盖中文长输入，必要时由课堂调低轮次或调高预算。

**结论核对（`runtime/verifier.py`，拟新增）**

```python
def verify_conclusion(self, arguments: dict, results: dict[str, RetailQueryResult]) -> VerificationResult:
    payload = SubmitAnalysisPayload.model_validate(arguments)   # ValidationError -> schema
    sources = [results.get(qid) for qid in payload.source_query_ids]
    if any(source is None or source.status == "error" for source in sources):
        return VerificationResult.failed("conclusion", "rule", "来源查询不存在或未成功。")
    for claim in payload.claims:
        candidates = [source for source in sources if source.period == claim.period]
        outcome = _check_claim(claim, candidates)
        if outcome is not None:
            return VerificationResult.failed("conclusion", "tool_result", outcome)
    return VerificationResult.ok("conclusion", claims=tuple(...))
```

审查问题：只接受与查询时窗完全一致的声明，模型必须复制时窗；提示词与观察里都会回显时窗，是否需要容忍 ±0 天（当前不容忍）。

**计划浮条的布局与状态（`apps/web/src/components/analysis-plan-bar.tsx`，拟新增）**

```tsx
export function AnalysisPlanBar({ plan, phase }: { plan: PlanView; phase: RunPhase }) {
  const [open, setOpen] = useState(false);
  const [hovered, setHovered] = useState(false);
  const active = plan.items.find((item) => item.status === "in_progress");
  const expanded = open || hovered;
  return (
    <div className="plan-dock" data-phase={phase}>
      <button aria-expanded={expanded} onClick={() => setOpen((value) => !value)}
        onMouseEnter={() => setHovered(true)} onMouseLeave={() => setHovered(false)}
        onKeyDown={(event) => event.key === "Escape" && setOpen(false)}>
        <Ring completed={plan.completed} total={plan.total} />
        <span>第 {plan.completed + 1} / {plan.total} 步</span>
        <strong>{active?.title ?? "计划已全部完成"}</strong>
      </button>
      {expanded && <ol className="plan-popover">{plan.items.map((item) => <li key={item.id} data-status={item.status}>{item.title}</li>)}</ol>}
    </div>
  );
}
```

审查问题：hover 打开会让键盘/触屏用户也看到浮层，是否需要在触屏禁用 hover；当前点击始终可切换。

## 3. 风险评估

| 风险与触发条件 | 影响 | 缓解措施 | 验证方式 |
| --- | --- | --- | --- |
| 模型不按协议调用 `todo_write`/`submit_analysis` | 计划或结论路径不可用 | 提示词给出示例与约束；普通回答仍有发布条件；错误以观察回填 | 受控模型脚本覆盖正反例；真实模型联调待环境 |
| 不限轮次导致 SSE 事件增长 | 进度丢失或帧被拒 | 队列 512、`seq` 不设固定上限；队列满时丢弃普通展示事件，计划/验证/终态另行保证；Token、工具与停止策略收口 | 不限轮次端点测试与长时间压测 |
| 预算预留估算过保守导致合法任务被拒 | 用户体验下降 | 2 字节/Token + 4k 输出；预算默认 160k；课堂可调 | 边界用例与超 20 轮样例 |
| 临时 SQL 绕过只读限制 | 数据泄露或写操作 | 单条 SELECT/WITH 白名单、拒绝分号与关键字、只读事务、受限角色与 RLS、行/字节上限 | 单元测试覆盖写操作、多语句、注释绕过；真实库待环境 |
| 计划浮条遮挡消息或输入框 | 可读性/可用性 | 绝对定位在输入框上方，浮层不参与布局；窄屏限高可滚动 | 浏览器检查 1440/375 像素 |
| 新增终态 handoff 破坏旧 Web/BFF | 旧页面无法处理 | 同一版本内追加字段与事件；BFF 契约同步校验；旧字段保留 | Web 契约测试与端到端联调 |
| 真实模型/发布库不可用 | 部分 AC 无法当前验证 | 受控脚本 + 独立 Retail 测试库覆盖协议与 SQL；发布库项保留待验 | 记录未验证项，不降低 AC |

## 4. 兼容性考量

| 端与版本/协议组合 | 是否兼容及依据 | breaking change / 旧端行为 | 是否需配套发版与上线顺序 |
| --- | --- | --- | --- |
| Agent ↔ BFF（`compass.run` v1） | 兼容：新增事件与可选字段；旧字段语义不变 | 旧 BFF 不认识新事件会校验失败，因此 Web 与 Agent 必须同批发布 | 同批部署；先 Agent 后 Web 时旧页面可能拒绝新事件 |
| Web 页面（同一构建） | 兼容：`analysis-run-contracts` 同步新增事件与终态 | 无独立版本协商 | 同批发布 |
| 工具协议 | 新增 4 个工具名；`retail_sales` 参数不变 | 旧模型仍可只调用 `retail_sales`，M1 路径保留 | 无需迁移 |
| 配置 | 新增可选环境变量，均有默认值 | 未设置时按默认预算与 45 秒执行超时 | 部署可增量设置 |

无数据库迁移、无旧数据回填。M1 的无计划样例继续通过同一入口执行（AC-01）。

## 5. 任务分解

| 任务 | 关联模块/决策 | 变更文件（新增/修改/删除） | 前置依赖 | 交付物与验收条件 |
| ---- | ------------- | -------------------------- | -------- | ---------------- |
| T1 契约 | schemas、契约导出 | `schemas.py`、`scripts/export-contracts.py`、`scripts/contracts.mjs`、`contracts/*`、`apps/web/src/generated/*` | 无 | 新事件/终态/约束可生成且无漂移 |
| T2 计划与验证 | plan、verifier | `runtime/plan.py`、`runtime/verifier.py`（新增） | T1 | AC-02/03/04 单元用例 |
| T3 预算与停止 | budget、stop_policy | `runtime/budget.py`、`runtime/stop_policy.py`（新增）、`settings.py` | T1 | AC-05/06/07 单元用例 |
| T4 受控执行 | controlled_run、executor、context | `runtime/controlled_run.py`、`runtime/executor.py`、`runtime/context.py` | T2、T3 | AC-01～AC-07 集成用例 |
| T5 临时查数 | adhoc、retail、run_api | `runtime/adhoc.py`（新增）、`runtime/retail.py`、`run_api.py` | T1 | AC-10 端点与 SQL 防护用例 |
| T6 Web 契约与状态机 | contracts、client | `apps/web/src/contracts/analysis-run.ts`、`client/analysis-run.ts`、BFF 路由 | T1 | 事件归并、handoff、临时查数链路测试 |
| T7 Web Chat | composer、run turn、plan bar、adhoc | `analysis-plan-bar.tsx`、`analysis-adhoc.tsx`（新增）、`analysis-composer.tsx`、`analysis-run-turn.tsx`、`globals.css` | T6 | AC-09/10/11 浏览器检查 |
| T8 文档与验收 | README、ADR、课堂说明 | `docs/adr/0003-*.md`、`docs/lesson-16-*.md`、`apps/agent/README.md`、`.env.example` | T4、T5 | 课堂复现说明与验证记录 |

> 设计示意代码只用于评审，不代表已实现或测试通过；实施后以代码、测试与运行证据为准。

## 6. 实施期设计调整

以下调整在实现与测试中确认，均保持需求与 AC 不变：

1. **连续失败口径**：只有实际工具执行失败（`query_failed`、`result_limit`、`identity_rejected`、`tool_unavailable`）和验证拒绝计入连续失败；参数、权限、计划版本与依赖拒绝不计入，交由无进展规则兜底。这样 AC-02 的“依赖未满足后继续修正”不会被误停，同时 AC-06 的连续执行失败仍可区分。
2. **工具次数口径**：业务工具在参数/绑定/计划前置校验通过后才 `admit_tool`，与“按实际执行计入”一致；未知工具与参数拒绝不占次数。
3. **步骤完成复用观察**：中途建立计划时，事项完成可复用计划建立前的成功查询结果；不要求重新查询，避免 AC-01 中途规划样例被拒绝。
4. **计划观察有界**：`todo_write` 回填给模型的计划视图把标题截断到 80 字并限制在 4 KiB，避免 12 条长标题挤占上下文；事件中的计划快照保留完整标题。
5. **证据冲突判定**：仅比较同维度、同时窗、同渠道（product）的来源；channel 比较总额，product 按 SPU 比较金额，跨维度不比较。
6. **Web 完成态**：计划完成后由 Chat 在 2 秒后隐藏浮条；失败、取消、断流、新 Run 或切换工作区立即清除。渐进回答的完整文本同时放入读屏节点。
7. **契约兼容**：新增事件与终态字段在 `compass.run` v1 内追加；Web 侧把新增字段视为可选以兼容旧回放，但当前 Agent 始终发送。
8. **轮次/时限不限（2026-12-06 用户补充）**：`constraints.max_steps` 与 `timeout_seconds` 接受 `null`（不限）和任意正整数；默认仍为 6 / 180 秒。执行器改为不定长循环 + 预算准入，`RunControl` 无期限时 `expired()` 恒为否；schema 取消 seq/step index 固定上限。不限轮次不绕过工具次数、Token、费用、连续失败、重复调用、无进展与人工移交。