import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { connectManaged, hash } from "./db-common.mjs";

// 第 22 课零售教学语义包目录（v1 初装草稿、v2 稳定定义发布、v3 销售额词条修订）
const SEED_DIR = new URL("../db/main/seeds/retail-v1/", import.meta.url);
const LOCK_KEY = 995022;

/** 基于 SHA-256 生成确定性 UUID（用于种子资产、作用域、版本与候选绑定的可复现幂等标识）。 */
export function deterministicUuid(key) {
  const bytes = createHash("sha256").update(`compass:l22:semantic:${key}`).digest();
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = bytes.toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`;
}

/** 别名规范化：去除多余空白与常见标点、统一小写，确保中英文精确检索一致。 */
export function normalizeAlias(text) {
  return String(text)
    .trim()
    .toLowerCase()
    .replace(/[\s_/\-·•.,，。：:（）()【】[\]]+/g, "");
}

/** 计算稳定 JSON 内容哈希，供版本不可变校验与清单摘要使用。 */
function canonicalHash(value) {
  return hash(Buffer.from(JSON.stringify(value), "utf8"));
}

/** 构建统一参数 Schema 与结果 Schema（对应 8 份参数化可信 SQL 模板）。 */
function buildParamSchema(metric) {
  return {
    type: "object",
    required: ["start", "end", "as_of"],
    additionalProperties: false,
    properties: {
      start: { type: "string", format: "date" },
      end: { type: "string", format: "date" },
      as_of: { type: "string", format: "date-time" },
      timezone: { type: "string", default: metric.definition.timezone || "Asia/Shanghai" },
      group_by: {
        type: "string",
        enum: metric.definition.allowedDimensions || ["total"],
        default: "total",
      },
      filters: {
        type: "object",
        additionalProperties: false,
        properties: Object.fromEntries(
          (metric.definition.allowedFilters || []).map((key) => [
            key,
            {
              oneOf: [
                { type: "integer" },
                { type: "array", items: { type: "integer" }, minItems: 1, maxItems: 100 },
              ],
            },
          ]),
        ),
      },
    },
  };
}

function buildResultSchema(metric) {
  return {
    type: "object",
    required: [
      "group_key",
      "group_label",
      "value",
      "status",
      "unit",
      "period_start",
      "period_end",
      "timezone",
      "as_of",
      "data_release",
      "meta",
    ],
    properties: {
      group_key: { type: "string" },
      group_label: { type: "string" },
      value: { type: ["string", "number", "null"] },
      status: { type: "string" },
      unit: { type: "string", const: metric.unit },
      period_start: { type: "string" },
      period_end: { type: "string" },
      timezone: { type: "string" },
      as_of: { type: "string" },
      data_release: { type: "string" },
      meta: { type: "object" },
    },
  };
}

/** 读取完整零售教学资产定义与 SQL 模板，供发布器与集成测试共用。 */
export async function loadDefinitions() {
  const [editionRaw, entitiesRaw, termsRaw, metricsRaw] = await Promise.all([
    readFile(new URL("edition.json", SEED_DIR), "utf8"),
    readFile(new URL("entities.json", SEED_DIR), "utf8"),
    readFile(new URL("terms.json", SEED_DIR), "utf8"),
    readFile(new URL("metrics.json", SEED_DIR), "utf8"),
  ]);
  const edition = JSON.parse(editionRaw);
  const entities = JSON.parse(entitiesRaw);
  const terms = JSON.parse(termsRaw);
  const metrics = JSON.parse(metricsRaw);

  const queries = {};
  for (const metric of metrics) {
    if (metric.queryFile) {
      const sqlBody = await readFile(new URL(`queries/${metric.queryFile}`, SEED_DIR), "utf8");
      queries[metric.code] = {
        file: metric.queryFile,
        sqlBody,
        targetHash: hash(Buffer.from(sqlBody, "utf8")),
      };
    }
  }
  const packageHash = canonicalHash({ edition, entities, terms, metrics, queries });
  return { edition, entities, terms, metrics, queries, packageHash };
}

/** 计算教学作用域集合与快速索引（平台 + 2 租户 + 2 工作区 + 6 部门 + 1 个人分析师）。 */
function buildScopeCatalog(edition) {
  const scopes = [];
  const byKey = new Map();
  const add = (key, record) => {
    const scopeId = deterministicUuid(`scope:${key}`);
    const item = { key, scopeId, ...record };
    scopes.push(item);
    byKey.set(key, item);
  };

  add("platform", {
    kind: "platform",
    tenantId: null,
    workspaceId: null,
    departmentKey: null,
    ownerUserId: null,
    displayName: "平台全局",
  });

  for (const t of edition.tenants) {
    add(`tenant:${t.key}`, {
      kind: "tenant",
      tenantId: t.tenantId,
      workspaceId: null,
      departmentKey: null,
      ownerUserId: null,
      displayName: `${t.tenantName}（租户公共）`,
    });
    add(`workspace:${t.key}`, {
      kind: "workspace",
      tenantId: t.tenantId,
      workspaceId: t.workspaceId,
      departmentKey: null,
      ownerUserId: null,
      displayName: `${t.tenantName} / ${t.workspaceName}`,
    });
    for (const dept of t.departments) {
      add(`dept:${t.key}:${dept.key}`, {
        kind: "department",
        tenantId: t.tenantId,
        workspaceId: null,
        departmentKey: dept.key,
        ownerUserId: null,
        displayName: `${t.tenantName} · ${dept.displayName}`,
      });
    }
    if (t.analystUserId) {
      add(`personal:${t.key}:analyst`, {
        kind: "personal",
        tenantId: t.tenantId,
        workspaceId: null,
        departmentKey: null,
        ownerUserId: t.analystUserId,
        displayName: `${t.tenantName} · 经营分析师（个人）`,
      });
    }
  }
  return { scopes, byKey };
}

/** 解析逻辑作用域表达式（platform / tenant / department:<dept> / personal）到具体 scopeId。 */
function resolveScopeId(byKey, tenantKey, scopeType) {
  if (scopeType === "platform") return byKey.get("platform").scopeId;
  if (scopeType === "tenant") return byKey.get(`tenant:${tenantKey}`).scopeId;
  if (scopeType === "personal") return byKey.get(`personal:${tenantKey}:analyst`)?.scopeId ?? null;
  if (scopeType.startsWith("department:")) {
    const dept = scopeType.slice("department:".length);
    return byKey.get(`dept:${tenantKey}:${dept}`)?.scopeId ?? null;
  }
  throw new Error(`Unsupported scopeType: ${scopeType}`);
}

/** 构造教学资产展开清单（平台资产 1 份，租户/部门资产为 101/102 分别实例化，个人示例仅 101）。 */
function expandAssets(defs, byKey) {
  const items = [];
  const assetIdByLookup = new Map();

  // 1. 实体：101 与 102 各自拥有独立的实体定义实例
  for (const t of defs.edition.tenants) {
    const tenantScopeId = byKey.get(`tenant:${t.key}`).scopeId;
    for (const ent of defs.entities) {
      const assetId = deterministicUuid(`asset:${t.key}:entity:${ent.code}`);
      const record = {
        partitionKey: `tenant:${t.key}`,
        tenantKey: t.key,
        assetId,
        ownerScopeId: tenantScopeId,
        usageScopeId: tenantScopeId,
        kind: "entity",
        code: ent.code,
        domain: ent.domain,
        name: ent.name,
        summary: ent.summary,
        unit: "",
        responsibleRef: "数据架构负责人",
        sourceLocation: `entities.json#${ent.code}`,
        definition: {
          table: ent.table,
          grain: ent.grain,
          primaryKey: ent.primaryKey,
          businessTime: ent.businessTime,
          visibleTime: ent.visibleTime,
          fields: ent.fields,
          joins: ent.joins,
        },
        aliases: [
          { text: ent.name, kind: "preferred" },
          { text: ent.code.replace(/^entity\./, ""), kind: "synonym" },
        ],
        joins: ent.joins,
      };
      items.push(record);
      assetIdByLookup.set(`${t.key}:entity:${ent.code}`, assetId);
    }
  }

  // 2. 指标：平台指标 1 份，个人指标仅 101，租户/部门指标 101 & 102 独立实例化
  for (const m of defs.metrics) {
    if (m.ownerScopeType === "platform") {
      const platformScopeId = byKey.get("platform").scopeId;
      const assetId = deterministicUuid(`asset:platform:metric:${m.code}`);
      items.push({
        partitionKey: "platform",
        tenantKey: null,
        assetId,
        ownerScopeId: platformScopeId,
        usageScopeId: platformScopeId,
        kind: "metric",
        code: m.code,
        domain: m.domain,
        name: m.name,
        summary: m.summary,
        unit: m.unit,
        responsibleRef: m.responsibleRef,
        sourceLocation: `metrics.json#${m.code}`,
        definition: { ...m.definition, displayUnit: m.displayUnit },
        aliases: m.aliases.map((text, idx) => ({ text, kind: idx === 0 ? "preferred" : "synonym" })),
        derivedFrom: m.derivedFrom,
        queryFile: m.queryFile,
        bindTenants: m.bindTenants,
        accessRequirements: m.accessRequirements,
        metricSpec: m,
      });
      assetIdByLookup.set(`platform:metric:${m.code}`, assetId);
      for (const t of defs.edition.tenants) {
        assetIdByLookup.set(`${t.key}:metric:${m.code}`, assetId);
      }
      continue;
    }

    for (const t of defs.edition.tenants) {
      if (m.ownerScopeType === "personal" && !t.analystUserId) continue;
      const ownerScopeId = resolveScopeId(byKey, t.key, m.ownerScopeType);
      const usageScopeId = resolveScopeId(byKey, t.key, m.usageScopeType);
      if (!ownerScopeId || !usageScopeId) continue;
      const assetId = deterministicUuid(`asset:${t.key}:metric:${m.code}`);
      items.push({
        partitionKey: `tenant:${t.key}`,
        tenantKey: t.key,
        assetId,
        ownerScopeId,
        usageScopeId,
        kind: "metric",
        code: m.code,
        domain: m.domain,
        name: m.name,
        summary: m.summary,
        unit: m.unit,
        responsibleRef: m.responsibleRef,
        sourceLocation: `metrics.json#${m.code}`,
        definition: { ...m.definition, displayUnit: m.displayUnit },
        aliases: m.aliases.map((text, idx) => ({ text, kind: idx === 0 ? "preferred" : "synonym" })),
        derivedFrom: m.derivedFrom,
        queryFile: m.queryFile,
        bindTenants: (m.bindTenants || []).filter((k) => k === t.key),
        accessRequirements: m.accessRequirements,
        metricSpec: m,
      });
      assetIdByLookup.set(`${t.key}:metric:${m.code}`, assetId);
    }
  }

  // 3. 术语：平台术语 1 份，租户/部门术语 101 & 102 分别实例化
  for (const term of defs.terms) {
    if (term.scopeType === "platform") {
      const platformScopeId = byKey.get("platform").scopeId;
      const assetId = deterministicUuid(`asset:platform:term:${term.code}`);
      items.push({
        partitionKey: "platform",
        tenantKey: null,
        assetId,
        ownerScopeId: platformScopeId,
        usageScopeId: platformScopeId,
        kind: "term",
        code: term.code,
        domain: term.domain,
        name: term.name,
        summary: term.summary,
        summaryV3: term.summaryV3 || null,
        unit: "",
        responsibleRef: "平台语义维护者",
        sourceLocation: `terms.json#${term.code}`,
        definition: {
          examples: term.examples,
          antiExamples: term.antiExamples,
          denotesCodes: term.denotes,
        },
        aliases: term.aliases,
        denotes: term.denotes,
      });
      assetIdByLookup.set(`platform:term:${term.code}`, assetId);
      continue;
    }

    for (const t of defs.edition.tenants) {
      const scopeId = resolveScopeId(byKey, t.key, term.scopeType);
      const assetId = deterministicUuid(`asset:${t.key}:term:${term.code}`);
      items.push({
        partitionKey: `tenant:${t.key}`,
        tenantKey: t.key,
        assetId,
        ownerScopeId: scopeId,
        usageScopeId: scopeId,
        kind: "term",
        code: term.code,
        domain: term.domain,
        name: term.name,
        summary: term.summary,
        summaryV3: term.summaryV3 || null,
        unit: "",
        responsibleRef: `${t.tenantName}语义维护者`,
        sourceLocation: `terms.json#${term.code}`,
        definition: {
          examples: term.examples,
          antiExamples: term.antiExamples,
          denotesCodes: term.denotes,
        },
        aliases: term.aliases,
        denotes: term.denotes,
      });
      assetIdByLookup.set(`${t.key}:term:${term.code}`, assetId);
    }
  }

  return { items, assetIdByLookup };
}

