import { randomBytes, randomUUID } from "node:crypto";
import { beforeAll, afterAll, afterEach, expect, it, vi } from "vitest";
import pg from "pg";
vi.mock("server-only", () => ({}));
import { handleWebRequest } from "../../src/server/http/handler";
import { csrfToken, sessionCookie } from "../../src/server/http/security";
import { closeDatabase } from "../../src/server/platform/db";
import { internalDocuments } from "../../src/server/http/documents-handler";
import * as documents from "../../src/server/modules/documents/store";
import { hash, type Pin } from "../../src/server/modules/documents/contracts";
import type { BindingDto, PermissionsDto } from "../../src/contracts/web";
import { tokenHash } from "../../src/server/modules/identity/infrastructure/pg-identity";
import { classroomPreview } from "../fixtures/evalops";
import type { EvalCoverage, EvalPool, EvalSource } from "../../src/contracts/evalops";
import { makeCase, nullPaths } from "../../src/server/modules/evalops/case";
import { insertCase } from "../../src/server/modules/evalops/store";
import { authorizeRuntime } from "../../src/server/composition";

const origin = "http://127.0.0.1:8100";
const tenantId = randomUUID(),
  workspaceId = randomUUID(),
  otherId = randomUUID();
const scope = `tenantId=${tenantId}&workspaceId=${workspaceId}`;
const account = () => ({
  id: randomUUID(),
  token: randomBytes(32).toString("base64url"),
  member: randomUUID(),
});
const platform = account(),
  tenant = account(),
  product = account(),
  quality = account();
let owner: pg.Client;
beforeAll(async () => {
  const runtime = process.env.WEB_TEST_DATABASE_URL,
    management = process.env.WEB_TEST_MIGRATION_DATABASE_URL;
  if (
    !runtime ||
    !management ||
    ![runtime, management].every((url) =>
      /^\/compass_web_test_[a-z0-9_]+$/.test(new URL(url).pathname),
    )
  )
    throw Error("Dedicated Web test database required");
  process.env.WEB_DATABASE_URL = runtime;
  process.env.WEB_PUBLIC_ORIGIN = origin;
  process.env.WEB_AUTH_ALLOW_LOCAL_HTTP = "true";
  process.env.COMPASS_AGENT_SERVICE_TOKEN = "fixture-service-token";
  owner = new pg.Client({ connectionString: management });
  await owner.connect();
  await owner.query("SET ROLE compass_web_owner");
  const prefix = "eval-" + tenantId.slice(0, 8);
  await owner.query(
    "INSERT INTO web.tenant(id,name,slug,timezone) VALUES($1,$2,$2,'Asia/Shanghai')",
    [tenantId, prefix],
  );
  await owner.query(
    "INSERT INTO web.workspace(id,tenant_id,name,slug) VALUES($1,$3,'East','east'),($2,$3,'West','west')",
    [workspaceId, otherId, tenantId],
  );
  for (const [name, a] of Object.entries({ platform, tenant, product, quality })) {
    await owner.query(
      "INSERT INTO web.app_user(id,login_name,password_hash,display_name,is_platform_admin) VALUES($1,$2,'fixture-only',$2,$3)",
      [a.id, prefix + "-" + name, a === platform],
    );
    await owner.query(
      "INSERT INTO web.web_session(id,user_id,token_hash,device_label,expires_at) VALUES($1,$2,$3,'fixture',now()+interval '30 minutes')",
      [randomUUID(), a.id, tokenHash(a.token)],
    );
    if (a !== platform)
      await owner.query(
        "INSERT INTO web.tenant_member(id,tenant_id,user_id,role_key,permission_keys) VALUES($1,$2,$3,$4,$5)",
        [
          a.member,
          tenantId,
          a.id,
          a === tenant ? "admin" : "member",
          a === quality ? ["module.admin.quality"] : [],
        ],
      );
  }
});
afterEach(async () => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  // This suite owns a dedicated random tenant. Isolate each availability batch.
  await owner.query("DELETE FROM web.evalops_case WHERE tenant_id=$1", [tenantId]);
  await owner.query("DELETE FROM web.workspace_member WHERE tenant_id=$1", [tenantId]);
});
afterAll(async () => {
  await closeDatabase();
  await owner?.end();
});

function call(user: typeof product, path: string, method = "GET", body?: unknown, query = scope) {
  return handleWebRequest(
    new Request(`${origin}/api/web/v1/${path}${path.includes("?") ? "&" : "?"}${query}`, {
      method,
      headers: {
        cookie: sessionCookie(user.token, new Date(Date.now() + 60000).toISOString()).split(";")[0],
        origin,
        "content-type": "application/json",
        "x-csrf-token": csrfToken(user.token),
      },
      ...(body ? { body: JSON.stringify(body) } : {}),
    }),
  );
}
const api = (user: typeof product, path: string, method = "GET", body?: unknown, query = scope) =>
  call(user, "evalops/" + path, method, body, query);
