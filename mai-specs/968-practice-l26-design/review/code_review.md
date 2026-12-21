# 968 · 第 26 课 ContextOps 与上下文安全代码评审

[需求简报](../BRIEF.md) · [设计评审](design_review.md) · [实施记录](../IMPLEMENTATION.md) · [测试计划](../test/TEST_PLAN.md) · [验收报告](../test/ACCEPTANCE_REPORT.md)

## 结论

2026-12-22 复评，**建议合并到个人练习分支**。没有未关闭的 P0 或 P1。设计评审中的权限冲突、来源复核与派生权限问题已落实为服务端检查，发现的实现缺陷已经修复并复验。TC-01 至 TC-09 覆盖 [PRD](../spec/PRD.md) 的八条验收标准。评审流程结束，未执行向其他分支合并或生产发布。

## 比较范围

- `practice/L25` 与 `practice/L26` 的共同祖先为 `dc87c6ecb41ad9f566359ab0aa9ec01b202994fb`，同时是实现提交的直接父提交。依据课程 PRD 和[技术设计](../design/TECH_DESIGN.md)，对照个人 L25 代码和数据模型，未引用官方实现、测试或评审。
- 受评提交 `e09bf262ec9a32e56cbd3eb5f74295dfa5dffbd0`，Git 树为 `45099409639cc83ea42ba9caf1918b683c1204c3`。执行 `git diff --stat dc87c6e e09bf26` 可复查 110 个文件，新增 41,941 行，删除 9,344 行。范围含 Agent、Web、测试、契约、数据库、说明与个人需求档案。生成产物以源声明、重新生成和一致性检查为主要依据。
- 提交前逐项核对暂存区、未暂存修改及未跟踪文件。验收报告的补测记录归入暂存区后，`git write-tree` 与上述树一致，另两类为空。实现提交后工作区干净，`git diff --check` 通过。本报告随后独立提交，排除本报告即可复现受评范围。

## 已解决的关键问题

