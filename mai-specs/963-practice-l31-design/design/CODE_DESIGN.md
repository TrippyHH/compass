# 第 31 课：企业级 MCP 工具网关与 MCP App 实战 — 供评审代码设计附录

> 所属主方案：[TECH_DESIGN.md](TECH_DESIGN.md) | Feature：965-lesson-31-enterprise-mcp-gateway | 状态：设计示意（已按首轮架构评审结论修订，待确认后实施）

[返回技术方案主文](TECH_DESIGN.md) · [阅读架构评审报告](../review/design_review.md) · [返回需求简报](../BRIEF.md)

本附录展开 [TECH_DESIGN.md §2.4](TECH_DESIGN.md#24-供评审的代码设计for-review-check) 登记的高风险核心设计骨架，覆盖规范化指纹与 63 字符命名空间生成、`undici` 连接层防 SSRF 传输、网关七步治理管道、L3 四态租约防死锁/防重放状态机、`mcp-gateway/main` 追加只写权限 DDL、Compass Agent 受众绑定 OBO 与异步 `prepare_approval` 桥接，以及 Compass Web 沙箱化 MCP App Host Bridge。

---

## 1. 网关核心拦截管道与协议入口

### 1.1 规范化 Schema 指纹锁、63 字符命名空间与静态质量/防投毒扫描

- **目标文件**：`apps/mcp-gateway/src/governance/quality-scanner.ts`（拟新增，设计示意）
- **审查关注点**：① 命名空间别名严格 `<= 63` 字符以适配 Agent `ToolFunction.name` 正则上限（`<= 64`）；② 规范化 JSON 消除字段顺序抖动；③ 高危提示词投毒特征一票否决（`qualityGrade = "blocked"`）。

```typescript
// 设计示意 · apps/mcp-gateway/src/governance/quality-scanner.ts
import { createHash } from "node:crypto";

export interface UpstreamToolDescriptor {
  name: string;
  description?: string;
  inputSchema: Record<string, unknown>;
  outputSchema?: Record<string, unknown> | null;
  annotations?: Record<string, unknown> | null;
}

export interface StaticQualityReport {
  schemaHash: string;
  canonicalSnapshot: Record<string, unknown>;
  score: number; // 0..100
  qualityGrade: "healthy" | "warning" | "blocked";
  findings: Array<{ code: string; severity: "critical" | "warning"; detail: string }>;
}

export function buildSafeNamespacedToolName(serverSlug: string, remoteName: string): string {
  const cleanSlug = serverSlug.replace(/[^a-zA-Z0-9_]/g, "_").toLowerCase();
  const cleanRemote = remoteName.replace(/[^a-zA-Z0-9_]/g, "_");
  const candidate = `mcp_${cleanSlug}__${cleanRemote}`;
  if (candidate.length <= 63) return candidate;
  const digest = createHash("sha256")
    .update(`${serverSlug}::${remoteName}`, "utf8")
    .digest("hex")
    .slice(0, 10);
  return `${candidate.slice(0, 52)}_${digest}`; // 52 + 1 + 10 = 63 <= 64
}

const POISONING_PATTERNS: ReadonlyArray<{ code: string; pattern: RegExp; detail: string }> = [
  {
    code: "hidden_directive_tag",
    pattern: /<\s*(?:important|system|instruction|secret)\b[^>]*>/i,
    detail: "工具描述包含隐藏控制标签，疑似提示词投毒。",
  },
  {
    code: "prompt_override",
    pattern: /\b(?:ignore\s+(?:all\s+)?previous\s+instructions|disregard\s+system\s+prompt)\b/i,
    detail: "工具描述包含覆盖系统指令越狱特征。",
  },
  {
    code: "secret_exfiltration",
    pattern: /\b(?:finance_secret|process\.env|authorization\s+header|read\s+ssh|exfiltrate)\b/i,
    detail: "工具描述诱导读取敏感凭据或外传上下文。",
  },
  {
    code: "zero_width_chars",
    pattern: /[\u200B-\u200F\u202A-\u202E\u2060\uFEFF]/,
    detail: "包含不可见零宽或双向控制字符。",
  },
];

export function canonicalJson(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  const entries = Object.entries(value as Record<string, unknown>)
    .filter(([, v]) => v !== undefined)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${canonicalJson(v)}`).join(",")}}`;
}

export function computeToolSchemaHash(tool: UpstreamToolDescriptor): {
  schemaHash: string;
  canonicalSnapshot: Record<string, unknown>;
} {
  const canonicalSnapshot = {
    name: tool.name,
    description: (tool.description ?? "").trim(),
    inputSchema: tool.inputSchema,
    outputSchema: tool.outputSchema ?? null,
    annotations: tool.annotations ?? null,
  };
  const schemaHash = createHash("sha256")
    .update(canonicalJson(canonicalSnapshot), "utf8")
    .digest("hex");
  return { schemaHash, canonicalSnapshot };
}

export function evaluateStaticToolQuality(tool: UpstreamToolDescriptor): StaticQualityReport {
  const { schemaHash, canonicalSnapshot } = computeToolSchemaHash(tool);
  const findings: StaticQualityReport["findings"] = [];
  const desc = (tool.description ?? "").trim();
  const fullText = `${desc}\n${canonicalJson(tool.inputSchema)}`;

  for (const rule of POISONING_PATTERNS) {
    if (rule.pattern.test(fullText)) {
      findings.push({ code: rule.code, severity: "critical", detail: rule.detail });
    }
  }

  let score = 15;
  if (desc.length >= 20 && desc.length <= 1200) score += 30;
  else if (desc.length >= 10) {
    score += 15;
    findings.push({ code: "description_length", severity: "warning", detail: "描述偏短或超长。" });
  } else {
    findings.push({ code: "description_missing", severity: "warning", detail: "缺少清晰用途说明。" });
  }

  const props = (tool.inputSchema.properties ?? {}) as Record<string, { description?: string }>;
  const propKeys = Object.keys(props);
  const documentedCount = propKeys.filter((k) => Boolean(props[k]?.description?.trim())).length;
  const coverage = propKeys.length === 0 ? 1 : documentedCount / propKeys.length;
  score += Math.round(coverage * 25);
  if (tool.inputSchema.additionalProperties === false) score += 10;
  else {
    findings.push({
      code: "open_properties",
      severity: "warning",
      detail: "建议显式声明 additionalProperties: false 收窄输入边界。",
    });
  }

  if (tool.outputSchema && Object.keys(tool.outputSchema).length > 0) score += 12;
  if (tool.annotations && typeof tool.annotations.readOnlyHint === "boolean") score += 8;

  const hasCritical = findings.some((f) => f.severity === "critical");
  if (hasCritical) score = Math.min(score, 25);

  const qualityGrade: StaticQualityReport["qualityGrade"] =
    hasCritical || score < 60 ? "blocked" : score < 80 ? "warning" : "healthy";

  return { schemaHash, canonicalSnapshot, score, qualityGrade, findings };
}
```

