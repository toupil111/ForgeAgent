"""M8 governance persistence against PostgreSQL, including immutable evidence."""

import os
from uuid import uuid4

import pytest
from harness_core.application.ports import ModelUsage
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from platform_services.governance.repository import BudgetExceeded, PostgresGovernanceStore
from platform_services.identity.repository import PostgresIdentityStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


@pytest.mark.asyncio
async def test_usage_budget_report_and_immutable_audit_chain() -> None:
    engine = create_async_engine(get_settings().database_url)
    identity = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:12]
    tenant_id, admin_id = await identity.create_tenant_admin(
        f"m8-{suffix}", "M8 Evidence Tenant", f"m8-{suffix}@example.test", "m8-test-password"
    )
    run_id = str(uuid4())
    await PostgresRunStore(engine).create(
        run_id, "M8 governance", tenant_id=tenant_id, created_by=admin_id
    )
    store = PostgresGovernanceStore(
        engine,
        input_cost_per_million_microusd=1_000_000,
        output_cost_per_million_microusd=2_000_000,
    )

    await store.set_budget(tenant_id, admin_id, 30, 1_000)
    usage = ModelUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    await store.record_usage(run_id, 1, "deepseek", "deepseek-flash", usage)
    await store.record_usage(run_id, 1, "deepseek", "deepseek-flash", usage)
    budget = await store.get_budget(tenant_id)
    assert budget["calls"] == 1 and budget["used_tokens"] == 15
    assert budget["used_cost_microusd"] == 20

    await store.set_budget(tenant_id, admin_id, 15, 1_000)
    with pytest.raises(BudgetExceeded):
        await store.check_budget(run_id)

    report = await store.issue_report(
        tenant_id,
        run_id,
        admin_id,
        "report.xlsx",
        f"reports/{tenant_id}/report.xlsx",
        b"PK durable report",
        "approved",
        1,
    )
    await store.record_delivery(tenant_id, str(report["id"]), admin_id)
    assert await store.verify_audit_chain(tenant_id)

    with pytest.raises(DBAPIError):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE governance_audit_events SET action='tampered' WHERE tenant_id=:tenant"
                ),
                {"tenant": tenant_id},
            )
    with pytest.raises(DBAPIError):
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM governance_audit_events WHERE tenant_id=:tenant"),
                {"tenant": tenant_id},
            )
    await engine.dispose()
