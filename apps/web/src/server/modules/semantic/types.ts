import "server-only";
import { createHash } from "node:crypto";
import type { Permission } from "../../../contracts/authorization";

/** 语义资产三类核心类型（实体、业务术语、指标）。 */
export type SemanticAssetKind = "entity" | "term" | "metric";

/** 语义作用域六类层级。 */
export type SemanticScopeKind =
  | "platform"
  | "tenant"
  | "workspace"
  | "department"
  | "role"
  | "personal";

/** 作用域治理职责五类枚举。 */
export type SemanticDuty =
  | "maintain"
  | "share"
  | "approve_business"
  | "approve_data"
  | "publish";

/** 语义资产版本状态。 */
export type SemanticVersionStatus =
  | "draft"
  | "pending_business"
  | "pending_data"
  | "approved"
  | "returned"
  | "published"
  | "superseded";

/** 执行绑定模式与状态。 */
export type ExecutionBindingMode = "aggregate" | "trusted_sql" | "view";
export type ExecutionBindingStatus =
  | "candidate"
  | "trial_passed"
  | "approved"
  | "published"
  | "revoked";

/** 经过服务端鉴权解析后的语义主体上下文（客户端不可伪造任何字段）。 */
export type SemanticActorContext = {
  userId: string;
  isPlatformAdmin: boolean;
  tenantId: string;
  workspaceId: string;
  tenantName: string;
  workspaceName: string;
  timezone: string;
  tenantRole: "admin" | "member";
  permissions: ReadonlySet<Permission>;
  memberScopeIds: ReadonlySet<string>;
  departmentKeys: readonly string[];
  dutiesByScope: ReadonlyMap<string, ReadonlySet<SemanticDuty>>;
};

/** 单个分区的发布清单条目。 */
export type ManifestAssetEntry = {
  assetId: string;
  versionId: string;
  versionNo: number;
  kind: SemanticAssetKind;
  code: string;
  domain: string;
  contentHash: string;
  bindings?: Record<string, { bindingId: string; targetHash: string }>;
};

/** 单个分区的发布清单 JSON 结构。 */
export type PartitionManifest = {
  schemaVersion: number;
  assets: Record<string, ManifestAssetEntry>;
};

/** Run 受理或当前实时读取的跨分区发布钉住信息。 */
export type PinnedReleaseInfo = {
  partitionScopeId: string;
  partitionKind: "platform" | "tenant" | "workspace";
  releaseId: string;
  generation: number;
  channel: "stable" | "canary";
  manifestHash: string;
};

/** 对主体可见的语义资产完整视图（已裁剪权限并附加本地绑定状态）。 */
export type VisibleAssetRecord = {
  assetId: string;
  versionId: string;
  versionNo: number;
  kind: SemanticAssetKind;
  code: string;
  domain: string;
  lifecycle: "draft" | "active" | "archived";
  status: SemanticVersionStatus;
  name: string;
  summary: string;
  unit: string;
  responsibleRef: string;
  ownerScopeId: string;
  ownerScopeKind: SemanticScopeKind;
  ownerScopeName: string;
  usageScopeId: string;
  usageScopeKind: SemanticScopeKind;
  usageScopeName: string;
  sourceId: string | null;
  sourceLocation: string;
  definition: Record<string, unknown>;
  contentHash: string;
  validationSummary: Record<string, unknown>;
  createdBy: string;
  editedBy: string;
  openDraftId: string | null;
  aliases: readonly { text: string; normalized: string; kind: string }[];
  publishedBindingId: string | null;
  publishedBindingHash: string | null;
  canMaintain: boolean;
  canQuery: boolean;
  partitionScopeId: string | null;
  releaseId: string | null;
};

/** 资产审查发现项（阻断错误 vs 人工复核提示）。 */
export type ReviewFinding = {
  severity: "error" | "warning";
  code: string;
  field: string;
  message: string;
  suggestion?: string;
};

/** 计算 UTF-8 字符串的 SHA-256 十六进制摘要。 */
export function sha256Hex(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

/** 递归按键名排序序列化 JSON，确保内容哈希与审批摘要在任意键顺序下完全确定。 */
export function canonicalJson(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => canonicalJson(item)).join(",")}]`;
  const obj = value as Record<string, unknown>;
  const keys = Object.keys(obj).sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(obj[k])}`).join(",")}}`;
}

/** 计算结构化对象的规范化 SHA-256 摘要。 */
export function canonicalHash(value: unknown): string {
  return sha256Hex(canonicalJson(value));
}

/** 规范化别名文本：去空白与常见标点并转小写，供精确别名匹配与唯一键使用。 */
export function normalizeAlias(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[\s_/\-·•.,，。：:（）()【】[\]「」『』“”"']+/g, "");
}

/** 校验标识字段为安全 SQL 标识符（仅字母、数字、下划线，用于受控聚合编译防注入）。 */
export function isSafeSqlIdentifier(name: string): boolean {
  return /^[a-z_][a-z0-9_]{0,62}$/i.test(name);
}

/** 校验带 schema 的安全表名（如 retail_course.order_header）。 */
export function isSafeTableName(name: string): boolean {
  const parts = name.split(".");
  return parts.length === 2 && parts.every((part) => isSafeSqlIdentifier(part));
}
