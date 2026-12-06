# 987 实施记录

> 依据：[PRD](../spec/PRD.md)、[TECH_DESIGN](../design/TECH_DESIGN.md)、[方案评审](../review/design_review.md)
> 日期：2026-12-06｜基线：第 16 课 95f31cf / Agent 0003

## 交付

| 模块 | 文件 | 状态 |
| --- | --- | --- |
| 资产表/迁移 | `models/entities.py`、`migrations/versions/0004_workflow_assets.py`、`db/main/sql/*` | 完成 |
| 资产服务/API | `workflows/assets.py`、`workflows/drafts.py`、`workflow_api.py` | 完成 |
| JS runner | `apps/agent/workflow-runner/run.mjs`、`workflows/script.py` | 完成（Node vm） |
| Profiles/三场景 | `workflows/profiles.py`、`service.py`、`weekly.py`、`skills/weekly-retail-review/` | 完成（确定性 profile） |
| Run 接入 | `runtime/executor.py`、`run_api.py`、`schemas.py`、`main.py` | 完成（showcase 路径） |
| 执行节点 | `RunExecutionNode` + `execution.node` | 完成（Workflow/Skill/SubAgent） |
| Chat | 三预设、保存卡、等待卡、执行树 | 完成 |
| 资产页 | `features/plugins/workflows.tsx`、page-catalog | 完成 |
| 容器 | `deploy/containers/agent.Dockerfile` 复制 Node | 完成 |

## 设计偏差

1. 使用 Node `vm` 而非 QuickJS WASM；guest 无 require/process，禁用代码生成，进程/源/帧/子任务/时间有界。第 18 课接强隔离。
2. SubAgent 为确定性 Retail profile，不启动额外模型；独立证据、并行与父子节点已实现。
3. 自动复用按业务关键词 + 首个兼容资产，资产未注册为模型工具。
4. 迁移 0004（当前 head 0003），不是课程 0007。
5. 固定提案仅直接/预设入口；综合分析中的工具入口未接。
6. 审批只有 RunWaiting，无持久恢复（第 19 课）。

## 验证

| 检查 | 结果 |
| --- | --- |
| Agent pytest | 259 passed / 1 skipped |
| Web vitest | 84 passed（16 文件） |
| Agent/Web lint/typecheck | 通过 |
| Agent/Web build | 通过（wheel/sdist、Next 16 生产构建） |
| contracts/db:sql:check | 通过 |
| 工作区边界 | 通过 |
| 真实 Retail/模型/浏览器 | 未执行 |

## 未完成

- AC-07/11/15 的模型目录/工具调用；AC-13 工具入口；AC-17/19 完整节点/MCP/Sandbox；真实环境验收。

## 失败终态诊断修复（2026-12-06）

连续失败停止时，StopPolicy 记录最后一次失败原因并写入 RunFailed.message；Verifier 对未知 sourceQueryIds 返回可用 retail_sales 调用 ID，并提示 retail_sql 结果不能作为 claims 来源；claims.period 可匹配来源的基准或对比时窗，金额按 paidCent/comparePaidCent 核对，排名错误给出期望顺序；观察结果新增 toolCallId；Web 失败文案优先展示服务端原因。这样页面不再只剩“连续执行失败，本次分析已停止”。