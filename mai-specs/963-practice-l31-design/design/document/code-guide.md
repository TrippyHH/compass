## 附录定位与审查重点

本代码附录对应第 31 课主技术方案的关键实体、状态机不变量与权限边界，全部片段均为待实施设计示意，供实现前架构评审逐项核验。

| 模块骨架 | 目标文件 | 核心不变量与评审检查点 |
| --- | --- | --- |
| 质量与防投毒扫描 | `apps/mcp-gateway/src/governance/quality-scanner.ts` | 规范化键值排序 `SHA-256` 消除哈希抖动；命中隐藏指令一票否决（`blocked`） |
| 七步治理拦截管道 | `apps/mcp-gateway/src/governance/pipeline.ts` | 任何拦截或放行前先行追加 `admission` 审计；剔除调用方令牌、仅注入托管凭据 |
| L3 持久审批防重放 | `apps/mcp-gateway/src/governance/hitl-proposals.ts` | `SELECT ... FOR UPDATE` 原子校验 `proposal_hash`、`expires_at` 与 `consumed_at IS NULL` |
| 审计表只追加权限 | `apps/mcp-gateway/db/main/migrations/0001_gateway_foundation.sql` | 运行角色 `compass_gateway_runtime` 仅获 `SELECT, INSERT`，内核级拒绝删改 |
| Agent 企业网关桥接 | `apps/agent/src/compass_agent/tools/mcp/gateway_bridge.py` | 300 秒短期签名 OBO 令牌、`_meta.ui` 安全提取、定时任务剔除 L3 写工具 |
| Web MCP App 宿主 | `apps/web/src/components/mcp-app-card.tsx` | `sandbox="allow-scripts"` 无同源权限、`contentWindow` 强校验、BFF 换签代理 |

## 静态质量评估与规范化指纹

对工具 `(name, description, inputSchema, outputSchema, annotations)` 递归按字典序序列化后计算 `SHA-256`，同时扫描 `<IMPORTANT>`、覆盖系统指令、凭据外传与零宽字符四类典型 Tool Poisoning 特征。

{{code:quality_scanner}}

## 七步数据面治理拦截管道

数据面按存在性与作用域 → 生命周期与断路器 → RBAC/参数级 ABAC → 实时 Schema 指纹比对 → 风险等级与 L3 提案核验 → 先行落盘准入审计 → Credential Broker 换签转发顺序执行。

{{code:governance_pipeline}}

## L3 高风险写操作四态租约与防篡改重放状态机

恢复执行阶段在单事务内加行锁核对租户空间归属、未过期、未消费、审批人有效权限及重算 `proposal_hash` 一致后，先抢占 30 秒 `executing` 短期租约；下游成功返回后置 `consumed` 永久拦截重放，遇下游网络超时未完成则释放租约回退至 `approved` 允许安全重试。

{{code:hitl_proposals}}

## 连接层防 DNS Rebinding 与 SSRF 端点策略

通过 `undici` 自定义 `lookup` 在套接字建连阶段拦截 IPv4/IPv6（含 `::ffff:` 映射）私网、回环及 `169.254.0.0/16` 元数据地址，同时保留原始 HTTPS 域名确保 TLS SNI 正常校验。

{{code:ssrf_policy}}

## 数据库最小权限与追加只写审计 DDL

`gateway.tool_audit_log` 与 `gateway.lifecycle_events` 显式回收运行角色的全部写改删权限后仅授予 `SELECT, INSERT`，确保应用层即使出现逻辑缺陷也无法擦除或覆写历史审计记录。

{{code:gateway_sql}}

## Compass Agent 网关桥接与持久审批适配

Agent 通过 `sign_gateway_obo_token` 为当前受管 Run 签发短期主体委托令牌接入网关，提取 `ui://` 资源元数据传递至前端，并将网关 `L3_hitl_write` 策略映射为持久审批。

{{code:agent_bridge}}

## Compass Web 沙箱化 MCP App 宿主组件

`<McpAppHostCard />` 在无 `allow-same-origin` 的受限 `iframe` 中挂载 `text/html;profile=mcp-app` 视图，仅响应匹配 `iframe.contentWindow` 的四种 JSON-RPC 方法。

{{code:mcp_app_host}}
