"""远程插件市场和个人连接加载策略。"""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
CREATE TABLE plugin_catalog_item (
 id uuid PRIMARY KEY, slug varchar(40) NOT NULL
 CONSTRAINT ck_plugin_slug CHECK(slug ~ '^[a-z][a-z0-9_]{2,39}$'),
 asset_type varchar(24) NOT NULL DEFAULT 'mcp_remote'
 CONSTRAINT ck_plugin_type CHECK(asset_type='mcp_remote'),
 source varchar(24) NOT NULL, visibility varchar(24) NOT NULL, owner_tenant_id uuid,
 name varchar(80) NOT NULL, summary varchar(300) NOT NULL, endpoint varchar(2048) NOT NULL,
 auth_type varchar(12) NOT NULL, status varchar(24) NOT NULL,
 discovered_tools_json jsonb NOT NULL, last_check_json jsonb, review_comment text,
 revision integer NOT NULL CONSTRAINT ck_plugin_revision CHECK(revision>0),
 created_by_user_id uuid NOT NULL, reviewed_by_user_id uuid,
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 CONSTRAINT ck_plugin_status CHECK(status in ('draft','pending_review','published','disabled')),
 CONSTRAINT ck_plugin_scope CHECK(visibility in ('tenant_private','platform_public')
 and (visibility='platform_public' or owner_tenant_id is not null))
)""")
    op.execute(
        "CREATE UNIQUE INDEX uq_plugin_public_slug "
        "ON plugin_catalog_item(slug) WHERE visibility='platform_public'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_plugin_private_slug "
        "ON plugin_catalog_item(owner_tenant_id,slug) WHERE visibility='tenant_private'"
    )
    # 先让存量连接继承旧行为，再切换新建默认值。原密文与版本号不参与更新。
    op.execute("""ALTER TABLE mcp_connection
 ADD COLUMN source varchar(16) NOT NULL DEFAULT 'custom',
 ADD COLUMN catalog_item_id uuid CONSTRAINT fk_mcp_catalog REFERENCES plugin_catalog_item(id),
 ADD COLUMN loading_mode varchar(16) NOT NULL DEFAULT 'auto',
 ADD COLUMN check_status varchar(16) NOT NULL DEFAULT 'passed',
 ADD COLUMN last_check_json jsonb""")
    op.execute("""ALTER TABLE mcp_connection
 ALTER loading_mode SET DEFAULT 'deferred',
 ALTER check_status SET DEFAULT 'unverified'""")


def downgrade():
    raise RuntimeError("请从备份恢复，禁止删除用户接入数据")
