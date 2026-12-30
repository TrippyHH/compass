CREATE SCHEMA gateway_meta;
CREATE TABLE gateway_meta.gateway_revision (version int PRIMARY KEY, digest text NOT NULL);
CREATE SCHEMA IF NOT EXISTS gateway;
CREATE TABLE gateway.servers (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL, workspace_id uuid,
 slug text NOT NULL, scope text NOT NULL, endpoint text NOT NULL, credential text,
 builtin boolean NOT NULL DEFAULT false, state text NOT NULL DEFAULT 'draft',
 UNIQUE(tenant_id,slug)
);
CREATE TABLE gateway.tools (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), server_id uuid NOT NULL REFERENCES gateway.servers,
 name text NOT NULL, remote text NOT NULL, definition jsonb NOT NULL, hash text NOT NULL,
 risk text NOT NULL, tags jsonb NOT NULL, score integer NOT NULL, state text NOT NULL,
 policy jsonb NOT NULL DEFAULT '{}', failures integer NOT NULL DEFAULT 0,
 mode text NOT NULL DEFAULT 'normal', replacement text, UNIQUE(server_id,name)
);
CREATE TABLE gateway.versions (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tool_id uuid NOT NULL REFERENCES gateway.tools,
 actor uuid NOT NULL,state text NOT NULL,reason text NOT NULL,snapshot jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE gateway.tokens (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),tenant_id uuid NOT NULL,workspace_id uuid NOT NULL,
 digest text UNIQUE NOT NULL,prefix text NOT NULL, subject jsonb NOT NULL, expires_at timestamptz NOT NULL,revoked_at timestamptz
);
CREATE TABLE gateway.sessions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner text NOT NULL, expires_at timestamptz NOT NULL
);
CREATE TABLE gateway.tool_audit_log (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tenant_id uuid NOT NULL,workspace_id uuid NOT NULL,
 actor uuid NOT NULL,trace_id text NOT NULL,call_id uuid NOT NULL,source text NOT NULL,name text NOT NULL,
 phase text NOT NULL,decision text NOT NULL,details jsonb NOT NULL,created_at timestamptz DEFAULT clock_timestamp()
);
CREATE INDEX audit_scope ON gateway.tool_audit_log(tenant_id,workspace_id,id DESC);

INSERT INTO gateway_meta.gateway_revision VALUES (1,'ad6bf105f1e256fbd40377a0c9c3b6364ce60d4d57dae678062438999964e1cf');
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
