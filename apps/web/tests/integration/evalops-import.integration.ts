import { classroomPreview } from "../fixtures/evalops";
import { randomBytes, randomUUID } from "node:crypto";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { beforeAll, afterAll, expect, it, vi } from "vitest";
import pg from "pg";
vi.mock("server-only", () => ({}));
import { handleWebRequest } from "../../src/server/http/handler";
import { csrfToken, sessionCookie } from "../../src/server/http/security";
import type { SetCommand, SetResult, SetResponse } from "../../src/contracts/evalops-sets";
import { tokenHash } from "../../src/server/modules/identity/infrastructure/pg-identity";
import { closeDatabase } from "../../src/server/platform/db";
import { importPackage } from "../../src/server/modules/evalops/sets/import";
import { parsePackage } from "../../src/server/modules/evalops/sets/import-validation";
import { readMaterials, verifyMaterials } from "../../src/server/modules/evalops/sets/materials";

const source = new URL(
  "../../../../mai-specs/958-lesson-37-eval-dataset-construction/spec/schema/",
  import.meta.url,
);
const example = new URL("example-offline-package.json", source);
const text = readFileSync(example, "utf8");
const pkg = parsePackage(text);
const scope = { tenantId: randomUUID(), workspaceId: randomUUID() };
const user = randomUUID(),
  token = randomBytes(32).toString("base64url");
const dir = mkdtempSync(join(tmpdir(), "evalops-import-"));
const materials = join(dir, "refs.json");
const refs = new Set([
  ...pkg.cases.flatMap((c) => c.provenance.material_refs),
  ...pkg.members.flatMap((m) => [
    ...m.environment.fixture_refs,
    ...m.proposal!.evidence_refs,
    ...(m.environment.scope_ref ? [m.environment.scope_ref] : []),
  ]),
]);
const origin = "http://127.0.0.1:8100";
const reviewer = randomUUID(),
  reviewToken = randomBytes(32).toString("base64url");
const store = (version = 1, expert = false) =>
  writeFileSync(
    materials,
    JSON.stringify({
      ...scope,
      readers: [user, reviewer],
      roster: expert ? [{ actor: reviewer, methods: ["run_answer"], revision: "test-v1" }] : [],
      expiresAt: new Date(Date.now() + 3600000).toISOString(),
      materials: [...refs].map((ref) => ({ ref, text: "教学引用 " + ref + " v" + version })),
    }),
  );
const opts = { ...scope, token, read: async () => text };
let owner: pg.Client;
beforeAll(async () => {
  const runtime = process.env.WEB_TEST_DATABASE_URL,
    management = process.env.WEB_TEST_MIGRATION_DATABASE_URL;
  if (
    !runtime ||
    !management ||
    ![runtime, management].every((url) =>
      /^\/compass_web_test_[a-z0-9_]+$/.test(new URL(url).pathname),
    ) ||
    new URL(runtime).pathname !== new URL(management).pathname
  )
    throw Error("Dedicated Web test database required");
  vi.stubEnv("WEB_DATABASE_URL", runtime);
  vi.stubEnv("WEB_PUBLIC_ORIGIN", origin);
  vi.stubEnv("WEB_AUTH_ALLOW_LOCAL_HTTP", "true");
  vi.stubEnv("WEB_SESSION_TTL_SECONDS", "43200");
  vi.stubEnv("COMPASS_EVALOPS_MATERIALS", materials);
  store();
  owner = new pg.Client({ connectionString: management });
  await owner.connect();
  await owner.query("SET ROLE compass_web_owner");
  const prefix = "import-" + user.slice(0, 8);
  await owner.query(
    "INSERT INTO web.tenant(id,name,slug,timezone) VALUES($1,$2,$2,'Asia/Shanghai')",
    [scope.tenantId, prefix],
  );
  await owner.query(
    "INSERT INTO web.workspace(id,tenant_id,name,slug) VALUES($1,$2,'East','east')",
    [scope.workspaceId, scope.tenantId],
  );
  for (const [account, session] of [
    [user, token],
    [reviewer, reviewToken],
  ]) {
    await owner.query(
      "INSERT INTO web.app_user(id,login_name,password_hash,display_name,is_platform_admin) VALUES($1,$2,'fixture',$2,true)",
      [account, prefix + account.slice(0, 4)],
    );
    await owner.query(
      "INSERT INTO web.web_session(id,user_id,token_hash,device_label,expires_at) VALUES($1,$2,$3,'fixture',now()+interval '30 minutes')",
      [randomUUID(), account, tokenHash(session)],
    );
  }
});
afterAll(async () => {
  await closeDatabase();
  await owner?.end();
  vi.unstubAllEnvs();
  rmSync(dir, { recursive: true, force: true });
});
async function counts() {
  const { rows } = await owner.query(
    `SELECT
    (SELECT count(*)::int FROM web.evalops_case WHERE tenant_id=$1) cases,
    (SELECT count(*)::int FROM web.evalops_set WHERE tenant_id=$1) sets,
    (SELECT count(*)::int FROM web.evalops_set_member WHERE tenant_id=$1) members,
    (SELECT count(*)::int FROM web.evalops_gold_proposal WHERE tenant_id=$1) proposals,
    (SELECT count(*)::int FROM web.evalops_gold_review WHERE tenant_id=$1) reviews,
    (SELECT count(*)::int FROM web.evalops_import_batch WHERE tenant_id=$1) batches,
    (SELECT count(*)::int FROM web.audit_event WHERE tenant_id=$1 AND action='evalops.import') audits`,
    [scope.tenantId],
  );
  return rows[0];
}

