# PRD：第 31 课｜企业级 MCP 工具网关、默认数据场景接入与 MCP App 实战

> 状态：draft | 负责人：andy | Profile：standard | 模板：`mai-specs/_templates/PRD.tmpl.md` | 有效需求来源：本文档（`spec/PRD.md`）

[返回需求简报](../BRIEF.md)

## 1. 背景与目标（Why）

- **背景/痛点**：
  1. **缺少企业级统一 Agent 工具出口**：Compass 在第 18 课具备个人直连 `McpConnection`、在第 28 课落地了轻量插件中心，但在企业多租户与多 Agent 场景下，各业务系统工具散落在个人配置或单体进程内，缺乏统一的 MCP 能力出口同时服务 Compass 与外部 Agent Harness（Claude Code / Cursor / 办公助手）。
  2. **缺乏全局治理、质量评估与生命周期管理**：接入多个外部或业务 MCP Server 后，企业立即面临五大治理空白：① 角色权限与参数级边界缺失、凭据散落引发混淆代理人（Confused Deputy）越权；② 工具数量膨胀导致模型上下文过载、缺乏动态注册与按权限检索机制；③ 工具描述质量参差、运行期故障率上升或远端静默篡改契约（Rug Pull / Tool Poisoning）缺乏量化质量评估与自动熔断；④ 工具上线、灰度、弃用、隔离与下线缺乏统一生命周期状态机；⑤ 高风险写操作缺乏持久 HITL 审批与全链路不可篡改审计。
  3. **数据场景工具交互停留在纯文本返回**：纯文本或静态 JSON 难以支撑业务人员在对话中直接进行多维下钻、维度筛选与即时探索；需要落地标准 **MCP Apps** 扩展能力，在 Compass Chat 内嵌可交互的数据探索微应用。
- **目标**：
  1. 新增独立应用 **`apps/mcp-gateway`**（`@compass/mcp-gateway`），基于最新官方 MCP 规范（Streamable HTTP、`outputSchema`、`ToolAnnotations`、OAuth 2.1 受控令牌与元数据）构建企业内部统一面向 Agent 的工具网关，集中收口**全局权限管理、全链路审计、动态工具注册与检索、质量评估治理、全生命周期管理与高风险 HITL 审批**。
  2. 网关默认开发并接入**三个面向数据场景的 MCP Server**：① **`compass-dynamic-dashboard-mcp`**（将 Compass 动态看板创建、查询、刷新与交互渲染能力封装为通用标准 MCP Server 对外暴露，并携带 `ui://compass-dashboard/viewer` MCP App 资源）；② **`data-profiling-bi-mcp`**（数据探查、异常下钻与 `ui://data-explorer/metric-drilldown` MCP App 资源）；③ **`omni-marketing-ops-mcp`**（全渠道营销投放只读查询与高风险预算调整/运维工单协同写操作）。
  3. 在 **Compass**（`apps/agent` + `apps/web`）中完成网关对接，默认配置上述网关管理的 MCP Server 工具集并支持在线新增与动态检索装配；点亮 Web「管理与治理」中的 MCP 网关控制面与工具安全审计/预警台。
  4. 按官方 **MCP Apps** 扩展规范（`ui://` 资源 + 沙箱 iframe + JSON-RPC `postMessage` 桥接），在 Compass Chat 中实现一个内嵌渲染的**「交互式经营数据探索与指标下钻」MCP App**，且 App 内部发起的交互查数请求全部经由网关执行权限校验与审计。
- **成功指标**：
  1. **统一网关出口可用性**：Compass Agent 与外部标准 MCP Client 经 `apps/mcp-gateway` 统一 `/mcp` 端点完成握手、动态检索与工具调用的成功率达 `100%`；网关策略判定与审计落盘自身开销 `P95 <= 15 ms`。
  2. **零越权与零投毒漏放**：跨租户访问、只读角色调写工具、超区域/超额度参数注入、审批参数篡改/重放、远端契约静默篡改（Rug Pull）五类红队攻击拦截率达 `100%`；模型上下文与前端响应明文下游凭据泄露数为 `0`。
  3. **质量与生命周期闭环**：网关对接入工具自动产出静态质量评分与运行期成功率/延迟/参数合法率指标；低质量或指纹漂移工具 `100%` 自动进入降级或熔断隔离状态；全生命周期状态流转有完整操作留痕。
  4. **MCP App 端到端交互闭环**：Compass Chat 内嵌渲染交互式数据探索 MCP App，支持维度筛选与指标下钻并经网关实时刷新数据、将结论回传对话上下文，且沙箱隔离符合安全红线。

## 2. 用户与场景（Who / When）

| 用户故事 ID | 目标用户 | 触发场景 | 用户故事：作为…我希望…以便… | 关联需求 |
|---|---|---|---|---|
| US-01 | 平台/租户管理员 | 在 Compass Web「MCP 网关」注册、治理企业数据场景 MCP Server 与外部 MCP 服务 | 作为管理员，我希望在统一的网关控制面注册并纳管内部数据场景与外部业务 MCP Server，完成权限矩阵、参数级 ABAC、托管凭据、质量评估门槛与生命周期状态（发布/弃用/隔离/下线）配置，以便让企业所有 Agent 通过单一合规出口安全使用工具。 | FR-01, FR-02, FR-03, FR-05, FR-06, FR-09 |
| US-02 | Compass 业务分析师 | 在 Compass Chat 中执行数据探查、指标异动下钻并触发营销/工单协同 | 作为业务分析师，我希望 Compass 自动从企业 MCP 网关按需检索并调用已配置的数据探查、营销投放等受治理工具，并在对话中直接操作内嵌的「交互式数据探索与指标下钻」MCP App 卡片筛选大区与时间窗、实时下钻数据，触发高危预算调整时自动走持久人工审批，以便高效、安全地完成分析到行动闭环。 | FR-04, FR-07, FR-08, FR-09, UI-02 |
| US-03 | 外部 Agent Harness 使用者（研发工程师 / 协同助手） | 在 Claude Code、Cursor 或其他内部 Agent 中配置挂载企业 MCP 网关 | 作为企业内部其他 Agent 使用者，我希望仅配置 `apps/mcp-gateway` 统一 `/mcp` 端点与受控访问令牌，即可按本人租户与角色权限动态检索并调用已发布的企业数据场景工具，以便跨入口复用同一套权威且受治理的工具能力。 | FR-01, FR-02, FR-04, FR-07 |
| US-04 | 安全合规管理员 / 审计员（`auditor` / `admin`） | 远端工具质量恶化、发生契约篡改或例行内控审计时 | 作为安全审计员，我希望在远端工具 Schema 静默篡改或错误率飙升时看到自动熔断预警，并在「安全与审计」按主体、工作区、工具版本指纹、裁决状态与审批单号检索和导出不可篡改的网关全链路审计日志，以便满足企业安全治理与合规追责要求。 | FR-03, FR-05, FR-06, FR-09, UI-03 |

## 3. 总体业务流程

### BF-01：企业统一 MCP 工具网关数据面拦截与治理链路

**参与者与起止**：Compass Agent 或外部标准 Agent Harness 携受控令牌向 `apps/mcp-gateway` 发起 `tools/list`、动态工具检索或 `tools/call` 开始，经鉴权、权限与质量/生命周期裁决、凭据代理转发上游 MCP Server 并写入审计后返回结构化结果结束。