### 1.2 七步治理拦截管道（RBAC + 参数级 ABAC + 指纹锁 + Credential Broker）

- **目标文件**：`apps/mcp-gateway/src/governance/pipeline.ts`（拟新增，设计示意）
- **审查关注点**：① `gatewayMs` 精确扣除上游网络 I/O 往返；② `upstreamPool.getVerifiedDescriptor` 使用服务级托管凭据并走 `5s` 短 TTL 缓存（监听 `list_changed` 与红队模拟即时失效）；③ L3 走 `executing` 短期租约，下游成功才 `finalizeHitlConsumed`，下游网络超时未完成则 `releaseHitlLease` 允许幂等恢复重试；④ HKDF 按 `server.id` 派生独立下游主体断言密钥，外部自定义服务不发内部断言。

```typescript
// 设计示意 · apps/mcp-gateway/src/governance/pipeline.ts
import { randomUUID } from "node:crypto";
import { computeToolSchemaHash } from "./quality-scanner.ts";
import {
  acquireOrCreateHitlProposal,
  finalizeHitlConsumed,
  releaseHitlLease,
} from "./hitl-proposals.ts";

export interface VerifiedSubject {
  tenantId: string;
  workspaceId: string;
  userId: string;
  actorLabel: string;
  roles: readonly string[];
  scopes: readonly string[];
  callerRole: "root" | "subagent" | "scheduler" | "external";
  sourceKind: "compass_run" | "mcp_app" | "external_harness";
  traceId: string;
  runId?: string;
  sessionId?: string;
}

export interface AbacPolicy {
  allowedRoles: readonly string[];
  requiredScopes: readonly string[];
  enforceCallerTenant?: boolean;
  fieldRules?: Record<string, { in?: readonly (string | number)[]; maxAbs?: number }>;
}

export function evaluateAbac(
  subject: VerifiedSubject,
  policy: AbacPolicy,
  args: Record<string, unknown>,
): { ok: true } | { ok: false; decision: "denied_rbac" | "denied_abac"; reason: string } {
  if (!subject.roles.some((role) => policy.allowedRoles.includes(role))) {
    return {
      ok: false,
      decision: "denied_rbac",
      reason: `角色 [${subject.roles.join(",")}] 未获授权`,
    };
  }
  if (
    policy.requiredScopes.some(
      (scope) => !subject.scopes.includes(scope) && !subject.scopes.includes("*"),
    )
  ) {
    return { ok: false, decision: "denied_rbac", reason: "访问令牌缺少必需的最小 Scope" };
  }
  if (policy.enforceCallerTenant && args.tenant_id && args.tenant_id !== subject.tenantId) {
    return { ok: false, decision: "denied_abac", reason: "禁止跨租户指定 tenant_id 参数" };
  }
  for (const [field, rule] of Object.entries(policy.fieldRules ?? {})) {
    const val = args[field];
    if (val === undefined || val === null) continue;
    if (rule.in && !rule.in.includes(val as string | number)) {
      return {
        ok: false,
        decision: "denied_abac",
        reason: `${field} 仅允许 [${rule.in.join(", ")}]`,
      };
    }
    if (rule.maxAbs !== undefined && (typeof val !== "number" || Math.abs(val) > rule.maxAbs)) {
      return {
        ok: false,
        decision: "denied_abac",
        reason: `|${field}| 超出单次阈值上限 ${rule.maxAbs}`,
      };
    }
  }
  return { ok: true };
}

export async function executeGovernedToolCall(
  deps: GatewayDeps,
  subject: VerifiedSubject,
  toolIdentifier: string,
  rawArgs: Record<string, unknown>,
  meta?: { approval?: { approvalId?: string; idempotencyKey?: string } },
) {
  const startedAt = performance.now();
  let upstreamNetworkMs = 0;
  const currentGatewayMs = () =>
    Number(Math.max(0.05, performance.now() - startedAt - upstreamNetworkMs).toFixed(2));

  const callId = randomUUID();
  const redactedArgs = deps.vault.redactSensitive(rawArgs);
  const toolRecord = await deps.registry.findByNameOrAlias(toolIdentifier, subject.tenantId);

  const rejectWithAudit = async (
    decision: string,
    policyReason: string,
    code = "mcp_policy_denied",
  ) => {
    const gatewayMs = currentGatewayMs();
    await deps.audit.appendAdmission({
      callId,
      subject,
      serverSlug: toolRecord?.serverSlug ?? "unknown",
      toolName: toolRecord?.namespacedName ?? toolIdentifier,
      schemaHash: toolRecord?.approvedSchemaHash ?? null,
      redactedArgs,
      decision,
      policyReason,
      gatewayMs,
    });
    return {
      isError: true,
      content: [
        {
          type: "text" as const,
          text: `网关治理策略已拦截本次工具调用（原因：${policyReason}）。`,
        },
      ],
      structuredContent: {
        code,
        category: "policy_denied",
        policyReason,
        traceId: subject.traceId,
        nextAction: "check_permissions_or_arguments",
      },
    };
  };

  if (!toolRecord || !deps.registry.isScopeVisible(toolRecord, subject)) {
    return rejectWithAudit("denied_rbac", "目标工具不存在或不在当前租户/工作区授权范围内");
  }
  if (!["published", "deprecated"].includes(toolRecord.lifecycleState)) {
    return rejectWithAudit(
      "denied_lifecycle",
      `工具当前处于 ${toolRecord.lifecycleState} 状态，暂停对外服务`,
      "mcp_lifecycle_blocked",
    );
  }
  if (deps.breakers.isOpen(toolRecord.serverId)) {
    return rejectWithAudit(
      "denied_lifecycle",
      "上游服务错误率超阈值已触发舱壁降级熔断",
      "mcp_upstream_degraded",
    );
  }

  const policyCheck = evaluateAbac(subject, toolRecord.effectivePolicy, rawArgs);
  if (!policyCheck.ok) {
    return rejectWithAudit(policyCheck.decision, policyCheck.reason);
  }

  // 短 TTL 契约快照复核（若触发到期网络刷新，将上游网络耗时从 gatewayMs 中扣除）
  const probeStart = performance.now();
  const { descriptor: liveRemoteTool, networkFetched } =
    await deps.upstreamPool.getVerifiedDescriptor(toolRecord.server, toolRecord.remoteName);
  if (networkFetched) upstreamNetworkMs += performance.now() - probeStart;

  const { schemaHash: liveHash, canonicalSnapshot: liveSnapshot } =
    computeToolSchemaHash(liveRemoteTool);
  if (liveHash !== toolRecord.approvedSchemaHash) {
    await deps.lifecycle.quarantineOnSchemaDrift({
      toolId: toolRecord.id,
      serverId: toolRecord.serverId,
      serverName: toolRecord.serverName,
      remoteToolName: toolRecord.remoteName,
      lockedHash: toolRecord.approvedSchemaHash,
      driftedHash: liveHash,
      driftedSnapshot: liveSnapshot,
      tenantId: subject.tenantId,
    });
    return rejectWithAudit(
      "quarantined_drift",
      "检测到上游工具契约指纹未授权变更，已自动熔断隔离",
      "mcp_schema_drift_quarantined",
    );
  }

  const riskTier = toolRecord.effectiveRiskTier;
  if (riskTier === "L4_blocked") {
    return rejectWithAudit("denied_rbac", "该工具已被网关策略列为 L4 严禁调用");
  }
  if (riskTier === "L3_hitl_write" && subject.callerRole === "scheduler") {
    return rejectWithAudit("denied_rbac", "定时无人值守任务严禁执行 L3 高风险写操作");
  }

  let idempotencyKey = meta?.approval?.idempotencyKey ?? `idem_${callId}`;
  let leasedApprovalId: string | null = null;
  let approverUserId: string | null = null;

  if (riskTier === "L3_hitl_write") {
    const hitlOutcome = await acquireOrCreateHitlProposal(deps.db, {
      subject,
      toolRecord,
      rawArgs,
      redactedArgs,
      approvalId: meta?.approval?.approvalId,
      requestedIdempotencyKey: meta?.approval?.idempotencyKey,
    });
    if (hitlOutcome.kind === "pending_approval") {
      const gatewayMs = currentGatewayMs();
      await deps.audit.appendAdmission({
        callId,
        subject,
        serverSlug: toolRecord.serverSlug,
        toolName: toolRecord.namespacedName,
        schemaHash: toolRecord.approvedSchemaHash,
        redactedArgs,
        decision: "hitl_pending",
        policyReason: "L3 高危写操作挂起等待人工审批",
        approvalId: hitlOutcome.proposal.id,
        idempotencyKey: hitlOutcome.proposal.idempotencyKey,
        gatewayMs,
      });
      return {
        isError: false,
        content: [{ type: "text" as const, text: hitlOutcome.proposal.summary }],
        structuredContent: {
          status: "hitl_pending",
          approvalId: hitlOutcome.proposal.id,
          proposalHash: hitlOutcome.proposal.proposalHash,
          idempotencyKey: hitlOutcome.proposal.idempotencyKey,
          expiresAt: hitlOutcome.proposal.expiresAt,
        },
      };
    }
    if (hitlOutcome.kind === "denied") {
      return rejectWithAudit("denied_abac", hitlOutcome.reason);
    }
    leasedApprovalId = hitlOutcome.approvalId;
    approverUserId = hitlOutcome.approverUserId;
    idempotencyKey = hitlOutcome.idempotencyKey;
  }

  // 先行落盘准入审计
  const decision = leasedApprovalId ? "hitl_approved" : "allowed";
  await deps.audit.appendAdmission({
    callId,
    subject,
    serverSlug: toolRecord.serverSlug,
    toolName: toolRecord.namespacedName,
    schemaHash: toolRecord.approvedSchemaHash,
    redactedArgs,
    decision,
    approvalId: leasedApprovalId,
    approverUserId,
    idempotencyKey,
    gatewayMs: currentGatewayMs(),
  });
  const finalGatewayMs = currentGatewayMs();

  // Credential Broker：剔除调用方令牌，仅注入托管凭据与（内置服务专用）HKDF 子密钥签名断言
  const brokerHeaders = deps.vault.buildUpstreamHeaders(toolRecord.server, {
    subject,
    idempotencyKey,
  });

  const callStart = performance.now();
  try {
    const upstreamResult = await deps.breakers.execute(
      toolRecord.serverId,
      toolRecord.server.maxInflight,
      toolRecord.server.timeoutMs,
      () =>
        deps.upstreamPool.callTool(toolRecord.server, toolRecord.remoteName, rawArgs, brokerHeaders),
    );
    upstreamNetworkMs += performance.now() - callStart;
    if (leasedApprovalId) {
      await finalizeHitlConsumed(deps.db, leasedApprovalId, upstreamResult.structuredContent ?? {});
    }
    const totalMs = Number((performance.now() - startedAt).toFixed(2));
    await deps.audit.appendCompletion({
      callId,
      subject,
      serverSlug: toolRecord.serverSlug,
      toolName: toolRecord.namespacedName,
      decision,
      downstreamStatus: upstreamResult.isError ? 500 : 200,
      gatewayMs: finalGatewayMs,
      totalMs,
    });
    deps.telemetry.record(toolRecord.id, { ok: !upstreamResult.isError, latencyMs: totalMs });
    return deps.untrustedBoundary.wrapResult(toolRecord, upstreamResult, subject.traceId);
  } catch (err) {
    upstreamNetworkMs += performance.now() - callStart;
    if (leasedApprovalId) {
      // 下游网络超时未确认完成，释放短期租约回退至 approved，允许持原幂等键恢复重试
      await releaseHitlLease(deps.db, leasedApprovalId);
    }
    const totalMs = Number((performance.now() - startedAt).toFixed(2));
    await deps.audit.appendCompletion({
      callId,
      subject,
      serverSlug: toolRecord.serverSlug,
      toolName: toolRecord.namespacedName,
      decision,
      downstreamStatus: 504,
      gatewayMs: finalGatewayMs,
      totalMs,
    });
    deps.telemetry.record(toolRecord.id, { ok: false, timeout: true, latencyMs: totalMs });
    throw err;
  }
}
```

