"""Pin a non-secret model identity to each new Run.

Revision ID: 0008_run_model_binding
Revises: 0007_run_trace_origin
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_run_model_binding"
down_revision = "0007_run_trace_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing Runs keep all three columns NULL and are interpreted as demo by
    # the application. New Runs write the complete tuple with their first event.
    for name in ("model_provider", "model_name", "prompt_version"):
        op.add_column("runs", sa.Column(name, sa.Text(), nullable=True))
    op.create_check_constraint(
        "runs_model_binding_check",
        "runs",
        "(model_provider IS NULL AND model_name IS NULL AND prompt_version IS NULL) OR "
        "(model_provider IS NOT NULL AND model_name IS NOT NULL "
        "AND prompt_version IS NOT NULL AND ("
        "(model_provider = 'demo' AND model_name = 'manufacturing-demo' "
        "AND prompt_version = 'demo-rules-v1') OR "
        "(model_provider = 'deepseek' "
        "AND model_name IN ('deepseek-flash', 'deepseek-v4-pro') "
        "AND prompt_version = 'm5.4-v1')))",
    )
    # A CHECK verifies allowed tuples; the trigger also prevents later SQL
    # updates from changing which model an already queued Run will use.
    op.execute(
        """CREATE FUNCTION forgeagent_reject_run_model_binding_change()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF ROW(NEW.model_provider, NEW.model_name, NEW.prompt_version)
               IS DISTINCT FROM
               ROW(OLD.model_provider, OLD.model_name, OLD.prompt_version) THEN
                RAISE EXCEPTION 'Run model binding is immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$"""
    )
    op.execute(
        """CREATE TRIGGER runs_model_binding_immutable
        BEFORE UPDATE ON runs FOR EACH ROW
        EXECUTE FUNCTION forgeagent_reject_run_model_binding_change()"""
    )


def downgrade() -> None:
    connection = op.get_bind()
    # Do not silently erase a committed model choice. The old NULL records are
    # the only rows that can be represented by the previous schema.
    bound = connection.execute(
        sa.text("SELECT 1 FROM runs WHERE model_provider IS NOT NULL LIMIT 1")
    ).first()
    if bound is not None:
        raise RuntimeError("Cannot remove saved Run model bindings")
    op.execute("DROP TRIGGER runs_model_binding_immutable ON runs")
    op.execute("DROP FUNCTION forgeagent_reject_run_model_binding_change()")
    op.drop_constraint("runs_model_binding_check", "runs", type_="check")
    for name in ("prompt_version", "model_name", "model_provider"):
        op.drop_column("runs", name)
