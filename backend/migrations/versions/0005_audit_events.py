"""M5.1 append-only evidence for approval decisions and report generation.

Revision ID: 0005_audit_events
Revises: 0004_sessions
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_audit_events"
down_revision = "0004_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 关联原 Run，详情只存最小业务证据，不复制 Prompt 或报告正文。
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "run_id", sa.Text(), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=True),
        sa.Column("details", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "action IN ('approval_decided', 'report_generated')",
            name="audit_events_action_check",
        ),
    )
    op.create_index("ix_audit_events_run_id_id", "audit_events", ["run_id", "id"])


def downgrade() -> None:
    # 审计证据不允许被降级操作默默删除；清理须由维护者显式决定。
    connection = op.get_bind()
    count = connection.execute(sa.text("SELECT count(*) FROM audit_events")).scalar_one()
    if count:
        raise RuntimeError("Cannot downgrade while audit events exist")
    op.drop_index("ix_audit_events_run_id_id", table_name="audit_events")
    op.drop_table("audit_events")
