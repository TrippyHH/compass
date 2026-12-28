"""个人 L27 未引入共享沙箱，保留该版本号但不改变个人数据边界。"""

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    raise RuntimeError("请从备份恢复")