async function read(response: Promise<Response>, code = 200) {
  const r = await response;
  expect(r.status, await r.clone().text()).toBe(code);
  expect(r.headers.get("cache-control")).toBe("private, no-store");
  return r.json();
}
const assignments = `tenants/${tenantId}/workspaces/${workspaceId}/members`;
const memberPermissions = (user: typeof product) =>
  `tenants/${tenantId}/members/${user.member}/permissions`;
const manage = (actor: typeof product, path: string, method = "GET", body?: unknown) =>
  call(actor, path, method, body, "");
const permissions = (path: string): Promise<PermissionsDto> => read(manage(platform, path));
const replace = (current: PermissionsDto, permissionKeys: string[]) => ({
  permissionKeys,
  expectedVersion: current.version,
  expectedAuthzVersion: current.authzVersion,
});

async function grant(user: typeof product, enabled: boolean) {
  const { items }: { items: BindingDto[] } = await read(manage(platform, assignments));
  const binding = items.find((row) => row.tenantMemberId === user.member);
  if (!binding) {
    expect(enabled).toBe(true);
    const { authzVersion } = await permissions(memberPermissions(user));
    const id = randomUUID();
    await read(
      manage(platform, assignments, "POST", {
        id,
        tenantMemberId: user.member,
        roleKey: "viewer",
        permissionKeys: ["evalops.manage"],
        expectedAuthzVersion: authzVersion,
      }),
      201,
    );
    return `${assignments}/${id}`;
  }
  const path = `${assignments}/${binding.id}`;
  const current = await permissions(path + "/permissions");
  const keys = current.directPermissionKeys.filter((key) => key !== "evalops.manage");
  await read(
    manage(
      platform,
      path + "/permissions",
      "PUT",
      replace(current, enabled ? [...keys, "evalops.manage"] : keys),
    ),
  );
  return path;
}
const runtime = (user: typeof product) =>
  authorizeRuntime(
    {
      actor_user_id: user.id,
      scope: { kind: "tenant", tenant_id: tenantId, workspace_id: workspaceId },
      purpose: "evalops",
    },
    false,
  );

it("isolates the grants from tenant administration, general quality and other workspaces", async () => {
  const before = await permissions(memberPermissions(product));
  await read(api(platform, "grants?memberId=" + product.member), 404);
  await read(
    api(platform, "grants?memberId=" + product.member, "PUT", {
      enabled: true,
      expectedAuthzVersion: before.authzVersion,
    }),
    404,
  );
  await read(
    manage(platform, memberPermissions(product), "PUT", replace(before, ["evalops.manage"])),
    422,
  );
  for (const account of [tenant, quality, product]) {
    await read(api(account, "cases?kind=run"), 403);
    await read(api(account, "options?kind=run"), 403);
    await read(api(account, "coverage?kind=run"), 403);
    await read(
      manage(account, assignments, "POST", {
        id: randomUUID(),
        tenantMemberId: product.member,
        roleKey: "viewer",
        permissionKeys: ["evalops.manage"],
        expectedAuthzVersion: before.authzVersion,
      }),
      403,
    );
    await expect(runtime(account)).rejects.toMatchObject({ code: "forbidden" });
  }
  const path = (await grant(tenant, true)) + "/permissions";
  const assigned = await permissions(path);
  expect(assigned.directPermissionKeys).toEqual(["evalops.manage"]);
  expect(assigned.effectivePermissionKeys).toContain("evalops.manage");
  await read(
    manage(platform, path, "PUT", {
      ...replace(assigned, []),
      expectedAuthzVersion: before.authzVersion,
    }),
    409,
  );
  await read(api(tenant, "cases?kind=run"));
  const empty: EvalCoverage = await read(api(tenant, "coverage?kind=run"));
  expect(empty.total).toBe(0);
  expect(Object.keys(empty.fields)).toHaveLength(88);
  expect(empty.fields.input_mode.known).toBe(0);
  await read(
    api(tenant, "coverage?kind=run", "GET", undefined, scope.replace(workspaceId, otherId)),
    403,
  );
  expect(await read(api(tenant, "options?kind=run"))).toEqual({ dept: [], skill: [], scene: [] });
  await read(
    api(tenant, "options?kind=run", "GET", undefined, scope.replace(workspaceId, otherId)),
    403,
  );
  await read(
    api(tenant, "cases?kind=run", "GET", undefined, scope.replace(workspaceId, otherId)),
    403,
  );
  await grant(tenant, false);
  await read(api(tenant, "cases?kind=run"), 403);
  const productPath = await grant(product, true);
  expect(await permissions(productPath + "/permissions")).toMatchObject({
    templateKey: "direct",
    directPermissionKeys: ["evalops.manage"],
    effectivePermissionKeys: ["evalops.manage"],
  });
  const view = await read(call(product, "session"));
  expect(view.capabilities).toEqual(["evalops.manage"]);
  expect(
    view.navigation
      .filter((n: { section: string }) => n.section === "evalops")
      .map((n: { id: string }) => n.id),
  ).toEqual(["evalops"]);
  await expect(runtime(product)).resolves.toMatchObject({ details: false });
  await grant(product, false);
  await read(api(product, "cases?kind=run"), 403);
});

