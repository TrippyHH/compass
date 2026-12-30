## 设计目标

新增独立应用 `apps/mcp-gateway`（Node.js 24 + TypeScript，默认端口 `8105`），按 MCP `2025-06-18` Streamable HTTP 与 OAuth 2.1 资源元数据规范建立企业统一工具出口，集中落地全局 RBAC + 参数级 ABAC、Credential Broker、动态工具检索、质量评估与 Schema 指纹防投毒熔断、六态生命周期、L3 持久 HITL 防重放与内核级追加只写审计；同进程挂载三个数据场景标准 MCP Server，并在 Compass Chat 内落地两个沙箱化交互式 MCP App。

| 指标维度 | 性质 | 口径与作用域 | 量化值 |
| --- | --- | --- | --- |
| 网关治理管道耗时 | 设计目标 | 单进程不含上游网络往返的鉴权、策略、指纹核验与先行审计 `P95` | `<= 15 ms` |
| 跨租户与五类红队拦截率 | 设计不变量 | 跨租户访问、只读调写、ABAC 越界、HITL 篡改重放、Rug Pull 漂移 | `100%` |
| 下游凭据明文泄露数 | 设计不变量 | 模型提示词、运行快照、SSE 事件与浏览器响应中的下游密钥出现次数 | `0` |
| 预置数据场景能力 | 初始规模 | 3 个标准 MCP Server、10 个受管工具、2 个 `ui://` MCP App 视图资源 | 默认 `published` |

## 总体方案

企业内 Compass Agent Runtime、Compass Web MCP App 宿主与外部标准 Agent Harness（Claude Code、Cursor、协同助手）全部收敛到 `apps/mcp-gateway` 的 `/mcp` 端点。网关与 `apps/web`、`apps/agent` 严格按 HTTP / MCP 契约解耦，各自维护独立数据库所有权。

```mermaid 企业级 MCP 工具网关全栈架构
flowchart TB
    subgraph Callers["调用方层"]
        IDE["外部 Agent Harness<br/>(Claude Code / Cursor)"]
        ChatHost["Compass Web Chat<br/>(MCP App Sandboxed Host)"]
        AdminUI["Compass Web 治理与安全台<br/>(:8100)"]
        AgentRT["Compass Agent Runtime<br/>(:8102)"]
    end

    subgraph BFF["Web BFF 服务层"]
        ConsoleBFF["控制面与审计代理"]
        AppBridge["MCP App Host Bridge"]
    end

    subgraph Gateway["apps/mcp-gateway (:8105)"]
        McpEndpoint["统一 /mcp 入口 + OAuth 2.1 元数据"]
        Pipeline["七步治理拦截管道 + gateway_search_tools"]
        AdminInternal["内部控制面 /internal/v1/*"]
        subgraph Upstreams["同进程挂载的三个标准 MCP Server"]
            DashSrv["compass-dynamic-dashboard-mcp"]
            ProfSrv["data-profiling-bi-mcp"]
            MktSrv["omni-marketing-ops-mcp"]
        end
    end

    subgraph Databases["PostgreSQL 17 独立数据库层"]
        GwDB[("mcp-gateway/main<br/>gateway / gateway_meta")]
        AgentDB[("agent/main")]
        WebDB[("web/main")]
    end

    IDE -->|"Bearer cgw_live_*"| McpEndpoint
    ChatHost -->|"postMessage JSON-RPC"| AppBridge
    AppBridge -->|"短期签名 OBO 令牌"| McpEndpoint
    AdminUI --> ConsoleBFF
    ConsoleBFF -->|"服务密钥 + 主体上下文"| AdminInternal
    AgentRT -->|"Run 级 OBO 令牌"| McpEndpoint

    McpEndpoint --> Pipeline
    Pipeline -->|"托管密钥 + 主体签名断言"| DashSrv
    Pipeline -->|"托管密钥 + 主体签名断言"| ProfSrv
    Pipeline -->|"托管密钥 + 主体签名断言"| MktSrv
    Pipeline --> GwDB
    AdminInternal --> GwDB
    DashSrv -->|"内部 HTTP"| AgentRT
    AgentRT --> AgentDB
    BFF --> WebDB
```

关键取舍如下：
1. **端口隔离（`8105` 待确认）**：仓库第 14 课 Langfuse 观测栈与 CI 工作流已绑定 `127.0.0.1:8104`；网关默认使用 `8105`，挂载配置代码片段按实际运行地址动态生成，零冲突兼容既有全套验证链路。
2. **同进程挂载仍走完整协议栈**：三个默认数据场景 MCP Server 作为标准 Streamable HTTP 子端点挂载于 `/internal/upstreams/<slug>/mcp`，由网关以真实上游身份探测、锁定指纹并经 Credential Broker 转发，杜绝绕过治理管道的内部特权分支。

