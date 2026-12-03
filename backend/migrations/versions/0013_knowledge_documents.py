"""Tenant knowledge documents, immutable versions and traceable chunks.

Revision ID: 0013_knowledge_documents
Revises: 0012_manufacturing_data_scope
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_knowledge_documents"
down_revision = "0012_manufacturing_data_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "tenant_id", sa.Text(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "tenant_id"],
            ["users.id", "users.tenant_id"],
            ondelete="RESTRICT",
            name="fk_knowledge_documents_creator_tenant",
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_knowledge_documents_id_tenant"),
        sa.CheckConstraint(
            "length(title) BETWEEN 1 AND 200", name="knowledge_documents_title_check"
        ),
    )
    op.create_index(
        "ix_knowledge_documents_tenant", "knowledge_documents", ["tenant_id", "updated_at"]
    )

    op.create_table(
        "knowledge_document_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("document_id", sa.Text(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.Text(), nullable=False),
        sa.Column("extension", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("parser", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_token", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["document_id", "tenant_id"],
            ["knowledge_documents.id", "knowledge_documents.tenant_id"],
            ondelete="CASCADE",
            name="fk_knowledge_versions_document_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "tenant_id"],
            ["users.id", "users.tenant_id"],
            ondelete="RESTRICT",
            name="fk_knowledge_versions_creator_tenant",
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_knowledge_versions_id_tenant"),
        sa.UniqueConstraint("document_id", "version_number", name="uq_knowledge_versions_number"),
        sa.UniqueConstraint("object_key", name="uq_knowledge_versions_object_key"),
        sa.CheckConstraint("version_number > 0", name="knowledge_versions_number_check"),
        sa.CheckConstraint(
            "byte_size > 0 AND byte_size <= 20971520", name="knowledge_versions_size_check"
        ),
        sa.CheckConstraint("length(sha256) = 64", name="knowledge_versions_sha_check"),
        sa.CheckConstraint(
            "extension IN ('txt','md','markdown','pdf','doc','docx','ppt','pptx')",
            name="knowledge_versions_extension_check",
        ),
        sa.CheckConstraint(
            "status IN ('queued','parsing','completed','failed')",
            name="knowledge_versions_status_check",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="knowledge_versions_attempt_check"),
        sa.CheckConstraint(
            "(status = 'parsing' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL) OR "
            "(status <> 'parsing' AND lease_token IS NULL AND lease_expires_at IS NULL)",
            name="knowledge_versions_lease_state_check",
        ),
    )
    op.create_index(
        "ix_knowledge_versions_queue",
        "knowledge_document_versions",
        ["status", "lease_expires_at", "created_at"],
    )
    op.create_index(
        "ix_knowledge_versions_tenant_document",
        "knowledge_document_versions",
        ["tenant_id", "document_id", "version_number"],
    )

    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("document_version_id", sa.Text(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column("locator", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id", "tenant_id"],
            ["knowledge_document_versions.id", "knowledge_document_versions.tenant_id"],
            ondelete="CASCADE",
            name="fk_knowledge_chunks_version_tenant",
        ),
        sa.UniqueConstraint("document_version_id", "ordinal", name="uq_knowledge_chunks_ordinal"),
        sa.CheckConstraint("ordinal >= 0", name="knowledge_chunks_ordinal_check"),
        sa.CheckConstraint(
            "char_start >= 0 AND char_end > char_start", name="knowledge_chunks_range_check"
        ),
        sa.CheckConstraint(
            "length(content) BETWEEN 1 AND 2000", name="knowledge_chunks_content_check"
        ),
        sa.CheckConstraint("length(content_sha256) = 64", name="knowledge_chunks_sha_check"),
    )
    op.create_index(
        "ix_knowledge_chunks_version",
        "knowledge_chunks",
        ["tenant_id", "document_version_id", "ordinal"],
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_chunks_version", table_name="knowledge_chunks")
    op.drop_table("knowledge_chunks")
    op.drop_index("ix_knowledge_versions_tenant_document", table_name="knowledge_document_versions")
    op.drop_index("ix_knowledge_versions_queue", table_name="knowledge_document_versions")
    op.drop_table("knowledge_document_versions")
    op.drop_index("ix_knowledge_documents_tenant", table_name="knowledge_documents")
    op.drop_table("knowledge_documents")