it("keeps the Web validators in sync and rejects duplicate keys, hidden input and forged grades", () => {
  for (const name of ["gold-expected-v1.schema.json", "offline-package-v1.schema.json"]) {
    const local = new URL("../../src/server/modules/evalops/sets/" + name, import.meta.url);
    expect(readFileSync(local, "utf8")).toBe(readFileSync(new URL(name, source), "utf8"));
  }
  expect(() => parsePackage('{"a":1,"\\u0061":2}')).toThrow("重复字段");
  for (const addition of [
    { confidence: "Gold" },
    { review_id: randomUUID() },
    { run_id: randomUUID() },
  ]) {
    const changed = structuredClone(pkg);
    Object.assign(changed.members[0].proposal!, addition);
    expect(() => parsePackage(JSON.stringify(changed))).toThrow();
  }
  const changed = structuredClone(pkg);
  Object.assign(changed.cases[0].visible_input, { expected: "answer" });
  expect(() => parsePackage(JSON.stringify(changed))).toThrow();
});

it("does not read a file on unauthorized requests or accept unavailable references", async () => {
  const read = vi.fn(opts.read);
  await expect(importPackage({ ...opts, token: randomUUID(), read })).rejects.toMatchObject({
    code: "unauthenticated",
  });
  await expect(importPackage({ ...opts, workspaceId: randomUUID(), read })).rejects.toThrow();
  expect(read).not.toHaveBeenCalled();
  const invalid = structuredClone(pkg);
  invalid.members[0].environment.fixture_refs.push("missing-source");
  await expect(
    importPackage({ ...opts, read: async () => JSON.stringify(invalid) }),
  ).rejects.toMatchObject({ code: "conflict" });
  expect(await counts()).toMatchObject({ batches: 0, sets: 0, cases: 0 });
});

it("checks a dry run in the real CLI, rejects stale plans and rolls back the whole package if audit fails", async () => {
  const cli = spawnSync(
    process.execPath,
    [
      fileURLToPath(new URL("../../scripts/evalops-import.mjs", import.meta.url)),
      "--dry-run",
      "--tenant",
      scope.tenantId,
      "--workspace",
      scope.workspaceId,
      "--file",
      fileURLToPath(example),
    ],
    { env: { ...process.env, COMPASS_EVALOPS_SESSION: token }, encoding: "utf8" },
  );
  expect(cli.status, cli.stderr).toBe(0);
  expect(cli.stdout).not.toContain(token);
  const dry = await importPackage(opts);
  expect(JSON.parse(cli.stdout)).toMatchObject({ mode: "dry-run", ...dry });
  expect(dry.added).toEqual({ cases: 1, sets: 3, members: 3, proposals: 3 });
  expect(await counts()).toMatchObject({ batches: 0, sets: 0, cases: 0, audits: 0 });
  store(2);
  await expect(importPackage({ ...opts, apply: dry })).rejects.toMatchObject({ code: "conflict" });
  store();
  const code = user.slice(0, 8);
  await owner.query(`CREATE FUNCTION web.block_${code}() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN IF NEW.action='evalops.import' THEN RAISE EXCEPTION 'blocked'; END IF; RETURN NEW; END $$;
    CREATE TRIGGER block_${code} BEFORE INSERT ON web.audit_event FOR EACH ROW EXECUTE FUNCTION web.block_${code}()`);
  try {
    await expect(importPackage({ ...opts, apply: dry })).rejects.toThrow("blocked");
  } finally {
    await owner.query(
      `DROP TRIGGER block_${code} ON web.audit_event; DROP FUNCTION web.block_${code}()`,
    );
  }
  expect(await counts()).toEqual({
    sets: 0,
    cases: 0,
    members: 0,
    proposals: 0,
    batches: 0,
    reviews: 0,
    audits: 0,
  });
});

