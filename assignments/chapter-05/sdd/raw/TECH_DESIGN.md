---
feature: 970-runtime-stability-p0
stage: design
status: review
created_at: 2026-12-11
updated_at: 2026-12-11
prd: ../spec/PRD.md
---

# Agent Runtime 来源复核与控制并发稳定性改进 — 技术方案（v2 · 评审修订版）

## 1. 背景与 MVP 设计原则

本技术方案对应 [PRD.md](../spec/PRD.md)，以最小可行改动（MVP）同时根治两个已实测定位的 P0 运行时稳定性缺陷：

- **P0-1**：来源权限复核在跨平台（尤其 Windows）异步执行崩溃、驱动异常被吞并误判为 `403 source_access_denied`、`verify_open` 全量重放 SQL 引发放大与数据漂移误拒、多轮 `source_refs > 64` 生成无效 `transient` 毒化引用，以及来源类错误被误归类为 `model_failed`。
- **P0-2**：50ms 进度落盘导致 `run.version` 高频递增，使运行中 `pause` / `cancel` 频繁触发 `409 version_conflict`。

**核心约束与设计原则**：
1. **零数据库 Schema 迁移**：不修改任何数据库表结构，不改动 `apps/agent/db/main/sql/*`（遵循 `docs/database-migrations.md`）。
2. **零公开契约破坏**：不修改 `ControlCommand.expectedVersion` 字段定义，不修改 `RunError` 枚举（不破坏 `contracts/*.json` 与 Web 生成代码）。
3. **安全不降级（含 RLS 行级守卫）**：取消全量 SQL 重放与结果集指纹比对后，`verify_open()` 仍实时核验 Offer 归属、连接与 `revision`、只读 AST、表/列 `SELECT` 权限，并对启用 RLS 的表执行租户/区域范围见证核验（未知策略或缺少见证则默认拒绝），0 延迟拦截权限撤销。
4. **异常传播闭环**：统一将重试、单次告警日志、`psycopg` 驱动异常与 `ResourceUnconfirmed` 收敛到 `_verified_read()` 抛出 `503 source_authorization_unavailable`；并在 `history_command()`、`list_results()`、`session_results()` 做单条 503 隔离，避免旧历史连接抖动拖垮新 Run。
5. **控制语义分层**：区分「流式进度推进」与「状态机跃迁」，对活动态 `pause`/`cancel` 容忍进度版本漂移并支持同意图幂等，对 `resume` 与 HITL 维持严格乐观锁。

---

## 2. 需求到模块映射

| 需求编号 | 涉及文件 | 核心变更摘要 |
|---|---|---|
| FR-01 | `apps/agent/src/compass_agent/context_runtime/source_access.py`<br>`apps/agent/src/compass_agent/semantic/service.py`<br>`apps/agent/src/compass_agent/runtime/store.py`<br>`apps/agent/src/compass_agent/semantic/results.py` | 统一 `run_async()`（Windows 显式 `SelectorEventLoop`）；在 `_verified_read()` 统一收敛权限错误（`False`）与驱动/超时/`ResourceUnconfirmed` 异常（单次重试 + 单次 warning + `503 source_authorization_unavailable`）；在 `history_command()` / `list_results()` / `session_results()` 捕获 `status >= 500` 做按条隔离降级。 |
| FR-02, NFR-01, BR-01 | `apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py`<br>`apps/agent/src/compass_agent/semantic/service.py`<br>`apps/agent/src/compass_agent/context_runtime/source_access.py` | 查询返回 `transient` 时在同一游标捕获轻量 `rlsScope`（仅当引用表启用 RLS 时）；`remember_open()` 保留既有 `fingerprint` 与 `open_digest`（兼容草稿保存与既有单测）并记录 `rls_scope`；`verify_open()` 改为「归属 + 连接/版本 + `parse_read_sql` + `_ALLOWED_RELATIONS` + RLS 范围核验（启用时）+ `WHERE false` 零行表/列权限检查」；`allows()` 内按 `(run, offer)` 去重。 |
| FR-03 | `apps/agent/src/compass_agent/context_runtime/source_access.py` | `record_sources_locked(store, tx, run, incoming, epoch)` 在拼接已有 `refs + incoming` 后、`counted > limit` 前先执行 `_compact_source_refs()`（合并同 `(kind, connection, revision, role)` 的 `metadata`/`retail` 引用，`retail.keys` 按 `(relation, tenant, region)` 规范去重且单组上限 64）；仍超限时降级为携带合法 `epoch`（来自入参 `epoch`）与 `capturedAt` 的 `transient`；`search` 模式保留 `source_set_blocked`。 |
| FR-04, BR-03 | `apps/agent/src/compass_agent/schemas.py`<br>`apps/agent/src/compass_agent/runtime/service.py`<br>`apps/agent/src/compass_agent/runtime/durable_service.py`<br>`apps/agent/src/compass_agent/models/errors.py` | `RunFailed` 使用 Pydantic `PrivateAttr(default=None)` 声明 `_failure_reason`；来源类 `ModelError` 映射 `errorCode="internal_error"` 并在 `store.finish()` 优先落库 `_failure_reason`；`models/errors.py:MESSAGES` 补齐 `source_access_denied`、`source_authorization_unavailable`、`state_conflict`、`run_terminal` 中文提示。 |
| FR-05, BR-02 | `apps/agent/src/compass_agent/runtime/commands.py` | 在 `control(store, run_id, kind, command, context)` 中将 `pause` / `cancel` 与进度落盘版本漂移解耦（合法活动态允许 `1 <= expected_version <= run.version`）并支持同意图幂等（记录 `AgentCommand` 并返回既有/当前 `ControlReceipt`）；严格保留超前版本号、终态 Run、非 `running` 态 `pause` 及 `resume` 乐观锁拒绝语义。 |

