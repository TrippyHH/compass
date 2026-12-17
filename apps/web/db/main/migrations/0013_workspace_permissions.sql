-- Owner web/main. Feature 959. 0012_evalops_search -> 0013_workspace_permissions.
-- Up Migration
SET LOCAL lock_timeout = '2s';
LOCK TABLE web.evalops_grant IN ACCESS EXCLUSIVE MODE;

ALTER TABLE web.workspace_member
  DROP CONSTRAINT workspace_member_role_key_check,
  DROP CONSTRAINT workspace_member_permission_keys_shape,
  DROP CONSTRAINT workspace_member_permission_keys_allowed,
  ADD CONSTRAINT workspace_member_role_key_check
    CHECK (role_key IN ('analyst', 'viewer', 'auditor', 'direct')),
  ADD CONSTRAINT workspace_member_direct_permissions
    CHECK (role_key <> 'direct' OR permission_keys IN ('{}'::text[], ARRAY['evalops.manage'])),
  ADD CONSTRAINT workspace_member_permission_keys_shape
    CHECK (cardinality(permission_keys) <= 22 AND (cardinality(permission_keys)=0 OR
      (array_ndims(permission_keys)=1 AND array_position(permission_keys,NULL) IS NULL))),
  ADD CONSTRAINT workspace_member_permission_keys_allowed
    CHECK (permission_keys <@ ARRAY[
      'semantics.read','semantics.query','semantics.draft','semantics.govern','module.analysis','models.invoke','module.reports','module.plugins','module.automations','module.boards',
      'module.admin.overview','module.admin.data','module.admin.capabilities','module.admin.runs',
      'module.admin.quality','module.admin.security','module.admin.memory','workspaces.read',
      'overview.read','audit.read','audit.export','evalops.manage'
    ]::text[]);

-- Keep existing roles and permissions. A grant alone confers no workspace role.
INSERT INTO web.workspace_member AS member
  (id, tenant_id, workspace_id, tenant_member_id, role_key, permission_keys)
SELECT gen_random_uuid(), tenant_id, workspace_id, tenant_member_id, 'direct', ARRAY['evalops.manage']
FROM web.evalops_grant
ON CONFLICT (tenant_id, workspace_id, tenant_member_id) DO UPDATE SET
  permission_keys = member.permission_keys || excluded.permission_keys,
  version = member.version + 1,
  updated_at = now();

DO $$ BEGIN
  IF EXISTS (
    SELECT FROM web.evalops_grant g
    FULL JOIN (
      SELECT tenant_id, workspace_id, tenant_member_id FROM web.workspace_member
      WHERE 'evalops.manage' = ANY(permission_keys)
    ) m USING (tenant_id, workspace_id, tenant_member_id)
    WHERE g.tenant_id IS NULL OR m.tenant_id IS NULL
  ) THEN
    RAISE EXCEPTION 'EvalOps workspace permissions differ from previous grants';
  END IF;
END $$;

UPDATE web.tenant SET authz_version = authz_version + 1
WHERE id IN (SELECT tenant_id FROM web.evalops_grant);
DROP TABLE web.evalops_grant;

-- Down Migration
DO $$ BEGIN RAISE EXCEPTION 'Restore the verified web/main backup to recover the previous version'; END $$;