/** 写入指定版本关联的别名、关系边与候选绑定（不激活绑定，保持 candidate 状态）。 */
async function insertVersionDetails(client, item, versionId, versionTag, defs, assetIdByLookup) {
  const adminUserId = defs.edition.platformAdminUserId;

  // 1. 名称与别名索引
  const seenAliases = new Set();
  for (const al of item.aliases || []) {
    const normalized = normalizeAlias(al.text);
    if (!normalized || seenAliases.has(normalized)) continue;
    seenAliases.add(normalized);
    await client.query(
      `INSERT INTO web.semantic_aliases
        (alias_id, source_version_id, target_asset_id, scope_id, language, alias_text, normalized_text, alias_kind)
       VALUES ($1,$2,$3,$4,'zh-CN',$5,$6,$7)
       ON CONFLICT DO NOTHING`,
      [
        deterministicUuid(`alias:${versionId}:${normalized}`),
        versionId,
        item.assetId,
        item.usageScopeId,
        al.text,
        normalized,
        al.kind || "synonym",
      ],
    );
  }

  // 2. 实体关联（entity_join）
  if (item.kind === "entity" && item.tenantKey) {
    for (const join of item.joins || []) {
      const targetId = assetIdByLookup.get(`${item.tenantKey}:entity:${join.target}`);
      if (!targetId) continue;
      await client.query(
        `INSERT INTO web.semantic_relations
          (relation_id, source_version_id, target_asset_id, scope_id, relation_role, rules)
         VALUES ($1,$2,$3,$4,'entity_join',$5::jsonb)
         ON CONFLICT DO NOTHING`,
        [
          deterministicUuid(`rel:${versionId}:join:${join.target}`),
          versionId,
          targetId,
          item.usageScopeId,
          JSON.stringify(join),
        ],
      );
    }
  }

  // 3. 术语指向（denotes）
  if (item.kind === "term") {
    for (const metricCode of item.denotes || []) {
      const targetId = item.tenantKey
        ? assetIdByLookup.get(`${item.tenantKey}:metric:${metricCode}`)
        : assetIdByLookup.get(`platform:metric:${metricCode}`);
      if (!targetId) continue;
      await client.query(
        `INSERT INTO web.semantic_relations
          (relation_id, source_version_id, target_asset_id, scope_id, relation_role, rules)
         VALUES ($1,$2,$3,$4,'denotes',$5::jsonb)
         ON CONFLICT DO NOTHING`,
        [
          deterministicUuid(`rel:${versionId}:denotes:${metricCode}`),
          versionId,
          targetId,
          item.usageScopeId,
          JSON.stringify({ metricCode }),
        ],
      );
    }
  }

  // 4. 指标来源实体（derived_from）与候选执行绑定（candidate，0 自动生效）
  let bindingsCreated = 0;
  if (item.kind === "metric") {
    const entityTenantKey = item.tenantKey || defs.edition.tenants[0].key;
    for (const entityCode of item.derivedFrom || []) {
      const targetId = assetIdByLookup.get(`${entityTenantKey}:entity:${entityCode}`);
      if (!targetId) continue;
      await client.query(
        `INSERT INTO web.semantic_relations
          (relation_id, source_version_id, target_asset_id, scope_id, relation_role, rules)
         VALUES ($1,$2,$3,$4,'derived_from',$5::jsonb)
         ON CONFLICT DO NOTHING`,
        [
          deterministicUuid(`rel:${versionId}:derived:${entityCode}`),
          versionId,
          targetId,
          item.usageScopeId,
          JSON.stringify({ entityCode }),
        ],
      );
    }

    if (item.queryFile && defs.queries[item.code]) {
      const queryInfo = defs.queries[item.code];
      const paramSchema = buildParamSchema(item.metricSpec);
      const resultSchema = buildResultSchema(item.metricSpec);
      for (const bindTenantKey of item.bindTenants || []) {
        const tenantInfo = defs.edition.tenants.find((x) => x.key === bindTenantKey);
        if (!tenantInfo) continue;
        const bindingId = deterministicUuid(`binding:${versionTag}:${bindTenantKey}:${item.code}`);
        await client.query(
          `INSERT INTO web.execution_bindings
            (binding_id, version_id, tenant_id, workspace_id, mode, connection_id, source_locator,
             sql_body, target_hash, param_schema, result_schema, access_requirements, status, created_by)
           VALUES ($1,$2,$3,$4,'trusted_sql',NULL,$5,$6,$7,$8::jsonb,$9::jsonb,$10::jsonb,'candidate',$11)
           ON CONFLICT (binding_id) DO NOTHING`,
          [
            bindingId,
            versionId,
            tenantInfo.tenantId,
            tenantInfo.workspaceId,
            `${defs.edition.packageLocator}:${queryInfo.file}`,
            queryInfo.sqlBody,
            queryInfo.targetHash,
            JSON.stringify(paramSchema),
            JSON.stringify(resultSchema),
            JSON.stringify({
              ...item.accessRequirements,
              retailTenantId: tenantInfo.retailTenantId,
              datasetRelease: defs.edition.datasetRelease,
              defaultSchema: defs.edition.defaultSchema,
            }),
            adminUserId,
          ],
        );
        bindingsCreated += 1;
      }
    }
  }
  return bindingsCreated;
}

