-- Owner: web/main; Feature: 974; PostgreSQL 17
-- 0003_model_invocation_permission -> 0004_semantic_governance
-- 第 22 课企业经营语义治理收敛迁移：扩展语义权限白名单，创建 16 张语义治理表、全文索引与运行角色最小权限。
-- 单事务执行，保持已有权限数组与默认模板不变；恢复通过已验证备份还原至独立库。
-- Up Migration

-- 1. 扩展租户与工作区成员的权限白名单，新增 6 项语义治理与查询权限，不改动既有已授权限
DO $$
DECLARE item record; removed integer;
BEGIN
    removed := 0;
    FOR item IN SELECT conname FROM pg_constraint
      WHERE conrelid='web.tenant_member'::regclass AND contype='c'
      AND pg_get_constraintdef(oid) LIKE '%permission_keys%'
      AND pg_get_constraintdef(oid) NOT LIKE '%role_key%'
    LOOP
      EXECUTE format('ALTER TABLE web.tenant_member DROP CONSTRAINT %I', item.conname);
      removed := removed + 1;
    END LOOP;
    IF removed <> 2 THEN RAISE EXCEPTION 'Unexpected tenant permission constraints'; END IF;

    removed := 0;
    FOR item IN SELECT conname FROM pg_constraint
      WHERE conrelid='web.workspace_member'::regclass AND contype='c'
      AND pg_get_constraintdef(oid) LIKE '%permission_keys%'
    LOOP
      EXECUTE format('ALTER TABLE web.workspace_member DROP CONSTRAINT %I', item.conname);
      removed := removed + 1;
    END LOOP;
    IF removed <> 2 THEN RAISE EXCEPTION 'Unexpected workspace permission constraints'; END IF;
END $$;

ALTER TABLE web.tenant_member ADD CONSTRAINT tenant_member_permission_keys_shape
  CHECK (cardinality(permission_keys) <= 29 AND (cardinality(permission_keys)=0 OR
    (array_ndims(permission_keys)=1 AND array_position(permission_keys, NULL) IS NULL)));
ALTER TABLE web.tenant_member ADD CONSTRAINT tenant_member_permission_keys_allowed
  CHECK (permission_keys <@ ARRAY[
    'module.analysis','models.invoke','module.reports','module.plugins','module.automations','module.boards',
    'module.admin.overview','module.admin.data','module.admin.capabilities','module.admin.runs',
    'module.admin.quality','module.admin.security','module.admin.memory','module.admin.organization',
    'workspaces.read','workspaces.write','members.read','settings.read','settings.write','roles.read',
    'overview.read','audit.read','audit.export',
    'semantics.read','semantics.draft','semantics.query','semantics.manage','semantics.approve','semantics.publish'
  ]::text[]);

ALTER TABLE web.workspace_member ADD CONSTRAINT workspace_member_permission_keys_shape
  CHECK (cardinality(permission_keys) <= 23 AND (cardinality(permission_keys)=0 OR
    (array_ndims(permission_keys)=1 AND array_position(permission_keys, NULL) IS NULL)));
ALTER TABLE web.workspace_member ADD CONSTRAINT workspace_member_permission_keys_allowed
  CHECK (permission_keys <@ ARRAY[
    'module.analysis','models.invoke','module.reports','module.plugins','module.automations','module.boards',
    'module.admin.overview','module.admin.data','module.admin.capabilities','module.admin.runs',
    'module.admin.quality','module.admin.security','module.admin.memory','workspaces.read',
    'overview.read','audit.read','audit.export',
    'semantics.read','semantics.draft','semantics.query','semantics.manage','semantics.approve','semantics.publish'
  ]::text[]);