---

## 3. 总体架构与关键调用流

### 3.1 P0-1 来源权限复核、RLS 分层守卫与 503 隔离流

```mermaid
flowchart TD
    A["allows(store, context, refs, epoch)"] --> B{"ref kind?"}
    B -- "metadata / retail" --> C["_verified_read() 统一重试与异常分层"]
    B -- "semantic_open" --> D["seen_open 去重 -> _verified_read(run_async(verify_open))"]
    B -- "semantic_result" --> E["read_sources() -> run_async(verify_witness)"]

    D --> D1["Windows: asyncio.run(..., loop_factory=SelectorEventLoop)"]
    D1 --> D2["核验 Offer 归属 + Connection/Revision + parse_read_sql"]
    D2 --> D3["read_database: 查允许关系 + row_security_active + pg_policy"]
    D3 --> D4{"引用表是否启用 RLS?"}
    D4 -- "否 (row_security_active=false)" --> D5["SELECT 1 FROM (query) AS _compass_auth_check WHERE false"]
    D4 -- "是 (row_security_active=true)" --> D6{"匹配标准 allowed 守卫且有 rls_scope?"}
    D6 -- "否 (未知策略/无见证)" --> F403["返回 False -> 403 source_access_denied"]
    D6 -- "是" --> D7["核验当前 tenant + all_regions/region_ids 覆盖原 rls_scope"]
    D7 -- "未覆盖 (区域权限被撤销)" --> F403
    D7 -- "覆盖" --> D5
    D5 -- "通过 (0 业务行扫描)" --> OK["允许访问"]
    D5 -- "权限/对象/身份失败" --> F403
    D5 -- "驱动/超时/ResourceUnconfirmed" --> F503["_verified_read 重试 1 次 -> 单次 warning -> 503 source_authorization_unavailable"]

    F403 --> G["Run 内: RunFailed(internal_error) + _failure_reason 落库"]
    F503 --> G
    F503 --> H["history_command / list_results / session_results: 按条捕获 503 并跳过"]
```

### 3.2 P0-2 运行中控制指令状态与版本校验流

