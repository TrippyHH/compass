-- Generated from Agent Alembic migrations; do not edit.
-- owner=agent/main; feature=964; PostgreSQL 17; from=0016; to=0024
-- Apply through db:apply-sql after provision and ownership/version/checksum checks.
-- Single transaction; additive schema; restore verified backup to a new owned database.
BEGIN;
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
