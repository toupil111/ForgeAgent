"""真实 PostgreSQL 验证制造目录、授权替换和复合租户约束。"""

import os
from collections.abc import AsyncIterator
from datetime import date
from uuid import uuid4

import pytest
from domain_services.manufacturing.access import ManufacturingAccessDenied
from fastapi import FastAPI
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.manufacturing_access import router
from forgeagent_worker.main import _checkpointer_url, process_run
from harness_core.application.model_binding import ModelBinding
from harness_core.infrastructure.postgres_runs import PostgresRunStore
from harness_core.workflows.approval import ApprovalWorkflow
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from platform_services.identity.repository import PostgresIdentityStore
from platform_services.manufacturing_access.repository import (
    ManufacturingGrantInput,
    PostgresManufacturingAccessStore,
)
from shared_kernel.config import get_settings
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

pytestmark = pytest.mark.skipif(
    os.getenv("FORGEAGENT_INTEGRATION") != "1",
    reason="Set FORGEAGENT_INTEGRATION=1 after starting PostgreSQL and running migrations",
)


@pytest.fixture
async def access_database() -> AsyncIterator[
    tuple[AsyncEngine, PostgresManufacturingAccessStore, tuple[str, str], tuple[str, str], str]
]:
    engine = create_async_engine(get_settings().database_url)
    identities = PostgresIdentityStore(engine)
    suffix = uuid4().hex[:10]
    first = await identities.create_tenant_admin(
        f"scope-a-{suffix}", "Scope A", f"scope-a-{suffix}@example.test", "scope-password-a"
    )
    second = await identities.create_tenant_admin(
        f"scope-b-{suffix}", "Scope B", f"scope-b-{suffix}@example.test", "scope-password-b"
    )
    viewer = await identities.create_user(
        first[0], f"viewer-{suffix}@example.test", "scope-viewer-password", "viewer"
    )
    try:
        yield engine, PostgresManufacturingAccessStore(engine), first, second, viewer
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM users WHERE tenant_id IN (:first, :second)"),
                {"first": first[0], "second": second[0]},
            )
            await connection.execute(
                text("DELETE FROM tenants WHERE id IN (:first, :second)"),
                {"first": first[0], "second": second[0]},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_bootstrap_catalog_new_user_default_deny_and_dated_subset(
    access_database: tuple[
        AsyncEngine, PostgresManufacturingAccessStore, tuple[str, str], tuple[str, str], str
    ],
) -> None:
    _, store, first, _, viewer = access_database
    catalog = await store.list_catalog(first[0])
    assert [item["code"] for item in catalog["factories"]] == ["DEMO"]  # type: ignore[index]
    lines = catalog["lines"]  # type: ignore[assignment]
    assert [item["code"] for item in lines] == ["A", "B"]  # type: ignore[index]
    admin_scope = await store.load_scope(first[0], first[1])
    assert admin_scope.authorize(date(2026, 12, 1)).line_ids == ("A", "B")

    empty = await store.load_scope(first[0], viewer)
    with pytest.raises(ManufacturingAccessDenied):
        empty.authorize(date(2026, 12, 1))

    line_a_id = next(item["id"] for item in lines if item["code"] == "A")  # type: ignore[index]
    replaced = await store.replace_user_grants(
        first[0],
        viewer,
        (ManufacturingGrantInput(line_a_id, date(2026, 12, 1), date(2026, 12, 1)),),
    )
    assert replaced.authorize(date(2026, 12, 1)).line_ids == ("A",)
    with pytest.raises(ManufacturingAccessDenied):
        replaced.authorize(date(2026, 12, 1), "B")
    with pytest.raises(ManufacturingAccessDenied):
        replaced.authorize(date(2026, 11, 30), "A")


@pytest.mark.asyncio
async def test_cross_tenant_application_and_database_writes_are_rejected(
    access_database: tuple[
        AsyncEngine, PostgresManufacturingAccessStore, tuple[str, str], tuple[str, str], str
    ],
) -> None:
    engine, store, first, second, viewer = access_database
    second_catalog = await store.list_catalog(second[0])
    foreign_line = second_catalog["lines"][0]["id"]  # type: ignore[index]
    with pytest.raises(LookupError):
        await store.replace_user_grants(
            first[0],
            viewer,
            (ManufacturingGrantInput(foreign_line, date(2026, 1, 1), date(2026, 12, 31)),),
        )
    with pytest.raises(LookupError):
        await store.load_scope(first[0], second[1])

    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    """INSERT INTO manufacturing_access_grants
                    (id, tenant_id, user_id, line_id, valid_from, valid_to, source)
                    VALUES (:id, :tenant, :user, :line,
                            DATE '2026-01-01', DATE '2026-12-31', 'api')"""
                ),
                {
                    "id": str(uuid4()),
                    "tenant": first[0],
                    "user": viewer,
                    "line": foreign_line,
                },
            )
    own_catalog = await store.list_catalog(first[0])
    own_line = own_catalog["lines"][0]["id"]  # type: ignore[index]
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    """INSERT INTO manufacturing_access_grants
                    (id, tenant_id, user_id, line_id, valid_from, valid_to, source)
                    VALUES (:id, :tenant, :user, :line,
                            DATE '2026-12-31', DATE '2026-01-01', 'api')"""
                ),
                {
                    "id": str(uuid4()),
                    "tenant": first[0],
                    "user": viewer,
                    "line": own_line,
                },
            )