```mermaid
flowchart TD
    CMD["control(store, run_id, kind, command, context)"] --> IDEM{"AgentCommand(request_id) 已存在?"}
    IDEM -- "是" --> RET0["幂等返回 old.response (ControlReceipt)"]
    IDEM -- "否" --> KIND{"kind"}
    KIND -- "resume" --> R1{"run.version == expected_version?"}
    R1 -- "否" --> E409V["409 version_conflict (currentVersion)"]
    R1 -- "是" --> R2["保持原有 paused / lease / schedule 逻辑"]
    KIND -- "pause / cancel" --> V1{"expected_version > run.version?"}
    V1 -- "是" --> E409V
    V1 -- "否" --> T1{"run.status in TERMINAL?"}
    T1 -- "是" --> E409T["409 run_terminal"]
    T1 -- "否" --> PC{"pause 还是 cancel?"}
    PC -- "pause" --> P1{"run.status == 'running'?"}
    P1 -- "否" --> P2{"expected_version != run.version?"}
    P2 -- "是" --> E409V
    P2 -- "否" --> E409S["409 state_conflict"]
    P1 -- "是" --> P3{"control_intent == 'pause'?"}
    P3 -- "是" --> PIDEM["record_command + 返回当前 ControlReceipt (不写 outbox)"]
    P3 -- "否" --> PSET["置 control_intent='pause', 写 outbox, record_command 返回"]
    PC -- "cancel" --> C1{"run.status == 'cancelling'?"}
    C1 -- "是" --> CIDEM["record_command + 返回当前 ControlReceipt (不写 outbox)"]
    C1 -- "否" --> CSET["按原逻辑收敛 canceled 或进入 cancelling"]
```

---

## 4. 详细模块设计

### 4.1 统一异步执行与 `_verified_read()` 异常收敛（`source_access.py`）

1. **`run_async(coro)`**：
   - 定义于 `context_runtime/source_access.py`，在 `sys.platform == "win32"` 时使用 `asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)`，其他平台使用 `asyncio.run(coro)`。
   - 替换两处直接 `asyncio.run(...)`：
     - `context_runtime/source_access.py:159`（调用 `verify_open`）
     - `semantic/service.py:559`（`read_sources` 调用 `verify_witness`）
2. **集中式 `_verified_read(action)` 异常分类与重试**：
   - 定义明确代表权限/对象缺失的 PostgreSQL 异常集合：
     ```python
     ACCESS_DENIED_PG_ERRORS = (
         psycopg.errors.InsufficientPrivilege,
         psycopg.errors.UndefinedTable,
         psycopg.errors.UndefinedColumn,
         psycopg.errors.InvalidSchemaName,
     )
     ```
   - `_verified_read(action)` 负责全部重试与最终告警日志（消除双层重复告警）：
     - 捕获 `ACCESS_DENIED_PG_ERRORS` 与 `DatabaseIdentityMismatch` → 直接返回 `False`（不重试，最终收敛为 `403 source_access_denied`）。
     - 捕获 `ModelError`（`status >= 500`）、`psycopg.Error`（含 `InterfaceError`、`OperationalError`、`QueryCanceled`）、`TimeoutError`、`ResourceUnconfirmed`：
       - 第 1 次失败允许重试 1 次；
       - 第 2 次仍失败时，输出 1 条结构化警告日志 `logger.warning("source_access.verification_unavailable error_type=%s", type(exc).__name__)`，并统一抛出 `ModelError("source_authorization_unavailable", 503)`。
   - 保持 `verify_open()` 职责单一：仅对业务/权限/对象/SQL/RLS 拒绝返回 `False`；遇到连接/驱动/超时/`ResourceUnconfirmed` 异常直接向上抛出交 `_verified_read()` 统一重试、记录单次日志并转 `503`。
3. **调用方 503 隔离边界**：
   - **`runtime/store.py:564` (`history_command()`)**：对前序历史轮次调用 `allows(self, trusted, refs)` 时，捕获 `ModelError` 且 `error.status >= 500`，记录 `logger.warning("runtime.history.source_unavailable run_id=%s", old.id)` 后 `continue`（跳过无法核验的旧轮次上下文），防止历史连接短暂抖动将全新 Run 拖入 supervisor `paused` 兜底分支。
   - **`semantic/results.py:164` (`list_results`) 与 `semantic/service.py:707` (`session_results`)**：列表逐条过滤调用 `allows()` 时，单条抛出 `ModelError(status >= 500)` 记录 warning 并跳过该条，避免一条异常 Offer 阻断同会话其他合法结果展示。
   - **`runtime/service.py`（当前 Run 内 `require_run_sources`）与 `api/sessions.py`（`project_sources`）**：维持严格 fail-closed（Run 失败进入精确 `source_authorization_unavailable` 归因；SSE/消息投影走 `project_sources()` 既有降级提示）。

### 4.2 `verify_open()` 零行权限检查 + RLS 行级分层守卫（`database_query/__init__.py` & `semantic/service.py`）

