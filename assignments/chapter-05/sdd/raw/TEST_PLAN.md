---
feature: 970-runtime-stability-p0
stage: test-plan
status: passed
created_at: 2026-12-11
updated_at: 2026-12-11
prd: ../spec/PRD.md
design: ../design/TECH_DESIGN.md
---

# Agent Runtime 来源复核与控制并发稳定性改进 — 测试计划与验收报告

## 1. 测试范围与验证策略

本测试计划覆盖 [PRD.md](../spec/PRD.md) 中 **FR-01 ~ FR-05**、**BR-01 ~ BR-04**、**NFR-01 ~ NFR-03** 及 **AC-01 ~ AC-08**，采用三层验证闭环：

1. **自动化单元测试与静态/契约门禁**：验证核心逻辑分支、异常分类边界、RLS 区域撤销、多轮引用合并与控制状态机，确保既有测试零回归且 OpenAPI/JSON Schema 零漂移。
2. **在线端到端业务评测（E01–E06）**：在真实运行的 Compass Web (`8100`) + Agent (`8102`) + PostgreSQL (`compass_retail`, 111,055 条订单) + DeepSeek 模型环境下，执行同一套正常主路径与并发控制用例。
3. **可控故障与边界探针（E07–E08）**：通过可复现脚本 [evals/chapter-05/run_eval.py](../../../evals/chapter-05/run_eval.py) 在修复前基线与修复后版本上量化对比故障收敛率。

---

## 2. 验收场景矩阵与实测结果

| 用例编号 | 关联 AC | 场景类型 | 测试步骤与期望结果 | 修复前基线 | 修复后实测 | 结论 |
|---|---|---|---|---|---|---|
| **TC-01 / E01** | AC-08 | 正常主路径 | 提交无需开放 SQL 的简单零售业务问答，验证任务正常完成且历史消息无异常受限。 | PASS (85.18s, `completed`) | PASS (11.10s, `completed`, run `8a1563a4`) | ✅ 通过 |
| **TC-02 / E02** | AC-01, AC-03, AC-04 | 正常主路径（P0-1 核心） | 在 Windows 运行环境下提交触发 `database_query` (`retail_course.order_header`) 与 `semantic_open` 多步复核的分析，验证完成且消息未被遮蔽。 | FAIL (20.01s, `failed` / `restricted_run_result`) | PASS (47.21s, `completed`, v27, run `64ea195a`) | ✅ 通过 |
| **TC-03 / E03** | AC-01, AC-03, AC-05 | 正常主路径（多轮追问） | 第 1 轮查询 `retail_course.payment` 支付方式分布，第 2 轮基于上下文追问建议并调用 `GET /messages` 核验历史可读性。 | FAIL (21.84s, 第 1 轮失败) | PASS (39.42s, 2 轮均 `completed`, 未触发 `protected_view`) | ✅ 通过 |
| **TC-04 / E04** | AC-01, AC-08 | 正常主路径（语义指标） | 触发工作区已发布语义指标查询，验证 `read_sources` 与指标回复正常完成。 | PASS (25.93s, `completed`) | PASS (26.41s, `completed`, run `e3eb7116`) | ✅ 通过 |
| **TC-05 / E05** | AC-07 | 并发控制（P0-2 `pause`） | 提交复杂 SQL 分析，待进度推进至 `version >= 3` 后携带过期初始 `expectedVersion=1` 发起 `pause`，再以新 `requestId` 重复发起 `pause`；期望均返回 HTTP 200 且快速收敛为 `paused`。 | FAIL (409 `version_conflict` ×2, 停滞 `running` 32.36s) | PASS (首/次均 HTTP 200, 2.94s 收敛 `paused`, run `46bed7fb`) | ✅ 通过 |
| **TC-06 / E06** | AC-07 | 并发控制（P0-2 `cancel` + 幂等） | 待进度推进至 `version >= 3` 后携带 `expectedVersion=1` 发起 `cancel` 并立即以新 `requestId` 重复发起 `cancel`；期望均返回 HTTP 200、二次返回 `code="cancel_requested"` 且不递增版本，最终收敛 `canceled`。 | FAIL (409 `version_conflict` ×2, 停滞 `running` 44.27s) | PASS (首 200 v4 / 次 200 v4 `cancel_requested`, 3.24s 收敛 `canceled`, run `150ca138`) | ✅ 通过 |
| **TC-07 / E07** | AC-01, AC-02, AC-04, AC-06 | 故障注入（P0-1） | 验证 `psycopg.InterfaceError` 与 `ResourceUnconfirmed` 抛出 `503 source_authorization_unavailable`、`InsufficientPrivilege` 返回 `False`、`verify_open` 采用 `WHERE false` 零行权限检查、`RunFailed._failure_reason` 为 `PrivateAttr` 且 `MESSAGES` 覆盖来源与控制错误码。 | FAIL (1/7 项通过；驱动异常被吞为 `False` 且 `ResourceUnconfirmed` 泄漏) | PASS (7/7 项全部通过) | ✅ 通过 |
| **TC-08 / E08** | AC-03, AC-05, AC-07 | 安全与边界守卫 | 验证 >64 条 `source_refs` 合并与带 `epoch`/`capturedAt` 的有效 `transient` 降级、RLS 区域撤销即时拒绝（`regionIds [1,2] -> [2]` 返回 `False`）、`history_command()` 503 单条隔离，以及 `expectedVersion > run.version` / 终态 / 过期 `resume` 严格返回 409。 | FAIL (0/4 项通过) | PASS (4/4 项全部通过) | ✅ 通过 |