-- 2. 语义作用域（平台 / 租户 / 工作区 / 部门 / 岗位 / 个人）；部门与岗位键统一存于 department_key
CREATE TABLE web.semantic_scopes (
  scope_id uuid PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('platform', 'tenant', 'workspace', 'department', 'role', 'personal')),
  tenant_id uuid REFERENCES web.tenant(id),
  workspace_id uuid,
  department_key text CHECK (department_key IS NULL OR department_key ~ '^[a-z0-9][a-z0-9._-]{1,63}$'),
  owner_user_id uuid REFERENCES web.app_user(id),
  display_name text NOT NULL CHECK (char_length(trim(display_name)) BETWEEN 1 AND 120),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id),
  CONSTRAINT ck_semantic_scopes_shape CHECK (
    (kind = 'platform' AND tenant_id IS NULL AND workspace_id IS NULL AND department_key IS NULL AND owner_user_id IS NULL)
    OR (kind = 'tenant' AND tenant_id IS NOT NULL AND workspace_id IS NULL AND department_key IS NULL AND owner_user_id IS NULL)
    OR (kind = 'workspace' AND tenant_id IS NOT NULL AND workspace_id IS NOT NULL AND department_key IS NULL AND owner_user_id IS NULL)
    OR (kind IN ('department', 'role') AND tenant_id IS NOT NULL AND department_key IS NOT NULL AND owner_user_id IS NULL)
    OR (kind = 'personal' AND tenant_id IS NOT NULL AND department_key IS NULL AND owner_user_id IS NOT NULL)
  )
);
CREATE UNIQUE INDEX uq_semantic_scopes_platform ON web.semantic_scopes(kind) WHERE kind = 'platform';
CREATE UNIQUE INDEX uq_semantic_scopes_tenant ON web.semantic_scopes(tenant_id) WHERE kind = 'tenant';
CREATE UNIQUE INDEX uq_semantic_scopes_workspace ON web.semantic_scopes(tenant_id, workspace_id) WHERE kind = 'workspace';
CREATE UNIQUE INDEX uq_semantic_scopes_dept_role ON web.semantic_scopes(tenant_id, COALESCE(workspace_id, '00000000-0000-0000-0000-000000000000'::uuid), kind, department_key) WHERE kind IN ('department', 'role');
CREATE UNIQUE INDEX uq_semantic_scopes_personal ON web.semantic_scopes(tenant_id, owner_user_id) WHERE kind = 'personal';
CREATE INDEX ix_semantic_scopes_tenant_kind ON web.semantic_scopes(tenant_id, kind, status);

-- 3. 作用域组织成员归属（服务端解析部门与岗位资格的唯一事实来源）
CREATE TABLE web.semantic_scope_memberships (
  scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  user_id uuid NOT NULL REFERENCES web.app_user(id),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
  assigned_by uuid REFERENCES web.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (scope_id, user_id)
);
CREATE INDEX ix_semantic_scope_memberships_user ON web.semantic_scope_memberships(user_id, status, scope_id);

-- 4. 作用域治理职责授权（维护、分享、业务审批、数据审批、发布职责分离）
CREATE TABLE web.semantic_scope_grants (
  grant_id uuid PRIMARY KEY,
  scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  user_id uuid NOT NULL REFERENCES web.app_user(id),
  duty text NOT NULL CHECK (duty IN ('maintain', 'share', 'approve_business', 'approve_data', 'publish')),
  active boolean NOT NULL DEFAULT true,
  granted_by uuid REFERENCES web.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (scope_id, user_id, duty)
);
CREATE INDEX ix_semantic_scope_grants_user ON web.semantic_scope_grants(user_id, duty, active);