1. **查询阶段捕获轻量 `rlsScope`（零额外连接）**：
   - 在 `tools/builtin/database_query/__init__.py:query_database_live()` 中，当 `isinstance(action, ReadSql)` 且 `projected is None`（返回 `{"kind": "transient"}`）时，在当前已打开的只读 `cursor` 上检查所引用表 `relations` 的 RLS 状态与策略（与 `semantic/execution.py:211-273` 同源）：
     - 若所有 `relations` 均 `row_security_active = false`：记录 `"rlsScope": {"mode": "none"}`。
     - 若存在 `row_security_active = true` 的表，且全部启用 RLS 的表均为单条标准守卫策略（`<guard>.allowed(tenant_id, NULL::bigint)`、`<guard>.allowed(tenant_id, region_id)` 或无前缀 `allowed(...)`，其中 `<guard>` 为 `sec` 或对应表所在 schema 如 `retail_course`）：
       - 读取当前角色的 `tenant_id`（优先 `binding.scope_check.tenant_id`，否则查 `<schema>.tenant`）、执行 `SELECT <guard>.allowed(%s::smallint, -1::bigint)` 判定 `all_regions`；若 `not all_regions`，优先查小型地理维表 `<schema>.geo_area`（`WHERE geo_level = 'REGION' AND region_id IS NOT NULL ORDER BY region_id LIMIT 1025`，实现业务事实表 0 行扫描），仅在缺少 `geo_area` 的自定义 schema 下才降级回退查 `<schema>.order_header`。
       - 记录 `"rlsScope": {"mode": "guard", "guardSchema": guard_schema, "tenantId": tenant_id, "needsRegion": needs_region, "allRegions": all_regions, "regionIds": region_ids}`。
     - 若存在未知/自定义 RLS 策略：记录 `"rlsScope": {"mode": "unsupported"}`。
   - `remember_open()` 保持原有 `fingerprint = open_digest(result)`（完全兼容 `semantic/results.py:233` 与既有 `test_semantic_governance.py`），并将 `result.source_ref.get("rlsScope")` 持久化到 `SemanticMetricOffer.private_payload["rls_scope"]`。
2. **`verify_open(store, trusted, ref)` 执行流程**：
   - **步骤 1（归属校验）**：校验 `run = store.read_run(UUID(ref["run"]), trusted)` 与 `SemanticMetricOffer` 的 `kind == "open"`、`run_id`、`session_id`、`owner_id == trusted.actor_user_id`。
   - **步骤 2（连接与版本校验）**：在 `DataConnections(store.engine, store.source_settings).bindings_for_run(trusted.scope)` 中匹配 `connection` 与 `revision`，缺失即返回 `False`。
   - **步骤 3（只读 AST 校验）**：提取 `sql_text = (data.get("query") or {}).get("sql")`，调用 `query, relations = parse_read_sql(sql_text)`（捕获 `SqlRejected`/`ValueError` 返回 `False`）。
   - **步骤 4（只读事务内权限 + RLS + 零行计划校验）**：通过 `read_database(binding, control, check_access)` 执行：
     1. `SET LOCAL search_path = pg_catalog`；
     2. 查询所有 `relations` 的允许性、`pg_catalog.row_security_active(c.oid)` 及 `pg_policy` SELECT 策略表达式；若任一关系不可访问（`set(relations) > allowed`），返回 `False`；
     3. **RLS 分层校验**：
        - 若存在 `row_security_active = true` 的表：
          - 检查 `recorded = data.get("rls_scope")` 必须存在且 `recorded.get("mode") == "guard"`（未知策略或旧 Offer 缺见证均 fail-closed 返回 `False`）；
          - 检查所有 RLS 启用表的当前策略仍匹配 `recorded["guardSchema"]` 标准 `allowed` 守卫（防策略被替换为更严格规则）；
          - 重新评估当前角色在 `guard_schema` 下的 `all_regions`（及必要时的 `region_ids`）：
            - 若 `recorded["allRegions"]` 为 `True`：要求当前 `current_all_regions` 仍为 `True`；
            - 否则：要求 `current_all_regions` 为 `True` 或 `set(recorded["regionIds"]) <= set(current_region_ids)`；
            - 若范围缩小（如撤销 `region_id=1` 仅留 `region_id=2`），立即返回 `False`！
     4. **零行表/列权限计划检查**：
        ```sql
        SELECT 1 FROM (<query>) AS _compass_auth_check WHERE false
        ```
        在 `ExecutorStart` 阶段经 `ExecCheckPermissions()` 校验全部 Schema/表/列 `SELECT` 权限，业务事实表扫描 0 行，且完全免疫底层业务数据新增/修改与非确定性排序。
   - **扫描行数边界说明（经隔离 PostgreSQL 17 实测验证）**：
     - 非 RLS 表：`WHERE false` 扫描 **0 业务行**（2 次查询，实测 19.57ms）；
     - RLS 全区域角色（`all_regions=true`）：事实表扫描 **0 行**，仅读 `tenant` 1 行元数据（4 次查询，实测 26.40ms）；
     - RLS 区域受限角色：优先查 `geo_area` 地理维表（实测 5 行维表、**0 事实表行**，对比基线全量重放扫描 301 事实行；5 次查询，实测 23.39ms）；仅当自定义 schema 缺少 `geo_area` 表时才回退查询 `order_header`。
   - 异常处理：`SqlRejected`、`DatabaseIdentityMismatch`、`ACCESS_DENIED_PG_ERRORS` 返回 `False`；其余驱动/连接/超时/`ResourceUnconfirmed` 异常向上抛出交 `_verified_read()` 处理为 503。
