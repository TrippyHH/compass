-- Generated from Agent Alembic migrations; do not edit.
-- owner=agent/main; feature=964; PostgreSQL 17; from=empty; to=0024
-- Apply through db:apply-sql after provision and ownership/version/checksum checks.
-- Single transaction; additive schema; restore verified backup to a new owned database.
BEGIN;
CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL,
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001

CREATE TABLE demo_daily_sales (
    day DATE NOT NULL,
    revenue_minor INTEGER NOT NULL,
    orders INTEGER NOT NULL,
    PRIMARY KEY (day),
    CONSTRAINT ck_demo_revenue_nonnegative CHECK (revenue_minor >= 0),
    CONSTRAINT ck_demo_orders_nonnegative CHECK (orders >= 0)
);

INSERT INTO alembic_version (version_num) VALUES ('0001') RETURNING alembic_version.version_num;

-- Running upgrade 0001 -> 0002

CREATE TABLE model_provider (
    id UUID NOT NULL,
    catalog_id VARCHAR(200) NOT NULL,
    vendor VARCHAR(200) NOT NULL,
    api_model VARCHAR(200) NOT NULL,
    sdk_model VARCHAR(200),
    alias VARCHAR(80) NOT NULL,
    kind VARCHAR(20) NOT NULL,
    adapter VARCHAR(30) NOT NULL,
    base_url VARCHAR(2048) NOT NULL,
    api_key_ciphertext TEXT NOT NULL,
    enabled BOOLEAN NOT NULL,
    chat_visible BOOLEAN NOT NULL,
    version INTEGER NOT NULL,
    binding_version INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_by UUID NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_model_provider_chat_kind CHECK (kind = 'llm' OR chat_visible = false),
    CONSTRAINT ck_model_provider_adapter CHECK (adapter IN ('litellm_chat','aliyun_decision')),
    CONSTRAINT ck_model_provider_version CHECK (version > 0 AND binding_version > 0 AND binding_version <= version),
    CONSTRAINT ck_model_provider_kind CHECK (kind IN ('llm','decision'))
);

CREATE UNIQUE INDEX uq_model_provider_alias ON model_provider (lower(trim(alias)));

CREATE TABLE model_change (
    operation_id UUID NOT NULL,
    provider_id UUID NOT NULL,
    actor_user_id UUID NOT NULL,
    request_mac VARCHAR(64) NOT NULL,
    before_version INTEGER,
    after_version INTEGER NOT NULL,
    changed_fields JSON NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (operation_id),
    FOREIGN KEY(provider_id) REFERENCES model_provider (id)
);

CREATE INDEX ix_model_change_provider_time ON model_change (provider_id, created_at);

CREATE TABLE model_call (
    call_id UUID NOT NULL,
    provider_id UUID NOT NULL,
    config_version INTEGER NOT NULL,
    binding_version INTEGER NOT NULL,
    requested_model VARCHAR(200) NOT NULL,
    response_model VARCHAR(200),
    purpose VARCHAR(20) NOT NULL,
    actor_user_id UUID NOT NULL,
    tenant_id UUID,
    workspace_id UUID,
    capability_summary JSON NOT NULL,
    status VARCHAR(20) NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE NOT NULL,
    deadline_at TIMESTAMP WITH TIME ZONE NOT NULL,
    finished_at TIMESTAMP WITH TIME ZONE,
    duration_ms INTEGER,
    usage JSON,
    error_code VARCHAR(80),
    upstream_request_id VARCHAR(200),
    upstream_outcome_unknown BOOLEAN NOT NULL,
    PRIMARY KEY (call_id),
    CONSTRAINT ck_model_call_scope CHECK ((purpose = 'test' AND tenant_id IS NULL AND workspace_id IS NULL) OR (purpose = 'chat' AND tenant_id IS NOT NULL AND workspace_id IS NOT NULL)),
    FOREIGN KEY(provider_id) REFERENCES model_provider (id),
    CONSTRAINT ck_model_call_purpose CHECK (purpose IN ('test','chat')),
    CONSTRAINT ck_model_call_status CHECK (status IN ('running','completed','failed','canceled','incomplete'))
);

CREATE INDEX ix_model_call_actor_time ON model_call (tenant_id, actor_user_id, started_at);

CREATE INDEX ix_model_call_provider_time ON model_call (provider_id, purpose, started_at);

UPDATE alembic_version SET version_num='0002' WHERE alembic_version.version_num = '0001';

-- Running upgrade 0002 -> 0003

ALTER TABLE model_provider DROP CONSTRAINT ck_model_provider_adapter;

UPDATE model_provider SET adapter='systemone_decision' WHERE adapter='aliyun_decision';

ALTER TABLE model_provider ADD CONSTRAINT ck_model_provider_adapter CHECK (adapter IN ('litellm_chat','systemone_decision'));

UPDATE alembic_version SET version_num='0003' WHERE alembic_version.version_num = '0002';

-- Running upgrade 0003 -> 0004

ALTER TABLE model_call ADD COLUMN execution JSON;

UPDATE alembic_version SET version_num='0004' WHERE alembic_version.version_num = '0003';

-- Running upgrade 0004 -> 0005

CREATE TABLE retail_connection (
    workspace_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    host VARCHAR(253) NOT NULL,
    port INTEGER NOT NULL,
    database_name VARCHAR(63) NOT NULL,
    role VARCHAR(63) NOT NULL,
    sslmode VARCHAR(11) NOT NULL,
    retail_tenant_id BIGINT NOT NULL,
    password_ciphertext TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (workspace_id),
    CONSTRAINT ck_retail_connection_port CHECK (port BETWEEN 1 AND 65535),
    CONSTRAINT ck_retail_connection_tenant CHECK (retail_tenant_id > 0),
    CONSTRAINT ck_retail_connection_revision CHECK (revision > 0)
);

UPDATE alembic_version SET version_num='0005' WHERE alembic_version.version_num = '0004';

-- Running upgrade 0005 -> 0006

CREATE TABLE data_connection (
    id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    name VARCHAR(80) NOT NULL,
    engine VARCHAR(12) NOT NULL,
    host VARCHAR(253) NOT NULL,
    port INTEGER NOT NULL,
    database_name VARCHAR(64) NOT NULL,
    role VARCHAR(128) NOT NULL,
    sslmode VARCHAR(11) NOT NULL,
    retail_tenant_id BIGINT,
    password_ciphertext TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_data_connection_port CHECK (port BETWEEN 1 AND 65535),
    CONSTRAINT ck_data_connection_revision CHECK (revision > 0),
    CONSTRAINT ck_data_connection_engine CHECK (engine IN ('postgresql', 'mysql')),
    CONSTRAINT ck_data_connection_retail CHECK ((retail_tenant_id IS NULL AND id <> workspace_id) OR (retail_tenant_id IS NOT NULL AND retail_tenant_id > 0 AND engine = 'postgresql' AND id = workspace_id)),
    CONSTRAINT uq_data_connection_workspace_name UNIQUE (workspace_id, name)
);

CREATE INDEX ix_data_connection_scope ON data_connection (tenant_id, workspace_id);

INSERT INTO data_connection
            (id, workspace_id, tenant_id, name, engine, host, port, database_name, role,
             sslmode, retail_tenant_id, password_ciphertext, revision)
        SELECT workspace_id, workspace_id, tenant_id, '本地 Retail', 'postgresql',
               host, port, database_name, role, sslmode, retail_tenant_id, password_ciphertext,
               revision
        FROM retail_connection;

DROP TABLE retail_connection;

UPDATE alembic_version SET version_num='0006' WHERE alembic_version.version_num = '0005';

-- Running upgrade 0006 -> 0007

CREATE TABLE workflow_asset (
    asset_id uuid CONSTRAINT pk_workflow_asset PRIMARY KEY,
    tenant_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    name varchar(80) NOT NULL,
    status text NOT NULL DEFAULT 'active',
    definition_version integer NOT NULL DEFAULT 1,
    runner_api_version integer NOT NULL DEFAULT 1,
    entry_contract varchar(64) NOT NULL,
    script_source text NOT NULL,
    script_sha256 bytea NOT NULL,
    metadata_revision integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT ck_workflow_asset_name CHECK (name = btrim(name) AND name <> ''),
    CONSTRAINT ck_workflow_asset_status CHECK (status IN ('active', 'disabled')),
    CONSTRAINT ck_workflow_asset_versions
        CHECK (definition_version = 1 AND runner_api_version = 1),
    CONSTRAINT ck_workflow_asset_contract
        CHECK (entry_contract = btrim(entry_contract) AND entry_contract <> ''),
    CONSTRAINT ck_workflow_asset_source
        CHECK (octet_length(script_source) BETWEEN 1 AND 16384),
    CONSTRAINT ck_workflow_asset_sha256 CHECK (octet_length(script_sha256) = 32),
    CONSTRAINT ck_workflow_asset_metadata_revision CHECK (metadata_revision >= 1),
    CONSTRAINT uq_workflow_asset_scope_script UNIQUE (
        tenant_id, workspace_id, owner_user_id, runner_api_version, entry_contract, script_sha256
    )
);

