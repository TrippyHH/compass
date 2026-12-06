# 986 代码评审

> 对象：本次 M4 工作区变更｜日期：2026-12-06

## 结论

**有条件合并**。未发现既有 M1/M2/M3 回归；P1 是课程主线未交付的隔离/MCP/恢复能力，必须保留在交付说明。

## 发现

| 优先级 | 发现 | 证据 | 处理 |
| --- | --- | --- | --- |
| P1 | OpenSandbox 已接入，但无 NFS/完整网络策略 | `tools/sandbox.py`、`deploy/sandbox/` | 每次调用创建并销毁 Docker Sandbox；NFS/跨进程 Artifact 未交付 |
| P1 | 无 MCP 配置、发现、调用 | 无 `tools/mcp/` | 不伪造 AC-09～11 |
| P1 | 审批只有 RunWaiting，无批准/恢复 | `RunApprovalView` | 动作零执行；第 19 课接持久审批 |
| P1 | 批量并行只在 Dispatcher，主循环串行 | `dispatcher.py` | 单测覆盖；AC-12 部分 |
| P2 | Retail 仍走旧分支 | `executor._dispatch` | 旧路径回归通过；统一迁移后续 |
| P2 | Artifact 仅 Run 内存 | `ArtifactStore` | 清理后同 Run 可读；跨进程/NFS 未交付 |

## 核对

- 未知工具、非法 JSON/缺参在 handler 前拒绝；审批在预算和 handler 前。
- 批次整批预检，任一待审零派发；serial/parallel 结果按原顺序。
- Python 临时目录自动删除，Artifact 字节保留；PNG 签名/大小/数量校验。
- `RunWaiting` 二选一 validator；Web 审批卡与 Artifact 图通过类型/测试。
- Agent 270 passed / 2 skipped（另真实 Sandbox 测试 1 passed）；Web 86 passed；lint/typecheck 通过。

## 未验证

NFS-Ganesha、MCP 夹具、批准恢复、真实 Retail、浏览器/390 px。