-- 5. 语义来源登记（Schema / SQL / BI / 报表 / 业务文档 / 资产包 / 受管连接快照）
CREATE TABLE web.semantic_source (
  source_id uuid PRIMARY KEY,
  owner_scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  tenant_id uuid REFERENCES web.tenant(id),
  workspace_id uuid,
  source_kind text NOT NULL CHECK (source_kind IN ('schema', 'sql', 'bi', 'report', 'document', 'seed_package', 'connection')),
  locator text NOT NULL CHECK (char_length(trim(locator)) BETWEEN 1 AND 300),
  source_version text NOT NULL CHECK (char_length(trim(source_version)) BETWEEN 1 AND 80),
  content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  connection_id uuid,
  title text NOT NULL CHECK (char_length(trim(title)) BETWEEN 1 AND 200),
  excerpt jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(excerpt) = 'object'),
  responsible_ref text NOT NULL DEFAULT '' CHECK (char_length(responsible_ref) <= 120),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded', 'disabled')),
  created_by uuid NOT NULL REFERENCES web.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id),
  CHECK (workspace_id IS NULL OR tenant_id IS NOT NULL),
  UNIQUE (owner_scope_id, locator, source_version)
);
CREATE INDEX ix_semantic_source_scope ON web.semantic_source(owner_scope_id, status, created_at DESC);

-- 6. 语义资产稳定身份（实体 / 术语 / 指标共用稳定身份与开放草稿指针）
CREATE TABLE web.semantic_assets (
  asset_id uuid PRIMARY KEY,
  owner_scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  kind text NOT NULL CHECK (kind IN ('entity', 'term', 'metric')),
  code text NOT NULL CHECK (code ~ '^[a-z][a-z0-9_.-]{1,119}$'),
  domain text NOT NULL CHECK (char_length(trim(domain)) BETWEEN 1 AND 64),
  lifecycle text NOT NULL DEFAULT 'draft' CHECK (lifecycle IN ('draft', 'active', 'archived')),
  open_draft_id uuid,
  created_by uuid NOT NULL REFERENCES web.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (owner_scope_id, kind, code)
);
CREATE INDEX ix_semantic_assets_kind_domain ON web.semantic_assets(kind, domain, lifecycle);
CREATE INDEX ix_semantic_assets_owner ON web.semantic_assets(owner_scope_id, lifecycle);

-- 7. 语义不可变定义版本（按资产单调递增 version_no，保存使用范围、正文与内容哈希）
CREATE TABLE web.semantic_versions (
  version_id uuid PRIMARY KEY,
  asset_id uuid NOT NULL REFERENCES web.semantic_assets(asset_id),
  version_no integer NOT NULL CHECK (version_no > 0),
  parent_version_id uuid REFERENCES web.semantic_versions(version_id),
  draft_id uuid,
  usage_scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  source_id uuid REFERENCES web.semantic_source(source_id),
  source_location text NOT NULL DEFAULT '' CHECK (char_length(source_location) <= 300),
  name text NOT NULL CHECK (char_length(trim(name)) BETWEEN 1 AND 160),
  summary text NOT NULL DEFAULT '' CHECK (char_length(summary) <= 2000),
  unit text NOT NULL DEFAULT '' CHECK (char_length(unit) <= 64),
  responsible_ref text NOT NULL DEFAULT '' CHECK (char_length(responsible_ref) <= 120),
  definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
  content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  validation_summary jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(validation_summary) = 'object'),
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending_business', 'pending_data', 'approved', 'returned', 'published', 'superseded')),
  edited_by uuid NOT NULL REFERENCES web.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (asset_id, version_no)
);
CREATE INDEX ix_semantic_versions_asset_status ON web.semantic_versions(asset_id, status, version_no DESC);
CREATE INDEX ix_semantic_versions_usage ON web.semantic_versions(usage_scope_id, status);
CREATE INDEX ix_semantic_versions_fts ON web.semantic_versions USING GIN (to_tsvector('simple', coalesce(name, '') || ' ' || coalesce(summary, '')));

