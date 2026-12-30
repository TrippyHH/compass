"""在线迁移与离线 SQL 共用同一组 revision。"""

from alembic import context

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True, version_table_schema="public")
else:
    context.configure(
        connection=context.config.attributes["connection"], version_table_schema="public"
    )

with context.begin_transaction():
    context.run_migrations()
