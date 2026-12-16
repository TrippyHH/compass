"""企业经营语义运行时加密引用表迁移（Feature 974，agent/main 0016 -> 0017）。

本迁移执行：
1. 尝试获取执行消费者独占事务锁，确保停机迁移；
2. 创建 ``semantic_metric_offer`` 表及运行期检索索引，供计划、游标、回执、选择与草稿提议加密持久化；
3. 清空 ``agent_runtime_control`` 的执行策略指纹，由 0017 新版消费者启动时重新登记。
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 迁移前尝试获取独占事务锁，确保旧版本 Agent 执行消费者已停止
    op.execute("""
        DO $switch$
        BEGIN
            IF NOT pg_try_advisory_xact_lock(985001) THEN
                RAISE EXCEPTION 'Stop the Agent execution owners before migrating to 0017';
            END IF;
        END;
        $switch$
    """)
    op.execute("""
        CREATE TABLE semantic_metric_offer (
            offer_id UUID PRIMARY KEY,
            session_id UUID NOT NULL REFERENCES agent_session(id),
            run_id UUID NOT NULL REFERENCES agent_run(id),
            owner_id UUID NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            private_payload BYTEA NOT NULL,
            expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT ck_semantic_metric_offer_kind CHECK (
                kind IN (
                    'query_plan','search_cursor','formal_result',
                    'open_result','choice','draft_offer'
                )
            ),
            CONSTRAINT ck_semantic_metric_offer_status CHECK (
                status IN ('active','consumed','saved','dismissed','expired','revoked')
            )
        )
    """)
    op.execute(
        "CREATE INDEX ix_semantic_metric_offer_run_kind "
        "ON semantic_metric_offer (run_id, kind, status)"
    )
    op.execute(
        "CREATE INDEX ix_semantic_metric_offer_session_owner "
        "ON semantic_metric_offer (session_id, owner_id, kind, status)"
    )
    op.execute(
        "CREATE INDEX ix_semantic_metric_offer_expires ON semantic_metric_offer (expires_at)"
    )
    # 清空运行策略指纹，使新版语义运行期消费者启动时登记新的策略摘要
    op.execute("UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution'")


def downgrade() -> None:
    raise RuntimeError(
        "Preserve the 0017 database and restore the verified 0016 backup separately."
    )
