"""Versioned Workflow and Policy governance with configuration audit.

Revision ID: 0011_workflow_policy_versions
Revises: 0010_tool_versions
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_workflow_policy_versions"
down_revision = "0010_tool_versions"
branch_labels = None
depends_on = None


def _version_table(name: str, key_name: str, key_check: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column(key_name, sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("definition", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("tenant_id", key_name, "revision", name=f"uq_{name}_revision"),
        sa.CheckConstraint("revision >= 0", name=f"{name}_revision_check"),
        sa.CheckConstraint(key_check, name=f"{name}_key_check"),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 100", name=f"{name}_name_check"),
        sa.CheckConstraint("jsonb_typeof(definition) = 'object'", name=f"{name}_definition_check"),
        sa.CheckConstraint(
            "(status = 'draft' AND published_at IS NULL) OR "
            "(status IN ('published', 'disabled') AND published_at IS NOT NULL)",
            name=f"{name}_status_check",
        ),
    )
    op.create_index(f"ix_{name}_tenant", name, ["tenant_id", key_name, "revision"])


def upgrade() -> None:
    _version_table(
        "workflow_versions",
        "adapter_key",
        "adapter_key = 'manufacturing_approval_v1'",
    )
    _version_table(
        "policy_versions",
        "policy_key",
        "policy_key IN ('manufacturing_standard_v1', 'manufacturing_admin_only_v1')",
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_governance_version()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'draft' OR NEW.published_at IS NOT NULL THEN
                    RAISE EXCEPTION 'Governance must start as draft' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF (TG_TABLE_NAME = 'workflow_versions'
                AND to_jsonb(NEW)->>'adapter_key' IS DISTINCT FROM
                    to_jsonb(OLD)->>'adapter_key')
               OR (TG_TABLE_NAME = 'policy_versions'
                   AND to_jsonb(NEW)->>'policy_key' IS DISTINCT FROM
                       to_jsonb(OLD)->>'policy_key') THEN
                RAISE EXCEPTION 'Governance version key is immutable' USING ERRCODE = '23514';
            END IF;
            IF ROW(NEW.id, NEW.tenant_id, NEW.revision, NEW.name, NEW.definition, NEW.created_at)
               IS DISTINCT FROM
               ROW(OLD.id, OLD.tenant_id, OLD.revision, OLD.name, OLD.definition, OLD.created_at)
               THEN
                RAISE EXCEPTION 'Governance version payload is immutable' USING ERRCODE = '23514';
            END IF;
            IF (OLD.status = 'draft' AND NEW.status = 'published'
                AND OLD.published_at IS NULL AND NEW.published_at IS NOT NULL)
               OR (OLD.status = 'published' AND NEW.status = 'disabled'
                   AND NEW.published_at IS NOT DISTINCT FROM OLD.published_at) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Governance status transition is invalid' USING ERRCODE = '23514';
        END
        $$"""
    )
    op.execute(
        "CREATE TRIGGER workflow_versions_guard BEFORE INSERT OR UPDATE ON workflow_versions "
        "FOR EACH ROW EXECUTE FUNCTION forgeagent_guard_governance_version()"
    )
    op.execute(
        "CREATE TRIGGER policy_versions_guard BEFORE INSERT OR UPDATE ON policy_versions "
        "FOR EACH ROW EXECUTE FUNCTION forgeagent_guard_governance_version()"
    )

    op.add_column(
        "agent_versions",
        sa.Column("governance_policy", sa.Text(), nullable=False, server_default="legacy"),
    )
    op.create_check_constraint(
        "agent_versions_governance_policy_check",
        "agent_versions",
        "governance_policy IN ('legacy', 'configured')",
    )
    op.alter_column("agent_versions", "governance_policy", server_default="configured")
    op.create_table(
        "agent_version_governance",
        sa.Column("agent_version_id", sa.Text(), nullable=False, primary_key=True),
        sa.Column("workflow_version_id", sa.Text(), nullable=False),
        sa.Column("policy_version_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_version_id"],
            ["agent_versions.id"],
            ondelete="CASCADE",
            name="fk_agent_governance_agent_version",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_version_id"],
            ["workflow_versions.id"],
            name="fk_agent_governance_workflow_version",
        ),
        sa.ForeignKeyConstraint(
            ["policy_version_id"],
            ["policy_versions.id"],
            name="fk_agent_governance_policy_version",
        ),
    )
    op.create_index(
        "ix_agent_governance_workflow", "agent_version_governance", ["workflow_version_id"]
    )
    op.create_index("ix_agent_governance_policy", "agent_version_governance", ["policy_version_id"])
    op.execute(
        """CREATE FUNCTION forgeagent_guard_agent_governance_binding()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE parent_status text;
        DECLARE parent_policy text;
        DECLARE parent_tenant text;
        DECLARE workflow_status text;
        DECLARE workflow_tenant text;
        DECLARE policy_status text;
        DECLARE policy_tenant text;
        DECLARE target_version_id text;
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'Governance binding cannot be updated' USING ERRCODE = '23514';
            END IF;
            target_version_id := CASE WHEN TG_OP = 'DELETE'
                THEN OLD.agent_version_id ELSE NEW.agent_version_id END;
            SELECT v.status, v.governance_policy, a.tenant_id
            INTO parent_status, parent_policy, parent_tenant
            FROM agent_versions v JOIN agents a ON a.id = v.agent_id
            WHERE v.id = target_version_id FOR UPDATE OF v;
            IF NOT FOUND THEN
                IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
                RAISE EXCEPTION 'Agent version is unavailable' USING ERRCODE = '23514';
            END IF;
            IF parent_status <> 'draft' OR parent_policy <> 'configured' THEN
                RAISE EXCEPTION 'Published governance is immutable' USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            SELECT tenant_id, status INTO workflow_tenant, workflow_status
            FROM workflow_versions WHERE id = NEW.workflow_version_id FOR SHARE;
            SELECT tenant_id, status INTO policy_tenant, policy_status
            FROM policy_versions WHERE id = NEW.policy_version_id FOR SHARE;
            IF workflow_status <> 'published' OR policy_status <> 'published'
               OR workflow_tenant <> parent_tenant OR policy_tenant <> parent_tenant THEN
                RAISE EXCEPTION 'Governance versions are unavailable for this Agent tenant'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        "CREATE TRIGGER agent_version_governance_guard BEFORE INSERT OR UPDATE OR DELETE "
        "ON agent_version_governance FOR EACH ROW "
        "EXECUTE FUNCTION forgeagent_guard_agent_governance_binding()"
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_agent_governance_policy()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE binding_count integer;
        DECLARE unavailable_count integer;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.governance_policy <> 'configured' THEN
                    RAISE EXCEPTION 'New Agent versions require configured governance'
                        USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.governance_policy IS DISTINCT FROM OLD.governance_policy THEN
                RAISE EXCEPTION 'Agent governance policy is immutable' USING ERRCODE = '23514';
            END IF;
            IF OLD.status = 'draft' AND NEW.status = 'published'
               AND NEW.governance_policy = 'configured' THEN
                SELECT count(*), count(*) FILTER (
                    WHERE w.status <> 'published' OR p.status <> 'published'
                    OR w.tenant_id <> a.tenant_id OR p.tenant_id <> a.tenant_id)
                INTO binding_count, unavailable_count
                FROM agents a JOIN agent_versions v ON v.agent_id = a.id
                LEFT JOIN agent_version_governance g ON g.agent_version_id = v.id
                LEFT JOIN workflow_versions w ON w.id = g.workflow_version_id
                LEFT JOIN policy_versions p ON p.id = g.policy_version_id
                WHERE v.id = NEW.id AND g.agent_version_id IS NOT NULL;
                IF binding_count <> 1 OR unavailable_count <> 0 THEN
                    RAISE EXCEPTION 'Agent version requires available governance versions'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        "CREATE TRIGGER agent_governance_policy_guard BEFORE INSERT OR UPDATE ON agent_versions "
        "FOR EACH ROW EXECUTE FUNCTION forgeagent_guard_agent_governance_policy()"
    )
    op.execute(
        """CREATE FUNCTION forgeagent_guard_run_governance()
        RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE policy text;
        DECLARE valid_count integer;
        BEGIN
            IF NEW.agent_version_id IS NULL THEN RETURN NEW; END IF;
            SELECT governance_policy INTO policy FROM agent_versions
            WHERE id = NEW.agent_version_id;
            IF policy = 'configured' THEN
                SELECT count(*) INTO valid_count
                FROM agent_version_governance g
                JOIN workflow_versions w ON w.id = g.workflow_version_id
                JOIN policy_versions p ON p.id = g.policy_version_id
                WHERE g.agent_version_id = NEW.agent_version_id
                  AND w.tenant_id = NEW.tenant_id AND p.tenant_id = NEW.tenant_id
                  AND w.status = 'published' AND p.status = 'published';
                IF valid_count <> 1 THEN
                    RAISE EXCEPTION 'Run governance versions are unavailable'
                        USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        "CREATE TRIGGER runs_governance_guard BEFORE INSERT ON runs FOR EACH ROW "
        "EXECUTE FUNCTION forgeagent_guard_run_governance()"
    )

    op.create_table(
        "configuration_audit_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column(
            "details", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "length(actor) BETWEEN 1 AND 200", name="configuration_audit_actor_check"
        ),
        sa.CheckConstraint(
            "action IN ('published', 'disabled', 'governance_bound')",
            name="configuration_audit_action_check",
        ),
        sa.CheckConstraint(
            "entity_type IN ('workflow_version', 'policy_version', 'agent_version')",
            name="configuration_audit_entity_type_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name="configuration_audit_details_check"
        ),
    )
    op.create_index(
        "ix_configuration_audit_tenant",
        "configuration_audit_events",
        ["tenant_id", "created_at", "id"],
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM configuration_audit_events LIMIT 1")).first():
        raise RuntimeError("Cannot remove configuration audit events")
    if connection.execute(sa.text("SELECT 1 FROM workflow_versions LIMIT 1")).first():
        raise RuntimeError("Cannot remove saved Workflow versions")
    if connection.execute(sa.text("SELECT 1 FROM policy_versions LIMIT 1")).first():
        raise RuntimeError("Cannot remove saved Policy versions")
    op.drop_index("ix_configuration_audit_tenant", table_name="configuration_audit_events")
    op.drop_table("configuration_audit_events")
    op.execute("DROP TRIGGER runs_governance_guard ON runs")
    op.execute("DROP FUNCTION forgeagent_guard_run_governance()")
    op.execute("DROP TRIGGER agent_governance_policy_guard ON agent_versions")
    op.execute("DROP FUNCTION forgeagent_guard_agent_governance_policy()")
    op.execute("DROP TRIGGER agent_version_governance_guard ON agent_version_governance")
    op.execute("DROP FUNCTION forgeagent_guard_agent_governance_binding()")
    op.drop_index("ix_agent_governance_policy", table_name="agent_version_governance")
    op.drop_index("ix_agent_governance_workflow", table_name="agent_version_governance")
    op.drop_table("agent_version_governance")
    op.drop_constraint("agent_versions_governance_policy_check", "agent_versions", type_="check")
    op.drop_column("agent_versions", "governance_policy")
    op.execute("DROP TRIGGER policy_versions_guard ON policy_versions")
    op.execute("DROP TRIGGER workflow_versions_guard ON workflow_versions")
    op.execute("DROP FUNCTION forgeagent_guard_governance_version()")
    op.drop_index("ix_policy_versions_tenant", table_name="policy_versions")
    op.drop_table("policy_versions")
    op.drop_index("ix_workflow_versions_tenant", table_name="workflow_versions")
    op.drop_table("workflow_versions")
