"""Equipment assets and authorized effective knowledge documents.

Revision ID: 0017_equipment_knowledge_scope
Revises: 0016_m8_governance_completion
"""

import sqlalchemy as sa
from alembic import op

revision = "0017_equipment_knowledge_scope"
down_revision = "0016_m8_governance_completion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "equipment_assets",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("line_id", sa.Text(), nullable=False),
        sa.Column("asset_code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("manufacturer", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("equipment_type", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["line_id", "tenant_id"],
            ["manufacturing_lines.id", "manufacturing_lines.tenant_id"],
            ondelete="CASCADE",
            name="fk_equipment_assets_line_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name="fk_equipment_assets_creator_tenant",
        ),
        sa.UniqueConstraint("id", "tenant_id", "line_id", name="uq_equipment_assets_scope"),
        sa.UniqueConstraint("tenant_id", "asset_code", name="uq_equipment_assets_code"),
        sa.CheckConstraint(
            "asset_code ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'",
            name="equipment_assets_code_check",
        ),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 100", name="equipment_assets_name_check"),
        sa.CheckConstraint(
            "length(manufacturer) BETWEEN 1 AND 100",
            name="equipment_assets_manufacturer_check",
        ),
        sa.CheckConstraint("length(model) BETWEEN 1 AND 100", name="equipment_assets_model_check"),
        sa.CheckConstraint(
            "length(equipment_type) BETWEEN 1 AND 100",
            name="equipment_assets_type_check",
        ),
    )
    op.create_index(
        "ix_equipment_assets_tenant_line", "equipment_assets", ["tenant_id", "line_id", "active"]
    )

    op.add_column(
        "knowledge_documents",
        sa.Column("document_kind", sa.Text(), nullable=False, server_default="general"),
    )
    op.add_column("knowledge_documents", sa.Column("equipment_asset_id", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("line_id", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("manufacturer", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("equipment_model", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("equipment_type", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("document_category", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("language_code", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("business_version", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("effective_from", sa.Date()))
    op.add_column("knowledge_documents", sa.Column("effective_to", sa.Date()))
    op.add_column("knowledge_documents", sa.Column("publication_status", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("approved_by", sa.Text()))
    op.add_column("knowledge_documents", sa.Column("approved_at", sa.DateTime(timezone=True)))
    op.create_foreign_key(
        "fk_knowledge_equipment_asset_scope",
        "knowledge_documents",
        "equipment_assets",
        ["equipment_asset_id", "tenant_id", "line_id"],
        ["id", "tenant_id", "line_id"],
    )
    op.create_foreign_key(
        "fk_knowledge_equipment_line_scope",
        "knowledge_documents",
        "manufacturing_lines",
        ["line_id", "tenant_id"],
        ["id", "tenant_id"],
    )
    op.create_foreign_key(
        "fk_knowledge_approver_tenant",
        "knowledge_documents",
        "users",
        ["approved_by", "tenant_id"],
        ["id", "tenant_id"],
    )
    op.create_check_constraint(
        "knowledge_documents_equipment_profile_check",
        "knowledge_documents",
        "(document_kind='general' AND equipment_asset_id IS NULL AND line_id IS NULL "
        "AND manufacturer IS NULL AND equipment_model IS NULL AND equipment_type IS NULL "
        "AND document_category IS NULL AND language_code IS NULL AND business_version IS NULL "
        "AND effective_from IS NULL AND effective_to IS NULL AND publication_status IS NULL "
        "AND approved_by IS NULL AND approved_at IS NULL) OR "
        "(document_kind='equipment' AND equipment_asset_id IS NOT NULL AND line_id IS NOT NULL "
        "AND manufacturer IS NOT NULL AND equipment_model IS NOT NULL "
        "AND equipment_type IS NOT NULL "
        "AND document_category IN "
        "('manual','sop','inspection','troubleshooting','training','safety') "
        "AND language_code ~ '^[a-z]{2}(-[A-Z]{2})?$' "
        "AND length(business_version) BETWEEN 1 AND 50 AND effective_from IS NOT NULL "
        "AND (effective_to IS NULL OR effective_to >= effective_from) "
        "AND publication_status IN ('draft','approved','retired') "
        "AND ((publication_status='draft' AND approved_by IS NULL AND approved_at IS NULL) "
        "OR (publication_status IN ('approved','retired') "
        "AND approved_by IS NOT NULL AND approved_at IS NOT NULL)))",
    )
    op.create_index(
        "ix_knowledge_equipment_visibility",
        "knowledge_documents",
        ["tenant_id", "line_id", "publication_status", "effective_from", "effective_to"],
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_equipment_visibility", table_name="knowledge_documents")
    op.drop_constraint(
        "knowledge_documents_equipment_profile_check", "knowledge_documents", type_="check"
    )
    op.drop_constraint("fk_knowledge_approver_tenant", "knowledge_documents", type_="foreignkey")
    op.drop_constraint(
        "fk_knowledge_equipment_line_scope", "knowledge_documents", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_knowledge_equipment_asset_scope", "knowledge_documents", type_="foreignkey"
    )
    for column in (
        "approved_at",
        "approved_by",
        "publication_status",
        "effective_to",
        "effective_from",
        "business_version",
        "language_code",
        "document_category",
        "equipment_type",
        "equipment_model",
        "manufacturer",
        "line_id",
        "equipment_asset_id",
        "document_kind",
    ):
        op.drop_column("knowledge_documents", column)
    op.drop_index("ix_equipment_assets_tenant_line", table_name="equipment_assets")
    op.drop_table("equipment_assets")
