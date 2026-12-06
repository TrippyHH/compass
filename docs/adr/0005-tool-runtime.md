# 0005 · M4 工具执行切片

日期：2026-12-06。状态：active。依据：第 18 课 [PRD](../../mai-specs/986-lesson-18-tool-runtime/spec/PRD.md) 与[方案](../../mai-specs/986-lesson-18-tool-runtime/design/TECH_DESIGN.md)。

## 背景

当前 Agent 在单一 Runtime 中直接分派 Retail、Todo、提交与 Workflow；没有统一工具注册/策略/审批，也没有 Sandbox、Artifact 或 MCP。第 18 课接入本机 OpenSandbox Docker runtime；NFS 与 MCP 仍不在本分支。

## 决策

1. 新工具走 ToolRegistry → preflight（注册/参数/审批）→ 预算 → Dispatcher → handler。
2. 外部写入/未知副作用一律 approval_required；审批在 handler 前抛 RunWaiting，整批任一待审零派发。
3. Python 分析启用 @@COMPASS_SANDBOX_ENABLED@@ 时通过 OpenSandbox SDK 创建独立 Docker Sandbox；代码/输入/输出/时长/文件数有界，结束时 @@destroy()@@；Artifact 字节登记在 Run 内。
4. 未启用 Sandbox 时保留本地子进程仅用于单元测试；生产应启用 OpenSandbox。当前未接 NFS 工作卷、完整网络策略与跨进程 Artifact。
5. 批次 Dispatcher 支持 serial/parallel 与失败停止/继续；Executor 主循环暂仍串行。
6. Retail 保留既有分支，未迁移；MCP、NFS 与审批恢复不实现，因此 AC-09～AC-11、AC-13 未交付。

## 影响

- 新增 ArtifactView / RunApprovalView 契约与 Web 卡片；RunWaiting 的 proposal 变为可选。
- OpenSandbox 默认镜像 @@python:3.12@@；绘图依赖需在镜像中预装，runner 只提供标准库执行。
- 部署配置在 @@deploy/sandbox/@@，Server 使用 Docker runtime 并通过 @@localhost:8080@@ 供本机 Agent 调用。
- 审批等待没有批准/恢复入口，动作不会执行。
- 未新增数据库迁移。

## 验证

Agent 270 passed / 2 skipped；真实 OpenSandbox 测试 1 passed；Web 86 passed；lint/typecheck 通过。真实 Retail、NFS、MCP、浏览器待验。