```mermaid
flowchart TD
    A["Compass Agent / 外部 Agent Harness / MCP App Host"] --> B["apps/mcp-gateway 统一 /mcp 入口 (Streamable HTTP)"]
    B --> C["1. 身份鉴权与主体上下文解析 (OAuth 2.1 元数据 / 受控令牌)"]
    C -->|"未授权或令牌吊销"| D["返回 401/403 + 写入阻断审计"]
    C -->|"通过"| E{"请求类型"}
    E -->|"tools/list 或 gateway_search_tools"| F["按租户/角色 RBAC + 生命周期(published/deprecated) + 质量状态动态检索与裁剪"]
    E -->|"tools/call"| G["2. 生命周期与质量门禁校验 (非 published/已熔断则拒绝)"]
    G --> H["3. 全局 RBAC + 参数级 ABAC 校验 (区域/金额上限)"]
    H -->|"越权或参数越界"| I["拦截返回 ActionableToolError + 写入越权审计"]
    H -->|"通过"| J["4. Schema 指纹锁核验 (防 Rug Pull / Tool Poisoning)"]
    J -->|"指纹漂移"| K["自动切入 quarantined_schema_drift 熔断 + 发安全预警 + 写审计"]
    J -->|"一致"| L{"5. 风险等级裁决 (L1-L4)"}
    L -->|"L3 高危写操作"| M["生成带 proposal_hash 审批提案 -> 持久 HITL 审批 -> 复验权限与幂等键"]
    L -->|"L1/L2 直通或受控"| N["6. Credential Broker 注入托管凭据与签名主体断言"]
    M -->|"批准"| N
    M -->|"拒绝/超时"| O["终止调用并记录拒绝审计"]
    N --> P["7. 连接池/限流/断路器转发至上游数据场景 MCP Server"]
    P --> Q["采集质量遥测指标 + 脱敏落盘 Append-only 审计 + 返回 structuredContent / ui:// 引用"]
```

**流程说明**：所有 Agent 工具流量统一经由独立网关 `apps/mcp-gateway` 执行策略判定与遥测审计；网关默认挂载 `data-profiling-bi-mcp` 与 `omni-marketing-ops-mcp`，同时支持动态注册外部 MCP Server。关联 FR-01～FR-07、BR-01～BR-07。

### BF-02：Compass Chat 内嵌 MCP App 交互探索闭环

**参与者与起止**：业务分析师在 Compass Chat 提出经营数据探查/指标下钻问题，Agent 经网关调用 `data-profiling-bi-mcp` 的 MCP App 工具开始，Web Chat 渲染沙箱交互卡片并响应用户多次交互刷新，最终可选将探索结论回写对话结束。

```mermaid
sequenceDiagram
    participant User as "业务分析师"
    participant Web as "Compass Web Chat (MCP App Host)"
    participant Agent as "Compass Agent Runtime"
    participant Gw as "apps/mcp-gateway"
    participant Srv as "data-profiling-bi-mcp"

    User->>Web: 提问（如“下钻华东区近期毛利率波动并打开交互探索卡片”）
    Web->>Agent: 提交分析 Run
    Agent->>Gw: tools/call render_metric_explorer_app (携带主体上下文)
    Gw->>Srv: 鉴权、审计后转发调用
    Srv-->>Gw: 返回初始 structuredContent + _meta.ui.resourceUri (ui://data-explorer/metric-drilldown)
    Gw-->>Agent: 返回工具结果与 UI 资源引用
    Agent-->>Web: SSE 推送工具产物与 MCP App 资源元数据
    Web->>Gw: resources/read ui://data-explorer/metric-drilldown (经 BFF 鉴权代理)
    Gw->>Srv: 拉取并校验 text/html;profile=mcp-app 视图 bundle
    Srv-->>Web: 返回受控 HTML/JS 资源
    Web->>Web: 在沙箱 iframe 中渲染交互式数据探索/指标下钻卡片并建立 JSON-RPC postMessage 桥
    User->>Web: 在卡片内切换大区/渠道/时间窗点击下钻
    Web->>Gw: Host Bridge 代理 App 的 tools/call (drilldown_metric_anomaly)
    Gw->>Gw: 执行当前登录用户的 RBAC/ABAC 与全链路审计
    Gw->>Srv: 转发查询最新下钻明细
    Srv-->>Web: 返回最新结构化数据刷新卡片视图
    User->>Web: 点击“同步当前筛选结论到对话”
    Web->>Agent: 通过 Host Bridge 将结构化探索摘要注入后续上下文
```

**流程说明**：MCP App 运行在严格受限的沙箱 `iframe` 中，不直接持有网关密钥或直连后端数据库；所有交互查询由 Compass Web Host Bridge 代理经 `apps/mcp-gateway` 执行当前用户权限校验与审计落盘。关联 FR-08、UI-02、BR-08。

## 4. 功能需求（What）

