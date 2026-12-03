"""Model usage budgets, durable reports and append-only governance audit.

Revision ID: 0016_m8_governance_completion
Revises: 0015_enterprise_identity
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016_m8_governance_completion"
down_revision = "0015_enterprise_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    op.create_table(
        "tenant_ai_budgets",
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("monthly_token_limit", sa.BigInteger(), nullable=True),
        sa.Column("monthly_cost_microusd_limit", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "monthly_token_limit IS NULL OR monthly_token_limit > 0",
            name="tenant_ai_budget_token_check",
        ),
        sa.CheckConstraint(
            "monthly_cost_microusd_limit IS NULL OR monthly_cost_microusd_limit > 0",
            name="tenant_ai_budget_cost_check",
        ),
    )
    op.create_table(
        "model_usage_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("run_id", sa.Text(), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model_name", sa.Text(), nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("total_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cost_microusd", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("run_id", "sequence", name="uq_model_usage_run_sequence"),
        sa.CheckConstraint("sequence > 0", name="model_usage_sequence_check"),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 "
            "AND total_tokens >= input_tokens + output_tokens",
            name="model_usage_tokens_check",
        ),
        sa.CheckConstraint(
            "cost_microusd IS NULL OR cost_microusd >= 0", name="model_usage_cost_check"
        ),
    )
    op.create_index(
        "ix_model_usage_tenant_created", "model_usage_events", ["tenant_id", "created_at"]
    )

    op.create_table(
        "reports",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("run_id", sa.Text(), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False, unique=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("issued_by", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("approval_status", sa.Text(), nullable=True),
        sa.Column("source_step_sequence", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("run_id", "version", name="uq_reports_run_version"),
        sa.CheckConstraint("version > 0", name="reports_version_check"),
        sa.CheckConstraint("size_bytes > 0", name="reports_size_check"),
        sa.CheckConstraint("length(sha256) = 64", name="reports_sha_check"),
        sa.CheckConstraint("source_step_sequence > 0", name="reports_step_check"),
    )
    op.create_index("ix_reports_tenant_created", "reports", ["tenant_id", "created_at"])
    op.create_table(
        "report_deliveries",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("report_id", sa.Text(), sa.ForeignKey("reports.id"), nullable=False),
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("actor", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    op.create_table(
        "governance_retention_policies",
        sa.Column("tenant_id", sa.Text(), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("audit_min_days", sa.Integer(), nullable=False, server_default="365"),
        sa.Column("report_retention_days", sa.Integer(), nullable=False, server_default="365"),
        sa.Column("legal_hold", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("audit_min_days BETWEEN 30 AND 3650", name="retention_audit_check"),
        sa.CheckConstraint(
            "report_retention_days BETWEEN 30 AND 3650", name="retention_report_check"
        ),
    )
    op.create_table(
        "governance_audit_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        # 审计是租户删除后的合规墓碑；保存 ID 快照而不建立可级联外键。
        sa.Column("tenant_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=True),
        sa.Column("resource_type", sa.Text(), nullable=False),
        sa.Column("resource_id", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("previous_hash", sa.Text(), nullable=True),
        sa.Column("event_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(event_hash) = 64", name="governance_audit_hash_check"),
        sa.CheckConstraint(
            "previous_hash IS NULL OR length(previous_hash) = 64",
            name="governance_audit_previous_hash_check",
        ),
    )
    op.create_index("ix_governance_audit_tenant_id", "governance_audit_events", ["tenant_id", "id"])
    op.execute(
        """CREATE FUNCTION forgeagent_append_governance_audit(
            p_tenant text, p_action text, p_actor text, p_resource_type text,
            p_resource_id text, p_details jsonb) RETURNS bigint
        LANGUAGE plpgsql AS $$
        DECLARE prior text;
        DECLARE happened timestamptz := clock_timestamp();
        DECLARE digest_value text;
        DECLARE inserted_id bigint;
        BEGIN
            IF p_tenant IS NULL OR p_action IS NULL OR p_resource_type IS NULL
               OR p_resource_id IS NULL OR p_details IS NULL THEN
                RAISE EXCEPTION 'Governance audit fields are required' USING ERRCODE='23514';
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant, 804));
            SELECT event_hash INTO prior FROM governance_audit_events
            WHERE tenant_id=p_tenant ORDER BY id DESC LIMIT 1;
            digest_value := encode(digest(
                coalesce(prior, '') || '|' || p_tenant || '|' || p_action || '|' ||
                coalesce(p_actor, '') || '|' || p_resource_type || '|' || p_resource_id || '|' ||
                p_details::text || '|' || happened::text, 'sha256'), 'hex');
            INSERT INTO governance_audit_events
                (tenant_id, action, actor, resource_type, resource_id, details,
                 previous_hash, event_hash, created_at)
            VALUES (p_tenant, p_action, p_actor, p_resource_type, p_resource_id, p_details,
                    prior, digest_value, happened) RETURNING id INTO inserted_id;
            RETURN inserted_id;
        END $$"""
    )
    op.execute(
        """CREATE FUNCTION forgeagent_reject_governance_audit_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Governance audit is append-only' USING ERRCODE='23514';
        END $$"""
    )
    op.execute(
        "CREATE TRIGGER governance_audit_immutable BEFORE UPDATE OR DELETE ON "
        "governance_audit_events FOR EACH ROW "
        "EXECUTE FUNCTION forgeagent_reject_governance_audit_mutation()"
    )


def downgrade() -> None:
    connection = op.get_bind()
    for table in ("governance_audit_events", "report_deliveries", "reports", "model_usage_events"):
        if connection.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Cannot remove persisted M8 governance evidence")
    op.execute("DROP TRIGGER governance_audit_immutable ON governance_audit_events")
    op.execute("DROP FUNCTION forgeagent_reject_governance_audit_mutation()")
    op.execute("DROP FUNCTION forgeagent_append_governance_audit(text,text,text,text,text,jsonb)")
    op.drop_index("ix_governance_audit_tenant_id", table_name="governance_audit_events")
    op.drop_table("governance_audit_events")
    op.drop_table("governance_retention_policies")
    op.drop_table("report_deliveries")
    op.drop_index("ix_reports_tenant_created", table_name="reports")
    op.drop_table("reports")
    op.drop_index("ix_model_usage_tenant_created", table_name="model_usage_events")
    op.drop_table("model_usage_events")
    op.drop_table("tenant_ai_budgets")
