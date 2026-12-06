# 第 18 课 · 统一工具执行（本仓库适配）

> Feature 986｜来源：[PRD](../spec/PRD.md)｜基线：第 17 课 0004 与当前 Runtime｜状态：MVP 切片

## 1. 范围与差异

课程方案假设 `api/runtime/harness/tools` 分层、OpenSandbox + NFS、MCP 连接与审批恢复。当前分支已接入本机 OpenSandbox Docker runtime（`opensandbox==1.2.0`），但 NFS/MCP/审批恢复仍缺失；本方案实现可验证的 M4 核心，不用模拟结果替代未交付能力。

```mermaid
flowchart LR
  A["模型 Tool Call"] --> R["ToolRegistry"]
  R --> P["preflight: 注册/参数/审批"]
  P -->|待审| W["RunWaiting approval"]
  P -->|允许| B["预算/批次"]
  B --> D["ToolDispatcher"]
  D --> I["In-process: Retail 等旧路径"]
  D --> PY["OpenSandbox Python"]
  PY --> AR["ArtifactStore"]
  D --> E["tool events"]
```

## 2. 工具契约

| 类型 | 字段 |
| --- | --- |
| `ToolPolicy` | effect=read_only/local_artifact/external_write/unknown；approval=none/required |
| `ToolSpec` | 模型声明、策略、异步 handler |
| `ToolInvocation` | run/step/tool_call、可信上下文、预算、control、ArtifactStore |
| `ToolOutcome` | ok/empty/error、data、error_code、Artifacts |

Dispatcher 顺序固定：未知工具 → 参数 JSON/必填 → 副作用审批 → 预算准入 → handler。审批在 handler 之前，整批预检任一待审即零派发。批次支持 serial/parallel、最大并发、失败停止/继续，结果按原调用顺序返回。

## 3. Python 分析

- 输入 `{code, data}`，代码最多 20 KiB、data 最多 128 KiB；独立临时目录 + 子进程。
- 代码把结果赋给 `result`，图表写入 `output/*.png`；stdout 上限 16 KiB、最多 3 个文件、单文件 2 MiB。
- 父进程 30 秒超时杀进程；临时目录自动删除，登记的 Artifact 字节留在 `ArtifactStore`，可通过 `read_artifact` 读取。
- **限制**：当前是 Docker 计算 Sandbox，不是 NFS 持久卷；容器网络策略、完整 cgroup 配额与跨进程 Artifact 尚未完成。

## 4. 审批与 Run

`apply_budget` 声明 external_write/approval_required。Dispatcher 抛 `ApprovalRequired`，Executor 提交：

```json
{"status":"waiting","run_id":"...","wait_id":"...","approval":{"approval_id":"...","tool_name":"apply_budget","effect":"external_write","arguments_preview":"...","reason":"...","policy":"approval_required"}}
```

`RunWaiting.proposal` 变为可选，`approval` 与预算提案二选一；没有审批 API、批准执行或重启恢复，审批后动作不会在本切片执行。

## 5. 契约与前端

- `RunCompleted.artifacts` 增加有界 ArtifactView（id/name/media/size/sha256/step/tool_call/contentBase64）。
- Web 等待卡按 approval/proposal 二选一渲染；完成卡显示 PNG Artifact 网格；BFF 运行时校验继续使用生成 schema。
- Agent 工具列表新增 python_analysis/read_artifact/apply_budget，系统提示约束用途与审批。

## 6. 验证与未交付

| 项 | 状态 |
| --- | --- |
| 未知/非法参数零 handler | 通过 |
| 审批零派发/整批预检 | 通过 |
| serial/parallel 顺序与并发上限 | 通过 |
| Python 计算/PNG/读取/超时/错误分类 | 通过 |
| Agent/Web 全量 | 通过 |
| OpenSandbox Docker 执行/销毁 | 通过（真实 Docker） |
| NFS/cgroup/网络策略 | 未交付 |
| MCP 配置/发现/调用 | 未交付 |
| 审批批准/恢复 | 未交付 |
| 真实发布 Retail + 浏览器验收 | 未执行 |