it("preserves platform grants across ordinary edits and blocks indirect grant changes", async () => {
  const path = await grant(product, true);
  const keysPath = path + "/permissions";
  const initial = await permissions(keysPath);
  await read(manage(tenant, path, "DELETE", { expectedVersion: initial.version }), 403);
  const updated = await read(manage(tenant, keysPath, "PUT", replace(initial, ["module.reports"])));
  expect(updated.templateKey).toBe("viewer");
  expect(updated.directPermissionKeys).toEqual(["evalops.manage", "module.reports"]);
  await read(
    manage(tenant, path, "PATCH", { ...replace(updated, ["audit.read"]), roleKey: "auditor" }),
  );
  expect((await permissions(keysPath)).directPermissionKeys).toEqual([
    "audit.read",
    "evalops.manage",
  ]);
  await grant(product, false);
  const revoked = await permissions(keysPath);
  expect(revoked.templateKey).toBe("auditor");
  expect(revoked.directPermissionKeys).toEqual(["audit.read"]);
  const unauthorized = replace(revoked, ["audit.read", "evalops.manage"]);
  await read(manage(tenant, keysPath, "PUT", unauthorized), 403);
  await read(manage(tenant, path, "PATCH", { ...unauthorized, roleKey: "viewer" }), 403);
  await expect(runtime(product)).rejects.toMatchObject({ code: "forbidden" });
  const audited = await owner.query(
    "SELECT safe_summary FROM web.audit_event WHERE target_id=$1 AND workspace_id=$2 AND actor_user_id=$3 AND action='permissions.updated'",
    [path.split("/").at(-1), workspaceId, platform.id],
  );
  expect(audited.rows).toMatchObject([{ safe_summary: { removedKeys: ["evalops.manage"] } }]);
});

it.each(["workspace", "member"])(
  "allows revocation but no new grant for an inactive %s",
  async (kind) => {
    const path = (await grant(product, true)) + "/permissions";
    const setActive = (active: boolean) =>
      kind === "workspace"
        ? owner.query("UPDATE web.workspace SET status=$1 WHERE id=$2", [
            active ? "active" : "archived",
            workspaceId,
          ])
        : owner.query("UPDATE web.tenant_member SET status=$1 WHERE id=$2", [
            active ? "active" : "disabled",
            product.member,
          ]);
    await setActive(false);
    try {
      await expect(runtime(product)).rejects.toMatchObject({
        code: kind === "workspace" ? "forbidden" : "not_found",
      });
      await grant(product, false);
      const revoked = await permissions(path);
      expect(revoked.directPermissionKeys).toEqual([]);
      await read(manage(platform, path, "PUT", replace(revoked, ["evalops.manage"])), 409);
    } finally {
      await setActive(true);
    }
    await read(api(product, "cases?kind=run"), 403);
  },
);

// A document in the second workspace is restricted to ordinary members of the first.
function restrictedDocumentSearch() {
  const pin: Pin = {
    tenantId,
    workspaceId: otherId,
    runId: randomUUID(),
    actorUserId: product.id,
    knownAt: "2026-01-01T00:00:00Z",
    timezone: "UTC",
    collectionDigest: hash("fixture"),
    dataRelease: "fixture",
    kinds: ["knowledge"],
    skillEnabled: false,
  };
  vi.spyOn(documents, "currentBinding").mockResolvedValue({
    ...pin,
    policies: { restricted: { enabled: true, audienceWorkspaceId: workspaceId } },
  });
  vi.spyOn(documents, "readPin").mockResolvedValue(pin);
  vi.spyOn(documents, "loadCollection").mockResolvedValue({
    schemaVersion: 1,
    tenantId,
    aliases: {},
    documents: [
      {
        docId: "restricted",
        title: "restricted",
        version: "1",
        issuer: "fixture",
        kind: "knowledge",
        publishedAt: pin.knownAt,
        validFrom: "2025-01-01",
        validTo: null,
        approvedAt: null,
        requiresApproval: false,
        audienceWorkspaceId: workspaceId,
        aliases: [],
        sections: [
          {
            sectionId: "1",
            heading: "restricted",
            text: "restricted",
            sectionHash: hash("restricted"),
          },
        ],
      },
    ],
  });
  return () =>
    read(
      internalDocuments(
        new Request(origin, {
          method: "POST",
          headers: { authorization: "Bearer fixture-service-token" },
          body: JSON.stringify({
            actor_user_id: product.id,
            tenant_id: tenantId,
            workspace_id: otherId,
            run_id: pin.runId,
            args: { query: "restricted" },
          }),
        }),
        "search",
      ),
    );
}