it("serializes competing imports, leaves proposals unconfirmed, and preserves the original receipt after freeze", async () => {
  const dry = await importPackage(opts);
  const [one, two] = await Promise.all([1, 2].map(() => importPackage({ ...opts, apply: dry })));
  expect(one.mapping).toEqual(two.mapping);
  expect([one, two].filter((r) => r.replayed)).toHaveLength(1);
  expect(await counts()).toEqual({
    sets: 3,
    cases: 1,
    members: 3,
    proposals: 3,
    batches: 1,
    reviews: 0,
    audits: 1,
  });
  const {
    rows: [record],
  } = await owner.query("SELECT task_id,payload FROM web.evalops_case WHERE tenant_id=$1", [
    scope.tenantId,
  ]);
  expect(record.task_id).toBeNull();
  expect(record.payload).toMatchObject({
    schema_version: 3,
    dictionary_version: 2,
    gold: null,
    source_ref: { kind: "synthetic", external_id: "C080" },
  });
  expect(record.payload.source_ref).not.toHaveProperty("run_ids");
  expect(record.payload).not.toHaveProperty("actions");
  const changed = structuredClone(pkg);
  changed.cases[0].visible_input.question += " ?";
  const read = async () => JSON.stringify(changed);
  await expect(importPackage({ ...opts, read })).rejects.toThrow("导入修订");
  changed.package_revision++;
  await expect(importPackage({ ...opts, read })).rejects.toThrow("题源修订");
  changed.cases[0] = pkg.cases[0];
  const p = changed.members[0].proposal!;
  p.checks[0].status = "passed";
  const amend = await importPackage({ ...opts, read });
  expect(amend.added).toEqual({ sets: 0, cases: 0, members: 0, proposals: 1 });
  await importPackage({ ...opts, read, apply: amend });
  expect(await counts()).toMatchObject({
    cases: 1,
    members: 3,
    proposals: 4,
    batches: 2,
    reviews: 0,
  });
  await owner.query("UPDATE web.evalops_set SET status='frozen' WHERE tenant_id=$1", [
    scope.tenantId,
  ]);
  const replay = await importPackage({ ...opts, apply: dry });
  expect(replay.batch_id).toBe(one.batch_id);
  changed.package_revision++;
  await expect(importPackage({ ...opts, read })).rejects.toThrow("冻结");
});

it("compares normalized input in the context of identity and time, not the question alone", () => {
  const pair = structuredClone(pkg);
  const copy = "C080-alt";
  pair.cases.push({ ...pair.cases[0], external_id: copy });
  for (const m of pkg.members) pair.members.push({ ...structuredClone(m), external_id: copy });
  const env = pair.members.at(-1)!.environment;
  expect(() => parsePackage(JSON.stringify(pair))).toThrow("重复");
  env.scope_ref = "west";
  expect(parsePackage(JSON.stringify(pair)).cases).toHaveLength(2);
  env.scope_ref = pkg.members.at(-1)!.environment.scope_ref;
  env.as_of = "2025-11-25T09:00:00+08:00";
  expect(parsePackage(JSON.stringify(pair)).cases).toHaveLength(2);
  const unassigned = pair.members[0];
  unassigned.partition = "unassigned";
  for (const m of pair.members.slice(1)) {
    m.partition = "test";
    m.exposure = "clear";
  }
  expect(() => parsePackage(JSON.stringify(pair))).toThrow("曝光");
});

it("rejects distractors and cycles among ranked memory items", () => {
  const memory = structuredClone(pkg);
  const examples = JSON.parse(readFileSync(new URL("example-gold-expected.json", source), "utf8"));
  const payload = examples.find((x: { topic_id: string }) => x.topic_id === "C023").payload;
  const m = memory.members[1];
  memory.sets = [memory.sets[1]];
  memory.sets[0].invocation.method = "search_memory";
  memory.members = [m];
  m.environment.retrieval = { query: "会员留存", memory_types: ["analytical_heuristic"], k: 3 };
  m.proposal!.payload = payload;
  const x = payload.expected;
  expect(parsePackage(JSON.stringify(memory)).members).toHaveLength(1);
  const first = x.rank_before[0];
  x.rank_before.push({ higher: first.higher, lower: x.distractors[0] });
  expect(() => parsePackage(JSON.stringify(memory))).toThrow("相关记忆");
  x.rank_before.pop();
  x.rank_before.push({ higher: first.lower, lower: first.higher });
  expect(() => parsePackage(JSON.stringify(memory))).toThrow("成环");
});

