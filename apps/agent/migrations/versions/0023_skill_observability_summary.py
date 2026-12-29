"""为历史摘要回填未启用技能的默认状态。"""

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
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
UPDATE agent_runtime_control SET policy_sha256 = NULL WHERE key = 'execution';
""")


def downgrade():
    raise RuntimeError("请从已验证的 0022 备份恢复到隔离库。")
