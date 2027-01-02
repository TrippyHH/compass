BEGIN;

CREATE TABLE public.alembic_version (
    version_num VARCHAR(32) NOT NULL,
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001_memory_foundation

CREATE TABLE public.memory_items (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id varchar(128) NOT NULL CHECK (btrim(tenant_id) <> ''),
            workspace_id varchar(128) NOT NULL CHECK (btrim(workspace_id) <> ''),
            user_id varchar(128) NOT NULL CHECK (btrim(user_id) <> ''),
            scope_level varchar(16) NOT NULL CHECK (scope_level::text IN ('user','workspace')),
            memory_tier varchar(16) NOT NULL,
            memory_type varchar(32) NOT NULL,
            status varchar(16) NOT NULL DEFAULT 'active'
                CHECK (status::text IN ('active','expired','deleted')),
            content text NOT NULL CHECK (btrim(content) <> '' AND length(content) <= 500),
            entity_tags jsonb NOT NULL DEFAULT '[]'::jsonb
                CHECK (jsonb_typeof(entity_tags)='array' AND jsonb_array_length(entity_tags)<=8),
            source_run_id varchar(128),
            valid_from timestamptz NOT NULL DEFAULT now(),
            valid_to timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            embedding public.vector(1536),
            CHECK (valid_to IS NULL OR valid_to > valid_from),
            CHECK (memory_type <> 'user_preference' OR scope_level = 'user'),
            CHECK (
                (memory_tier='mid_term' AND valid_to IS NOT NULL AND
                 memory_type::text IN ('business_exception','action_tracking'))
                OR (memory_tier='long_term' AND memory_type::text IN (
                  'user_preference','decision_trace','analytical_heuristic','entity_alias'))
            )
        );

CREATE INDEX ix_memory_active_scope ON public.memory_items
        (tenant_id, workspace_id, scope_level, user_id, created_at DESC, id)
        WHERE status = 'active';

GRANT SELECT, INSERT, UPDATE(status,updated_at) ON public.memory_items TO compass_memory_runtime;

GRANT SELECT ON public.alembic_version TO compass_memory_runtime;

INSERT INTO public.alembic_version (version_num) VALUES ('0001_memory_foundation') RETURNING public.alembic_version.version_num;

-- Running upgrade 0001_memory_foundation -> 0002_write_pipeline_evolution

ALTER TABLE public.memory_items
          DROP CONSTRAINT memory_items_status_check,
          ADD CONSTRAINT memory_items_status_check CHECK(status::text
              IN ('active','expired','deleted','superseded')),
          ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK(version>0),
          ADD COLUMN superseded_by uuid REFERENCES public.memory_items(id),
          ADD COLUMN source_session_id uuid,
          ADD COLUMN source_type text NOT NULL DEFAULT 'explicit'
              CHECK(source_type IN ('explicit','manual_ui','implicit_run','implicit_goal')),
          ADD COLUMN confidence double precision NOT NULL DEFAULT
              1 CHECK(confidence BETWEEN 0 AND 1),
          ADD COLUMN evidence_snippet text CHECK(length(evidence_snippet)<=300),
          ADD COLUMN idempotency_key varchar(128),
          ADD COLUMN content_hash varchar(32),
          ADD COLUMN invalidated_at timestamptz;
        UPDATE public.memory_items SET
          content_hash=left(encode(sha256(convert_to(
              lower(btrim(regexp_replace(content,'\s+',' ','g'))),'UTF8')),'hex'),32),
          invalidated_at=CASE WHEN status='deleted' THEN updated_at END;
        ALTER TABLE public.memory_items ALTER COLUMN content_hash SET NOT NULL;
        CREATE UNIQUE INDEX memory_tenant_idempotency_uk ON
            public.memory_items(tenant_id,idempotency_key) WHERE idempotency_key IS NOT NULL;
        CREATE INDEX memory_deleted_hash_idx ON public.memory_items(tenant_id,
            workspace_id,user_id,content_hash) WHERE status='deleted';
        CREATE UNIQUE INDEX memory_superseded_by_idx ON
            public.memory_items(superseded_by) WHERE superseded_by IS NOT NULL;
        CREATE INDEX memory_entity_tags_gin ON public.memory_items USING gin(entity_tags);
        CREATE TABLE public.memory_user_settings(
          tenant_id varchar(128) NOT NULL,
          workspace_id varchar(128) NOT NULL,
          user_id varchar(128) NOT NULL,
          auto_extract_enabled boolean NOT NULL DEFAULT true,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY(tenant_id, workspace_id,user_id)
        );
        GRANT UPDATE(superseded_by,invalidated_at,content,content_hash,
            entity_tags,valid_to,source_type,confidence)
            ON public.memory_items TO compass_memory_runtime;
        GRANT SELECT,INSERT,UPDATE(auto_extract_enabled,updated_at)
            ON public.memory_user_settings TO compass_memory_runtime;

UPDATE public.alembic_version SET version_num='0002_write_pipeline_evolution' WHERE public.alembic_version.version_num = '0001_memory_foundation';

-- Running upgrade 0002_write_pipeline_evolution -> 0003_hybrid_search_indexes

LOCK TABLE public.memory_items IN ACCESS EXCLUSIVE MODE;
        DO $guard$
        DECLARE occupied bigint;
        BEGIN
            SELECT count(*) INTO occupied FROM public.memory_items WHERE embedding IS NOT NULL;
            IF occupied > 0 THEN
                RAISE EXCEPTION USING MESSAGE = 'nonempty memory vectors: ' || occupied;
            END IF;
        END $guard$;

ALTER TABLE public.memory_items ALTER COLUMN embedding TYPE public.vector(1024);

CREATE INDEX memory_active_embedding_hnsw ON public.memory_items
        USING hnsw (embedding public.vector_cosine_ops) WITH (m=16, ef_construction=64)
        WHERE status='active' AND embedding IS NOT NULL;

UPDATE public.alembic_version SET version_num='0003_hybrid_search_indexes' WHERE public.alembic_version.version_num = '0002_write_pipeline_evolution';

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
