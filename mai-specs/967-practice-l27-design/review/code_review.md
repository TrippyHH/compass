# 967 代码评审

[简报](../BRIEF.md) · [设计评审](design_review.md) · [测试计划](../test/TEST_PLAN.md) · [业务验收](../test/ACCEPTANCE_REPORT.md) · [评测原始数据](../test/TOOL_EVAL.json)

## 范围和结论

基线 `practice/L26@3286004`，评审分支 `practice/L27`。审查提交 `f7138722b68dcc135a4cab4c7170c40808d53043`（136 个文件，新增 26,035 行，删除 2,180 行，含设计附件和生成契约）。逐项对照 PRD 的 AC-01 至 12，审查 Agent、Web、生成契约、测试和运行证据。设计附件只作来源资料。评审为本地自审，未使用官方实现或官方验收答案，也未代替人工批准上线。

## 发现与复评

| 级别 | 触发条件与影响 | 修复及复验 |
| --- | --- | --- |
| P0 已关闭 | 工作阶段通过授权，交付前撤权。复用回放窗口的能力缓存会导致首段内容在过期权限下发出。 | [model_step.py 第 426 行](../../../apps/agent/src/compass_agent/context_runtime/model_step.py#L426)在回答阶段重新查询实时能力并核对来源。工作调用后撤销权限，未发送正文且无第二次模型调用。 |
| P0 已关闭 | 共享 Worker 发布增量时绕开投影租约会破坏流完整性，恢复时出现 `stream_data_lost`。 | [redis_stream.py 第 261 行](../../../apps/agent/src/compass_agent/runtime/redis_stream.py#L261)对增量使用发布租约及原子写入。[真实审批恢复](../../../apps/agent/tests/test_l27_acceptance_integration.py#L544)用新进程接管，复核绑定、历史来源、周报版本、最终消息。 |
| P1 已关闭 | SC-33/37/39 在路由中可以被标记为 existing，从而绕过新回答阶段。缺少工具能力也应避免向模型提交声明。 | [service.py 第 369 行](../../../apps/agent/src/compass_agent/runtime/service.py#L369)归一化直答路径。四组模型各一次请求，工具数为零且均收到两段正文。 |
| P1 已关闭 | 旧收口裁剪首尾空白会改变 Unicode 引用位置。无表格时向冻结的结果赋值会触发内部错误。 | [turn.py 第 209 行](../../../apps/agent/src/compass_agent/runtime/turn.py#L209)保留原文。[answer.py 第 121 行](../../../apps/agent/src/compass_agent/context_runtime/answer.py#L121)复制结果后附提示。真实流拼接与持久正文一致，前端拒绝摘要不匹配和区间重叠。 |
| P1 已关闭 | 改造工具接口后，原子任务和查询测试替身仍使用旧参数，无法真实验证接管与并发。 | 修订替身的协议、查询关键字和证据上报，保留物理调用次数、完成顺序、归属及未授权证据过滤断言。旧阶段的 80 个上下文样本显式走协议 2。 |
| P2 已关闭 | 工具选择器继承纵向标签样式，居中输入框上方的浮层被页头遮挡。 | [选择器样式](../../../apps/web/src/components/tool-picker.css)限制浮层高度并让徽标独占一行。浏览器增加首个分组的命中位置检查，两个宽度都通过。 |

## 契约与风险检查

1. [PromptOps 第 87 行](../../../apps/agent/src/compass_agent/promptops/structured.py#L87)针对结构和示例执行服务端验证。模型输入经[适配器](../../../apps/agent/src/compass_agent/tools/normalize.py)转成内部参数，不将模型传入的租户、工作区或幂等键当成授权。时区和会话模型取自受信任快照。
2. [SQL 路由第 358 行](../../../apps/agent/src/compass_agent/tools/builtin/database_query/__init__.py#L358)在已获准的候选集内核实可见关系，重名不自动选库。真实只读角色验证列错误修正、行范围及无权对象处理。[错误回执](../../../apps/agent/src/compass_agent/tools/feedback.py)限制候选长度，并区分 Python 代码上限与数据上限。
3. [组装器第 82 行](../../../apps/agent/src/compass_agent/tools/assembler.py#L82)分别限制注册、单步与手选数量。[分发器第 144 行](../../../apps/agent/src/compass_agent/tools/dispatcher.py#L144)拒绝本步不可见工具。[冻结目录第 220 行](../../../apps/agent/src/compass_agent/runtime/journal.py#L220)校验版本和策略。权限过滤只向回看界面提供计数。核对普通成员、无人值守任务、子任务和选择 12 个扩展的边界。
4. [证据生成](../../../apps/agent/src/compass_agent/context_runtime/answer.py)仅用成功回执，过滤控制项和重复内容。引用可以追溯到获准的快照，角标校验本身不能证明模型对材料的概括一定正确。CSV 经单元格处理，表格不完整时明确提示，不虚构附件。
5. [工具轨迹](../../../apps/web/src/features/contextops/trace.tsx#L37)兼容旧记录。[Web 请求](../../../apps/web/src/server/http/analysis-run-handler.ts#L60)与 [Agent 请求](../../../apps/agent/src/compass_agent/schemas.py#L579)均检查选择结构。选择整个 MCP 连接时页面按已知策略估算槽位，实际发现的工具数量以服务端二次限制为准。

## 验证与交付判断

- `pnpm check` 退出 0，16/16。`pnpm build` 退出 0，6/6。两项命令均从仓库根目录执行，检查使用与待提交代码内容相同的隔离工作树。检查快照 `e05f3478904999ff7a70394366272e9551d05963` 至受审提交只增加业务验收、简报状态与设计复核，无源码差异。`git diff --check` 无错误。
- Agent 集成 167 项通过，默认跳过的三项在隔离环境分别通过。L27 最新 9 项专项集成、Web 10 项浏览器测试均通过。PostgreSQL 提示词发布等 69 项另跑通过。可选 Hook 入口不齐，13 项脚本测试跳过，详见[运行命令和复验范围](../test/ACCEPTANCE_REPORT.md)。
- 数据库结构与依赖版本未改。服务启动曾提示既有 Next.js 版本有安全更新，建议单独审查升级范围和兼容性。未验证付费供应商首字、费用或线上缓存命中。评测对照只用于机制诊断，B 组首轮成功率下降与空参对照结果在报告中保留。

本轮复评未发现未关闭的 P0 或 P1 问题。PRD 对应验证通过，代码评审结束，可推送至个人 `practice/L27`。不包含合并主干或生产部署。