async function api<T>(
  session: string,
  query: Record<string, string>,
  body?: SetCommand,
  status = 200,
): Promise<T> {
  const params = new URLSearchParams({ ...scope, ...query });
  const response = await handleWebRequest(
    new Request(origin + "/api/web/v1/evalops/sets?" + params, {
      method: body ? "POST" : "GET",
      headers: {
        cookie: sessionCookie(session, new Date(Date.now() + 60000).toISOString()).split(";")[0],
        origin,
        "content-type": "application/json",
        "x-csrf-token": csrfToken(session),
      },
      body: body ? JSON.stringify(body) : undefined,
    }),
  );
  const data = await response.json();
  expect(response.status, JSON.stringify(data.error)).toBe(status);
  expect(response.headers.get("cache-control")).toBe("private, no-store");
  return data;
}

it("shows the imported standard immediately and keeps changes, expert confirmation and frozen reload separate", async () => {
  const answer = structuredClone(pkg);
  answer.namespace = "review-tests";
  answer.sets = [answer.sets[2]];
  answer.sets[0].name = "答题复核";
  answer.members = [answer.members[2]];
  const input = { ...opts, read: async () => JSON.stringify(answer) };
  const receipt = await importPackage({ ...input, apply: await importPackage(input) });
  const setId = receipt.mapping!.sets[0].set_id,
    memberId = receipt.mapping!.members[0].membership_id;
  const detail = (session = reviewToken) => api<SetResponse>(session, { setId, memberId });
  let expectedRevision = 1;
  async function send(
    action: SetCommand["action"],
    fields: Partial<SetCommand> = {},
    status = 200,
  ) {
    const result = await api<SetResult>(
      reviewToken,
      {},
      {
        action,
        requestId: randomUUID(),
        version: 1,
        setId,
        memberId,
        expectedRevision,
        ...fields,
      },
      status,
    );
    if (status === 200) expectedRevision = result.revision;
    return result;
  }
  const before = await detail();
  expect(before.review?.submitted).toBe(false);
  const proposal = before.review!.proposal!;
  expect(proposal.payload).toEqual(answer.members[0].proposal?.payload);
  expect(before.review?.current).toBeUndefined();
  expect(before.review?.script).toHaveLength(1);
  expect(before.review?.canConfirm).toBe(false);
  const views: Record<string, string>[] = [{ setId }, { setId, view: "gold" }];
  for (const query of views) {
    const list = await api<SetResponse>(reviewToken, query);
    expect(list.detail?.members[0]).toMatchObject({
      status: "pending",
      goldSource: "proposal",
      goldRevision: 0,
      goldAnswer: expect.stringContaining("79510.35元"),
    });
    expect(list.review).toBeUndefined();
    expect(list.detail?.confirmed).toBe(0);
  }
  expect((await counts()).reviews).toBe(0);
  expect((await send("preflight")).blockers?.length).toBeGreaterThan(0);
  await send("confirm", { goldRevision: 0, proposalId: randomUUID(), note: "过期建议" }, 409);
  await send(
    "confirm",
    { goldRevision: 0, proposalId: proposal.proposalId, note: "无专家资格" },
    403,
  );
  expect((await counts()).reviews).toBe(0);
  expect((await detail()).review?.current).toBeUndefined();
  await send("annotate", { labels: {} });
  const { payload, evidenceRefs, proposalId } = proposal;
  await send("revise", {
    goldRevision: 0,
    proposalId,
    draft: { payload, evidenceRefs, reason: "核对时点及口径。" },
  });
  const other = (await detail(token)).review!;
  expect(other.proposal?.payload).toEqual(payload);
  expect(other.current?.payload).toEqual(payload);
  expect(other.independent).toBe("");
  expect((await api<SetResponse>(token, { setId })).detail?.members[0]).toMatchObject({
    goldSource: "revision",
    goldRevision: 1,
    status: "submitted",
  });
  await send("confirm", { goldRevision: 1, note: "缺少专家资格" }, 403);
  store(1, true);
  await send("confirm", { goldRevision: 1, note: "已核对独立核算结果。" });
  const checked = await send("preflight");
  expect(checked.blockers).toEqual([]);
  await send("publish", { digest: "0".repeat(64) }, 409);
  const firstRelease = await send("publish", { digest: checked.digest });
  expect(await send("publish", { digest: checked.digest })).toEqual(firstRelease);
  await send("publish", { digest: "0".repeat(64) }, 409);
  expect(
    (
      await owner.query("SELECT count(*)::int n FROM web.evalops_set_release WHERE set_id=$1", [
        setId,
      ])
    ).rows[0].n,
  ).toBe(1);
  const frozen = await detail();
  expect(frozen.detail).toMatchObject({ status: "frozen", confirmed: 1 });
  expect(frozen.detail!.members[0].confidence).toBe("Gold");
  expect(frozen.review!.current!.payload).toEqual(payload);
  expect(frozen.review!.readOnly).toBe(true);
  await send("next");
  const historical = await api<SetResponse>(reviewToken, { setId, memberId, version: "1" });
  expect(historical.detail?.status).toBe("frozen");
  expect(historical.review?.current?.payload).toEqual(payload);
  expect((await detail()).detail).toMatchObject({ version: 2, status: "draft" });
});