-- 8. 名称与别名索引（支持规范化精确匹配与全文检索）
CREATE TABLE web.semantic_aliases (
  alias_id uuid PRIMARY KEY,
  source_version_id uuid NOT NULL REFERENCES web.semantic_versions(version_id),
  target_asset_id uuid NOT NULL REFERENCES web.semantic_assets(asset_id),
  scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  language text NOT NULL DEFAULT 'zh-CN' CHECK (language IN ('zh-CN', 'en', 'multi')),
  alias_text text NOT NULL CHECK (char_length(trim(alias_text)) BETWEEN 1 AND 160),
  normalized_text text NOT NULL CHECK (char_length(trim(normalized_text)) BETWEEN 1 AND 160),
  alias_kind text NOT NULL DEFAULT 'synonym' CHECK (alias_kind IN ('preferred', 'synonym', 'abbreviation', 'confusable')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_version_id, target_asset_id, scope_id, language, normalized_text)
);
CREATE INDEX ix_semantic_aliases_norm ON web.semantic_aliases(normalized_text, target_asset_id);
CREATE INDEX ix_semantic_aliases_target ON web.semantic_aliases(target_asset_id, source_version_id);
CREATE INDEX ix_semantic_aliases_fts ON web.semantic_aliases USING GIN (to_tsvector('simple', alias_text || ' ' || normalized_text));

-- 9. 资产关系边（术语指向 denotes / 实体关联 entity_join / 指标来源 derived_from / 指标依赖 depends_on）
CREATE TABLE web.semantic_relations (
  relation_id uuid PRIMARY KEY,
  source_version_id uuid NOT NULL REFERENCES web.semantic_versions(version_id),
  target_asset_id uuid NOT NULL REFERENCES web.semantic_assets(asset_id),
  scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  relation_role text NOT NULL CHECK (relation_role IN ('denotes', 'entity_join', 'derived_from', 'depends_on', 'bound_by')),
  rules jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(rules) = 'object'),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_semantic_relations_source ON web.semantic_relations(source_version_id, relation_role);
CREATE INDEX ix_semantic_relations_target ON web.semantic_relations(target_asset_id, relation_role);

-- 10. 工作区本地执行绑定（同一指标版本可在多个工作区绑定独立 SQL 模板、连接与试算回执）
CREATE TABLE web.execution_bindings (
  binding_id uuid PRIMARY KEY,
  version_id uuid NOT NULL REFERENCES web.semantic_versions(version_id),
  tenant_id uuid NOT NULL REFERENCES web.tenant(id),
  workspace_id uuid NOT NULL,
  mode text NOT NULL CHECK (mode IN ('aggregate', 'trusted_sql', 'view')),
  connection_id uuid,
  source_locator text NOT NULL DEFAULT '' CHECK (char_length(source_locator) <= 200),
  sql_body text NOT NULL CHECK (char_length(trim(sql_body)) > 0),
  target_hash text NOT NULL CHECK (target_hash ~ '^[0-9a-f]{64}$'),
  param_schema jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(param_schema) = 'object'),
  result_schema jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(result_schema) = 'object'),
  access_requirements jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(access_requirements) = 'object'),
  status text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'trial_passed', 'approved', 'published', 'revoked')),
  trial_receipt jsonb CHECK (trial_receipt IS NULL OR jsonb_typeof(trial_receipt) = 'object'),
  created_by uuid NOT NULL REFERENCES web.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id)
);
CREATE INDEX ix_execution_bindings_ws_ver ON web.execution_bindings(workspace_id, version_id, status);
CREATE INDEX ix_execution_bindings_ver ON web.execution_bindings(version_id, status);