/** 校验教学用户与租户已存在（须先运行 --fixture teaching）。 */
async function requireTeachingUsers(client, edition) {
  const { rows } = await client.query("SELECT id FROM web.app_user WHERE id = $1", [
    edition.platformAdminUserId,
  ]);
  if (!rows.length) {
    throw new Error("Teaching fixture must be seeded before installing retail semantics.");
  }
}

/**
 * 安装第 22 课零售教学语义包 v1：
 * 写入作用域、成员关系、职责授权、v1 来源、全部实体/术语/指标 v1 草稿及 14 份 candidate 候选绑定。
 */
export async function installRetailSemanticsV1(url) {
  const defs = await loadDefinitions();
  const { scopes, byKey } = buildScopeCatalog(defs.edition);
  const { items, assetIdByLookup } = expandAssets(defs, byKey);
  const platformScopeId = byKey.get("platform").scopeId;
  const adminUserId = defs.edition.platformAdminUserId;

  const client = await connectManaged(url);
  try {
    await client.query("BEGIN");
    await client.query("SELECT pg_advisory_xact_lock($1::bigint)", [LOCK_KEY]);
    await requireTeachingUsers(client, defs.edition);

    const v1SourceId = deterministicUuid("source:retail-semantics:v1");
    const existing = await client.query(
      "SELECT content_hash FROM web.semantic_source WHERE source_id = $1",
      [v1SourceId],
    );
    if (existing.rows.length) {
      if (existing.rows[0].content_hash !== defs.packageHash) {
        throw new Error("Existing retail-semantics v1 source checksum mismatch.");
      }
      await client.query("COMMIT");
      return { status: "already_installed", version: "1", assets: items.length };
    }

    // 1. 写入作用域、默认成员归属及职责授权
    for (const sc of scopes) {
      await client.query(
        `INSERT INTO web.semantic_scopes
          (scope_id, kind, tenant_id, workspace_id, department_key, owner_user_id, display_name)
         VALUES ($1,$2,$3,$4,$5,$6,$7)
         ON CONFLICT (scope_id) DO NOTHING`,
        [
          sc.scopeId,
          sc.kind,
          sc.tenantId,
          sc.workspaceId,
          sc.departmentKey,
          sc.ownerUserId,
          sc.displayName,
        ],
      );
    }

    // 平台管理员获得平台级全部语义治理职责；租户管理员获得本租户及各部门职责；101 分析师归属销售部并拥有个人维护权
    for (const duty of ["maintain", "share", "approve_business", "approve_data", "publish"]) {
      await client.query(
        `INSERT INTO web.semantic_scope_grants (grant_id, scope_id, user_id, duty, active, granted_by)
         VALUES ($1,$2,$3,$4,true,$3)
         ON CONFLICT (scope_id, user_id, duty) DO NOTHING`,
        [deterministicUuid(`grant:platform:${duty}`), platformScopeId, adminUserId, duty],
      );
    }
    for (const t of defs.edition.tenants) {
      const tenantScopeId = byKey.get(`tenant:${t.key}`).scopeId;
      for (const duty of ["maintain", "share", "approve_business", "approve_data", "publish"]) {
        await client.query(
          `INSERT INTO web.semantic_scope_grants (grant_id, scope_id, user_id, duty, active, granted_by)
           VALUES ($1,$2,$3,$4,true,$5)
           ON CONFLICT (scope_id, user_id, duty) DO NOTHING`,
          [
            deterministicUuid(`grant:${t.key}:admin:${duty}`),
            tenantScopeId,
            t.adminUserId,
            duty,
            adminUserId,
          ],
        );
      }
      for (const dept of t.departments) {
        const deptScopeId = byKey.get(`dept:${t.key}:${dept.key}`).scopeId;
        await client.query(
          `INSERT INTO web.semantic_scope_memberships (scope_id, user_id, status, assigned_by)
           VALUES ($1,$2,'active',$3)
           ON CONFLICT (scope_id, user_id) DO NOTHING`,
          [deptScopeId, t.adminUserId, adminUserId],
        );
        for (const duty of ["maintain", "share", "approve_business", "approve_data", "publish"]) {
          await client.query(
            `INSERT INTO web.semantic_scope_grants (grant_id, scope_id, user_id, duty, active, granted_by)
             VALUES ($1,$2,$3,$4,true,$5)
             ON CONFLICT (scope_id, user_id, duty) DO NOTHING`,
            [
              deterministicUuid(`grant:${t.key}:${dept.key}:admin:${duty}`),
              deptScopeId,
              t.adminUserId,
              duty,
              adminUserId,
            ],
          );
        }
      }
      if (t.analystUserId) {
        const salesScopeId = byKey.get(`dept:${t.key}:sales`).scopeId;
        const personalScopeId = byKey.get(`personal:${t.key}:analyst`).scopeId;
        await client.query(
          `INSERT INTO web.semantic_scope_memberships (scope_id, user_id, status, assigned_by)
           VALUES ($1,$2,'active',$3)
           ON CONFLICT (scope_id, user_id) DO NOTHING`,
          [salesScopeId, t.analystUserId, t.adminUserId],
        );
        await client.query(
          `INSERT INTO web.semantic_scope_memberships (scope_id, user_id, status, assigned_by)
           VALUES ($1,$2,'active',$3)
           ON CONFLICT (scope_id, user_id) DO NOTHING`,
          [personalScopeId, t.analystUserId, t.adminUserId],
        );
        for (const duty of ["maintain", "share"]) {
          await client.query(
            `INSERT INTO web.semantic_scope_grants (grant_id, scope_id, user_id, duty, active, granted_by)
             VALUES ($1,$2,$3,$4,true,$5)
             ON CONFLICT (scope_id, user_id, duty) DO NOTHING`,
            [
              deterministicUuid(`grant:${t.key}:analyst:personal:${duty}`),
              personalScopeId,
              t.analystUserId,
              duty,
              t.adminUserId,
            ],
          );
        }
      }
    }

    // 2. 登记 v1 来源快照
    await client.query(
      `INSERT INTO web.semantic_source
        (source_id, owner_scope_id, source_kind, locator, source_version, content_hash, title, excerpt, responsible_ref, status, created_by)
       VALUES ($1,$2,'seed_package',$3,'1',$4,'Compass Retail 教学语义包 v1（草稿基线）',$5::jsonb,'平台语义维护者','active',$6)`,
      [
        v1SourceId,
        platformScopeId,
        defs.edition.packageLocator,
        defs.packageHash,
        JSON.stringify({
          datasetRelease: defs.edition.datasetRelease,
          entities: defs.entities.length,
          terms: defs.terms.length,
          metrics: defs.metrics.length,
        }),
        adminUserId,
      ],
    );

    // 3. 第一趟先写入全部资产身份与 v1 草稿版本，保证关系边外键 target_asset_id 均已落库
    const v1Entries = [];
    for (const item of items) {
      const versionId = deterministicUuid(`version:v1:${item.assetId}`);
      const contentHash = canonicalHash({
        kind: item.kind,
        code: item.code,
        name: item.name,
        summary: item.summary,
        unit: item.unit,
        definition: item.definition,
      });
      await client.query(
        `INSERT INTO web.semantic_assets
          (asset_id, owner_scope_id, kind, code, domain, lifecycle, open_draft_id, created_by)
         VALUES ($1,$2,$3,$4,$5,'draft',$6,$7)
         ON CONFLICT (asset_id) DO NOTHING`,
        [
          item.assetId,
          item.ownerScopeId,
          item.kind,
          item.code,
          item.domain,
          versionId,
          adminUserId,
        ],
      );
      await client.query(
        `INSERT INTO web.semantic_versions
          (version_id, asset_id, version_no, parent_version_id, draft_id, usage_scope_id, source_id,
           source_location, name, summary, unit, responsible_ref, definition, content_hash, status, edited_by)
         VALUES ($1,$2,1,NULL,$1,$3,$4,$5,$6,$7,$8,$9,$10::jsonb,$11,'draft',$12)
         ON CONFLICT (version_id) DO NOTHING`,
        [
          versionId,
          item.assetId,
          item.usageScopeId,
          v1SourceId,
          item.sourceLocation,
          item.name,
          item.summary,
          item.unit,
          item.responsibleRef,
          JSON.stringify(item.definition),
          contentHash,
          adminUserId,
        ],
      );
      v1Entries.push({ item, versionId });
    }

    // 第二趟补齐全部别名、实体关联/术语指向/指标来源关系边与候选绑定
    let candidateBindings = 0;
    for (const { item, versionId } of v1Entries) {
      candidateBindings += await insertVersionDetails(
        client,
        item,
        versionId,
        "v1",
        defs,
        assetIdByLookup,
      );
    }

    await client.query("COMMIT");
    return {
      status: "installed",
      version: "1",
      assets: items.length,
      candidateBindings,
      activeBindings: 0,
    };
  } catch (error) {
    await client.query("ROLLBACK").catch(() => {});
    throw error;
  } finally {
    await client.end();
  }
}