CREATE INDEX ix_workflow_asset_scope_updated
    ON workflow_asset (
        tenant_id, workspace_id, owner_user_id, updated_at DESC, asset_id DESC
    );

UPDATE alembic_version SET version_num='0007' WHERE alembic_version.version_num = '0006';

-- Running upgrade 0007 -> 0008

CREATE TABLE mcp_connection (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    actor_user_id UUID NOT NULL,
    revision INTEGER NOT NULL,
    name VARCHAR(80) NOT NULL,
    transport VARCHAR(24) NOT NULL,
    auth_type VARCHAR(12) NOT NULL,
    endpoint VARCHAR(2048) NOT NULL,
    token_ciphertext TEXT NOT NULL,
    enabled BOOLEAN NOT NULL,
    required BOOLEAN NOT NULL,
    max_inflight INTEGER NOT NULL,
    tools JSON NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_mcp_revision CHECK (revision > 0),
    CONSTRAINT ck_mcp_transport CHECK (transport = 'streamable_http'),
    CONSTRAINT ck_mcp_auth_type CHECK (auth_type IN ('none', 'bearer')),
    CONSTRAINT ck_mcp_inflight CHECK (max_inflight BETWEEN 1 AND 2),
    CONSTRAINT uq_mcp_owner_name UNIQUE (tenant_id, workspace_id, actor_user_id, name)
);

CREATE INDEX ix_mcp_owner ON mcp_connection (tenant_id, workspace_id, actor_user_id);

CREATE TABLE sandbox_allocation (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    actor_user_id UUID NOT NULL,
    run_id UUID NOT NULL,
    step_id UUID NOT NULL,
    tool_call_id VARCHAR(128) NOT NULL,
    attempt_id UUID NOT NULL,
    host VARCHAR(128) NOT NULL,
    slot INTEGER NOT NULL,
    request_digest VARCHAR(64) NOT NULL,
    sandbox_id VARCHAR(128),
    state VARCHAR(16) NOT NULL,
    resource_phase VARCHAR(16) NOT NULL,
    resource_seq INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    resource_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
    retain_until TIMESTAMP WITH TIME ZONE,
    reconcile_until TIMESTAMP WITH TIME ZONE,
    reconcile_token UUID,
    PRIMARY KEY (id),
    CONSTRAINT uq_sandbox_attempt UNIQUE (tenant_id, workspace_id, actor_user_id, attempt_id),
    CONSTRAINT ck_sandbox_slot_seq CHECK (slot >= 0 AND resource_seq > 0),
    CONSTRAINT ck_sandbox_state CHECK (state IN (
        'creating','running','stopping','retained','unknown','released')),
    CONSTRAINT ck_sandbox_phase CHECK (resource_phase IN ('compute','collect','inspect','clean')),
    CONSTRAINT ck_sandbox_deadline CHECK (resource_deadline > created_at),
    CONSTRAINT ck_sandbox_retention CHECK (retain_until IS NULL OR retain_until >= created_at)
);

CREATE INDEX ix_sandbox_owner ON sandbox_allocation (tenant_id, workspace_id, actor_user_id, run_id);

CREATE INDEX ix_sandbox_reconcile ON sandbox_allocation (state, resource_deadline);

CREATE UNIQUE INDEX uq_sandbox_live_slot ON sandbox_allocation (host, slot)
    WHERE state <> 'released';

UPDATE alembic_version SET version_num='0008' WHERE alembic_version.version_num = '0007';

-- Running upgrade 0008 -> 0009

CREATE TABLE agent_session (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    owner_user_id UUID NOT NULL,
    title TEXT NOT NULL,
    session_type VARCHAR(16) NOT NULL,
    workflow_key TEXT,
    version BIGINT NOT NULL,
    context_start_ordinal INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_agent_session_version CHECK (version > 0 AND context_start_ordinal > 0),
    CONSTRAINT ck_agent_session_type CHECK (session_type IN ('chat','workflow'))
);

CREATE INDEX ix_agent_session_owner_activity ON agent_session (tenant_id, workspace_id, owner_user_id, updated_at, id);

CREATE TABLE agent_run (
    id UUID NOT NULL,
    session_id UUID NOT NULL,
    request_id UUID NOT NULL,
    ordinal INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL,
    version BIGINT NOT NULL,
    projected_seq VARCHAR(48) NOT NULL,
    checkpoint_no BIGINT,
    execution_epoch UUID,
    owner_boot_id UUID,
    control_intent VARCHAR(16),
    recovery_status VARCHAR(16) NOT NULL,
    cleanup_status VARCHAR(16) NOT NULL,
    reason_code VARCHAR(80),
    config_snapshot JSONB NOT NULL,
    public_view JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE,
    finished_at TIMESTAMP WITH TIME ZONE,
    active_ms BIGINT NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_run_session_id UNIQUE (session_id, id),
    CONSTRAINT uq_agent_run_ordinal UNIQUE (session_id, ordinal),
    CONSTRAINT uq_agent_run_request UNIQUE (session_id, request_id),
    CONSTRAINT ck_agent_run_status CHECK (status IN ('created','running','waiting','paused','cancelling','completed','failed','canceled')),
    CONSTRAINT ck_agent_run_finished CHECK ((status IN ('completed','failed','canceled')) = (finished_at IS NOT NULL)),
    CONSTRAINT ck_agent_run_counts CHECK (version > 0 AND ordinal > 0 AND active_ms >= 0),
    CONSTRAINT ck_agent_run_cleanup CHECK (cleanup_status IN ('none','pending','confirmed','unconfirmed')),
    CONSTRAINT ck_agent_run_recovery CHECK (recovery_status IN ('ready','required','blocked')),
    CONSTRAINT ck_agent_run_intent CHECK (control_intent IS NULL OR control_intent = 'pause'),
    FOREIGN KEY(session_id) REFERENCES agent_session (id)
);

CREATE UNIQUE INDEX uq_agent_run_active ON agent_run (session_id) WHERE status::text = ANY (ARRAY['created','running','waiting','paused','cancelling']::text[]);

CREATE TABLE agent_command (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    actor_user_id UUID NOT NULL,
    request_id UUID NOT NULL,
    session_id UUID NOT NULL,
    run_id UUID,
    kind VARCHAR(16) NOT NULL,
    request_sha256 VARCHAR(64) NOT NULL,
    response JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_command_request UNIQUE (tenant_id, workspace_id, actor_user_id, request_id),
    CONSTRAINT fk_agent_command_run FOREIGN KEY(session_id, run_id) REFERENCES agent_run (session_id, id),
    FOREIGN KEY(session_id) REFERENCES agent_session (id)
);

CREATE TABLE agent_outbox (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    run_version BIGINT NOT NULL,
    request_id UUID NOT NULL,
    operation_id UUID NOT NULL,
    operation_sha256 VARCHAR(64) NOT NULL,
    payload JSONB NOT NULL,
    last_stream_id VARCHAR(48),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    delivered_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_outbox_run_id UNIQUE (run_id, id),
    CONSTRAINT uq_agent_outbox_operation UNIQUE (run_id, operation_id),
    CONSTRAINT uq_agent_outbox_version UNIQUE (run_id, run_version),
    CONSTRAINT ck_agent_outbox_delivered CHECK ((last_stream_id IS NULL) = (delivered_at IS NULL)),
    FOREIGN KEY(run_id) REFERENCES agent_run (id)
);

CREATE INDEX ix_agent_outbox_pending ON agent_outbox (run_id, run_version) WHERE delivered_at IS NULL;

CREATE TABLE agent_tool_binding (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    catalog_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    original_name TEXT NOT NULL,
    source VARCHAR(16) NOT NULL,
    config_ref TEXT,
    config_revision INTEGER,
    declaration JSONB NOT NULL,
    schema_sha256 VARCHAR(64) NOT NULL,
    binding JSONB NOT NULL,
    policy JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_tool_binding_run_id UNIQUE (run_id, id),
    CONSTRAINT uq_agent_tool_binding_alias UNIQUE (run_id, alias),
    FOREIGN KEY(run_id) REFERENCES agent_run (id)
);

