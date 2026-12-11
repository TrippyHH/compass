# Compass Agent Runtime P0 稳定性评测对比报告

- 生成时间：2026-12-11T15:09:56.295350+00:00
- 基线标签：`lesson-23-checkpoint-20261122`（label=`baseline`，git=`98bda8b`）
- 改进版本：label=`improved`（git=`98bda8b`）

## 1. 核心指标前后对比

| 指标 | 基线（修复前） | 改进后（修复后） | 变化 |
|---|---:|---:|---:|
| 总体用例通过率 | 2/8 (25.0%) | 8/8 (100.0%) | +75.0% |
| 正常主路径任务成功率（E01–E04） | 50.0% | 100.0% | +50.0% |
| 故障/边界异常收敛率（E05–E08） | 0.0% | 100.0% | +100.0% |
| 正常路径平均耗时（秒） | 38.24s | 31.04s | -7.20s |
| `model_failed` 误报触发次数 | 1 | 0 | -1 |
| `source_access_denied` 误拒绝次数 | 2 | 0 | -2 |
| 运行中控制 `409 version_conflict` 次数 | 5 | 0 | -5 |

## 2. 逐用例详细对比

| 用例 | 类别 | 场景 | 基线结果 | 改进后结果 | 耗时（前 -> 后） |
|---|---|---|---|---|---|
| E01 | normal | 简单业务问答（无复杂开放 SQL） | ✅ PASS | ✅ PASS | 85.18s -> 11.1s |
| E02 | normal | 零售开放 SQL 分析（触发 database_query + semantic_open 复核） | ❌ FAIL (restricted_run_result) | ✅ PASS | 20.01s -> 47.21s |
| E03 | normal | 开放 SQL 多轮追问与历史消息回看（2 轮） | ❌ FAIL (probe_failed) | ✅ PASS | 21.84s -> 39.42s |
| E04 | normal | 指标语义查询（语义包/指标口径） | ✅ PASS | ✅ PASS | 25.93s -> 26.41s |
| E05 | fault_boundary | 运行中进度推进后以初始版本 expectedVersion=1 发起 pause | ❌ FAIL (409) | ✅ PASS | 32.36s -> 2.94s |
| E06 | fault_boundary | 运行中进度推进后以初始版本 expectedVersion=1 发起 cancel + 重复 cancel 幂等 | ❌ FAIL (409) | ✅ PASS | 44.27s -> 3.24s |
| E07 | fault_boundary | P0-1 故障注入：InterfaceError/ResourceUnconfirmed 503 分层、动态数据变更下 verify_open 与失败归因 | ❌ FAIL (probe_failed) | ✅ PASS | 1.357s -> 1.638s |
| E08 | fault_boundary | P0-1/P0-2 边界守卫：source_refs>64、RLS 区域撤销即时拒绝、503 历史隔离与非法控制 409 | ❌ FAIL (probe_failed) | ✅ PASS | 0.04s -> 0.021s |