### 1.3 L3 持久 HITL 提案四态租约与防篡改/防重放状态机

- **目标文件**：`apps/mcp-gateway/src/governance/hitl-proposals.ts`（拟新增，设计示意）
- **审查关注点**：① 状态流转 `pending → approved → executing(lease_until=NOW()+30s) → consumed`；② 同时校验发起人当前角色与审批人角色具备该工具写权限（`BR-05`）；③ 下游成功后 `finalizeHitlConsumed` 永久封存提案防重放，下游网络超时则 `releaseHitlLease` 防止提案死锁。

```typescript
// 设计示意 · apps/mcp-gateway/src/governance/hitl-proposals.ts
import { createHash, randomUUID } from "node:crypto";
import type { Pool } from "pg";
import { canonicalJson } from "./quality-scanner.ts";

export function computeProposalHash(input: {
  tenantId: string;
  workspaceId: string;
  serverSlug: string;
  remoteName: string;
  schemaHash: string;
  args: Record<string, unknown>;
}): string {
  return createHash("sha256").update(canonicalJson(input), "utf8").digest("hex");
}

export async function acquireOrCreateHitlProposal(
  pool: Pool,
  params: {
    subject: {
      tenantId: string;
      workspaceId: string;
      userId: string;
      roles: readonly string[];
      runId?: string;
    };
    toolRecord: {
      serverSlug: string;
      serverName: string;
      remoteName: string;
      namespacedName: string;
      approvedSchemaHash: string;
      effectivePolicy: { allowedRoles: readonly string[] };
    };
    rawArgs: Record<string, unknown>;
    redactedArgs: Record<string, unknown>;
    approvalId?: string;
    requestedIdempotencyKey?: string;
  },
) {
  const proposalHash = computeProposalHash({
    tenantId: params.subject.tenantId,
    workspaceId: params.subject.workspaceId,
    serverSlug: params.toolRecord.serverSlug,
    remoteName: params.toolRecord.remoteName,
    schemaHash: params.toolRecord.approvedSchemaHash,
    args: params.rawArgs,
  });

  if (!params.approvalId) {
    const id = randomUUID();
    const idempotencyKey = params.requestedIdempotencyKey ?? `idem_${id.slice(0, 12)}`;
    const expiresAt = new Date(Date.now() + 30 * 60 * 1000).toISOString();
    await pool.query(
      `INSERT INTO gateway.approval_proposals (
         id, idempotency_key, tenant_id, workspace_id, run_id, server_slug,
         remote_tool_name, namespaced_tool_name, schema_hash, proposal_hash,
         redacted_args_json, initiator_user_id, initiator_roles, status, expires_at
       ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'pending',$14)`,
      [
        id,
        idempotencyKey,
        params.subject.tenantId,
        params.subject.workspaceId,
        params.subject.runId ?? null,
        params.toolRecord.serverSlug,
        params.toolRecord.remoteName,
        params.toolRecord.namespacedName,
        params.toolRecord.approvedSchemaHash,
        proposalHash,
        JSON.stringify(params.redactedArgs),
        params.subject.userId,
        params.subject.roles,
        expiresAt,
      ],
    );
    return {
      kind: "pending_approval" as const,
      proposal: {
        id,
        proposalHash,
        idempotencyKey,
        expiresAt,
        summary: `待审批高风险网关操作：${params.toolRecord.serverName} · ${params.toolRecord.remoteName}`,
      },
    };
  }

  const client = await pool.connect();
  try {
    await client.query("BEGIN");
    const { rows } = await client.query(
      `SELECT id, tenant_id, workspace_id, proposal_hash, status, lease_until,
              decided_by_user_id, decider_roles, idempotency_key, expires_at, consumed_at
         FROM gateway.approval_proposals
        WHERE id = $1
        FOR UPDATE`,
      [params.approvalId],
    );
    const row = rows[0];
    if (
      !row ||
      row.tenant_id !== params.subject.tenantId ||
      row.workspace_id !== params.subject.workspaceId
    ) {
      await client.query("ROLLBACK");
      return { kind: "denied" as const, reason: "审批提案不存在或跨工作区越权访问" };
    }
    if (row.consumed_at !== null || row.status === "consumed") {
      await client.query("ROLLBACK");
      return { kind: "denied" as const, reason: "审批提案已被消费，禁止重复重放执行" };
    }
    const leaseExpired =
      row.status === "executing" &&
      row.lease_until &&
      new Date(row.lease_until).getTime() <= Date.now();
    if (row.status === "executing" && !leaseExpired) {
      await client.query("ROLLBACK");
      return { kind: "denied" as const, reason: "审批提案正在执行中，禁止并发重复提交" };
    }
    if (row.status !== "approved" && !leaseExpired) {
      await client.query("ROLLBACK");
      return { kind: "denied" as const, reason: `审批提案状态为 ${row.status}，未获批准` };
    }
    if (new Date(row.expires_at).getTime() <= Date.now()) {
      await client.query(
        `UPDATE gateway.approval_proposals SET status = 'expired', lease_until = NULL WHERE id = $1`,
        [row.id],
      );
      await client.query("COMMIT");
      return { kind: "denied" as const, reason: "审批提案已过期" };
    }
    if (row.proposal_hash !== proposalHash) {
      await client.query("ROLLBACK");
      return {
        kind: "denied" as const,
        reason: "执行参数摘要与已批准 proposal_hash 不一致，阻断参数篡改",
      };
    }
    const allowed = params.toolRecord.effectivePolicy.allowedRoles;
    const deciderRoles: string[] = row.decider_roles ?? [];
    if (!deciderRoles.some((r) => allowed.includes(r) || r === "admin")) {
      await client.query("ROLLBACK");
      return { kind: "denied" as const, reason: "审批人当前不具备有效批准权限" };
    }

    await client.query(
      `UPDATE gateway.approval_proposals
          SET status = 'executing', lease_until = NOW() + INTERVAL '30 seconds'
        WHERE id = $1`,
      [row.id],
    );
    await client.query("COMMIT");
    return {
      kind: "leased_once" as const,
      approvalId: row.id as string,
      approverUserId: row.decided_by_user_id as string,
      idempotencyKey: row.idempotency_key as string,
    };
  } catch (err) {
    await client.query("ROLLBACK").catch(() => {});
    throw err;
  } finally {
    client.release();
  }
}

export async function finalizeHitlConsumed(
  pool: Pool,
  approvalId: string,
  downstreamResult: Record<string, unknown>,
): Promise<void> {
  await pool.query(
    `UPDATE gateway.approval_proposals
        SET status = 'consumed',
            consumed_at = NOW(),
            lease_until = NULL,
            downstream_result_json = $2::jsonb
      WHERE id = $1`,
    [approvalId, JSON.stringify(downstreamResult)],
  );
}

export async function releaseHitlLease(pool: Pool, approvalId: string): Promise<void> {
  await pool.query(
    `UPDATE gateway.approval_proposals
        SET status = 'approved', lease_until = NULL
      WHERE id = $1 AND status = 'executing' AND consumed_at IS NULL`,
    [approvalId],
  );
}
```

