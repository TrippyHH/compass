# 0003 · 第 16 课受控自主执行

日期：2026-12-06。状态：active。依据：第 16 课 [PRD](../../mai-specs/988-lesson-16-autonomous-harness/spec/PRD.md) 与 [技术方案](../../mai-specs/988-lesson-16-autonomous-harness/design/TECH_DESIGN.md)，方案评审见 [design_review](../../mai-specs/988-lesson-16-autonomous-harness/review/design_review.md)。

## 背景

第 15 课已交付进程内同步 ReAct Run：固定 `retail_sales` 工具、多轮工具闭环、SSE 进度、终止与 CSV。复杂经营诊断仍缺少显式步骤依赖、关键结论核验、确定性预算与停止条件。第 16 课在同一 Run 内核上增加 Todo 规划、独立验证、AutonomyBudget、StopPolicy 与人工移交，并让 Chat 展示计划、进程和临时查数。

## 决策

1. **同一循环，增加协调层**：保留 `AgentExecutor`、`RunControl`/`RunRegistry`、`ModelService`/`ReliableExecutor` 与 SSE；新增 `ControlledRun` 负责计划、验证、预算与停止判断。模型仍按轮选择动作，不引入第二套执行内核或图引擎。
2. **计划协议**：单一 `todo_write` 工具，`action=replace|select|complete|skip` + `expectedVersion` 做乐观并发。Runtime 校验事项 ID、依赖存在与无环、终态不可移除、依赖满足与当前选中状态；拒绝时保留上一有效版本并同 ID 回填原因。计划与执行记录只存当前 Run 内存。
3. **独立验证**：`submit_analysis` 提交 `conclusion + claims + sourceQueryIds`；Runtime 按规则（来源存在且成功、时窗匹配）、Schema（结构）与工具结果（金额/排名逐条对照）三层验证。事项完成要求本 Run 有成功工具结果；中途建立计划可复用已有观察。普通回答在本 Run 有零售结果且正文含金额或比例时被拒绝，要求改走 `submit_analysis`。
4. **预算**：`AutonomyBudget` 在派发前检查步数、工具次数、Token、费用；模型调用前按输入字节与输出上限预留 Token/费用，回执后按逻辑调用聚合用量结算；缺失用量保留预留并单独计数。四类耗尽对应独立错误码。
5. **停止策略**：连续执行失败、同参数重复调用、连续无进展、单次执行超时、总期限与证据冲突分别处理；仅改写标题/顺序不计进展。证据冲突命中 `COMPASS_AUTONOMY_HANDOFF_ON` 时返回 `handoff` 终态，交还控制权并保留已验证步骤。
6. **本次约束**：Run 入参增加 `constraints.plan/maxSteps/timeoutSeconds`，默认 6 轮 / 180 秒；`max_steps`/`timeout_seconds` 可为 `null` 表示不限，也接受任意正整数。`plan=required` 或问题明确要求先列计划时，首个业务工具调用前必须有已接受计划与执行中事项。不限轮次/时限仍受工具、Token、费用与停止策略约束。
7. **临时查数**：`retail_catalog` 与 `retail_sql` 工具和 `GET /v1/analysis/retail/catalog`、`POST /v1/analysis/retail/query` 共用 `AdhocQueryService`。只接受单条 `SELECT/WITH`，使用同一精确绑定与专用只读角色，只读事务 + 5 秒语句超时，结果最多 50 行 / 4 KiB / 32 列。文本校验只是纵深防御，主控制是只读事务与受限角色。
8. **Chat**：计划浮条绝对定位在输入框上方，进度环、第 N/M 步与当前事项随计划快照更新；浮层 hover/click/Escape 展开收起且不推挤布局。过程卡展示入参/结果预览与用时；商品结果同时显示品名和 SPU；临时查数用对话框，不改变会话布局。

## 备选与被否理由

- **独立 Planner 模型或图执行**：会引入额外模型成本与第二套状态，当前 AC 只需运行时校验；留待第 17 课编排比较。
- **LLM 评审结论**：不可复现、成本高；当前以规则/Schema/工具结果三层满足 AC-03，叙述质量由提示词与人工验收。
- **持久计划/审批**：第 19 课范围；当前 Run 与 HTTP 请求同生命周期。
- **多工具拆分计划动作**：模型更易选错；单工具 + action 降低协议面。
- **黑名单作为 SQL 唯一防护**：可被绕过；改为只读事务、受限角色、语句超时与行/字节上限为主，文本校验只做快速拒绝。
- **并行工具/沙箱**：第 18 课范围。

## 影响与约束

- `compass.run` v1 追加事件与可选字段，不改既有字段；旧 BFF 不认识新事件，Web 与 Agent 必须同批发布。
- 计划、预算与验证状态不持久化；进程重启后原 Run 不可恢复（沿用第 15 课约束）。
- 不限轮次时事件量可持续增长；SSE 队列为 512，`seq` 不设固定上限，队列满时普通展示事件可能丢弃，终态与计划快照仍以最新事件为准。
- 费用按配置单价估算（默认 0 表示不启用），不读取供应商账单；真实计费仍需对账。
- `retail_sql` 直接查询绑定 schema；访问范围最终由专用只读角色的授权与 RLS 决定，部署方必须按最小权限配置。
- 临时查数文本校验会误拒部分合法 SQL（如包含关键字的值），课堂以只读安全为先。

## 验收

- 自动：Agent pytest（计划/预算/验证/停止/临时查数/端点）、Web vitest（事件归并/handoff/BFF 路由）、lint/typecheck、契约生成与漂移检查、构建。
- 本地受控：脚本化模型响应覆盖直接行动、先列计划、中途规划、依赖拒绝、验证失败后修正、四类预算耗尽、连续失败、重复调用、无进展、执行超时与人工移交；临时 SQL 用受控实现覆盖单语句、写操作拒绝与行/字节上限。
- 待环境：真实模型规划稳定性、真实发布库只读角色与 RLS、真实 PostgreSQL 临时查数、Compose 五应用、浏览器视觉与键盘验收（1440/375 像素）。
