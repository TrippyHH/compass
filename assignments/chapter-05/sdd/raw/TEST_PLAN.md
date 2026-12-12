---
feature: 970-runtime-stability-p0
stage: test-plan
status: passed
created_at: 2026-12-11
updated_at: 2026-12-12
prd: ../spec/PRD.md
design: ../design/TECH_DESIGN.md
---

# Agent Runtime 来源复核与控制并发稳定性改进 — 测试计划与验收报告

## 1. 测试范围与验证策略

本测试计划覆盖 [PRD.md](../spec/PRD.md) 中 **FR-01 ~ FR-05**、**BR-01 ~ BR-04**、**NFR-01 ~ NFR-03** 及 **AC-01 ~ AC-08**，采用三层可复现验证闭环：

1. **自动化单元测试与静态/契约门禁**：覆盖跨平台事件循环、403/503 异常边界、RLS 策略收紧与 `geo_area` 维表优化、跨 epoch 过期控制、重复 `requestId`、并发 `resume`、`history_command()` 503 隔离与 `RunService` 错误归因。
2. **固定洁净提交 SHA 的在线 E2E 评测（E01–E06）**：分别在两个零脏文件 `git worktree`（基线 `98bda8b366dcb99a4c3b11445e6615674d2ded0d` vs 定版 `7ba71a5a51671ae2ed73721729eb80e4df603fcd`，`gitDirtyTotalCount = 0`）运行完全相同的评测脚本与用例清单（`evalScriptSha256 = 973114a8edf05071...`、`casesSha256 = 82bb8c310e3ede28...`），校验必需工具调用、业务数值答案与严格终态（E05 严格要求 `paused`）。
3. **真实隔离 PostgreSQL 与运行时行为探针（E07–E08，零 `inspect.getsource`）**：在隔离 PostgreSQL 17 临时 schema 与受限只读角色上实际执行数据行写入变更、列级 `REVOKE SELECT`、RLS 区域撤销与扫描行数实测，并在运行时直接调用 `RunService._run()`、`RuntimeStore.history_command()`、`semantic.results` 及 `commands.control()`。

---

## 2. 验收场景矩阵与实测结果（洁净双端对比）

| 用例编号 | 关联 AC | 场景类型 | 严格验收条件 | 基线 `98bda8b` | 改进版 `7ba71a5` | 结论 |
|---|---|---|---|---|---|---|
| **TC-01 / E01** | AC-08 | 在线 E2E（主路径） | 简单零售业务问答 `completed`，回答非空且包含零售分析说明，无 `protected_view`。 | PASS (17.08s) | PASS (9.79s) | ✅ 通过 |
| **TC-02 / E02** | AC-01, AC-03, AC-04 | 在线 E2E（P0-1 核心） | 开放 SQL 查 `retail_course.order_header`：`completed`，**断言调用了 `database_query`** 且回答含正确订单数与实付金额，无 `protected_view`。 | FAIL (34.71s, `restricted_run_result`) | PASS (63.01s, 工具+数值断言全过) | ✅ 通过 |
| **TC-03 / E03** | AC-01, AC-03, AC-05 | 在线 E2E（多轮追问） | 第 1 轮调用 `database_query` 查 `retail_course.payment` 按 `method` 统计前 3；第 2 轮引用 `BANK_CARD`/银行卡且**不重查库**，历史无 `protected_view`。 | FAIL (17.52s, 第 1 轮失败) | PASS (42.00s, 两轮断言全过) | ✅ 通过 |
| **TC-04 / E04** | AC-01, AC-08 | 在线 E2E（语义指标） | 查询已发布指标定义：`completed`，调用语义/指标工具或输出有效指标口径，无 `protected_view`。 | PASS (20.85s) | PASS (16.60s) | ✅ 通过 |
| **TC-05 / E05** | AC-07 | 在线 E2E（P0-2 `pause`） | 进度推进至 `version >= 3` 后以初始 `expectedVersion=1` 连续 2 次 `pause`：均返回 HTTP 200、0 次 409，且**严格收敛为 `paused`**（不再接受 `completed`）。 | FAIL (9.15s, 409 `version_conflict` ×2, 未暂停) | PASS (1.94s, 首/次 HTTP 200, 严格 `paused`) | ✅ 通过 |
| **TC-06 / E06** | AC-07 | 在线 E2E（P0-2 `cancel`） | 进度推进至 `version >= 3` 后以初始 `expectedVersion=1` 连续 2 次 `cancel`：首次 HTTP 200、二次 200 幂等或已快速终态 `409 run_terminal`，0 次 `version_conflict`，严格收敛 `canceled`。 | FAIL (32.31s, 409 `version_conflict` ×2, 停滞 `running`) | PASS (2.24s, 0 次 `version_conflict`, 严格 `canceled`) | ✅ 通过 |
| **TC-07 / E07** | AC-01, AC-02, AC-03, AC-04, AC-06 | 隔离 PG + 行为探针（P0-1） | 9 项真实行为检查：驱动 `InterfaceError`/`ResourceUnconfirmed` 抛 503、`InsufficientPrivilege` 返 `False`、真实 `RunService._run()` 来源/模型归因区分、隔离 PG 下非 RLS 数据写入不变异失败、列级 `REVOKE` 即时拒、RLS 全区域抗变更、RLS 区域受限角色 `DELETE principal_region` 即时拒绝。 | FAIL (1/9 通过) | PASS (**9/9 通过**) | ✅ 通过 |
| **TC-08 / E08** | AC-05, AC-07 | 行为探针（P0-1/P0-2 边界） | 5 项真实行为检查：>64 条 `metadata` 合并与带 `epoch`/`capturedAt` 的有效 `transient`、真实 `RuntimeStore.history_command()` 503 隔离、`visible()` 透传 503 而 `list_results()` 按条隔离、跨 epoch 过期 `pause`/`cancel` 与重复 `requestId` 幂等、超前版本/终态/并发 `resume` 严格 409。 | FAIL (0/5 通过) | PASS (**5/5 通过**) | ✅ 通过 |