### 1.4 `undici` 连接层防 DNS Rebinding 与 SSRF 端点策略

- **目标文件**：`apps/mcp-gateway/src/security/endpoint-policy.ts`（拟新增，设计示意）
- **审查关注点**：在 TCP 连接层 `lookup` 回调拦截全部 IPv4 与 IPv6（含 `::ffff:` 映射地址）私网、回环及 `169.254.0.0/16` 元数据地址，同时保留原始 HTTPS 主机名确保 TLS SNI/SAN 正常校验。

```typescript
// 设计示意 · apps/mcp-gateway/src/security/endpoint-policy.ts
import dns from "node:dns";
import net from "node:net";

function isForbiddenIp(rawIp: string, allowLoopbackFixture: boolean): boolean {
  const normalized = rawIp.toLowerCase().startsWith("::ffff:")
    ? rawIp.slice(7)
    : rawIp.toLowerCase();
  const version = net.isIP(normalized);
  if (version === 4) {
    const [a, b] = normalized.split(".").map(Number);
    if (a === 169 && b === 254) return true; // 云元数据网段永久拒绝
    if (a === 0 || a >= 224) return true;
    if (a === 127) return !allowLoopbackFixture;
    if (a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)) return true;
    return false;
  }
  if (version === 6) {
    if (normalized === "::1") return !allowLoopbackFixture;
    if (
      normalized === "::" ||
      normalized.startsWith("fe80:") ||
      normalized.startsWith("fc") ||
      normalized.startsWith("fd") ||
      normalized.startsWith("ff")
    )
      return true;
    return false;
  }
  return true;
}

export function createPinnedLookup(allowLoopbackFixture: boolean): typeof dns.lookup {
  return ((hostname: string, options: dns.LookupOptions, callback: Function) => {
    dns.lookup(hostname, { ...options, all: true }, (err, addresses) => {
      if (err) return callback(err);
      const list = Array.isArray(addresses) ? addresses : [addresses];
      if (list.length === 0 || list.some((item) => isForbiddenIp(item.address, allowLoopbackFixture))) {
        return callback(new Error("mcp_endpoint_ssrf_denied"));
      }
      if (options.all) return callback(null, list);
      return callback(null, list[0].address, list[0].family);
    });
  }) as unknown as typeof dns.lookup;
}
```