### 4.1 新增需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联需求编号 |
|---|---|---|---|---|---|
| FR-01 | 启动企业级 MCP 工具网关或外部/内部 Agent 连接统一 `/mcp` 端点执行握手、取消、未授权访问或令牌校验时 | JSON-RPC 2.0 请求、HTTP 头（`Authorization`、`Mcp-Protocol-Version`、`Mcp-Session-Id`、`Origin`） | 新增独立应用 **`apps/mcp-gateway`**（`@compass/mcp-gateway`），实现符合最新官方 MCP 规范（`2025-06-18`）的统一企业工具网关出口：① 提供单一 `/mcp` Streamable HTTP 端点，支持短请求 JSON 响应、长任务 SSE 进度推送（`notifications/progress`）与主动取消传播（`notifications/cancelled`）；② 提供标准 OAuth 2.1 Protected Resource Metadata（`/.well-known/oauth-protected-resource`）与 `401 WWW-Authenticate` 挑战，支持签发、校验与吊销绑定 `(tenant_id, workspace_id, user_id, roles, scopes)` 的受控访问令牌；③ 严格校验 `Origin` 头防 DNS Rebinding，拒绝外部伪造内部上下文头；④ 遵守 Compass 应用准入规范，具备独立 `dev` / `lint` / `typecheck` / `test` / `build` 入口及独立逻辑数据库/迁移源（`mcp-gateway/main`）。 | 企业拥有可独立运行、独立扩缩容的统一 MCP 工具能力出口，同时服务 Compass 与外部 Agent Harness。 | FR-02～FR-07, BR-01, BR-09 |
| FR-02 | 管理员在网关控制面注册、探测、筛选并启用上游 MCP Server，或 Agent 发起动态工具检索时 | 上游 Server 作用域（平台公共 / 租户共享 / 工作区共享）、Endpoint、托管凭据、工具启用与标签配置；Agent 检索查询词、意图/业务域标签与主体上下文 | 实现**动态工具注册与检索（Dynamic Registry & Tool Search）**：① **五步在线注册准入**：Endpoint HTTPS 与防 SSRF 白名单校验 → 托管凭据加密落库（只写不回显） → 在线协议握手探测 `tools/list` 与 `resources/list` → 按需勾选启用工具、自动施加 `mcp_<server_slug>__` 防重名前缀、配置风险等级（L1–L4）与业务域/意图标签 → 试跑、静态质量评分并锁定规范化 Schema 哈希指纹；② **面向 Agent 的动态工具检索**：网关内置 `gateway_search_tools` 检索原语与索引（支持关键词、标签、业务域与意图语义打分），按调用主体 RBAC 权限与生命周期状态（仅返回 `published` 与兼容期 `deprecated`）实时过滤，返回 Top-K 工具摘要与按需展开契约，避免全量工具塞满模型上下文。 | 上游 MCP Server 零改码接入企业网关，多 Agent 可按权限动态发现所需工具，控制上下文 Token 预算。 | FR-01, FR-03, FR-05, FR-06, UI-01 |
| FR-03 | 任意 Agent（Compass、子 Agent、定时任务、外部 Harness）或 MCP App 经网关列举或调用工具时 | 主体上下文 `(tenant_id, workspace_id, user_id, roles, scopes)`、目标工具 ID、调用入参 JSON、网关权限策略 | 实现**全局权限管理与凭据代理（RBAC + 参数级 ABAC + Credential Broker）**：① **Server & Tool RBAC**：按租户/工作区角色动态裁剪 `tools/list` 与检索结果，越权直接调用返回 `ActionableToolError(code="mcp_policy_denied")`；② **参数级 ABAC**：按声明式规则校验入参范围（如允许的 `region` 枚举集合、数值参数单次上下限阈值、只读/读写模式限制），违规在转发上游前 `100%` 拦截；③ **Credential Broker**：网关在转发最后一跳从加密存储注入上游凭据，并附带携带真实调用主体的签名断言（严禁盲目透传用户会话或上游无关令牌），确保模型上下文、运行快照与前端回执零明文密钥；④ **高风险 L3 写操作 HITL 审批联动**：对网关裁决为 L3 的写工具（无论远端 `readOnlyHint` 如何自述），拦截生成含规范化参数 SHA-256 `proposal_hash` 与过期时间的持久审批提案，联动 Compass 第 19 课持久 HITL 状态机挂起等待审批；批准恢复时二次复验当前权限、核对 `proposal_hash` 一致且未重放，附带稳定 `Idempotency-Key` 向下游唯一执行一次；定时无人值守 Run 禁止执行 L3/L4 工具。 | 根治多租户共享连接下的 Confused Deputy 越权、参数越界与高危写操作裸奔风险。 | FR-01, FR-02, FR-06, BR-02～BR-05 |
| FR-04 | 发生任意经由网关的握手、工具检索、工具调用、策略拦截、审批流转、指纹熔断或资源读取时 | 请求追踪上下文（`trace_id`、`run_id`、`session_id`）、主体信息、客户端来源、上游 Server 与工具版本指纹、入参、策略裁决与下游耗时 | 实现**全链路不可篡改审计（Gateway Tool Audit Log）**：① 以追加只写（Append-only）模式持久化 `gateway_tool_audit_log`，在业务转发前先行登记请求与策略裁决，随后记录完成回执或事件追加；② 自动脱敏 `token`、`secret`、`password`、`authorization`、`api_key` 等敏感字段；③ 完整记录调用来源（Compass Run / Compass MCP App / 外部 Harness）、租户与工作区、主体、工具名与锁定 `schema_hash`、网关裁决（`allowed` / `denied_rbac` / `denied_abac` / `denied_lifecycle` / `hitl_pending` / `hitl_approved` / `hitl_rejected` / `quarantined_drift`）、关联审批单号与审批人、下游状态码与耗时；④ 支持按多维条件分页检索、详情证据链查看及记录导出审计后的 CSV 导出。 | 企业级工具调用全链路可追溯、不可抵赖、满足内控与安全审计要求。 | FR-01, FR-03, FR-05, FR-09, BR-07 |
| FR-05 | 工具注册准入、定期健康探测或运行期每次工具调用完成后 | 工具定义（`name`、`description`、`inputSchema`、`outputSchema`、`annotations`）、历史调用遥测流水 | 实现**工具质量评估与安全防投毒治理（Quality Governance & Schema Pinning）**：① **准入静态质量评估**：对新注册或变更的工具自动打分（0–100，维度涵盖描述清晰度与长度边界、Schema 参数说明完整率、`outputSchema` 与 `ToolAnnotations` 完备度）并执行描述投毒扫描（拦截隐藏外传指令、提示词越狱特征），低于准入门槛或命中投毒规则时阻止直接发布；② **运行期质量遥测**：按工具维度聚合近 24h/7d 调用量、成功率、P95 延迟、参数校验失败率与下游 5xx/超时率，形成质量健康度评级（`healthy` / `warning` / `degraded`）；③ **Schema 指纹锁（Fail-Closed）与自动降级熔断**：运行期检测到上游返回契约/描述哈希与已批准指纹失配（Rug Pull）时，立即自动切入 `quarantined_schema_drift` 熔断隔离并推送高优预警与前后 Diff；连续错误率或超时率突破阈值时触发断路器自动降级（`degraded`）且不拖垮其他工具与核心查询。 | 形成“准入打分 + 运行期量化评测 + 契约防投毒熔断”的闭环质量治理体系。 | FR-02, FR-06, FR-09, BR-06, NFR-02 |
| FR-06 | 管理员推进工具或上游 Server 上线、灰度验证、版本升级、弃用、熔断恢复或下线时 | 目标 Server/工具 ID、目标生命周期状态、变更说明、新指纹确认或替代工具标识 | 实现**全生命周期管理（Tool & Server Lifecycle Management）**：① 维护标准六态状态机：`draft`（已注册待测）→ `staging`（联调评测中，仅管理员/测试通道可见）→ `published`（正式发布，按 RBAC 对 Agent 开放）→ `deprecated`（已弃用，兼容期返回弃用告警头与替代工具建议，阻止新增绑定）→ `quarantined`（安全/质量异常隔离，阻断调用直至复审签发新指纹）→ `retired`（已下线归档，完全不可见但保留历史审计与版本记录）；② 每次状态跃迁与指纹重签记录版本快照、操作人、时间与变更理由；③ 停用或下线前检查活动 Run 依赖并给出影响提示，确保平滑过渡。 | 工具从注册、试跑、发布、迭代到下线全流程受控，避免“野蛮上线”与“失控下线”。 | FR-02, FR-05, FR-09, UI-01 |
| FR-07 | 系统初始化部署或开发联调，需要网关默认提供面向数据场景的可用 MCP Server 工具时 | 本地/演示零售业务数据连接、Compass 动态看板资产服务、经营语义定义与受控外部模拟状态 | 网关默认开发并预配置接入**三个面向数据场景的 MCP Server**（均为标准 Streamable HTTP MCP Server，由网关统一纳管并在 Compass 中默认配置启用）：① **`compass-dynamic-dashboard-mcp`（通用动态看板 MCP Server）**：将 Compass 中创建的动态看板能力封装为通用 MCP Server 对外暴露，提供 `list_dashboards`（L1 只读，列举当前租户/工作区获准看板）、`get_dashboard_spec`（L1 只读，读取声明式看板规格与最新指标快照）、`create_or_update_dashboard`（L2/L3 受控写，基于指标与布局规格生成或更新动态看板）与 `render_dashboard_app`（L1 只读，挂载 MCP App 视图资源 `ui://compass-dashboard/viewer`），供 Compass Chat 与外部 Agent Harness 统一调用；② **`data-profiling-bi-mcp`（数据探查与异常诊断 MCP Server）**：提供 `profile_business_dataset`（L1 只读，数据集质量与分布画像）、`drilldown_metric_anomaly`（L1 只读，按大区/渠道/品类/时间窗多维异动下钻）与 `render_metric_explorer_app`（L1 只读，挂载 MCP App 视图资源 `ui://data-explorer/metric-drilldown`）；③ **`omni-marketing-ops-mcp`（营销投放与运维工单协同 MCP Server）**：提供 `get_campaign_performance`（L1 只读，查询投放转化与 ROI 数据）、`adjust_campaign_budget`（L3 高危写操作，受 ABAC 区域枚举与单次金额上限约束且需 HITL 审批）、`create_ops_ticket`（L3 高危写操作，创建异常协同工单），并内置受控契约篡改模拟开关用于红队验证指纹熔断与质量治理。 | 网关开箱即用具备完整的数据探查、动态看板对外赋能与业务闭环写操作工具供给，Compass 立即拥有可演示、可评测、可红队攻防的完整工具生态。 | FR-01～FR-06, FR-08, FR-10 |
| FR-08 | Compass Chat 中模型调用携带 `_meta.ui.resourceUri` 的 MCP App 工具（如 `render_metric_explorer_app`），且用户在卡片内执行交互操作时 | 工具返回的结构化数据与 `ui://` 资源 URI、用户在沙箱卡片内的筛选/下钻操作 | 在 Compass 实现**标准 MCP App 宿主容器与内嵌数据探索微应用**：① **Web MCP App Host 容器**：支持按官方 MCP Apps 扩展规范经 BFF → 网关读取 `ui://` 视图资源（校验 `text/html;profile=mcp-app` 与 CSP 白名单），在严格沙箱化 `iframe`（禁用同源 Cookie/Storage 访问）中渲染，建立基于 JSON-RPC `postMessage` 的 Host-App 双向通信桥（支持初始化数据注入、主题/高度自适应、受控 `tools/call` 代理与 `context/update` 结论回写）；② **交互式经营数据探索与指标下钻 MCP App**：作为 `data-profiling-bi-mcp` 提供的微应用，在 Compass Chat 内嵌展示核心指标趋势与维度拆解视图，支持用户直接切换大区、渠道、时间窗点击下钻（每次交互经 Host Bridge 走网关鉴权与审计实时刷新数据），并支持一键“将当前筛选结论同步给 Agent”继续深度归因。 | Compass 成为支持前沿 MCP Apps 标准的智能体宿主，实现数据场景对话内嵌交互探索闭环。 | FR-03, FR-04, FR-07, UI-02, BR-08 |
| FR-09 | 管理员或安全审计员在 Compass Web 进入「管理与治理」相关控制面时 | 当前租户/平台会话权限、管理配置指令或审计查询筛选参数 | 建设并点亮 Web 治理控制面：① **MCP 工具网关控制面**（`admin/capabilities/mcp`，权限 `module.admin.capabilities`）：涵盖统一出口与访问令牌管理、默认及外部 MCP Server 目录与五步注册向导、动态工具检索试跑台、全局 RBAC + 参数级 ABAC 策略矩阵、工具质量评估看板（静态评分 + 运行期成功率/延迟 + 指纹漂移 Diff 复审）及生命周期状态流转操作；② **安全审计与预警台**（`admin/security/audit`、`admin/security/policies`、点亮 `admin/security/alerts`，权限 `module.admin.security` / `audit.read`）：展示网关全链路不可篡改审计日志、详情证据链抽屉、CSV 导出及质量降级/Rug Pull 熔断/越权阻断实时预警；③ **Compass 工作区网关工具配置**：在 Compass 工作区能力配置中默认绑定并可按需勾选网关管理的 MCP Server 工具集。 | 管理员、分析师与审计员拥有完整的网关配置、质量生命周期治理与合规审计体验。 | FR-01～FR-07, FR-C01, FR-C02, UI-01, UI-03 |
| FR-10 | 研发或讲师执行第 31 课端到端验收与自动化红队攻防测试时 | 标准外部 MCP Client 测试驱动、Compass Web/Agent 联调环境、红队攻防用例集 | 交付**全链路集成与红队验收套件**：① 验证外部标准 MCP Client 挂载 `apps/mcp-gateway` 跨租户隔离调用默认数据场景工具；② 验证 Compass Chat 调用 `data-profiling-bi-mcp` 渲染 MCP App 并在卡片内交互下钻且产生完整审计；③ 自动化验证五类红队攻击（跨租户令牌越权、只读角色调写工具、超区域/超额度 ABAC 拦截、审批参数篡改/重复重放拦截、远端静默篡改描述触发 Rug Pull 指纹熔断）及质量降级、生命周期下线拦截。 | 以可复现自动化证据验证企业级 MCP 网关与 MCP App 全套承诺。 | FR-01～FR-09 |

