"""Keep a server-generated trace origin for asynchronous Run attempts.

Revision ID: 0007_run_trace_origin
Revises: 0006_identity_tenants
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_run_trace_origin"
down_revision = "0006_identity_tenants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing Runs have no trace origin. Their Worker attempts remain addressable
    # by Run ID and simply omit the Span Link.
    op.add_column("runs", sa.Column("origin_traceparent", sa.Text(), nullable=True))
    op.create_check_constraint(
        "runs_origin_traceparent_format_check",
        "runs",
        "origin_traceparent IS NULL OR "
        "origin_traceparent ~ '^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$'",
    )


def downgrade() -> None:
    connection = op.get_bind()
    existing = connection.execute(
        sa.text("SELECT 1 FROM runs WHERE origin_traceparent IS NOT NULL LIMIT 1")
    ).first()
    if existing is not None:
        raise RuntimeError("Cannot remove saved Run trace origins")
    op.drop_constraint("runs_origin_traceparent_format_check", "runs", type_="check")
    op.drop_column("runs", "origin_traceparent")
