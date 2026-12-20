"""969 长任务目标与加密进度账本，保留历史 Run。"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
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
        )
    """)
    predicate = "WHERE status IN ('active','paused','blocked','budget_limited')"
    op.execute("CREATE UNIQUE INDEX uq_agent_goal_open ON agent_goal(session_id) " + predicate)
    op.execute("CREATE INDEX ix_agent_goal_open_status ON agent_goal(status) " + predicate)
    op.execute("""
        CREATE TABLE agent_goal_entry (
            goal_id uuid NOT NULL REFERENCES agent_goal(id),
            entry_key varchar(200) NOT NULL, kind varchar(16) NOT NULL,
            status varchar(16) NOT NULL, private_body bytea NOT NULL,
            updated_at timestamptz NOT NULL, PRIMARY KEY(goal_id,entry_key),
            CONSTRAINT ck_goal_entry_kind CHECK (kind IN
                ('query','effect','conclusion','todo','failure','delivery')),
            CONSTRAINT ck_goal_entry_status CHECK (status IN
                ('open','done','stale','conflict','dropped'))
        )
    """)


def downgrade():
    raise RuntimeError("Restore the verified 0018 backup to a separate database")