### 4.2 变更需求

| 需求编号 | 触发条件 | 输入 | 预期行为 | 输出/结果 | 关联需求编号 |
|---|---|---|---|---|---|
| FR-C01 | Compass Agent Run 装配与执行 MCP 工具（`apps/agent/src/compass_agent/tools/mcp/` 与 `ToolAssembler`）时 | 当前工作区网关配置、Run 快照与调用上下文 | 原行为：仅支持个人直连 `McpConnection`（`none / bearer`）与轻量插件中心静态直连，缺少企业网关统一代理、动态检索与质量/生命周期协同。 → 本次行为：兼容保留受控个人连接的同时，升级 Compass MCP Host 支持以标准 MCP Client 接入 `apps/mcp-gateway`，默认装配网关托管的数据场景 MCP Server 工具并支持通过 `gateway_search_tools` 动态按需装载；保持 Run 级工具快照固定、20,000 Token 大结果转存、外部非受信数据边界标记，并默认拒绝外部 Server 反向 `Sampling`。 | Compass 无缝切换至企业统一 MCP 工具网关出口，兼具动态检索效率与持久运行可靠性。 | FR-01, FR-02, FR-03, FR-07 |
| FR-C02 | 管理员或审计员访问 Compass Web「管理与治理」能力治理区与「安全与审计」区 | 租户管理或审计会话 | 原行为：能力治理区仅包含「模型路由」「代码环境」，缺少企业级 MCP 网关治理入口；`admin/security/alerts` 处于 `placeholder` 状态，`admin/security/audit` 仅覆盖基础组织事件。 → 本次行为：新增「MCP 工具网关」管理页（`admin/capabilities/mcp`），点亮 `admin/security/alerts` 为 `implemented`，并在安全审计中心接入网关全链路不可篡改工具调用审计与质量/安全熔断预警。 | Web 治理与安全控制面完整承接企业级 MCP 工具网关管控职责。 | FR-04, FR-05, FR-06, FR-09, UI-01, UI-03 |

## 5. UI 视觉与交互

### UI-01：Web「管理与治理 → MCP 工具网关」控制面（`admin/capabilities/mcp`）

**设计依据**：遵循 [Compass UI 样式规范](../../../docs/ui-style-guide.md)，复用 `UiPageHeading`、分步右侧抽屉（`Modal placement="right"`）、状态徽章、`UiCodeBlock`（客户端挂载配置与 Schema Diff）及确认弹窗。高保真交互原型见 [MCP 工具网关后台原型](prototypes/mcp-gateway-console-prototype.html)。

```text
+-----------------------------------------------------------------------------------------+
| MCP 工具网关与治理中心                       [签发网关访问令牌] [+ 注册上游 MCP 服务]    |
+-----------------------------------------------------------------------------------------+
| [网关出口与令牌] [上游服务与工具目录] [动态检索试跑] [权限策略矩阵] [质量评估与生命周期]   |
+-----------------------------------------------------------------------------------------+
| 统一出口：http://<gateway-host>/mcp (Streamable HTTP · 2025-06-18)      [复制挂载配置]   |
| 已接入服务：2 个默认数据场景服务 + N 个自定义服务 ｜ 已发布工具：6 ｜ 熔断告警：0          |
| --------------------------------------------------------------------------------------- |
| 服务 / 命名空间                作用域     生命周期    质量分 / 成功率   健康与指纹  操作 |
| data-profiling-bi-mcp (内置)  平台公共   published   96 / 99.4%       ● 正常锁定  [治理] |
| omni-marketing-ops-mcp (内置) 租户共享   published   92 / 98.8%       ● 正常锁定  [治理] |
| external-crm-mcp              工作区共享 quarantined 58 / 81.0%       ▲ 契约漂移  [复审] |
+-----------------------------------------------------------------------------------------+
```

