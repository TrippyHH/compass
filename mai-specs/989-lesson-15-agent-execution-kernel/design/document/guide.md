## 目标

Agent Run 是唯一业务推理入口。浏览器调用 `POST /api/web/v1/analysis/runs`，BFF 调用 `POST /v1/analysis/runs`。旧单次推理 POST 下线，平台模型管理、Provider 诊断和调用记录查询继续可用。

## 执行架构

```diagram-svg 从分析 Chat 到 Agent Run 与 Retail
<svg viewBox="0 0 530 230" role="img" aria-labelledby="hero-title hero-desc" id="run-overview" xmlns="http://www.w3.org/2000/svg">
  <style>
    #run-overview { font-family: system-ui, "PingFang SC", "Microsoft YaHei", sans-serif; }
    #run-overview .track { fill: none; stroke: #dce4db; }
    #run-overview .route { fill: none; stroke: #245847; stroke-width: 2.5; }
    #run-overview .arrow { fill: #245847; }
    #run-overview .node { fill: #fff; stroke: #dce4db; stroke-width: 1.5; }
    #run-overview .node-primary { fill: #edf2eb; stroke: #245847; stroke-width: 2; }
    #run-overview .node-kind { fill: #5d6b64; font-size: 15px; }
    #run-overview .node-label { fill: #172c25; font-size: 21px; font-weight: 650; }
  </style>
  <title id="hero-title">从分析 Chat 到 Agent Run 与 Retail</title>
  <desc id="hero-desc">
    Web Chat 通过 BFF 授权进入进程内 Run，顺序访问 LLM Runtime 与 Retail。
  </desc>
  <defs>
    <marker id="hero-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
      <path class="arrow" d="M0 0 L8 4 L0 8 Z"></path>
    </marker>
  </defs>
  <path class="track" d="M18 43H512 M18 187H512 M265 16V214" stroke-dasharray="4 5"></path>
  <path class="route" d="M145 116H186" marker-end="url(#hero-arrow)"></path>
  <path class="route" d="M342 116H382" marker-end="url(#hero-arrow)"></path>
  <rect class="node" x="14" y="81" width="130" height="70" rx="10"></rect>
  <rect class="node-primary" x="187" y="69" width="155" height="94" rx="12"></rect>
  <rect class="node" x="384" y="81" width="132" height="70" rx="10"></rect>
  <g text-anchor="middle">
    <text class="node-kind" x="79" y="105">Web · BFF</text>
    <text class="node-label" x="79" y="131">分析 Chat</text>
    <text class="node-kind" x="265" y="105">顺序推进 · 可终止</text>
    <text class="node-label" x="265" y="131">Agent Run</text>
    <text class="node-kind" x="450" y="105">模型与只读 SQL</text>
    <text class="node-label" x="450" y="131">执行资源</text>
  </g>
</svg>
```

一次发送建立一个 Run，进度、回答和文件沿原请求交付。

```mermaid 分析 Chat 到 Retail 的执行架构
flowchart TD
    accTitle: 分析 Chat 到 Retail 的执行架构
    W["分析 Chat"] -->|"发送任务 / 终止请求"| B["Web BFF · 会话与工作区授权"]
    B -->|"可信主体 + 私有 HTTP"| A["Agent Run API"]
    A --> R["进程内 Run 控制与 AgentExecutor"]
    R -->|"按 Step 调用"| M["ModelService · LLM Runtime"]
    M --> P["模型供应商"]
    R -->|"固定工具 · 参数校验"| Q["Retail 查询 / CSV"]
    Q -->|"只读登录 · RLS"| D["Retail PostgreSQL"]
    R -->|"安全事件与唯一终态"| A
    A -->|"当前请求 SSE"| B
    B -->|"校验后转发 SSE"| W
```

BFF 完成授权后调用 Agent。Run 按轮组织既有 LLM Runtime 和固定 Retail 工具。

采用同请求 SSE 和单独的停止 POST。运行态在一个 Agent 进程中，模型层继续负责能力、可靠执行和调用记录。

## 两个运行检查点

模型持续选择下一动作。Run 在调用派发前与终态提交前集中检查。

```mermaid 派发前与提交前检查
flowchart TD
    accTitle: 派发前与提交前检查
    N["下一次模型调用或工具动作"] --> D{"派发前检查"}
    D -->|"放行"| X["模型调用或受限工具执行"]
    D -->|"停止或到期"| T["清理并提交停止终态"]
    D -->|"工具参数或权限校验失败"| O["按调用 ID 回填观察"]
    X -->|"模型返回工具调用"| N
    X -->|"工具结果或可回传错误"| O
    O --> N
    X -->|"候选最终结果"| C{"提交前检查"}
    C -->|"通过"| S["提交唯一成功终态"]
    C -->|"停止、到期或清理未确认"| T
    C -->|"候选答案无效"| F["提交失败终态"]
```

派发前保护下一次调用，提交前保护唯一终态。可处理的工具失败按调用 ID 回到模型。

