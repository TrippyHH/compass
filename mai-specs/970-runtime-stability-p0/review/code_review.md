---
feature: 970-runtime-stability-p0
stage: code-review
status: approved
reviewer: code-review-expert (independent subagent)
base_commit: 98bda8b366dcb99a4c3b11445e6615674d2ded0d
created_at: 2026-12-11
updated_at: 2026-12-11
---

# 代码审查报告（970-runtime-stability-p0）

## 1. 总体结论

- **合并结论**：**需小改后合并（有条件合并）**
- **核心判断**：P0-1 与 P0-2 主体实现架构清晰，与 `PRD.md`（FR-01~05 / AC-01~08）、`TECH_DESIGN.md`（v2）及 `design_review.md`（DR-01~07）高度一致，且已实测验证 **零公开契约漂移**、**Pyright 0 错误**、**128 项核心及新增单元测试通过**。但审查发现 **4 项 Major（P1）** 问题（涉及异常分类穿透、RLS 策略收紧绕过、`decide_result` 503 误转 403、以及评测脚本硬编码密码与 CI 格式门禁失败）和 **3 项 Minor（P2）** 改进项。完成 4 项 Major 最小修复并补齐对应单测后即可安全合并。

---

## 2. 审查范围与实测验证证据

- **基线与范围**：`HEAD = 98bda8b366dcb99a4c3b11445e6615674d2ded0d`（分支 `homework/chapter-05`），审查 10 个变更源码文件、1 个新增单测文件及 `evals/chapter-05/` 评测脚本与结果。
- **契约与 Schema 核对**：
  - 数据库 Schema：变更未新增或修改任何 Alembic 迁移；工作区 `apps/agent/db/main/sql/*` 存在全量 CRLF 换行脏改动（需在提交前还原，避免污染迁移校验）。
  - 公开 HTTP / Stream 契约：运行 `scripts/export-contracts.py` 与 `contracts/*.json`、`contracts/run-stream-limits.ts` 语义比对（忽略换行符差异），**`SEMANTIC_DIFFS: []`**（`RunFailed._failure_reason` 使用 `PrivateAttr`，零契约漂移）。注：`pnpm.cmd contracts:check` 在 Windows 下因 `scripts/contracts.mjs:23` 调用 `"pnpm"`（非 `"pnpm.cmd"`）触发环境限制，未能通过 Node 侧 `openapi-typescript` 包装器执行。
- **实测执行记录**：
  - `uv run --locked --package compass-agent pytest apps/agent/tests/test_runtime_stability_p0.py` → **PASS**（11 passed）
  - `uv run --locked --package compass-agent pytest apps/agent/tests/test_document_tools.py apps/agent/tests/test_semantic_governance.py` → **PASS**（43 passed）
  - `PYTHONUTF8=1 uv run --locked --package compass-agent pytest apps/agent/tests/test_database_tools.py apps/agent/tests/test_durable_protocol.py apps/agent/tests/test_runtime.py apps/agent/tests/test_agent_run.py apps/agent/tests/test_search_verification.py apps/agent/tests/test_tool_catalog.py` → **PASS**（74 passed）
  - `uv run --locked --package compass-agent pyright <11 个变更文件>` → **PASS**（0 errors, 0 warnings）
  - `uv run --locked ruff format --check <11 个变更文件> evals/chapter-05/run_eval.py` → **FAIL**（11 个 Agent 文件已合规；`evals/chapter-05/run_eval.py` 未格式化）
  - `uv run --locked --package compass-agent ruff check <11 个变更文件> evals/chapter-05/run_eval.py` → **FAIL**（11 个 Agent 文件 0 错误；`evals/chapter-05/run_eval.py` 37 处 E501/I001 错误）
  - 未执行项：需显式 `AGENT_TEST_*` PostgreSQL 凭据的集成测试（如 `test_durable_boundaries.py`、`test_run_scheduler_integration.py`）因当前评审环境未注入测试库凭据而未执行。

---

## 3. 关键发现（按 Blocker / Major / Minor 分级）

### Blocker（P0）

无。

### Major（P1 — 建议合并前修复）

