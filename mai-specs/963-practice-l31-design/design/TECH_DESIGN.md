# 第 31 课：企业级 MCP 工具网关、默认数据场景接入与 MCP App 实战 技术方案

> Feature：965-lesson-31-enterprise-mcp-gateway | 有效需求来源：[spec/PRD.md](../spec/PRD.md)（2026-11-29 修订版 + 2026-12-03 范围对齐确认） | Profile：standard | 模板：`mai-specs/_templates/TECH_DESIGN.tmpl.md` | 代码基线：`main@49f4cd4`（`lesson-30-checkpoint-20261202`） | 状态：已确认（架构评审通过并锁定 D-01）

[返回需求简报](../BRIEF.md) · [阅读代码设计附录](CODE_DESIGN.md) · [阅读架构评审报告](../review/design_review.md) · [数据所有权与 SQL 迁移管理规范](../../../docs/database-migrations.md)

## 需求依据与验收

本方案以 [产品需求规格（PRD）](../spec/PRD.md) 为唯一有效需求与验收标准维护源，结合负责人 2026-12-03 确认的三项工程范围决策落地：

1. **网关技术栈与承载形态**：新增独立应用 `apps/mcp-gateway`（`@compass/mcp-gateway`），采用 **Node.js 24 + TypeScript** 实现，同进程挂载三个标准 Streamable HTTP 数据场景 MCP Server 子路由，并统一经由 `/mcp` 企业网关出口执行鉴权、权限策略、凭据代理、质量治理与全链路审计。
2. **默认 MCP Server 与 Chat MCP App 完整对齐范围**：完整交付 [BRIEF.md](../BRIEF.md)、PRD `FR-07` 及高保真交互原型（[网关后台原型](../spec/prototypes/mcp-gateway-console-prototype.html)、[Chat MCP Apps 原型](../spec/prototypes/chat-mcp-apps-prototype.html)）定义的 **3 个默认数据场景 MCP Server**（`compass-dynamic-dashboard-mcp`、`data-profiling-bi-mcp`、`omni-marketing-ops-mcp`）与 **2 个 Chat 内嵌 MCP App**（`ui://data-explorer/metric-drilldown` 指标异动下钻微应用、`ui://compass-dashboard/viewer` 动态经营看板微应用）；PRD 第 7 节局部残留的“两个服务”历史表述以此处对齐范围为准。
3. **验收映射**：覆盖 PRD `AC-01`～`AC-08` 全部可判定验收标准、`FR-01`～`FR-10`、`FR-C01`～`FR-C02`、`UI-01`～`UI-03`、`BR-01`～`BR-09` 及 `NFR-01`～`NFR-04`。

---

## 1. 方案概述

### 1.1 设计目标和设计原则

- **核心业务路径**：
  1. **企业统一 MCP 数据面路径**：Compass Agent、Compass Web MCP App Host 与外部标准 Agent Harness（Claude Code / Cursor / 协同助手）均通过 `apps/mcp-gateway` 单一 `/mcp` Streamable HTTP（`2025-06-18`）出口完成协议握手、`gateway_search_tools` 动态工具检索、`tools/call` 受控执行与 `resources/read` 视图资源拉取。
  2. **治理控制面与安全审计路径**：管理员在 Compass Web `admin/capabilities/mcp` 完成网关访问令牌签发/吊销、五步上游服务注册准入、动态检索试跑、RBAC/ABAC 策略配置、静态/运行期质量评估、六态生命周期流转与契约漂移（Rug Pull）Diff 复审；安全审计员在 `admin/security/audit` 与 `admin/security/alerts` 检索、回溯并导出不可篡改工具调用审计与安全熔断预警。
  3. **Chat 内嵌 MCP Apps 交互探索路径**：业务分析师在 Compass Chat 触发 `render_metric_explorer_app` 或 `render_dashboard_app`，Web 宿主在严格沙箱 `iframe`（禁用 `allow-same-origin` 并由服务端强制注入 `connect-src 'none'` CSP）中渲染 `ui://` 微应用，通过 JSON-RPC 2.0 `postMessage` Host Bridge 代理只读交互查数与筛选结论回写，所有交互调用均经网关执行当前登录用户的 RBAC/ABAC 校验与追加只写审计。
- **成功标准与硬约束**：
  - 网关自身拦截管道（鉴权 + 生命周期/质量门禁 + RBAC/ABAC + 内存/短 TTL Schema 指纹核验 + 先行审计落盘，不含上游网络往返）`P95 <= 15 ms`（`NFR-01`）；
  - 五类红队攻击（跨租户令牌越权、只读角色调写工具、超区域/超额度 ABAC 注入、HITL 参数篡改与重放、远端描述静默投毒 Rug Pull）拦截率 `100%`，明文下游凭据零泄露（`BR-01`～`BR-06`）；
  - `gateway.tool_audit_log` 追加只写，运行账号 `compass_gateway_runtime` 在 PostgreSQL 内核层无 `UPDATE`、`DELETE`、`TRUNCATE` 权限（`BR-07`）；
  - 严格遵守跨 app 源码隔离与数据库所有权边界（`BR-09`），零跨库直连对方业务表。
- **不做范围（MVP 减法边界）**：
  - 不建设独立外部商业 OAuth 2.1 IdP 授权中心集群，聚焦 RFC 9728 Protected Resource Metadata 标准发现端点与网关受控令牌签发/校验 + 内部受众绑定主体委托（OBO）；
  - Compass Agent 内部 `tool_search` 直接基于 Run 启动期从网关冻结的获准工具目录执行本地确定性检索激活，不在工具循环中途二次远程调用 `gateway_search_tools`（避免跨步目录漂移触发 `tool_catalog_changed`；网关 `gateway_search_tools` 原语专注服务外部 Agent Harness 与 Web 检索试跑台）；
  - 不开放外部 MCP Server 对客户端的反向 `sampling/createMessage` 或文件系统 `roots` 访问。

### 1.2 整体架构