it("keeps direct grants out of document audience groups and preserves the analysis role", async () => {
  const path = memberPermissions(product);
  await read(
    manage(
      platform,
      path,
      "PUT",
      replace(await permissions(path), ["module.analysis", "models.invoke"]),
    ),
  );
  try {
    const search = restrictedDocumentSearch();
    expect((await search()).sections).toEqual([]);
    const assignment = (await grant(product, true)) + "/permissions";
    expect((await search()).sections).toEqual([]);
    await expect(
      authorizeRuntime(
        {
          actor_user_id: product.id,
          purpose: "chat",
          scope: { kind: "tenant", tenant_id: tenantId, workspace_id: workspaceId },
        },
        false,
        false,
        false,
        true,
      ),
    ).resolves.toMatchObject({ actorContext: { roles: ["analyst"] } });
    const current = await permissions(assignment);
    await read(manage(tenant, assignment, "PUT", replace(current, ["workspaces.read"])));
    expect((await search()).sections).toHaveLength(1);
  } finally {
    await read(manage(platform, path, "PUT", replace(await permissions(path), [])));
  }
});

it("rejects simulated sources and keeps old classroom snapshots out of lists and details", async () => {
  const agent = vi.fn();
  vi.stubGlobal("fetch", agent);
  const run_id = "RUN-8375";
  for (const path of [
    "cases?kind=classroom",
    "coverage?kind=classroom",
    "coverage?kind=run&page=2",
    "options?kind=classroom",
    "options?kind=run&filters=%7B%7D",
    "runs?kind=classroom",
    "preview?kind=classroom&run_id=" + run_id,
  ])
    await read(api(platform, path), 422);
  await read(api(platform, "cases", "POST", { kind: "classroom", run_id, revision: "1" }), 422);
  await read(api(platform, "cases", "POST", { kind: "run", run_id, revision: "1" }), 422);
  const legacy = makeCase(classroomPreview(run_id)!.source!, {
    tenant_id: tenantId,
    workspace_id: workspaceId,
    case_id: randomUUID(),
    created_by: platform.id,
  });
  await owner.query(
    `INSERT INTO web.evalops_case
      (tenant_id, workspace_id, source_kind, task_id, case_id, case_version, created_at, payload)
     VALUES($1,$2,'classroom',$3,$4,1,$5,$6::jsonb)`,
    [tenantId, workspaceId, run_id, legacy.case_id, legacy.created_at, legacy],
  );
  expect((await read(api(platform, "cases?kind=run"))).items).toEqual([]);
  await read(api(platform, `cases/${legacy.case_id}/1`), 404);
  expect(agent).not.toHaveBeenCalled();
});

it("previews without saving, races two users and records only the winner and the reuse", async () => {
  await grant(product, true);
  const run_id = stubAgentRun();
  const path = "preview?kind=run&run_id=" + run_id;
  const preview = await read(api(product, path));
  expect(preview.review.answer).toContain("128.46");
  expect(JSON.stringify(preview.review.timeline)).toContain("115.32");
  expect(preview.existing_id).toBeNull();
  const input = { kind: "run", run_id, revision: preview.source.source_ref.revision };
  await read(api(product, "cases", "POST", { ...input, kind: "classroom" }), 422);
  await read(api(product, "cases", "POST", { ...input, revision: "outdated" }), 409);
  await read(api(product, "cases", "POST", { ...input, question: "tamper" }), 422);
  expect((await read(api(product, "cases?kind=run"))).items).toEqual([]);
  const [a, b] = await Promise.all(
    [product, platform].map((who) => read(api(who, "cases", "POST", input))),
  );
  expect(a.record).toEqual(b.record);
  expect(a.record).toMatchObject({
    gold: null,
    case_version: 1,
    question: preview.source.question,
  });
  expect((await read(api(product, path))).existing_id).toBe(a.case_id);
  const cases = await read(api(product, "cases?kind=run"));
  expect(cases.items).toHaveLength(1);
  expect(cases.timeZone).toEqual("Asia/Shanghai");
  expect(cases.items[0].record.source_ref).toMatchObject({ kind: "run", task_id: run_id });
  expect((await read(api(product, `cases/${a.case_id}/1`))).review).toEqual(preview.review);
  await read(api(product, `cases/${a.case_id}/2`), 404);
  await read(
    api(platform, `cases/${a.case_id}/1`, "GET", undefined, scope.replace(workspaceId, otherId)),
    404,
  );
  const entries = await owner.query(
    "SELECT action,safe_summary FROM web.audit_event WHERE target_id=$1 AND action LIKE 'evalops.case.%' ORDER BY action",
    [a.case_id],
  );
  expect(entries.rows.map((r) => r.action)).toEqual([
    "evalops.case.created",
    "evalops.case.reused",
  ]);
  expect(JSON.stringify(entries.rows)).not.toContain(preview.source.question);
  expect(JSON.stringify(a.record)).not.toContain(preview.review.answer);
  await grant(product, false);
});

