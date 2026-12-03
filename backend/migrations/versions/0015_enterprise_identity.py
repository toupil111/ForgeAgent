"""OIDC identities, one-time login states and revocable enterprise sessions.

Revision ID: 0015_enterprise_identity
Revises: 0014_knowledge_search_tool
"""

import sqlalchemy as sa
from alembic import op

revision = "0015_enterprise_identity"
down_revision = "0014_knowledge_search_tool"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("auth_source", sa.Text(), nullable=False, server_default="local")
    )
    op.add_column("users", sa.Column("external_issuer", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("external_subject", sa.Text(), nullable=True))
    op.add_column(
        "users", sa.Column("last_identity_sync_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "users_auth_source_check",
        "users",
        "(auth_source='local' AND external_issuer IS NULL AND external_subject IS NULL) OR "
        "(auth_source='oidc' AND external_issuer IS NOT NULL AND external_subject IS NOT NULL)",
    )
    op.create_index(
        "uq_users_external_identity",
        "users",
        ["external_issuer", "external_subject"],
        unique=True,
        postgresql_where=sa.text("auth_source='oidc'"),
    )
    op.add_column(
        "auth_sessions", sa.Column("auth_method", sa.Text(), nullable=False, server_default="local")
    )
    op.create_check_constraint(
        "auth_sessions_method_check", "auth_sessions", "auth_method IN ('local', 'oidc')"
    )
    op.create_table(
        "oidc_login_states",
        sa.Column("state_hash", sa.Text(), primary_key=True),
        sa.Column("nonce", sa.Text(), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("length(state_hash)=64", name="oidc_login_states_hash_check"),
    )
    op.create_index("ix_oidc_login_states_expiry", "oidc_login_states", ["expires_at"])


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM users WHERE auth_source='oidc' LIMIT 1")).first():
        raise RuntimeError("Cannot remove persisted OIDC identities")
    op.drop_index("ix_oidc_login_states_expiry", table_name="oidc_login_states")
    op.drop_table("oidc_login_states")
    op.drop_constraint("auth_sessions_method_check", "auth_sessions", type_="check")
    op.drop_column("auth_sessions", "auth_method")
    op.drop_index("uq_users_external_identity", table_name="users")
    op.drop_constraint("users_auth_source_check", "users", type_="check")
    op.drop_column("users", "last_identity_sync_at")
    op.drop_column("users", "external_subject")
    op.drop_column("users", "external_issuer")
    op.drop_column("users", "auth_source")
