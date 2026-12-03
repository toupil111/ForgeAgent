"""Tenant factory, line and dated user grants for manufacturing queries.

Revision ID: 0012_manufacturing_data_scope
Revises: 0011_workflow_policy_versions
"""

import sqlalchemy as sa
from alembic import op

revision = "0012_manufacturing_data_scope"
down_revision = "0011_workflow_policy_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manufacturing_factories",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Text(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_manufacturing_factories_id_tenant"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_manufacturing_factories_code"),
        sa.CheckConstraint(
            "code ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$'",
            name="manufacturing_factories_code_check",
        ),
        sa.CheckConstraint(
            "length(name) BETWEEN 1 AND 100", name="manufacturing_factories_name_check"
        ),
    )
    op.create_index(
        "ix_manufacturing_factories_tenant", "manufacturing_factories", ["tenant_id", "code"]
    )
    op.create_table(
        "manufacturing_lines",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("factory_id", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["factory_id", "tenant_id"],
            ["manufacturing_factories.id", "manufacturing_factories.tenant_id"],
            ondelete="CASCADE",
            name="fk_manufacturing_lines_factory_tenant",
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_manufacturing_lines_id_tenant"),
        # Tool 的 line_id 当前只有产线代码，因此租户内必须唯一。
        sa.UniqueConstraint("tenant_id", "code", name="uq_manufacturing_lines_code"),
        sa.CheckConstraint(
            "code ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$'",
            name="manufacturing_lines_code_check",
        ),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 100", name="manufacturing_lines_name_check"),
    )
    op.create_index(
        "ix_manufacturing_lines_factory", "manufacturing_lines", ["tenant_id", "factory_id"]
    )
    op.create_table(
        "manufacturing_access_grants",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("line_id", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False, server_default="api"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            ondelete="CASCADE",
            name="fk_manufacturing_grants_user_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["line_id", "tenant_id"],
            ["manufacturing_lines.id", "manufacturing_lines.tenant_id"],
            ondelete="CASCADE",
            name="fk_manufacturing_grants_line_tenant",
        ),
        sa.UniqueConstraint("user_id", "line_id", name="uq_manufacturing_grants_user_line"),
        sa.CheckConstraint("valid_to >= valid_from", name="manufacturing_grants_dates_check"),
        sa.CheckConstraint(
            "source IN ('migration', 'bootstrap', 'api')",
            name="manufacturing_grants_source_check",
        ),
    )
    op.create_index(
        "ix_manufacturing_grants_user",
        "manufacturing_access_grants",
        ["tenant_id", "user_id", "valid_from", "valid_to"],
    )

    # 本地升级不应让既有用户突然失去原 M2 演示能力，因此写入显式、可管理的
    # DEMO 工厂与 A/B 产线授权。新用户仍默认没有权限。
    op.execute(
        """INSERT INTO manufacturing_factories (id, tenant_id, code, name)
        SELECT id || ':factory:DEMO', id, 'DEMO', '本地演示工厂' FROM tenants"""
    )
    op.execute(
        """INSERT INTO manufacturing_lines (id, tenant_id, factory_id, code, name)
        SELECT id || ':line:A', id, id || ':factory:DEMO', 'A', 'A 产线' FROM tenants
        UNION ALL
        SELECT id || ':line:B', id, id || ':factory:DEMO', 'B', 'B 产线' FROM tenants"""
    )
    op.execute(
        """INSERT INTO manufacturing_access_grants
        (id, tenant_id, user_id, line_id, valid_from, valid_to, source)
        SELECT u.id || ':grant:A', u.tenant_id, u.id, u.tenant_id || ':line:A',
               DATE '2026-01-01', DATE '2026-12-31', 'migration'
        FROM users u
        UNION ALL
        SELECT u.id || ':grant:B', u.tenant_id, u.id, u.tenant_id || ':line:B',
               DATE '2026-01-01', DATE '2026-12-31', 'migration'
        FROM users u"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(
        sa.text("SELECT 1 FROM manufacturing_access_grants WHERE source = 'api' LIMIT 1")
    ).first():
        raise RuntimeError("Cannot remove administrator-managed manufacturing grants")
    op.drop_index("ix_manufacturing_grants_user", table_name="manufacturing_access_grants")
    op.drop_table("manufacturing_access_grants")
    op.drop_index("ix_manufacturing_lines_factory", table_name="manufacturing_lines")
    op.drop_table("manufacturing_lines")
    op.drop_index("ix_manufacturing_factories_tenant", table_name="manufacturing_factories")
    op.drop_table("manufacturing_factories")