it("rolls back a candidate when its audit insert fails", async () => {
  const run_id = stubAgentRun();
  const code = tenantId.replaceAll("-", "");
  await owner.query(`CREATE FUNCTION web.fail_${code}() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN IF NEW.action='evalops.case.created' THEN RAISE EXCEPTION 'audit failure'; END IF; RETURN NEW; END $$;
    CREATE TRIGGER fail_${code} BEFORE INSERT ON web.audit_event FOR EACH ROW EXECUTE FUNCTION web.fail_${code}()`);
  try {
    await read(api(platform, "cases", "POST", { kind: "run", run_id, revision: "1" }), 503);
    expect(
      (
        await owner.query(
          "SELECT case_id FROM web.evalops_case WHERE tenant_id=$1 AND task_id=$2",
          [tenantId, run_id],
        )
      ).rowCount,
    ).toBe(0);
  } finally {
    await owner.query(
      `DROP TRIGGER fail_${code} ON web.audit_event; DROP FUNCTION web.fail_${code}()`,
    );
  }
});

// Reuse a complete candidate with a run identity supplied only by the trusted Agent stub.
function sourceFixture() {
  const id = randomUUID();
  const p = JSON.parse(JSON.stringify(classroomPreview("RUN-8375")).replaceAll("RUN-8375", id));
  p.existing_id = null;
  p.source.source_ref.kind = "run";
  return p;
}
function stubAgentRun() {
  const preview = sourceFixture();
  const run_id = preview.run.run_id;
  vi.stubGlobal("fetch", async (url: URL) => {
    if (url.pathname === "/v1/evalops/availability")
      return Response.json({ items: [{ run_id, run_ids: [run_id], revision: "1" }] });
    if (url.pathname === `/v1/evalops/runs/${run_id}`) return Response.json(preview);
    return Response.json({}, { status: 404 });
  });
  return run_id;
}

it("verifies live source revisions, child visibility and typed upstream responses", async () => {
  const preview = sourceFixture();
  const run_id = preview.run.run_id;
  preview.source.source_ref.run_ids.push(randomUUID());
  let present = true;
  const agent = vi.fn(async (url: URL, init: RequestInit) => {
    const headers = new Headers(init.headers);
    expect(
      JSON.parse(Buffer.from(headers.get("X-Compass-Context")!, "base64url").toString()),
    ).toMatchObject({
      actor_user_id: platform.id,
      purpose: "evalops",
      scope: { tenant_id: tenantId, workspace_id: workspaceId },
    });
    if (url.pathname.endsWith("availability")) {
      expect(JSON.parse(String(init.body))).toEqual({ run_ids: [run_id] });
      return Response.json({
        items: present
          ? [
              {
                run_id,
                revision: preview.source.source_ref.revision,
                run_ids: preview.source.source_ref.run_ids,
              },
            ]
          : [],
      });
    }
    if (url.pathname.endsWith("/runs"))
      return Response.json({ items: [preview.run], next_cursor: null });
    return present ? Response.json(preview) : Response.json({}, { status: 404 });
  });
  vi.stubGlobal("fetch", agent);
  const path = "preview?kind=run&run_id=" + run_id;
  expect((await read(api(platform, "runs?kind=run"))).items[0].run_id).toBe(run_id);
  expect((await read(api(platform, path))).review.source_url).toContain("contextops?run=" + run_id);
  const input = { kind: "run", run_id, revision: "1" };
  const saved = await read(api(platform, "cases", "POST", input));
  expect(String(agent.mock.calls.at(-1)?.[0])).toContain("review=false");
  const detail = `cases/${saved.case_id}/1`;
  const listing = () => read(api(platform, "cases?kind=run"));
  expect((await listing()).items[0].record).toEqual(saved.record);
  preview.review.answer_status = "forbidden";
  expect((await read(api(platform, detail))).review.answer).toBeNull();
  preview.source.source_ref.revision = "2";
  preview.source.source_ref.run_ids.push(randomUUID());
  const changed = await read(api(platform, detail));
  expect(changed).toMatchObject({ record: saved.record, review: null });
  expect(changed.reason).toContain("已变化");
  expect((await listing()).items[0]).toMatchObject({
    record: saved.record,
    reason: changed.reason,
  });
  preview.source.source_ref.run_ids.splice(1, 1);
  const hidden = { items: [], total: 0, available: 0, options: { dept: [], scene: [], skill: [] } };
  expect(await listing()).toMatchObject(hidden);
  const unavailable = {
    case_id: saved.case_id,
    case_version: 1,
    record: null,
    review: null,
    reason: expect.stringContaining("失效"),
  };
  expect(await read(api(platform, detail))).toMatchObject(unavailable);
  present = false;
  expect(await listing()).toMatchObject(hidden);
  expect(await read(api(platform, detail))).toMatchObject(unavailable);
  present = true;
  preview.source.features.involves_metric = "invalid";
  await read(api(platform, path), 503);
  agent.mockResolvedValueOnce(Response.json({ customer_data: "wrong schema" }));
  await read(api(platform, path), 503);
});