it("only records a proposal decision on explicit confirmation and invalidates it on changed input", async () => {
  const sample = structuredClone(pkg);
  sample.namespace = "accept-ai-tests";
  sample.sets = [sample.sets[0]];
  sample.sets[0].name = "直接复核分流";
  sample.members = [sample.members[0]];
  const input = { ...opts, read: async () => JSON.stringify(sample) };
  const receipt = await importPackage({ ...input, apply: await importPackage(input) });
  const setId = receipt.mapping!.sets[0].set_id;
  const { membership_id: memberId, proposal_id: proposalId } = receipt.mapping!.members[0];
  const list = async () => (await api<SetResponse>(token, { setId })).detail!;
  const question = async () => (await api<SetResponse>(reviewToken, { setId, memberId })).review!;
  const row = (await list()).members[0];
  expect(row.goldAnswer).toContain("经营指标快查（SC-01）");
  expect((await question()).proposal?.proposalId).toBe(proposalId);
  const command: SetCommand = {
    action: "confirm",
    requestId: randomUUID(),
    setId,
    memberId,
    version: 1,
    expectedRevision: 1,
    goldRevision: 0,
    proposalId: proposalId!,
    note: "采纳 AI 金标准",
  };
  const result = await api<SetResult>(reviewToken, {}, command);
  expect(await api<SetResult>(reviewToken, {}, command)).toEqual(result);
  const after = await question();
  expect(after.current?.payload).toEqual(sample.members[0].proposal?.payload);
  expect(after.independent).toBe("");
  expect((await list()).members[0]).toMatchObject({
    goldSource: "revision",
    status: "confirmed",
    goldRevision: 1,
    goldAnswer: row.goldAnswer,
  });
  const decisions = await owner.query(
    "SELECT action, independent_answer FROM web.evalops_gold_review WHERE set_id=$1 ORDER BY action",
    [setId],
  );
  expect(decisions.rows).toMatchObject([
    { action: "confirm" },
    { action: "submit", independent_answer: { kind: "proposal_review", proposal_id: proposalId } },
  ]);
  await api<SetResult>(
    reviewToken,
    {},
    {
      action: "annotate",
      requestId: randomUUID(),
      setId,
      memberId,
      version: 1,
      expectedRevision: result.revision,
      labels: { difficulty: "L2" },
    },
  );
  const reset = await list();
  expect(reset.confirmed).toBe(0);
  expect(reset.members[0].goldAnswer).toBeUndefined();
  expect((await question()).proposal).toBeUndefined();
});

it("imports manual and external contrast tasks across batches, dedupes by scope and cutoff and enforces the family split", async () => {
  const first = structuredClone(pkg);
  first.namespace = "contrast";
  first.cases[0].external_id = "prompt-a";
  first.cases[0].family_id = "contrast-family";
  first.cases[0].source_kind = "manual";
  first.cases[0].provenance = { material_refs: ["J-41-v1"], authoring_ref: "draft-a" };
  first.sets = [first.sets[0]];
  first.sets[0].name = "题面对照验证";
  first.members = [first.members[0]];
  const m = first.members[0];
  m.external_id = "prompt-a";
  delete m.proposal;
  const request = { ...opts, read: async () => JSON.stringify(first) };
  const initial = await importPackage(request);
  expect(initial.draft_coverage[0].strata.find((s) => s.label === m.stratum)).toMatchObject({
    target: 30,
    projected: 1,
    missing: 29,
  });
  await importPackage({ ...request, apply: initial });
  first.package_revision++;
  first.cases[0].source_kind = "import";
  first.cases[0].provenance = { material_refs: ["J-41-v1"], upstream_ref: "question-b" };
  first.cases[0].external_id = m.external_id = "prompt-b";
  await expect(importPackage(request)).rejects.toThrow("题面、身份和时点");
  m.environment.scope_ref = "east-retail-read-v1";
  m.partition = "test";
  m.exposure = "clear";
  await expect(importPackage(request)).rejects.toThrow("分组");
  m.partition = "validation";
  m.exposure = "exposed";
  const delta = await importPackage(request);
  expect(delta.added).toEqual({ cases: 1, members: 1, sets: 0, proposals: 0 });
  expect(delta.draft_coverage[0].strata.find((s) => s.label === m.stratum)).toMatchObject({
    target: 30,
    projected: 2,
    missing: 28,
  });
  const committed = await importPackage({ ...request, apply: delta });
  expect(committed.mapping!.sets[0].revision).toBe(2);
  const { rows } = await owner.query(
    "SELECT source_kind FROM web.evalops_case WHERE tenant_id=$1 AND namespace=$2 ORDER BY external_id",
    [scope.tenantId, first.namespace],
  );
  expect(rows.map((r) => r.source_kind)).toEqual(["manual", "import"]);
});

