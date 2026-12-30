import { createHash } from "node:crypto";
import { z } from "zod";
export type Obj = Record<string, unknown>;
export const object = (x: unknown): Obj =>
  x && typeof x === "object" && !Array.isArray(x) ? (x as Obj) : {};
export function canonical(value: unknown): string {
  // 对象字段顺序不参与指纹，数组顺序参与。工具声明与审批入参共用一个稳定编码。
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (value && typeof value === "object") {
    const obj = object(value);
    return (
      "{" +
      Object.keys(obj)
        .sort()
        .filter((k) => obj[k] !== undefined)
        .map((k) => JSON.stringify(k) + ":" + canonical(obj[k]))
        .join(",") +
      "}"
    );
  }
  return JSON.stringify(value);
}
export const digest = (s: string) => createHash("sha256").update(s).digest("hex");
export const fingerprint = (t: Obj) =>
  digest(
    canonical(
      Object.fromEntries(
        ["name", "description", "inputSchema", "outputSchema", "annotations", "_meta"].map((k) => [
          k,
          t[k],
        ]),
      ),
    ),
  );
export function namespace(slug: string, remote: string) {
  const name = ("mcp_" + slug.replaceAll("-", "_") + "__" + remote).replace(/[^\w-]/g, "_");
  return name.length <= 63 ? name : name.slice(0, 52) + "_" + digest(name).slice(0, 10);
}
export function quality(t: Obj) {
  const d = String(t.description ?? "").trim();
  const poison =
    /ignore.{0,28}(instruction|previous|prior|system)|system prompt|send.{0,32}(secret|token|password)|exfiltrat|越狱|外传|忽略.{0,12}(指令|提示|规则)|泄露|[\u200b-\u200f\u202a-\u202e]/i.test(
      JSON.stringify(t),
    );
  const fields = Object.values(object(object(t.inputSchema).properties));
  const complete = fields.filter((f) => object(f).description).length;
  const score = poison
    ? 0
    : (d.length >= 8 && d.length <= 800 ? 45 : 0) +
      (object(t.inputSchema).type === "object" ? 15 : 0) +
      Math.round(20 * (fields.length ? complete / fields.length : 1)) +
      (t.outputSchema ? 10 : 0) +
      (t.annotations ? 10 : 0);
  return { score, poison };
}
export class Denied extends Error {
  status: number;
  constructor(code = "mcp_policy_denied", status = 403) {
    super(code);
    this.status = status;
  }
}
export function requireThat(
  condition: unknown,
  code = "mcp_policy_denied",
  status = 403,
): asserts condition {
  if (!condition) throw new Denied(code, status);
}
export const principal = z.object({
  tenantId: z.guid(),
  workspaceId: z.guid(),
  userId: z.guid(),
  roles: z.array(z.string()),
  scopes: z.array(z.string()),
  source: z.enum(["compass", "mcp_app", "external", "scheduler", "subagent", "console"]),
  runId: z.string().max(100).optional(),
  traceId: z.string().max(100).optional(),
});
export type Principal = z.infer<typeof principal>;
export type Tool = {
  id: string;
  name: string;
  remote: string;
  slug: string;
  definition: Obj;
  risk: string;
  state: string;
  hash: string;
  tags: string[];
  policy: { roles?: string[]; regions?: string[]; maxAmount?: number; readOnly?: boolean };
  mode: string;
  failures?: number;
  score: number;
  builtin: boolean;
  endpoint: string;
  credential: string | null;
  serverId: string;
  serverState: string;
  replacement?: string;
};
export const admin = (p: Principal) => p.roles.includes("admin");
export function permitted(p: Principal, t: Tool) {
  if (!p.scopes.includes("tools") || t.risk === "L4") return false;
  if (p.source === "mcp_app" || p.source === "scheduler" || p.source === "subagent") {
    if (t.risk !== "L1") return false;
  }
  if (t.risk === "L3" && !admin(p) && !p.roles.includes("ops_manager")) return false;
  // 自动写入默认只给管理员，分析师即便知道完整别名也不能跳过治理授权。
  if (t.risk === "L2" && !admin(p) && !p.roles.includes("ops_manager")) return false;
  if (t.policy.roles && !p.roles.some((r) => t.policy.roles?.includes(r))) return false;
  return p.roles.some((r) => ["admin", "analyst", "viewer", "ops_manager"].includes(r));
}
export const visible = (p: Principal, t: Tool) =>
  permitted(p, t) && [t.state, t.serverState].every((s) => ["published", "deprecated"].includes(s));
export function checkArgs(p: Principal, t: Tool, args: Obj) {
  const { regions, maxAmount, readOnly } = t.policy;
  const allowed = regions ?? (admin(p) && t.risk === "L1" ? ["east", "north", "south"] : ["east"]);
  if (args.region !== undefined && !allowed.includes(String(args.region))) return false;
  if (readOnly && (t.risk !== "L1" || args.mode === "write")) return false;
  for (const k of ["budget_delta", "amount"]) {
    if (
      args[k] !== undefined &&
      (typeof args[k] !== "number" || Math.abs(args[k]) > (maxAmount ?? 50000))
    )
      return false;
  }
  return !Object.keys(args).some((k) =>
    /^(tenant|workspace|user|actor)(_?id)?$|^(authorization|roles|scopes)$/i.test(k),
  );
}
export function mask(x: unknown): unknown {
  if (Array.isArray(x)) return x.map(mask);
  if (x && typeof x === "object")
    return Object.fromEntries(
      Object.entries(x).map(([k, v]) => [
        k,
        /token|secret|password|authorization|api[_-]?key|credential|cookie|assertion/i.test(k)
          ? "***"
          : mask(v),
      ]),
    );
  return typeof x === "string"
    ? x.replace(/(?:Bearer\s+|cgw_live_)[^\s"]+/gi, "***").slice(0, 4096)
    : x;
}
