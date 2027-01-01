"""只在空向量列上切换维度，禁止隐式丢弃已有向量。"""

from alembic import op

revision = "0003_hybrid_search_indexes"
down_revision = "0002_write_pipeline_evolution"


def require_empty_vectors():
    # 先锁再计数，阻止并发 INSERT 在检查和修改类型之间进入。
    op.execute("""
        LOCK TABLE public.memory_items IN ACCESS EXCLUSIVE MODE;
        DO $guard$
        DECLARE occupied bigint;
        BEGIN
            SELECT count(*) INTO occupied FROM public.memory_items WHERE embedding IS NOT NULL;
            IF occupied > 0 THEN
                RAISE EXCEPTION USING MESSAGE = 'nonempty memory vectors: ' || occupied;
            END IF;
        END $guard$
    """)


def upgrade():
    require_empty_vectors()
    op.execute("ALTER TABLE public.memory_items ALTER COLUMN embedding TYPE public.vector(1024)")
    op.execute("""
        CREATE INDEX memory_active_embedding_hnsw ON public.memory_items
        USING hnsw (embedding public.vector_cosine_ops) WITH (m=16, ef_construction=64)
        WHERE status='active' AND embedding IS NOT NULL
    """)


def downgrade():
    require_empty_vectors()
    op.execute("DROP INDEX public.memory_active_embedding_hnsw")
    op.execute("ALTER TABLE public.memory_items ALTER COLUMN embedding TYPE public.vector(1536)")
