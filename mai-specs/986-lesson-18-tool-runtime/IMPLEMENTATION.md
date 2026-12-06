# 986 实施记录

> 依据：[PRD](../spec/PRD.md)、[TECH_DESIGN](../design/TECH_DESIGN.md)、[方案评审](../review/design_review.md)｜日期：2026-12-06

## 交付

| 模块 | 文件 |
| --- | --- |
| 契约/注册/派发 | `tools/contracts.py`、`registry.py`、`dispatcher.py` |
| Python 分析 | `tools/runtime.py`、`tools/sandbox.py`、`apps/agent/python-runner/run.py` |
| Sandbox 部署 | `deploy/sandbox/sandbox.toml`、`deploy/sandbox/README.md`、Agent 依赖 `opensandbox==1.2.0` |
| Artifact | `tools/artifacts.py`、`RunCompleted.artifacts` |
| 审批等待 | `RunWaiting.approval`、`RunApprovalView` |
| Executor | 注册工具分派、Artifact 终态、审批 RunAbort |
| Web | Artifact 图片卡、审批等待卡、契约类型、主 Agent 运行策略页 |
| 测试 | `test_tools.py`、`test_autonomy.py`、Web `analysis-run.test.ts` |

## 设计偏差

1. Python 优先使用 OpenSandbox Docker Sandbox；未启用时保留本地子进程仅作单元测试回退。当前未接入 NFS 工作卷、完整网络策略与跨进程 Artifact。
2. 无 MCP 配置/发现/调用。
3. 无审批批准 API、恢复或副作用执行。
4. 批次只在 Dispatcher 实现单测，Executor 仍串行。
5. Retail 仍走既有 Executor 分支，未统一注册。
6. Artifact 存 Run 内存并随终态下发，不是跨进程持久化。

## 验证

| 检查 | 结果 |
| --- | --- |
| Agent pytest | 270 passed / 2 skipped（Sandbox 集成测试需 `COMPASS_SANDBOX_TEST=1`） |
| Web vitest | 88 passed（16 文件） |
| Agent/Web lint/typecheck | 通过 |
| Agent 离线 wheel/sdist | 通过 |
| Web build | 通过（Next 16 生产构建） |
| 契约/SQL/工作区 | 通过 |
| 真实 OpenSandbox | 通过：Docker 创建、Python 执行、PNG 登记、容器销毁；需本机 OpenSandbox Server |
| NFS/MCP/真实 Retail/浏览器 | 未执行 |

## UI 调整（2026-12-06）

分析对话移除计划/轮次/时限控件；复杂问题的多步标记自动触发计划。执行树修复嵌套列表竖排并统一置于“分析过程”标题下。轮次/时限移至 `capabilities-agent` 治理页，默认 6 轮/180 秒；当前按租户/工作空间保存在浏览器，租户级持久化待接入。

## 未完成

NFS、MCP、审批恢复、真实 Retail 验收、三类绑定并行与取消。不得以本切片宣称 AC-08～AC-11、AC-13 完成。

## 服务验收（2026-12-06）

Agent 与 Web 均启动并完成健康检查；直接调用 Agent 的 @@showcase=dynamic_workflow@@ 完成 4 个执行节点，终态 completed，验证后关闭服务。该次验收覆盖 Windows Selector 事件循环下的工作流子进程修复；OpenSandbox 另以真实 Docker Sandbox 测试通过。