```mermaid
flowchart TB
    subgraph Callers["调用入口层 (MCP Clients & Hosts)"]
        ExtIDE["外部标准 Agent Harness<br/>(Claude Code / Cursor / 协同助手)"]
        WebChat["Compass Web Chat<br/>(MCP App Sandboxed Host)"]
        WebAdmin["Compass Web 管理与治理<br/>(capabilities/mcp · security/audit & alerts)"]
        AgentRT["Compass Agent Runtime<br/>(McpRun + GatewayBridge + 本地 ToolSearch)"]
    end

    subgraph WebBFF["apps/web (Next.js 16 BFF · :8100)"]
        WebAuthz["内部授权核验接口<br/>/api/internal/analysis/authorize<br/>(新增返回 actorRoles + actorDisplayName)"]
        BFFAdmin["网关管理与审计代理路由<br/>/api/web/v1/mcp-gateway/*"]
        BFFBridge["MCP App Host Bridge 代理<br/>/api/web/v1/mcp-gateway/app-bridge"]
    end

    subgraph GatewayApp["apps/mcp-gateway (Node.js 24 + TS · :8105)"]
        WellKnown["/.well-known/oauth-protected-resource<br/>/healthz · /readyz"]
        McpEntry["统一数据面入口 POST/GET/DELETE /mcp<br/>(Streamable HTTP · 2025-06-18)"]
        GovPipe["七步治理拦截管道<br/>1.令牌/受众绑定OBO鉴权 → 2.生命周期/断路器<br/>→ 3.RBAC+参数ABAC → 4.短TTL指纹锁核验<br/>→ 5.L3租约态HITL与幂等 → 6.先行审计 → 7.Credential Broker"]
        SearchIdx["动态检索索引<br/>gateway_search_tools"]
        AdminAPI["内部控制面 API<br/>/internal/v1/*"]

        subgraph BuiltinUpstreams["同进程标准 Streamable HTTP 数据场景 MCP Servers"]
            S1["compass-dynamic-dashboard-mcp<br/>(4 Tools + ui://compass-dashboard/viewer)"]
            S2["data-profiling-bi-mcp<br/>(3 Tools + ui://data-explorer/metric-drilldown)"]
            S3["omni-marketing-ops-mcp<br/>(3 Tools + 红队漂移/故障模拟开关)"]
        end
    end

    subgraph DataStores["独立数据库所有权层 (PostgreSQL 17)"]
        GwDB[("mcp-gateway/main<br/>schema: gateway / gateway_meta")]
        AgentDB[("agent/main<br/>Run / HITL Waiting / DashboardAsset")]
        WebDB[("web/main<br/>身份权限 / 组织审计")]
        RetailDB[("data-seed/retail<br/>受限只读经营数据")]
    end

    ExtIDE -->|"Bearer cgw_live_* · /mcp"| McpEntry
    WebChat -->|"postMessage JSON-RPC"| BFFBridge
    BFFBridge -->|"短期 OBO (aud=/mcp) · /mcp"| McpEntry
    WebAdmin --> BFFAdmin
    BFFAdmin -->|"服务密钥 + 主体权限 · /internal/v1/*"| AdminAPI
    AgentRT -->|"复验权限获取 actorRoles"| WebAuthz
    AgentRT -->|"Run 级 OBO (aud=/mcp) · /mcp"| McpEntry

    McpEntry --> GovPipe
    GovPipe --> SearchIdx
    GovPipe -->|"托管凭据 + HKDF派生 X-MCP-Subject-Assertion"| S1
    GovPipe -->|"托管凭据 + HKDF派生 X-MCP-Subject-Assertion"| S2
    GovPipe -->|"托管凭据 + HKDF派生 X-MCP-Subject-Assertion"| S3
    GovPipe -.->|"HTTPS + Node lookup 钉扎防 SSRF"| ExtMCP["自定义外部 MCP Server"]

    GovPipe --> GwDB
    AdminAPI --> GwDB
    S1 -->|"内部 HTTP /internal/v1/dashboards"| AgentRT
    S2 -->|"可选受限只读连接 / 多租户受控数据集"| RetailDB
    AgentRT --> AgentDB
    WebBFF --> WebDB
```

### 1.3 关键决策与 Review 索引