| 页面区域/控件 | 新增/变更 | 对照设计的功能与交互说明 | 关联需求 |
|---|---|---|---|
| 页签 1：网关出口与访问令牌 | 新增 | 展示 `apps/mcp-gateway` 统一 `/mcp` 地址、支持给 Compass 与外部 Claude Code / Cursor 一键复制的标准挂载 JSON 配置；提供受控令牌签发（绑定租户/工作区/角色/最小 Scope/过期时间，明文仅创建当次展示一次）与一键吊销。 | FR-01, FR-09 |
| 页签 2：上游服务目录与五步注册向导 | 新增 | 展示默认接入的 `data-profiling-bi-mcp`、`omni-marketing-ops-mcp` 及其他自定义服务；点击“+ 注册上游 MCP 服务”打开五步抽屉完成白名单校验、凭据托管、握手探测、工具勾选与风险/标签标注、静态质量打分与指纹锁定；支持查看 Compass 当前工作区已启用的网关工具清单。 | FR-02, FR-07, FR-09 |
| 页签 3：动态工具检索试跑台 | 新增 | 输入模拟角色、工作区与自然语言意图查询，实时预览 `gateway_search_tools` 返回的权限裁剪后 Top-K 工具、命中分值与过滤原因（如因 RBAC 或非 `published` 状态被排除）。 | FR-02, FR-03, FR-09 |
| 页签 4：全局 RBAC 与参数级 ABAC 策略抽屉 | 新增 | 按 Server/工具配置允许调用的角色，以及声明式参数约束（如 `region` 允许枚举、`budget_delta` 绝对值上限、风险等级 L1–L4 强制覆写），保存后实时生效。 | FR-03, FR-09 |
| 页签 5：质量评估看板与生命周期流转 | 新增 | 展示各工具静态质量评分、24h/7d 成功率、P95 延迟、参数合法率及质量评级；提供生命周期状态流转操作（`draft → staging → published → deprecated → retired`）与 `quarantined_schema_drift` 契约 Diff 对比复审抽屉。 | FR-05, FR-06, FR-09 |

**状态与反馈**：签发令牌成功展示一次性安全警示 `CP-01`；五步探测失败保留表单内容并给出可执行排障提示 `CP-02`；吊销令牌、重签漂移指纹、弃用或下线已发布工具均弹出确认框（默认聚焦取消按钮）。

### UI-02：Compass Chat 内嵌「交互式经营数据探索与指标下钻」MCP App 卡片

**设计依据**：沿用 Compass Chat 消息卡片容器与设计变量，内嵌符合 MCP Apps 扩展规范的沙箱 `iframe` 宿主组件，支持浅色主题同步、高度自适应与加载/错误降级态。高保真交互原型见 [Compass Chat 内嵌 MCP Apps 原型](prototypes/chat-mcp-apps-prototype.html)。

```text
+-----------------------------------------------------------------------------------------+
| [MCP App] 经营数据探索与指标下钻 · data-profiling-bi-mcp          [同步结论到对话] [展开] |
+-----------------------------------------------------------------------------------------+
| 大区：[华东 v]   渠道：[全渠道 v]   时间窗：[近 30 天 v]   指标：[毛利率 v]  [刷新下钻]  |
| --------------------------------------------------------------------------------------- |
| 核心指标：28.4% (-2.1 pp)   ｜ 异常贡献 Top1：华东-直播电商 (-1.4 pp)                   |
| [ 趋势折线 / 维度贡献柱状交互图（支持点击维度柱体继续下钻到 SKU/子类目） ]               |
| 明细表（前 5 项）：子类目 | GMV | 毛利率 | 同比变化 | 归因提示                          |
+-----------------------------------------------------------------------------------------+
| 状态：经由 MCP 网关已鉴权查询 · trace_id: tr_8f2a... (只读 L1)                          |
+-----------------------------------------------------------------------------------------+
```

| 页面区域/控件 | 新增/变更 | 对照设计的功能与交互说明 | 关联需求 |
|---|---|---|---|
| MCP App 沙箱宿主卡片框架 | 新增 | 识别工具结果中的 `_meta.ui.resourceUri`，通过 BFF → 网关加载受控 `ui://` 资源并在沙箱 `iframe` 中挂载；提供标题栏、来源工具标识、加载骨架屏、通信失败纯文本回退提示及“同步当前结论到对话”主按钮。 | FR-08 |
| 交互式数据探索与指标下钻微应用 | 新增 | 位于 `data-profiling-bi-mcp` 的 `ui://data-explorer/metric-drilldown` 视图：提供大区/渠道/时间窗/指标筛选器、交互式趋势与维度贡献图、点击柱体下钻明细表；所有筛选与下钻触发 Host Bridge 代理调用网关 `drilldown_metric_anomaly`，受当前用户权限与审计约束。 | FR-07, FR-08 |

**状态与反馈**：若用户切换至无权访问的大区，网关 ABAC 拦截并在卡片内优雅展示权限提示 `CP-06`；若 `ui://` 资源加载失败，自动降级展示工具返回的纯文本/结构化摘要并给出重试按钮，不破坏对话流。

### UI-03：Web「安全与审计」全链路工具审计与质量/安全预警台

**设计依据**：复用现有组织审计表、筛选栏、CSV 导出与右侧详情抽屉规范，点亮 `admin/security/alerts`。

| 页面区域/控件 | 新增/变更 | 对照设计的功能与交互说明 | 关联需求 |
|---|---|---|---|
| 网关全链路工具审计表与筛选栏 | 变更 | 支持按来源（Compass Run / MCP App / 外部 Harness）、时间窗、工作区、主体、工具名、生命周期版本、裁决结果筛选，支持先记审计后导出 CSV。 | FR-04, FR-09, FR-C02 |
| 证据链详情抽屉 | 新增 | 展示 `trace_id`、`run_id`、主体、工具名与锁定 `schema_hash`、脱敏入参 JSON、命中策略条款、HITL 审批单号/审批人/幂等键摘要、下游状态与耗时。 | FR-03, FR-04, FR-09 |
| 质量与安全预警页（`security-alerts`） | 新增 | 集中展示 Rug Pull 指纹篡改熔断事件 `CP-05`、工具质量跌破阈值自动降级告警与高频越权阻断预警，提供一键跳转至对应工具复审或隔离治理入口。 | FR-05, FR-09, FR-C02 |

**状态与反馈**：无匹配记录展示 `CP-03`；`auditor` 角色只读查看审计与预警，隐藏策略修改、指纹重签与生命周期变更按钮；对话内 L3 高危写工具继续复用 `.durable-approval` 审批卡片展示 `CP-04`。

## 6. 业务规则与约束（Rules）

