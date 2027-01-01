BEGIN;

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
