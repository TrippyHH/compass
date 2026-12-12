# 970: Agent Runtime 来源复核与控制并发稳定性改进

| 项 | 值 |
|---|---|
| Phase | done |
| Profile | standard |
| 优先级 | P0 |
| 负责人 | hujianlei |
| 目标日期 | 2026-12-11 |
| 涉及子系统 | apps/agent |

## 一句话描述

修复来源权限复核链路与运行中 pause/cancel 并发版本冲突两个 P0 稳定性缺陷，建立可复现评测集量化验证改进效果。

## 背景

作业二实测定位两个高频 P0 稳定性问题：P0-1 来源权限复核在 Windows 下触发 ProactorEventLoop 异常并被误判为 403 source_access_denied 及 model_failed，且 verify_open 在每步全量重放用户 SQL 造成查询放大与动态数据失败，多轮 source_refs 超 64 条产生无效 transient 引用；P0-2 50ms 进度落盘持续递增 run.version，导致运行中 pause/cancel 频繁触发 409 version_conflict。

## 关键决策

- 不修改数据库 Schema（零迁移），保持 `ControlCommand.expectedVersion` 与 `RunError` 公开契约向后兼容。
- `verify_open` 采用「归属校验 + 连接/版本校验 + 只读 AST + RLS 分层守卫（非 RLS 走 `WHERE false`，RLS 启用表同步核验 `polpermissive`/`polroles` + `allowed` 守卫与 `rls_scope` 租户/区域覆盖性，区域受限角色优先读小型 `geo_area` 维表，策略收紧与未知策略均 fail-closed）+ 零事实行表/列权限检查」，实现业务事实表 0 行扫描且保留 0 延迟权限撤销。
- `_verified_read()` 统一收敛重试、单次告警、`psycopg` 驱动异常与 `ResourceUnconfirmed` 为 `503 source_authorization_unavailable`；`history_command()`、`list_results()`、`session_results()` 按条隔离 503，`decide_result()` 透传 503。
- 来源类失败在 `RunFailed.errorCode` 映射为 `internal_error`（通过 Pydantic `PrivateAttr` `_failure_reason` 在 `agent_runs.reason_code` 持久化精确原因码），并补齐 `models/errors.py` 4 条中文文案。
- `pause` / `cancel` 解耦进度流式版本漂移并支持同意图幂等，`resume` 与 HITL 审批维持严格乐观锁。

## 阶段产物

- [产品需求文档（PRD）](spec/PRD.md)
- [技术方案（TECH_DESIGN）](design/TECH_DESIGN.md)
- [技术方案审阅页（HTML）](design/TECH_DESIGN.html)
- [架构评审报告（design_review）](review/design_review.md)
- [测试计划与验收报告（TEST_PLAN）](test/TEST_PLAN.md)
- [代码审查报告（code_review）](review/code_review.md)
- [基线 vs 修复后量化评测报告](../../evals/chapter-05/results/comparison.md)

## 上下文索引

- [素材索引](context/_INDEX.md)
- [运行时稳定性诊断实证记录](context/diagnosis_evidence.md)
