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

COMMIT;
