"""M6.2 Tool 版本的租户、绑定和 Run 固定约束（真实 PostgreSQL）。"""

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import uuid4

import pytest
from fastapi import FastAPI
from forgeagent_api.agent_configs import router as agent_router
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.tool_configs import router as tool_router
from harness_core.application.model_binding import ModelBinding
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from httpx import ASGITransport, AsyncClient
from platform_services.configuration.repository import (
    ConfigurationUnavailableError,
    PostgresAgentConfigStore,
)
from platform_services.configuration.tool_catalog import get_adapter
from platform_services.configuration.tool_repository import PostgresToolConfigStore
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
class ToolDatabase:
    engine: AsyncEngine
    tools: PostgresToolConfigStore
    agents: PostgresAgentConfigStore
    runs: PostgresRunStore
    tenant_id: str
    admin_id: str
    other_tenant_id: str
    other_admin_id: str
    run_ids: list[str] = field(default_factory=list)


@pytest.fixture
async def database() -> AsyncIterator[ToolDatabase]:
    engine = create_async_engine(get_settings().database_url)
    identities = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:12]
    tenant_id, admin_id = await identities.create_tenant_admin(
        f"tools-a-{suffix}", "Tools A", f"tools-a-{suffix}@example.test", "test-password-123"
    )
    other_tenant_id, other_admin_id = await identities.create_tenant_admin(
        f"tools-b-{suffix}", "Tools B", f"tools-b-{suffix}@example.test", "test-password-123"
    )
    fixture = ToolDatabase(
        engine,
        PostgresToolConfigStore(engine),
        PostgresAgentConfigStore(engine),
        PostgresRunStore(engine),
        tenant_id,
        admin_id,
        other_tenant_id,
        other_admin_id,
    )
    try:
        yield fixture
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM runs WHERE id = ANY(:ids)"), {"ids": fixture.run_ids}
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
            await connection.execute(
                text("DELETE FROM configuration_audit_events WHERE tenant_id IN (:a, :b)"),
                {"a": tenant_id, "b": other_tenant_id},
            )
            await connection.execute(
                text("DELETE FROM tool_versions WHERE tenant_id IN (:a, :b)"),
                {"a": tenant_id, "b": other_tenant_id},
            )
            await connection.execute(
                text("DELETE FROM workflow_versions WHERE tenant_id IN (:a, :b)"),
                {"a": tenant_id, "b": other_tenant_id},
            )
            await connection.execute(
                text("DELETE FROM policy_versions WHERE tenant_id IN (:a, :b)"),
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


async def _draft_agent(database: ToolDatabase, slug: str) -> tuple[str, str]:
    agent = await database.agents.create_agent(database.tenant_id, slug, "工具配置测试")
    prompt = await database.agents.create_prompt(agent["id"], database.tenant_id, "demo_rules", "")
    version = await database.agents.create_version(
        agent["id"], database.tenant_id, "demo", "manufacturing-demo", prompt["id"]
    )
    return str(agent["id"]), str(version["id"])


@pytest.mark.asyncio
async def test_admin_http_publishes_tool_binding_used_by_new_run(database: ToolDatabase) -> None:
    """穿过认证路由和真实存储，核对发布到 Run 选择的完整边界。"""
    app = FastAPI()
    app.state.agent_config_store = database.agents
    app.state.tool_config_store = database.tools
    app.dependency_overrides[current_principal] = lambda: Principal(
        user_id=database.admin_id,
        email="admin@example.test",
        tenant_id=database.tenant_id,
        tenant_name="Tools A",
        role="admin",
        csrf_token="csrf-token",
        session_hash="a" * 64,
    )
    app.include_router(tool_router)
    app.include_router(agent_router)
    agent_id, agent_version_id = await _draft_agent(database, "http-tool-agent")
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as client:
        created = await client.post(
            "/tool-configs/versions", json={"adapter_key": "echo", "timeout_seconds": 1.5}
        )
        assert created.status_code == 201
        tool_id = created.json()["id"]
        assert (await client.post(f"/tool-configs/versions/{tool_id}/publish")).status_code == 200
        replaced = await client.put(
            f"/agent-configs/{agent_id}/versions/{agent_version_id}/tools",
            json={"tool_version_ids": [tool_id]},
        )
        assert replaced.status_code == 200
        assert [item["id"] for item in replaced.json()["items"]] == [tool_id]
        detail = await client.get(f"/agent-configs/{agent_id}")
        assert detail.json()["versions"][0]["tools"][0]["id"] == tool_id
        assert (
            await client.post(f"/agent-configs/{agent_id}/versions/{agent_version_id}/publish")
        ).status_code == 200

    binding = await database.agents.resolve_for_new(
        agent_version_id, database.tenant_id, ModelBinding.demo()
    )
    run_id = str(uuid4())
    database.run_ids.append(run_id)
    await database.runs.create(
        run_id,
        "hello",
        tenant_id=database.tenant_id,
        created_by=database.admin_id,
        model_binding=binding,
    )
    configured = await database.tools.load_for_run(agent_version_id, database.tenant_id)
    assert configured is not None
    assert [(item["id"], item["timeout_seconds"]) for item in configured] == [(tool_id, 1.5)]


@pytest.mark.asyncio
async def test_new_agent_draft_uses_latest_published_tool_revision(database: ToolDatabase) -> None:
    _, first_version_id = await _draft_agent(database, "default-tool-agent")
    first = await database.tools.load_for_run(first_version_id, database.tenant_id)
    assert first is not None
    echo_default = next(item for item in first if item["adapter_key"] == "echo")
    assert echo_default["revision"] == 0

    updated = await database.tools.create_version(database.tenant_id, "echo", 1.5)
    await database.tools.publish_version(updated["id"], database.tenant_id)
    _, newer_version_id = await _draft_agent(database, "newer-tool-agent")
    newer = await database.tools.load_for_run(newer_version_id, database.tenant_id)
    assert newer is not None
    assert next(item for item in newer if item["adapter_key"] == "echo")["id"] == updated["id"]

    await database.tools.disable_version(echo_default["id"], database.tenant_id)
    _, after_disable_id = await _draft_agent(database, "disabled-default-agent")
    after_disable = await database.tools.load_for_run(after_disable_id, database.tenant_id)
    assert after_disable is not None
    assert (
        next(item for item in after_disable if item["adapter_key"] == "echo")["id"] == updated["id"]
    )
    # The earlier draft remains pinned to its original binding.
    original = await database.tools.load_for_run(first_version_id, database.tenant_id)
    assert original is not None
    assert (
        next(item for item in original if item["adapter_key"] == "echo")["id"] == echo_default["id"]
    )


@pytest.mark.asyncio
async def test_tool_versions_are_tenant_scoped_and_have_immutable_contract(
    database: ToolDatabase,
) -> None:
    adapter = get_adapter("echo")
    assert adapter is not None
    with pytest.raises(ValueError):
        await database.tools.create_version(database.tenant_id, "unregistered", 1.0)
    with pytest.raises(ValueError):
        await database.tools.create_version(database.tenant_id, "echo", 11.0)

    draft = await database.tools.create_version(database.tenant_id, "echo", 0.5)
    assert draft["status"] == "draft"
    assert draft["arguments_schema"] == adapter.arguments_schema
    assert await database.tools.get_version(draft["id"], database.other_tenant_id) is None
    other_versions = await database.tools.list_versions(database.other_tenant_id)
    assert all(item["id"] != draft["id"] for item in other_versions)
    with pytest.raises(LookupError):
        await database.tools.publish_version(draft["id"], database.other_tenant_id)

    agent_id, version_id = await _draft_agent(database, "tool-contract")
    with pytest.raises(ValueError):
        await database.tools.replace_agent_tools(
            agent_id, version_id, database.tenant_id, [draft["id"]]
        )
    published = await database.tools.publish_version(draft["id"], database.tenant_id)
    assert published["status"] == "published"
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE tool_versions SET timeout_seconds = 9.0 WHERE id = :id"),
                {"id": draft["id"]},
            )
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE tool_versions SET arguments_schema = '{}'::jsonb WHERE id = :id"),
                {"id": draft["id"]},
            )
    forged_id = str(uuid4())
    async with database.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO tool_versions "
                "(id, tenant_id, adapter_key, revision, description, "
                "arguments_schema, timeout_seconds) "
                "VALUES (:id, :tenant, 'echo', 99, :description, '{}'::jsonb, 1.0)"
            ),
            {"id": forged_id, "tenant": database.tenant_id, "description": adapter.description},
        )
    with pytest.raises(ValueError, match="schema"):
        await database.tools.publish_version(forged_id, database.tenant_id)

    foreign_tool = await database.tools.create_version(database.other_tenant_id, "echo", 1.0)
    await database.tools.publish_version(foreign_tool["id"], database.other_tenant_id)
    with pytest.raises(LookupError):
        await database.tools.replace_agent_tools(
            agent_id, version_id, database.tenant_id, [foreign_tool["id"]]
        )