## 核心对象建模与持久化

网关拥有独立逻辑数据库 `mcp-gateway/main`（库名 `compass_mcp_gateway`，业务 schema `gateway`，迁移账本 `gateway_meta`）。跨服务租户、空间与用户仅保存逻辑 UUID，不建跨库外键。

| 表名 | 所属库 | 职责说明 | 运行账号权限 |
| --- | --- | --- | --- |
| `gateway.mcp_servers` | `mcp-gateway/main` | 上游服务作用域、端点、AES-256-GCM 密文凭据与六态生命周期 | `SELECT, INSERT, UPDATE, DELETE` |
| `gateway.mcp_tools` | `mcp-gateway/main` | 工具命名空间、风险等级、静态质量分、锁定 `approved_schema_hash` 与漂移快照 | `SELECT, INSERT, UPDATE, DELETE` |
| `gateway.mcp_tool_policies` | `mcp-gateway/main` | 租户/全局 RBAC 角色列表、Scope 要求与声明式参数级 ABAC 约束 | `SELECT, INSERT, UPDATE, DELETE` |
| `gateway.workspace_bindings` | `mcp-gateway/main` | Compass 工作区默认或按需勾选启用的网关服务集合及加载模式 | `SELECT, INSERT, UPDATE, DELETE` |
| `gateway.access_tokens` | `mcp-gateway/main` | 受控访问令牌 `SHA-256` 摘要、绑定租户/空间/角色/Scope、到期与吊销状态 | `SELECT, INSERT, UPDATE, DELETE` |
| `gateway.approval_proposals` | `mcp-gateway/main` | L3 写操作 `proposal_hash`、有效期、`consumed_at` 单次消费锁与 `idempotency_key` | `SELECT, INSERT, UPDATE, DELETE` |
| `gateway.tool_audit_log` | `mcp-gateway/main` | 全链路不可篡改工具审计（`admission` / `completion` / `export` 追加事件） | **仅 `SELECT, INSERT`** |
| `gateway.lifecycle_events` | `mcp-gateway/main` | 生命周期流转与契约指纹重签不可变历史账本 | **仅 `SELECT, INSERT`** |
| `gateway.security_alerts` | `mcp-gateway/main` | Rug Pull 漂移熔断、质量降级与越权激增实时安全预警 | `SELECT, INSERT, UPDATE, DELETE` |

```mermaid mcp-gateway/main 实体关系图
erDiagram
    mcp_servers ||--o{ mcp_tools : "1:N 纳管工具"
    mcp_servers ||--o{ mcp_tool_policies : "1:N 权限策略"
    mcp_servers ||--o{ workspace_bindings : "1:N 空间绑定"
    mcp_tools ||--o{ lifecycle_events : "1:N 状态留痕"
    mcp_tools ||--o{ security_alerts : "1:N 熔断告警"
    approval_proposals ||--o{ tool_audit_log : "1:N 审批追溯"

    mcp_servers {
        uuid id PK
        varchar slug UK
        varchar scope_level
        varchar endpoint
        text credential_ciphertext
        varchar lifecycle_state
    }
    mcp_tools {
        uuid id PK
        uuid server_id FK
        varchar remote_name
        varchar namespaced_name UK
        varchar risk_tier
        varchar lifecycle_state
        char approved_schema_hash
        smallint static_quality_score
    }
    approval_proposals {
        uuid id PK
        varchar idempotency_key UK
        char proposal_hash
        varchar status
        timestamptz expires_at
        timestamptz consumed_at
    }
    tool_audit_log {
        bigserial id PK
        uuid call_id
        varchar phase
        varchar trace_id
        uuid tenant_id
        varchar decision
        char schema_hash
    }
```

初始化预置规模：执行 `pnpm db:seed -F mcp-gateway` 幂等写入 3 个默认数据场景服务、10 个 `published` 工具、2 个 `ui://` 资源映射及基线 RBAC/ABAC 策略（如 `analyst` 只读且 `region in ["east"]`，`ops_manager`/`admin` 可发起 `|budget_delta| <= 50000` 的华东预算 L3 审批）。

{{code:gateway_sql}}

## 上层应用与预置数据场景体系

网关向上层调用方提供三组标准能力面：

