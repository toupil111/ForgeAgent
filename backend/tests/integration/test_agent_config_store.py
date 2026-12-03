"""M6.1 真实 PostgreSQL 版本约束与历史 Run 恢复依据。"""

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import uuid4

import pytest
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.main import create_app
from forgeagent_worker.main import _checkpointer_url, process_run
from harness_core.application.model_binding import ModelBinding
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from harness_core.workflows.approval import ApprovalWorkflow
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from platform_services.configuration.repository import (
    ConfigurationUnavailableError,
    PostgresAgentConfigStore,
)
from platform_services.conversations.repository import PostgresConversationStore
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
class ConfigDatabase:
    engine: AsyncEngine
    configs: PostgresAgentConfigStore
    runs: PostgresRunStore
    tenant_id: str
    admin_id: str
    other_tenant_id: str
    other_admin_id: str
    run_ids: list[str] = field(default_factory=list)
    session_ids: list[str] = field(default_factory=list)

    async def add_run(self, binding: ModelBinding, prompt: str = "M6.1 version test") -> str:
        run_id = str(uuid4())
        self.run_ids.append(run_id)
        await self.runs.create(
            run_id,
            prompt,
            tenant_id=self.tenant_id,
            created_by=self.admin_id,
            model_binding=binding,
        )
        return run_id