@pytest.mark.asyncio
async def test_authenticated_http_and_worker_use_the_same_persisted_scope(
    access_database: tuple[
        AsyncEngine, PostgresManufacturingAccessStore, tuple[str, str], tuple[str, str], str
    ],
) -> None:
    engine, access, first, second, viewer = access_database
    catalog = await access.list_catalog(first[0])
    line_a = next(item for item in catalog["lines"] if item["code"] == "A")  # type: ignore[index]
    principal = Principal(
        user_id=first[1],
        email="admin@example.test",
        tenant_id=first[0],
        tenant_name="Scope A",
        role="admin",
        csrf_token="csrf-token",
        session_hash="a" * 64,
    )
    app = FastAPI()
    app.state.manufacturing_access_store = access
    app.dependency_overrides[current_principal] = lambda: principal
    app.include_router(router)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as client:
        replaced = await client.put(
            f"/manufacturing/access/users/{viewer}",
            json={
                "grants": [
                    {
                        "line_id": line_a["id"],
                        "valid_from": "2026-12-01",
                        "valid_to": "2026-12-01",
                    }
                ]
            },
        )
        assert replaced.status_code == 200
        assert [item["line_id"] for item in replaced.json()["grants"]] == ["A"]
        assert (await client.get(f"/manufacturing/access/users/{second[1]}")).status_code == 404

    runs = PostgresRunStore(engine)
    allowed_id = str(uuid4())
    denied_id = str(uuid4())
    try:
        await runs.create(
            allowed_id,
            "生产日报 2026-12-01 A",
            tenant_id=first[0],
            created_by=viewer,
            model_binding=ModelBinding.demo(),
        )
        await runs.create(
            denied_id,
            "生产日报 2026-12-01 B",
            tenant_id=first[0],
            created_by=viewer,
            model_binding=ModelBinding.demo(),
        )
        async with AsyncPostgresSaver.from_conn_string(
            _checkpointer_url(get_settings().database_url)
        ) as saver:
            await saver.setup()
            workflow = ApprovalWorkflow(saver)
            await process_run(allowed_id, engine, workflow)
            await process_run(denied_id, engine, workflow)
        allowed = await runs.get(allowed_id, tenant_id=first[0])
        denied = await runs.get(denied_id, tenant_id=first[0])
        assert allowed is not None and allowed["status"] == "completed"
        assert allowed["steps"][0]["payload"]["result"]["data_scope"] == {
            "factory_ids": ["DEMO"],
            "line_ids": ["A"],
        }
        assert denied is not None and denied["status"] == "failed"
        assert denied["result"] == "ManufacturingAccessDenied"
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM runs WHERE id IN (:allowed, :denied)"),
                {"allowed": allowed_id, "denied": denied_id},
            )
