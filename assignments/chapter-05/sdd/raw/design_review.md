---
feature: 970-runtime-stability-p0
stage: design-review
status: approved
reviewer: architecture-review (independent subagent)
created_at: 2026-12-11
updated_at: 2026-12-11
design: ../design/TECH_DESIGN.md
---

# 技术方案架构评审报告（970-runtime-stability-p0）

## 1. 评审结论

- **初审结论（v1）**：不通过（识别 2 项 P0 阻断性风险、3 项 P1 设计失配、2 项 P2 建议）。
- **复评结论（v2）**：**通过（可进入编码实施）** — 全部 P0/P1/P2 问题均已在 `PRD.md` 与 `TECH_DESIGN.md`（v2）及 `TECH_DESIGN.html` 中完成修订闭环。

---

## 2. 评审发现与闭环跟踪

| 编号 | 级别 | 发现摘要 | 根因/源码证据 | v2 修订闭环措施 | 状态 |
|---|---|---|---|---|---|
| **DR-01** | **P0** | `verify_open()` 仅用 `WHERE false` 对启用 RLS 的表存在行级权限撤销盲区 | PG 对 `WHERE false` 折叠为 0 行扫描，不求值 `sec.allowed` / `retail_course.allowed` 行谓词；仅撤销 `region_id=1` 时旧 `semantic_open` 仍可放行 | 查询阶段同游标捕获轻量 `rlsScope`；`verify_open()` 同步查 `row_security_active(c.oid)` 与 `pg_policy`：无 RLS 表走 `WHERE false`，有 RLS 表强制校验标准 `allowed` 守卫 + `tenantId`/`allRegions`/`regionIds` 覆盖性，未知策略或历史无见证 Offer fail-closed | 已闭环 |
| **DR-02** | **P0** | `503 source_authorization_unavailable` 传播缺口与 `ResourceUnconfirmed` 泄漏 500 | `runtime/store.py:564` `history_command()` 未捕获 503 会将全新 Run 拖进 supervisor `paused`；`read_database()` 可抛 `ResourceUnconfirmed` 未纳入 503 分支；双层日志告警重复 | 将重试、单次 warning 日志及 `ResourceUnconfirmed` 统一收敛到 `_verified_read()` 抛 503；在 `history_command()`、`list_results()`、`session_results()` 按条捕获 `status >= 500` 降级跳过 | 已闭环 |
| **DR-03** | **P1** | `record_sources_locked` 签名/epoch 取值与既有单测失配 | 实际签名为 `record_sources_locked(store, tx, run, incoming, epoch)`；mock `run` 无 `execution_epoch` 属性；`retail.keys` 元素为 `dict` 不可直接入 `set` | 改用入参 `epoch`；在拼接 `refs + incoming` 后、`counted > limit` 前先执行合并；`retail.keys` 按 `(relation, tenant, region)` 规范去重且超 64 条拆分；`search` 模式保留 `source_set_blocked` | 已闭环 |
| **DR-04** | **P1** | `commands.py` 符号名失配与 `models/errors.py` 缺少错误文案 | 实际符号为 `control()` / `command.request_id` / `AgentCommand` / `ControlReceipt`；`models/errors.py:MESSAGES` 缺失 `source_access_denied`、`source_authorization_unavailable`、`state_conflict`、`run_terminal`，会回退为 `"模型调用暂时失败。"` | 对齐文档符号名与回执结构；在 `models/errors.py:MESSAGES` 补齐 4 条准确中文文案 | 已闭环 |
| **DR-05** | **P1** | `RunFailed` 为 `frozen=True, extra="forbid"`，禁止动态属性赋值 | `schemas.py:509` `RunContractModel` 禁止未声明动态属性赋值 | 锁定在 `schemas.py:RunFailed` 使用 Pydantic `PrivateAttr(default=None)` 声明 `_failure_reason`（不进入 JSON Schema，零契约影响） | 已闭环 |
| **DR-06** | **P2** | 需明确保留 `open_digest` 与 `remember_open` 的 `fingerprint` | `semantic/results.py:233` 与 `test_semantic_governance.py` 依赖该字段与函数 | 明确仅移除 `verify_open()` 强指纹比对，原样保留 `open_digest()` 与 `fingerprint` 落盘 | 已闭环 |
| **DR-07** | **P2** | 评测集补充 RLS 区域撤销与 503/`ResourceUnconfirmed` 隔离验证 | 防止回归与边界漏测 | 已补入 E07 与 E08 评测用例清单 | 已闭环 |

---

## 3. 实施期注意事项（非阻断）

1. `query_database_live` 与 `verify_open` 执行了 `SET LOCAL search_path = pg_catalog`，查询 `tenant` / `order_header` / `allowed` 时必须使用 `psycopg.sql.Identifier` 显式加 schema 前缀；若所有 RLS 启用表均为租户级策略 `allowed(tenant_id, NULL::bigint)`（不含 `region_id`），免查 `order_header` 避免仅授权维表的角色被误拒。
2. `commands.py` 调用 `store.record_command` 时严格遵循 `runtime/store.py:258` 签名：`store.record_command(tx, context, command.request_id, kind, payload, session.id, run.id, result)`。
3. 编码完成后执行 `pnpm.cmd contracts:check` 以及 `apps/agent` 的 `lint`、`typecheck` 与全量 `test`（重点确认 `test_document_tools.py`、`test_semantic_governance.py`、`test_run_scheduler_integration.py` 零回归）。