/** 将一批资产版本合入指定分区稳定清单，并推进 semantic_release_head 单调代次。 */
async function publishPartitionManifest(client, partitionScopeId, updatesByAssetId, note, actorUserId) {
  await client.query(
    `INSERT INTO web.semantic_release_head (partition_scope_id, generation)
     VALUES ($1, 0) ON CONFLICT (partition_scope_id) DO NOTHING`,
    [partitionScopeId],
  );
  const headRes = await client.query(
    `SELECT stable_release_id, canary_release_id, generation
     FROM web.semantic_release_head
     WHERE partition_scope_id = $1 FOR UPDATE`,
    [partitionScopeId],
  );
  const head = headRes.rows[0];
  if (head.canary_release_id) {
    throw new Error("Cannot run package release while a canary release is active on this partition.");
  }

  let baseAssets = {};
  if (head.stable_release_id) {
    const prev = await client.query("SELECT manifest FROM web.semantic_release WHERE release_id = $1", [
      head.stable_release_id,
    ]);
    baseAssets = { ...(prev.rows[0]?.manifest?.assets || {}) };
  }

  for (const [assetId, entry] of Object.entries(updatesByAssetId)) {
    const existingEntry = baseAssets[assetId];
    baseAssets[assetId] = {
      ...entry,
      // 保留该资产既有工作区已批准的本地绑定（首次随包发布为 null，0 自动生效）
      bindings: existingEntry?.bindings || {},
    };
  }

  const nextGeneration = Number(head.generation) + 1;
  const manifest = { schemaVersion: 1, assets: baseAssets };
  const manifestHash = canonicalHash(manifest);
  const releaseId = deterministicUuid(`release:${partitionScopeId}:gen:${nextGeneration}:${manifestHash}`);

  await client.query(
    `INSERT INTO web.semantic_release
      (release_id, partition_scope_id, generation, channel, parent_release_id, manifest, manifest_hash, audience, note, published_by)
     VALUES ($1,$2,$3,'stable',$4,$5::jsonb,$6,'{"kind":"all"}'::jsonb,$7,$8)`,
    [
      releaseId,
      partitionScopeId,
      nextGeneration,
      head.stable_release_id,
      JSON.stringify(manifest),
      manifestHash,
      note,
      actorUserId,
    ],
  );
  await client.query(
    `UPDATE web.semantic_release_head
     SET stable_release_id = $2, generation = $3, updated_at = now()
     WHERE partition_scope_id = $1`,
    [partitionScopeId, releaseId, nextGeneration],
  );
  return { releaseId, generation: nextGeneration, manifestHash, assetCount: Object.keys(baseAssets).length };
}