it("rejects unknown keys, malformed picks and invalid pages", async () => {
  for (const query of [
    "page=0",
    "page=1.5",
    "limit=99",
    "filters=%7B",
    "filters=[]",
    ...[{ unknown: "是" }, { mode: "不存在的模式" }, { dept: 42 }].map((filters) =>
      new URLSearchParams({ filters: JSON.stringify(filters) }).toString(),
    ),
  ])
    await read(api(platform, "cases?kind=run&" + query), 422);
});

it("counts each applicable case once, keeping false, manual, missing parents and unavailable targets distinct", async () => {
  const ids: string[] = [];
  for (let i = 0; i < 5; i++) {
    const source: EvalSource = sourceFixture().source;
    const f = source.features;
    ids.push(source.source_ref.task_id);
    f.departments = [];
    f.scenarios = null;
    f.scenario_source = null;
    const metric = f.metric_checks![0];
    if (i === 0) {
      f.metric_checks = [
        {
          ...metric,
          metric_exists: false,
          executable: false,
          definition_exists: null,
          definition_count: null,
        },
      ];
    } else if (i === 1) {
      f.metric_checks = [
        { ...metric, executable: null },
        { ...metric, subject: "另一指标", executable: null },
      ];
    } else if (i === 2) {
      f.metric_checks = null;
      f.involves_metric = null;
      source.before = null;
    } else if (i === 3) {
      f.metric_checks = [];
      f.involves_metric = false;
    } else {
      f.metric_checks = [metric, { ...metric, subject: "另一指标", executable: null }];
    }
    source.missing = Object.fromEntries(
      nullPaths(source).map((path) => [path, "unknown" as const]),
    );
    if (i === 1) {
      source.missing["/features/metric_checks/0/executable"] = "expired";
      source.missing["/features/metric_checks/1/executable"] = "forbidden";
    }
    if (i === 2) {
      source.missing["/features/metric_checks"] = "not_collected";
      source.missing["/before"] = "expired";
    }
    await insertCase(
      owner,
      makeCase(source, {
        tenant_id: tenantId,
        workspace_id: workspaceId,
        case_id: randomUUID(),
        created_by: platform.id,
        scenario: i === 0 ? "lookup" : undefined,
      }),
    );
  }
  vi.stubGlobal("fetch", async () =>
    Response.json({ items: ids.map((run_id) => ({ run_id, run_ids: [run_id], revision: "1" })) }),
  );
  const { total, fields }: EvalCoverage = await read(api(platform, "coverage?kind=run"));
  expect(total).toBe(5);
  expect(fields.executable).toEqual({
    known: 1,
    manual: 0,
    notApplicable: 1,
    reasons: { unknown: 1, forbidden: 1, expired: 0, not_collected: 1 },
  });
  expect(fields.metric_exists).toMatchObject({
    known: 3,
    notApplicable: 1,
    reasons: { not_collected: 1 },
  });
  expect(fields.history_turns).toMatchObject({ known: 0, reasons: { not_collected: 5 } });
  expect(fields.departments.known).toBe(5);
  expect(fields.scenarios).toMatchObject({ known: 1, manual: 1, reasons: { unknown: 4 } });
  expect(fields.scenario_source).toEqual(fields.scenarios);
  expect(fields.captured_at.reasons.expired).toBe(1);
  expect(fields.chat_question.known).toBe(5);
  expect(fields.goal_question.notApplicable).toBe(5);
});

