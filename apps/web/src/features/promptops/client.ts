"use client";
import type { DocumentSession } from "@/client/request-scope";
import type { components } from "@/generated/api";

/** PromptOps 管理端与公开启动卡片类型定义（直接复用生成契约）。 */
export type PromptTree = components["schemas"]["PromptTree"];
export type PromptTreeItem = components["schemas"]["PromptTreeItem"];
export type PromptFileDetail = components["schemas"]["PromptFileDetail"];
export type PromptHistory = components["schemas"]["PromptHistory"];
export type PromptSnapshots = components["schemas"]["PromptSnapshots"];
export type PromptSnapshot = components["schemas"]["PromptSnapshot"];
export type PromptRendered = components["schemas"]["PromptRendered"];
export type PromptImportPreview = components["schemas"]["PromptImportPreview"];
export type PromptImportChoiceInput = components["schemas"]["PromptImportChoiceInput"];
export type PromptReleaseTarget = components["schemas"]["PromptReleaseTarget"];
export type PromptReleasePreview = components["schemas"]["PromptReleasePreview"];
export type PromptReceipt = components["schemas"]["PromptReceipt"];
export type PromptStarterCards = components["schemas"]["PromptStarterCards"];
export type DashboardDocumentV1 = components["schemas"]["DashboardDocumentV1"];

function queryString(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const encoded = sp.toString();
  return encoded ? `?${encoded}` : "";
}

/** 封装面向 BFF `/api/web/v1/platform/promptops/*` 的类型安全请求客户端。 */
export function createPromptOpsClient(api: DocumentSession) {
  return {
    tree(params: { prefix?: string; q?: string; cursor?: string; limit?: number } = {}) {
      return api.request<PromptTree>(
        `platform/promptops/tree${queryString(params)}`,
        "GET",
        undefined,
        {
          retainOnNotFound: true,
        },
      );
    },
    file(path: string, version?: number) {
      return api.request<PromptFileDetail>(
        `platform/promptops/file${queryString({ path, version })}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    history(path: string, cursor?: number, limit = 30) {
      return api.request<PromptHistory>(
        `platform/promptops/history${queryString({ path, cursor, limit })}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    snapshots(cursor?: number, limit = 30) {
      return api.request<PromptSnapshots>(
        `platform/promptops/snapshots${queryString({ cursor, limit })}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    snapshot(snapshotNo: number, cursor?: string, limit = 100) {
      return api.request<PromptSnapshot>(
        `platform/promptops/snapshot${queryString({ snapshot_no: snapshotNo, cursor, limit })}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
    saveDraft(input: {
      path: string;
      body: string;
      expectedEditRev: number;
      baseEpoch: number;
      requestId: string;
    }) {
      return api.request<PromptReceipt>("platform/promptops/file-draft", "POST", input, {
        retainOnNotFound: true,
        timeoutMs: 25_000,
      });
    },
    draftFromVersion(input: {
      path: string;
      version: number;
      expectedEditRev: number;
      baseEpoch: number;
      requestId: string;
    }) {
      return api.request<PromptReceipt>("platform/promptops/draft-from-version", "POST", input, {
        retainOnNotFound: true,
        timeoutMs: 25_000,
      });
    },
    renderPreview(input: {
      path: string;
      body?: string;
      version?: number;
      variables?: Record<string, string>;
    }) {
      return api.request<PromptRendered>("platform/promptops/render-preview", "POST", input, {
        retainOnNotFound: true,
        timeoutMs: 20_000,
      });
    },
    importPreview(includeConflictBodies = true) {
      return api.request<PromptImportPreview>(
        "platform/promptops/import-preview",
        "POST",
        { includeConflictBodies },
        { retainOnNotFound: true, timeoutMs: 25_000 },
      );
    },
    commitImport(input: {
      packageDigest: string;
      choices: PromptImportChoiceInput[];
      requestId: string;
    }) {
      return api.request<PromptReceipt>("platform/promptops/import", "POST", input, {
        retainOnNotFound: true,
        timeoutMs: 30_000,
      });
    },
    releasePreview(target: PromptReleaseTarget) {
      return api.request<PromptReleasePreview>(
        "platform/promptops/release-preview",
        "POST",
        target,
        { retainOnNotFound: true, timeoutMs: 25_000 },
      );
    },
    commitRelease(input: {
      target: PromptReleaseTarget;
      confirmationHash: string;
      note: string;
      requestId: string;
    }) {
      return api.request<PromptReceipt>("platform/promptops/releases", "POST", input, {
        retainOnNotFound: true,
        timeoutMs: 30_000,
      });
    },
    commandReceipt(requestId: string) {
      return api.request<PromptReceipt>(
        `platform/promptops/commands${queryString({ request_id: requestId })}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
    },
  };
}

export type PromptOpsClient = ReturnType<typeof createPromptOpsClient>;
