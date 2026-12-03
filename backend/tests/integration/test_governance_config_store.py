"""M6.3 Workflow/Policy 固定、租户边界和审计（真实 PostgreSQL）。"""

import json
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import uuid4

import pytest
from harness_core.application.model_binding import ModelBinding
from platform_services.configuration.governance_catalog import get_policy
from platform_services.configuration.governance_repository import (
    PostgresGovernanceConfigStore,
)
from platform_services.configuration.repository import PostgresAgentConfigStore
from platform_services.identity.repository import PostgresIdentityStore
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


@dataclass
class GovernanceDatabase:
    engine: AsyncEngine
    governance: PostgresGovernanceConfigStore
    agents: PostgresAgentConfigStore
    tenant_id: str
    admin_id: str
    other_tenant_id: str


@pytest.fixture
async def database() -> AsyncIterator[GovernanceDatabase]:
    engine = create_async_engine(get_settings().database_url)
    identities = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:12]
    tenant_id, admin_id = await identities.create_tenant_admin(
        f"governance-a-{suffix}",
        "Governance A",
        f"governance-a-{suffix}@example.test",
        "test-password-123",
    )
    other_tenant_id, _ = await identities.create_tenant_admin(
        f"governance-b-{suffix}",
        "Governance B",
        f"governance-b-{suffix}@example.test",
        "test-password-123",
    )
    fixture = GovernanceDatabase(
        engine,
        PostgresGovernanceConfigStore(engine),
        PostgresAgentConfigStore(engine),
        tenant_id,
        admin_id,
        other_tenant_id,
    )
    try:
        yield fixture
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM configuration_audit_events WHERE tenant_id IN (:a, :b)"),
                {"a": tenant_id, "b": other_tenant_id},
            )
            await connection.execute(
                text(
                    "DELETE FROM agent_versions WHERE agent_id IN "
                    "(SELECT id FROM agents WHERE tenant_id IN (:a, :b))"
                ),
                {"a": tenant_id, "b": other_tenant_id},
            )
            await connection.execute(
                text(
                    "DELETE FROM prompt_versions WHERE agent_id IN "
                    "(SELECT id FROM agents WHERE tenant_id IN (:a, :b))"
                ),
                {"a": tenant_id, "b": other_tenant_id},
            )
            await connection.execute(
                text("DELETE FROM agents WHERE tenant_id IN (:a, :b)"),
                {"a": tenant_id, "b": other_tenant_id},
            )
            for table in ("tool_versions", "workflow_versions", "policy_versions"):
                await connection.execute(
                    text(f"DELETE FROM {table} WHERE tenant_id IN (:a, :b)"),
                    {"a": tenant_id, "b": other_tenant_id},
                )
            await connection.execute(
                text("DELETE FROM users WHERE tenant_id IN (:a, :b)"),
                {"a": tenant_id, "b": other_tenant_id},
            )
            await connection.execute(
                text("DELETE FROM tenants WHERE id IN (:a, :b)"),
                {"a": tenant_id, "b": other_tenant_id},
            )
        await engine.dispose()


async def _draft(database: GovernanceDatabase) -> tuple[str, str]:
    agent = await database.agents.create_agent(
        database.tenant_id, "governed-agent", "受治理制造 Agent"
    )
    prompt = await database.agents.create_prompt(agent["id"], database.tenant_id, "demo_rules", "")
    version = await database.agents.create_version(
        agent["id"],
        database.tenant_id,
        "demo",
        "manufacturing-demo",
        prompt["id"],
    )
    return str(agent["id"]), str(version["id"])


@pytest.mark.asyncio
async def test_governance_is_pinned_audited_and_disabled_only_blocks_new_runs(
    database: GovernanceDatabase,
) -> None:
    agent_id, version_id = await _draft(database)
    default = await database.governance.load_for_run(version_id, database.tenant_id)
    assert default is not None
    assert default["decision_roles"] == ["approver", "admin"]

    workflow = await database.governance.create_workflow(
        database.tenant_id, "manufacturing_approval_v1"
    )
    workflow = await database.governance.publish_workflow(
        workflow["id"], database.tenant_id, database.admin_id
    )
    policy = await database.governance.create_policy(
        database.tenant_id, "manufacturing_admin_only_v1"
    )
    policy = await database.governance.publish_policy(
        policy["id"], database.tenant_id, database.admin_id
    )
    await database.governance.replace_agent_governance(
        agent_id,
        version_id,
        database.tenant_id,
        workflow["id"],
        policy["id"],
        database.admin_id,
    )
    await database.agents.publish_version(
        agent_id, version_id, database.tenant_id, database.admin_id
    )
    pinned = await database.governance.load_for_run(version_id, database.tenant_id)
    assert pinned is not None and pinned["decision_roles"] == ["admin"]
    with pytest.raises(RuntimeError):
        await database.governance.load_for_run(version_id, database.other_tenant_id)
    with pytest.raises(ValueError):
        await database.governance.replace_agent_governance(
            agent_id,
            version_id,
            database.tenant_id,
            workflow["id"],
            policy["id"],
            database.admin_id,
        )

    await database.governance.disable_policy(policy["id"], database.tenant_id, database.admin_id)
    with pytest.raises(ValueError, match="governance"):
        await database.agents.resolve_for_new(version_id, database.tenant_id, ModelBinding.demo())
    restored = await database.governance.load_for_run(version_id, database.tenant_id)
    assert restored is not None and restored["policy_version_id"] == policy["id"]
    events = await database.governance.list_audit(database.tenant_id)
    assert {item["action"] for item in events} >= {
        "published",
        "disabled",
        "governance_bound",
    }
    assert await database.governance.list_audit(database.other_tenant_id) == []


@pytest.mark.asyncio
async def test_contract_and_database_guards_reject_forgery(database: GovernanceDatabase) -> None:
    agent_id, version_id = await _draft(database)
    strict = get_policy("manufacturing_admin_only_v1")
    assert strict is not None
    forged_id = str(uuid4())
    async with database.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO policy_versions "
                "(id, tenant_id, policy_key, revision, name, definition) "
                "VALUES (:id, :tenant_id, :policy_key, 99, 'Forged', "
                "CAST(:definition AS jsonb))"
            ),
            {
                "id": forged_id,
                "tenant_id": database.tenant_id,
                "policy_key": strict.key,
                "definition": json.dumps({"decision_roles": ["viewer"]}),
            },
        )
    with pytest.raises(ValueError, match="contract"):
        await database.governance.publish_policy(forged_id, database.tenant_id, database.admin_id)
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE agent_versions SET governance_policy = 'legacy' WHERE id = :id"),
                {"id": version_id},
            )
    detail = await database.agents.get_agent(agent_id, database.tenant_id)
    assert detail is not None
    assert detail["versions"][0]["governance"]["policy_key"] == "manufacturing_standard_v1"