it("validates metric rows, periods and grouping dimensions without changing the imported source", async () => {
  const answer = structuredClone(pkg);
  answer.namespace = "metric-tests";
  answer.sets = [answer.sets[2]];
  answer.sets[0].name = "指标标注";
  answer.members = [answer.members[2]];
  const input = { ...opts, read: async () => JSON.stringify(answer) };
  const receipt = await importPackage({ ...input, apply: await importPackage(input) });
  const setId = receipt.mapping!.sets[0].set_id,
    memberId = receipt.mapping!.members[0].membership_id;
  let expectedRevision = 1;
  async function annotate(labels: Record<string, unknown>, status = 200) {
    const result = await api<SetResult>(
      reviewToken,
      {},
      {
        action: "annotate",
        requestId: randomUUID(),
        version: 1,
        setId,
        memberId,
        expectedRevision,
        labels,
      },
      status,
    );
    if (status === 200) expectedRevision = result.revision;
  }
  const row = {
    subject: "销售额",
    origin: "question",
    metric_exists: true,
    definition_count: 2,
    definition_exists: true,
    executable: true,
    ambiguous: true,
    conflict: true,
    conflict_sources: ["本轮", "前文"],
  };
  const metrics = {
    involves_metric: true,
    mentions_metric: true,
    metric_terms: ["销售额"],
    specifies_definition: false,
    metric_checks: [
      row,
      {
        ...row,
        subject: "支付额",
        origin: "context",
        definition_count: null,
        conflict: false,
        conflict_sources: [],
      },
    ],
  };
  await annotate({
    ...metrics,
    scene: "lookup",
    scenarios: ["lookup", "comparison"],
    period_given: true,
    scope_given: false,
    dimensions: ["门店", "渠道"],
  });
  await annotate({ scope_given: null, dimensions: null });
  for (const patch of [
    { metric_terms: [] },
    { mentions_metric: false },
    { metric_checks: [] },
    { involves_metric: false },
    { dimensions: ["渠道", "渠道"] },
    { period_given: 1 },
    { scope_given: "false" },
    { scene: "lookup", scenarios: ["comparison", "lookup"] },
    { observed: {} },
    { departments: [] },
  ])
    await annotate(patch, 422);
  for (const change of [
    { subject: " " },
    { origin: null },
    { origin: "model" },
    { definition_count: -1 },
    { definition_count: 1.5 },
    { definition_count: 0 },
    { definition_exists: false },
    { definition_count: 0, definition_exists: false, executable: true },
    { conflict_sources: [] },
    { conflict_sources: null },
    { untrusted: "unknown" },
  ])
    await annotate({ metric_checks: [{ ...row, ...change }] }, 422);
  const read = async () => (await api<SetResponse>(reviewToken, { setId })).detail!.members[0];
  expect((await read()).features).toMatchObject({
    ...metrics,
    period_given: true,
    scope_given: null,
    dimensions: null,
  });
  await annotate({
    metric_checks: [{ ...row, definition_count: 0, definition_exists: false, executable: false }],
  });
  await annotate({
    mentions_metric: false,
    metric_terms: [],
    metric_checks: [{ ...row, origin: "context", definition_count: 1 }],
  });
  await annotate({
    involves_metric: false,
    mentions_metric: null,
    metric_terms: [],
    metric_checks: [],
    specifies_definition: null,
  });
  expect((await read()).features).toMatchObject({ involves_metric: false, metric_checks: [] });
  const candidate = await owner.query(
    "SELECT payload->'features' AS features FROM web.evalops_case WHERE case_id=$1",
    [receipt.mapping!.cases[0].case_id],
  );
  expect(candidate.rows[0].features).toEqual(pkg.cases[0].features);
});