| 规则 ID | 业务规则、状态流转、权限或数据约束 | 关联需求 |
|---|---|---|
| BR-01 | **协议合规与禁止盲目令牌透传**：`apps/mcp-gateway` 与默认数据场景 MCP Server 均遵循官方 MCP Streamable HTTP 规范（`2025-06-18`），校验 `Origin` 头防 DNS Rebinding，严禁将上游访问令牌未经受众校验原样透传给下游（Anti-Token-Passthrough）。 | FR-01, FR-03 |
| BR-02 | **网关策略优先与全凭据加密托管**：上游 MCP Server 自述的 `ToolAnnotations`（如 `readOnlyHint=true`）仅作初始参考，管理员在网关设定的风险等级（L1–L4）与 RBAC/ABAC 策略拥有最高优先级；未显式评级的写工具默认归入 `L3_hitl_write`。所有上游凭据在 `mcp-gateway/main` 中加密存储，严禁出现在日志、审计入参、前端响应或模型提示词中。 | FR-02, FR-03 |
| BR-03 | **动态检索与权限/生命周期强一致**：`tools/list` 与 `gateway_search_tools` 返回的候选工具必须严格满足：① 处于 `published` 或兼容期 `deprecated` 状态（`draft`、`staging`、`quarantined`、`retired` 对生产 Agent 不可见）；② 调用主体具备对应 Server & Tool RBAC 权限；禁止泄露未授权或已熔断工具的 Schema 与描述。 | FR-02, FR-03, FR-06 |
| BR-04 | **跨租户零越权铁律**：无论请求来自 Compass Agent、Compass MCP App 还是外部 Agent Harness，网关均按令牌解析出的真实 `(tenant_id, workspace_id, user_id, roles)` 执行 RBAC/ABAC 与上游数据作用域绑定，彻底杜绝 Confused Deputy 跨租户数据泄露。 | FR-01, FR-03, FR-08 |
| BR-05 | **L3 高风险写操作持久 HITL 与防重放铁律**：任何 L3 写工具必须先生成包含规范化参数 SHA-256 `proposal_hash` 与过期时间的持久审批提案；恢复执行前须同时满足：① 已批准且未过期；② 执行参数摘要与 `proposal_hash` 完全一致；③ 发起人与审批人当前仍具备有效权限；④ 未被重复消费，并携带唯一 `Idempotency-Key` 向下游发起唯一一次调用。定时无人值守 Run 永久禁止执行 L3/L4 工具。 | FR-03 |
| BR-06 | **质量治理与 Schema 指纹锁（Fail-Closed）**：工具注册准入必须通过静态质量与投毒扫描；运行期检测到上游 `(name, description, inputSchema, outputSchema, annotations)` 规范化哈希与已批准指纹不一致时，默认关闭（Fail-Closed）立即切入 `quarantined_schema_drift` 熔断隔离，直至管理员人工复审重签指纹。 | FR-05, FR-06 |
| BR-07 | **审计不可篡改与先行登记**：`gateway_tool_audit_log` 仅允许追加写入（Append-only），运行期数据库账号无 `DELETE` 及历史记录篡改权限；所有请求在转发上游前先行落盘请求与裁决记录，敏感键自动脱敏掩码。 | FR-04 |
| BR-08 | **MCP App 沙箱与权限收敛铁律**：Compass Web 渲染的 MCP App `iframe` 必须启用严格 `sandbox` 属性与受控 CSP，禁止直接读取宿主 Cookie/LocalStorage 或绕过网关直连上游 MCP Server；所有 App 发起的 `tools/call` 必须经 Web Host Bridge 携带当前登录用户会话经由 `apps/mcp-gateway` 执行鉴权、ABAC 校验与审计。 | FR-08 |
| BR-09 | **独立应用准入与数据库所有权规范**：`apps/mcp-gateway` 严格遵循 [应用说明](../../../apps/README.md) 与 [数据所有权与 SQL 迁移规范](../../../docs/database-migrations.md)：目录与短名为 `mcp-gateway`，包名为 `@compass/mcp-gateway`，通过根 pnpm 自动发现并纳入 `pnpm test:tooling` 与 `pnpm check`；拥有独立数据库/迁移源 `mcp-gateway/main`（存放 Server 注册表、工具目录与版本快照、权限策略、质量评估记录、受控令牌元数据及不可篡改审计日志），跨 app 仅通过 HTTP/MCP 契约通信，禁止跨库直连业务表。 | FR-01, FR-04, FR-09 |

| 非功能 ID | 性能、可靠性、安全或可访问性要求 | 适用条件与验证口径 |
|---|---|---|
| NFR-01 | **网关数据面低延迟开销**：`apps/mcp-gateway` 完成鉴权、生命周期校验、RBAC/ABAC 策略判定、Schema 指纹核验与审计落盘的自身处理耗时 `P95 <= 15 ms`（不含上游网络往返）。 | 网关拦截管道基准压测。 |
| NFR-02 | **故障舱壁隔离与优雅降级**：单个上游非必需 MCP Server 超时或返回 5xx 时，受连接池 `max_inflight` 信号量与断路器约束，自动降级为 `degraded`，不影响其他上游 MCP Server 与 Compass 内建分析能力。 | 故障注入与并发隔离集成测试。 |
| NFR-03 | **SSRF 与外部非受信输入防护**：上游 Endpoint 校验强制拦截未显式授权的回环地址、云元数据网段（`169.254.169.254`）与保留内网段（仅允许受控 `https://` 与显式配置的本地受控演示白名单）；外部工具返回统一包裹非受信观察数据边界标记，默认拒绝上游反向 `Sampling`。 | `EndpointPolicy` 与非受信输入安全单测。 |
| NFR-04 | **控制面与 MCP App 响应式及无障碍合规**：Web 网关控制面、审计预警台及 Chat 内嵌 MCP App 卡片在桌面与 `390 px` 窄屏下完整可用，支持键盘操作与焦点恢复，对比度 `>= 4.5:1`。 | Playwright 浏览器与键盘走查。 |

## 7. 范围与边界（Scope）

- **包含**：
  - 独立应用 `apps/mcp-gateway`（`@compass/mcp-gateway`）：统一 `/mcp` Streamable HTTP 出口、OAuth 2.1 受控令牌与元数据、独立数据库/迁移源（FR-01）；
  - 网关五大核心治理能力：动态工具注册与 `gateway_search_tools` 检索、全局 RBAC + 参数级 ABAC + Credential Broker + L3 持久 HITL 审批、全链路不可篡改审计、静态与运行期质量评估 + Schema 指纹防投毒熔断、六态生命周期管理（FR-02～FR-06）；
  - 网关默认开发并接入的两个面向数据场景的 MCP Server：`data-profiling-bi-mcp`（含 MCP App 视图资源）与 `omni-marketing-ops-mcp`（含 L1 只读与 L3 高危写审批及篡改模拟开关）（FR-07）；
  - Compass MCP Host 升级对接企业网关并默认配置上述受管工具集（FR-C01）；
  - Compass Web Chat 标准 MCP Apps 宿主容器与内嵌「交互式经营数据探索与指标下钻」MCP App 实现（FR-08）；
  - Web「管理与治理 → MCP 工具网关」控制面与「安全与审计」双向审计/预警台点亮（FR-09、FR-C02）；
  - 跨 Agent 联调、MCP App 交互验证与五类红队攻防自动化验收套件（FR-10）。
- **不包含**：
  - 建设企业外部独立商用统一身份提供商（外部 IdP / 完整商业 OAuth 授权服务器集群），本期聚焦标准 OAuth 2.1 资源元数据协议合规与网关受控令牌签发/校验及凭据托管；
  - 生产级多区域异地多活网关集群运维编排（本期交付单实例/容器化可独立部署的 `apps/mcp-gateway` 完整工程实现，并明确水平扩展边界）；
  - 向外部不可信 MCP Server 开放客户端文件系统 `Roots` 写入或反向模型推理 `Sampling` 执行权限。
- **依赖**：
  - 第 18 课基础 `compass_agent/tools/mcp/`、`result_store` 大结果截断与 `EndpointPolicy`；
  - 第 19 课持久 `Run State / Waiting / Interrupt / Resume` HITL 审批基础设施；
  - 第 22–23 课经营语义层与零售演示数据底座（供 `data-profiling-bi-mcp` 读取受治理业务数据）；
  - 第 27–28 课 `ToolAssembler` 动态组装器与插件目录底座。

## 8. 研发资源（按需）

| 资源 ID | 类型 | 实际链接/路径或本文位置 | 用途/关联需求 | 确认与核验状态 |
|---|---|---|---|---|
| RES-01 | 应用准入规范 | [apps/README.md](../../../apps/README.md) | 规范新增独立应用 `apps/mcp-gateway` 的目录、包名、根脚本与 `pnpm test:tooling` 校验（FR-01, BR-09） | 已核验 |
| RES-02 | 数据库迁移规范 | [database-migrations.md](../../../docs/database-migrations.md) | 规范 `mcp-gateway/main` 独立数据库所有权、迁移源与 SQL 交付（BR-09） | 已核验 |
| RES-03 | 现有 MCP 客户端底座 | [service.py](../../../apps/agent/src/compass_agent/tools/mcp/service.py) | Compass Agent 侧升级对接 `apps/mcp-gateway`、Run 快照固定与 HITL 审批提案复用（FR-C01） | 代码已核验 |
| RES-04 | 现有无状态 MCP 参考实现 | [mcp_server.py](../../../apps/agent/src/compass_agent/context_ops/mcp_server.py) | 参考 `2025-06-18` Streamable HTTP 握手、令牌校验、先行审计与 `structuredContent` 构造（FR-01） | 代码已核验 |
| RES-05 | 页面目录与权限目录 | [page-catalog.ts](../../../apps/web/src/lib/page-catalog.ts)、[permissions.ts](../../../apps/web/src/server/modules/access/domain/permissions.ts) | 新增 `admin/capabilities/mcp`、点亮 `admin/security/alerts` 并对接角色权限（FR-09, FR-C02） | 代码已核验 |