---

## 3. 量化评测前后对比汇总（E2E 与行为探针口径严格分离）

完整机器产出对比报告见 [evals/chapter-05/results/comparison.md](../../../evals/chapter-05/results/comparison.md)（原始数据：[baseline.json](../../../evals/chapter-05/results/baseline.json) / [improved.json](../../../evals/chapter-05/results/improved.json)）：

- **溯源一致性**：基线 `98bda8b366dcb99a4c3b11445e6615674d2ded0d`（`dirty=0`）vs 改进版 `7ba71a5a51671ae2ed73721729eb80e4df603fcd`（`dirty=0`），同一脚本 `evalScriptSha256 = 973114a8edf05071...`、同一用例集 `casesSha256 = 82bb8c310e3ede28...`、同一数据集 `retail_course`（111,055 订单 / 105,684 支付 / 279 地理维表行）；改进版严格退出码 `0`，`--compare --strict-regression` 退出码 `0`。

### 3.1 在线 E2E 指标（E01–E06，纯真实 HTTP / Run 事件）

| 指标 | 基线（`98bda8b`） | 改进后（`7ba71a5`） | 变化 |
|---|---:|---:|---:|
| 在线 E2E 通过率（E01–E06） | 2/6 (33.3%) | **6/6 (100.0%)** | **+66.7%** |
| 正常主路径任务成功率（E01–E04） | 50.0% | **100.0%** | **+50.0%** |
| 运行中控制收敛率（E05 严格 `paused` / E06 `canceled`） | 0.0% | **100.0%** | **+100.0%** |
| 真实 E2E `source_access_denied` / 受限失败次数 | 2 | **0** | **-2** |
| 真实 E2E 运行中控制 `409 version_conflict` 次数 | 4 | **0** | **-4** |

### 3.2 真实隔离 PostgreSQL 与行为探针指标（E07–E08）

| 指标 | 基线（`98bda8b`） | 改进后（`7ba71a5`） | 变化 |
|---|---:|---:|---:|
| 行为与隔离 PG 检查项通过率 | 1/14 (7.1%) | **14/14 (100.0%)** | **+92.9%** |

### 3.3 真实 PostgreSQL 17 `verify_open` 扫描行数与耗时实测

| 角色 / 场景 | 单次复核查询数 | 业务事实表扫描行数 | 维表/元数据扫描行数 | 实测耗时 (ms) |
|---|---:|---:|---:|---:|
| 非 RLS 表（`WHERE false`） | 2 | **0** | 0 | 19.57 |
| RLS 全区域角色（`all_regions=true`） | 4 | **0** | 1（`tenant`） | 26.40 |
| RLS 区域受限角色（`geo_area` 维表优化） | 5 | **0**（基线全量重放扫描 301 行） | 5（`geo_area`） | 23.39 |

---

## 4. 工程门禁与回归测试执行记录（精确计数，明确重叠说明）

| 检查项 | 执行命令 | 精确结果 | 说明 |
|---|---|---|---|
| P0 专项行为单元测试 | `PYTHONUTF8=1 .venv\Scripts\pytest.exe apps/agent/tests/test_runtime_stability_p0.py -q` | ✅ **17 passed** | 覆盖全部 AC-01~AC-07、跨 epoch 控制、并发 `resume`、`geo_area` 维表优先、`RunService` 与 `history_command` 行为 |
| 6 文件核心回归套件 | `PYTHONUTF8=1 .venv\Scripts\pytest.exe test_runtime_stability_p0.py test_context_deliveries.py test_document_tools.py test_semantic_governance.py test_search_control.py test_models.py -q` | ✅ **96 passed** | 含 17 项新增 P0 测试 + 79 项既有核心测试 |
| 6 文件边界与语义回归套件 | `PYTHONUTF8=1 .venv\Scripts\pytest.exe test_agent_module_boundaries.py test_context_semantics.py test_runtime.py test_showcase_isolation.py test_tool_catalog.py test_runtime_stability_p0.py -q` | ✅ **58 passed** | 含 17 项新增 P0 测试 + 41 项边界/语义测试（**与核心套件存在 17 项重叠，不可直接相加；11 文件去重后独立通过数 = 137**） |
| 代码风格与静态类型检查 | `.venv\Scripts\ruff.exe check` / `ruff format --check` / `pyright.exe`（全部变更源码、单测与评测脚本） | ✅ **0 errors, 0 warnings** | 全绿 |
| 公开契约零漂移检查 | `scripts/export-contracts.py` 导出并与 `contracts/` 下 5 份契约文本逐一比对 | ✅ **5/5 text-identical** | 零公开 API / JSON Schema 漂移 |

---

## 5. 验收结论

所有 8 项验收标准（**AC-01 ~ AC-08**）均已在固定洁净提交 SHA、真实隔离 PostgreSQL 与在线 E2E 环境下完成严格验证，在线 E2E 与行为探针均达到 **100%** 通过，满足发布与交付标准。