-- 11. 实体与指标的工作区部门/成员批量使用授权（独立于执行绑定管控）
CREATE TABLE web.semantic_asset_grants (
  grant_id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES web.tenant(id),
  workspace_id uuid NOT NULL,
  asset_id uuid NOT NULL REFERENCES web.semantic_assets(asset_id),
  target_kind text NOT NULL CHECK (target_kind IN ('department', 'member')),
  target_scope_id uuid REFERENCES web.semantic_scopes(scope_id),
  target_user_id uuid REFERENCES web.app_user(id),
  active boolean NOT NULL DEFAULT true,
  updated_by uuid NOT NULL REFERENCES web.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id),
  CONSTRAINT ck_semantic_asset_grants_target CHECK (
    (target_kind = 'department' AND target_scope_id IS NOT NULL AND target_user_id IS NULL)
    OR (target_kind = 'member' AND target_user_id IS NOT NULL AND target_scope_id IS NULL)
  )
);
CREATE UNIQUE INDEX uq_semantic_asset_grants_dept ON web.semantic_asset_grants(workspace_id, asset_id, target_scope_id) WHERE target_kind = 'department';
CREATE UNIQUE INDEX uq_semantic_asset_grants_member ON web.semantic_asset_grants(workspace_id, asset_id, target_user_id) WHERE target_kind = 'member';
CREATE INDEX ix_semantic_asset_grants_ws_active ON web.semantic_asset_grants(workspace_id, active, asset_id);

-- 12. 审批决策留痕（绑定不可变 approval_digest，支持两级审批职责分离审计）
CREATE TABLE web.semantic_reviews (
  review_id uuid PRIMARY KEY,
  partition_scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  version_id uuid NOT NULL REFERENCES web.semantic_versions(version_id),
  binding_id uuid REFERENCES web.execution_bindings(binding_id),
  approval_digest text NOT NULL CHECK (approval_digest ~ '^[0-9a-f]{64}$'),
  step text NOT NULL CHECK (step IN ('submit', 'business', 'data', 'return')),
  decision text NOT NULL CHECK (decision IN ('submitted', 'approved', 'returned')),
  actor_user_id uuid NOT NULL REFERENCES web.app_user(id),
  comment text NOT NULL DEFAULT '' CHECK (char_length(comment) <= 2000),
  findings jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(findings) = 'array'),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_semantic_reviews_digest ON web.semantic_reviews(approval_digest, step, created_at DESC);
CREATE INDEX ix_semantic_reviews_version ON web.semantic_reviews(version_id, created_at DESC);

-- 13. 分区不可变发布清单（平台 / 租户 / 工作区分区单调代数与 JSON 清单）
CREATE TABLE web.semantic_release (
  release_id uuid PRIMARY KEY,
  partition_scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  generation bigint NOT NULL CHECK (generation > 0),
  channel text NOT NULL DEFAULT 'stable' CHECK (channel IN ('stable', 'canary')),
  parent_release_id uuid REFERENCES web.semantic_release(release_id),
  manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'object'),
  manifest_hash text NOT NULL CHECK (manifest_hash ~ '^[0-9a-f]{64}$'),
  audience jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(audience) = 'object'),
  note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 1000),
  published_by uuid NOT NULL REFERENCES web.app_user(id),
  published_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (partition_scope_id, generation)
);
CREATE INDEX ix_semantic_release_partition_time ON web.semantic_release(partition_scope_id, published_at DESC);

-- 14. 分区发布指针（并发控制锁定行，同时指向稳定版与可选灰度版）
CREATE TABLE web.semantic_release_head (
  partition_scope_id uuid PRIMARY KEY REFERENCES web.semantic_scopes(scope_id),
  stable_release_id uuid REFERENCES web.semantic_release(release_id),
  canary_release_id uuid REFERENCES web.semantic_release(release_id),
  canary_audience jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(canary_audience) = 'object'),
  generation bigint NOT NULL DEFAULT 0 CHECK (generation >= 0),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- 15. 发布/绑定/资产撤销表（撤销后在途 Run、历史回答与报告立即失效）
