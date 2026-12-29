"""工作区看板、预计算快照与经验版本。"""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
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
UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';
""")


def downgrade():
    raise RuntimeError("请从已验证的 0023 备份恢复到隔离库。")
