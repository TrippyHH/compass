# 第 27 课实施记录

[简报](BRIEF.md) · [需求](spec/PRD.md) · [设计评审](review/design_review.md) · [测试计划](test/TEST_PLAN.md) · [验收](test/ACCEPTANCE_REPORT.md) · [代码评审](review/code_review.md)

个人分支 `practice/L27` 从 `practice/L26@3286004744d3f8905996c3a5bedc9e41eb77fa02` 创建。依据课程 `83557409c22f` 的 PRD 与设计，在个人仓库实现。沿用 L26 的历史筛选、结果压缩、原件回读、权限检查和运行轨迹。评测 A 组冻结自个人基线，生产代码没有读取评测集的入口。

## 工作流与改动

| 位置 | 行为 | 验证 |
| --- | --- | --- |
| [工具目录](../../apps/agent/src/compass_agent/tools/catalog_contracts.py)、[参数定义](../../apps/agent/src/compass_agent/tools/parameters.py)、[PromptOps](../../apps/agent/src/compass_agent/promptops/structured.py) | 19 个主工具与子任务报告使用精简声明。代码持有参数结构、治理和执行策略，文案及合规示例可独立发布。 | AC-01 |
| [参数适配](../../apps/agent/src/compass_agent/tools/normalize.py)、[数据查询](../../apps/agent/src/compass_agent/tools/builtin/database_query/)、[错误回执](../../apps/agent/src/compass_agent/tools/feedback.py) | 查询指标凭受控引用取数。单参数 SQL 只在授权连接内定位表，重名要求澄清。元数据过滤、候选列和明细共用只读权限。错误分开处理代码体积、查询数据体积和参数错误。 | AC-02、03 |
| [授权与发现](../../apps/agent/src/compass_agent/runtime/service.py)、[组装](../../apps/agent/src/compass_agent/tools/assembler.py)、[绑定](../../apps/agent/src/compass_agent/runtime/journal.py) | 注册容量 128，先判断身份、维护权及能力开关。手选扩展最多 12 个，按常驻、手选、场景去重并限制每步 32 个和 64 KiB。恢复时复用已冻结声明，核对资产、策略与权限。 | AC-04 至 08 |
| [模型调用](../../apps/agent/src/compass_agent/context_runtime/model_step.py)、[主循环](../../apps/agent/src/compass_agent/runtime/turn.py)、[交付](../../apps/agent/src/compass_agent/context_runtime/answer.py) | 工作阶段不向用户发送模型正文。同批交付给延期回执，独占收口后清除续写令牌，先复权再按普通或循证模板流式生成。引用按原文字符区间定位。Markdown 来自正文，CSV 和看板只用完整查询结果。 | AC-07、09 |
| [选择器](../../apps/web/src/components/tool-picker.tsx)、[运行轨迹](../../apps/web/src/features/contextops/trace.tsx)、[工具编辑](../../apps/web/src/features/promptops/tool-fields.tsx) | Chat 提交 `constraints.toolSelection`。前后端都限制扩展选择，未授权项只记录过滤数。轨迹兼容旧记录，治理标签只读。 | AC-05、06、10 |
| [专项用例](../../apps/agent/tests/test_l27_acceptance_integration.py)、[浏览器测试](../../apps/web/tests/e2e/tool-assembly.spec.ts)、[评测套件](../../apps/agent/tests/tool_eval/) | 通过真实 PostgreSQL、Redis、独立进程恢复和浏览器验证关键路径。合成题集在测试目录独立运行。 | AC-11、12 |

## 发布与恢复

- Web 与 Agent 共用更新后的 [OpenAPI](../../contracts/openapi.json) 和 [模型契约](../../contracts/model-contracts.schema.json)。鉴权响应缺少维护者标志时按无权限处理。
- 数据沿用运行配置、步骤回执与工具绑定的既有 JSONB。数据库仍为 `agent/main` 的 `0020`，无 DDL 或新部署凭据。本次范围按 PRD，保留个人沙箱隔离，不采用 [共享沙箱附录](design/SHARED_SANDBOX.md) 中的跨运行文件共享、单独迁移或外部付费实验。
- 已有环境需通过 PromptOps 预览、核对并发布新工具与回答模板。新运行依据已发布的策略摘要选协议 3。存量运行按冻结代次继续，禁止批量改写旧运行。撤回时先停止接收新协议运行，保留可完成在途任务的 Worker，再切回兼容发布版本。未执行线上发布、迁移或回滚。
- 恢复与交付仍需来源授权。检查点恢复对照原绑定，若权限或来源发生变化会阻止交付。对旧工作阶段的回归显式固定协议 2，协议 3 使用独立用例核对工作请求、实际流事件及终态原文。