/**
 * 发布第 22 课零售教学语义包 v2：
 * 核验 v1 存在且无灰度冲突，生成不可变 v2 定义版本、复制别名/关系/候选绑定（0 自动生效），
 * 并原子合入平台、101、102 三个分区的稳定发布清单。
 */
export async function publishRetailSemanticsV2(url) {
  const defs = await loadDefinitions();
  const { byKey } = buildScopeCatalog(defs.edition);
  const { items, assetIdByLookup } = expandAssets(defs, byKey);
  const platformScopeId = byKey.get("platform").scopeId;
  const adminUserId = defs.edition.platformAdminUserId;

  const client = await connectManaged(url);
  try {
    await client.query("BEGIN");
    await client.query("SELECT pg_advisory_xact_lock($1::bigint)", [LOCK_KEY]);
    await requireTeachingUsers(client, defs.edition);

    const v1SourceId = deterministicUuid("source:retail-semantics:v1");
    const v1Row = await client.query("SELECT content_hash FROM web.semantic_source WHERE source_id = $1", [
      v1SourceId,
    ]);
    if (!v1Row.rows.length) {
      throw new Error("retail-semantics v1 must be installed before publishing v2.");
    }

    const v2SourceId = deterministicUuid("source:retail-semantics:v2");
    const existingV2 = await client.query(
      "SELECT content_hash FROM web.semantic_source WHERE source_id = $1",
      [v2SourceId],
    );
    if (existingV2.rows.length) {
      if (existingV2.rows[0].content_hash !== defs.packageHash) {
        throw new Error("Existing retail-semantics v2 source checksum mismatch.");
      }
      await client.query("COMMIT");
      return { status: "already_installed", version: "2", assets: items.length };
    }

    await client.query(
      `INSERT INTO web.semantic_source
        (source_id, owner_scope_id, source_kind, locator, source_version, content_hash, title, excerpt, responsible_ref, status, created_by)
       VALUES ($1,$2,'seed_package',$3,'2',$4,'Compass Retail 教学语义包 v2（稳定定义发布）',$5::jsonb,'平台语义维护者','active',$6)`,
      [
        v2SourceId,
        platformScopeId,
        defs.edition.packageLocator,
        defs.packageHash,
        JSON.stringify({ datasetRelease: defs.edition.datasetRelease, assets: items.length }),
        adminUserId,
      ],
    );

    const partitionUpdates = new Map();
    let candidateBindings = 0;

    for (const item of items) {
      const v1VersionId = deterministicUuid(`version:v1:${item.assetId}`);
      const v2VersionId = deterministicUuid(`version:v2:${item.assetId}`);
      const contentHash = canonicalHash({
        release: 2,
        kind: item.kind,
        code: item.code,
        name: item.name,
        summary: item.summary,
        unit: item.unit,
        definition: item.definition,
      });

      // 确认 v1 版本存在且尚未出现并发推进
      const latest = await client.query(
        "SELECT version_id, version_no, status FROM web.semantic_versions WHERE asset_id = $1 ORDER BY version_no DESC LIMIT 1",
        [item.assetId],
      );
      if (!latest.rows.length || latest.rows[0].version_no !== 1 || latest.rows[0].version_id !== v1VersionId) {
        throw new Error(`Unexpected asset version state before v2 publish: ${item.code}`);
      }

      await client.query(
        `INSERT INTO web.semantic_versions
          (version_id, asset_id, version_no, parent_version_id, draft_id, usage_scope_id, source_id,
           source_location, name, summary, unit, responsible_ref, definition, content_hash, status, edited_by)
         VALUES ($1,$2,2,$3,NULL,$4,$5,$6,$7,$8,$9,$10,$11::jsonb,$12,'published',$13)`,
        [
          v2VersionId,
          item.assetId,
          v1VersionId,
          item.usageScopeId,
          v2SourceId,
          item.sourceLocation,
          item.name,
          item.summary,
          item.unit,
          item.responsibleRef,
          JSON.stringify(item.definition),
          contentHash,
          adminUserId,
        ],
      );
      await client.query("UPDATE web.semantic_versions SET status = 'superseded' WHERE version_id = $1", [
        v1VersionId,
      ]);
      await client.query(
        "UPDATE web.semantic_assets SET lifecycle = 'active', open_draft_id = NULL, updated_at = now() WHERE asset_id = $1",
        [item.assetId],
      );

      candidateBindings += await insertVersionDetails(
        client,
        item,
        v2VersionId,
        "v2",
        defs,
        assetIdByLookup,
      );

      const partScopeId = byKey.get(item.partitionKey).scopeId;
      if (!partitionUpdates.has(partScopeId)) partitionUpdates.set(partScopeId, {});
      partitionUpdates.get(partScopeId)[item.assetId] = {
        assetId: item.assetId,
        versionId: v2VersionId,
        versionNo: 2,
        kind: item.kind,
        code: item.code,
        domain: item.domain,
        contentHash,
      };
    }

    const releases = [];
    for (const [partScopeId, updates] of partitionUpdates.entries()) {
      releases.push(
        await publishPartitionManifest(
          client,
          partScopeId,
          updates,
          "Compass Retail 教学语义包 v2 稳定定义发布（0 自动激活绑定）",
          adminUserId,
        ),
      );
    }

    await client.query("COMMIT");
    return {
      status: "published",
      version: "2",
      assets: items.length,
      candidateBindings,
      activeBindings: 0,
      releases,
    };
  } catch (error) {
    await client.query("ROLLBACK").catch(() => {});
    throw error;
  } finally {
    await client.end();
  }
}

