"""M5.2 local identities and tenant ownership without claiming legacy records.

Revision ID: 0006_identity_tenants
Revises: 0005_audit_events
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_identity_tenants"
down_revision = "0005_audit_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("slug", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("length(slug) BETWEEN 2 AND 63", name="tenants_slug_length_check"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 100", name="tenants_name_length_check"),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("email = lower(email)", name="users_email_lowercase_check"),
        sa.CheckConstraint(
            "role IN ('viewer', 'operator', 'approver', 'admin')", name="users_role_check"
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_users_id_tenant"),
    )
    op.create_index("ix_users_tenant_id", "users", ["tenant_id"])
    op.create_table(
        "auth_sessions",
        sa.Column("token_hash", sa.Text(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Text(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("csrf_token", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("length(token_hash) = 64", name="auth_sessions_hash_length_check"),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])

    # Historical sessions and runs retain NULL ownership and must never be
    # implicitly assigned to a newly bootstrapped account.
    for table in ("sessions", "runs"):
        op.add_column(table, sa.Column("tenant_id", sa.Text(), nullable=True))
        op.add_column(table, sa.Column("created_by", sa.Text(), nullable=True))
        op.create_foreign_key(f"fk_{table}_tenant", table, "tenants", ["tenant_id"], ["id"])
        op.create_foreign_key(
            f"fk_{table}_creator_tenant",
            table,
            "users",
            ["created_by", "tenant_id"],
            ["id", "tenant_id"],
        )
        op.create_check_constraint(
            f"{table}_ownership_pair_check",
            table,
            "(tenant_id IS NULL AND created_by IS NULL) OR "
            "(tenant_id IS NOT NULL AND created_by IS NOT NULL)",
        )
    op.create_index("ix_sessions_tenant_recent", "sessions", ["tenant_id", "updated_at", "id"])
    op.create_index("ix_runs_tenant_created", "runs", ["tenant_id", "created_at", "id"])
    op.create_unique_constraint("uq_sessions_id_tenant", "sessions", ["id", "tenant_id"])
    # A new Run may only refer to a Session in the same tenant; standalone
    # Runs have NULL session_id and are still scoped by their own tenant_id.
    op.create_foreign_key(
        "fk_runs_session_tenant",
        "runs",
        "sessions",
        ["session_id", "tenant_id"],
        ["id", "tenant_id"],
    )


def downgrade() -> None:
    connection = op.get_bind()
    counts = connection.execute(
        sa.text(
            "SELECT (SELECT count(*) FROM tenants) + (SELECT count(*) FROM users) + "
            "(SELECT count(*) FROM auth_sessions) + "
            "(SELECT count(*) FROM sessions WHERE tenant_id IS NOT NULL) + "
            "(SELECT count(*) FROM runs WHERE tenant_id IS NOT NULL)"
        )
    ).scalar_one()
    if counts:
        raise RuntimeError("Cannot downgrade while identities or tenant-owned records exist")
    op.drop_constraint("fk_runs_session_tenant", "runs", type_="foreignkey")
    op.drop_constraint("uq_sessions_id_tenant", "sessions", type_="unique")
    op.drop_index("ix_runs_tenant_created", table_name="runs")
    op.drop_index("ix_sessions_tenant_recent", table_name="sessions")
    for table in ("runs", "sessions"):
        op.drop_constraint(f"{table}_ownership_pair_check", table, type_="check")
        op.drop_constraint(f"fk_{table}_creator_tenant", table, type_="foreignkey")
        op.drop_constraint(f"fk_{table}_tenant", table, type_="foreignkey")
        op.drop_column(table, "created_by")
        op.drop_column(table, "tenant_id")
    op.drop_index("ix_auth_sessions_expires_at", table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_index("ix_users_tenant_id", table_name="users")
    op.drop_table("users")
    op.drop_table("tenants")