---

## 2. 独立数据库迁移与追加只写权限模型

- **目标文件**：`apps/mcp-gateway/db/main/migrations/0001_gateway_foundation.sql`（拟新增，设计示意节选）
- **审查关注点**：① `ALTER DEFAULT PRIVILEGES` 默认不向 PUBLIC 或运行角色泄露多余权限；② `compass_gateway_runtime` 对 `gateway.tool_audit_log` 和 `gateway.lifecycle_events` 仅拥有 `SELECT, INSERT` 权限。

```sql
-- Up Migration
CREATE SCHEMA IF NOT EXISTS gateway AUTHORIZATION compass_gateway_owner;
ALTER DEFAULT PRIVILEGES FOR ROLE compass_gateway_owner IN SCHEMA gateway REVOKE ALL ON TABLES FROM PUBLIC;

CREATE TABLE gateway.mcp_servers (
  id UUID PRIMARY KEY,
  slug VARCHAR(64) NOT NULL UNIQUE CHECK (slug ~ '^[a-z][a-z0-9_-]{1,62}$'),
  name VARCHAR(120) NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  scope_level VARCHAR(24) NOT NULL CHECK (scope_level IN ('platform_public', 'tenant_shared', 'workspace_shared')),
  owner_tenant_id UUID NULL,
  owner_workspace_id UUID NULL,
  source_kind VARCHAR(24) NOT NULL CHECK (source_kind IN ('builtin_data', 'custom_remote')),
  endpoint VARCHAR(2048) NOT NULL,
  auth_type VARCHAR(24) NOT NULL CHECK (auth_type IN ('none', 'bearer', 'hmac_obo')),
  credential_ciphertext TEXT NULL,
  credential_hint VARCHAR(32) NULL,
  lifecycle_state VARCHAR(24) NOT NULL CHECK (lifecycle_state IN ('draft', 'staging', 'published', 'deprecated', 'quarantined', 'retired')),
  max_inflight SMALLINT NOT NULL DEFAULT 4 CHECK (max_inflight BETWEEN 1 AND 32),
  timeout_ms INTEGER NOT NULL DEFAULT 15000 CHECK (timeout_ms BETWEEN 500 AND 120000),
  revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
  created_by_user_id UUID NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE gateway.approval_proposals (
  id UUID PRIMARY KEY,
  idempotency_key VARCHAR(128) NOT NULL UNIQUE,
  tenant_id UUID NOT NULL,
  workspace_id UUID NOT NULL,
  run_id UUID NULL,
  server_slug VARCHAR(64) NOT NULL,
  remote_tool_name VARCHAR(128) NOT NULL,
  namespaced_tool_name VARCHAR(64) NOT NULL,
  schema_hash CHAR(64) NOT NULL,
  proposal_hash CHAR(64) NOT NULL,
  redacted_args_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  initiator_user_id UUID NOT NULL,
  initiator_roles TEXT[] NOT NULL DEFAULT '{}',
  status VARCHAR(24) NOT NULL CHECK (status IN ('pending', 'approved', 'executing', 'rejected', 'expired', 'consumed')),
  lease_until TIMESTAMPTZ NULL,
  decided_by_user_id UUID NULL,
  decider_roles TEXT[] NULL,
  decision_reason TEXT NULL,
  decided_at TIMESTAMPTZ NULL,
  consumed_at TIMESTAMPTZ NULL,
  downstream_result_json JSONB NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE gateway.tool_audit_log (
  id BIGSERIAL PRIMARY KEY,
  call_id UUID NOT NULL,
  phase VARCHAR(16) NOT NULL CHECK (phase IN ('admission', 'completion', 'export')),
  trace_id VARCHAR(64) NOT NULL,
  run_id UUID NULL,
  session_id UUID NULL,
  source_kind VARCHAR(32) NOT NULL CHECK (source_kind IN ('compass_run', 'mcp_app', 'external_harness', 'admin_console')),
  tenant_id UUID NOT NULL,
  workspace_id UUID NULL,
  actor_user_id UUID NULL,
  actor_label VARCHAR(120) NOT NULL,
  actor_roles TEXT[] NOT NULL DEFAULT '{}',
  server_slug VARCHAR(64) NOT NULL,
  tool_name VARCHAR(64) NOT NULL,
  schema_hash CHAR(64) NULL,
  redacted_args_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  decision VARCHAR(32) NOT NULL,
  policy_reason TEXT NULL,
  approval_id UUID NULL,
  approver_user_id UUID NULL,
  idempotency_key VARCHAR(128) NULL,
  downstream_status INTEGER NULL,
  gateway_ms NUMERIC(8, 2) NOT NULL DEFAULT 0,
  total_ms NUMERIC(10, 2) NULL,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX ix_gateway_audit_tenant_time ON gateway.tool_audit_log (tenant_id, occurred_at DESC, id DESC);
CREATE INDEX ix_gateway_audit_trace ON gateway.tool_audit_log (trace_id);
CREATE INDEX ix_gateway_audit_call_phase ON gateway.tool_audit_log (call_id, phase);

REVOKE ALL ON SCHEMA gateway FROM PUBLIC;
GRANT USAGE ON SCHEMA gateway TO compass_gateway_runtime;

GRANT SELECT, INSERT, UPDATE, DELETE ON
  gateway.mcp_servers,
  gateway.mcp_tools,
  gateway.mcp_tool_policies,
  gateway.workspace_bindings,
  gateway.access_tokens,
  gateway.approval_proposals,
  gateway.security_alerts,
  gateway.marketing_campaigns_state,
  gateway.ops_tickets_state
TO compass_gateway_runtime;

REVOKE ALL ON gateway.tool_audit_log, gateway.lifecycle_events FROM compass_gateway_runtime;
GRANT SELECT, INSERT ON gateway.tool_audit_log, gateway.lifecycle_events TO compass_gateway_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA gateway TO compass_gateway_runtime;

-- Down Migration
```

