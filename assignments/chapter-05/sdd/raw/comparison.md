# Compass Agent Runtime P0 稳定性评测对比报告

- 生成时间：2026-12-12T07:22:26.143873+00:00
- 基线版本：tag=`lesson-23-checkpoint-20261122` · commit=`98bda8b366dcb99a4c3b11445e6615674d2ded0d` · agent_src_dirty=`False`
- 改进版本：branch=`HEAD` · commit=`7ba71a5a51671ae2ed73721729eb80e4df603fcd` · agent_src_dirty=`False`
- 评测脚本 SHA256：`973114a8edf05071` · 用例集 SHA256：`82bb8c310e3ede28`

## 1. 在线端到端指标对比（E01–E06，纯真实 HTTP / Run 事件）

| 指标 | 基线（修复前） | 改进后（修复后） | 变化 |
|---|---:|---:|---:|
| 在线 E2E 通过率（E01–E06） | 2/6 (33.3%) | 6/6 (100.0%) | +66.7% |
| 正常主路径任务成功率（E01–E04） | 50.0% | 100.0% | +50.0% |
| 运行中控制收敛率（E05 严格 paused / E06 canceled） | 0.0% | 100.0% | +100.0% |
| 正常路径平均耗时（秒） | 22.54s | 32.85s | +10.31s |
| 真实 E2E `source_access_denied` / 受限失败次数 | 2 | 0 | -2 |
| 真实 E2E `model_failed` 误报次数 | 0 | 0 | +0 |
| 真实 E2E 运行中控制 `409 version_conflict` 次数 | 4 | 0 | -4 |

## 2. 隔离 PostgreSQL 与行为探针对比（E07–E08，零源码字符串检查）

| 指标 | 基线（修复前） | 改进后（修复后） | 变化 |
|---|---:|---:|---:|
| 行为与真实 PG 探针检查项通过率 | 1/14 (7.1%) | 14/14 (100.0%) | +92.9% |

## 3. 逐用例详细对比（E01–E08）

| 用例 | 类别 | 场景 | 基线结果 | 改进后结果 | 耗时（前 -> 后） |
|---|---|---|---|---|---|
| E01 | normal | 简单业务问答（无复杂开放 SQL） | ✅ PASS | ✅ PASS | 17.08s -> 9.79s |
| E02 | normal | 零售开放 SQL 分析（触发 database_query + semantic_open 复核） | ❌ FAIL (restricted_run_result) | ✅ PASS | 34.71s -> 63.01s |
| E03 | normal | 开放 SQL 多轮追问与历史消息回看（2 轮） | ❌ FAIL (0/0) | ✅ PASS | 17.52s -> 42.0s |
| E04 | normal | 指标语义查询（语义包/指标口径） | ✅ PASS | ✅ PASS | 20.85s -> 16.6s |
| E05 | fault_boundary | 运行中进度推进后以初始版本 expectedVersion=1 发起 pause | ❌ FAIL (409) | ✅ PASS | 9.15s -> 1.94s |
| E06 | fault_boundary | 运行中进度推进后以初始版本 expectedVersion=1 发起 cancel + 重复 cancel 幂等 | ❌ FAIL (409) | ✅ PASS | 32.31s -> 2.24s |
| E07 | fault_boundary | P0-1 故障注入：InterfaceError/ResourceUnconfirmed 503 分层、动态数据变更下 verify_open 与失败归因 | ❌ FAIL (1/9) | ✅ PASS | 2.481s -> 2.608s |
| E08 | fault_boundary | P0-1/P0-2 边界守卫：source_refs>64、RLS 区域撤销即时拒绝、503 历史隔离与非法控制 409 | ❌ FAIL (0/5) | ✅ PASS | 0.01s -> 0.011s |

## 4. 真实 PostgreSQL `verify_open` 扫描行数与耗时实测

| 角色/场景 | 查询次数 | 事实表扫描行数 | 维表/元数据扫描行数 | 耗时(ms) |
|---|---:|---:|---:|---:|
| 非 RLS 表（`WHERE false`） | 2 | 0 | 0 | 19.57 |
| RLS 全区域角色（`all_regions=true`） | 4 | 0 | 1（`tenant`） | 26.4 |
| RLS 区域受限角色（`geo_area` 维表优化） | 5 | 0（基线全量 301） | 5（`geo_area`） | 23.39 |
