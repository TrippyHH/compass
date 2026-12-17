"use client";
import dynamic from "next/dynamic";
import type { PagePayload } from "@/contracts/page";
import { OrganizationPages } from "@/features/organization/pages";
import { MemoryListPage } from "@/features/personal-memory/memory-list-page";
import { PersonalPages, GovernancePages } from "@/features/personal/pages";
import { BoardsPage } from "@/features/boards/page";
import { ReportsPage } from "@/features/reports/page";
import { AnalysisComposer } from "./analysis-composer";
import { AnalysisWorkflows } from "./analysis-workflows";
import { UiGuide } from "./ui/guide";
import { Blocks, CircleAlert } from "lucide-react";
import { RetailConnectionPage } from "@/features/data/retail-connection-page";
import { AutomationsPage } from "@/features/automations/page";
import { KnowledgePage } from "@/features/knowledge/page";
import { SemanticPage } from "@/features/semantic/page";
import { PromptOpsPage } from "@/features/promptops/page";
import { ContextOpsPage } from "@/features/contextops/page";
import { ModelsPages } from "@/features/models/pages";
import { PluginsPage } from "@/features/plugins/page";
import { McpGatewayPage } from "@/features/mcp-gateway/page";
import { SecurityAlertsPage } from "@/features/security/alerts-page";
import type { WorkflowAssetRef } from "@/client/analysis-run";
import { isModelContract } from "@/contracts/model-contract";

import { MemoryOpsPage } from "@/features/memoryops/page";

const EvalOpsPage = dynamic(() => import("@/features/evalops/page").then((m) => m.EvalOpsPage));

function workflowSelection(viewKey: string) {
  const query = new URL(viewKey, "https://compass.local").searchParams;
  const value = query.get("workflow");
  if (query.has("session") || !value || value.length > 1024) return undefined;
  try {
    const selected = JSON.parse(value) as { name?: unknown; ref?: unknown } | null;
    if (
      typeof selected?.name === "string" &&
      selected.name.trim().length > 0 &&
      selected.name.length <= 80 &&
      isModelContract("WorkflowAssetRef", selected.ref)
    )
      return { name: selected.name, ref: selected.ref as WorkflowAssetRef };
  } catch {
    return undefined;
  }
}

export function ProductContent({ payload }: { payload: PagePayload }) {
  const { page, session } = payload;
  const { tenantId, workspaceId } = session.scope;
  const content =
    page.id === "evalops" && tenantId && workspaceId ? (
      <EvalOpsPage key={payload.viewKey} payload={payload} scope={{ tenantId, workspaceId }} />
    ) : page.id === "my-memory" ? (
      <MemoryListPage session={session} />
    ) : page.section === "memoryops" && tenantId && workspaceId ? (
      <MemoryOpsPage
        key={payload.viewKey}
        viewKey={payload.viewKey}
        page={page.id}
        scope={{ tenantId, workspaceId }}
      />
    ) : page.id === "contextops" && tenantId && workspaceId ? (
      <ContextOpsPage payload={payload} scope={{ tenantId, workspaceId }} />
    ) : page.id === "plugins-all" && tenantId && workspaceId ? (
      <PluginsPage payload={payload} scope={{ tenantId, workspaceId }} />
    ) : page.section === "boards" && tenantId && workspaceId ? (
      <BoardsPage key={payload.viewKey} payload={payload} scope={{ tenantId, workspaceId }} />
    ) : page.section === "reports" && tenantId && workspaceId ? (
      <ReportsPage key={payload.viewKey} payload={payload} scope={{ tenantId, workspaceId }} />
    ) : page.section === "analysis" ? (
      <AnalysisComposer payload={payload} workflow={workflowSelection(payload.viewKey)} />
    ) : page.section === "automations" && tenantId && workspaceId ? (
      <AutomationsPage payload={payload} scope={{ tenantId, workspaceId }} />
    ) : page.id === "plugins-workflows" ? (
      <section className="workflow-library" aria-label="Workflow">
        {tenantId &&
        workspaceId &&
        session.capabilities.includes("models.invoke") &&
        session.capabilities.includes("module.analysis") ? (
          <AnalysisWorkflows
            scope={{ tenantId, workspaceId }}
            analysisHref={session.navigation.find((entry) => entry.id === "analysis-new")?.href}
          />
        ) : (
          <div className="ui-panel">
            <p className="ui-notice" data-tone="warning">
              <CircleAlert size={17} aria-hidden="true" /> 当前账户尚未获得工作流访问权限。
            </p>
          </div>
        )}
      </section>
    ) : ["platform-models", "capabilities-models"].includes(page.id) ? (
      <ModelsPages payload={payload} />
    ) : page.id === "capabilities-mcp" && tenantId && workspaceId ? (
      <McpGatewayPage payload={payload} scope={{ tenantId, workspaceId }} />
    ) : page.id === "security-alerts" ? (
      <SecurityAlertsPage payload={payload} />
    ) : page.id === "platform-promptops" ? (
      <PromptOpsPage />
    ) : page.id === "data-documents" ? (
      <KnowledgePage session={session} />
    ) : page.id === "data-metrics" ? (
      <SemanticPage key={tenantId + "/" + workspaceId} session={session} />
    ) : page.id === "data-sources" ? (
      <RetailConnectionPage session={payload.session} />
    ) : page.kind === "placeholder" ? (
      <section className="module-placeholder">
        <div className="placeholder-icon">
          <Blocks size={28} />
        </div>
        <span className="status status-muted">待接入</span>
        <h2>{page.title}</h2>
        <p>{page.title}功能将在后续版本开放。</p>
        <p className="muted">页面框架已就绪，当前暂无业务内容。</p>
      </section>
    ) : page.section === "organization" ||
      ["platform-tenants", "workspaces", "access"].includes(page.id) ? (
      <OrganizationPages payload={payload} />
    ) : page.section === "personal" ? (
      <PersonalPages payload={payload} />
    ) : page.id === "guide" ? (
      <UiGuide />
    ) : (
      <GovernancePages payload={payload} />
    );
  return content;
}