CREATE TABLE agent_checkpoint (
    run_id UUID NOT NULL,
    number BIGINT NOT NULL,
    schema_version INTEGER NOT NULL,
    boundary_outbox_id UUID NOT NULL,
    position JSONB NOT NULL,
    completed_refs JSONB NOT NULL,
    message_refs JSONB NOT NULL,
    tool_binding_refs JSONB NOT NULL,
    artifact_refs JSONB NOT NULL,
    plan_state JSONB NOT NULL,
    verifier_state BYTEA NOT NULL,
    budget_state JSONB NOT NULL,
    pending_calls JSONB NOT NULL,
    continuation_state BYTEA,
    state_sha256 VARCHAR(64) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (run_id, number),
    CONSTRAINT fk_agent_checkpoint_boundary FOREIGN KEY(run_id, boundary_outbox_id) REFERENCES agent_outbox (run_id, id),
    CONSTRAINT ck_agent_checkpoint_version CHECK (number > 0 AND schema_version > 0),
    FOREIGN KEY(run_id) REFERENCES agent_run (id)
);

CREATE TABLE agent_step (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    parent_step_id UUID,
    node_key TEXT NOT NULL,
    kind VARCHAR(16) NOT NULL,
    ordinal INTEGER NOT NULL,
    call_ordinal INTEGER,
    tool_binding_id UUID,
    group_id TEXT,
    status VARCHAR(16) NOT NULL,
    revision INTEGER NOT NULL,
    definition_snapshot JSONB NOT NULL,
    input_sha256 VARCHAR(64) NOT NULL,
    accepted_attempt_id UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    finished_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_step_run_id UNIQUE (run_id, id),
    CONSTRAINT uq_agent_step_key UNIQUE (run_id, node_key),
    CONSTRAINT uq_agent_step_ordinal UNIQUE (run_id, ordinal),
    CONSTRAINT uq_agent_step_host_call UNIQUE (parent_step_id, call_ordinal),
    CONSTRAINT fk_agent_step_parent FOREIGN KEY(run_id, parent_step_id) REFERENCES agent_step (run_id, id),
    CONSTRAINT fk_agent_step_tool FOREIGN KEY(run_id, tool_binding_id) REFERENCES agent_tool_binding (run_id, id),
    CONSTRAINT ck_agent_step_counts CHECK (ordinal > 0 AND revision > 0 AND (call_ordinal IS NULL OR call_ordinal > 0)),
    CONSTRAINT ck_agent_step_status CHECK (status IN ('pending','running','waiting','completed','failed','canceled')),
    CONSTRAINT ck_agent_step_result CHECK (status <> 'completed' OR kind IN ('group','control') OR accepted_attempt_id IS NOT NULL),
    CONSTRAINT ck_agent_step_parent CHECK (parent_step_id IS NULL OR parent_step_id <> id),
    FOREIGN KEY(run_id) REFERENCES agent_run (id)
);

CREATE TABLE agent_attempt (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    step_id UUID NOT NULL,
    number INTEGER NOT NULL,
    execution_epoch UUID NOT NULL,
    status VARCHAR(16) NOT NULL,
    input_content BYTEA NOT NULL,
    output_content BYTEA,
    output_sha256 VARCHAR(64),
    receipt JSONB NOT NULL,
    budget_receipt JSONB NOT NULL,
    delivery_no INTEGER,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    dispatched_at TIMESTAMP WITH TIME ZONE,
    finished_at TIMESTAMP WITH TIME ZONE,
    error_code VARCHAR(80),
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_attempt_run_id UNIQUE (run_id, id),
    CONSTRAINT uq_agent_attempt_step_id UNIQUE (step_id, id),
    CONSTRAINT uq_agent_attempt_number UNIQUE (step_id, number),
    CONSTRAINT fk_agent_attempt_step FOREIGN KEY(run_id, step_id) REFERENCES agent_step (run_id, id),
    CONSTRAINT ck_agent_attempt_number CHECK (number > 0),
    CONSTRAINT ck_agent_attempt_status CHECK (status IN ('prepared','dispatched','completed','failed','incomplete','canceled','unknown')),
    FOREIGN KEY(run_id) REFERENCES agent_run (id)
);

CREATE UNIQUE INDEX uq_agent_attempt_active ON agent_attempt (step_id) WHERE status::text = ANY (ARRAY['prepared','dispatched']::text[]);

CREATE TABLE agent_wait (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    step_id UUID NOT NULL,
    checkpoint_no BIGINT NOT NULL,
    kind VARCHAR(24) NOT NULL,
    proposal_id UUID NOT NULL,
    proposal_revision INTEGER NOT NULL,
    proposal_sha256 VARCHAR(64) NOT NULL,
    public_proposal JSONB NOT NULL,
    private_proposal BYTEA NOT NULL,
    expectation JSONB NOT NULL,
    status VARCHAR(16) NOT NULL,
    decision_id UUID,
    decider_user_id UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE,
    decided_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_wait_run_id UNIQUE (run_id, id),
    CONSTRAINT fk_agent_wait_step FOREIGN KEY(run_id, step_id) REFERENCES agent_step (run_id, id),
    CONSTRAINT fk_agent_wait_checkpoint FOREIGN KEY(run_id, checkpoint_no) REFERENCES agent_checkpoint (run_id, number) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT ck_agent_wait_kind CHECK (kind IN ('approval','external_event','reconciliation')),
    CONSTRAINT ck_agent_wait_status CHECK (status IN ('pending','approved','rejected','expired','canceled')),
    CONSTRAINT ck_agent_wait_revision CHECK (proposal_revision > 0),
    CONSTRAINT ck_agent_wait_expiry CHECK (kind = 'reconciliation' OR expires_at > created_at),
    CONSTRAINT ck_agent_wait_decision CHECK (status NOT IN ('approved','rejected') OR (decision_id IS NOT NULL AND decider_user_id IS NOT NULL AND decided_at IS NOT NULL)),
    FOREIGN KEY(run_id) REFERENCES agent_run (id),
    UNIQUE (decision_id)
);

CREATE INDEX ix_agent_wait_expiry ON agent_wait (status, expires_at);

CREATE UNIQUE INDEX uq_agent_wait_pending ON agent_wait (run_id) WHERE status = 'pending';

CREATE TABLE agent_workflow_draft (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    step_id UUID NOT NULL,
    suggested_name TEXT NOT NULL,
    script_source TEXT NOT NULL,
    script_sha256 VARCHAR(64) NOT NULL,
    definition_version INTEGER NOT NULL,
    runner_api_version INTEGER NOT NULL,
    validation_summary JSONB NOT NULL,
    status VARCHAR(16) NOT NULL,
    asset_id UUID,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    saved_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_workflow_draft_step UNIQUE (run_id, step_id),
    CONSTRAINT fk_agent_workflow_draft_step FOREIGN KEY(run_id, step_id) REFERENCES agent_step (run_id, id),
    CONSTRAINT ck_agent_workflow_draft_status CHECK (status IN ('offered','saved','expired')),
    CONSTRAINT ck_agent_workflow_draft_saved CHECK ((status = 'saved') = (asset_id IS NOT NULL AND saved_at IS NOT NULL)),
    FOREIGN KEY(run_id) REFERENCES agent_run (id),
    FOREIGN KEY(asset_id) REFERENCES workflow_asset (asset_id)
);

CREATE TABLE agent_action (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    wait_id UUID NOT NULL,
    step_id UUID NOT NULL,
    proposal_sha256 VARCHAR(64) NOT NULL,
    state VARCHAR(16) NOT NULL,
    receipt JSONB,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT fk_agent_action_wait FOREIGN KEY(run_id, wait_id) REFERENCES agent_wait (run_id, id),
    CONSTRAINT fk_agent_action_step FOREIGN KEY(run_id, step_id) REFERENCES agent_step (run_id, id),
    CONSTRAINT ck_agent_action_state CHECK (state IN ('pending','applied','unknown','denied')),
    FOREIGN KEY(run_id) REFERENCES agent_run (id),
    UNIQUE (wait_id)
);

CREATE TABLE agent_artifact (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    attempt_id UUID NOT NULL,
    tool_call_id TEXT NOT NULL,
    name TEXT NOT NULL,
    media_type VARCHAR(48) NOT NULL,
    size_bytes BIGINT NOT NULL,
    sha256 VARCHAR(64) NOT NULL,
    scope JSONB NOT NULL,
    content BYTEA NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_artifact_run_id UNIQUE (run_id, id),
    CONSTRAINT fk_agent_artifact_attempt FOREIGN KEY(run_id, attempt_id) REFERENCES agent_attempt (run_id, id),
    CONSTRAINT ck_agent_artifact_bytes CHECK (size_bytes = octet_length(content)),
    CONSTRAINT ck_agent_artifact_size CHECK (size_bytes > 0 AND size_bytes <= 2097152),
    CONSTRAINT ck_agent_artifact_type CHECK (media_type IN ('image/png','text/csv')),
    FOREIGN KEY(run_id) REFERENCES agent_run (id)
);

CREATE INDEX ix_agent_artifact_run ON agent_artifact (run_id, created_at);