#### M-01：`capture_rls_scope()` 宽泛捕获 `psycopg.Error`，导致连接/驱动/超时异常被误判为 `403 source_access_denied`
- **位置**：`apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py:149-150`、`163-164`、`176-177`；联动 `apps/agent/src/compass_agent/semantic/service.py:688-692`
- **归因 / 证据**：本次新增代码 / 静态路径确认
- **触发条件与机制**：在 `verify_open()` 执行 `capture_rls_scope()` 期间，若查询 `<data_schema>.tenant`、`<guard_schema>.allowed(...)` 或 `<data_schema>.order_header` 时发生网络断连、驱动异常或语句超时（`psycopg.OperationalError`、`psycopg.InterfaceError`、`psycopg.errors.QueryCanceled`，均为 `psycopg.Error` 子类），3 处 `except psycopg.Error:` 会静默吞并异常并返回 `{"mode": "unsupported"}`；随后 `_rls_scope_covers()` 返回 `False`，外层 `_verified_read()` 收到正常返回值 `False` 而不重试、不记录 warning 日志也不抛出 `503`，最终误收敛为 `403 source_access_denied`，直接违反 FR-01 / AC-02。
- **最小修复**：仅捕获明确的权限/对象/函数缺失异常（`ACCESS_DENIED_PG_ERRORS + (psycopg.errors.UndefinedFunction,)`），让 `OperationalError`、`InterfaceError`、`QueryCanceled` 等基础设施异常向上透传给 `_verified_read()` 统一重试并转 `503 source_authorization_unavailable`。
- **复验方式**：新增单测，在 `capture_rls_scope()` 的 3 个查询点注入 `psycopg.OperationalError` / `QueryCanceled`，断言 `verify_open()` 透传异常且 `_verified_read()` 抛出 `503 source_authorization_unavailable`。

#### M-02：`_rls_scope_covers()` 在 RLS 策略由租户级收紧为区域级（`needsRegion: False -> True`）时存在越权放行漏洞
- **位置**：`apps/agent/src/compass_agent/semantic/service.py:630-638`；关联 `apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py:166-167`
- **归因 / 证据**：本次新增代码 / 静态反例确认
- **触发条件与机制**：查询阶段若表仅配置租户级策略（`needsRegion=False`），`capture_rls_scope()` 跳过 `order_header` 查询，保存 `rls_scope = {"mode": "guard", ..., "needsRegion": False, "allRegions": False, "regionIds": []}`（此时结果涵盖该租户**全部区域**）。当管理员后续将该表策略收紧为区域级 `allowed(tenant_id, region_id)` 且当前角色仅拥有部分区域（如 `current = {"needsRegion": True, "allRegions": False, "regionIds": [2]}`）时，`_rls_scope_covers()` 在第 `636-638` 行计算 `set() <= {2}` 返回 **`True`**，导致原全区域结果在区域权限收窄后仍被放行（违反 FR-02 / BR-01）。
- **最小修复**：在 `semantic/service.py:632` 将条件改为：
  ```python
  if recorded.get("allRegions") or not recorded.get("needsRegion"):
      return bool(current.get("allRegions"))
  ```
- **复验方式**：在 `test_rls_scope_covers_enforces_region_and_tenant_revocation` 补充断言：当 `recorded` 为 `needsRegion=False, allRegions=False, regionIds=[]`、`current` 为 `needsRegion=True, allRegions=False, regionIds=[2]` 时返回 `False`；`current` 为 `allRegions=True` 时返回 `True`。

#### M-03：`semantic/results.py:visible()` 吞并 503，导致 `decide_result()` 将权限核验不可用误报为 `403 source_access_denied`
- **位置**：`apps/agent/src/compass_agent/semantic/results.py:19-28`（`visible()`）及 `207-208`（`decide_result()`）
- **归因 / 证据**：本次新增代码 / 静态调用链确认
- **触发条件与机制**：`TECH_DESIGN.md` 第 4.1 节与 `design_review.md` DR-02 约定仅在列表过滤接口 `list_results()` 按条捕获 `503` 跳过；但实现将 503 降级写入了共享函数 `visible()`。由于 `decide_result()` 第 `207` 行也调用 `visible()`，当用户在 DB 不可用时执行保存/确认/忽略操作，`visible()` 吞并 `503` 返回 `False`，第 `208` 行立即抛出 `ModelError("source_access_denied", 403)`，将临时不可用伪装为 `403`（违反 FR-01）。
- **最小修复**：保持 `visible()` 透传 `ModelError(status >= 500)`，改为在 `list_results()` 第 `171` 行处像 `semantic/service.py:741` (`session_results`) 一样按条捕获 `status >= 500` 记录 warning 并跳过。
- **复验方式**：新增单测验证 `list_results()` 遇 503 跳过异常条目且保留合法条目，而 `decide_result()` 遇 503 透传 `ModelError("source_authorization_unavailable", 503)`。

