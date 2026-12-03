"""M4.1 durable sessions and ordered, idempotent conversation turns.

Revision ID: 0004_sessions
Revises: 0003_approval_workflow
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_sessions"
down_revision = "0003_approval_workflow"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sessions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("next_turn", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("length(title) BETWEEN 1 AND 100", name="sessions_title_check"),
        sa.CheckConstraint("next_turn >= 1", name="sessions_next_turn_check"),
    )
    # Legacy M1–M3 Runs keep all three fields NULL and remain addressable by Run ID.
    op.add_column(
        "runs",
        sa.Column("session_id", sa.Text(), sa.ForeignKey("sessions.id"), nullable=True),
    )
    op.add_column("runs", sa.Column("turn_index", sa.Integer(), nullable=True))
    op.add_column("runs", sa.Column("client_turn_id", sa.Text(), nullable=True))
    op.create_check_constraint(
        "runs_session_fields_check",
        "runs",
        "(session_id IS NULL AND turn_index IS NULL AND client_turn_id IS NULL) OR "
        "(session_id IS NOT NULL AND turn_index IS NOT NULL AND turn_index > 0 "
        "AND client_turn_id IS NOT NULL)",
    )
    op.create_unique_constraint("uq_runs_session_turn", "runs", ["session_id", "turn_index"])
    op.create_unique_constraint(
        "uq_runs_session_client_turn", "runs", ["session_id", "client_turn_id"]
    )
    op.create_index(
        "ux_runs_one_active_per_session",
        "runs",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text(
            "session_id IS NOT NULL AND status IN ('queued', 'running', 'waiting_approval')"
        ),
    )
    # PostgreSQL can scan this btree backward for newest-first keyset pages.
    op.create_index("ix_sessions_recent", "sessions", ["updated_at", "id"])


def downgrade() -> None:
    # Removing session fields loses conversation grouping, but not the underlying Runs.
    op.drop_index("ix_sessions_recent", table_name="sessions")
    op.drop_index("ux_runs_one_active_per_session", table_name="runs")
    op.drop_constraint("uq_runs_session_client_turn", "runs", type_="unique")
    op.drop_constraint("uq_runs_session_turn", "runs", type_="unique")
    op.drop_constraint("runs_session_fields_check", "runs", type_="check")
    op.drop_column("runs", "client_turn_id")
    op.drop_column("runs", "turn_index")
    op.drop_column("runs", "session_id")
    op.drop_table("sessions")