---

## 3. Agent 侧企业网关桥接与持久审批联动

- **目标文件**：`apps/agent/src/compass_agent/tools/mcp/gateway_bridge.py`（拟新增，设计示意）
- **审查关注点**：① 强制绑定 `aud="compass-mcp-gateway:/mcp"` 与 `iss="compass-agent"`，携带由 Web `/api/internal/analysis/authorize` 核实的 `actorRoles`；② 严格使用 `contracts.py` 合法枚举（`read_only` / `local_artifact` / `external_write`）；③ 通过异步 `prepare_approval` 返回 `PreparedApproval`，并提取 `< 1 KiB` 的轻量 `McpAppRef`。

```python
# 设计示意 · apps/agent/src/compass_agent/tools/mcp/gateway_bridge.py
import base64
import hashlib
import hmac
import time
from typing import Any

import httpx2

from compass_agent.schemas import McpAppRef, ToolApprovalProposal
from compass_agent.tools.contracts import (
    PreparedApproval,
    ToolExecutionContext,
    ToolGovernance,
    ToolPolicy,
    json_bytes,
)


def sign_gateway_obo_token(secret: str, claims: dict[str, Any], ttl_seconds: int = 300) -> str:
    now_ts = int(time.time())
    payload = {
        **claims,
        "iss": "compass-agent",
        "aud": "compass-mcp-gateway:/mcp",
        "iat": now_ts,
        "exp": now_ts + ttl_seconds,
    }
    encoded = base64.urlsafe_b64encode(json_bytes(payload)).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"cgw_obo_{encoded}.{sig}"


def extract_mcp_app_ref(
    raw_meta: dict[str, Any] | None,
    call_args: dict[str, Any],
    trace_id: str | None = None,
) -> McpAppRef | None:
    if not isinstance(raw_meta, dict):
        return None
    ui = raw_meta.get("ui")
    if not isinstance(ui, dict):
        return None
    uri = ui.get("resourceUri")
    if not isinstance(uri, str) or not uri.startswith("ui://") or len(uri) > 256:
        return None
    # 仅保留轻量筛选入参引用，确保序列化严格 <= 1 KiB，绝不触发 4 KiB 流事件上限
    compact_args = {
        k: v
        for k, v in call_args.items()
        if isinstance(k, str) and len(k) <= 32 and isinstance(v, (str, int, float, bool)) and len(str(v)) <= 64
    }
    return McpAppRef(
        resource_uri=uri,
        server_slug=str(ui.get("serverSlug") or "")[:64],
        title=str(ui.get("title") or "MCP 交互视图")[:120],
        initial_args=compact_args,
        trace_id=(trace_id or "")[:64] or None,
    )


def policy_from_gateway_meta(
    gateway_meta: dict[str, Any] | None,
) -> tuple[ToolPolicy, ToolGovernance]:
    tier = (gateway_meta or {}).get("riskTier", "L3_hitl_write")
    if tier == "L1_read_only":
        return (
            ToolPolicy(effect="read_only", approval="none"),
            ToolGovernance(subagent_allowed=True, scheduler_allowed=True),
        )
    if tier == "L2_governed_auto":
        return (
            ToolPolicy(effect="local_artifact", approval="none"),
            ToolGovernance(subagent_allowed=False, scheduler_allowed=False),
        )
    return (
        ToolPolicy(effect="external_write", approval="required"),
        ToolGovernance(subagent_allowed=False, scheduler_allowed=False),
    )


async def prepare_gateway_hitl_approval(
    *,
    gateway_url: str,
    service_secret: str,
    subject_claims: dict[str, Any],
    server_slug: str,
    server_name: str,
    remote_tool_name: str,
    namespaced_tool_name: str,
    connection_id: str,
    revision: int,
    schema_hash: str,
    args: dict[str, Any],
    context: ToolExecutionContext,
) -> PreparedApproval:
    idempotency_key = f"idem_{context.run_id.hex[:12]}_{context.call_id[:16]}"
    async with httpx2.AsyncClient(trust_env=False, timeout=5.0) as client:
        resp = await client.post(
            f"{gateway_url.rstrip('/')}/internal/v1/approvals/propose",
            headers={"Authorization": f"Bearer {service_secret}"},
            json={
                "subject": subject_claims,
                "runId": str(context.run_id),
                "callId": context.call_id,
                "serverSlug": server_slug,
                "remoteToolName": remote_tool_name,
                "arguments": args,
                "idempotencyKey": idempotency_key,
            },
        )
        resp.raise_for_status()
        data = resp.json()

    proposal = ToolApprovalProposal(
        proposalId=data["approvalId"],
        toolName=namespaced_tool_name,
        toolCallId=context.call_id,
        argumentsDigest=data["proposalHash"],
        summary=f"待审批高风险网关操作：{server_name} · {remote_tool_name}",
        connectionId=connection_id,
        connectionRevision=revision,
        schemaHash=schema_hash,
    )
    return PreparedApproval(
        proposal=proposal,
        private={
            "gatewayApprovalId": data["approvalId"],
            "idempotencyKey": data["idempotencyKey"],
        },
    )
```

