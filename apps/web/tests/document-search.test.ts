import { createHash, randomUUID } from "node:crypto";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));
const authorize = vi.hoisted(() => vi.fn());
vi.mock("@/server/composition", () => ({ authorizeRuntime: authorize }));
import { POST } from "@/app/api/internal/documents/[op]/route";

let root: string;
const p = {
  actor_user_id: randomUUID(),
  tenant_id: randomUUID(),
  workspace_id: randomUUID(),
  run_id: randomUUID(),
};
const day = "2025-08-01";
const doc = {
  docId: "AB-14",
  kind: "knowledge",
  title: "费用制度",
  issuer: "财务",
  version: "2",
  effectiveFrom: day,
  publishedAt: "2025-07-25T15:00:00+08:00",
  aliases: ["差旅报销"],
  entities: ["销售部"],
  sections: [
    { sectionId: "a", heading: "交通", text: "高铁二等座" + "。".repeat(201) },
    { sectionId: "b", heading: "住宿", text: "凭票结算" },
  ],
};
const old = { ...doc, version: "1", effectiveFrom: "2025-07-20", effectiveTo: day };
const hidden = { ...doc, docId: "XY-5", title: "不可见" };
const future = { ...doc, docId: "XY-6", publishedAt: "2026-01-01T00:00:00Z" };
const docs = [old, doc, hidden, future];

function policy() {
  return join(root, "bindings", p.tenant_id, p.workspace_id + ".json");
}
async function publish(documents = docs, docIds = ["AB-14", "XY-6"]) {
  const bytes = JSON.stringify({ tenantId: p.tenant_id, workspaceId: p.workspace_id, documents });
  const collectionDigest = createHash("sha256").update(bytes).digest("hex");
  await writeFile(join(root, "collections", collectionDigest + ".json"), bytes);
  await writeFile(
    policy(),
    JSON.stringify({
      collectionDigest,
      knownAt: "2025-10-09T09:00:00+08:00",
      grants: [{ actorId: p.actor_user_id, docIds }],
    }),
  );
  return collectionDigest;
}
async function request(op: string, args: object = {}, owner = p, token = "unit") {
  const response = await POST(
    new Request("http://localhost/api/internal/documents/" + op, {
      method: "POST",
      headers: { authorization: "Bearer " + token },
      body: JSON.stringify({ ...owner, args }),
    }),
    { params: Promise.resolve({ op }) },
  );
  expect(response.headers.get("cache-control")).toContain("no-store");
  return { status: response.status, body: await response.json() };
}

beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), "compass-doc-test-"));
  await mkdir(join(root, "bindings", p.tenant_id), { recursive: true });
  await mkdir(join(root, "collections"));
  vi.stubEnv("COMPASS_DOCUMENTS_ROOT", root);
  vi.stubEnv("COMPASS_DOCUMENTS_PIN_DIR", join(root, "pins"));
  vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "unit");
  authorize.mockReset().mockResolvedValue({ runFacts: { timezone: "Asia/Shanghai" } });
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await rm(root, { recursive: true, force: true });
});

it("authenticates before lookup, validates scope and distinguishes failure from empty", async () => {
  expect((await request("pin", {}, p, "bad")).status).toBe(403);
  expect(authorize).not.toHaveBeenCalled();
  expect((await request("pin", { tenant_id: p.tenant_id })).status).toBe(422);
  expect((await request("read", { sourceRef: "x".repeat(64) })).status).toBe(422);
  expect((await request("search", { query: "x", businessDate: "2025-02-31" })).status).toBe(422);
  authorize.mockRejectedValueOnce(Error("private"));
  expect(await request("pin")).toEqual({
    status: 503,
    body: { code: "document_service_unavailable" },
  });
  expect((await request("pin")).body.reason).toBe("no_library");
  await publish();
  expect((await request("pin")).body.reason).toBe("no_library");
  expect((await request("pin", {}, { ...p, run_id: randomUUID() })).body.status).toBe("ok");
});

it("cannot see a publication newer than acceptance or move the cutoff on retry", async () => {
  await publish();
  const acceptedAt = "2025-07-25T14:59:59+08:00";
  const snapshot = await request("pin", { acceptedAt });
  expect(snapshot.body.reason).toBe("no_indexed_documents");
  const retry = await request("pin", { acceptedAt: "2025-08-15T12:00:00Z" });
  expect(retry.body).toEqual(snapshot.body);
  expect((await request("search", { query: "AB-14" })).body.sections).toEqual([]);
  const fresh = { ...p, run_id: randomUUID() };
  await request("pin", {}, fresh);
  const previous = await request("search", { query: "AB-14", historical: true }, fresh);
  expect(previous.body.sections.map((s: { version: string }) => s.version)).toEqual(["1", "1"]);
  const future = await request("search", { query: "AB-14", businessDate: "2025-10-10" }, fresh);
  expect(future.body.reason).toBe("no_match");
});

