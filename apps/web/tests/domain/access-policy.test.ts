import { describe, it, expect } from "vitest";
import {
  allowed,
  allowedWorkspaceIds,
  effectivePermissions,
  navigationWorkspaceIds,
  requireRemainingAdministrator,
  type CurrentAccess,
} from "../../src/server/modules/access/domain/access-policy";
import {
  normalizePermissions,
  workspaceGrants,
  DEFAULT_TEMPLATES,
} from "../../src/server/modules/access/domain/permissions";
import { safeReturnPath, PAGE_CATALOG, matchPage, pageUrl } from "../../src/lib/page-catalog";
const access: CurrentAccess = {
  tenantId: "tenant",
  memberId: "member",
  role: "member",
  authzVersion: "1",
  tenantPermissions: ["module.reports"],
  workspacePermissions: new Map([
    ["A", ["audit.read"]],
    ["B", ["audit.export"]],
  ]),
};
describe("personal permission rules", () => {
  it("uses explicit allow lists and never combines export grants from different spaces", () => {
    expect(
      allowed(access, "module.reports", { tenantId: "tenant", workspaceId: "new-space" }),
    ).toBe(true);
    expect(allowedWorkspaceIds(access, ["audit.read", "audit.export"])).toEqual([]);
    expect(allowed(access, "audit.read", { tenantId: "other", workspaceId: "A" })).toBe(false);
    expect(
      effectivePermissions(
        { ...access, tenantPermissions: [], workspacePermissions: new Map([["A", []]]) },
        { tenantId: "tenant", workspaceId: "A" },
      ),
    ).toEqual([]);
    expect(DEFAULT_TEMPLATES.analyst).toContain("module.analysis");
  });
  it("normalizes bounded grants and reserves administrator operations", () => {
    expect(
      normalizePermissions(["audit.read", "module.analysis", "audit.read"], "workspace"),
    ).toEqual(["audit.read", "module.analysis"]);
    for (const input of [["members.write"], ["settings.write"], ["future.execute"]])
      expect(() => normalizePermissions(input, "workspace")).toThrow();
    expect(allowed(access, "members.write", { tenantId: "tenant" })).toBe(false);
    expect(allowed({ ...access, role: "admin" }, "members.write", { tenantId: "tenant" })).toBe(
      true,
    );
    expect(
      allowed({ ...access, role: "admin" }, "members.write", {
        tenantId: "tenant",
        workspaceId: "A",
      }),
    ).toBe(false);
    expect(() => requireRemainingAdministrator(0)).toThrow();
    expect(() => requireRemainingAdministrator(1)).not.toThrow();
  });
  it("reserves EvalOps for platform admins and explicitly granted workspaces", () => {
    const scope = { tenantId: "tenant", workspaceId: "A" };
    for (const kind of ["tenant", "workspace"] as const)
      expect(() => normalizePermissions(["evalops.manage"], kind)).toThrow();
    const inherited: CurrentAccess = {
      ...access,
      role: "admin",
      tenantPermissions: ["evalops.manage"],
      workspacePermissions: new Map(),
    };
    expect(allowed(inherited, "evalops.manage", scope)).toBe(false);
    const platform = { ...inherited, isPlatformAdmin: true };
    expect(allowed(platform, "evalops.manage", scope)).toBe(true);
    expect(allowed(platform, "evalops.manage", { tenantId: "tenant" })).toBe(false);
    expect(allowed(platform, "evalops.manage", { ...scope, tenantId: "other" })).toBe(false);
    const product: CurrentAccess = {
      ...access,
      workspacePermissions: new Map([["A", ["evalops.manage"]]]),
    };
    expect(allowed({ ...product, role: "admin" }, "evalops.manage", scope)).toBe(true);
    expect(workspaceGrants(["evalops.manage"], [], true)).toEqual(["evalops.manage"]);
    expect(() => workspaceGrants(["evalops.manage"], [], false)).toThrow();
    expect(workspaceGrants(["audit.read"], ["evalops.manage"], false)).toEqual([
      "audit.read",
      "evalops.manage",
    ]);
    expect(workspaceGrants([], ["evalops.manage"], true)).toEqual([]);
    expect(() => workspaceGrants(["members.write"], [], true)).toThrow();
    expect(navigationWorkspaceIds(product)).toEqual(["A"]);
    expect(allowed(product, "evalops.manage", scope)).toBe(true);
    expect(allowed(product, "workspaces.read", scope)).toBe(false);
    expect(allowed(product, "evalops.manage", { ...scope, workspaceId: "B" })).toBe(false);
  });
  it("keeps EvalOps directly under governance and retires the outer quality pages", () => {
    const root = "/t/yuanshan/w/zongbu/admin";
    const entry = matchPage(root + "/evalops");
    expect(entry?.page).toMatchObject({
      id: "evalops",
      section: "evalops",
      sectionTitle: "EvalOps",
      path: "admin/evalops",
      scopeKind: "workspace",
      permission: "evalops.manage",
      kind: "implemented",
    });
    expect(matchPage(root + "/quality/evalops")).toEqual(entry);
    expect(PAGE_CATALOG.some((page) => page.section === "quality")).toBe(false);
    for (const name of ["evaluations", "datasets", "releases", "experiments"]) {
      expect(matchPage(root + "/quality/" + name)).toBeNull();
      expect(safeReturnPath(root + "/quality/" + name)).toBeNull();
    }
    expect(matchPage("/t/yuanshan/admin/evalops")).toBeNull();
  });
  it("registers every prototype tab and rejects external or ambiguous return paths", () => {
    expect(new Set(PAGE_CATALOG.map((p) => p.id)).size).toBe(PAGE_CATALOG.length);
    const scope = {
      tenantId: "99500000-0000-4000-8000-000000000010",
      workspaceId: "99500000-0000-4000-8000-000000000020",
    };
    for (const page of PAGE_CATALOG) {
      const url = pageUrl(page, scope)!;
      expect(matchPage(url)?.page.id).toBe(page.id);
    }
    for (const path of [
      "https://evil.invalid",
      "//evil.invalid",
      "/\\evil",
      "/%2f%2fevil",
      "/auth/callback",
      "/settings/profile\n",
    ])
      expect(safeReturnPath(path)).toBeNull();
    expect(safeReturnPath("/settings/profile")).toBe("/settings/profile");
  });
});