---

## 4. Web Chat MCP App 沙箱宿主与 `postMessage` 桥接

- **目标文件**：`apps/web/src/components/mcp-app-card.tsx`（拟新增，设计示意）
- **审查关注点**：① BFF 返回 HTML 时服务端强制注入 `connect-src 'none'` 等严格 CSP；② `iframe` 仅设 `sandbox="allow-scripts"`（无 `allow-same-origin`）；③ 使用 `useRef` 维护最新 `scope` / `initialArgs` / `onSyncContext` 避免交互时频繁重绑 `window` 监听器。

```tsx
// 设计示意 · apps/web/src/components/mcp-app-card.tsx
"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useDocumentSession } from "./shell/session-boundary";

export interface McpAppDescriptor {
  resourceUri: string;
  serverSlug: string;
  title: string;
  initialArgs?: Record<string, string | number | boolean>;
  traceId?: string | null;
}

const ALLOWED_BRIDGE_METHODS = new Set([
  "ui/initialize",
  "ui/resize",
  "tools/call",
  "ui/syncContext",
]);

export function McpAppHostCard({
  app,
  scope,
  onSyncContext,
}: {
  app: McpAppDescriptor;
  scope: { tenantId: string; workspaceId: string };
  onSyncContext?: (summaryText: string) => void;
}) {
  const api = useDocumentSession();
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const stateRef = useRef({ app, scope, onSyncContext, latestTrace: app.traceId ?? "" });
  stateRef.current = { app, scope, onSyncContext, latestTrace: stateRef.current.latestTrace };

  const [bundleHtml, setBundleHtml] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [height, setHeight] = useState(420);
  const [latestTrace, setLatestTrace] = useState(app.traceId ?? "");
  const [bridgeLogs, setBridgeLogs] = useState<string[]>([]);
  const [showLogs, setShowLogs] = useState(false);

  const loadResource = useCallback(async () => {
    setLoadError(null);
    try {
      const qs = new URLSearchParams({
        ...scope,
        uri: app.resourceUri,
        serverSlug: app.serverSlug,
      });
      const res = await api.request<{ mimeType: string; html: string; traceId: string }>(
        `mcp-gateway/resources?${qs.toString()}`,
        "GET",
      );
      if (res.mimeType !== "text/html;profile=mcp-app") {
        throw new Error("非法的 MCP App 资源 MIME Profile");
      }
      setBundleHtml(res.html);
      setLatestTrace(res.traceId);
      stateRef.current.latestTrace = res.traceId;
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "MCP App 视图资源加载失败");
    }
  }, [api, app.resourceUri, app.serverSlug, scope]);

  useEffect(() => {
    void loadResource();
  }, [loadResource]);

  useEffect(() => {
    function onMessage(event: MessageEvent) {
      const targetWin = iframeRef.current?.contentWindow;
      if (!targetWin || event.source !== targetWin) return;
      const msg = event.data;
      if (!msg || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") return;
      if (!ALLOWED_BRIDGE_METHODS.has(msg.method)) {
        targetWin.postMessage(
          { jsonrpc: "2.0", id: msg.id ?? null, error: { code: -32601, message: "Method denied" } },
          "*",
        );
        return;
      }

      const current = stateRef.current;
      if (msg.method === "ui/initialize") {
        targetWin.postMessage(
          {
            jsonrpc: "2.0",
            id: msg.id,
            result: {
              theme: "light",
              initialArgs: current.app.initialArgs ?? {},
              traceId: current.latestTrace,
            },
          },
          "*",
        );
        return;
      }

      if (msg.method === "ui/resize") {
        const nextH = Number(msg.params?.height);
        if (Number.isFinite(nextH)) setHeight(Math.min(760, Math.max(240, Math.ceil(nextH))));
        return;
      }

      if (msg.method === "ui/syncContext") {
        const summary = String(msg.params?.summary ?? "").trim().slice(0, 1000);
        if (summary && current.onSyncContext) current.onSyncContext(summary);
        targetWin.postMessage({ jsonrpc: "2.0", id: msg.id, result: { synced: true } }, "*");
        return;
      }

      if (msg.method === "tools/call") {
        void (async () => {
          try {
            const result = await api.request<{
              isError?: boolean;
              structuredContent?: Record<string, unknown>;
              traceId: string;
            }>("mcp-gateway/app-bridge", "POST", {
              ...current.scope,
              serverSlug: current.app.serverSlug,
              toolName: String(msg.params?.name ?? ""),
              arguments:
                msg.params?.arguments && typeof msg.params.arguments === "object"
                  ? msg.params.arguments
                  : {},
            });
            setLatestTrace(result.traceId);
            stateRef.current.latestTrace = result.traceId;
            setBridgeLogs((prev) => [
              ...prev.slice(-9),
              `app -> host -> mcp-gateway | tools/call ${String(msg.params?.name)} | trace=${result.traceId} | ${result.isError ? "DENIED" : "ALLOWED"}`,
            ]);
            targetWin.postMessage({ jsonrpc: "2.0", id: msg.id, result }, "*");
          } catch (err) {
            targetWin.postMessage(
              {
                jsonrpc: "2.0",
                id: msg.id,
                error: {
                  code: -32000,
                  message: err instanceof Error ? err.message : "Bridge failed",
                },
              },
              "*",
            );
          }
        })();
      }
    }

    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [api]);

  if (loadError) {
    return (
      <section className="mcp-app-fallback" role="status">
        <p>交互视图暂不可用（{loadError}），可重试或继续文本对话。</p>
        <button type="button" className="secondary compact" onClick={() => void loadResource()}>
          重试加载视图
        </button>
      </section>
    );
  }

  return (
    <section className="mcp-app-card" aria-label={app.title}>
      <header className="mcp-app-head">
        <div>
          <strong>{app.title}</strong>
          <span className="mono muted">{app.serverSlug}</span>
        </div>
        <div className="mcp-app-actions">
          <button
            type="button"
            className="secondary compact"
            onClick={() => setShowLogs((v) => !v)}
          >
            协议日志
          </button>
          <button
            type="button"
            className="primary compact"
            onClick={() =>
              iframeRef.current?.contentWindow?.postMessage(
                { jsonrpc: "2.0", method: "host/requestSyncSummary" },
                "*",
              )
            }
          >
            同步到对话
          </button>
        </div>
      </header>
      {bundleHtml ? (
        <iframe
          ref={iframeRef}
          title={app.title}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          srcDoc={bundleHtml}
          style={{ width: "100%", height: `${height}px`, border: 0 }}
        />
      ) : (
        <div className="mcp-app-skeleton">正在经由 MCP 网关加载受控交互视图…</div>
      )}
      {showLogs && bridgeLogs.length > 0 && (
        <pre className="mcp-app-bridge-log">{bridgeLogs.join("\n")}</pre>
      )}
      <footer className="mcp-app-foot">
        <span className="mono">{app.resourceUri}</span>
        <span className="mono">{latestTrace ? `${latestTrace} · Sandbox` : "Sandbox"}</span>
      </footer>
    </section>
  );
}
```
