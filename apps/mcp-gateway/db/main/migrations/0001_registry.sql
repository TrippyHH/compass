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
