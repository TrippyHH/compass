CREATE TABLE gateway.approvals (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),tenant_id uuid NOT NULL,workspace_id uuid NOT NULL,
 actor uuid NOT NULL, approver uuid, tool_id uuid NOT NULL, run_id text, request_key text UNIQUE NOT NULL,
 proposal_hash text NOT NULL, idempotency_key uuid UNIQUE NOT NULL DEFAULT gen_random_uuid(),
 expires_at timestamptz NOT NULL DEFAULT now()+interval '15 minutes', lease_until timestamptz,
 status text NOT NULL DEFAULT 'pending', result jsonb, consumed_at timestamptz
);
CREATE TABLE gateway.operations (
 idempotency_key uuid PRIMARY KEY,tenant_id uuid NOT NULL,workspace_id uuid NOT NULL,
 name text NOT NULL, result jsonb NOT NULL,created_at timestamptz DEFAULT now()
);
CREATE TABLE gateway.alerts (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),tool_id uuid NOT NULL REFERENCES gateway.tools,
 tenant_id uuid NOT NULL,workspace_id uuid NOT NULL, name text NOT NULL, before jsonb NOT NULL,
 after jsonb NOT NULL, hash text NOT NULL,status text NOT NULL DEFAULT 'open', created_at timestamptz DEFAULT now()
);
CREATE TABLE gateway.boards (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),tenant_id uuid NOT NULL,workspace_id uuid NOT NULL,
 spec jsonb NOT NULL
);
CREATE INDEX audit_quality ON gateway.tool_audit_log(tenant_id,workspace_id,name,created_at DESC) WHERE phase='completion';
CREATE INDEX active_proposals ON gateway.approvals(tool_id,status);

INSERT INTO gateway_meta.gateway_revision VALUES (2,'95aaa743e0ba0da819dfe5f4169ac5e6d29b93361dda74deb43d05457e4ea036');
