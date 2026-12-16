-- Generated from Agent Alembic migrations; do not edit.
-- owner=agent/main; feature=974; PostgreSQL 17; from=empty; to=0017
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

DO $switch$
        BEGIN
            IF NOT pg_try_advisory_xact_lock(985001) THEN
                RAISE EXCEPTION 'Stop the Agent execution owners before migrating to 0016';
            END IF;
        END;
        $switch$;

CREATE TABLE prompt_file (
            path TEXT PRIMARY KEY,
            portable_key TEXT NOT NULL,
            origin TEXT NOT NULL,
            edit_rev BIGINT NOT NULL,
            max_version BIGINT NOT NULL,
            active_epoch BIGINT NOT NULL,
            draft_body TEXT,
            draft_base_version BIGINT,
            draft_base_epoch BIGINT,
            last_import_body TEXT,
            last_import_hash VARCHAR(64),
            updated_by UUID NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT uq_prompt_file_portable_key UNIQUE (portable_key),
            CONSTRAINT ck_prompt_file_origin CHECK (origin IN ('bundled','online')),
            CONSTRAINT ck_prompt_file_counts CHECK (
                edit_rev > 0 AND max_version >= 0 AND active_epoch >= 0
            ),
            CONSTRAINT ck_prompt_file_draft CHECK (
                (draft_body IS NULL AND draft_base_version IS NULL AND draft_base_epoch IS NULL)
                OR (
                    draft_body IS NOT NULL
                    AND draft_base_epoch IS NOT NULL
                    AND draft_base_epoch >= 0
                    AND (draft_base_version IS NULL OR draft_base_version > 0)
                )
            ),
            CONSTRAINT ck_prompt_file_import CHECK (
                (last_import_body IS NULL) = (last_import_hash IS NULL)
            )
        );

CREATE TABLE prompt_version (
            path TEXT NOT NULL REFERENCES prompt_file(path),
            version BIGINT NOT NULL,
            body TEXT NOT NULL,
            byte_count INTEGER NOT NULL,
            sha256 VARCHAR(64) NOT NULL,
            created_by UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            note TEXT NOT NULL,
            PRIMARY KEY (path, version),
            CONSTRAINT ck_prompt_version_bounds CHECK (version > 0 AND byte_count > 0)
        );

CREATE INDEX ix_prompt_version_path_time ON prompt_version (path, created_at);

CREATE TABLE prompt_generation (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            parent_id BIGINT REFERENCES prompt_generation(id),
            manifest JSONB NOT NULL,
            manifest_digest VARCHAR(64) NOT NULL,
            policy_version TEXT NOT NULL,
            policy_digest VARCHAR(64) NOT NULL,
            action TEXT NOT NULL,
            snapshot_no BIGINT,
            restored_from_id BIGINT REFERENCES prompt_generation(id),
            created_by UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            note TEXT NOT NULL,
            CONSTRAINT uq_prompt_generation_snapshot_no UNIQUE (snapshot_no),
            CONSTRAINT ck_prompt_generation_action CHECK (action IN ('file','all','restore')),
            CONSTRAINT ck_prompt_generation_snapshot CHECK (
                (action = 'file' AND snapshot_no IS NULL AND restored_from_id IS NULL)
                OR (
                    action = 'all'
                    AND snapshot_no IS NOT NULL
                    AND snapshot_no > 0
                    AND restored_from_id IS NULL
                )
                OR (
                    action = 'restore'
                    AND snapshot_no IS NOT NULL
                    AND snapshot_no > 0
                    AND restored_from_id IS NOT NULL
                )
            )
        );

CREATE INDEX ix_prompt_generation_time ON prompt_generation (created_at, id);

CREATE TABLE prompt_head (
            id SMALLINT PRIMARY KEY,
            generation BIGINT REFERENCES prompt_generation(id),
            last_snapshot_no BIGINT NOT NULL,
            CONSTRAINT ck_prompt_head_singleton CHECK (id = 1 AND last_snapshot_no >= 0)
        );

INSERT INTO prompt_head (id, generation, last_snapshot_no) VALUES (1, NULL, 0);

CREATE TABLE prompt_command (
            actor_id UUID NOT NULL,
            request_id UUID NOT NULL,
            action TEXT NOT NULL,
            input_hash VARCHAR(64) NOT NULL,
            receipt JSONB NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            PRIMARY KEY (actor_id, request_id)
        );

CREATE INDEX ix_prompt_command_time ON prompt_command (created_at);

ALTER TABLE agent_step ADD COLUMN prepared_context BYTEA;

