BEGIN;

-- Running upgrade 0003_hybrid_search_indexes -> 0004_memoryops_governance

ALTER TABLE public.memory_items
      ADD COLUMN hit_count bigint NOT NULL DEFAULT 0 CHECK(hit_count>=0),
      ADD COLUMN last_hit_at timestamptz,
      ADD COLUMN conflict_state text NOT NULL DEFAULT 'none'
        CHECK(conflict_state IN ('none','suspected','confirmed')),
      ADD COLUMN consolidation_run_id uuid;

    CREATE INDEX memory_ws_deleted_hash_idx ON public.memory_items
      (tenant_id,workspace_id,content_hash) WHERE status='deleted' AND scope_level='workspace';
    CREATE INDEX memory_mid_expiring_idx ON public.memory_items
      (tenant_id,workspace_id,valid_to) WHERE status='active' AND memory_tier='mid_term';
    CREATE INDEX memory_conflict_active_idx ON public.memory_items
      (tenant_id,workspace_id,updated_at) WHERE status='active' AND conflict_state<>'none';
    CREATE INDEX memory_dormant_idx ON public.memory_items
      (tenant_id,workspace_id,created_at,last_hit_at) WHERE status='active';

    CREATE TABLE public.memory_audit_events (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id varchar(128) NOT NULL,
      workspace_id varchar(128) NOT NULL, user_id varchar(128) NOT NULL, run_id varchar(128),
      memory_id uuid, stage text NOT NULL
        CHECK(stage IN ('preload','search','apply','extract','store','evolve')),
      event_type varchar(64) NOT NULL, event_key varchar(160), reason_code varchar(100),
      outcome text NOT NULL CHECK(outcome IN ('ok','skipped','degraded','rejected','error')),
      latency_ms integer CHECK(latency_ms>=0),
      payload_json jsonb NOT NULL DEFAULT '{}' CHECK(octet_length(payload_json::text)<=2048),
      created_at timestamptz NOT NULL DEFAULT statement_timestamp()
    );
    CREATE UNIQUE INDEX memory_event_once ON public.memory_audit_events
      (tenant_id,workspace_id,run_id,event_type,event_key) NULLS NOT DISTINCT
      WHERE event_key IS NOT NULL;
    CREATE INDEX memory_event_time ON public.memory_audit_events
      (tenant_id,workspace_id,created_at DESC);
    CREATE INDEX memory_event_run ON public.memory_audit_events
      (tenant_id,workspace_id,run_id,created_at);

    CREATE TABLE public.memory_consolidation_runs (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id varchar(128) NOT NULL,
      workspace_id varchar(128) NOT NULL, scope_level text NOT NULL, memory_type text NOT NULL,
      result_memory_id uuid NOT NULL UNIQUE, source_memory_ids uuid[] NOT NULL,
      source_snapshot_json jsonb NOT NULL, triggered_by varchar(128) NOT NULL,
      status text NOT NULL DEFAULT 'applied'
        CHECK(status IN ('applied','rolled_back','invalidated')),
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(), rolled_back_at timestamptz
    );
    CREATE INDEX memory_source_ids ON public.memory_consolidation_runs
      USING gin(source_memory_ids);
    CREATE TABLE public.memory_deletion_receipts (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), receipt_code text UNIQUE NOT NULL,
      tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL,
      actor_user_id varchar(128) NOT NULL, idempotency_key varchar(128) NOT NULL,
      target_scope text NOT NULL CHECK(target_scope IN ('item','run_batch')),
      target_id varchar(128) NOT NULL, scrubbed_memory_ids uuid[] NOT NULL,
      revoked_hash_count integer NOT NULL, invalidated_summary_ids uuid[] NOT NULL,
      zero_residue_verified boolean NOT NULL CHECK(zero_residue_verified),
      probe_detail_json jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      UNIQUE(tenant_id,workspace_id,idempotency_key)
    );
    CREATE INDEX memory_batch_block ON public.memory_deletion_receipts
      (tenant_id,workspace_id,target_id) WHERE target_scope='run_batch';
    CREATE TABLE public.memory_ops_incidents (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), code text UNIQUE NOT NULL,
      tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL,
      severity text NOT NULL CHECK(severity IN ('P1','P2','P3')),
      phase text NOT NULL DEFAULT 'pending_review' CHECK(phase IN
        ('pending_review','pending_auth','pending_verify','closed')),
      root_cause text NOT NULL DEFAULT 'unconfirmed',
      title text NOT NULL, detector_name text NOT NULL, ai_confidence double precision NOT NULL,
      source_run_id varchar(128), target_memory_id uuid, evidence_count integer NOT NULL DEFAULT 1,
      action_kind text NOT NULL, proposal_json jsonb NOT NULL DEFAULT '{}',
      todo_action text NOT NULL, owner_user_id varchar(128), reviewed_by varchar(128),
      reviewed_at timestamptz, authorized_by varchar(128), authorized_at timestamptz,
      baseline_reproduced boolean NOT NULL DEFAULT false,
      candidate_passed boolean NOT NULL DEFAULT false,
      replay_evidence_json jsonb NOT NULL DEFAULT '{}', history_json jsonb NOT NULL DEFAULT '[]',
      created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
      updated_at timestamptz NOT NULL DEFAULT statement_timestamp()
    );
    CREATE UNIQUE INDEX memory_incidents_open_dedup_uk ON public.memory_ops_incidents
      (tenant_id,workspace_id,target_memory_id,detector_name,
       (CASE WHEN target_memory_id IS NULL THEN source_run_id END))
      NULLS NOT DISTINCT WHERE phase<>'closed';

    CREATE TABLE public.memory_eval_runs (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id varchar(128) NOT NULL,
      workspace_id varchar(128) NOT NULL, suite_kind text NOT NULL CHECK(suite_kind IN
        ('baseline_100','rolling_30d','three_way','redteam')), version_label varchar(100) NOT NULL,
      mdrr_total integer NOT NULL CHECK(mdrr_total>0),
      mdrr_failed integer NOT NULL CHECK(mdrr_failed BETWEEN 0 AND mdrr_total),
      mbvg_score double precision NOT NULL CHECK(mbvg_score BETWEEN -100 AND 100),
      blind_distribution_json jsonb NOT NULL, blind_samples_json jsonb NOT NULL,
      stage_diagnostics_json jsonb NOT NULL, scorecard_json jsonb NOT NULL,
      redteam_results_json jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT statement_timestamp()
    );

    GRANT UPDATE(embedding,evidence_snippet,hit_count,last_hit_at,conflict_state,
      consolidation_run_id,source_run_id,source_session_id,idempotency_key)
      ON public.memory_items TO compass_memory_runtime;
    GRANT SELECT,INSERT ON public.memory_audit_events,public.memory_deletion_receipts,
      public.memory_eval_runs,public.memory_consolidation_runs,public.memory_ops_incidents
      TO compass_memory_runtime;
    GRANT UPDATE(status,source_snapshot_json,rolled_back_at)
      ON public.memory_consolidation_runs TO compass_memory_runtime;
    GRANT UPDATE(phase,root_cause,evidence_count,action_kind,proposal_json,todo_action,
      owner_user_id,reviewed_by,reviewed_at,authorized_by,authorized_at,baseline_reproduced,
      candidate_passed,replay_evidence_json,history_json,updated_at)
      ON public.memory_ops_incidents TO compass_memory_runtime;

UPDATE public.alembic_version SET version_num='0004_memoryops_governance' WHERE public.alembic_version.version_num = '0003_hybrid_search_indexes';

COMMIT;
