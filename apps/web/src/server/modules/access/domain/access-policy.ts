import {
  PERMISSION_BY_ID,
  isPlatformGrant,
  PERMISSION_IDS,
  type Permission,
  type TenantRole,
  type WorkspaceRole,
} from "./permissions.ts";
import { reject } from "../../../platform/errors.ts";

export type Scope = { tenantId: string; workspaceId?: string };
export type CurrentAccess = {
  tenantId: string;
  memberId: string | null;
  isPlatformAdmin?: boolean;
  role: TenantRole;
  authzVersion: string;
  tenantPermissions: readonly Permission[];
  workspacePermissions: ReadonlyMap<string, readonly Permission[]>;
  workspaceRoles?: ReadonlyMap<string, WorkspaceRole>;
};

export function allowed(access: CurrentAccess, action: Permission, scope: Scope): boolean {
  const rule = PERMISSION_BY_ID.get(action);
  const kind = scope.workspaceId ? "workspace" : "tenant";
  if (!rule?.scopes.includes(kind) || scope.tenantId !== access.tenantId) return false;
  // Tenant administrators are eligible only through the same explicit grant as members.
  if (isPlatformGrant(action)) {
    return (
      !!scope.workspaceId &&
      (access.isPlatformAdmin === true ||
        !!access.workspacePermissions.get(scope.workspaceId)?.includes(action))
    );
  }
  if (access.role === "admin") return true;
  if (!rule.personalGrantable) return false;
  return (
    access.tenantPermissions.includes(action) ||
    (!!scope.workspaceId && !!access.workspacePermissions.get(scope.workspaceId)?.includes(action))
  );
}

export function requirePermission(access: CurrentAccess, action: Permission, scope: Scope): void {
  if (!allowed(access, action, scope)) reject("forbidden");
}

export function mayOpenAggregate(access: CurrentAccess, action: Permission): boolean {
  return (
    allowed(access, action, { tenantId: access.tenantId }) ||
    [...access.workspacePermissions.keys()].some((workspaceId) =>
      allowed(access, action, { tenantId: access.tenantId, workspaceId }),
    )
  );
}

/** null means the whole tenant. A finite array never includes tenant-only events. */
export function allowedWorkspaceIds(
  access: CurrentAccess,
  actions: readonly Permission[],
): string[] | null {
  const tenantScope = { tenantId: access.tenantId };
  if (actions.every((action) => allowed(access, action, tenantScope))) return null;
  return [...access.workspacePermissions.keys()].filter((workspaceId) =>
    actions.every((action) => allowed(access, action, { ...tenantScope, workspaceId })),
  );
}

// A product-only member can choose the granted workspace without receiving general read access.
export function navigationWorkspaceIds(access: CurrentAccess) {
  const ids = allowedWorkspaceIds(access, ["workspaces.read"]);
  if (ids === null) return null;
  const visible = new Set(ids);
  for (const [workspaceId, keys] of access.workspacePermissions) {
    if (keys.some(isPlatformGrant)) visible.add(workspaceId);
  }
  return [...visible];
}

export function effectivePermissions(access: CurrentAccess, scope: Scope): Permission[] {
  return PERMISSION_IDS.filter((action) => allowed(access, action, scope));
}

export function requireRemainingAdministrator(count: number): void {
  if (count < 1) reject("conflict", "请先指定另一名有效管理员，再移除当前管理员权限。");
}