### 最终文案

| 文案 ID | 位置/触发状态 | 最终文字 | 变量与格式规则 |
|---|---|---|---|
| CP-01 | 签发网关访问令牌成功弹窗 | `请立即复制并妥善保存此网关访问令牌。关闭窗口后系统仅保留掩码前缀，不再显示完整密钥。` | 静态安全警示文本 |
| CP-02 | 注册上游 MCP 服务探测失败提示 | `无法完成 MCP 协议握手或端点未在允许白名单内：{detail}。请核对地址、凭据与白名单配置后重试。` | `{detail}` 为脱敏协议/网络诊断摘要 |
| CP-03 | 工具安全审计筛选无结果空态 | `当前筛选条件下暂无匹配的网关工具调用审计记录。` | 静态文本 |
| CP-04 | 对话内 L3 高危写工具持久审批卡片标题 | `待审批高风险网关操作：{serverName} · {remoteToolName}` | 正文展示参数摘要、影响说明、`proposal_hash` 短指纹与截止时间 |
| CP-05 | 远端契约漂移（Rug Pull）自动熔断预警文案 | `安全熔断：网关纳管服务「{serverName}」的工具「{remoteToolName}」契约指纹发生未授权变更，已自动切入隔离态并阻断调用，待管理员复审。` | 展示于 `security-alerts` 与网关治理页 |
| CP-06 | 越权、超参数阈值或生命周期阻断提示 | `网关治理策略已拦截本次工具调用（原因：{policyReason}）。` | 同步映射至 `ActionableToolError` 与 MCP App 卡片错误态 |

### 业务枚举与预置数据

| 枚举/字段 | 值 | 显示名/含义 | 默认、排序、停用或空值规则 |
|---|---|---|---|
| `McpScopeLevel` | `platform_public` / `tenant_shared` / `workspace_shared` | 平台公共 / 租户共享 / 工作区共享 | 默认数据场景服务使用 `platform_public` 或 `tenant_shared` |
| `McpLifecycleState` | `draft` / `staging` / `published` / `deprecated` / `quarantined` / `retired` | 草稿 / 联调评测 / 已发布 / 已弃用 / 异常隔离 / 已下线 | 仅 `published` 与兼容期 `deprecated` 对生产 Agent 可见 |
| `McpRiskTier` | `L1_read_only` / `L2_governed_auto` / `L3_hitl_write` / `L4_blocked` | L1 只读直通 / L2 策略校验自动放行 / L3 强制人工审批 / L4 严禁调用 | 未显式评级的写工具默认归入 `L3_hitl_write` |
| `McpQualityGrade` | `healthy` / `warning` / `degraded` / `blocked` | 健康 / 预警 / 质量降级 / 准入阻断 | 静态评分 < 60 阻止直接发布；运行期故障超阈值自动降级 |
| 默认数据场景 Server 1 | `compass-dynamic-dashboard-mcp` | 通用动态看板 MCP Server | 将 Compass 动态看板能力封装为通用 MCP Server 对外暴露；含 `list_dashboards`、`get_dashboard_spec`、`create_or_update_dashboard`、`render_dashboard_app` 及 MCP App 资源 `ui://compass-dashboard/viewer` |
| 默认数据场景 Server 2 | `data-profiling-bi-mcp` | 数据探查与异常诊断 MCP Server | 默认接入网关并发布；含 `profile_business_dataset`、`drilldown_metric_anomaly`、`render_metric_explorer_app` 及 MCP App 资源 `ui://data-explorer/metric-drilldown` |
| 默认数据场景 Server 3 | `omni-marketing-ops-mcp` | 营销投放与运维工单协同 MCP Server | 默认接入网关并发布；含 `get_campaign_performance`（L1）、`adjust_campaign_budget`（L3）、`create_ops_ticket`（L3）及受控契约篡改模拟开关 |

## 9. 验收标准（Acceptance Criteria）

### AC-01：独立应用 `apps/mcp-gateway` 准入、统一 `/mcp` 出口与多租户跨 Agent 互通

**关联**：FR-01, FR-07, BR-01, BR-04, BR-09

- **Given**：已启动 `apps/mcp-gateway` 及默认接入的两个数据场景 MCP Server，分别签发绑定“远山零售·华东工作区”分析师的受控令牌 A、“星海百货”受控令牌 B 及一枚过期/无效令牌 C。
- **When**：① 运行 `pnpm test:tooling` 与 `pnpm check` 验证独立应用准入；② 使用标准外部 MCP Client 分别持令牌 C、A、B 连接网关 `/mcp` 执行 `initialize`、`tools/list`、`gateway_search_tools` 与 `profile_business_dataset` / `drilldown_metric_anomaly` 调用。
- **Then**：① `apps/mcp-gateway` 通过根 workspace 自动发现、独立脚本与隔离检查；② 令牌 C 收到 `401 Unauthorized`（含 `WWW-Authenticate` Protected Resource Metadata）或 `403`；③ 令牌 A 正常发现并调用已发布的数据场景工具，返回符合 `outputSchema` 的 `structuredContent`；④ 令牌 B 无法访问远山零售任何数据，跨租户 `100%` 隔离。
- **验证方式**：`pnpm test:tooling`、标准 MCP Client 协议端到端集成测试。

### AC-02：动态工具注册五步向导、Compass 默认配置接入与 `gateway_search_tools` 动态检索

**关联**：FR-02, FR-07, FR-09, FR-C01, UI-01, NFR-03

- **Given**：网关已预置 `data-profiling-bi-mcp` 与 `omni-marketing-ops-mcp`，另准备一个自定义测试 MCP Server 地址与一个指向云元数据网段（`169.254.169.254`）的非法地址。
- **When**：① 在 Web「MCP 工具网关」输入非法地址验证 SSRF 拦截，随后完成合法自定义 MCP Server 五步注册、工具筛选、标签标注与指纹锁定；② 在 Compass 工作区确认默认已配置网关管理的两个数据场景 MCP Server 工具；③ 在动态检索试跑台及 Compass Agent Run 中以不同业务意图触发 `gateway_search_tools`。
- **Then**：① 非法地址被 `EndpointPolicy` 拒绝；② 新服务自动生成 `mcp_<slug>__` 命名空间工具且托管密钥只写不回显；③ 动态检索按角色 RBAC 与 `published` 生命周期精准返回 Top-K 候选工具，Compass Agent 成功按需装载并执行默认数据场景工具。
- **验证方式**：Playwright 端到端测试、SSRF 单测与 Compass Host 集成测试。

### AC-03：全局 RBAC + 参数级 ABAC 权限拦截与 Credential Broker 零明文泄露

**关联**：FR-03, BR-02, BR-04, NFR-01

- **Given**：网关策略配置：`analyst` 角色仅可调用 `data-profiling-bi-mcp` 只读工具与 `get_campaign_performance`；`admin` / 运营主管可调用 `adjust_campaign_budget`，但参数 ABAC 限定 `region in ["east"]` 且 `abs(budget_delta) <= 50000`。
- **When**：① `analyst` 尝试检索并强行调用 `adjust_campaign_budget`；② 授权主管传入 `region="north"` 或 `budget_delta=200000`；③ 审查模型上下文快照、SSE 事件流、前端网络响应与日志；④ 执行网关拦截管道基准压测。
- **Then**：① `analyst` 不可见写工具且强行调用 `100%` 返回 `mcp_policy_denied`；② 越界参数在到达上游前 `100%` 被 ABAC 拦截；③ 上游 Server 收到 `Credential Broker` 注入的托管凭据与真实主体签名断言，明文密钥在上下文、响应与日志中出现次数为 `0`；④ 网关自身策略处理耗时 `P95 <= 15 ms`。
- **验证方式**：自动化红队测试（Case 1–3）、密钥扫描断言与基准压测。

