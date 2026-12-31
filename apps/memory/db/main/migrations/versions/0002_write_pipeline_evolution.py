"""个人记忆来源、版本链与提炼偏好。"""

from alembic import op

revision = "0002_write_pipeline_evolution"
down_revision = "0001_memory_foundation"


def upgrade():
    # 先回填历史指纹，再收紧约束。使用 PostgreSQL 内置摘要，运行角色无需安装扩展。
    op.execute(r"""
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
            ON public.memory_user_settings TO compass_memory_runtime
    """)


def downgrade():
    # 旧版只懂三态，降级时隐藏被替代的版本，避免偏好重新出现。恢复血缘需用升级前备份。
    op.execute("""
        DROP TABLE public.memory_user_settings;
        REVOKE UPDATE(content,entity_tags,valid_to) ON public.memory_items
            FROM compass_memory_runtime;
        UPDATE public.memory_items SET status='deleted' WHERE status='superseded';
        ALTER TABLE public.memory_items DROP CONSTRAINT memory_items_status_check,
          ADD CONSTRAINT memory_items_status_check CHECK(status::text
              IN ('active','expired','deleted')),
          DROP COLUMN version, DROP COLUMN superseded_by, DROP COLUMN
              source_type, DROP COLUMN source_session_id, DROP COLUMN confidence,
          DROP COLUMN evidence_snippet, DROP COLUMN idempotency_key,
              DROP COLUMN content_hash, DROP COLUMN invalidated_at;
        DROP INDEX public.memory_entity_tags_gin
    """)