it("fails closed when configured storage paths cannot be used safely", async () => {
  vi.stubEnv("COMPASS_DOCUMENTS_PIN_DIR", root);
  expect((await request("pin")).status).toBe(503);
  vi.stubEnv("COMPASS_DOCUMENTS_PIN_DIR", "relative");
  expect((await request("pin")).status).toBe(503);
  vi.stubEnv("COMPASS_DOCUMENTS_PIN_DIR", "");
  expect((await request("pin")).status).toBe(503);
  vi.stubEnv("COMPASS_DOCUMENTS_ROOT", "");
  expect((await request("pin")).body.reason).toBe("no_library");
});

it("pins once, honors issue and effective dates, reads adjacent text and verifies access", async () => {
  await publish();
  const pins = await Promise.all([request("pin"), request("pin"), request("pin")]);
  expect(pins[0].status).toBe(200);
  expect(pins.every((item) => item.body.knownAt === pins[0].body.knownAt)).toBe(true);
  expect(authorize).toHaveBeenCalledWith(
    {
      actor_user_id: p.actor_user_id,
      purpose: "chat",
      scope: { kind: "tenant", tenant_id: p.tenant_id, workspace_id: p.workspace_id },
    },
    false,
  );
  const result = await request("search", { query: "AB-14 交通", entity: "销售部" });
  expect(result.body.retrievalMode).toBe("lexical");
  expect(result.body.sections).toHaveLength(2);
  const hit = result.body.sections[0];
  expect(hit).toMatchObject({ docId: "AB-14", version: "2", sectionId: "a", entities: ["销售部"] });
  expect(hit.summary.length).toBe(180);
  expect(hit.text).toBeUndefined();
  expect(
    (await request("search", { query: "差旅报销", businessDate: "2025-07-30", historical: true }))
      .body.sections[0].version,
  ).toBe("1");
  for (const query of ["不可见", "XY-6", "无关内容"])
    expect((await request("search", { query })).body.reason).toBe("no_match");
  const sourceRef = hit.sourceRef;
  expect((await request("read", { sourceRef })).body.sections[0].text).toBe(doc.sections[0].text);
  expect((await request("read", { sourceRef, offset: 1 })).body.sections[0].sectionId).toBe("b");
  expect((await request("read", { sourceRef, offset: -1 })).body.reason).toBe("no_match");
  expect((await request("verify", { refs: [sourceRef] })).body.allowed).toBe(true);
  expect((await request("verify", { refs: [sourceRef, "a".repeat(64)] })).body.allowed).toBe(false);
  expect((await request("verify", { refs: Array(65).fill(sourceRef) })).status).toBe(422);
  expect((await request("read", { sourceRef }, { ...p, actor_user_id: randomUUID() })).status).toBe(
    403,
  );
  expect((await request("read", { sourceRef }, { ...p, tenant_id: randomUUID() })).status).toBe(
    403,
  );
  const next = { ...p, run_id: randomUUID() };
  await request("pin", {}, next);
  expect((await request("read", { sourceRef }, next)).status).toBe(403);
  await publish(docs, ["XY-5"]);
  expect((await request("read", { sourceRef })).status).toBe(403);
  expect((await request("verify", { refs: [sourceRef] })).body.allowed).toBe(false);
  expect((await request("search", { query: "不可见" })).body.reason).toBe("no_indexed_documents");
});

it("rejects collection corruption and never substitutes a new revision in the old Run", async () => {
  const digest = await publish();
  await request("pin");
  const hit = (await request("search", { query: "住宿" })).body.sections[0];
  await publish([{ ...doc, version: "3" }]);
  expect((await request("read", { sourceRef: hit.sourceRef })).status).toBe(403);
  await writeFile(join(root, "collections", digest + ".json"), "{}");
  expect((await request("search", { query: "交通" })).status).toBe(503);
});

it("keeps concurrently applicable versions and excludes unrelated matches from the top three", async () => {
  await publish([{ ...doc, version: "4" }, doc, { ...doc, version: "3" }]);
  await request("pin");
  const hits = (await request("search", { query: "AB-14 住宿" })).body.sections;
  expect(hits.map((s: { version: string }) => s.version)).toEqual(["2", "3", "4"]);
  expect(hits.every((s: { sectionId: string }) => s.sectionId === "b")).toBe(true);
});