CREATE TABLE agent_message (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    step_id UUID,
    attempt_id UUID,
    ordinal INTEGER NOT NULL,
    channel VARCHAR(16) NOT NULL,
    role VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL,
    revision INTEGER NOT NULL,
    public_content JSONB,
    private_content BYTEA,
    tool_call_id TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_message_run_id UNIQUE (run_id, id),
    CONSTRAINT uq_agent_message_ordinal UNIQUE (run_id, ordinal),
    CONSTRAINT ck_agent_message_counts CHECK (revision > 0 AND ordinal > 0),
    CONSTRAINT ck_agent_message_status CHECK (status IN ('streaming','completed','incomplete')),
    CONSTRAINT ck_agent_message_channel CHECK ((channel = 'conversation' AND role IN ('user','assistant') AND public_content IS NOT NULL AND private_content IS NULL) OR (channel = 'context' AND role IN ('system','user','assistant','tool') AND public_content IS NULL AND private_content IS NOT NULL)),
    CONSTRAINT fk_agent_message_step FOREIGN KEY(run_id, step_id) REFERENCES agent_step (run_id, id),
    CONSTRAINT fk_agent_message_attempt FOREIGN KEY(run_id, attempt_id) REFERENCES agent_attempt (run_id, id),
    FOREIGN KEY(run_id) REFERENCES agent_run (id)
);

CREATE UNIQUE INDEX uq_agent_message_conversation ON agent_message (run_id, role) WHERE channel = 'conversation';

CREATE TABLE agent_demo_effect (
    action_id UUID NOT NULL,
    campaign_key TEXT NOT NULL,
    delta_cent BIGINT NOT NULL,
    proposal_sha256 VARCHAR(64) NOT NULL,
    committed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (action_id),
    FOREIGN KEY(action_id) REFERENCES agent_action (id)
);

CREATE TABLE model_attempt (
    id UUID NOT NULL,
    call_id UUID NOT NULL,
    number INTEGER NOT NULL,
    provider_id UUID NOT NULL,
    config_version INTEGER NOT NULL,
    binding_version INTEGER NOT NULL,
    requested_model TEXT NOT NULL,
    status VARCHAR(16) NOT NULL,
    origin VARCHAR(16) NOT NULL,
    request_content BYTEA,
    output_content BYTEA,
    output_sha256 VARCHAR(64),
    sent BOOLEAN NOT NULL,
    outcome_unknown BOOLEAN NOT NULL,
    cleanup_confirmed BOOLEAN NOT NULL,
    usage JSONB NOT NULL,
    reserved_tokens BIGINT NOT NULL,
    reserved_cost_microusd BIGINT NOT NULL,
    actual_cost_microusd BIGINT,
    upstream_request_id TEXT,
    error_code VARCHAR(80),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    dispatched_at TIMESTAMP WITH TIME ZONE,
    finished_at TIMESTAMP WITH TIME ZONE,
    duration_ms BIGINT,
    PRIMARY KEY (id),
    CONSTRAINT uq_model_attempt_number UNIQUE (call_id, number),
    CONSTRAINT ck_model_attempt_counts CHECK (number > 0 AND reserved_tokens >= 0 AND reserved_cost_microusd >= 0),
    CONSTRAINT ck_model_attempt_status CHECK (status IN ('prepared','dispatched','completed','failed','canceled','incomplete','unknown')),
    FOREIGN KEY(call_id) REFERENCES model_call (call_id),
    FOREIGN KEY(provider_id) REFERENCES model_provider (id)
);

CREATE INDEX ix_model_attempt_call ON model_attempt (call_id, created_at);

ALTER TABLE agent_run ADD CONSTRAINT fk_agent_run_checkpoint FOREIGN KEY(id, checkpoint_no) REFERENCES agent_checkpoint (run_id, number) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE agent_step ADD CONSTRAINT fk_agent_step_accepted FOREIGN KEY(id, accepted_attempt_id) REFERENCES agent_attempt (step_id, id) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE model_call ADD COLUMN run_id UUID;

ALTER TABLE model_call ADD COLUMN agent_attempt_id UUID;

ALTER TABLE model_call ADD COLUMN input_message_refs JSON;

ALTER TABLE model_call ADD COLUMN request_content BYTEA;

ALTER TABLE model_call ADD COLUMN output_content BYTEA;

ALTER TABLE model_call ADD COLUMN content_status VARCHAR(20) DEFAULT 'not_captured' NOT NULL;

ALTER TABLE model_call ADD CONSTRAINT fk_model_call_agent_attempt FOREIGN KEY(run_id, agent_attempt_id) REFERENCES agent_attempt (run_id, id);

ALTER TABLE model_call ADD CONSTRAINT ck_model_call_run CHECK ((run_id IS NULL) = (agent_attempt_id IS NULL));

CREATE INDEX ix_model_call_run ON model_call (run_id, started_at);

INSERT INTO model_attempt (
    id, call_id, number, provider_id, config_version, binding_version, requested_model,
    status, origin, sent, outcome_unknown, cleanup_confirmed, usage,
    reserved_tokens, reserved_cost_microusd, upstream_request_id, error_code,
    created_at, dispatched_at, finished_at, duration_ms
)
SELECT
    CASE WHEN a.value->>'attempt_id' ~* '^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$'
      THEN (a.value->>'attempt_id')::uuid
      ELSE md5(c.call_id::text || ':legacy:' || a.ordinality::text)::uuid END,
    c.call_id, a.ordinality::int, c.provider_id, c.config_version, c.binding_version,
    c.requested_model,
    CASE WHEN a.value->>'status' IN ('completed','failed','canceled','incomplete')
      THEN a.value->>'status' ELSE 'unknown' END,
    'legacy_summary', COALESCE((a.value->>'sent')::boolean, false),
    COALESCE((a.value->>'upstream_outcome_unknown')::boolean, true),
    COALESCE((a.value->>'cleanup_confirmed')::boolean, false),
    COALESCE(a.value->'usage', '{}'::jsonb), 0, 0,
    a.value->>'upstream_request_id', a.value->>'error_code', c.started_at,
    CASE WHEN pg_input_is_valid(a.value->>'started_at', 'timestamptz')
      THEN (a.value->>'started_at')::timestamptz ELSE NULL END,
    c.finished_at,
    CASE WHEN a.value->>'duration_ms' ~ '^[0-9]{1,12}$'
      THEN (a.value->>'duration_ms')::bigint ELSE NULL END
FROM model_call c CROSS JOIN LATERAL jsonb_array_elements(
    CASE WHEN jsonb_typeof(c.execution::jsonb->'attempts') = 'array'
      THEN c.execution::jsonb->'attempts' ELSE '[]'::jsonb END
) WITH ORDINALITY AS a(value, ordinality);

UPDATE alembic_version SET version_num='0009' WHERE alembic_version.version_num = '0008';

-- Running upgrade 0009 -> 0010

