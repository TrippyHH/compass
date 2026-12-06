# 986 方案评审

> 对象：[TECH_DESIGN](../design/TECH_DESIGN.md)｜需求：[PRD](../spec/PRD.md)｜日期：2026-12-06

## 结论

**有条件通过（M4 垂直切片）**。核心 Dispatch/审批/Artifact 路径可运行；OpenSandbox Docker 计算已接入，NFS 与 MCP 未交付，不能宣称 AC-02、AC-05、AC-06、AC-08～AC-11、AC-13 完整满足。

## 发现

| 优先级 | 发现 | 影响 | 处理 |
| --- | --- | --- | --- |
| P1 | OpenSandbox 已接入 Docker 计算，但无 NFS 工作卷、完整 cgroup/网络策略 | AC-04/05/06 的计算隔离有真实证据；AC-13 的 NFS 验收不成立 | 明确课堂切片边界；生产前补 NFS/网络策略 |
| P1 | 没有 MCP 配置、发现和调用 | AC-09/10/11 未交付 | 不伪造 MCP 结果；后续单独切片 |
| P1 | 审批只到 RunWaiting，没有批准 API/恢复 | AC-07 只有“零派发”一半 | 第 19 课接恢复 |
| P1 | 批次只在 Dispatcher 单测，Executor 主循环仍串行 | AC-12 部分 | 记录偏差；后续接批次调度 |
| P2 | 新工具走 Registry，Retail 仍走旧分支 | AC-01 的“统一”不完整 | 保留旧路径回归，逐步迁移 |
| P2 | Artifact 存在 Run 内存并随终态下发 | 不是跨进程/NFS 持久化 | AC-13 未交付 |

## 复核条件

1. 交付说明与测试计划逐项列出 AC 未满足项。
2. 禁止把 Docker runtime 描述为 NFS，把内存 Artifact 描述为跨进程持久化。
3. 真实 Retail、Docker/NFS、MCP 夹具与浏览器未执行前保持待验。

## 需求—设计—验证

| AC | 当前证据 | 状态 |
| --- | --- | --- |
| AC-01 | Registry 未知/非法/审批测试，Python 合法调用 | 部分（Retail 未走 Registry） |
| AC-02 | 既有 Retail 测试 | 未按 M4 真实库验收 |
| AC-03 | OpenSandbox Python + PNG + Artifact 读取 | 部分（无真实 Retail/NFS） |
| AC-04/05/06 | 批次上限、Python 超时、文件限制 | 部分 |
| AC-07 | apply_budget 零派发 RunWaiting | 部分（无批准恢复） |
| AC-08 | OpenSandbox Docker 运行/销毁 | 部分（无 NFS/完整选型记录） |
| AC-09/10/11 | 无 MCP | 未交付 |
| AC-12 | Dispatcher serial/parallel 单测 | 部分 |
| AC-13 | 无 Docker/NFS | 未交付 |