CREATE TABLE web.semantic_revocation (
  revocation_id uuid PRIMARY KEY,
  partition_scope_id uuid NOT NULL REFERENCES web.semantic_scopes(scope_id),
  target_kind text NOT NULL CHECK (target_kind IN ('release', 'binding', 'asset', 'version')),
  target_id uuid NOT NULL,
  reason text NOT NULL DEFAULT '' CHECK (char_length(reason) <= 1000),
  revoked_by uuid NOT NULL REFERENCES web.app_user(id),
  revoked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_semantic_revocation_target ON web.semantic_revocation(target_kind, target_id, revoked_at DESC);

-- 16. 语义操作幂等与事件回执表（按操作者、工作区与请求键去重）
CREATE TABLE web.semantic_event (
  event_id uuid PRIMARY KEY,
  actor_user_id uuid NOT NULL REFERENCES web.app_user(id),
  tenant_id uuid REFERENCES web.tenant(id),
  workspace_id uuid,
  request_key text NOT NULL CHECK (char_length(trim(request_key)) BETWEEN 1 AND 128),
  action text NOT NULL CHECK (char_length(trim(action)) BETWEEN 1 AND 80),
  input_hash text NOT NULL CHECK (input_hash ~ '^[0-9a-f]{64}$'),
  receipt jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(receipt) = 'object'),
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id),
  CHECK (workspace_id IS NULL OR tenant_id IS NOT NULL)
);
CREATE UNIQUE INDEX uq_semantic_event_ws_req ON web.semantic_event(actor_user_id, workspace_id, request_key) WHERE workspace_id IS NOT NULL;
CREATE UNIQUE INDEX uq_semantic_event_global_req ON web.semantic_event(actor_user_id, request_key) WHERE workspace_id IS NULL;
CREATE INDEX ix_semantic_event_time ON web.semantic_event(created_at DESC);

-- 17. 外部查询/报表引用登记（用于变更与归档前的影响面反查）
CREATE TABLE web.semantic_reference (
  tenant_id uuid NOT NULL REFERENCES web.tenant(id),
  workspace_id uuid NOT NULL,
  ref_kind text NOT NULL CHECK (ref_kind IN ('query', 'report', 'dashboard', 'schedule', 'workflow')),
  ref_id text NOT NULL CHECK (char_length(trim(ref_id)) BETWEEN 1 AND 128),
  ref_title text NOT NULL DEFAULT '' CHECK (char_length(ref_title) <= 200),
  asset_ids uuid[] NOT NULL DEFAULT '{}',
  version_ids uuid[] NOT NULL DEFAULT '{}',
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (workspace_id, ref_kind, ref_id),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id)
);
CREATE INDEX ix_semantic_reference_assets ON web.semantic_reference USING GIN (asset_ids);

-- 18. 运行角色最小权限授权：不可变历史表仅允许 SELECT/INSERT，禁止原地篡改或删除
GRANT SELECT ON
  web.semantic_scopes, web.semantic_scope_memberships, web.semantic_scope_grants,
  web.semantic_source, web.semantic_assets, web.semantic_versions,
  web.semantic_aliases, web.semantic_relations, web.execution_bindings,
  web.semantic_asset_grants, web.semantic_reviews, web.semantic_release,
  web.semantic_release_head, web.semantic_revocation, web.semantic_event,
  web.semantic_reference
  TO compass_web_runtime;

GRANT INSERT ON
  web.semantic_aliases, web.semantic_relations, web.semantic_reviews,
  web.semantic_release, web.semantic_revocation, web.semantic_event
  TO compass_web_runtime;

GRANT INSERT, UPDATE(status, validation_summary) ON web.semantic_versions TO compass_web_runtime;

GRANT INSERT, UPDATE ON
  web.semantic_scopes, web.semantic_scope_memberships, web.semantic_scope_grants,
  web.semantic_source, web.semantic_assets, web.execution_bindings,
  web.semantic_asset_grants, web.semantic_release_head, web.semantic_reference
  TO compass_web_runtime;

GRANT DELETE ON web.semantic_reference TO compass_web_runtime;

-- Down Migration
-- Keep semantic governance tables and expanded permission contract on recovery, or restore a verified backup.