3. **单次 `allows()` 内去重**：
   - 在 `source_access.py:allows()` 遍历 `open_results` 时以 `(r.get("run"), r.get("offer"))` 维护 `seen_open`，同一批次内重复出现的 `semantic_open` 仅核验一次。

### 4.3 多轮 `source_refs` 合并与安全降级（`source_access.py`）

在 `record_sources_locked(store, tx, run, incoming, epoch)`（保持精确既有签名）：
1. **先合并后计数**：将已存 `refs` 与过滤后的 `incoming` 拼接后，调用 `_compact_source_refs(merged)`：
   - `metadata` 引用：按 `(kind, tenant, workspace, connection, revision, role)` 合并 `columns` 字典（同表列集合取并集并排序）；
   - `retail` 引用：按 `(kind, tenant, workspace, connection, revision, role)` 分组，对 `keys` 按 `(entry.get("relation"), entry.get("tenant"), entry.get("region"))` 规范键去重，若某组去重后 `len(keys) <= 64` 则合并为单条（合并 `columns` 并集），超过 64 条则按每组 64 条拆分为多条（不丢弃任何 key）；
   - 其他类型（`document`、`semantic_open`、`semantic_result`、`default_term` 等）按 JSON 规范化去重保留。
2. **超限安全降级**：
   - 当 `search` 模式超过 `MAX_SEARCH_REFS` 时，继续保留既有 `{"kind": "source_set_blocked"}` 行为（完全兼容 `tests/test_document_tools.py:40`）；
   - 当常规模式非 `default_term` 引用数超过 `MAX_REFS`（64）降级为 `transient` 时，写入来自入参 `epoch` 的合法时效结构（不读取 `run.execution_epoch`，兼容 mock `run` 单测）：
     ```python
     transient = {
         "kind": "transient",
         "capturedAt": datetime.now(UTC).isoformat(),
         **({"epoch": str(epoch)} if epoch is not None else {}),
     }
     ```
   - **语义边界说明**：`transient` 仅在同轮次（`epoch` 匹配）及实时 SSE（`live_since` 有效）期间放行，Run 结束后回看历史受限（`store.py:816` 同步禁止保存交付附件）；因此前置合并负责大幅降低触发 64 条上限的概率，降级补齐 `epoch`/`capturedAt` 负责根除同轮及实时流毒化。

### 4.4 来源类失败原因准确归因与落库（`schemas.py` / `runtime/service.py` / `durable_service.py` / `models/errors.py`）

1. **`schemas.py` (`RunFailed`)**：
   - 使用 Pydantic `PrivateAttr(default=None)` 声明私有属性（与同文件 `RunCompleted._citations`/`_delivery` 一致，不进入 `model_dump()` 与 JSON Schema，零契约影响）：
     ```python
     class RunFailed(RunContractModel):
         status: Literal["failed"]
         error_code: RunError = Field(alias="errorCode")
         _failure_reason: str | None = PrivateAttr(default=None)
     ```