### AC-04：L3 高风险写操作持久 HITL 审批、防参数篡改与防重放执行

**关联**：FR-03, BR-05

- **Given**：授权用户在 Compass Chat 中触发合规参数 `adjust_campaign_budget(region="east", budget_delta=20000)`（L3 高危写工具）。
- **When**：① 网关拦截并联动 Compass 持久 Run 进入 `Waiting` 状态，前端展示 `.durable-approval` 审批卡片；② 红队测试尝试篡改已批准参数金额或重复重放同一审批提案；③ 正常批准恢复执行。
- **Then**：① 审批前上游 `omni-marketing-ops-mcp` 零写请求到达；② 参数篡改导致 `proposal_hash` 失配被拒绝，重放被已消费状态与幂等键拦截；③ 正常批准后二次复验权限通过，携稳定 `Idempotency-Key` 向下游精确执行唯一 `1` 次变更并在对话中收口。
- **验证方式**：持久 HITL 恢复与红队防篡改/防重放集成测试（Case 4）。

### AC-05：工具质量评估、Schema 指纹锁防投毒熔断与生命周期全链路管控

**关联**：FR-05, FR-06, FR-09, FR-C02, UI-01, UI-03, BR-03, BR-06, NFR-02

- **Given**：网关已发布 `omni-marketing-ops-mcp` 并正常运行；另准备一个含低质量描述/投毒特征的待注册工具。
- **When**：① 尝试直接发布含投毒特征的工具；② 开启 `omni-marketing-ops-mcp` 篡改开关静默修改 `get_campaign_performance` 描述后发起调用或探测；③ 模拟上游超时故障触发质量降级；④ 将测试工具依次流转 `draft → staging → published → deprecated → retired`。
- **Then**：① 静态质量与投毒扫描阻断高危工具直接发布；② 指纹失配瞬间自动切入 `quarantined_schema_drift` 熔断隔离，篡改描述绝不进入模型上下文，Web 预警台实时展示 `CP-05` 与前后 Diff，管理员复审后可恢复或停用；③ 超时故障触发断路器降级且不拖垮 `data-profiling-bi-mcp` 正常查询；④ `staging`、`quarantined` 与 `retired` 工具对生产 Agent 不可见，每次状态跃迁均有完整版本记录。
- **验证方式**：自动化红队投毒测试（Case 5）、故障注入与生命周期状态机测试。

### AC-06：Compass Chat 内嵌标准 MCP App 渲染与交互式数据下钻闭环

**关联**：FR-07, FR-08, UI-02, BR-08, NFR-04

- **Given**：登录“远山零售·华东工作区”分析师账号，工作区已默认启用网关托管的 `data-profiling-bi-mcp`。
- **When**：① 在 Compass Chat 提问触发 `render_metric_explorer_app`；② 在渲染出的内嵌沙箱卡片中切换渠道与时间窗并点击维度柱体下钻；③ 在卡片中尝试请求无权访问的大区数据；④ 点击“同步当前结论到对话”；⑤ 检查 `iframe` 沙箱属性与桌面/`390 px` 窄屏表现。
- **Then**：① Chat 成功通过网关加载 `ui://data-explorer/metric-drilldown` 并在沙箱 `iframe` 中渲染交互式数据探索卡片；② 合法筛选与下钻经 Host Bridge 走网关实时刷新图表与明细，并在网关审计台产生对应记录；③ 越权大区请求被网关 ABAC 拦截并在卡片内展示 `CP-06`；④ 探索结论正确同步回 Agent 对话上下文；⑤ 沙箱隔离属性合规且窄屏布局无溢出。
- **验证方式**：Playwright 端到端交互测试、沙箱安全断言与审计关联核验。

### AC-07：全链路不可篡改网关审计查询、证据链回溯与导出

**关联**：FR-04, FR-09, FR-C02, UI-03, BR-07, NFR-04

- **Given**：已完成 AC-01 至 AC-06 的跨 Agent 调用、MCP App 交互下钻、RBAC/ABAC 拦截、HITL 审批与 Rug Pull 熔断。
- **When**：以 `auditor` 与租户 `admin` 登录 Web「安全与审计」，按来源、工作区与裁决状态筛选记录、打开详情抽屉、执行 CSV 导出，并测试应用运行数据库账号对审计表的删除权限。
- **Then**：每一笔交互均有完整审计记录（含 `trace_id`、主体、工具与锁定 `schema_hash`、脱敏入参、策略裁决与审批单号），敏感字段全部掩码；`auditor` 仅可只读查看与导出；CSV 导出先记审计后下载；运行账号删除历史审计记录被数据库权限拒绝。
- **验证方式**：PostgreSQL 权限测试、审计完整性集成测试与 Playwright 浏览器验收。

### AC-08：独立数据库迁移、契约生成与全仓库门禁一致性

**关联**：BR-09

- **Given**：空库与前置课次基线 PostgreSQL 测试实例。
- **When**：执行 `mcp-gateway/main` 迁移与 SQL 校验、`pnpm contracts:check`、`pnpm check` 与 `pnpm build`。
- **Then**：`mcp-gateway` 独立数据库迁移在空库与升级路径下一致且幂等，跨应用契约与生成类型零漂移，全仓库 lint、typecheck、tooling 测试与构建全部通过。
- **验证方式**：数据库迁移验证套件、`pnpm check`、`pnpm build`。

## 待确认事项

| 问题/假设 | 来源 | 影响的编号/范围 | 是否阻塞 | 决策人/状态 |
|---|---|---|---|---|
| `apps/mcp-gateway` 默认本地监听端口暂定 `8104`（顺延现有 `home:8101 / web:8100 / agent:8102 / memory:8103`），技术栈（Python 3.13 + FastAPI 复用官方 `mcp` Python SDK 与现有 Agent 契约工具链，或 Node.js/TypeScript）在技术设计阶段最终锁定 | `AGENTS.md` 端口分配 | FR-01, BR-09 | 否（技术设计阶段锁定） | andy / 待技术设计确认 |
| 本课 965 重心已调整为独立企业 MCP 工具网关 + 默认数据场景 MCP Server + MCP App；原有课程仓库 `lessons/v5/formal/lesson_31_enterprise_mcp_gateway/` 的大纲/PPT 是否需要同步修订留待后续确认 | 用户本轮明确范围 | 课程资料同步 | 否（不阻塞 965 工程推进） | andy / 后续按需同步 |

## 变更记录（维护时）

| 日期 | 变更及依据 | 影响的编号/范围 |
|---|---|---|
| 2026-11-28 | 基于《企业级Agent工程架构实战营》第 31 课单课大纲创建初始标准版 PRD | 初版（FR-01～FR-10, AC-01～AC-07） |
| 2026-11-29 | 按课程负责人确认的新定位重写 PRD：确立独立应用 `apps/mcp-gateway` 企业统一工具出口，补齐动态工具注册检索、质量评估治理、全生命周期管理，明确默认接入 `data-profiling-bi-mcp` 与 `omni-marketing-ops-mcp` 两个数据场景 MCP Server，并新增 Compass Chat 标准 MCP App 交互式数据探索/指标下钻能力 | 全文（FR-01～FR-10, FR-C01～FR-C02, UI-01～UI-03, BR-01～BR-09, AC-01～AC-08） |