it("checks planned Web additions, derives the answer type and retains the task on copy", async () => {
  const setup = async (index: number) => {
    const part = structuredClone(pkg);
    part.namespace = "add-" + index;
    part.sets = [part.sets[index]];
    part.sets[0].name = "补题" + index;
    part.members = [part.members[index]];
    const input = { ...opts, read: async () => JSON.stringify(part) };
    return (await importPackage({ ...input, apply: await importPackage(input) })).mapping!;
  };
  const source = await setup(0);
  const target = await setup(2);
  const setId = target.sets[0].set_id;
  const caseId = source.cases[0].case_id;
  const { stratum, environment, script } = pkg.members[2];
  const task = { stratum, environment, script: script as Record<string, unknown>[] };
  const add = (fields: Partial<SetCommand>, status = 422) =>
    api<SetResult>(
      reviewToken,
      {},
      {
        action: "add",
        requestId: randomUUID(),
        setId,
        expectedRevision: 1,
        version: 1,
        caseIds: [caseId],
        partition: "validation",
        ...fields,
      },
      status,
    );
  await add({});
  await add({ ...task, stratum: "未知分层" });
  await add({ ...task, environment: { fixture_refs: [] } });
  await add({ ...task, environment: { ...environment, expected: "禁止带入" } });
  await add({ ...task, script: [{ when: "提问", action: "confirm", value: "错误" }] });
  await add({ ...task, environment: { fixture_refs: ["无权限引用"] } }, 409);
  const added = await add(task, 200);
  const copied = await api<SetResult>(
    reviewToken,
    {},
    {
      action: "copy",
      requestId: randomUUID(),
      setId,
      expectedRevision: added.revision,
      version: 1,
      meta: {
        name: "专项副本",
        description: "核对材料",
        tags: [],
        purposes: ["benchmark"],
        sampling_goal: "capability",
      },
    },
  );
  const result = await owner.query(
    "SELECT stratum,answer_type,environment,script FROM web.evalops_set_member WHERE tenant_id=$1 AND set_id=ANY($2::uuid[]) AND case_id=$3",
    [scope.tenantId, [setId, copied.setId], caseId],
  );
  expect(result.rows).toEqual(Array(2).fill({ ...task, answer_type: "evidence" }));
  expect(
    (
      await api<SetResult>(
        reviewToken,
        {},
        {
          action: "preflight",
          requestId: randomUUID(),
          setId,
          expectedRevision: added.revision,
          version: 1,
        },
      )
    ).blockers,
  ).toEqual(["C080 尚未确认预期", "C080 尚未确认预期"]);
});

it("uses settled Run v2 alongside offline v3 and rechecks availability before revealing the imported member", async () => {
  vi.stubEnv("COMPASS_AGENT_SERVICE_TOKEN", "fixture-service-token");
  const run_id = randomUUID();
  const sample = JSON.parse(
    JSON.stringify(classroomPreview("RUN-8375")).replaceAll("RUN-8375", run_id),
  );
  sample.source.source_ref.kind = "run";
  sample.existing_id = null;
  let available = true;
  vi.stubGlobal("fetch", async (url: URL) => {
    if (url.pathname === "/v1/evalops/availability")
      return Response.json({
        items: available ? [{ run_id, run_ids: [run_id], revision: "1" }] : [],
      });
    if (url.pathname === "/v1/evalops/runs/" + run_id) return Response.json(sample);
    return Response.json({}, { status: 404 });
  });
  try {
    const add = async () => {
      const r = await handleWebRequest(
        new Request(origin + "/api/web/v1/evalops/cases?" + new URLSearchParams(scope), {
          method: "POST",
          headers: {
            origin,
            cookie: sessionCookie(token, new Date(Date.now() + 60000).toISOString()).split(";")[0],
            "content-type": "application/json",
            "x-csrf-token": csrfToken(token),
          },
          body: JSON.stringify({
            kind: "run",
            run_id,
            revision: sample.source.source_ref.revision,
          }),
        }),
      );
      expect(r.status).toBe(200);
      return r.json();
    };
    const item = await add();
    expect((await add()).case_id).toBe(item.case_id);
    expect(item.record).toMatchObject({ schema_version: 2, gold: null });
    const part = structuredClone(pkg);
    part.namespace = "import-run-v2";
    part.sets = [part.sets[0]];
    part.sets[0].name = "运行增补";
    part.members = [part.members[0]];
    const input = { ...opts, read: async () => JSON.stringify(part) };
    const target = await importPackage({ ...input, apply: await importPackage(input) });
    const setId = target.mapping!.sets[0].set_id;
    await api<SetResult>(
      token,
      {},
      {
        action: "add",
        requestId: randomUUID(),
        version: 1,
        expectedRevision: 1,
        setId,
        caseIds: [item.case_id],
        partition: "validation",
        stratum: part.members[0].stratum,
        environment: part.members[0].environment,
        script: [],
      },
    );
    const read = async () => (await api<SetResponse>(token, { setId })).detail!;
    const linked = await read();
    expect(linked.members.map((m) => m.sourceKind).sort()).toEqual(["run", "synthetic"]);
    const m = linked.members.find((row) => row.sourceKind === "run")!;
    expect(m.question).toBe(sample.source.question);
    expect(m.features.history_turns).toBeNull();
    available = false;
    const filtered = await read();
    expect(filtered.unavailable).toBe(1);
    expect(filtered.members).toHaveLength(1);
    expect(filtered.members[0].sourceKind).toBe("synthetic");
    await api(token, { setId, memberId: m.memberId }, undefined, 404);
    await api(
      token,
      {},
      {
        action: "preflight",
        requestId: randomUUID(),
        version: 1,
        expectedRevision: linked.revision,
        setId,
      },
      409,
    );
  } finally {
    vi.unstubAllGlobals();
  }
});