2. **`runtime/service.py`**：
   - 定义 `_SOURCE_ERROR_CODES = frozenset({"source_access_denied", "source_authorization_unavailable", "context_access_changed"})`。
   - 当捕获 `ModelError` 且 `error.code in _SOURCE_ERROR_CODES` 时：
     - `failure_reason = (error.reason_code or error.code) if error.code == "source_access_denied" else error.code`；
     - `candidate = RunFailed(status="failed", errorCode="internal_error")`；
     - `candidate._failure_reason = failure_reason`（Pydantic `PrivateAttr` 在 `frozen=True` 模型上允许通过 `__pydantic_private__` 赋值，或通过 `object.__setattr__` / 构造后设置，实施时以单测验证 `frozen=True` 行为）。
3. **`runtime/durable_service.py:695`**：
   - `store.finish(..., reason=getattr(result, "_failure_reason", None) or getattr(result, "error_code", None))`。
4. **`models/errors.py:MESSAGES`**：
   - 补齐 4 条缺失的公开错误文案，防止 HTTP API 错误回退为 `"模型调用暂时失败。"`：
     - `"source_access_denied": "当前账号无权读取该分析依赖的来源数据。"`
     - `"source_authorization_unavailable": "数据访问权限暂时无法核验，请稍后重试。"`
     - `"state_conflict": "当前任务状态已变化，请刷新后再试。"`
     - `"run_terminal": "当前任务已结束，无需再次操作。"`

### 4.5 运行中 `pause` / `cancel` 版本漂移容错与幂等收敛（`runtime/commands.py`）

在 `control(store, run_id, kind, command, context)`（`runtime/commands.py:19`）中：

1. **公共前置（保留既有逻辑）**：
   - 行锁获取 `(session, run)`；
   - 若 `AgentCommand` 中已存在同 `(run_id, command.request_id)`，直接返回 `old.response`（既有 `request_id` 幂等）。
2. **`kind == "resume"`**：
   - 严格保持 `if run.version != command.expected_version: raise ModelError("version_conflict", 409, run.version)` 与后续恢复逻辑完全不变。
3. **`kind in {"pause", "cancel"}`**：
   - 若 `command.expected_version > run.version` → `raise ModelError("version_conflict", 409, run.version)`；
   - 若 `run.status in TERMINAL` → `raise ModelError("run_terminal", 409, run.version)`；
   - **`kind == "pause"`**：
     - 若 `run.status != "running"`：
       - 若 `command.expected_version != run.version` → `raise ModelError("version_conflict", 409, run.version)`（Web 端 `durable-analysis.ts` 将以最新 `currentVersion` 重试一次并精准落到 `state_conflict`，提示「当前任务状态已变化，请刷新后再试」）；
       - 否则 → `raise ModelError("state_conflict", 409, run.version)`。
     - 若 `run.status == "running"` 且 `run.control_intent == "pause"`：
       - 同意图幂等收敛：构造当前 `ControlReceipt(sessionId=..., runId=..., version=run.version, status=run.status, code="pause_requested")`，调用 `store.record_command(tx, run, command, receipt)`（不写 `outbox` 不递增版本）直接返回。
     - 若 `run.status == "running"` 且 `run.control_intent is None`：
       - 即使 `1 <= command.expected_version < run.version`，仍正常置 `run.control_intent = "pause"`、写 `outbox`、`record_command` 并返回回执。
   - **`kind == "cancel"`**：
     - 若 `run.status == "cancelling"`：
       - 同意图幂等收敛：构造当前 `ControlReceipt(..., version=run.version, status="cancelling", code="cancel_requested")`，调用 `store.record_command(...)`（不写 `outbox`）直接返回（外层 `api/sessions.py:339-340` 仍补发内存停止信号）。
     - 否则（`created` / `running` / `paused` / `waiting`）：
       - 即使 `1 <= command.expected_version < run.version`，按既有取消逻辑清理待决 wait/action 并收敛为 `canceled` 或进入 `cancelling`。

---

## 5. 数据库变更与迁移说明

- **不涉及数据库 Schema 变更，不涉及任何数据库迁移脚本**（符合 `docs/database-migrations.md`）。
- `rls_scope` 写入既有 JSON 密文字段 `semantic_metric_offers.private_payload`；既有 `fingerprint` 字段与 `open_digest()` 函数保持原样，不破坏指标草稿保存及历史单测。

---

## 6. 契约、兼容性与影响面评估