it("paginates visible cases with stable ties and computes filtered distributions across pages", async () => {
  const ids = Array.from({ length: 14 }, () => randomUUID()).sort();
  const hidden = ids.shift()!;
  let hiddenRun = "";
  // Insert in reverse order. The hidden case would sort first and must never consume a page slot.
  for (const case_id of [...ids, hidden].reverse()) {
    const source: EvalSource = sourceFixture().source;
    const f = source.features;
    f.departments = [{ id: "one", name: "财务" }];
    if (case_id === hidden) {
      hiddenRun = source.source_ref.task_id;
      f.departments = [{ id: "hidden", name: "失效部门" }];
      f.skills = [{ id: "hidden", name: "失效技能", source: "manual" }];
      f.skill_selection = "manual";
      source.scene_id = "失效路由";
      source.question = "失效问题";
    } else if (case_id === ids[0]) {
      f.skills = [{ id: "skill-without-name", name: null, source: "manual" }];
      f.skill_selection = "manual";
      source.missing["/features/skills/0/name"] = "not_collected";
    } else if (case_id === ids.at(-1)) {
      source.question = "门店增长 10%_GMV 的原因";
      f.scenarios = ["lookup", "report"];
      f.requested_outputs = [];
      delete source.missing["/features/requested_outputs"];
      f.departments.push({ id: "two", name: "财务" });
      const metric = f.metric_checks![0];
      f.metric_checks!.push(
        { ...metric, subject: "新增收入" },
        {
          ...metric,
          subject: "待确认收入",
          definition_exists: false,
          definition_count: 0,
          executable: false,
          conflict: true,
          conflict_sources: ["本轮要求"],
        },
      );
    }
    const item = makeCase(source, {
      tenant_id: tenantId,
      workspace_id: workspaceId,
      case_id,
      created_by: platform.id,
      created_at: "2026-12-15T00:00:00.000Z",
    });
    await insertCase(owner, item);
  }
  vi.stubGlobal("fetch", async (_: URL, init: RequestInit) => {
    const { run_ids }: { run_ids: string[] } = JSON.parse(String(init.body));
    return Response.json({
      items: run_ids
        .filter((id) => id !== hiddenRun)
        .map((run_id) => ({ run_id, run_ids: [run_id], revision: "1" })),
    });
  });
  const list = (page = 1, q = "", filters: Record<string, string> = {}): Promise<EvalPool> =>
    read(
      api(
        platform,
        "cases?" +
          new URLSearchParams({
            kind: "run",
            page: String(page),
            q,
            filters: JSON.stringify(filters),
          }),
      ),
    );
  const count = (result: EvalPool, key: string, label: string) =>
    result.distributions.find((d) => d.key === key)?.buckets.find((b) => b.label === label)?.count;
  const first = await list(),
    last = await list(99);
  expect(first).toMatchObject({ page: 1, pageSize: 12, available: 13, total: 13 });
  expect(first.items.map((r) => r.case_id)).toEqual(ids.slice(0, 12));
  expect(last.page).toBe(2);
  expect(last.items.map((r) => r.case_id)).toEqual(ids.slice(12));
  expect(last.distributions).toEqual(first.distributions);
  expect(first.options).toEqual({
    dept: ["财务"],
    skill: ["skill-without-name"],
    scene: ["SC-01"],
  });
  expect((await list(1, "", { skill: "skill-without-name" })).items.map((r) => r.case_id)).toEqual([
    ids[0],
  ]);
  expect(await read(api(platform, "options?kind=run"))).toEqual(first.options);
  const stats: EvalCoverage = await read(api(platform, "coverage?kind=run"));
  expect(stats.total).toBe(13);
  expect(stats.fields.departments.known).toBe(13);
  expect(stats.fields.skill_name).toMatchObject({
    notApplicable: 12,
    known: 0,
    reasons: { not_collected: 1 },
  });
  expect(stats.fields.skill_source).toMatchObject({ known: 1, notApplicable: 12 });
  expect(stats.fields.jobs.reasons.not_collected).toBe(13);
  for (const field of Object.values(stats.fields)) {
    expect(
      field.known + field.notApplicable + Object.values(field.reasons).reduce((a, b) => a + b, 0),
    ).toBe(stats.total);
  }
  expect(JSON.stringify(first)).not.toContain("失效");
  expect(count(first, "status", "已完成")).toBe(13);
  expect(count(first, "dept", "财务")).toBe(13);
  expect(count(first, "definition_exists", "是")).toBe(13);
  expect(count(first, "uses", "报告生成")).toBe(1);
  const picks = { dept: "财务", uses: "报告生成", skillSource: "未指定", action: "先查" };
  const selected = await list(1, "10%_gmv", picks);
  expect(selected).toMatchObject({ available: 13, total: 1, items: [{ case_id: ids.at(-1) }] });
  expect(count(selected, "status", "已完成")).toBe(1);
  expect(count(selected, "outputs", "无")).toBe(1);
  expect((await list(1, "10%_gmv", { outputs: "无" })).total).toBe(1);
  expect(count(selected, "conflict", "是")).toBe(1);
  const defined = await list(1, "10%_gmv", { definition_exists: "是" });
  expect(count(defined, "conflict", "是") ?? 0).toBe(0);
  expect(count(defined, "conflict", "否")).toBe(1);
  const undefinedMetric = await list(1, "10%_gmv", { definition_count: "0 个" });
  expect(count(undefinedMetric, "conflict", "是")).toBe(1);
  expect(count(undefinedMetric, "definition_exists", "是") ?? 0).toBe(0);
  expect((await list(1, "", { status: "已完成" })).total).toBe(13);
  expect(first.distributions.find((d) => d.key === "status")?.buckets[0].percent).toBe(100);
  expect((await list(1, "10%_gmv", { ...picks, skillSource: "入口预填" })).total).toBe(0);
  expect((await list(1, "10%_gmv", { definition_exists: "是", conflict: "是" })).total).toBe(0);
  expect((await list(1, "10%_gmv", { definition_exists: "否", conflict: "是" })).total).toBe(1);
  expect((await list(1, "%_")).total).toBe(1);
  expect((await list(1, hidden + "@v1")).total).toBe(0);
  expect((await list(1, ids[0] + "@v1")).total).toBe(1);
  expect((await list(1, ids[0] + "@v2")).total).toBe(0);
});

