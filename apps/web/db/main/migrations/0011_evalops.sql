-- Up Migration
CREATE TABLE web.evalops_grant (
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  tenant_member_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, workspace_id, tenant_member_id),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id),
  FOREIGN KEY (tenant_id, tenant_member_id) REFERENCES web.tenant_member(tenant_id, id)
);
CREATE INDEX evalops_member_workspaces ON web.evalops_grant(tenant_id, tenant_member_id);

CREATE TABLE web.evalops_case (
  case_id uuid PRIMARY KEY,
  case_version integer NOT NULL CHECK (case_version=1),
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  source_kind text NOT NULL CHECK (source_kind IN ('run','classroom')),
  task_id text NOT NULL CHECK (length(trim(task_id)) > 0),
  created_at timestamptz NOT NULL,
  payload jsonb NOT NULL,
  UNIQUE (tenant_id, workspace_id, source_kind, task_id),
  FOREIGN KEY (tenant_id, workspace_id) REFERENCES web.workspace(tenant_id, id),
  CHECK (payload @> jsonb_build_object(
    'tenant_id',tenant_id,'workspace_id',workspace_id,'case_id',case_id,'case_version',case_version,
    'schema_version',2,'dictionary_version',2,'state','candidate','gold',null,
    'source_ref',jsonb_build_object('kind',source_kind,'task_id',task_id)
  )),
  CHECK (payload #>> '{source_ref,run_ids,0}' IS NOT DISTINCT FROM task_id)
);
CREATE INDEX evalops_case_recent ON web.evalops_case(tenant_id, workspace_id, source_kind, created_at DESC, case_id);

GRANT SELECT,INSERT,DELETE ON web.evalops_grant TO compass_web_runtime;
GRANT SELECT,INSERT ON web.evalops_case TO compass_web_runtime;
-- Down Migration
DO $$ BEGIN RAISE EXCEPTION 'Restore the verified web/main backup to recover the previous version'; END $$;