#### M-04：`evals/chapter-05/run_eval.py` 包含硬编码本地密码默认值且未通过 Ruff 格式/Lint 检查（破坏 CI 门禁）
- **位置**：`evals/chapter-05/run_eval.py:31` 及全文件
- **归因 / 证据**：本次新增文件 / 实测验证确认
- **问题机制**：
  1. 第 `31` 行硬编码默认值 `PASSWORD = os.environ.get("COMPASS_EVAL_PASSWORD", "CompassLocal2026")`，全仓其余文件均不含该密码，存在本地管理员凭据硬编码风险（违反 `docs/agent-rules.md:103`）；
  2. 实测 `uv run --locked ruff format --check evals/chapter-05/run_eval.py` 失败（直接导致根 `pnpm format:check` / `pnpm check` 门禁失败），`ruff check` 报 37 处 E501/I001 错误。
- **最小修复**：移除硬编码密码默认值（改为从 `COMPASS_EVAL_PASSWORD` 读取并在缺失时明确报错提示），对 `evals/chapter-05/run_eval.py` 运行 `ruff check --fix` 与 `ruff format` 并修正超长行。
- **复验方式**：确认 `uv run --locked ruff check evals/chapter-05/run_eval.py` 与 `uv run --locked ruff format --check evals/chapter-05/run_eval.py` 均为 0 错误。

---

### Minor（P2 — 建议改进，非阻断）

#### m-01：`_RELATION_ACCESS_INFO` 未校验 `pg_policy.polpermissive` 与 `polroles`
- **位置**：`apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py:88-89`
- **说明**：对比 `data_connections/retail_access_refs.py:15-18` 的 `RETAIL_POLICY`（显式校验 `polpermissive AND polroles = ARRAY[0]::oid[]`），`_RELATION_ACCESS_INFO` 仅提取了 `polqual` 表达式。建议同步检查 `bool_and(p.polpermissive AND p.polroles = ARRAY[0]::oid[])`，对非标准 permissive PUBLIC 策略 fail-closed 返回 `{"mode": "unsupported"}`。

#### m-02：单元测试与评测脚本的行为覆盖缺口
- **位置**：`apps/agent/tests/test_runtime_stability_p0.py`、`evals/chapter-05/run_eval.py:524-532, 606-629`
- **说明**：
  1. 建议在 `test_runtime_stability_p0.py` 补充：`capture_rls_scope()` 单测、`retail` 引用合并（含 `>64 keys` 分组）与 `search` 模式 `source_set_blocked` 单测、`RunService._run()` 来源错误映射 `internal_error` + `_failure_reason` vs 真实模型错误仍映射 `model_failed` 单测、`RuntimeStore.history_command()` 与 `session_results()` 503 隔离单测、以及非 `running` 态落后版本 `pause` 返回 `409 version_conflict` 单测；
  2. `evals/chapter-05/run_eval.py` 中 E07/E08 对 `verify_open`、`history_command`、`commands.control` 采用了 `inspect.getsource` 字符串匹配，仅校验代码片段存在而非行为执行，建议后续演进为真实行为断言。

#### m-03：工作区无关脏改动需在提交前隔离
- **位置**：`apps/agent/src/compass_agent/context_runtime/profiles.py:53`（`ruff check apps/agent/src` 报 1 处 E501）、`apps/agent/db/main/sql/*`（CRLF 换行改动）
- **说明**：上述文件不属于 Feature 970 的 11 个变更文件，但会影响全仓 `ruff check` 与「零 DB 迁移变更」审查观感，建议在提交本 Feature 时保持严格范围隔离。

---

## 4. 需求与设计核对清单（FR-01~05 / DR-01~07）

| 编号 | 核对结果 | 说明 |
|---|---|---|
| **FR-01 / AC-01, AC-02** | 部分达标（受 M-01、M-03 影响） | `run_async` Windows `SelectorEventLoop` 与 `_verified_read` 重试/503 分层已落地；需修复 `capture_rls_scope` 吞并 `psycopg.Error` 及 `visible()` 影响 `decide_result()`。 |
| **FR-02 / AC-03, AC-04 / DR-01, DR-06** | 部分达标（受 M-02、m-01 影响） | 零行 `WHERE false` 权限检查、同 `allows()` 内 `semantic_open` 去重、保留 `open_digest`/`fingerprint` 均已落地；需修补 `_rls_scope_covers` 策略收紧绕过。 |
| **FR-03 / AC-05 / DR-03** | 已达标 | `_compact_source_refs` 先合并后计数、`retail.keys` 规范去重与 64 条拆分、`transient` 补齐 `epoch`/`capturedAt`、`search` 模式保留 `source_set_blocked` 均已准确落地。 |
| **FR-04 / AC-06 / DR-04, DR-05** | 已达标 | `RunFailed._failure_reason = PrivateAttr(default=None)`、来源类错误映射 `internal_error` 并精确落库 `reason_code`、`models/errors.py:MESSAGES` 补齐 4 条中文提示，零契约漂移。 |
| **FR-05 / AC-07 / DR-04** | 已达标 | `commands.control()` 完整实现活动态 `pause`/`cancel` 版本漂移容错与同意图幂等，严格保留超前版本、终态、非 `running` `pause` 及 `resume` 乐观锁拒绝语义。 |
| **AC-08 / DR-07** | 部分达标（受 M-04 影响） | 8 用例对比报告显示通过率由 25% 升至 100%；需修复 `run_eval.py` 硬编码密码与 Ruff 格式/Lint 门禁问题。 |