---

## 3. 量化评测前后对比汇总

完整机器产出对比报告见 [evals/chapter-05/results/comparison.md](../../../evals/chapter-05/results/comparison.md)（原始数据：[baseline.json](../../../evals/chapter-05/results/baseline.json) / [improved.json](../../../evals/chapter-05/results/improved.json)）：

| 指标 | 基线（`lesson-23-checkpoint-20261122`） | 修复后 | 变化 |
|---|---:|---:|---:|
| 总体用例通过率 | 2/8 (25.0%) | **8/8 (100.0%)** | **+75.0%** |
| 正常主路径任务成功率（E01–E04） | 50.0% | **100.0%** | **+50.0%** |
| 故障/边界异常收敛率（E05–E08） | 0.0% | **100.0%** | **+100.0%** |
| 正常路径平均耗时 | 38.24s | **31.04s** | **-7.20s** |
| `model_failed` 误报触发次数 | 1 | **0** | **-1** |
| `source_access_denied` 误拒绝次数 | 2 | **0** | **-2** |
| 运行中控制 `409 version_conflict` 次数 | 5 | **0** | **-5** |

---

## 4. 工程门禁与回归测试执行记录

| 检查项 | 执行命令 | 结果 | 说明 |
|---|---|---|---|
| 新增 P0 单元测试 + 核心回归套件 | `.venv\Scripts\pytest.exe apps/agent/tests/test_runtime_stability_p0.py test_context_deliveries.py test_document_tools.py test_semantic_governance.py test_search_control.py test_models.py -q` | ✅ 90 passed (0 failed) | 覆盖全部 AC-01~AC-07 与既有语义/文档/上下文/模型逻辑 |
| 模块边界与语义回归（UTF-8） | `$env:PYTHONUTF8='1'; .venv\Scripts\pytest.exe test_agent_module_boundaries.py test_context_semantics.py test_runtime.py test_showcase_isolation.py test_tool_catalog.py test_runtime_stability_p0.py -q` | ✅ 52 passed (0 failed) | 确认无越界导入、无工具注册破坏 |
| `@compass/agent` 全量非集成测试 | `pnpm.cmd test -F agent` | 525 passed, 8 skipped, 15 Windows 既有环境失败 | 15 项失败已核查：6 项为默认 GBK 编码（加 `PYTHONUTF8=1` 已 52/52 全过），9 项为 `workflow-runner` POSIX 隔离进程测试，**0 回归** |
| 代码风格与静态类型检查 | `.venv\Scripts\ruff.exe check` / `ruff format --check` / `pyright.exe`（全部 11 个修改文件） | ✅ 0 errors, 0 warnings | 全部通过 |
| 公开契约零漂移检查 | `scripts/export-contracts.py` 导出并与 `contracts/` 下 5 份契约文本逐一比对 | ✅ 5/5 text-identical | 零公开 API/Schema 漂移 |

---

## 5. 验收结论

所有 8 项验收标准（**AC-01 ~ AC-08**）均已通过实测验证，业务主路径成功率与故障收敛率均由基线（50% / 0%）提升至 **100%**，目标 P0 错误触发次数全部归零，满足上线与交付验收标准。
