"""Tenant-scoped immutable Agent and Prompt versions.

Revision ID: 0009_agent_prompt_versions
Revises: 0008_run_model_binding
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_agent_prompt_versions"
down_revision = "0008_run_model_binding"
branch_labels = None
depends_on = None

_LEGACY_BINDING = """(
    (model_provider IS NULL AND model_name IS NULL AND prompt_version IS NULL)
    OR (model_provider IS NOT NULL AND model_name IS NOT NULL
        AND prompt_version IS NOT NULL AND (
            (model_provider = 'demo' AND model_name = 'manufacturing-demo'
                AND prompt_version = 'demo-rules-v1')
            OR (model_provider = 'deepseek'
                AND model_name IN ('deepseek-flash', 'deepseek-v4-pro')
                AND prompt_version = 'm5.4-v1')))
)"""


def upgrade() -> None:
    op.create_table(
        "agents",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("tenant_id", "slug", name="uq_agents_tenant_slug"),
        sa.CheckConstraint(
            "slug ~ '^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$'",
            name="agents_slug_check",
        ),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 100", name="agents_name_check"),
    )
    op.create_index("ix_agents_tenant", "agents", ["tenant_id", "created_at", "id"])
    op.execute(
        """CREATE FUNCTION forgeagent_guard_agent_identity()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF ROW(NEW.id, NEW.tenant_id, NEW.slug)
               IS DISTINCT FROM ROW(OLD.id, OLD.tenant_id, OLD.slug) THEN
                RAISE EXCEPTION 'Agent identity is immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER agents_identity_guard
        BEFORE UPDATE ON agents FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_agent_identity()"""
    )

    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("agent_id", sa.Text(), sa.ForeignKey("agents.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("agent_id", "revision", name="uq_prompt_versions_agent_revision"),
        sa.UniqueConstraint("id", "agent_id", name="uq_prompt_versions_id_agent"),
        sa.CheckConstraint("revision > 0", name="prompt_versions_revision_check"),
        sa.CheckConstraint(
            "(kind = 'demo_rules' AND content = '') OR "
            "(kind = 'system' AND length(content) BETWEEN 1 AND 6000 "
            "AND length(btrim(content)) > 0)",
            name="prompt_versions_content_check",
        ),
    )

    op.create_table(
        "agent_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("agent_id", sa.Text(), sa.ForeignKey("agents.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("model_provider", sa.Text(), nullable=False),
        sa.Column("model_name", sa.Text(), nullable=False),
        sa.Column("prompt_version_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["prompt_version_id", "agent_id"],
            ["prompt_versions.id", "prompt_versions.agent_id"],
            name="fk_agent_versions_prompt_agent",
        ),
        sa.UniqueConstraint("agent_id", "revision", name="uq_agent_versions_agent_revision"),
        sa.CheckConstraint("revision > 0", name="agent_versions_revision_check"),
        sa.CheckConstraint(
            "(model_provider = 'demo' AND model_name = 'manufacturing-demo') OR "
            "(model_provider = 'deepseek' "
            "AND model_name IN ('deepseek-flash', 'deepseek-v4-pro'))",
            name="agent_versions_model_check",
        ),
        sa.CheckConstraint(
            "(status = 'draft' AND published_at IS NULL) OR "
            "(status IN ('published', 'disabled') AND published_at IS NOT NULL)",
            name="agent_versions_status_check",
        ),
    )
    op.create_index("ix_agent_versions_agent", "agent_versions", ["agent_id", "revision"])

    # Prompt bodies and identity fields are permanent once stored. A new revision
    # is required for every edit, including edits to an unpublished draft.
    op.execute(
        """CREATE FUNCTION forgeagent_reject_prompt_version_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Prompt version is immutable' USING ERRCODE = '23514';
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER prompt_versions_immutable
        BEFORE UPDATE ON prompt_versions FOR EACH ROW
        EXECUTE FUNCTION forgeagent_reject_prompt_version_mutation()"""
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_agent_version()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE prompt_kind text;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'draft' OR NEW.published_at IS NOT NULL THEN
                    RAISE EXCEPTION 'Agent version must start as draft' USING ERRCODE = '23514';
                END IF;
                SELECT kind INTO prompt_kind FROM prompt_versions
                WHERE id = NEW.prompt_version_id AND agent_id = NEW.agent_id;
                IF prompt_kind IS NULL OR
                   (NEW.model_provider = 'demo' AND prompt_kind <> 'demo_rules') OR
                   (NEW.model_provider = 'deepseek' AND prompt_kind <> 'system') THEN
                    RAISE EXCEPTION 'Agent version prompt kind does not match model'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF ROW(NEW.id, NEW.agent_id, NEW.revision, NEW.model_provider,
                   NEW.model_name, NEW.prompt_version_id, NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.agent_id, OLD.revision, OLD.model_provider,
                   OLD.model_name, OLD.prompt_version_id, OLD.created_at) THEN
                RAISE EXCEPTION 'Agent version payload is immutable' USING ERRCODE = '23514';
            END IF;
            IF (OLD.status = 'draft' AND NEW.status = 'published'
                AND OLD.published_at IS NULL AND NEW.published_at IS NOT NULL)
               OR (OLD.status = 'published' AND NEW.status = 'disabled'
                   AND NEW.published_at IS NOT DISTINCT FROM OLD.published_at) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Agent version status transition is invalid' USING ERRCODE = '23514';
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER agent_versions_guard
        BEFORE INSERT OR UPDATE ON agent_versions FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_agent_version()"""
    )

    op.add_column("runs", sa.Column("agent_version_id", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_runs_agent_version", "runs", "agent_versions", ["agent_version_id"], ["id"]
    )
    # Historical Runs retain the exact M5.5 tuple rule. A configured Run also
    # needs a complete supported model tuple; its precise prompt ID is checked
    # by the insert trigger against the published version row.
    op.drop_constraint("runs_model_binding_check", "runs", type_="check")
    op.create_check_constraint(
        "runs_model_binding_check",
        "runs",
        "(agent_version_id IS NULL AND " + _LEGACY_BINDING + ") OR "
        "(agent_version_id IS NOT NULL AND model_provider IS NOT NULL "
        "AND model_name IS NOT NULL AND prompt_version IS NOT NULL AND "
        "((model_provider = 'demo' AND model_name = 'manufacturing-demo') OR "
        "(model_provider = 'deepseek' "
        "AND model_name IN ('deepseek-flash', 'deepseek-v4-pro'))))",
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_run_agent_version()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE saved record;
        DECLARE expected_prompt text;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.agent_version_id IS DISTINCT FROM OLD.agent_version_id OR
                   (OLD.agent_version_id IS NOT NULL AND
                    NEW.tenant_id IS DISTINCT FROM OLD.tenant_id) THEN
                    RAISE EXCEPTION 'Run Agent version is immutable' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.agent_version_id IS NULL THEN
                RETURN NEW;
            END IF;
            SELECT v.status, v.model_provider, v.model_name, a.tenant_id,
                   p.id AS prompt_id, p.kind
            INTO saved
            FROM agent_versions v
            JOIN agents a ON a.id = v.agent_id
            JOIN prompt_versions p ON p.id = v.prompt_version_id
            WHERE v.id = NEW.agent_version_id
            FOR SHARE OF v;
            IF NOT FOUND OR saved.status <> 'published' OR
               NEW.tenant_id IS DISTINCT FROM saved.tenant_id THEN
                RAISE EXCEPTION 'Agent version is unavailable for this tenant'
                    USING ERRCODE = '23514';
            END IF;
            expected_prompt := CASE WHEN saved.kind = 'demo_rules'
                THEN 'demo-rules-v1' ELSE 'prompt-' || saved.prompt_id END;
            IF ROW(NEW.model_provider, NEW.model_name, NEW.prompt_version)
               IS DISTINCT FROM
               ROW(saved.model_provider, saved.model_name, expected_prompt) THEN
                RAISE EXCEPTION 'Run model binding does not match Agent version'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER runs_agent_version_guard
        BEFORE INSERT OR UPDATE ON runs FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_run_agent_version()"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    # A rollback may not silently erase configurations or Run references.
    if connection.execute(sa.text("SELECT 1 FROM agents LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot remove saved Agent configurations")
    if (
        connection.execute(
            sa.text("SELECT 1 FROM runs WHERE agent_version_id IS NOT NULL LIMIT 1")
        ).first()
        is not None
    ):
        raise RuntimeError("Cannot remove saved Run Agent bindings")

    op.execute("DROP TRIGGER runs_agent_version_guard ON runs")
    op.execute("DROP FUNCTION forgeagent_guard_run_agent_version()")
    op.drop_constraint("runs_model_binding_check", "runs", type_="check")
    op.create_check_constraint("runs_model_binding_check", "runs", _LEGACY_BINDING)
    op.drop_constraint("fk_runs_agent_version", "runs", type_="foreignkey")
    op.drop_column("runs", "agent_version_id")
    op.execute("DROP TRIGGER agent_versions_guard ON agent_versions")
    op.execute("DROP FUNCTION forgeagent_guard_agent_version()")
    op.execute("DROP TRIGGER prompt_versions_immutable ON prompt_versions")
    op.execute("DROP FUNCTION forgeagent_reject_prompt_version_mutation()")
    op.drop_index("ix_agent_versions_agent", table_name="agent_versions")
    op.drop_table("agent_versions")
    op.drop_table("prompt_versions")
    op.drop_index("ix_agents_tenant", table_name="agents")
    op.execute("DROP TRIGGER agents_identity_guard ON agents")
    op.execute("DROP FUNCTION forgeagent_guard_agent_identity()")
    op.drop_table("agents")