it("keeps test questions and proposals out of lists, member reads, edits, candidates and preflight", async () => {
  store();
  const sample = structuredClone(pkg);
  const marker = "PrivateTestOnly";
  sample.namespace = "sealed-tests";
  sample.sets = [sample.sets[0]];
  sample.sets[0].name = "测试分组只读统计";
  sample.members = [sample.members[0]];
  sample.cases[0].family_id = "F-Holdout";
  sample.cases[0].external_id = sample.members[0].external_id = "H0001";
  sample.cases[0].visible_input.question = marker + " question";
  sample.cases[0].visible_input.history.push({ turn_id: marker, role: "assistant", text: marker });
  const turns = sample.cases[0].visible_input.history.filter((t) => t.role === "user").length;
  sample.members[0].partition = "test";
  sample.members[0].exposure = "clear";
  Object.assign(sample.members[0].proposal!.payload.expected, { reason: marker + " standard" });
  const input = { ...opts, read: async () => JSON.stringify(sample) };
  const receipt = await importPackage({ ...input, apply: await importPackage(input) });
  const setId = receipt.mapping!.sets[0].set_id;
  const { membership_id: memberId, proposal_id: proposalId } = receipt.mapping!.members[0];
  const caseId = receipt.mapping!.cases[0].case_id;
  const hidden = (data: unknown) => {
    for (const identifier of [marker, memberId, proposalId!, caseId, "H0001", "F-Holdout"])
      expect(JSON.stringify(data)).not.toContain(identifier);
  };
  for (const session of [token, reviewToken]) {
    const data = await api<SetResponse>(session, { setId, view: "gold" });
    expect(data.detail).toMatchObject({
      count: 1,
      validation: 0,
      test: 1,
      members: [],
      testDistribution: { confirmed: 0, pending: 1 },
    });
    expect(data.detail?.testDistribution?.buckets.difficulty[0][1]).toBe(1);
    expect(data.detail?.testDistribution?.buckets.history_turns).toEqual([[turns + " 轮", 1]]);
    hidden(data);
    hidden(await api(session, { setId, memberId }, undefined, 404));
    hidden(await api(session, { candidates: "offline" }));
  }
  const command = { requestId: randomUUID(), setId, expectedRevision: 1, version: 1 };
  hidden(
    await api(
      token,
      {},
      { ...command, action: "partition", partition: "validation", memberIds: [memberId] },
      404,
    ),
  );
  hidden(
    await api(
      token,
      {},
      {
        ...command,
        action: "confirm",
        memberId,
        goldRevision: 0,
        proposalId: proposalId!,
        note: "禁止复核",
      },
      404,
    ),
  );
  const report = await api<SetResult>(token, {}, { ...command, action: "preflight" });
  expect(report.blockers).toHaveLength(1);
  expect(report.blockers![0]).toContain("测试集");
  hidden(report);
});

it("verifies sealed references without returning their text to a review drawer", () => {
  const ref = "test-only-reference";
  store();
  const registry = JSON.parse(readFileSync(materials, "utf8"));
  registry.materials.push({ ref, text: "仅用于离线校验", testOnly: true });
  writeFileSync(materials, JSON.stringify(registry));
  try {
    expect(verifyMaterials(scope, user, [ref])).toMatch(/^[0-9a-f]{64}$/);
    expect(() => readMaterials(scope, user, [ref])).toThrow("仅供内部校验");
  } finally {
    store();
  }
});