/**
 * 发布第 22 课零售教学语义包 v3：
 * 仅修订 101/102 中仍在使用预置 v2 版本的「销售额」术语释义，已人工修订或归档的词条自动跳过。
 */
export async function publishRetailSemanticsV3(url) {
  const defs = await loadDefinitions();
  const { byKey } = buildScopeCatalog(defs.edition);
  const { items, assetIdByLookup } = expandAssets(defs, byKey);
  const platformScopeId = byKey.get("platform").scopeId;
  const adminUserId = defs.edition.platformAdminUserId;

  const client = await connectManaged(url);
  try {
    await client.query("BEGIN");
    await client.query("SELECT pg_advisory_xact_lock($1::bigint)", [LOCK_KEY]);
    await requireTeachingUsers(client, defs.edition);

    const v3SourceId = deterministicUuid("source:retail-semantics:v3");
    const existingV3 = await client.query(
      "SELECT content_hash FROM web.semantic_source WHERE source_id = $1",
      [v3SourceId],
    );
    if (existingV3.rows.length) {
      await client.query("COMMIT");
      return { status: "already_installed", version: "3", updated: 0 };
    }

    await client.query(
      `INSERT INTO web.semantic_source
        (source_id, owner_scope_id, source_kind, locator, source_version, content_hash, title, excerpt, responsible_ref, status, created_by)
       VALUES ($1,$2,'seed_package',$3,'3',$4,'Compass Retail 教学语义包 v3（销售额术语消歧修订）',$5::jsonb,'平台语义维护者','active',$6)`,
      [
        v3SourceId,
        platformScopeId,
        defs.edition.packageLocator,
        defs.packageHash,
        JSON.stringify({ targetCode: "term.sales_amount" }),
        adminUserId,
      ],
    );

    const targetItems = items.filter((item) => item.kind === "term" && item.summaryV3);
    const partitionUpdates = new Map();
    let updatedCount = 0;
    let skippedCount = 0;

    for (const item of targetItems) {
      const v2VersionId = deterministicUuid(`version:v2:${item.assetId}`);
      const assetRow = await client.query(
        "SELECT lifecycle FROM web.semantic_assets WHERE asset_id = $1",
        [item.assetId],
      );
      const latest = await client.query(
        "SELECT version_id, version_no, status FROM web.semantic_versions WHERE asset_id = $1 ORDER BY version_no DESC LIMIT 1",
        [item.assetId],
      );
      // 跳过已归档或已被人工修订过（不再是预置 v2）的词条，保护人工维护成果
      if (
        !assetRow.rows.length ||
        assetRow.rows[0].lifecycle !== "active" ||
        !latest.rows.length ||
        latest.rows[0].version_id !== v2VersionId
      ) {
        skippedCount += 1;
        continue;
      }

      const v3VersionId = deterministicUuid(`version:v3:${item.assetId}`);
      const contentHash = canonicalHash({
        release: 3,
        kind: item.kind,
        code: item.code,
        name: item.name,
        summary: item.summaryV3,
        unit: item.unit,
        definition: item.definition,
      });
      await client.query(
        `INSERT INTO web.semantic_versions
          (version_id, asset_id, version_no, parent_version_id, draft_id, usage_scope_id, source_id,
           source_location, name, summary, unit, responsible_ref, definition, content_hash, status, edited_by)
         VALUES ($1,$2,3,$3,NULL,$4,$5,$6,$7,$8,$9,$10,$11::jsonb,$12,'published',$13)`,
        [
          v3VersionId,
          item.assetId,
          v2VersionId,
          item.usageScopeId,
          v3SourceId,
          item.sourceLocation,
          item.name,
          item.summaryV3,
          item.unit,
          item.responsibleRef,
          JSON.stringify(item.definition),
          contentHash,
          adminUserId,
        ],
      );
      await client.query("UPDATE web.semantic_versions SET status = 'superseded' WHERE version_id = $1", [
        v2VersionId,
      ]);
      await insertVersionDetails(client, item, v3VersionId, "v3", defs, assetIdByLookup);

      const partScopeId = byKey.get(item.partitionKey).scopeId;
      if (!partitionUpdates.has(partScopeId)) partitionUpdates.set(partScopeId, {});
      partitionUpdates.get(partScopeId)[item.assetId] = {
        assetId: item.assetId,
        versionId: v3VersionId,
        versionNo: 3,
        kind: item.kind,
        code: item.code,
        domain: item.domain,
        contentHash,
      };
      updatedCount += 1;
    }

    const releases = [];
    for (const [partScopeId, updates] of partitionUpdates.entries()) {
      releases.push(
        await publishPartitionManifest(
          client,
          partScopeId,
          updates,
          "Compass Retail 教学语义包 v3 销售额术语释义修订",
          adminUserId,
        ),
      );
    }

    await client.query("COMMIT");
    return { status: "published", version: "3", updated: updatedCount, skipped: skippedCount, releases };
  } catch (error) {
    await client.query("ROLLBACK").catch(() => {});
    throw error;
  } finally {
    await client.end();
  }
}