ALTER TABLE agent_message ADD COLUMN source_refs JSONB;

ALTER TABLE agent_artifact
        DROP CONSTRAINT ck_agent_artifact_type,
        ADD CONSTRAINT ck_agent_artifact_type CHECK (
            media_type IN ('image/png','text/csv','application/json','text/markdown')
        );

UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';

UPDATE alembic_version SET version_num='0016' WHERE alembic_version.version_num = '0015';

-- Running upgrade 0016 -> 0017

DO $switch$
        BEGIN
            IF NOT pg_try_advisory_xact_lock(985001) THEN
                RAISE EXCEPTION 'Stop the Agent execution owners before migrating to 0017';
            END IF;
        END;
        $switch$;

CREATE TABLE semantic_metric_offer (
            offer_id UUID PRIMARY KEY,
            session_id UUID NOT NULL REFERENCES agent_session(id),
            run_id UUID NOT NULL REFERENCES agent_run(id),
            owner_id UUID NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            private_payload BYTEA NOT NULL,
            expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT ck_semantic_metric_offer_kind CHECK (
                kind IN (
                    'query_plan','search_cursor','formal_result',
                    'open_result','choice','draft_offer'
                )
            ),
            CONSTRAINT ck_semantic_metric_offer_status CHECK (
                status IN ('active','consumed','saved','dismissed','expired','revoked')
            )
        );

CREATE INDEX ix_semantic_metric_offer_run_kind ON semantic_metric_offer (run_id, kind, status);

CREATE INDEX ix_semantic_metric_offer_session_owner ON semantic_metric_offer (session_id, owner_id, kind, status);

CREATE INDEX ix_semantic_metric_offer_expires ON semantic_metric_offer (expires_at);

UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';

UPDATE alembic_version SET version_num='0017' WHERE alembic_version.version_num = '0016';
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
GRANT UPDATE (origin, edit_rev, max_version, active_epoch, draft_body, draft_base_version,
    draft_base_epoch, last_import_body, last_import_hash, updated_by, updated_at)
    ON prompt_file TO compass_agent_runtime;
GRANT SELECT, UPDATE (generation, last_snapshot_no) ON prompt_head TO compass_agent_runtime;
GRANT USAGE, SELECT ON SEQUENCE prompt_generation_id_seq TO compass_agent_runtime;
GRANT SELECT, INSERT, UPDATE ON semantic_metric_offer TO compass_agent_runtime;
COMMENT ON TABLE alembic_version IS 'compass:agent/main;sources={"0001": "9513f1fcaa4a4f65d43e3942745c4e794dab30b10425d31be26c427dc379d1ac", "0002": "98c56506d80e00c70a9ff542ea252d0e51fbf6aae310e61b9e21ae0dd2b72202", "0003": "fca5d24e5ec8a8d83e3e2195a42c0842e2768111b46e3046897e9e9bde199c08", "0004": "0de305dc970161bc065373d077f441277e2d2094e21e819e3f76692a74e646cb", "0005": "468a7d8025c6f10ba13c8000ced21061df5c7801f42a1d56a839471efb335f1b", "0006": "766151447cb24d33194e792156d8844eb6a20916201547089fe19c6f14f10fad", "0007": "630ab76dbf04b8b55d21b35c7befea8d4a5b7b1d191aaa721851804d356364cd", "0008": "05accae62e4747b875a9ac58757c74d068b6440ec3235c0b56059bbadf8d8b9a", "0009": "8d13979b8334ec228e9866444ef5be407f918e639b449e05765b1e1824a73528", "0010": "1ff54134ba93bdcdd35ef723c11a4bb788dc8938f1a7820681217597bf757e76", "0011": "86d1068cfaa7d78c7fde00b91f9d1308e904591b464f335507af8bfc1b5e7950", "0012": "5260c371a96a73006a9ef3cce698b7912aa9bf0f753e67d87298511ee1b8c302", "0013": "fb388e9deb8f6f9311596742b7d0b45e838fb3642f1433429b9aeffd4dceb7ac", "0014": "26a9d717852a4670de56ec5f8fb87a894b0952831f7b5dc5cfaa8d37046e4059", "0015": "74ebf595a7953b7cb74b6d10017e0cbeea7b757761f79d73fdf1952e76fe0d0b", "0016": "7c841607021b7d4def9d4519ea66c3a9a7c27d648f460a15f40f35c2305f4bc0", "0017": "eb4264b08c08b972f720053dcff9e8e5e080f63b2ce615bb0b316fbc61a063f2"}';
COMMIT;