| 决策 | 推荐及理由 | 代价与备选 | 待判断事项/确认状态 | 详情 |
| --- | --- | --- | --- | --- |
| **D-01：`apps/mcp-gateway` 默认监听端口选型（`8105` vs `8104`）** | 推荐默认端口定为 **`8105`**（可通过 `PORT` / `MCP_GATEWAY_URL` 配置）。核查仓库实证：`127.0.0.1:8104` 已被第 14 课 Langfuse 观测栈在 `deploy/compose/observability.yaml:44`、`scripts/observability.mjs:63`、`scripts/start.mjs:166` 及 `.github/workflows/compass.yml:46,129`（先 `pnpm run deploy` 常驻容器，再启动 `observability` 绑定 `8104`）占用。采用 `8105` 可零改动兼容第 14 课与全部 CI 门禁。 | 备选：改迁 Langfuse 端口并将 `8104` 让给网关，会波及第 14 课观测脚本、文档与 CI，得不偿失。界面挂载示例按实际运行 `MCP_GATEWAY_PUBLIC_URL` 动态渲染。 | 负责人已确认（锁定默认端口 `8105`） | §2.2, §4 |
| **D-02：Node.js 24 + TypeScript 同进程挂载三个默认数据场景 MCP Server** | 采用 `hono` + `@modelcontextprotocol/sdk` 在 `apps/mcp-gateway` 内将 3 个默认数据场景服务挂载于 `/internal/upstreams/<slug>/mcp`，在 `gateway.mcp_servers` 注册为标准 Streamable HTTP 上游，统一走完整协议栈、Credential Broker、短 TTL Schema 指纹核验与舱壁连接池。 | 备选：网关函数直调（跳过协议栈，无法真实验证转发与漂移熔断）或拆 4 容器（资源开销翻倍）。 | 负责人已确认 | §2.3.1, [CODE_DESIGN §1](CODE_DESIGN.md#1-网关核心拦截管道与协议入口) |
| **D-03：审计账本采用 PostgreSQL 内核级纯追加只写（`SELECT, INSERT` Only）** | `gateway.tool_audit_log` 以 `call_id` 关联 `phase='admission'` 与 `phase='completion'` 两类不可变追加行，运行角色 `compass_gateway_runtime` 仅授予 `SELECT, INSERT`（回收 `UPDATE, DELETE, TRUNCATE`），数据库内核直接拒绝任何历史删改（`SQLSTATE 42501`）。 | 备选：单行先 `INSERT` 再 `UPDATE`，需复杂触发器保护不可变列。 | 架构评审已通过 | §2.1.1, [CODE_DESIGN §2](CODE_DESIGN.md#2-独立数据库迁移与追加只写权限模型) |
| **D-04：L3 高危写操作四态租约恢复（`pending → approved → executing → consumed`）与异步 `prepare_approval` 对接** | 解决下游瞬时超时导致提案死锁问题：网关核验通过后先抢占 30s 短期 `executing` 租约，下游成功返回后才置 `consumed` 并缓存回执；若下游网络超时未完成则释放回 `approved` 允许持同一 `(approvalId, idempotencyKey, proposalHash)` 安全重试（下游 `Idempotency-Key` 保证唯一执行一次）；置 `consumed` 后彻底拒绝重放。Agent 侧使用异步 `RegisteredTool.prepare_approval` 与合法 `ToolPolicy(effect="external_write", approval="required")`。 | 备选：调用下游前直接置 `consumed`，遇下游网络瞬断将永久锁死恢复路径（已在首轮架构评审识别并修正）。 | 架构评审修订完成 | §2.1.2, §2.3.3, [CODE_DESIGN §1.3](CODE_DESIGN.md#13-l3-持久-hitl-提案防篡改与防重放状态机) |
| **D-05：轻量 `RunExecutionNode.mcpApp` 投影（`<= 1 KiB`）+ 无同源沙箱 `iframe` Host Bridge** | `RunExecutionNode` 受 `extensionBytes = 4096` 硬上限与 `analyst`（`visibility.details=false`）脱敏规则约束：仅投影 `{ resourceUri, serverSlug, title, initialArgs, traceId }`（`<= 1 KiB`）并在 `public_visibility.py` 对本空间授权读者显式放行；微应用挂载于 `sandbox="allow-scripts"` + 服务端注入 `connect-src 'none'` 的 `srcDoc` 中，经 Host Bridge 拉取首屏与交互下钻数据。 | 备选：在 `RunExecutionNode` 内联完整业务数据集，会触发 `> 4 KiB` 流写入崩溃或被非管理员脱敏过滤。 | 架构评审修订完成 | §2.3.3, §2.3.4, [CODE_DESIGN §4](CODE_DESIGN.md#4-web-chat-mcp-app-沙箱宿主与-postmessage-桥接) |

---

## 2. 详细设计方案

### 2.1 核心结构设计

#### 2.1.1 数据结构设计

##### 数据库变更登记（遵循 `docs/database-migrations.md`）

| 登记项 | `mcp-gateway/main`（新增独立逻辑库） | `agent/main` & `web/main` |
| --- | --- | --- |
| **Owner App / Database Key** | `apps/mcp-gateway` / `mcp-gateway/main` | **不新增数据库迁移**（`agent/main` 保持 `0023`，`web/main` 保持 `0010_knowledge_library`） |
| **数据库引擎与隔离结构** | PostgreSQL 17；独立数据库 `compass_mcp_gateway`（数据库注释标记 `"compass:mcp-gateway/main"`，专用 advisory lock `965000` / `965001`）；业务 schema `gateway`，迁移元数据 schema `gateway_meta` | 沿用现有独立库；跨 app 仅经 HTTP / MCP 契约通信 |
| **角色分离** | `compass_gateway_owner`（`NOLOGIN` 对象所有者）、`compass_gateway_migrator`（迁移账号）、`compass_gateway_runtime`（运行期最小权限账号，含 `ALTER DEFAULT PRIVILEGES` 收口） | 保持现有角色不变 |
| **迁移工具与唯一源** | `node-pg-migrate@9.0.0` + 原生版本化 SQL：`apps/mcp-gateway/db/main/migrations/0001_gateway_foundation.sql` | 无新增迁移文件 |
| **起止 Revision** | `empty` → `0001_gateway_foundation` | 不适用 |
| **受管 SQL 交付路径** | `apps/mcp-gateway/db/main/sql/bootstrap.sql`、`sql/upgrades/empty__0001_gateway_foundation.sql`、`sql/manifest.json`（由 `pnpm db:sql -F mcp-gateway` 确定性生成，`db:sql:check` 校验零漂移） | 不适用 |
| **真实受管命令** | `pnpm db:provision -F mcp-gateway`、`pnpm db:migrate -F mcp-gateway`、`pnpm db:sql -F mcp-gateway`、`pnpm db:sql:check -F mcp-gateway`、`pnpm db:apply-sql -F mcp-gateway -- --from empty --to 0001_gateway_foundation`、`pnpm db:seed -F mcp-gateway`（对应包脚本 `"seed": "node scripts/db-seed.mjs"`） | 根 `pnpm start` 与 `deploy/compose/compose.yaml` 新增 `mcp-gateway-migrate` 步骤 |
| **旧数据处理与恢复策略** | 首版新建独立库，不影响既有 `web/main`、`agent/main` 与零售库；生产恢复采用 `pg_dump --schema=gateway --schema=gateway_meta` 备份并在新供应的同所有权库 `pg_restore` 核验版本与只追加权限后切流，保留旧库备查 | 无存量表破坏性变更 |

##### `mcp-gateway/main` 核心表设计（均位于 `gateway` schema）

1. **`gateway.mcp_servers`（上游 MCP 服务注册表）**
   - 主键与唯一键：`id UUID PK`、`slug VARCHAR(64) UNIQUE`。
   - 核心字段：`name VARCHAR(120)`、`summary TEXT`、`scope_level VARCHAR(24)`（`platform_public` / `tenant_shared` / `workspace_shared`）、`owner_tenant_id UUID NULL`、`owner_workspace_id UUID NULL`、`source_kind VARCHAR(24)`（`builtin_data` / `custom_remote`）、`endpoint VARCHAR(2048)`、`auth_type VARCHAR(24)`（`none` / `bearer` / `hmac_obo`）、`credential_ciphertext TEXT NULL`（AES-256-GCM 密文，只写不回显）、`credential_hint VARCHAR(32) NULL`、`lifecycle_state VARCHAR(24)`（六态）、`max_inflight SMALLINT DEFAULT 4`、`timeout_ms INTEGER DEFAULT 15000`、`revision INTEGER NOT NULL DEFAULT 1`、`created_at`、`updated_at`。
2. **`gateway.mcp_tools`（受管工具目录、64 字符安全别名、质量评分与 Schema 指纹锁表）**
   - 主键与唯一键：`id UUID PK`、`server_id UUID FK -> gateway.mcp_servers(id) ON DELETE CASCADE`、`UNIQUE(server_id, remote_name)`、`UNIQUE(namespaced_name)`。
   - **命名空间长度保证**：为严格适配 Agent `ToolFunction.name` 的 `<= 64` 字符上限（`schemas.py:337`），当 `mcp_<slug>__<remote_name>` 长度 `<= 63` 时直接使用，超出时确定性生成 `<前52字符>_<sha256前10位>`（恒 `<= 63` 字符）存入 `namespaced_name VARCHAR(64)`。
   - 治理字段：`description TEXT`、`input_schema JSONB`、`output_schema JSONB NULL`、`annotations_json JSONB`、`ui_resource_uri VARCHAR(512) NULL`、`domain_tags TEXT[]`、`risk_tier VARCHAR(24)`、`lifecycle_state VARCHAR(24)`、`replacement_tool VARCHAR(64) NULL`、`approved_schema_hash CHAR(64)`、`approved_snapshot_json JSONB`、`drifted_schema_hash CHAR(64) NULL`、`drifted_snapshot_json JSONB NULL`、`static_quality_score SMALLINT`、`poisoning_findings_json JSONB`、`quality_grade VARCHAR(16)`、`telemetry_json JSONB`、`version INTEGER NOT NULL DEFAULT 1`。
3. **`gateway.mcp_tool_policies`（RBAC 与声明式参数级 ABAC 策略表）**
   - 主键与唯一键：`id UUID PK`、`UNIQUE(tenant_id, server_id, remote_name)`（`tenant_id = 00000000-0000-0000-0000-000000000000` 为平台默认基线，对齐 Web 真实角色 `admin` / `analyst` / `viewer` / `auditor` 及外部令牌角色 `ops_manager`）。
   - 核心字段：`allowed_roles TEXT[]`、`required_scopes TEXT[]`、`risk_tier_override VARCHAR(24) NULL`、`abac_rules_json JSONB`、`updated_by_user_id UUID NULL`、`updated_at TIMESTAMPTZ`。
4. **`gateway.workspace_bindings`（Compass 工作区启用的网关服务绑定表）**
   - 主键：`PRIMARY KEY (tenant_id, workspace_id, server_id)`；字段：`enabled BOOLEAN NOT NULL DEFAULT true`、`loading_mode VARCHAR(16) DEFAULT 'auto'`、`updated_at TIMESTAMPTZ`。
5. **`gateway.access_tokens`（外部/受控访问令牌元数据表）**
   - 主键与唯一键：`id UUID PK`、`token_sha256 CHAR(64) UNIQUE`（仅存 SHA-256 摘要，不存明文）；绑定 `(tenant_id, workspace_id, bound_user_id, actor_display_name, roles, scopes, client_kind, expires_at, revoked_at)`。
6. **`gateway.approval_proposals`（L3 高危写操作持久审批、短期执行租约与防重放表）**
   - 主键与唯一键：`id UUID PK`、`idempotency_key VARCHAR(128) UNIQUE`。
   - 核心字段：`tenant_id UUID`、`workspace_id UUID`、`run_id UUID NULL`、`call_id VARCHAR(128)`、`server_slug VARCHAR(64)`、`remote_tool_name VARCHAR(128)`、`namespaced_tool_name VARCHAR(64)`、`schema_hash CHAR(64)`、`proposal_hash CHAR(64)`、`redacted_args_json JSONB`、`initiator_user_id UUID`、`initiator_roles TEXT[]`、`status VARCHAR(24)`（`pending` / `approved` / `executing` / `rejected` / `expired` / `consumed`）、`lease_until TIMESTAMPTZ NULL`、`decided_by_user_id UUID NULL`、`decider_roles TEXT[] NULL`、`decision_reason TEXT NULL`、`decided_at TIMESTAMPTZ NULL`、`consumed_at TIMESTAMPTZ NULL`、`downstream_result_json JSONB NULL`、`expires_at TIMESTAMPTZ`、`created_at TIMESTAMPTZ`。
7. **`gateway.tool_audit_log`（全链路不可篡改追加只写审计表）**、**`gateway.lifecycle_events`** & **`gateway.security_alerts`**
   - `tool_audit_log` 与 `lifecycle_events` 仅向 `compass_gateway_runtime` 授予 `SELECT, INSERT` 及序列 `USAGE, SELECT`，无 `UPDATE`、`DELETE`、`TRUNCATE` 权限。
   - 另含演示/验收业务状态表 `gateway.marketing_campaigns_state` 与 `gateway.ops_tickets_state`（存储 `omni-marketing-ops-mcp` 的受控预算调整与工单幂等执行账本 `idempotency_key UNIQUE`）。

```mermaid
erDiagram
    mcp_servers ||--o{ mcp_tools : "包含工具"
    mcp_servers ||--o{ mcp_tool_policies : "绑定策略"
    mcp_servers ||--o{ workspace_bindings : "空间启用"
    mcp_tools ||--o{ lifecycle_events : "版本留痕"
    mcp_tools ||--o{ security_alerts : "异常预警"
    approval_proposals ||--o{ tool_audit_log : "关联审计"

    mcp_servers {
        uuid id PK
        varchar slug UK "命名空间标识"
        varchar scope_level "platform_public|tenant_shared|workspace_shared"
        uuid owner_tenant_id "逻辑租户ID"
        varchar endpoint "Streamable HTTP地址"
        text credential_ciphertext "AES-256-GCM密文"
        varchar lifecycle_state "六态生命周期"
    }
    mcp_tools {
        uuid id PK
        uuid server_id FK
        varchar remote_name "原始工具名"
        varchar namespaced_name UK "最长63字符安全别名"
        varchar risk_tier "L1..L4风险等级"
        varchar lifecycle_state "六态生命周期"
        char approved_schema_hash "锁定SHA-256指纹"
        smallint static_quality_score "0-100准入分"
        varchar quality_grade "healthy|warning|degraded|blocked"
    }
    approval_proposals {
        uuid id PK
        varchar idempotency_key UK "下游唯一幂等键"
        char proposal_hash "规范化参数SHA-256"
        varchar status "pending|approved|executing|consumed|rejected|expired"
        timestamptz lease_until "短期执行租约防死锁"
        timestamptz expires_at "过期时间"
        timestamptz consumed_at "单次消费完成时间戳"
    }
    tool_audit_log {
        bigserial id PK
        uuid call_id "单次调用关联ID"
        varchar phase "admission|completion|export"
        varchar trace_id "全链路追踪号"
        uuid tenant_id "隔离租户"
        varchar decision "策略裁决枚举"
        char schema_hash "调用时锁定指纹"
        jsonb redacted_args_json "脱敏入参"
    }
```

#### 2.1.2 数据流设计

1. **低延迟七步数据面拦截与短 TTL 指纹核验流**：
   - `upstreamPool` 使用服务托管凭据维护到各上游 MCP Server 的受控会话，缓存最新工具契约（监听 `notifications/tools/list_changed` + `5s` 短周期异步/到期刷新，红队模拟切换时立即触发缓存失效）。
   - `gatewayMs` 严格统计网关自身 CPU 与本地审计落盘耗时，扣除任何上游网络 I/O 往返，确保 `P95 <= 15 ms` 口径准确（`NFR-01`）。
   - 任何阻断或放行均先追加写入 `gateway.tool_audit_log(phase='admission')`；转发最后一跳剔除调用方令牌，仅注入解密托管凭据与按 `HKDF(MCP_GATEWAY_SERVICE_SECRET, server.id)` 独立派生的 `X-MCP-Subject-Assertion(aud=server.slug)`，阻断下游反向冒充网关入口（`BR-01`）。
2. **L3 高风险写操作双端防死锁、防篡改、防重放流**：
   - **挂起预登记**：Compass Agent 执行 L3 工具时，通过异步钩子 `RegisteredTool.prepare_approval` 调用网关 `/internal/v1/approvals/propose`，网关校验发起人 RBAC/ABAC 通过后创建 `pending` 提案并返回 `{ approvalId, proposalHash, idempotencyKey, expiresAt }`；Agent 返回 `PreparedApproval(proposal=ToolApprovalProposal(...), private={"gatewayApprovalId": ..., "idempotencyKey": ...})`，Run 持久进入 `Waiting`，前端展示 `.durable-approval`（`CP-04`），上游 `0` 请求。
   - **批准同步与租约恢复**：具备权限的租户 `admin` 在 `.durable-approval` 批准（或在网关治理台批准外部 Harness 提案）→ Agent 在恢复执行边界（`durable_service` 已向 Web `/api/internal/analysis/authorize` 二次复验发起人与审批人当前有效权限与 `actorRoles`）幂等调用网关 `/internal/v1/approvals/:id/decide` 登记批准人及角色（若用户在 `.durable-approval` 拒绝，则在 `sessions.py:decide` 同步关闭网关提案为 `rejected`），随后通过 MCP `call_tool(..., meta={"approval": {"approvalId": ..., "idempotencyKey": ...}})` 发起执行。
   - **原子租约与幂等完成**：网关 `SELECT ... FOR UPDATE` 核验：① 租户空间匹配；② 未处于 `consumed`；③ 处于 `approved`（或 `executing` 且 `lease_until < NOW()` 超时可重入）；④ `expires_at > NOW()`；⑤ 当前参数重算 `proposal_hash` 完全一致；⑥ 发起人与审批人当前角色仍满足该工具写权限。通过后置 `status='executing', lease_until=NOW()+30s` 释放行锁并携 `Idempotency-Key` 调下游：成功则置 `status='consumed', consumed_at=NOW(), downstream_result_json=...`；下游网络超时未完成则回退为 `status='approved', lease_until=NULL` 允许安全重试。一旦 `consumed`，后续任何重放请求 `100%` 拒绝并记审计。
3. **Chat 内嵌 MCP App 轻量投影与 Host Bridge 交互流**：
   - Agent 完成 `render_metric_explorer_app` 或 `render_dashboard_app` 后，向 `RunExecutionNode.mcpApp` 仅写入 `<= 1 KiB` 的轻量引用 `{ resourceUri, serverSlug, title, initialArgs, traceId }`（避免突破 `4 KiB` 流扩展上限），并在 `public_visibility.py` 对本空间获授权读者（含 `analyst`）显式保留。
   - Web `<McpAppHostCard />` 经 BFF 拉取服务端已注入严格 CSP 的 `ui://` HTML，挂载于无同源 `iframe`，初始化后经 Host Bridge `/api/web/v1/mcp-gateway/app-bridge`（仅放行所属 `serverSlug` 的 `L1_read_only` 工具）拉取/刷新下钻数据，每次操作产生 `source_kind='mcp_app'` 审计记录。

#### 2.1.3 接口设计

- **公开协议接口（`apps/mcp-gateway`）**：
  - `GET /healthz`、`GET /readyz`、`GET /.well-known/oauth-protected-resource`
  - `POST /mcp`、`GET /mcp`、`DELETE /mcp`（Streamable HTTP `2025-06-18`，支持 `cgw_live_*` 受控令牌与绑定 `aud="compass-mcp-gateway:/mcp"` 的短期 OBO 令牌）
- **内部治理与审批协同接口（`/internal/v1/*`，要求 `MCP_GATEWAY_SERVICE_SECRET`）**：
  - 概览与令牌：`GET /internal/v1/overview`、`GET/POST /internal/v1/tokens`、`POST /internal/v1/tokens/:id/{revoke,rotate}`
  - 服务准入与目录：`POST /internal/v1/servers/probe`、`GET/POST /internal/v1/servers`、`PATCH /internal/v1/servers/:id`、`PUT /internal/v1/workspaces/:workspaceId/bindings`
  - 动态检索、策略、质量与生命周期：`POST /internal/v1/search/dry-run`、`GET/PUT /internal/v1/policies`、`GET /internal/v1/quality`、`POST /internal/v1/tools/:id/{lifecycle,resign-schema}`
  - L3 持久审批协同：`POST /internal/v1/approvals/propose`、`POST /internal/v1/approvals/:id/decide`、`GET /internal/v1/approvals`
  - 审计、导出与预警：`GET /internal/v1/audit`、`POST /internal/v1/audit/export`、`GET /internal/v1/alerts`、`PATCH /internal/v1/alerts/:id`
  - 测试态红队模拟开关：`POST /internal/v1/redteam/simulate`（仅 `MCP_GATEWAY_REDTEAM_SIMULATION_ENABLED=true` 可用）
- **Web 内部授权与 BFF 增量**：
  - `POST /api/internal/analysis/authorize`：响应新增 `actorRoles: string[]`（如 `["admin"]` 或 `["analyst"]`）与 `actorDisplayName: string`，供 Agent `CurrentAccess` 构造权威网关 OBO 断言。
  - `/api/web/v1/mcp-gateway/{console/*,audit,audit/export,alerts,resources,app-bridge}`：全量 `no-store` 与 JSON Schema / Zod 校验，上游异常统一返回 `503`。
- **Agent OpenAPI 契约增量（`schemas.py` → `pnpm contracts`）**：
  - 新增 `McpAppRef`（`resourceUri`、`serverSlug`、`title`、`initialArgs`、`traceId`，序列化严格 `< 1 KiB`）挂载于 `RunExecutionNode.mcp_app: McpAppRef | None = None`。

### 2.2 配置变更

| 配置项 | 当前用途与来源 | 默认值/缺失行为 | 生效时机 |
| --- | --- | --- | --- |
| `MCP_GATEWAY_DATABASE_URL` | `apps/mcp-gateway` 运行期最小权限 PostgreSQL 连接串 | 本地 `.env.example` 指向 `compass_gateway_runtime@127.0.0.1:55432/compass_mcp_gateway`；缺失时 `/readyz` 返回 `503` | 进程启动 |
| `MCP_GATEWAY_MIGRATION_DATABASE_URL` / `MCP_GATEWAY_PROVISION_DATABASE_URL` | `mcp-gateway` 独立迁移与首次本地供应连接串 | 仅迁移/供应脚本读取，运行进程隔离 | 迁移/供应执行 |
| `MCP_GATEWAY_PORT` / `MCP_GATEWAY_URL` / `MCP_GATEWAY_PUBLIC_URL` | 网关监听端口、内部服务访问地址与前端展示挂载地址 | 默认 `8105` / `http://127.0.0.1:8105`（Compose 内 `AGENT` 与 `WEB` 访问 `http://mcp-gateway:8105`）；未配置时 Agent 仅启用个人 `McpConnection` | 进程启动 |
| `MCP_GATEWAY_SERVICE_SECRET` | Web、Agent 与网关内部 API 及入口 OBO 签名根密钥 | 本地受控默认值，CI（`compass.yml`）与生产注入高熵随机值 | 进程启动 |
| `MCP_GATEWAY_ENCRYPTION_KEY` | 网关加密托管上游凭据的 32 字节密钥 | 本地/CI 自动初始化或环境注入 | 进程启动 |
| `MCP_GATEWAY_ALLOWED_ORIGINS` / `MCP_GATEWAY_LOCAL_FIXTURE_ORIGINS` | 网关访问外部上游服务的 HTTPS Origin 白名单与本地测试白名单 | 默认仅放行内置上游与显式白名单；`undici` 连接层拦截私网与 `169.254.0.0/16` | 探测与调用 |
| `AGENT_API_URL` / `COMPASS_AGENT_SERVICE_TOKEN`（注入 `mcp-gateway`） | 供内置 `compass-dynamic-dashboard-mcp` 读取/创建第 30 课真实工作区看板资产 | 可选；Agent 未在线时自动回退网关内置受控多租户基准看板规格 | 按需调用 |
| `MCP_GATEWAY_REDTEAM_SIMULATION_ENABLED` | 受控契约投毒漂移与超时故障模拟开关 | `local`/`test` 为 `true`，生产默认 `false` | 进程启动 |

> 包级环境变量透传在 `apps/mcp-gateway/turbo.json` 独立声明（参照 `apps/agent/turbo.json`），避免污染根 `turbo.json` 中 `home` 等无关应用的构建缓存指纹。

### 2.3 分模块详细设计

#### 2.3.1 `apps/mcp-gateway` 传输安全、内置服务与质量治理

1. **Node.js 24 防 DNS Rebinding 与保留 TLS SNI（`src/security/endpoint-policy.ts`）**：
   - 使用 Node 内置 `undici.Agent({ connect: { lookup } })` 构造上游专用 `fetch` 客户端（`redirect: "error"`），在 TCP 连接建立时的自定义 `lookup` 回调内解析并逐一校验全部返回 IP（覆盖 IPv4 与 IPv6 `::ffff:` 映射地址）：永久阻断 `169.254.0.0/16`、`fe80::/10`、多播、未指定地址，对非显式本地测试白名单阻断 `127.0.0.0/8`、`::1`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`fc00::/7`。既保留原始 HTTPS 域名完成标准 TLS 证书 SAN/SNI 校验，又彻底消除校验后二次 DNS 解析的 Rebinding 窗口（`NFR-03`）。
2. **受众隔离签名机制（`src/security/tokens.ts`）**：
   - 入口短期 OBO 令牌强制校验 `aud === "compass-mcp-gateway:/mcp"` 与 `exp`；转发至内置上游的 `X-MCP-Subject-Assertion` 采用 `crypto.hkdfSync("sha256", serviceSecret, server.id, "compass-upstream-assertion", 32)` 派生子密钥并绑定 `aud = server.slug`（外部自定义上游仅注入管理员托管 Bearer 凭据，不发送内部 HMAC 断言）。
3. **三个默认数据场景 MCP Server 与预置策略矩阵**：
   - `compass-dynamic-dashboard-mcp`（`platform_public`）：`list_dashboards`（L1）、`get_dashboard_spec`（L1）、`create_or_update_dashboard`（L2，映射 Agent `local_artifact`）、`render_dashboard_app`（L1 + `ui://compass-dashboard/viewer`）；配置 `AGENT_API_URL` 与 `COMPASS_AGENT_SERVICE_TOKEN` 时同步读取第 30 课真实看板，离线时返回严格按 `tenantId` 隔离的预置看板。
   - `data-profiling-bi-mcp`（`platform_public`）：`profile_business_dataset`（L1）、`drilldown_metric_anomaly`（L1，预置华东工作区 `analyst` 参数级 ABAC `region in ["east"]`，`admin` 允许 `["east","north","south"]`）、`render_metric_explorer_app`（L1 + `ui://data-explorer/metric-drilldown`）。
   - `omni-marketing-ops-mcp`（`tenant_shared`）：`get_campaign_performance`（L1，对 `analyst` / `admin` 开放）、`adjust_campaign_budget`（L3 审批，仅允许 `admin` / `ops_manager` 且 ABAC 限定 `region in ["east"] && |budget_delta| <= 50000`）、`create_ops_ticket`（L3 审批，仅允许 `admin` / `ops_manager`）。

#### 2.3.2 `apps/agent` 企业网关桥接与持久审批（`FR-C01`）

1. **真实角色透传**：Web `/api/internal/analysis/authorize` 根据成员租户角色与工作区角色计算 `actorRoles`（租户 `admin` 返回 `["admin"]`；普通成员按工作区授权返回 `["analyst"]` / `["viewer"]` / `["auditor"]`）并随 `CurrentAccess` 传入 Agent。
2. **合法 `ToolPolicy` 与异步 `prepare_approval`**：
   - `L1_read_only` → `ToolPolicy(effect="read_only", approval="none")`、`ToolGovernance(subagent_allowed=True, scheduler_allowed=True)`；
   - `L2_governed_auto` → `ToolPolicy(effect="local_artifact", approval="none")`、`ToolGovernance(subagent_allowed=False, scheduler_allowed=False)`；
   - `L3_hitl_write`（及未评级默认）→ `ToolPolicy(effect="external_write", approval="required")`、`ToolGovernance(subagent_allowed=False, scheduler_allowed=False)`。
   - L3 工具通过 `RegisteredTool.prepare_approval` 异步调用网关 `/internal/v1/approvals/propose`，保存 `{ gatewayApprovalId, idempotencyKey }` 至 `PreparedApproval.private`；用户做出决定后，`sessions.py:decide` 在 `rejected` 时同步通知网关关闭提案，恢复执行时 `gateway_bridge` 先幂等同步 `approved` 审批人信息至 `/internal/v1/approvals/:id/decide`，再通过扩展后的 `McpSession.call(..., meta={"approval": ...})` 完成调用。
3. **轻量 `mcpApp` 可见性投影**：在 `execution_trace.py` 提取 `_meta.ui` 构造 `McpAppRef`（`<= 1 KiB`），并在 `public_visibility.py`（`managed_events`、`public_event`）中对获权工作区成员保留该字段，确保 `analyst` 角色正常渲染卡片。

#### 2.3.3 `apps/web` 控制面侧栏挂载与 `<McpAppHostCard />` 加固（`FR-08`、`FR-09`、`FR-C02`）

1. **管理侧栏完整挂载（`apps/web/src/lib/page-catalog.ts`）**：
   - 新增 `group("mcp-gateway", "MCP 工具网关", "workspace", "module.admin.capabilities", [["capabilities-mcp", "MCP 工具网关", "admin/capabilities/mcp", "implemented"]])`，并将 `"mcp-gateway"` 加入 `ADMIN_SECTIONS`（紧随 `"models"` 与 `"sandbox"` 之后）；
   - 将 `security-alerts` 标记为 `"implemented"` 并设置 `readPermission = "audit.read"`，使 `auditor` 可只读查看审计与安全预警，隐藏全部写操作入口。
2. **服务端强制 CSP 与只读桥接收敛**：
   - BFF `/api/web/v1/mcp-gateway/resources` 在校验 `mimeType === "text/html;profile=mcp-app"` 后，统一向 HTML `<head>` 最前端注入 `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none';">`，不依赖上游自觉声明；
   - BFF `/api/web/v1/mcp-gateway/app-bridge` 限定仅转发目标 `serverSlug` 下已发布的 `L1_read_only` 工具（任何尝试从微应用桥接调用 L2/L3 写工具直接 `403` 拦截）。

### 2.4 供评审的代码设计（for review check）

完整供评审代码骨架位于同目录 **[CODE_DESIGN.md](CODE_DESIGN.md)**，已同步落实首轮架构评审全部修正：

1. **静态质量评分、防投毒扫描与 63 字符安全命名空间生成**：见 [CODE_DESIGN.md §1.1](CODE_DESIGN.md#11-规范化-schema-指纹锁63-字符命名空间与静态质量防投毒扫描)。
2. **七步治理拦截管道（精确 `gatewayMs` 计时、HKDF 下游断言与短 TTL 指纹核验）**：见 [CODE_DESIGN.md §1.2](CODE_DESIGN.md#12-七步治理拦截管道rbac--参数级-abac--指纹锁--credential-broker)。
3. **L3 四态租约恢复（`pending → approved → executing → consumed`）防死锁/防篡改/防重放状态机**：见 [CODE_DESIGN.md §1.3](CODE_DESIGN.md#13-l3-持久-hitl-提案四态租约与防篡改防重放状态机)。
4. **`mcp-gateway/main` 只追加审计权限与默认权限收口 DDL**：见 [CODE_DESIGN.md §2](CODE_DESIGN.md#2-独立数据库迁移与追加只写权限模型)。
5. **Agent 受众绑定 OBO、合法 `ToolPolicy`、异步 `prepare_approval` 与轻量 `McpAppRef` 适配**：见 [CODE_DESIGN.md §3](CODE_DESIGN.md#3-agent-侧企业网关桥接与持久审批联动)。
6. **Web `<McpAppHostCard />` 稳定引用监听、服务端强制 CSP 与无同源沙箱桥接**：见 [CODE_DESIGN.md §4](CODE_DESIGN.md#4-web-chat-mcp-app-沙箱宿主与-postmessage-桥接)。

---

## 3. 风险评估

| 风险与触发条件 | 影响 | 缓解措施 | 验证方式 |
| --- | --- | --- | --- |
| **R-01：端口 `8104` 与第 14 课 Langfuse 观测栈冲突** | 部署容器后启动 `observability` 端口冲突失败 | 采用 `8105` 作为 `apps/mcp-gateway` 默认端口，挂载配置按 `MCP_GATEWAY_PUBLIC_URL` 动态渲染 | `pnpm test:tooling`、`deploy` + `observability` 共存检查 |
| **R-02：L3 批准后下游瞬时网络超时导致提案锁死或重复扣款** | 恢复重试被拒或预算被重复扣减 | 网关引入 30s `executing` 短期租约态，超时回退 `approved` 允许持原 `Idempotency-Key` 重试；下游凭 `idempotency_key UNIQUE` 保证精确执行一次；成功后置 `consumed` 永久拦截重放 | L3 恢复期故障注入重试测试 + 红队重放测试（Case 4） |
| **R-03：沙箱微应用尝试窃取 Cookie、外发请求或突破 4 KiB 流事件限制** | 会话泄露或 SSE 流写入抛异常崩溃 | `RunExecutionNode.mcp_app` 仅传 `< 1 KiB` 引用元数据；`iframe` 禁用 `allow-same-origin` 且由 BFF 强制注入 `connect-src 'none'` CSP，桥接仅允许 `L1_read_only` 工具 | Playwright 沙箱安全断言与 `analyst` 账号双 App 全链路测试 |
| **R-04：上游自定义端点 DNS Rebinding 或慢响应拖垮网关** | SSRF 内网探测或连接耗尽 | `undici.Agent` 连接层 `lookup` 拦截私网/`169.254.0.0/16` 并禁重定向；单服务独立 `max_inflight` 信号量与滑动窗口断路器自动降级（`NFR-02`, `NFR-03`） | SSRF IPv4/IPv6 单测与故障注入舱壁隔离测试 |
| **R-05：远端 MCP Server 静默篡改工具描述注入越狱指令（Rug Pull）** | 污染模型提示词诱导外传机密 | 短 TTL/事件驱动契约复核对比规范化 `approved_schema_hash`，失配立即 Fail-Closed 置 `quarantined` 并推送 `CP-05` 预警 | 红队测试 Case 5 自动化验证 |

---

## 4. 兼容性考量

| 端与版本/协议组合 | 是否兼容及依据 | breaking change / 旧端行为 | 是否需配套发版与上线顺序 |
| --- | --- | --- | --- |
| **外部标准 MCP Client → `apps/mcp-gateway`** | **完全兼容**：遵循 `2025-06-18` Streamable HTTP 并兼容 `2025-03-26` 握手 | 无破坏性变更；无令牌返回标准 `401` + `WWW-Authenticate` | 网关独立上线即可挂载 |
| **`apps/agent` 存量个人 `McpConnection`、持久 Run 与 `RunExecutionNode` 流协议** | **完全兼容**：保留个人连接逻辑；`mcp_app` 为可选小字段（`< 1 KiB`）；Run 内复用本地冻结目录检索不引发 `tool_catalog_changed` | 未配置 `MCP_GATEWAY_URL` 时零外部网关依赖 | 先供应迁移并启动 `mcp-gateway`，再升级 `web`（含 `actorRoles` 返回）与 `agent` |
| **`apps/web` 既有页面目录、角色体系与组织审计** | **完全兼容**：沿用 `admin` / `analyst` / `viewer` / `auditor` 角色与 `web.audit_events` | 网关离线时仅网关相关 BFF 返回 `503`，不影响登录、普通对话与其他管理页 | 随 `web` 一并发布 |

---

## 5. 任务分解

| 任务 | 关联模块/决策 | 变更文件（新增/修改/删除） | 前置依赖 | 交付物与验收条件 |
| --- | --- | --- | --- | --- |
| **T-01：脚手架与独立数据库 `mcp-gateway/main` 交付** | `apps/mcp-gateway`、D-01、D-03 | 新增：`apps/mcp-gateway/{package.json,turbo.json,tsconfig.json,eslint.config.mjs,README.md}`、`db/main/{README.md,migrations/0001_gateway_foundation.sql,sql/*}`、`scripts/{dev,db-common,db-provision,db-migrate,db-sql,db-seed}.mjs`<br/>修改：`pnpm-lock.yaml`、`docs/database-migrations.md`、`apps/README.md`、`.env.example` | 确认 D-01 端口 | `package.json` 提供 `dev/build/lint/typecheck/test/seed/db:*`；通过 `pnpm test:tooling`；验证空库安装、幂等重跑、SQL 零漂移及 `compass_gateway_runtime` 对审计表 `DELETE/UPDATE` 权限拒绝（`AC-01`, `AC-07`, `AC-08`） |
| **T-02：网关核心协议层、七步治理管道与四态 L3 审批状态机** | `apps/mcp-gateway/src/{security,governance,audit}`、D-02、D-04 | 新增：`src/{index,app,config}.ts`、`src/security/{tokens,credential-vault,endpoint-policy}.ts`、`src/governance/{pipeline,quality-scanner,lifecycle,search-index,circuit-breaker,hitl-proposals}.ts`、`src/audit/audit-ledger.ts` | T-01 | 完成 `/mcp`、OAuth 2.1 元数据、`undici` 防 SSRF、受众隔离 OBO、63 字符命名空间、`gateway_search_tools`、RBAC/ABAC、质量与投毒扫描、短 TTL 指纹锁、L3 `executing` 租约状态机及先行审计；管道压测 `P95 <= 15 ms`（`AC-01`～`AC-05`, `NFR-01`～`NFR-03`） |
| **T-03：三个默认数据场景 MCP Server 与 2 个 MCP App 视图资源** | `apps/mcp-gateway/src/upstreams`、D-02、D-05 | 新增：`src/upstreams/{compass-dashboard-server,data-profiling-server,marketing-ops-server}.ts`、`src/upstreams/ui-bundles/{metric-explorer,dashboard-viewer}.ts` | T-02 | 默认预置发布 3 个服务（10 个工具 + 2 个 `ui://` 资源）；对接 Agent 内部看板接口与多租户隔离数据，实现幂等预算/工单写账本及红队漂移/超时模拟开关（`AC-01`, `AC-05`, `AC-06`） |
| **T-04：Web 真实角色透传与 Compass Agent 网关桥接/持久 HITL/轻量 `mcpApp` 投影** | `apps/web` 授权接口 + `apps/agent`、D-04、D-05 | 新增：`apps/agent/src/compass_agent/tools/mcp/gateway_bridge.py`<br/>修改：`apps/web/src/app/api/internal/analysis/authorize/route.ts`、`apps/web/src/server/composition.ts`、`apps/agent/src/compass_agent/tools/mcp/{client,service}.py`、`apps/agent/src/compass_agent/runtime/{durable_service,execution_trace,public_visibility}.py`、`apps/agent/src/compass_agent/api/sessions.py`、`settings.py`、`schemas.py`、`contracts/*.json`、`apps/web/src/generated/` | T-02, T-03 | `authorize` 返回真实 `actorRoles`；L3 工具经异步 `prepare_approval` 挂起 `.durable-approval` 并在恢复/拒绝时与网关同步（含下游超时重试恢复验证）；`analyst` 可见 `mcp_app` 节点；`pnpm contracts:check` 与 `pnpm test -F agent` 全绿（`FR-C01`, `AC-02`, `AC-04`, `AC-06`, `AC-08`） |
| **T-05：Compass Web 网关治理中心、安全审计/预警台与 Chat 双 MCP App 宿主** | `apps/web`、D-05 | 新增：`apps/web/src/app/api/web/v1/mcp-gateway/**/route.ts`、`apps/web/src/features/mcp-gateway/*`、`apps/web/src/features/security/alerts-page.tsx`、`apps/web/src/components/mcp-app-card.tsx`<br/>修改：`apps/web/src/lib/page-catalog.ts`、`apps/web/src/components/{product-content,analysis-run-turn}.tsx`、`apps/web/src/features/personal/pages.tsx` 及页面目录单测 | T-03, T-04 | `ADMIN_SECTIONS` 挂载 `mcp-gateway` 五页签治理中心与五步向导；点亮 `security-alerts`；接入全链路审计抽屉与 CSV 导出；服务端强制 CSP 渲染双 MCP App 卡片并完成交互下钻、ABAC 拦截与结论回写；桌面/`390 px` 窄屏与键盘走查合规（`AC-02`, `AC-05`～`AC-07`, `NFR-04`） |
| **T-06：工程编排、Docker 部署、CI 接入与全链路红队/E2E 验收套件** | `scripts/`、`deploy/`、`.github/`、全栈验收 | 新增：`deploy/containers/mcp-gateway.Dockerfile`、`apps/mcp-gateway/tests/{unit,db-permissions,redteam-and-e2e,benchmark}.test.ts`、`apps/web/e2e/mcp-gateway-and-apps.spec.ts`<br/>修改：`deploy/compose/compose.yaml`、`deploy/containers/*.Dockerfile`（workspace 清单对齐）、`scripts/{local-ports,start,deploy,smoke}.mjs` 及对应 `*.test.mjs`、`.github/workflows/compass.yml` | T-01～T-05 | 完成外部 MCP Client 跨租户验收、五类红队测试、超 64 字符工具名测试、L3 超时恢复测试、`analyst` 双 MCP App Playwright E2E、`pnpm check`、`pnpm build` 与容器 `smoke` 全套门禁验收（`FR-10`, `AC-01`～`AC-08`） |

---

## 业务测试计划缺口说明

当前 `mai-specs/965-lesson-31-enterprise-mcp-gateway/` 未单设 `test/TEST_PLAN.md`。PRD `AC-01`～`AC-08` 及首轮架构评审补充的 3 项高风险边界场景（① L3 批准恢复期下游瞬时超时重试与完成后防重放；② 非管理员 `analyst` 账号 `visibility.details=false` 下的双 MCP App 渲染、越权大区 ABAC 拦截与结论同步；③ 超 64 字符自定义命名空间工具注册与 Agent 调用）已全部纳入 `T-04`～`T-06` 可执行测试交付清单，可直接支撑完整验收。