| 等级与状态 | 触发条件及影响 | 修复和复验 |
| --- | --- | --- |
| P0 设计风险已解除 | 接口表将 `runtime_usage` 与全局功能并列。若沿用该用途，租户管理员可能得到平台管理能力。仅隐藏入口也挡不住直接请求 | 以 PRD BR-07 为准。[BFF](../../../apps/web/src/server/http/contextops-handler.ts#L59) 从登录态重建身份，[授权服务](../../../apps/web/src/server/modules/models/application/authorize.ts#L43) 复核平台身份，[Agent 查询](../../../apps/agent/src/compass_agent/context_ops/queries.py#L36) 强制成员只读本人。[真实数据库测试](../../../apps/web/tests/integration/foundation.integration.ts#L189) 同时验证互斥入口、完整目录与直接访问 403。TC-03、05 通过 |
| P0 设计风险已解除 | 来源在编译后撤权、权限服务超时或审计故障时，单凭引用解密会泄露材料。关联样本还可能绕过过期策略 | [快照读取](../../../apps/agent/src/compass_agent/context_ops/snapshots.py#L49) 按租户、工作区、会话及有效期过滤，复核全部来源，[先提交审计再解密](../../../apps/agent/src/compass_agent/context_ops/snapshots.py#L79)。[回放](../../../apps/agent/src/compass_agent/context_ops/snapshots.py#L132) 另验管理员身份。TC-06、08 证明失权 403、普通过期 409、授权或审计故障 503 |
| P1 已修复 | 本课初版遗漏嵌套 JSON 的独立 `token` 键，重复处理 Bearer 文本又会重复计数。前者可能导致样本携带凭据，后者会夸大命中数 | [脱敏器](../../../apps/agent/src/compass_agent/context_security/redactor.py#L63) 按键和结构化叶值处理，跳过已打码内容。首次失败的独立探针原样复跑，8 组凭据、幂等性、Badcase 备注及合法订单号均通过 |
| P1 已修复 | 同一轮多个已关闭工具批次的序号都为 0，按该序号分组会在离线预算变化时错误地一起恢复或丢弃 | [候选保护](../../../apps/agent/src/compass_agent/context_runtime/pipeline.py#L171) 依输入顺序分组并保留来源，重用安全判定。[回归用例](../../../apps/agent/tests/test_contextops.py#L104) 验证分组、依赖去重与阻断项。选择、压缩及本课专项 29 项通过 |
| P1 已修复 | 新投影直接读取旧传输对象没有的 `checked` 或恢复步骤没有的 `model_call_id`，可能使原可接管的任务失败。另发现个人 L25 直接路由按资产文件绑定会漏掉 JEV 模板 | [装配结果](../../../apps/agent/src/compass_agent/context_runtime/model_step.py#L359)与[步骤关联](../../../apps/agent/src/compass_agent/context_runtime/model_step.py#L467)允许可选字段缺失。[路由](../../../apps/agent/src/compass_agent/routing/service.py#L358) 从发布包的逻辑成员选择模板。旧步骤接管、路由、PromptOps 和三轮本机模型回归均通过 |

## 验收依据与反例

| PRD | 检查对象 | 证据 |
| --- | --- | --- |
| AC-971-01 | [Span 父级](../../../apps/agent/src/compass_agent/observability/context_spans.py#L8)与[有界投影](../../../apps/agent/src/compass_agent/context_ops/recorder.py#L23) | TC-02 真实 Langfuse 读回 5 节点与 3 项分值。128 槽满、写失败与导出关闭均未阻断业务 |
| AC-971-02、03 | [控制台](../../../apps/web/src/features/contextops/trace.tsx)与[按 Run 汇总](../../../apps/agent/src/compass_agent/context_ops/queries.py#L283) | TC-03 至 05 从回答进入对应 Run，三轨定位 885 ms。不同时间窗、异常下钻、空分母、本人过滤、窄屏及伪造参数均已核对 |
| AC-971-04、05 | [在线保护](../../../apps/agent/src/compass_agent/context_security/guard.py#L100)与[持久化集成](../../../apps/agent/tests/test_contextops_integration.py#L113) | TC-01、06 复核跨域阻断、正常纠偏、派生权限并集、密文及审计事务。50 条混合候选的本机同步检查 P95 为 2.194 ms |
| AC-971-06 | [身份复核](../../../apps/agent/src/compass_agent/api/contextops.py#L138)与[只读分派](../../../apps/agent/src/compass_agent/context_ops/mcp_server.py#L50) | TC-07 限定 4 个工具，未知方法和非法参数被拒绝，12 次可识别身份的调用对应 12 条审计 |
| AC-971-07 | [冻结判决和组预算](../../../apps/agent/src/compass_agent/context_ops/replay.py#L4)与[浏览器操作](../../../apps/web/tests/e2e/contextops.spec.ts#L76) | TC-08 基准一致，调参可恢复指定口径，阻断项不能复活。无出站调用或业务表写入。点击至差异可见分别为 368 ms 和 159 ms，Token 按 UTF-8 字节上界估算 |
| AC-971-08 | [迁移源](../../../apps/agent/migrations/versions/0020_context_ops.py#L11)、[清单](../../../apps/agent/db/main/sql/manifest.json)和[升级测试](../../../apps/agent/tests/test_contextops_integration.py#L51) | TC-09 旧迁移和旧区间 SQL 未改。新增 19 条到 0020 的升级路径。空库及 0019 的原生、SQL 四种组合和独立副本恢复已验证。Web 未直连 Agent 业务库 |

## 工程验证和剩余风险

- `pnpm check` 16/16、`pnpm build` 6/6，契约、SQL 漂移及冒烟检查通过。Web 集成 32 项，Agent 集成 160 项，另 3 项条件集成和 8 项 PromptOps PostgreSQL 测试均在隔离环境补跑通过。Chromium 3 项通过，最终构建再次验证两个控制台角色。各组覆盖有重叠，详见[验收记录](../test/ACCEPTANCE_REPORT.md)。
- **P2，非阻断。** [查询](../../../apps/agent/src/compass_agent/context_ops/queries.py#L173) 会读取时间窗内所有匹配 Run，再关联明细并分页。大工作区下请求内存及数据库参数量可能随命中数增长。本次未验证生产容量。上线前建议对 30 天大样本记录延迟与峰值内存，列表优先下推分页，统计独立聚合，并比对异常过滤与整条 Run 的结果。
- 根工具有 13 项格式钩子测试因基线缺少对应脚本及客户端配置而跳过。工作区格式检查通过。框架启动日志对 Next.js 16.4.1 发出安全升级提示，沿用 L25 锁定版本，生产部署前需核对适用范围并验证升级。浏览器用隔离投影，Chat 深链使用受控响应，真实 Agent 运行与本地遥测另测。没有调用付费模型或验证供应商账单。
