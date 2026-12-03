"""Allow the compiled tenant knowledge search Tool contract.

Revision ID: 0014_knowledge_search_tool
Revises: 0013_knowledge_documents
"""

from alembic import op

revision = "0014_knowledge_search_tool"
down_revision = "0013_knowledge_documents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("tool_version_adapter_check", "tool_versions", type_="check")
    op.create_check_constraint(
        "tool_version_adapter_check",
        "tool_versions",
        "adapter_key IN ('echo', 'production_daily_kpis', "
        "'manufacturing_daily_analysis', 'knowledge_search')",
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM tool_versions WHERE adapter_key='knowledge_search' LIMIT 1"
    ).first():
        raise RuntimeError("Cannot remove saved knowledge search Tool versions")
    op.drop_constraint("tool_version_adapter_check", "tool_versions", type_="check")
    op.create_check_constraint(
        "tool_version_adapter_check",
        "tool_versions",
        "adapter_key IN ('echo', 'production_daily_kpis', 'manufacturing_daily_analysis')",
    )