| 检查项 | 影响评估 |
|---|---|
| `contracts/*.json` / OpenAPI | **无变更**（`RunFailed._failure_reason` 为 Pydantic `PrivateAttr`，不进入 JSON Schema；需执行 `pnpm contracts:check` 验证）。 |
| Web 前端 (`apps/web`) | **无需改动即可生效**；`analysis-run-turn.tsx` 既有 `sourceAccessNotice` 自动命中精确来源原因码，`durable-analysis.ts` 兼容新控制回执与 `models/errors.py` 中文文案。 |
| Scheduler / HITL / `resume` | **无回归**：`resume` 与 `hitl.py` 保持严格 `expected_version == run.version` 校验。 |
| 历史已落库 Offer | **安全向后兼容**：非 RLS 表历史 Offer 直接通过零行权限检查；RLS 启用表上的历史无 `rls_scope` Offer 保守拒绝（fail-closed），杜绝越权泄露。 |

---

## 7. 实施任务与评测计划

### 7.1 编码任务拆解

1. **T1**：`context_runtime/source_access.py` — 新增 `run_async()`、统一 `_verified_read()` 异常分层/重试/日志（含 `ResourceUnconfirmed`）、`allows()` 内 `semantic_open` 去重、修复 `record_sources_locked()` 先合并后计数与 `transient` 时效字段。
2. **T2**：`tools/builtin/database_query/__init__.py` & `semantic/service.py` & `semantic/results.py` & `runtime/store.py` — 查询阶段同游标捕获 `rlsScope`；`read_sources()` 改用 `run_async()`；重构 `verify_open()`（零行权限计划检查 + RLS 分层守卫，保留 `open_digest`/`fingerprint`）；`history_command()` / `list_results()` / `session_results()` 补齐 503 单条隔离。
3. **T3**：`schemas.py` / `runtime/service.py` / `runtime/durable_service.py` / `models/errors.py` — `RunFailed._failure_reason = PrivateAttr(default=None)`、来源错误映射 `internal_error` + 精确 `reason_code` 落库、补齐 4 条中文公开错误文案。
4. **T4**：`runtime/commands.py` — 改造 `control()` 实现 `pause`/`cancel` 版本漂移容错与同意图幂等，保留 `resume` 与非法状态拒绝语义。
5. **T5**：新增单元测试 `apps/agent/tests/test_runtime_stability_p0.py` 覆盖全部 AC（含 RLS 行级撤销与 503/`ResourceUnconfirmed` 隔离），执行 `lint`、`typecheck`、`contracts:check` 与 `test`。

### 7.2 可复现评测计划（8 用例，基线 vs 修复后）

在 `evals/chapter-05/` 固化可复现评测集，在修复前基线与修复后版本执行同一套 8 用例并输出定量对比：

| 用例编号 | 类别 | 场景说明 | 核心观测指标 |
|---|---|---|---|
| **E01** | 正常主路径 | 简单业务问答（无需开放 SQL） | 任务成功率、耗时、无非预期错误 |
| **E02** | 正常主路径 | 零售开放 SQL 分析（触发 `database_query` + `semantic_open` 多步复核） | 任务成功率、`source_access_denied`/`model_failed` 触发次数、耗时 |
| **E03** | 正常主路径 | 开放 SQL 多轮追问（2 轮连续分析 + 历史消息读取） | 2 轮完成率、历史投影未被误拦截 |
| **E04** | 正常主路径 | 指标语义查询（触发语义包/指标工具调用） | 任务成功率、复核无异常 |
| **E05** | 故障/边界 | 运行中进度推进后携带初始版本（`expectedVersion=1`）发起 `pause` | `pause` 一次成功率、`409 version_conflict` 次数、收敛耗时 |
| **E06** | 故障/边界 | 运行中进度推进后携带初始版本（`expectedVersion=1`）发起 `cancel` + 重复 `cancel` 幂等 | `cancel` 成功率、幂等收敛率、`409 version_conflict` 次数 |
| **E07** | 故障/边界 | 驱动异常（`psycopg.InterfaceError` / `ResourceUnconfirmed`）与底层数据动态变更下 `verify_open` 行为 | 503 vs 403 分类准确率、动态数据稳定性、复核业务行扫描数（0） |
| **E08** | 故障/边界 | 多轮 `source_refs > 64` 边界 + RLS 行级区域撤销 + 503 历史隔离 + 超前版本/过期 `resume` 守卫 | >64 条降级有效率、RLS 撤销即时拒绝率、503 隔离率、非法控制 409 拦截率 |