1. **统一 Agent 数据面（`/mcp`）**：提供 `gateway_search_tools` 动态工具检索与按命名空间隔离的受管工具执行。
2. **三个默认数据场景 MCP Server**：
   - `compass-dynamic-dashboard-mcp`：`list_dashboards`（L1）、`get_dashboard_spec`（L1）、`create_or_update_dashboard`（L2/L3）、`render_dashboard_app`（L1，关联 `ui://compass-dashboard/viewer`）。
   - `data-profiling-bi-mcp`：`profile_business_dataset`（L1）、`drilldown_metric_anomaly`（L1，受大区 ABAC 约束）、`render_metric_explorer_app`（L1，关联 `ui://data-explorer/metric-drilldown`）。
   - `omni-marketing-ops-mcp`：`get_campaign_performance`（L1）、`adjust_campaign_budget`（L3，受大区与金额上限 ABAC + 持久 HITL + 幂等键保护）、`create_ops_ticket`（L3），附带测试态受控契约漂移与故障模拟开关。
3. **Web 治理控制面与 Chat 宿主面**：`admin/capabilities/mcp` 五页签治理中心、`admin/security/audit` 全链路审计与 CSV 导出、`admin/security/alerts` 熔断预警台，以及 Chat 内嵌 `<McpAppHostCard />`。

## 核心模块详解

### 七步数据面治理管道与防投毒指纹锁

每次 `tools/call` 严格按固定顺序穿过七道关卡：身份解析 → 生命周期与断路器门禁 → 全局 RBAC 与参数级 ABAC → 运行期规范化 Schema `SHA-256` 指纹比对 → 风险等级与 L3 持久 HITL 核验 → 先行追加审计落盘 → Credential Broker 换签转发。

```mermaid L3 持久审批与防篡改重放时序
sequenceDiagram
    participant User as "授权运营主管"
    participant Web as "Compass Web (.durable-approval)"
    participant Agent as "Compass Agent Runtime"
    participant Gw as "apps/mcp-gateway"
    participant Ops as "omni-marketing-ops-mcp"

    User->>Web: 请求下调华东直播计划预算 20,000 元
    Web->>Agent: 提交分析 Run
    Agent->>Gw: 预登记提案 /internal/v1/approvals/propose (region=east, delta=-20000)
    Gw->>Gw: 校验 RBAC/ABAC 通过，生成 proposal_hash 与 idempotency_key，落库 pending
    Gw-->>Agent: 返回 approvalId + proposalHash + expiresAt
    Agent-->>Web: Run 进入 Waiting，渲染 .durable-approval 卡片 (上游 0 请求)
    User->>Web: 点击「批准执行」
    Web->>Gw: 记录人工批准状态 approved
    Web->>Agent: 提交 decisions 恢复 Run
    Agent->>Gw: tools/call adjust_campaign_budget (附 approvalId + idempotencyKey)
    Gw->>Gw: SELECT FOR UPDATE 锁行，核验未过期、未消费、双人角色与 proposal_hash 一致，抢占 30s executing 租约
    Gw->>Ops: 注入托管凭据 + HKDF 派生 X-MCP-Subject-Assertion + Idempotency-Key
    Ops-->>Gw: 唯一一次执行预算变更并返回新回执
    Gw->>Gw: 置 status=consumed 永久封存提案（若下游网络超时则释放回 approved 允许安全重试）
    Gw-->>Agent: 记录 completion 审计并返回 structuredContent
```

准入静态质量评估对工具描述、参数说明覆盖率、`additionalProperties: false`、`outputSchema` 与提示词投毒正则统一打分，并保证命名空间别名 `<= 63` 字符适配 Agent 契约上限；运行期结合短 TTL 契约复核与 `undici` 连接层防 DNS Rebinding 守护，一旦远端契约哈希偏离 `approved_schema_hash`，立即自动置为 `quarantined` 并产生 `CP-05` 预警。

{{code:quality_scanner}}

{{code:ssrf_policy}}

{{code:governance_pipeline}}

{{code:hitl_proposals}}

### Chat 内嵌 MCP App 沙箱宿主与双向桥接

`<McpAppHostCard />` 采用 `sandbox="allow-scripts"`（禁止 `allow-same-origin`）配合内联 CSP `connect-src 'none'` 渲染 `ui://` 微应用，彻底切断微应用读取宿主 Cookie/Storage 或私自发起网络请求的路径。卡片内所有筛选下钻均通过 `postMessage` JSON-RPC 2.0 经宿主校验 `event.source === iframe.contentWindow` 后，由 Web BFF 换签当前登录用户的短期 OBO 断言送入网关 `/mcp` 鉴权与审计。

