"""968 上下文决策、加密快照、审计与样本。"""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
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
        )
    """)
    op.execute(
        "CREATE INDEX idx_ctx_summary_tenant_created ON "
        "context_decision_summary (tenant_id, workspace_id, created_at)"
    )
    op.execute(
        "CREATE INDEX idx_ctx_summary_run_step ON "
        "context_decision_summary (tenant_id, run_id, created_at)"
    )
    op.execute(
        "CREATE INDEX idx_ctx_summary_policy_scene ON "
        "context_decision_summary (tenant_id, scene_id, policy_digest, created_at)"
    )
    op.execute("""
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
        )
    """)
    op.execute(
        "CREATE INDEX idx_ctx_snapshot_tenant_run ON "
        "context_snapshot (tenant_id, workspace_id, run_id)"
    )
    op.execute("CREATE INDEX idx_ctx_snapshot_expires ON context_snapshot (expires_at)")
    op.execute("""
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
        )
    """)
    op.execute(
        "CREATE INDEX idx_ctx_sec_tenant_time ON "
        "context_security_event (tenant_id, workspace_id, created_at)"
    )
    op.execute(
        "CREATE INDEX idx_ctx_sec_event_type ON "
        "context_security_event (tenant_id, event_type, created_at)"
    )
    op.execute("""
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
        )
    """)
    op.execute(
        "CREATE INDEX idx_ctx_badcase_tenant_created ON "
        "context_badcase (tenant_id, workspace_id, created_at)"
    )


def downgrade():
    raise RuntimeError("请从升级前备份恢复，避免丢失审计和加密快照")