@pytest.mark.asyncio
async def test_agent_binding_is_fixed_and_disabled_tool_only_blocks_new_runs(
    database: ToolDatabase,
) -> None:
    agent_id, version_id = await _draft_agent(database, "tool-pin")
    selected = await database.tools.create_version(database.tenant_id, "echo", 0.5)
    await database.tools.publish_version(selected["id"], database.tenant_id)
    bound = await database.tools.replace_agent_tools(
        agent_id, version_id, database.tenant_id, [selected["id"]]
    )
    assert len(bound) == 1
    assert bound[0]["id"] == selected["id"]
    with pytest.raises(LookupError):
        await database.tools.replace_agent_tools(
            agent_id, version_id, database.other_tenant_id, [selected["id"]]
        )
    await database.agents.publish_version(agent_id, version_id, database.tenant_id)
    with pytest.raises(ValueError):
        await database.tools.replace_agent_tools(agent_id, version_id, database.tenant_id, [])
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM agent_version_tools WHERE agent_version_id = :id"),
                {"id": version_id},
            )

    binding = await database.agents.resolve_for_new(
        version_id, database.tenant_id, ModelBinding.demo()
    )
    run_id = str(uuid4())
    database.run_ids.append(run_id)
    await database.runs.create(
        run_id,
        "M6.2 pinned Tool",
        tenant_id=database.tenant_id,
        created_by=database.admin_id,
        model_binding=binding,
    )
    before = await database.tools.load_for_run(version_id, database.tenant_id)
    assert before is not None and len(before) == 1
    assert before[0]["adapter_key"] == "echo"
    assert before[0]["timeout_seconds"] == 0.5

    await database.tools.disable_version(selected["id"], database.tenant_id)
    with pytest.raises(ConfigurationUnavailableError):
        await database.agents.resolve_for_new(version_id, database.tenant_id, ModelBinding.demo())
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO runs (id, prompt, status, tenant_id, created_by, "
                    "model_provider, model_name, prompt_version, agent_version_id) "
                    "VALUES (:id, 'blocked', 'queued', :tenant, :admin, "
                    "'demo', 'manufacturing-demo', 'demo-rules-v1', :version)"
                ),
                {
                    "id": str(uuid4()),
                    "tenant": database.tenant_id,
                    "admin": database.admin_id,
                    "version": version_id,
                },
            )
    after = await database.tools.load_for_run(version_id, database.tenant_id)
    assert after is not None
    assert after[0]["id"] == before[0]["id"]
    assert after[0]["arguments_schema"] == before[0]["arguments_schema"]
    assert after[0]["timeout_seconds"] == before[0]["timeout_seconds"]
    assert after[0]["status"] == "disabled"
    with pytest.raises(RuntimeError):
        await database.tools.load_for_run(version_id, database.other_tenant_id)
    saved = await database.runs.get(run_id)
    assert saved is not None and saved["agent_version_id"] == version_id
