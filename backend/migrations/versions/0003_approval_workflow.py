"""M3 approval state and fenced Worker ownership.

Revision ID: 0003_approval_workflow
Revises: 0002_runs
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_approval_workflow"
down_revision = "0002_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing runs remain valid; the new constraint permits the two approval outcomes.
    op.drop_constraint("runs_status_check", "runs", type_="check")
    op.create_check_constraint(
        "runs_status_check",
        "runs",
        "status IN ('queued', 'running', 'waiting_approval', 'completed', "
        "'rejected', 'failed', 'cancelled')",
    )
    op.add_column("runs", sa.Column("lease_token", sa.Text(), nullable=True))
    op.create_table(
        "approvals",
        sa.Column(
            "run_id", sa.Text(), sa.ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled')",
            name="approvals_status_check",
        ),
    )
    op.create_index("ix_runs_status_updated_at", "runs", ["status", "updated_at"])


def downgrade() -> None:
    # Old schema cannot represent approval states; require explicit cleanup before rollback.
    connection = op.get_bind()
    count = connection.execute(
        sa.text("SELECT count(*) FROM runs WHERE status IN ('waiting_approval', 'rejected')")
    ).scalar_one()
    if count:
        raise RuntimeError("Cannot downgrade while approval-state runs exist")
    op.drop_index("ix_runs_status_updated_at", table_name="runs")
    op.drop_table("approvals")
    op.drop_column("runs", "lease_token")
    op.drop_constraint("runs_status_check", "runs", type_="check")
    op.create_check_constraint(
        "runs_status_check",
        "runs",
        "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
    )