| 检查点 | M1 位置与职责                                                                                                                                                                                                  | M2 沿同一位置增加的规则                                                                                                                                        |
| ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 派发前 | `RunControl.perform()` 在活动任务登记前检查 Run 状态与绝对期限。`AgentExecutor` 在每条 ToolCall 前检查停止，再校验工具名、参数与可信绑定。路由内各分类调用也在准备前检查；模型层的实际尝试沿用已有期限与取消。 | 下一次模型或工具调用前执行 Run 预算和停止规则。有计划时，校验模型选定 Todo 的依赖及派发条件。                                                                  |
| 提交前 | `AgentExecutor.run()` 校验模型完整结束、非空最终回答和有界文件，形成候选。`RunControl.commit()` 在同一无 `await` 区间复核截止时间、停止与清理状态，裁决并登记唯一终态。先受理的停止或已到期的 Run 走收尾状态。 | 关键 Todo 完成及最终经营结论由独立 Verifier 检查。`submit_analysis` 校验失败时回填工具观察，模型在允许继续时自行重查或修订计划。通过验证的候选仍走原终态裁决。 |

[查看 RunControl 检查代码](#code-13) · [查看 ReAct 调用位置](#code-15)

## 流式数据包协议

Agent 到 BFF、BFF 到 Chat 共用 `compass.run` v1。请求 ID 和 Run ID 沿两段流传递，BFF 给下游重新编号。

```mermaid 两段 Run 流的收包与转发
sequenceDiagram
    accTitle: 两段 Run 流的收包与转发
    participant A as Agent
    participant B as BFF
    participant W as Chat
    A-->>B: run.started seq=1
    B-->>W: 验证首包后下发 run.started seq=1
    A-->>B: 单包或批次进度 seq=2..5
    Note over B: 按序校验，限时攒包，转译可选扩展
    B-->>W: stream.batch seq=2
    A-->>B: run.finished seq=6
    A-->>B: 干净 EOF
    B-->>W: run.finished seq=3，关闭响应
    Note over W: 按序展开批次，干净 EOF 后提交
```

启动包立即下发。BFF 可以攒包并转译进度。两端都等各自流的干净 EOF 后确认终态。

| 数据包                         | 处理规则                                                                          |
| ------------------------------ | --------------------------------------------------------------------------------- |
| `run.started` / `run.finished` | 独立发送。完成态携回答及可用文件。                                                |
| `stream.batch`                 | 只收有序进度，最多 16 项、32 KiB 或 100 ms。页面展开并校验后更新卡片。            |
| `stream.extension`             | 读端跳过未知的可选扩展。BFF 通过显式转译和公开 Schema 输出扩展。v1 拒绝必识扩展。 |

```json 查看 v1 包信封
{
  "protocol": "compass.run",
  "version": 1,
  "requestId": "00000000-0000-4000-8000-000000000001",
  "runId": "00000000-0000-4000-8000-000000000002",
  "seq": 1,
  "event": { "type": "run.started", "payload": {} }
}
```

[BFF 与 Chat 接入代码](#code-18)

## Agent Runtime · UML 类型设计

`AgentDefinition` 定义角色与工具，`AgentExecutor` 编排一次请求。`RunControl` 持有生命周期与活动任务，`AgentState` 持有运行内容，控制请求通过 `RunRegistry` 查找当前 Run。

### M1 Agent Runtime 完整类图

橙色框是本课新增的类型与模块，绿色框是沿用的模型执行与消息类型。点击「放大图表」查看完整关系。

{{code:m1-runtime-overview}}

### 执行组件与依赖

{{code:m1-runtime-execution}}

AgentExecutor 组合代码内定义、上下文模块、现有模型服务和固定 Retail 工具。Registry 索引每个活动 Run 的控制器。

### 一次 Run 的数据关系

{{code:m1-runtime-state}}

Runner 独占 AgentState 写入权。Step 按调用 ID 配对 ToolCall 和 ToolResult。RunControl 一次提交 RunResult。

[查看 Python 类型骨架](#code-12)

## 设计模式

| 模式               | 应用位置与目的                                                                                                                                           |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 编排器             | `AgentExecutor` 用显式 ReAct 循环组织模型、顺序工具调用和观察回填。上下文组装、模型执行和 SQL 各自维护业务规则，主循环负责推进顺序与失败收口。           |
| 有限状态机与单写者 | `RunControl` 集中处理运行、停止与唯一终态。取消入口与 Runner 在同一事件循环通过无 `await` 的状态转换裁决先后，活动阶段有独立的取消与清理回执。           |
| 适配器             | 复用 LLM Runtime 的 `ProviderAdapter` 屏蔽供应商差异。Retail 模块把 `ToolCall` 转成固定 SQL 的类型化参数，将查询结果投影为模型观察、页面摘要与可选 CSV。 |
| 依赖注入与组合     | 在 `run_api.py` 装配定义、现有模型服务及窄签名 Retail 查询函数。受控测试可替换外部调用。编排类和工具模块均采用直接组合。                                 |

## 持久化边界

**新增表 0 张，迁移 0 个。** 每次 Run 依附当前 HTTP 请求与 Agent 进程。第 19 课的持久 Run 和 Checkpoint 承担跨请求等待与重启恢复。

| 数据                      | 本期落点                                                                                                                                       |
| ------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| Agent 模型调用            | 现有 `model_call` 继续记录分类和每个模型 Step 的调用元数据，`model_provider` 提供模型配置。Run 与这些调用通过 `modelCallId` 和结构化事件串联。 |
| Run、Step、续接和导出候选 | Agent 进程内存。结束后只保留短期终态摘要，进程重启后不可查询或恢复原 Run。                                                                     |
| Web 对话和下载            | 现有 Web 数据库继续承载会话和权限。对话、回答和 CSV 引用在当前页面会话中。                                                                     |
| 经营数据                  | 读取既有 Retail PostgreSQL 表和 RLS，沿用发布工具管理的数据版本。                                                                              |

## Retail 查询与文件

```mermaid 渠道与商品的查询路径
flowchart TD
    accTitle: 渠道与商品的查询路径
    P["受限工作区 + a_east 登录"]
    V["只读事务 / RLS 自检"]
    F["渠道商品日汇总 · 最新版本"]
    C["渠道汇总"]
    S["指定渠道商品拆分"]
    O["带原调用 ID 的观察"]
    A["成功终态中的一份 CSV"]
    P --> V --> F
    F --> C --> O
    F --> S --> O
    S --> A
```

先比较渠道，再由模型选择渠道查询商品。CSV 来自该 Run 成功的商品查询。

课堂样本使用华东只读身份。实付金额按上海业务日和最新发布版本聚合。文件最多 200 行和 128 KiB。

## 停止与清理

```mermaid 停止请求与原进度流
sequenceDiagram
    accTitle: 停止请求与原进度流
    actor U as 分析 Chat
    participant B as Web BFF
    participant A as Agent Run
    participant X as 模型 / Retail
    A-->>U: 原流先发 run.started
    A->>X: 派发当前阶段
    U->>B: POST cancel
    B->>A: 重验权限，转发主体与 Run ID
    A-->>B: 202 accepted / 200 already_terminal
    B-->>U: 返回回执，保留原流
    A->>X: 已受理时取消在途工作
    X-->>A: 退出与清理结果
    A-->>B: 原流唯一终态，关闭上游
    B-->>U: 校验终态与 EOF 后提交
```

停止请求返回受理回执，原 SSE 在资源清理后报告最终结果。

```mermaid Run 的状态裁决
flowchart TD
    accTitle: Run 的状态裁决
    R["running"]
    S["stopping · 保存首次原因"]
    T["唯一终态"]
    R -->|"完成或失败先提交"| T
    R -->|"停止、断流、期限、关闭"| S
    S -->|"资源已清理"| C["canceled 或 run_timeout"]
    S -->|"清理期限耗尽或结果不明"| X["cleanup_unconfirmed"]
    C --> T
    X --> T
    S -.->|"重复停止复用同一次清理"| S
```

状态裁决与任务派发在同一事件循环完成，停止先受理时丢弃迟到结果。

模型复用已有取消和容量隔离。Retail 持有专属连接，等待 SQL 退出后回滚并关闭。清理未确认时隔离对应资源。

## 变更文件

Agent 拥有运行内核和契约源。Web 新增代理、序列校验和对话交互。

```diff 变更文件
  apps/agent/src/compass_agent/
+   run_api.py
+   runtime/{control,executor,context,retail,retail_sql,artifact}.py
!   main.py, schemas.py, settings.py
!   models/{service,repository}.py, routing/service.py
!   llm/{contracts,litellm_chat}.py, observability/observer.py
  apps/web/src/
!   server/http/handler.ts, client/request-scope.ts
+   server/http/analysis-run-handler.ts, server/analysis-agent-client.ts
+   contracts/analysis-run.ts, client/analysis-run.ts
!   components/analysis-composer.tsx, app/globals.css
+   components/analysis-run-turn.tsx
! contracts/ 与 apps/web/src/generated/ 由 Agent 契约生成
! .env.example、Compose 与接入说明
+ docs/adr/0002-agent-execution-kernel.md
+ docs/lesson-15-agent-run.md
```

## 核心代码

以下为拟议代码，涵盖运行类型、执行、取消和终态提交。

### Agent Runtime · Python 类型骨架

{{code:runtime-types-code}}

### RunControl · 停止与唯一终态

{{code:run-control-code}}

### 模型适配器 · 工具批次分发边界

{{code:tool-batch-adapter}}

### AgentExecutor · 顺序执行与工具结果续接

{{code:react-loop-code}}

### Retail · 参数化商品查询

{{code:retail-query}}

### Retail · 独占查询连接的清理

{{code:retail-cleanup}}

### BFF / Chat · 投影、解包和提交

{{code:stream-integration-code}}

### Chat · 提前停止与迟到回执

{{code:chat-stop-code}}

## 对话交付

回答和文件只在完整成功后提交。过程区自动折叠一次，仍可展开。失败或连接中断时保留已接收的工具卡。当前页会话负责文件引用和历史清理。