@pytest.fixture
async def database() -> AsyncIterator[ConfigDatabase]:
    engine = create_async_engine(get_settings().database_url)
    identities = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:12]
    tenant_id, admin_id = await identities.create_tenant_admin(
        f"config-a-{suffix}", "Config A", f"config-a-{suffix}@example.test", "test-password-123"
    )
    other_tenant_id, other_admin_id = await identities.create_tenant_admin(
        f"config-b-{suffix}", "Config B", f"config-b-{suffix}@example.test", "test-password-123"
    )
    fixture = ConfigDatabase(
        engine,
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
            for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
                await connection.execute(
                    text(f"DELETE FROM {table} WHERE thread_id = ANY(:ids)"),
                    {"ids": fixture.run_ids},
                )
            await connection.execute(
                text("DELETE FROM runs WHERE id = ANY(:ids)"), {"ids": fixture.run_ids}
            )
            await connection.execute(
                text("DELETE FROM sessions WHERE id = ANY(:ids)"), {"ids": fixture.session_ids}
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


@pytest.mark.asyncio
async def test_published_versions_pin_prompt_and_disabled_versions_preserve_old_run(
    database: ConfigDatabase,
) -> None:
    store = database.configs
    agent = await store.create_agent(database.tenant_id, "production-agent", "生产分析")
    prompt_v1 = await store.create_prompt(
        agent["id"], database.tenant_id, "system", "只分析已验证的制造数据。"
    )
    draft_v1 = await store.create_version(
        agent["id"], database.tenant_id, "deepseek", "deepseek-flash", prompt_v1["id"]
    )
    requested = ModelBinding.requested("deepseek-flash")
    assert draft_v1["status"] == "draft"
    with pytest.raises(ConfigurationUnavailableError):
        await store.resolve_for_new(draft_v1["id"], database.tenant_id, requested)

    published_v1 = await store.publish_version(agent["id"], draft_v1["id"], database.tenant_id)
    assert published_v1["status"] == "published"
    binding_v1 = await store.resolve_for_new(draft_v1["id"], database.tenant_id, requested)
    assert binding_v1.agent_version_id == draft_v1["id"]
    assert binding_v1.prompt_version == f"prompt-{prompt_v1['id']}"
    old_run_id = await database.add_run(binding_v1)

    prompt_v2 = await store.create_prompt(
        agent["id"], database.tenant_id, "system", "只汇总已核实的生产异常。"
    )
    version_v2 = await store.create_version(
        agent["id"], database.tenant_id, "deepseek", "deepseek-flash", prompt_v2["id"]
    )
    await store.publish_version(agent["id"], version_v2["id"], database.tenant_id)
    binding_v2 = await store.resolve_for_new(version_v2["id"], database.tenant_id, requested)
    new_run_id = await database.add_run(binding_v2)

    assert await store.load_for_run(
        binding_v1.agent_version_id, database.tenant_id, binding_v1
    ) == ("只分析已验证的制造数据。")
    assert await store.load_for_run(
        binding_v2.agent_version_id, database.tenant_id, binding_v2
    ) == ("只汇总已核实的生产异常。")
    disabled = await store.disable_version(agent["id"], draft_v1["id"], database.tenant_id)
    assert disabled["status"] == "disabled"
    with pytest.raises(ConfigurationUnavailableError):
        await store.resolve_for_new(draft_v1["id"], database.tenant_id, requested)
    await _assert_invalid_run_insert(
        database, draft_v1["id"], prompt_v1["id"], database.tenant_id, database.admin_id
    )
    # 停用只影响新建资格。旧 Run 的身份、内容及 Worker 领取依据仍相同。
    old_run = await database.runs.get(old_run_id)
    new_run = await database.runs.get(new_run_id)
    assert old_run is not None and new_run is not None
    assert old_run["agent_version_id"] == draft_v1["id"]
    assert old_run["prompt_version"] == binding_v1.prompt_version
    assert new_run["agent_version_id"] == version_v2["id"]
    assert new_run["prompt_version"] == binding_v2.prompt_version
    assert await store.load_for_run(draft_v1["id"], database.tenant_id, binding_v1) == (
        "只分析已验证的制造数据。"
    )
    assert await database.runs.claim(old_run_id, external_model_name="deepseek-flash")


@pytest.mark.asyncio
async def test_disabled_demo_version_resumes_existing_approval_with_original_binding(
    database: ConfigDatabase,
) -> None:
    configs = database.configs
    agent = await configs.create_agent(database.tenant_id, "approval-agent", "审批 Agent")
    prompt = await configs.create_prompt(agent["id"], database.tenant_id, "demo_rules", "")
    version = await configs.create_version(
        agent["id"], database.tenant_id, "demo", "manufacturing-demo", prompt["id"]
    )
    await configs.publish_version(agent["id"], version["id"], database.tenant_id)
    binding = await configs.resolve_for_new(version["id"], database.tenant_id, ModelBinding.demo())
    run_id = await database.add_run(binding, "生产分析 2026-12-01 A")
    checkpoint_url = _checkpointer_url(get_settings().database_url)

    # Worker A 将有数据的分析草稿写入 checkpoint，等待人工审批。
    async with AsyncPostgresSaver.from_conn_string(checkpoint_url) as saver:
        await saver.setup()
        await process_run(run_id, database.engine, ApprovalWorkflow(saver))
        waiting = await database.runs.get(run_id)
        assert waiting is not None
        assert waiting["status"] == "waiting_approval"
        assert waiting["agent_version_id"] == version["id"]
        assert waiting["prompt_version"] == "demo-rules-v1"
        assert (await ApprovalWorkflow(saver).inspect(run_id)).phase == "interrupted"

    # 管理员停用版本后，Worker B 仍沿用旧 Run 的固定版本恢复。
    await configs.disable_version(agent["id"], version["id"], database.tenant_id)
    with pytest.raises(ConfigurationUnavailableError):
        await configs.resolve_for_new(version["id"], database.tenant_id, ModelBinding.demo())
    assert await database.runs.decide_approval(
        run_id, "approved", actor=database.admin_id, tenant_id=database.tenant_id
    ) == (True, "queued", "approved")
    async with AsyncPostgresSaver.from_conn_string(checkpoint_url) as saver:
        workflow = ApprovalWorkflow(saver)
        assert (await workflow.inspect(run_id)).phase == "interrupted"
        await process_run(run_id, database.engine, workflow)
        assert (await workflow.inspect(run_id)).decision == "approved"

    completed = await database.runs.get(run_id)
    assert completed is not None
    assert completed["status"] == "completed"
    assert completed["agent_version_id"] == version["id"]
    assert completed["prompt_version"] == "demo-rules-v1"
    assert len(completed["steps"]) == 2  # 恢复不重复调用只读制造 Tool。


@pytest.mark.asyncio
async def test_session_retry_keeps_original_version_after_disable(database: ConfigDatabase) -> None:
    configs = database.configs
    agent = await configs.create_agent(database.tenant_id, "session-agent", "会话 Agent")
    prompt = await configs.create_prompt(
        agent["id"], database.tenant_id, "system", "固定的历史会话指令。"
    )
    version = await configs.create_version(
        agent["id"], database.tenant_id, "deepseek", "deepseek-flash", prompt["id"]
    )
    await configs.publish_version(agent["id"], version["id"], database.tenant_id)
    conversations = PostgresConversationStore(database.engine)
    session = await conversations.create_session(
        tenant_id=database.tenant_id, created_by=database.admin_id
    )
    session_id = str(session["id"])
    database.session_ids.append(session_id)
    run_id, key = str(uuid4()), str(uuid4())
    database.run_ids.append(run_id)
    requested = ModelBinding.requested("deepseek-flash")
    created, is_new = await conversations.create_run(
        session_id,
        run_id,
        "分析质量异常",
        key,
        tenant_id=database.tenant_id,
        created_by=database.admin_id,
        model_binding=requested,
        agent_version_id=version["id"],
        enforce_model_availability=True,
        allowed_external_model_name="deepseek-flash",
    )
    assert is_new
    assert created["agent_version_id"] == version["id"]
    await configs.disable_version(agent["id"], version["id"], database.tenant_id)

    retried, is_new = await conversations.create_run(
        session_id,
        str(uuid4()),
        "分析质量异常",
        key,
        tenant_id=database.tenant_id,
        created_by=database.admin_id,
        model_binding=requested,
        agent_version_id=version["id"],
        enforce_model_availability=True,
        allowed_external_model_name=None,
    )
    assert not is_new
    assert retried == created
    with pytest.raises(ValueError, match="another model binding"):
        await conversations.create_run(
            session_id,
            str(uuid4()),
            "分析质量异常",
            key,
            tenant_id=database.tenant_id,
            created_by=database.admin_id,
            model_binding=requested,
        )
    with pytest.raises(ConfigurationUnavailableError):
        await conversations.create_run(
            session_id,
            str(uuid4()),
            "另一轮输入",
            str(uuid4()),
            tenant_id=database.tenant_id,
            created_by=database.admin_id,
            model_binding=requested,
            agent_version_id=version["id"],
            enforce_model_availability=True,
            allowed_external_model_name="deepseek-flash",
        )


@pytest.mark.asyncio
async def test_tenant_scope_and_database_constraints_reject_version_mutation(
    database: ConfigDatabase,
) -> None:
    store = database.configs
    agent = await store.create_agent(database.tenant_id, "quality-agent", "质量分析")
    prompt = await store.create_prompt(agent["id"], database.tenant_id, "system", "只用只读数据。")
    draft = await store.create_version(
        agent["id"], database.tenant_id, "deepseek", "deepseek-flash", prompt["id"]
    )
    requested = ModelBinding.requested("deepseek-flash")
    assert await store.list_agents(database.other_tenant_id) == []
    assert await store.get_agent(agent["id"], database.other_tenant_id) is None
    with pytest.raises(LookupError):
        await store.publish_version(agent["id"], draft["id"], database.other_tenant_id)
    with pytest.raises(ConfigurationUnavailableError):
        await store.resolve_for_new(draft["id"], database.other_tenant_id, requested)
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE prompt_versions SET content = 'changed' WHERE id = :id"),
                {"id": prompt["id"]},
            )
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE agent_versions SET model_name = 'deepseek-v4-pro' WHERE id = :id"),
                {"id": draft["id"]},
            )

    # 即使跳过 API 直接 INSERT，草稿、跨租户和三元组不匹配也不能固定到 Run。
    await _assert_invalid_run_insert(
        database, draft["id"], prompt["id"], database.tenant_id, database.admin_id
    )
    await store.publish_version(agent["id"], draft["id"], database.tenant_id)
    await _assert_invalid_run_insert(
        database, draft["id"], prompt["id"], database.other_tenant_id, database.other_admin_id
    )
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO runs (id, prompt, status, tenant_id, created_by, "
                    "model_provider, model_name, prompt_version, agent_version_id) "
                    "VALUES (:id, 'wrong tuple', 'queued', :tenant_id, :admin_id, "
                    "'deepseek', 'deepseek-v4-pro', :prompt_version, :agent_version_id)"
                ),
                {
                    "id": str(uuid4()),
                    "tenant_id": database.tenant_id,
                    "admin_id": database.admin_id,
                    "prompt_version": f"prompt-{prompt['id']}",
                    "agent_version_id": draft["id"],
                },
            )

    binding = await store.resolve_for_new(draft["id"], database.tenant_id, requested)
    run_id = await database.add_run(binding)
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE runs SET agent_version_id = NULL WHERE id = :id"), {"id": run_id}
            )
    with pytest.raises(RuntimeError, match="Agent version"):
        await store.load_for_run(draft["id"], database.tenant_id, ModelBinding.demo())


