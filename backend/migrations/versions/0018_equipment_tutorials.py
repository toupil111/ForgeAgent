"""Persistent evidence-bound equipment tutorials and safety gates.

Revision ID: 0018_equipment_tutorials
Revises: 0017_equipment_knowledge_scope
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018_equipment_tutorials"
down_revision = "0017_equipment_knowledge_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_knowledge_documents_tenant_line",
        "knowledge_documents",
        ["id", "tenant_id", "line_id"],
    )
    op.create_unique_constraint(
        "uq_knowledge_versions_tenant_document",
        "knowledge_document_versions",
        ["id", "tenant_id", "document_id"],
    )
    op.create_table(
        "equipment_tutorials",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("equipment_asset_id", sa.Text(), nullable=False),
        sa.Column("line_id", sa.Text(), nullable=False),
        sa.Column("document_id", sa.Text(), nullable=False),
        sa.Column("document_version_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("trigger_question", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("published_by", sa.Text()),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["equipment_asset_id", "tenant_id", "line_id"],
            ["equipment_assets.id", "equipment_assets.tenant_id", "equipment_assets.line_id"],
            name="fk_equipment_tutorial_asset_scope",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "tenant_id", "line_id"],
            [
                "knowledge_documents.id",
                "knowledge_documents.tenant_id",
                "knowledge_documents.line_id",
            ],
            name="fk_equipment_tutorial_document_scope",
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id", "tenant_id", "document_id"],
            [
                "knowledge_document_versions.id",
                "knowledge_document_versions.tenant_id",
                "knowledge_document_versions.document_id",
            ],
            name="fk_equipment_tutorial_version_scope",
        ),
        sa.ForeignKeyConstraint(
            ["created_by", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name="fk_equipment_tutorial_creator_scope",
        ),
        sa.ForeignKeyConstraint(
            ["published_by", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name="fk_equipment_tutorial_publisher_scope",
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_equipment_tutorial_id_tenant"),
        sa.CheckConstraint(
            "length(title) BETWEEN 1 AND 200", name="equipment_tutorial_title_check"
        ),
        sa.CheckConstraint(
            "length(trigger_question) BETWEEN 2 AND 200",
            name="equipment_tutorial_question_check",
        ),
        sa.CheckConstraint(
            "status IN ('draft','published','retired')", name="equipment_tutorial_status_check"
        ),
        sa.CheckConstraint(
            "(status='draft' AND published_by IS NULL AND published_at IS NULL) OR "
            "(status IN ('published','retired') AND published_by IS NOT NULL "
            "AND published_at IS NOT NULL)",
            name="equipment_tutorial_publication_check",
        ),
    )
    op.create_index(
        "uq_equipment_tutorial_trigger",
        "equipment_tutorials",
        ["tenant_id", "equipment_asset_id", sa.text("lower(trigger_question)")],
        unique=True,
    )
    op.create_index(
        "ix_equipment_tutorial_scope",
        "equipment_tutorials",
        ["tenant_id", "line_id", "status"],
    )

    op.create_table(
        "equipment_tutorial_steps",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("tutorial_id", sa.Text(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source_chunk_id", sa.BigInteger(), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False),
        sa.Column("source_content_sha256", sa.Text(), nullable=False),
        sa.Column("risk_level", sa.Text(), nullable=False, server_default="low"),
        sa.Column(
            "required_ppe",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("requires_shutdown", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("requires_loto", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("confirmation_prompt", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["tutorial_id", "tenant_id"],
            ["equipment_tutorials.id", "equipment_tutorials.tenant_id"],
            ondelete="CASCADE",
            name="fk_equipment_tutorial_step_scope",
        ),
        sa.ForeignKeyConstraint(
            ["source_chunk_id"],
            ["knowledge_chunks.id"],
            name="fk_equipment_tutorial_step_chunk",
        ),
        sa.UniqueConstraint("tutorial_id", "ordinal", name="uq_equipment_tutorial_step_order"),
        sa.CheckConstraint("ordinal > 0", name="equipment_tutorial_step_ordinal_check"),
        sa.CheckConstraint(
            "length(title) BETWEEN 1 AND 200", name="equipment_tutorial_step_title_check"
        ),
        sa.CheckConstraint(
            "length(instruction) BETWEEN 1 AND 2000",
            name="equipment_tutorial_step_instruction_check",
        ),
        sa.CheckConstraint(
            "length(source_content_sha256)=64", name="equipment_tutorial_step_hash_check"
        ),
        sa.CheckConstraint(
            "risk_level IN ('low','medium','high','critical')",
            name="equipment_tutorial_step_risk_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(required_ppe)='array'",
            name="equipment_tutorial_step_ppe_type_check",
        ),
        sa.CheckConstraint(
            "risk_level NOT IN ('high','critical') OR "
            "(jsonb_array_length(required_ppe)>0 AND requires_shutdown AND requires_loto "
            "AND confirmation_prompt IS NOT NULL "
            "AND length(confirmation_prompt) BETWEEN 2 AND 300)",
            name="equipment_tutorial_step_safety_gate_check",
        ),
    )

    op.create_table(
        "equipment_tutorial_sessions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("interaction_id", sa.Text(), nullable=False),
        sa.Column("tutorial_id", sa.Text(), nullable=False),
        sa.Column("current_ordinal", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("confirmed_ordinal", sa.Integer()),
        sa.Column("confirmation_token_hash", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            ondelete="CASCADE",
            name="fk_equipment_tutorial_session_user",
        ),
        sa.ForeignKeyConstraint(
            ["tutorial_id", "tenant_id"],
            ["equipment_tutorials.id", "equipment_tutorials.tenant_id"],
            name="fk_equipment_tutorial_session_tutorial",
        ),
        sa.UniqueConstraint(
            "tenant_id", "user_id", "interaction_id", name="uq_equipment_tutorial_interaction"
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_equipment_tutorial_session_tenant"),
        sa.CheckConstraint("current_ordinal > 0", name="equipment_tutorial_session_step_check"),
        sa.CheckConstraint(
            "confirmed_ordinal IS NULL OR confirmed_ordinal > 0",
            name="equipment_tutorial_session_confirmed_check",
        ),
        sa.CheckConstraint(
            "confirmation_token_hash IS NULL OR length(confirmation_token_hash)=64",
            name="equipment_tutorial_session_token_check",
        ),
        sa.CheckConstraint(
            "status IN ('active','completed','invalidated')",
            name="equipment_tutorial_session_status_check",
        ),
    )

    op.create_table(
        "equipment_tutorial_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("from_ordinal", sa.Integer()),
        sa.Column("to_ordinal", sa.Integer()),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "tenant_id"],
            ["equipment_tutorial_sessions.id", "equipment_tutorial_sessions.tenant_id"],
            ondelete="CASCADE",
            name="fk_equipment_tutorial_event_session",
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "tenant_id"],
            ["users.id", "users.tenant_id"],
            name="fk_equipment_tutorial_event_user",
        ),
        sa.CheckConstraint(
            "action IN ('start','next','repeat','why','back','confirm','invalidate','complete')",
            name="equipment_tutorial_event_action_check",
        ),
        sa.CheckConstraint(
            "outcome IN ('shown','blocked','confirmed','completed','refused')",
            name="equipment_tutorial_event_outcome_check",
        ),
    )
    op.create_index(
        "ix_equipment_tutorial_events_session",
        "equipment_tutorial_events",
        ["tenant_id", "session_id", "id"],
    )

    op.execute(
        """CREATE FUNCTION forgeagent_guard_equipment_tutorial()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE document_status text;
        DECLARE source_document_kind text;
        DECLARE version_status text;
        DECLARE step_count integer;
        BEGIN
            IF TG_OP='INSERT' THEN
                IF NEW.status <> 'draft' THEN
                    RAISE EXCEPTION 'Tutorial must start as draft' USING ERRCODE='23514';
                END IF;
                SELECT d.publication_status, d.document_kind
                INTO document_status, source_document_kind
                FROM knowledge_documents d
                WHERE d.id=NEW.document_id AND d.tenant_id=NEW.tenant_id;
                SELECT status INTO version_status FROM knowledge_document_versions
                WHERE id=NEW.document_version_id AND tenant_id=NEW.tenant_id
                  AND document_id=NEW.document_id;
                IF source_document_kind <> 'equipment' OR document_status <> 'approved'
                   OR version_status <> 'completed' THEN
                    RAISE EXCEPTION 'Tutorial source is not approved and completed'
                        USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END IF;
            IF ROW(NEW.id, NEW.tenant_id, NEW.equipment_asset_id, NEW.line_id,
                   NEW.document_id, NEW.document_version_id, NEW.title,
                   NEW.trigger_question, NEW.created_by, NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.tenant_id, OLD.equipment_asset_id, OLD.line_id,
                   OLD.document_id, OLD.document_version_id, OLD.title,
                   OLD.trigger_question, OLD.created_by, OLD.created_at) THEN
                RAISE EXCEPTION 'Tutorial payload is immutable' USING ERRCODE='23514';
            END IF;
            IF OLD.status='draft' AND NEW.status='published' THEN
                SELECT count(*) INTO step_count FROM equipment_tutorial_steps
                WHERE tutorial_id=OLD.id AND tenant_id=OLD.tenant_id;
                IF step_count = 0 OR NEW.published_by IS NULL OR NEW.published_at IS NULL THEN
                    RAISE EXCEPTION 'Tutorial requires steps and publisher' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.status='published' AND NEW.status='retired'
               AND NEW.published_by IS NOT DISTINCT FROM OLD.published_by
               AND NEW.published_at IS NOT DISTINCT FROM OLD.published_at THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Tutorial status transition is invalid' USING ERRCODE='23514';
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER equipment_tutorial_guard BEFORE INSERT OR UPDATE
        ON equipment_tutorials FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_equipment_tutorial()"""
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_equipment_tutorial_step()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE tutorial_status text;
        DECLARE source_version text;
        DECLARE expected_version text;
        BEGIN
            SELECT status, document_version_id INTO tutorial_status, expected_version
            FROM equipment_tutorials WHERE id=NEW.tutorial_id AND tenant_id=NEW.tenant_id;
            IF tutorial_status <> 'draft' THEN
                RAISE EXCEPTION 'Published tutorial steps are immutable' USING ERRCODE='23514';
            END IF;
            SELECT document_version_id INTO source_version FROM knowledge_chunks
            WHERE id=NEW.source_chunk_id AND tenant_id=NEW.tenant_id
              AND content=NEW.instruction AND content_sha256=NEW.source_content_sha256;
            IF source_version IS NULL OR source_version <> expected_version THEN
                RAISE EXCEPTION 'Tutorial step source does not match version'
                    USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER equipment_tutorial_step_guard BEFORE INSERT OR UPDATE
        ON equipment_tutorial_steps FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_equipment_tutorial_step()"""
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER equipment_tutorial_step_guard ON equipment_tutorial_steps")
    op.execute("DROP FUNCTION forgeagent_guard_equipment_tutorial_step()")
    op.execute("DROP TRIGGER equipment_tutorial_guard ON equipment_tutorials")
    op.execute("DROP FUNCTION forgeagent_guard_equipment_tutorial()")
    op.drop_index("ix_equipment_tutorial_events_session", table_name="equipment_tutorial_events")
    op.drop_table("equipment_tutorial_events")
    op.drop_table("equipment_tutorial_sessions")
    op.drop_table("equipment_tutorial_steps")
    op.drop_index("ix_equipment_tutorial_scope", table_name="equipment_tutorials")
    op.drop_index("uq_equipment_tutorial_trigger", table_name="equipment_tutorials")
    op.drop_table("equipment_tutorials")
    op.drop_constraint(
        "uq_knowledge_versions_tenant_document",
        "knowledge_document_versions",
        type_="unique",
    )
    op.drop_constraint("uq_knowledge_documents_tenant_line", "knowledge_documents", type_="unique")