---

## 6. 审查修复闭环与复验结论（已通过）

上述 4 项 Major（M-01 ~ M-04）及 Minor 关键改进已全部完成修复并复验通过：

| 编号 | 修复内容 | 验证结果 |
|---|---|---|
| **M-01 + Minor #1** | `database_query/__init__.py:capture_rls_scope()` 收窄 `except` 为 `(*ACCESS_DENIED_PG_ERRORS, psycopg.errors.UndefinedFunction)`，并增加 `pg_policy.polpermissive AND polroles = ARRAY[0]::oid[]` 校验。 | 新增单测 `test_capture_rls_scope_propagates_503_driver_errors_and_checks_policy_flags` 通过。 |
| **M-02** | `semantic/service.py:_rls_scope_covers()` 修正为 `if recorded.get("allRegions") or not recorded.get("needsRegion"): return bool(current.get("allRegions"))`，彻底堵住策略从租户级收紧为区域级的绕过路径。 | 单测 `test_rls_scope_covers_enforces_region_and_tenant_revocation` 覆盖验证通过。 |
| **M-03** | 恢复 `semantic/results.py:visible()` 透传 503（保护 `decide_result()` 不将 503 误转 403），将单条 503 隔离下沉至 `list_results()`。 | 新增单测 `test_visible_propagates_503_while_list_results_isolates_503` 通过。 |
| **M-04** | `evals/chapter-05/run_eval.py` 移除硬编码默认密码（改为显式读取 `COMPASS_EVAL_PASSWORD` 环境变量），并完成全部 `ruff check` 与 `ruff format` 合规化。 | `ruff check` & `ruff format --check`（全部 12 文件）0 错误。 |
| **Minor #2** | 补齐 `retail` 引用合并（含 `>64 keys` 分组）与非 `running` 态落后版本 `pause` 返回 `409 version_conflict` 单测。 | `pytest` 91 passed (0 failed)；`pyright` 11 文件 0 errors。 |

**复验合并结论**：**可合并（Approved）**。

---

## 7. 终验升级补充（2026-12-12）

针对作业评审提出的精确性与可复现性提升建议，进一步完成以下增强并复验通过：
- **区域受限 RLS 取证优化**：`database_query/__init__.py:capture_rls_scope()` 优先查询小型地理维表 `geo_area`（`geo_level = 'REGION'`，0 业务事实行扫描），仅在缺失 `geo_area` 时降级 `order_header`；经真实隔离 PostgreSQL 17 实测验证事实表扫描行数 0（对比基线全量重放 301 行），维表扫描 5 行，耗时 23.39ms。
- **单测与行为探针升级**：`test_runtime_stability_p0.py` 扩充至 **17 项**（新增 `geo_area` 维表优先、跨 epoch 过期 `pause`/`cancel`、重复 `requestId`、并发 `resume` 409、`RuntimeStore.history_command()` 503 隔离、`RunService._run()` 来源/模型归因与 `search` 模式 `source_set_blocked`）；`evals/chapter-05/run_eval.py` 彻底移除全部 `inspect.getsource`，升级为真实隔离 PG 撤权/数据变异探针、E05 严格 `paused` 断言、E01–E04 工具与业务答案校验、分离 E2E 错误与行为探针口径及非零退出码门禁。
- **洁净定版 SHA 双端复测**：在 `98bda8b`（`dirty=0`）与 `7ba71a5`（`dirty=0`）两份洁净 worktree 上使用同一脚本/用例 SHA256 跑完全量 8 用例，在线 E2E `2/6 → 6/6 (100%)`、真实 PG/行为探针 `1/14 → 14/14 (100%)`，跨 11 个测试文件去重后 **137 passed, 0 failed**。