@pytest.mark.asyncio
async def test_config_api_to_run_creation_and_disabled_session_retry(
    database: ConfigDatabase,
) -> None:
    """真实 HTTP、PostgreSQL 与队列边界共用一份已发布版本。"""

    class Queue:
        def __init__(self) -> None:
            self.run_ids: list[str] = []

        async def enqueue(self, run_id: str) -> None:
            self.run_ids.append(run_id)

    app = create_app()
    queue = Queue()
    app.state.agent_config_store = database.configs
    app.state.run_store = database.runs
    app.state.conversation_store = PostgresConversationStore(database.engine)
    app.state.run_queue = queue
    app.dependency_overrides[current_principal] = lambda: Principal(
        user_id=database.admin_id,
        email="m6-admin@example.test",
        tenant_id=database.tenant_id,
        tenant_name="M6 测试",
        role="admin",
        csrf_token="m6-csrf",
        session_hash="a" * 64,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-CSRF-Token": "m6-csrf"},
    ) as client:
        agent = await client.post(
            "/agent-configs", json={"slug": "http-agent", "name": "HTTP Agent"}
        )
        assert agent.status_code == 201
        agent_id = agent.json()["id"]
        prompt = await client.post(
            f"/agent-configs/{agent_id}/prompts",
            json={"kind": "demo_rules", "content": ""},
        )
        assert prompt.status_code == 201
        version = await client.post(
            f"/agent-configs/{agent_id}/versions",
            json={"model": "demo", "prompt_version_id": prompt.json()["id"]},
        )
        assert version.status_code == 201
        version_id = version.json()["id"]
        assert (
            await client.post(f"/agent-configs/{agent_id}/versions/{version_id}/publish")
        ).status_code == 200

        body = {"prompt": "生产日报 2026-12-01 A", "model": "demo", "agent_version_id": version_id}
        standalone = await client.post("/runs", json=body)
        assert standalone.status_code == 202
        database.run_ids.append(standalone.json()["id"])
        assert standalone.json()["agent_version_id"] == version_id
        saved = await database.runs.get(standalone.json()["id"], tenant_id=database.tenant_id)
        assert saved is not None and saved["agent_version_id"] == version_id

        session = await client.post("/sessions", json={"title": "M6 API"})
        assert session.status_code == 201
        session_id = session.json()["id"]
        database.session_ids.append(session_id)
        turn = {**body, "client_turn_id": str(uuid4())}
        created = await client.post(f"/sessions/{session_id}/runs", json=turn)
        assert created.status_code == 202
        database.run_ids.append(created.json()["id"])
        assert created.json()["agent_version_id"] == version_id

        assert (
            await client.post(f"/agent-configs/{agent_id}/versions/{version_id}/disable")
        ).status_code == 200
        assert (await client.post("/runs", json=body)).status_code == 422
        retry = await client.post(f"/sessions/{session_id}/runs", json=turn)
        assert retry.status_code == 202
        assert retry.json() == created.json()
        assert queue.run_ids == [
            standalone.json()["id"],
            created.json()["id"],
            created.json()["id"],
        ]


async def _assert_invalid_run_insert(
    database: ConfigDatabase,
    version_id: str,
    prompt_id: str,
    tenant_id: str,
    admin_id: str,
) -> None:
    with pytest.raises(IntegrityError):
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO runs (id, prompt, status, tenant_id, created_by, "
                    "model_provider, model_name, prompt_version, agent_version_id) "
                    "VALUES (:id, 'invalid version', 'queued', :tenant_id, :admin_id, "
                    "'deepseek', 'deepseek-flash', :prompt_version, :agent_version_id)"
                ),
                {
                    "id": str(uuid4()),
                    "tenant_id": tenant_id,
                    "admin_id": admin_id,
                    "prompt_version": f"prompt-{prompt_id}",
                    "agent_version_id": version_id,
                },
            )