CREATE TABLE agent_tenant_schedule (
    tenant_id UUID PRIMARY KEY,
    last_claimed_at TIMESTAMPTZ
);
CREATE TABLE agent_run_job (
    run_id UUID PRIMARY KEY REFERENCES agent_run(id),
    tenant_id UUID NOT NULL REFERENCES agent_tenant_schedule(tenant_id),
    status VARCHAR(16) NOT NULL,
    ready_at TIMESTAMPTZ,
    first_claimed_at TIMESTAMPTZ,
    worker_id VARCHAR(64),
    worker_boot_id UUID,
    lease_expires_at TIMESTAMPTZ,
    claim_count INTEGER NOT NULL,
    CONSTRAINT ck_agent_job_status
      CHECK (status IN ('ready','leased','reclaiming','parked','done')),
    CONSTRAINT ck_agent_job_claim_count CHECK (claim_count >= 0),
    CONSTRAINT ck_agent_job_ready CHECK (status != 'ready' OR ready_at IS NOT NULL),
    CONSTRAINT ck_agent_job_lease CHECK (
        (status IN ('leased','reclaiming') AND worker_id IS NOT NULL
         AND worker_boot_id IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR (status NOT IN ('leased','reclaiming') AND worker_id IS NULL
            AND worker_boot_id IS NULL AND lease_expires_at IS NULL)
    )
);
CREATE INDEX ix_agent_job_ready ON agent_run_job(tenant_id, ready_at, run_id)
    WHERE status = 'ready';
CREATE INDEX ix_agent_job_expiry ON agent_run_job(lease_expires_at) WHERE status = 'leased';
CREATE UNIQUE INDEX uq_agent_job_worker ON agent_run_job(worker_id)
    WHERE status::text = ANY (ARRAY['leased','reclaiming']::text[]);;

UPDATE alembic_version SET version_num='0010' WHERE alembic_version.version_num = '0009';

-- Running upgrade 0010 -> 0011

ALTER TABLE agent_session
    ADD COLUMN title_status VARCHAR(12) NOT NULL DEFAULT 'fallback',
    ADD COLUMN title_attempts INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN title_next_at TIMESTAMPTZ,
    ADD COLUMN deleted_at TIMESTAMPTZ,
    ADD CONSTRAINT ck_agent_session_title_status
        CHECK (title_status IN ('fallback','pending','generated','manual')),
    ADD CONSTRAINT ck_agent_session_title_job
        CHECK (title_attempts BETWEEN 0 AND 2
            AND ((title_status = 'pending') = (title_next_at IS NOT NULL))
            AND (deleted_at IS NULL OR title_status != 'pending'));
CREATE INDEX ix_agent_session_title_ready ON agent_session(title_next_at, id)
    WHERE title_status = 'pending';;

UPDATE alembic_version SET version_num='0011' WHERE alembic_version.version_num = '0010';

-- Running upgrade 0011 -> 0012

ALTER TABLE workflow_asset
    ADD COLUMN description VARCHAR(500),
    ADD COLUMN parameters JSONB,
    ADD CONSTRAINT ck_workflow_asset_tool_definition CHECK (
        (entry_contract = 'agent_workflow@1'
            AND description IS NOT NULL AND length(btrim(description)) > 0
            AND parameters IS NOT NULL AND jsonb_typeof(parameters) = 'object')
        OR (entry_contract <> 'agent_workflow@1' AND description IS NULL AND parameters IS NULL)
    );;

UPDATE alembic_version SET version_num='0012' WHERE alembic_version.version_num = '0011';

-- Running upgrade 0012 -> 0013

ALTER TABLE model_provider ADD COLUMN generation_profile JSONB;

UPDATE alembic_version SET version_num='0013' WHERE alembic_version.version_num = '0012';

-- Running upgrade 0013 -> 0014

ALTER TABLE workflow_asset ADD COLUMN deleted_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE workflow_asset DROP CONSTRAINT uq_workflow_asset_scope_script;

CREATE UNIQUE INDEX uq_workflow_asset_scope_script ON workflow_asset
        (tenant_id, workspace_id, owner_user_id, runner_api_version, entry_contract, script_sha256)
        WHERE deleted_at IS NULL;

UPDATE alembic_version SET version_num='0014' WHERE alembic_version.version_num = '0013';

-- Running upgrade 0014 -> 0015

DO $switch$
        BEGIN
            IF NOT pg_try_advisory_xact_lock(985001) THEN
                RAISE EXCEPTION 'Stop the Agent execution owners before migrating to 0015';
            END IF;
        END;
        $switch$;

CREATE TABLE agent_runtime_control (
            key VARCHAR(24) PRIMARY KEY,
            mode VARCHAR(16),
            policy_sha256 VARCHAR(64),
            holder_id UUID,
            generation BIGINT DEFAULT 0 NOT NULL,
            expires_at TIMESTAMP WITH TIME ZONE
        );

ALTER TABLE agent_runtime_control ENABLE ROW LEVEL SECURITY;

CREATE POLICY runtime_control_read ON agent_runtime_control FOR SELECT USING (true);

CREATE POLICY runtime_control_write ON agent_runtime_control FOR UPDATE
        USING (key = 'scheduler' OR current_user <> 'compass_agent_scheduler')
        WITH CHECK (key = 'scheduler' OR current_user <> 'compass_agent_scheduler');

INSERT INTO agent_runtime_control (key, mode)
        VALUES ('execution', 'internal'), ('scheduler', NULL);

ALTER TABLE agent_command ALTER COLUMN session_id DROP NOT NULL,
        ADD CONSTRAINT ck_agent_command_schedule_scope CHECK (
            (kind = 'schedule' AND session_id IS NULL AND run_id IS NULL)
            OR (kind <> 'schedule' AND session_id IS NOT NULL)
        );

ALTER TABLE agent_run_job
        ADD COLUMN recovery_token UUID,
        ADD COLUMN recovery_expires_at TIMESTAMP WITH TIME ZONE,
        ADD COLUMN active_since TIMESTAMP WITH TIME ZONE;

ALTER TABLE agent_run
        ADD COLUMN publish_token UUID,
        ADD COLUMN publish_expires_at TIMESTAMP WITH TIME ZONE,
        ADD COLUMN publish_initialized BOOLEAN DEFAULT false NOT NULL,
        ADD COLUMN publish_generation BIGINT DEFAULT 0 NOT NULL;

CREATE TABLE agent_schedule (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            workspace_id UUID NOT NULL,
            owner_user_id UUID NOT NULL,
            name VARCHAR(120) NOT NULL,
            cron VARCHAR(120) NOT NULL,
            timezone VARCHAR(128) NOT NULL,
            input_ciphertext BYTEA NOT NULL,
            status VARCHAR(12) NOT NULL,
            revision BIGINT NOT NULL,
            next_fire_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT ck_agent_schedule_state CHECK (
                status IN ('enabled','disabled','deleted') AND revision > 0
                AND ((status = 'enabled') = (next_fire_at IS NOT NULL))
            )
        );

CREATE INDEX ix_agent_schedule_owner ON agent_schedule (tenant_id, workspace_id, owner_user_id, id);

CREATE INDEX ix_agent_schedule_due ON agent_schedule (next_fire_at, id) WHERE status = 'enabled';

CREATE TABLE agent_schedule_trigger (
            id UUID PRIMARY KEY,
            schedule_id UUID NOT NULL REFERENCES agent_schedule(id),
            schedule_revision BIGINT NOT NULL,
            scheduled_at TIMESTAMP WITH TIME ZONE NOT NULL,
            detected_at TIMESTAMP WITH TIME ZONE NOT NULL,
            coalesced_from_at TIMESTAMP WITH TIME ZONE,
            input_ciphertext BYTEA,
            delivery_status VARCHAR(20) NOT NULL,
            reason_code VARCHAR(80),
            delivery_attempts INTEGER DEFAULT 0 NOT NULL,
            delivery_deadline_at TIMESTAMP WITH TIME ZONE,
            next_attempt_at TIMESTAMP WITH TIME ZONE,
            delivery_token UUID,
            delivery_generation BIGINT,
            delivery_expires_at TIMESTAMP WITH TIME ZONE,
            run_id UUID REFERENCES agent_run(id),
            accepted_at TIMESTAMP WITH TIME ZONE,
            observed_run_status VARCHAR(16),
            observed_run_version BIGINT,
            observed_reason_code VARCHAR(80),
            observed_at TIMESTAMP WITH TIME ZONE,
            finished_at TIMESTAMP WITH TIME ZONE,
            CONSTRAINT uq_agent_trigger_slot UNIQUE (schedule_id, scheduled_at),
            CONSTRAINT uq_agent_trigger_run UNIQUE (run_id),
            CONSTRAINT ck_agent_trigger_state CHECK (
                delivery_status IN ('pending','dispatching','retry_wait','reconcile_pending',
                                    'submitted','delivery_failed','skipped')
                AND delivery_attempts BETWEEN 0 AND 8
                AND ((delivery_status = 'submitted') = (run_id IS NOT NULL))
                AND ((run_id IS NOT NULL) = (accepted_at IS NOT NULL))
            )
        );

CREATE INDEX ix_agent_trigger_history ON agent_schedule_trigger
        (schedule_id, scheduled_at, id);

CREATE INDEX ix_agent_trigger_delivery ON agent_schedule_trigger
        (next_attempt_at, scheduled_at, id)
        WHERE delivery_status::text = ANY (ARRAY['pending','retry_wait','dispatching']::text[]);

CREATE INDEX ix_agent_trigger_reconcile ON agent_schedule_trigger
        (next_attempt_at, scheduled_at, id) WHERE delivery_status = 'reconcile_pending';

CREATE INDEX ix_agent_trigger_sync ON agent_schedule_trigger
        (observed_at, id) WHERE delivery_status = 'submitted' AND finished_at IS NULL;

CREATE VIEW agent_scheduled_run_summary WITH (security_barrier = true) AS
        SELECT run.id, run.version, run.status, run.reason_code, run.finished_at
        FROM agent_run AS run
        JOIN agent_schedule_trigger AS trigger ON trigger.run_id = run.id;

UPDATE alembic_version SET version_num='0015' WHERE alembic_version.version_num = '0014';

-- Running upgrade 0015 -> 0016

CREATE TABLE prompt_file (
        path TEXT NOT NULL,
        portable_key TEXT NOT NULL,
        origin TEXT NOT NULL,
        edit_rev BIGINT NOT NULL,
        max_version BIGINT NOT NULL,
        active_epoch BIGINT NOT NULL,
        draft_body TEXT,
        draft_base_version BIGINT,
        draft_base_epoch BIGINT,
        last_import_body TEXT,
        last_import_hash CHAR(64),
        updated_by UUID NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
        PRIMARY KEY (path),
        CONSTRAINT uq_prompt_file_portable UNIQUE (portable_key),
        CONSTRAINT ck_prompt_origin CHECK (origin IN ('bundled','online')),
        CONSTRAINT ck_prompt_counters CHECK
        (edit_rev >= 1 AND max_version >= 0 AND active_epoch >= 0),
        CONSTRAINT ck_prompt_draft CHECK
        ((draft_body IS NULL AND draft_base_version IS NULL AND draft_base_epoch IS NULL)
         OR (draft_body IS NOT NULL AND draft_base_epoch IS NOT NULL)),
        CONSTRAINT ck_prompt_import CHECK ((last_import_body IS NULL) = (last_import_hash IS NULL))
        );

CREATE TABLE prompt_version (
        path TEXT NOT NULL,
        version BIGINT NOT NULL,
        body TEXT NOT NULL,
        byte_count INTEGER NOT NULL,
        sha256 CHAR(64) NOT NULL,
        created_by UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        note TEXT NOT NULL,
        PRIMARY KEY (path, version),
        CONSTRAINT ck_prompt_version CHECK (version > 0 AND byte_count > 0),
        FOREIGN KEY(path) REFERENCES prompt_file (path)
        );

CREATE TABLE prompt_generation (
        id BIGINT GENERATED BY DEFAULT AS IDENTITY,
        parent_id BIGINT,
        manifest JSONB NOT NULL,
        manifest_digest CHAR(64) NOT NULL,
        policy_version TEXT NOT NULL,
        policy_digest CHAR(64) NOT NULL,
        action TEXT NOT NULL,
        snapshot_no BIGINT,
        restored_from_id BIGINT,
        created_by UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        note TEXT NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT uq_prompt_snapshot UNIQUE (snapshot_no),
        CONSTRAINT ck_prompt_snapshot CHECK
        ((action = 'file' AND snapshot_no IS NULL)
         OR (action IN ('all','restore') AND snapshot_no > 0 AND snapshot_no IS NOT NULL)),
        CONSTRAINT ck_prompt_restore CHECK ((action = 'restore') = (restored_from_id IS NOT NULL)),
        FOREIGN KEY(parent_id) REFERENCES prompt_generation (id),
        FOREIGN KEY(restored_from_id) REFERENCES prompt_generation (id)
        );

CREATE TABLE prompt_head (
        id SMALLINT NOT NULL,
        generation BIGINT,
        last_snapshot_no BIGINT NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_prompt_singleton CHECK (id = 1),
        FOREIGN KEY(generation) REFERENCES prompt_generation (id)
        );

CREATE TABLE prompt_command (
        actor_id UUID NOT NULL,
        request_id UUID NOT NULL,
        action TEXT NOT NULL,
        input_hash CHAR(64) NOT NULL,
        receipt JSONB NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        PRIMARY KEY (actor_id, request_id)
        );

INSERT INTO prompt_head (id,generation,last_snapshot_no) VALUES (1,NULL,0);

UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';

ALTER TABLE agent_step ADD COLUMN prepared_context BYTEA;

ALTER TABLE agent_message ADD COLUMN source_refs JSONB;

ALTER TABLE agent_artifact DROP CONSTRAINT ck_agent_artifact_type;

ALTER TABLE agent_artifact ADD CONSTRAINT ck_agent_artifact_type CHECK
        (media_type IN ('image/png','text/csv','application/json','text/markdown'));

UPDATE alembic_version SET version_num='0016' WHERE alembic_version.version_num = '0015';

-- Running upgrade 0016 -> 0017

CREATE TABLE semantic_run_binding (
          run_id uuid PRIMARY KEY REFERENCES agent_run(id), tenant_id uuid NOT NULL,
          workspace_id uuid NOT NULL, catalog_kind varchar(20) NOT NULL,
          manifest_hash varchar(64) NOT NULL, partition_releases jsonb NOT NULL,
          bound_at timestamptz NOT NULL);

CREATE TABLE semantic_metric_offer (
          offer_id uuid PRIMARY KEY, session_id uuid NOT NULL REFERENCES agent_session(id),
          run_id uuid NOT NULL REFERENCES agent_run(id), owner_id uuid NOT NULL,
          kind varchar(24) NOT NULL, status varchar(24) NOT NULL, private_payload bytea NOT NULL,
          expires_at timestamptz NOT NULL);

CREATE INDEX ix_semantic_metric_offer_session_id ON semantic_metric_offer(session_id);

UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';

UPDATE alembic_version SET version_num='0017' WHERE alembic_version.version_num = '0016';

-- Running upgrade 0017 -> 0018

LOCK TABLE semantic_run_binding IN SHARE MODE;
        DO $guard$
        BEGIN
            IF EXISTS (
                SELECT FROM semantic_run_binding b JOIN agent_run r ON r.id=b.run_id
                WHERE (r.config_snapshot #> '{contextRuntime,registry,manifest}')
                    IS DISTINCT FROM to_jsonb(b.manifest_hash)
                   OR (r.config_snapshot #> '{contextRuntime,registry,pins}')
                    IS DISTINCT FROM b.partition_releases
            ) THEN
                RAISE EXCEPTION 'Registry binding differs from Run snapshot';
            END IF;
        END
        $guard$;

DROP TABLE semantic_run_binding;

UPDATE alembic_version SET version_num='0018' WHERE alembic_version.version_num = '0017';

-- Running upgrade 0018 -> 0019

CREATE TABLE agent_goal (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL REFERENCES agent_session(id),
            revision integer NOT NULL, status text NOT NULL,
            reason_code varchar(40), contract jsonb NOT NULL, budget jsonb NOT NULL,
            runtime_state jsonb NOT NULL, rounds_started integer NOT NULL,
            tokens_used bigint NOT NULL, cost_used_microusd bigint NOT NULL,
            ledger_revision integer NOT NULL, last_settled_ordinal integer NOT NULL,
            retry_after timestamptz, created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL, ended_at timestamptz,
            CONSTRAINT ck_goal_status CHECK (status IN
                ('active','paused','blocked','budget_limited','completed','canceled')),
            CONSTRAINT ck_goal_counts CHECK (revision>0 AND rounds_started>=0
                AND tokens_used>=0 AND cost_used_microusd>=0 AND ledger_revision>=0
                AND last_settled_ordinal>=0)
        );

CREATE UNIQUE INDEX uq_agent_goal_open ON agent_goal(session_id) WHERE status IN ('active','paused','blocked','budget_limited');

CREATE INDEX ix_agent_goal_open_status ON agent_goal(status) WHERE status IN ('active','paused','blocked','budget_limited');

CREATE TABLE agent_goal_entry (
            goal_id uuid NOT NULL REFERENCES agent_goal(id),
            entry_key varchar(200) NOT NULL, kind varchar(16) NOT NULL,
            status varchar(16) NOT NULL, private_body bytea NOT NULL,
            updated_at timestamptz NOT NULL, PRIMARY KEY(goal_id,entry_key),
            CONSTRAINT ck_goal_entry_kind CHECK (kind IN
                ('query','effect','conclusion','todo','failure','delivery')),
            CONSTRAINT ck_goal_entry_status CHECK (status IN
                ('open','done','stale','conflict','dropped'))
        );

UPDATE alembic_version SET version_num='0019' WHERE alembic_version.version_num = '0018';

-- Running upgrade 0019 -> 0020

CREATE TABLE context_decision_summary (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            step_id uuid NOT NULL,
            call_id uuid,
            trace_id varchar(64),
            snapshot_ref varchar(64),
            scene_id varchar(64) NOT NULL,
            task varchar(32) NOT NULL,
            phase varchar(32) NOT NULL,
            policy_digest varchar(64) NOT NULL,
            prompt_generation integer NOT NULL,
            semantic_version varchar(64),
            duration_ms integer NOT NULL,
            tokens_candidate integer NOT NULL,
            tokens_selected integer NOT NULL,
            tokens_after_compaction integer NOT NULL,
            token_limit integer NOT NULL,
            cache_hit_tokens integer,
            candidate_count integer NOT NULL,
            selected_count integer NOT NULL,
            omitted_count integer NOT NULL,
            security_blocked_count integer NOT NULL,
            redacted_count integer NOT NULL,
            compaction_applied boolean NOT NULL,
            status varchar(32) NOT NULL,
            error_code varchar(64),
            source_breakdown_json jsonb NOT NULL,
            funnel_json jsonb NOT NULL,
            decisions_json jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );

CREATE INDEX idx_ctx_summary_tenant_created ON context_decision_summary (tenant_id, workspace_id, created_at);

CREATE INDEX idx_ctx_summary_run_step ON context_decision_summary (tenant_id, run_id, created_at);

CREATE INDEX idx_ctx_summary_policy_scene ON context_decision_summary (tenant_id, scene_id, policy_digest, created_at);

CREATE TABLE context_snapshot (
            snapshot_ref varchar(64) PRIMARY KEY,
            tenant_id uuid NOT NULL,
            workspace_id uuid NOT NULL,
            run_id uuid NOT NULL,
            step_id uuid NOT NULL,
            content_sha256 varchar(64) NOT NULL,
            min_trust_level varchar(16) NOT NULL,
            access_scope_json jsonb NOT NULL,
            data_classification varchar(32) NOT NULL,
            ciphertext bytea NOT NULL,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );

CREATE INDEX idx_ctx_snapshot_tenant_run ON context_snapshot (tenant_id, workspace_id, run_id);

CREATE INDEX idx_ctx_snapshot_expires ON context_snapshot (expires_at);

CREATE TABLE context_security_event (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            workspace_id uuid NOT NULL,
            actor_id uuid,
            run_id uuid,
            step_id uuid,
            trace_id varchar(64),
            event_type varchar(32) NOT NULL,
            action varchar(16) NOT NULL,
            rule_code varchar(64) NOT NULL,
            hit_count integer NOT NULL,
            source_kind varchar(32),
            trust_level varchar(16),
            target_ref varchar(128),
            metadata_json jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );

CREATE INDEX idx_ctx_sec_tenant_time ON context_security_event (tenant_id, workspace_id, created_at);

CREATE INDEX idx_ctx_sec_event_type ON context_security_event (tenant_id, event_type, created_at);

CREATE TABLE context_badcase (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            workspace_id uuid NOT NULL,
            created_by uuid NOT NULL,
            run_id uuid NOT NULL,
            step_id uuid NOT NULL,
            snapshot_ref varchar(64) REFERENCES context_snapshot(snapshot_ref) NOT NULL,
            scene_id varchar(64) NOT NULL,
            root_cause_category varchar(32) NOT NULL,
            title varchar(160) NOT NULL,
            note text,
            policy_digest varchar(64) NOT NULL,
            prompt_generation integer NOT NULL,
            semantic_version varchar(64),
            baseline_metrics_json jsonb NOT NULL,
            status varchar(24) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );

CREATE INDEX idx_ctx_badcase_tenant_created ON context_badcase (tenant_id, workspace_id, created_at);

UPDATE alembic_version SET version_num='0020' WHERE alembic_version.version_num = '0019';

-- Running upgrade 0020 -> 0021

UPDATE alembic_version SET version_num='0021' WHERE alembic_version.version_num = '0020';

-- Running upgrade 0021 -> 0022

CREATE TABLE plugin_catalog_item (
 id uuid PRIMARY KEY, slug varchar(40) NOT NULL
 CONSTRAINT ck_plugin_slug CHECK(slug ~ '^[a-z][a-z0-9_]{2,39}$'),
 asset_type varchar(24) NOT NULL DEFAULT 'mcp_remote'
 CONSTRAINT ck_plugin_type CHECK(asset_type='mcp_remote'),
 source varchar(24) NOT NULL, visibility varchar(24) NOT NULL, owner_tenant_id uuid,
 name varchar(80) NOT NULL, summary varchar(300) NOT NULL, endpoint varchar(2048) NOT NULL,
 auth_type varchar(12) NOT NULL, status varchar(24) NOT NULL,
 discovered_tools_json jsonb NOT NULL, last_check_json jsonb, review_comment text,
 revision integer NOT NULL CONSTRAINT ck_plugin_revision CHECK(revision>0),
 created_by_user_id uuid NOT NULL, reviewed_by_user_id uuid,
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 CONSTRAINT ck_plugin_status CHECK(status in ('draft','pending_review','published','disabled')),
 CONSTRAINT ck_plugin_scope CHECK(visibility in ('tenant_private','platform_public')
 and (visibility='platform_public' or owner_tenant_id is not null))
);

CREATE UNIQUE INDEX uq_plugin_public_slug ON plugin_catalog_item(slug) WHERE visibility='platform_public';

CREATE UNIQUE INDEX uq_plugin_private_slug ON plugin_catalog_item(owner_tenant_id,slug) WHERE visibility='tenant_private';

ALTER TABLE mcp_connection
 ADD COLUMN source varchar(16) NOT NULL DEFAULT 'custom',
 ADD COLUMN catalog_item_id uuid CONSTRAINT fk_mcp_catalog REFERENCES plugin_catalog_item(id),
 ADD COLUMN loading_mode varchar(16) NOT NULL DEFAULT 'auto',
 ADD COLUMN check_status varchar(16) NOT NULL DEFAULT 'passed',
 ADD COLUMN last_check_json jsonb;

ALTER TABLE mcp_connection
 ALTER loading_mode SET DEFAULT 'deferred',
 ALTER check_status SET DEFAULT 'unverified';

UPDATE alembic_version SET version_num='0022' WHERE alembic_version.version_num = '0021';

-- Running upgrade 0022 -> 0023

ALTER TABLE context_decision_summary
 ADD COLUMN skill_trigger_mode varchar(24) NOT NULL DEFAULT 'none'
 CONSTRAINT ck_context_skill_mode CHECK (skill_trigger_mode
 IN ('none','slash_manual','scene_hinted','model_auto')),
 ADD COLUMN active_skill_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
 ADD COLUMN skill_tokens integer NOT NULL DEFAULT 0;
ALTER TABLE context_decision_summary
 ALTER COLUMN skill_trigger_mode DROP DEFAULT,
 ALTER COLUMN active_skill_ids DROP DEFAULT,
 ALTER COLUMN skill_tokens DROP DEFAULT;
CREATE INDEX idx_ctx_summary_tenant_skill
 ON context_decision_summary (tenant_id, workspace_id, created_at, skill_trigger_mode);
UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';;

UPDATE alembic_version SET version_num='0023' WHERE alembic_version.version_num = '0022';

-- Running upgrade 0023 -> 0024

CREATE TABLE dashboard_asset (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    title VARCHAR(160) NOT NULL,
    category VARCHAR(32) NOT NULL,
    status VARCHAR(16) NOT NULL,
    spec_json JSONB NOT NULL,
    bindings_json JSONB NOT NULL,
    summary_json JSONB NOT NULL,
    spec_revision INTEGER DEFAULT '1' NOT NULL,
    query_revision INTEGER DEFAULT '1' NOT NULL,
    refresh_health VARCHAR(24) DEFAULT 'healthy' NOT NULL,
    validation_warnings_json JSONB,
    skill_name VARCHAR(64) NOT NULL,
    skill_version VARCHAR(32) NOT NULL,
    validation_receipt VARCHAR(64) NOT NULL,
    plan_ciphertext BYTEA,
    daily BOOLEAN DEFAULT 'false' NOT NULL,
    refreshed_at TIMESTAMP WITH TIME ZONE,
    expires_at TIMESTAMP WITH TIME ZONE,
    source_run_id UUID NOT NULL,
    source_session_id UUID NOT NULL,
    created_by_user_id UUID NOT NULL,
    learned_version_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    published_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);
CREATE INDEX idx_dashboard_asset_scope_cat ON dashboard_asset
    (tenant_id, workspace_id, category, status, published_at DESC);
CREATE TABLE dashboard_dataset_point (
    id BIGSERIAL NOT NULL,
    dashboard_id UUID NOT NULL,
    dataset_id VARCHAR(64) NOT NULL,
    stat_date DATE NOT NULL,
    dims_json JSONB NOT NULL,
    dims_hash VARCHAR(32) NOT NULL,
    metrics_json JSONB NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_dashboard_point_key UNIQUE (dashboard_id, dataset_id, stat_date, dims_hash),
    FOREIGN KEY(dashboard_id) REFERENCES dashboard_asset (id) ON DELETE CASCADE
);
CREATE INDEX idx_dashboard_point_dims_gin ON dashboard_dataset_point USING gin
    (dims_json jsonb_path_ops);
CREATE INDEX idx_dashboard_point_range ON dashboard_dataset_point
    (dashboard_id, dataset_id, stat_date DESC);
CREATE TABLE dashboard_dataset_snapshot (
    id UUID NOT NULL,
    dashboard_id UUID NOT NULL,
    dataset_id VARCHAR(64) NOT NULL,
    as_of_date DATE NOT NULL,
    schema_json JSONB NOT NULL,
    rows_json JSONB NOT NULL,
    row_count INTEGER NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_dashboard_snapshot_key UNIQUE (dashboard_id, dataset_id, as_of_date),
    FOREIGN KEY(dashboard_id) REFERENCES dashboard_asset (id) ON DELETE CASCADE
);
CREATE TABLE report_asset (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    dashboard_id UUID NOT NULL,
    status VARCHAR(16) NOT NULL,
    title VARCHAR(160) NOT NULL,
    excerpt VARCHAR(300) NOT NULL,
    markdown_body TEXT NOT NULL,
    source_run_id UUID NOT NULL,
    source_session_id UUID NOT NULL,
    created_by_user_id UUID NOT NULL,
    learned_version_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    published_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_report_dashboard UNIQUE (dashboard_id),
    FOREIGN KEY(dashboard_id) REFERENCES dashboard_asset (id) ON DELETE CASCADE
);
CREATE INDEX idx_report_asset_scope ON report_asset
    (tenant_id, workspace_id, status, published_at DESC);
CREATE TABLE skill_learned_version (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    skill_name VARCHAR(64) NOT NULL,
    file_key VARCHAR(64) NOT NULL,
    version_no INTEGER NOT NULL,
    parent_version_id UUID,
    is_active BOOLEAN DEFAULT 'false' NOT NULL,
    content TEXT NOT NULL,
    content_sha256 VARCHAR(64) NOT NULL,
    token_count INTEGER NOT NULL,
    diff_unified TEXT NOT NULL,
    signal_source VARCHAR(24) NOT NULL,
    source_run_id UUID,
    actor_user_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_skill_learned_ver UNIQUE
    (tenant_id, workspace_id, skill_name, file_key, version_no)
);
CREATE UNIQUE INDEX uq_skill_learned_active ON skill_learned_version
    (tenant_id, workspace_id, skill_name, file_key) WHERE is_active = true;
CREATE TABLE skill_evolution_job (
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    skill_name VARCHAR(64) NOT NULL,
    source_run_id UUID NOT NULL,
    source_trace_id VARCHAR(64),
    signal_source VARCHAR(24) NOT NULL,
    signal_hash VARCHAR(64) NOT NULL,
    payload_json JSONB NOT NULL,
    actor_user_id UUID NOT NULL,
    status VARCHAR(16) NOT NULL,
    attempts INTEGER DEFAULT '0' NOT NULL,
    lease_owner VARCHAR(64),
    lease_until TIMESTAMP WITH TIME ZONE,
    last_error TEXT,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_skill_evo_job_dedup UNIQUE
    (tenant_id, workspace_id, skill_name, source_run_id, signal_hash)
);
CREATE INDEX ix_skill_job_pending ON skill_evolution_job (status, created_at);
UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';;

UPDATE alembic_version SET version_num='0024' WHERE alembic_version.version_num = '0023';
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON demo_daily_sales TO compass_agent_runtime;
GRANT SELECT ON alembic_version TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON model_provider, model_call TO compass_agent_runtime;
GRANT SELECT, INSERT ON model_change TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON data_connection TO compass_agent_runtime;
GRANT SELECT, INSERT ON workflow_asset TO compass_agent_runtime;
GRANT UPDATE (name, status, metadata_revision, updated_at, deleted_at) ON workflow_asset TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON mcp_connection TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON sandbox_allocation TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON agent_action, agent_artifact, agent_attempt, agent_checkpoint, agent_command, agent_demo_effect, agent_message, agent_outbox, agent_run, agent_session, agent_step, agent_tool_binding, agent_wait, agent_workflow_draft, model_attempt TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON agent_run_job, agent_tenant_schedule TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON agent_schedule, agent_schedule_trigger TO compass_agent_runtime;
GRANT SELECT, UPDATE (policy_sha256, holder_id) ON agent_runtime_control TO compass_agent_runtime;
GRANT SELECT ON alembic_version, agent_runtime_control, agent_schedule,
    agent_schedule_trigger, agent_scheduled_run_summary TO compass_agent_scheduler;
GRANT UPDATE (holder_id, generation, expires_at) ON agent_runtime_control TO compass_agent_scheduler;
GRANT UPDATE (next_fire_at) ON agent_schedule TO compass_agent_scheduler;
GRANT INSERT (id, schedule_id, schedule_revision, scheduled_at, detected_at, coalesced_from_at,
    input_ciphertext, delivery_status, reason_code, delivery_deadline_at, next_attempt_at),
    UPDATE (delivery_status, reason_code, delivery_attempts, next_attempt_at, input_ciphertext,
    delivery_token, delivery_generation, delivery_expires_at, observed_run_status,
    observed_run_version, observed_reason_code, observed_at, finished_at)
    ON agent_schedule_trigger TO compass_agent_scheduler;
GRANT SELECT, INSERT ON prompt_file, prompt_version, prompt_generation, prompt_command TO compass_agent_runtime;
GRANT UPDATE (origin,edit_rev,max_version,active_epoch,draft_body,draft_base_version,
    draft_base_epoch,last_import_body,last_import_hash,updated_by,updated_at)
    ON prompt_file TO compass_agent_runtime;
GRANT SELECT, UPDATE (generation,last_snapshot_no) ON prompt_head TO compass_agent_runtime;
GRANT USAGE ON SEQUENCE prompt_generation_id_seq TO compass_agent_runtime;
GRANT SELECT, INSERT ON semantic_metric_offer TO compass_agent_runtime;
GRANT UPDATE(status,private_payload) ON semantic_metric_offer TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON agent_goal, agent_goal_entry TO compass_agent_runtime;
GRANT SELECT, INSERT ON context_decision_summary, context_snapshot,
    context_security_event, context_badcase TO compass_agent_runtime;
GRANT DELETE ON context_decision_summary, context_snapshot TO compass_agent_scheduler;
GRANT SELECT(created_at) ON context_decision_summary TO compass_agent_scheduler;
GRANT SELECT(expires_at, snapshot_ref) ON context_snapshot TO compass_agent_scheduler;
GRANT SELECT(snapshot_ref) ON context_badcase TO compass_agent_scheduler;
GRANT SELECT, INSERT, UPDATE, DELETE ON dashboard_asset,
 dashboard_dataset_point, dashboard_dataset_snapshot TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON report_asset, skill_evolution_job TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE(is_active) ON skill_learned_version TO compass_agent_runtime;
GRANT USAGE ON SEQUENCE dashboard_dataset_point_id_seq TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON plugin_catalog_item TO compass_agent_runtime;
COMMENT ON TABLE alembic_version IS 'compass:agent/main;sources={"0001": "9513f1fcaa4a4f65d43e3942745c4e794dab30b10425d31be26c427dc379d1ac", "0002": "98c56506d80e00c70a9ff542ea252d0e51fbf6aae310e61b9e21ae0dd2b72202", "0003": "fca5d24e5ec8a8d83e3e2195a42c0842e2768111b46e3046897e9e9bde199c08", "0004": "0de305dc970161bc065373d077f441277e2d2094e21e819e3f76692a74e646cb", "0005": "468a7d8025c6f10ba13c8000ced21061df5c7801f42a1d56a839471efb335f1b", "0006": "766151447cb24d33194e792156d8844eb6a20916201547089fe19c6f14f10fad", "0007": "630ab76dbf04b8b55d21b35c7befea8d4a5b7b1d191aaa721851804d356364cd", "0008": "05accae62e4747b875a9ac58757c74d068b6440ec3235c0b56059bbadf8d8b9a", "0009": "8d13979b8334ec228e9866444ef5be407f918e639b449e05765b1e1824a73528", "0010": "1ff54134ba93bdcdd35ef723c11a4bb788dc8938f1a7820681217597bf757e76", "0011": "86d1068cfaa7d78c7fde00b91f9d1308e904591b464f335507af8bfc1b5e7950", "0012": "5260c371a96a73006a9ef3cce698b7912aa9bf0f753e67d87298511ee1b8c302", "0013": "fb388e9deb8f6f9311596742b7d0b45e838fb3642f1433429b9aeffd4dceb7ac", "0014": "26a9d717852a4670de56ec5f8fb87a894b0952831f7b5dc5cfaa8d37046e4059", "0015": "74ebf595a7953b7cb74b6d10017e0cbeea7b757761f79d73fdf1952e76fe0d0b", "0016": "86df24acad54e6d13460aff8bcf98cb62be4b63d3e88e36051e385851378d63b", "0017": "104e4ef6551e47f67eb1f87bd7fd8aa5fab5b9c2efa5a248360b550912083812", "0018": "b816e6380cc49497c28bb5aff9ff07e7bf0fcbbf30fe8df81c50178d3f7c8193", "0019": "70421c65525d5bcf6d80edd275420aafd4de2c70f50705d03638b0a35303328f", "0020": "401d52e8449ed33b5d564ffae70268253d68930c131ffabb4f8ae6fbe2215eab", "0021": "5fbc28617ef25e97caffb205edcc53b95d96102b0ee62abd715cbd502d5dc1d8", "0022": "238d0a277daf7f5f2053cc2611cad38ba186eba1b2336047780256edede93781", "0023": "55f4f49c2ec5d12cb552ba1d65f2e1b464bfeddca04f02d506cb4ec87f411a39", "0024": "13e76fc1145bd552a050250d81d3d163fdac4cab446b4cf5ff4e187676306161"}';
COMMIT;