it("checks every batch before reporting counts and discards partial results on failure", async () => {
  const items = Array.from({ length: 101 }, () =>
    makeCase(sourceFixture().source, {
      tenant_id: tenantId,
      workspace_id: workspaceId,
      case_id: randomUUID(),
      created_by: platform.id,
    }),
  );
  await owner.query(
    `INSERT INTO web.evalops_case
      (tenant_id, workspace_id, source_kind, task_id, case_id, case_version, created_at, payload)
     SELECT $1,$2,'run',p #>> '{source_ref,task_id}',(p->>'case_id')::uuid,1,
            (p->>'created_at')::timestamptz,p FROM jsonb_array_elements($3::jsonb) p`,
    [tenantId, workspaceId, JSON.stringify(items)],
  );
  const sizes: number[] = [];
  let fail = true;
  vi.stubGlobal("fetch", async (_: URL, init: RequestInit) => {
    const { run_ids }: { run_ids: string[] } = JSON.parse(String(init.body));
    sizes.push(run_ids.length);
    if (fail && run_ids.length === 1) return Response.json({}, { status: 503 });
    return Response.json({
      items: run_ids.map((run_id) => ({ run_id, run_ids: [run_id], revision: "1" })),
    });
  });
  const url = "cases?kind=run&page=9";
  const error = await read(api(platform, url), 503);
  expect(error).not.toHaveProperty("distributions");
  expect(error).not.toHaveProperty("items");
  const failedOptions = await read(api(platform, "options?kind=run"), 503);
  expect(failedOptions).not.toHaveProperty("dept");
  expect(await read(api(platform, "coverage?kind=run"), 503)).not.toHaveProperty("fields");
  fail = false;
  const retry: EvalPool = await read(api(platform, url));
  expect(sizes).toEqual([100, 1, 100, 1, 100, 1, 100, 1]);
  expect(retry).toMatchObject({ total: 101, available: 101, page: 9 });
  expect(retry.items).toHaveLength(5);
  expect(retry.distributions.find((d) => d.key === "status")?.buckets).toEqual([
    { label: "已完成", count: 101, percent: 100 },
  ]);
});

it.each(["cases?kind=run&page=1", "options?kind=run", "coverage?kind=run"])(
  "withholds items, counts and options when access is revoked during source validation on %s",
  async (url) => {
    const run_id = stubAgentRun();
    await read(api(platform, "cases", "POST", { kind: "run", run_id, revision: "1" }));
    await grant(product, true);
    vi.stubGlobal("fetch", async () => {
      await grant(product, false);
      return Response.json({ items: [{ run_id, run_ids: [run_id], revision: "1" }] });
    });
    const denied = await read(api(product, url), 403);
    for (const key of [
      "items",
      "options",
      "distributions",
      "fields",
      "total",
      "available",
      "dept",
      "scene",
      "skill",
    ])
      expect(denied).not.toHaveProperty(key);
    await expect(runtime(product)).rejects.toMatchObject({ code: "forbidden" });
  },
);

it("rejects a stale submit when a second session revokes the grant during the Agent read", async () => {
  await grant(product, true);
  const preview = sourceFixture();
  vi.stubGlobal("fetch", async () => {
    await grant(product, false);
    return Response.json(preview);
  });
  const run_id = preview.run.run_id;
  await read(api(product, "cases", "POST", { kind: "run", run_id, revision: "1" }), 403);
  expect(
    (
      await owner.query("SELECT 1 FROM web.evalops_case WHERE tenant_id=$1 AND task_id=$2", [
        tenantId,
        run_id,
      ])
    ).rowCount,
  ).toBe(0);
  await expect(runtime(product)).rejects.toMatchObject({ code: "forbidden" });
});

it("keeps ordinary authorization and navigation working during a candidate-table lock", async () => {
  await owner.query("BEGIN; LOCK TABLE web.evalops_case IN ACCESS EXCLUSIVE MODE");
  try {
    const view = await read(call(quality, "session"));
    expect(view.capabilities).toContain("module.admin.quality");
    expect(
      view.navigation.some((entry: { section: string }) =>
        ["quality", "evalops"].includes(entry.section),
      ),
    ).toBe(false);
    expect(view.capabilities).not.toContain("evalops.manage");
    await expect(
      authorizeRuntime(
        {
          actor_user_id: tenant.id,
          scope: { kind: "tenant", tenant_id: tenantId, workspace_id: workspaceId },
          purpose: "chat",
        },
        false,
      ),
    ).resolves.toMatchObject({ details: true });
  } finally {
    await owner.query("ROLLBACK");
  }
});
