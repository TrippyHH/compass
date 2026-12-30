"""中长期记忆共用一张表。近期关注由 Agent 实时计算。"""

from alembic import op

revision = "0001_memory_foundation"
down_revision = None


def upgrade() -> None:
    # 枚举先显式转 text，避免 pg_dump 恢复后将 varchar 数组隐式转换重排。
    op.execute("""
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
        )
    """)
    op.execute("""
        CREATE INDEX ix_memory_active_scope ON public.memory_items
        (tenant_id, workspace_id, scope_level, user_id, created_at DESC, id)
        WHERE status = 'active'
    """)
    # 共享记忆也保留创建者。运行角色只能追加和软删，不能改写主体或历史正文。
    op.execute(
        "GRANT SELECT, INSERT, UPDATE(status,updated_at) "
        "ON public.memory_items TO compass_memory_runtime"
    )
    op.execute("GRANT SELECT ON public.alembic_version TO compass_memory_runtime")


def downgrade() -> None:
    op.execute("DROP TABLE public.memory_items")
    op.execute("REVOKE SELECT ON public.alembic_version FROM compass_memory_runtime")