```mermaid Chat MCP App 沙箱交互与权限拦截时序
sequenceDiagram
    participant Analyst as "华东业务分析师"
    participant Iframe as "沙箱 iframe (null Origin)"
    participant Host as "Web McpAppHostCard"
    participant BFF as "Web BFF (/app-bridge)"
    participant Gw as "apps/mcp-gateway (/mcp)"
    participant Prof as "data-profiling-bi-mcp"

    Analyst->>Iframe: 切换渠道为「直播电商」下钻
    Iframe->>Host: postMessage JSON-RPC tools/call (region=east, channel=live)
    Host->>BFF: 校验 contentWindow 与方法白名单后转发
    BFF->>Gw: 附带当前用户短期 OBO 令牌调用 /mcp
    Gw->>Gw: RBAC/ABAC 校验通过 + 写入 mcp_app 准入审计
    Gw->>Prof: 转发查询华东直播明细
    Prof-->>Iframe: 经网关、BFF、Host 返回结构化明细刷新趋势与表格
    Analyst->>Iframe: 尝试切换大区为「华北大区」
    Iframe->>Host: postMessage JSON-RPC tools/call (region=north)
    Host->>BFF: 转发调用
    BFF->>Gw: 调用 /mcp
    Gw-->>Iframe: 参数级 ABAC 拦截 (region in ["east"]) + 写 denied_abac 审计 + 展示 CP-06 提示
```

{{code:mcp_app_host}}

## 实现参考

变更文件清单按子系统边界划分（生成产物标 `[生成]`）：

```text 变更文件树
apps/mcp-gateway/
  + package.json                                  # @compass/mcp-gateway 独立脚本与依赖声明
  + tsconfig.json / eslint.config.mjs / README.md
  + db/main/migrations/0001_gateway_foundation.sql
  + db/main/sql/bootstrap.sql                     # [生成] 空库完整初始化 SQL
  + db/main/sql/upgrades/empty__0001_gateway_foundation.sql # [生成] 区间增量 SQL
  + db/main/sql/manifest.json                     # [生成] 迁移源与产物 SHA-256 清单
  + scripts/{dev,db-common,db-provision,db-migrate,db-sql,db-seed}.mjs
  + src/{index,app,config}.ts
  + src/security/{tokens,credential-vault,endpoint-policy}.ts
  + src/governance/{pipeline,quality-scanner,lifecycle,search-index,circuit-breaker,hitl-proposals}.ts
  + src/audit/audit-ledger.ts
  + src/upstreams/{compass-dashboard-server,data-profiling-server,marketing-ops-server}.ts
  + src/upstreams/ui-bundles/{metric-explorer,dashboard-viewer}.ts
  + tests/{unit,db-permissions,redteam-and-e2e,benchmark}.test.ts
apps/agent/
  + src/compass_agent/tools/mcp/gateway_bridge.py # 企业网关 OBO 桥接与审批提案适配
  ! src/compass_agent/tools/mcp/service.py        # 挂载网关工具、透传 _meta.ui 与 L3 恢复
  ! src/compass_agent/{settings,schemas}.py       # 新增网关配置与公开节点 mcpApp 可选字段
contracts/ & apps/web/src/generated/
  ! openapi.json / api.d.ts                       # [生成] pnpm contracts 导出类型契约
apps/web/
  ! src/lib/page-catalog.ts                       # 新增 capabilities-mcp，点亮 security-alerts
  ! src/components/{product-content,analysis-run-turn}.tsx
  + src/components/mcp-app-card.tsx               # 沙箱 iframe + postMessage JSON-RPC 宿主容器
  + src/features/mcp-gateway/*                    # 五页签治理中心与五步注册/Diff 复审抽屉
  + src/features/security/alerts-page.tsx         # 安全熔断与质量降级预警台
  ! src/features/personal/pages.tsx               # 安全审计页接入网关全链路审计与证据链抽屉
  + src/app/api/web/v1/mcp-gateway/**/route.ts    # BFF 服务端鉴权与 no-store 代理路由
  + e2e/mcp-gateway-and-apps.spec.ts              # 桌面/390px 窄屏、沙箱隔离与交互闭环 E2E
deploy/ & scripts/
  + deploy/containers/mcp-gateway.Dockerfile
  ! deploy/compose/compose.yaml                   # 新增 mcp-gateway-migrate 与 mcp-gateway 服务
  ! scripts/{local-ports,start,deploy,smoke}.mjs  # 纳管 8105 端口、迁移、容器编排与健康验收
```
