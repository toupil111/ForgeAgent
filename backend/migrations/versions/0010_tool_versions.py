"""Tenant Tool versions and immutable Agent-version bindings.

Revision ID: 0010_tool_versions
Revises: 0009_agent_prompt_versions
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010_tool_versions"
down_revision = "0009_agent_prompt_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tool_versions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("adapter_key", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("arguments_schema", postgresql.JSONB(), nullable=False),
        sa.Column("timeout_seconds", sa.Float(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "tenant_id", "adapter_key", "revision", name="uq_tool_version_revision"
        ),
        sa.UniqueConstraint("id", "adapter_key", name="uq_tool_version_id_adapter"),
        sa.CheckConstraint("revision >= 0", name="tool_version_revision_check"),
        sa.CheckConstraint(
            "adapter_key IN ('echo', 'production_daily_kpis', 'manufacturing_daily_analysis')",
            name="tool_version_adapter_check",
        ),
        sa.CheckConstraint(
            "length(description) BETWEEN 1 AND 500", name="tool_version_description_check"
        ),
        sa.CheckConstraint(
            "timeout_seconds >= 0.1 AND timeout_seconds <= 10.0",
            name="tool_version_timeout_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(arguments_schema) = 'object'", name="tool_version_schema_check"
        ),
        sa.CheckConstraint(
            "(status = 'draft' AND published_at IS NULL) OR "
            "(status IN ('published', 'disabled') AND published_at IS NOT NULL)",
            name="tool_version_status_check",
        ),
    )
    op.create_index(
        "ix_tool_versions_tenant", "tool_versions", ["tenant_id", "adapter_key", "revision"]
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_tool_version()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'draft' OR NEW.published_at IS NOT NULL THEN
                    RAISE EXCEPTION 'Tool version must start as draft' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF ROW(NEW.id, NEW.tenant_id, NEW.adapter_key, NEW.revision,
                   NEW.description, NEW.arguments_schema, NEW.timeout_seconds, NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.tenant_id, OLD.adapter_key, OLD.revision,
                   OLD.description, OLD.arguments_schema, OLD.timeout_seconds, OLD.created_at) THEN
                RAISE EXCEPTION 'Tool version payload is immutable' USING ERRCODE = '23514';
            END IF;
            IF (OLD.status = 'draft' AND NEW.status = 'published'
                AND OLD.published_at IS NULL AND NEW.published_at IS NOT NULL)
               OR (OLD.status = 'published' AND NEW.status = 'disabled'
                   AND NEW.published_at IS NOT DISTINCT FROM OLD.published_at) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Tool version status transition is invalid' USING ERRCODE = '23514';
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER tool_versions_guard BEFORE INSERT OR UPDATE ON tool_versions
        FOR EACH ROW EXECUTE FUNCTION forgeagent_guard_tool_version()"""
    )

    # Rows created by M6.1 retain their exact three-tool behavior. Future rows
    # must declare an immutable set of published Tool versions before release.
    op.add_column(
        "agent_versions",
        sa.Column("tool_policy", sa.Text(), nullable=False, server_default="legacy"),
    )
    op.create_check_constraint(
        "agent_versions_tool_policy_check",
        "agent_versions",
        "tool_policy IN ('legacy', 'configured')",
    )
    op.alter_column("agent_versions", "tool_policy", server_default="configured")
    op.create_table(
        "agent_version_tools",
        sa.Column("agent_version_id", sa.Text(), nullable=False),
        sa.Column("tool_version_id", sa.Text(), nullable=False),
        sa.Column("adapter_key", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_version_id"],
            ["agent_versions.id"],
            ondelete="CASCADE",
            name="fk_agent_version_tools_agent_version",
        ),
        sa.ForeignKeyConstraint(
            ["tool_version_id", "adapter_key"],
            ["tool_versions.id", "tool_versions.adapter_key"],
            name="fk_agent_version_tools_tool_adapter",
        ),
        sa.PrimaryKeyConstraint("agent_version_id", "adapter_key"),
        sa.UniqueConstraint("agent_version_id", "tool_version_id", name="uq_agent_version_tool"),
    )
    op.create_index("ix_agent_version_tools_tool", "agent_version_tools", ["tool_version_id"])
    op.execute(
        """CREATE FUNCTION forgeagent_guard_agent_tool_binding()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE parent_status text;
        DECLARE parent_policy text;
        DECLARE parent_tenant text;
        DECLARE tool_tenant text;
        DECLARE tool_status text;
        DECLARE target_version_id text;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'Tool binding cannot be updated' USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'DELETE' THEN
                target_version_id := OLD.agent_version_id;
            ELSE
                target_version_id := NEW.agent_version_id;
            END IF;
            SELECT v.status, v.tool_policy, a.tenant_id
            INTO parent_status, parent_policy, parent_tenant
            FROM agent_versions v JOIN agents a ON a.id = v.agent_id
            WHERE v.id = target_version_id
            FOR UPDATE OF v;
            IF NOT FOUND THEN
                -- A parent DELETE cascades to its bindings. It is still guarded
                -- by Run references and does not mutate a surviving version.
                IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
                RAISE EXCEPTION 'Agent version is unavailable' USING ERRCODE = '23514';
            END IF;
            IF parent_status <> 'draft' OR parent_policy <> 'configured' THEN
                RAISE EXCEPTION 'Agent Tool binding is immutable after publish'
                    USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            SELECT tenant_id, status INTO tool_tenant, tool_status
            FROM tool_versions WHERE id = NEW.tool_version_id
              AND adapter_key = NEW.adapter_key FOR SHARE;
            IF NOT FOUND OR tool_tenant <> parent_tenant OR tool_status <> 'published' THEN
                RAISE EXCEPTION 'Tool version is unavailable for this Agent tenant'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER agent_version_tools_guard
        BEFORE INSERT OR UPDATE OR DELETE ON agent_version_tools FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_agent_tool_binding()"""
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_agent_tool_policy()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE bound record;
        DECLARE bound_count integer := 0;
        DECLARE agent_tenant text;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.tool_policy <> 'configured' THEN
                    RAISE EXCEPTION 'New Agent versions require configured Tools'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.tool_policy IS DISTINCT FROM OLD.tool_policy THEN
                RAISE EXCEPTION 'Agent Tool policy is immutable' USING ERRCODE = '23514';
            END IF;
            IF OLD.status = 'draft' AND NEW.status = 'published'
               AND NEW.tool_policy = 'configured' THEN
                SELECT tenant_id INTO agent_tenant FROM agents WHERE id = NEW.agent_id;
                FOR bound IN
                    SELECT t.status, t.tenant_id FROM agent_version_tools b
                    JOIN tool_versions t ON t.id = b.tool_version_id
                    WHERE b.agent_version_id = NEW.id FOR SHARE OF t
                LOOP
                    bound_count := bound_count + 1;
                    IF bound.status <> 'published' OR bound.tenant_id <> agent_tenant THEN
                        RAISE EXCEPTION 'Agent Tool version is unavailable'
                            USING ERRCODE = '23514';
                    END IF;
                END LOOP;
                IF bound_count = 0 THEN
                    RAISE EXCEPTION 'Agent version requires at least one Tool'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER agent_tool_policy_guard
        BEFORE INSERT OR UPDATE ON agent_versions FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_agent_tool_policy()"""
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_run_tool_versions()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE policy text;
        DECLARE bound record;
        DECLARE bound_count integer := 0;
        BEGIN
            IF NEW.agent_version_id IS NULL THEN RETURN NEW; END IF;
            SELECT tool_policy INTO policy FROM agent_versions WHERE id = NEW.agent_version_id;
            IF policy = 'configured' THEN
                FOR bound IN
                    SELECT t.status, t.tenant_id FROM agent_version_tools b
                    JOIN tool_versions t ON t.id = b.tool_version_id
                    WHERE b.agent_version_id = NEW.agent_version_id FOR SHARE OF t
                LOOP
                    bound_count := bound_count + 1;
                    IF bound.status <> 'published' OR bound.tenant_id <> NEW.tenant_id THEN
                        RAISE EXCEPTION 'Run Tool version is unavailable'
                            USING ERRCODE = '23514';
                    END IF;
                END LOOP;
                IF bound_count = 0 THEN
                    RAISE EXCEPTION 'Run has no configured Tools' USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER runs_tool_versions_guard BEFORE INSERT ON runs FOR EACH ROW
        EXECUTE FUNCTION forgeagent_guard_run_tool_versions()"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM tool_versions LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot remove saved Tool versions")
    if (
        connection.execute(
            sa.text("SELECT 1 FROM agent_versions WHERE tool_policy = 'configured' LIMIT 1")
        ).first()
        is not None
    ):
        raise RuntimeError("Cannot remove configured Agent versions")
    op.execute("DROP TRIGGER runs_tool_versions_guard ON runs")
    op.execute("DROP FUNCTION forgeagent_guard_run_tool_versions()")
    op.execute("DROP TRIGGER agent_tool_policy_guard ON agent_versions")
    op.execute("DROP FUNCTION forgeagent_guard_agent_tool_policy()")
    op.execute("DROP TRIGGER agent_version_tools_guard ON agent_version_tools")
    op.execute("DROP FUNCTION forgeagent_guard_agent_tool_binding()")
    op.drop_index("ix_agent_version_tools_tool", table_name="agent_version_tools")
    op.drop_table("agent_version_tools")
    op.drop_constraint("agent_versions_tool_policy_check", "agent_versions", type_="check")
    op.drop_column("agent_versions", "tool_policy")
    op.execute("DROP TRIGGER tool_versions_guard ON tool_versions")
    op.execute("DROP FUNCTION forgeagent_guard_tool_version()")
    op.drop_index("ix_tool_versions_tenant", table_name="tool_versions")
    op.drop_table("tool_versions")
