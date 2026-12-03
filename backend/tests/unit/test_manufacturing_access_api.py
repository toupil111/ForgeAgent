"""制造授权 API 的角色、CSRF 与租户输入边界。"""

from datetime import date

import pytest
from domain_services.manufacturing.access import (
    ManufacturingDataScope,
    ManufacturingLineGrant,
)
from fastapi import FastAPI
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.manufacturing_access import router
from httpx import ASGITransport, AsyncClient


class FakeAccessStore:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def list_catalog(self, tenant_id: str) -> dict[str, object]:
        self.calls.append(("catalog", tenant_id))
        return {
            "factories": [{"id": "factory-db-id", "code": "DEMO", "name": "演示工厂"}],
            "lines": [
                {
                    "id": "line-db-id",
                    "code": "A",
                    "name": "A 产线",
                    "factory_id": "factory-db-id",
                    "factory_code": "DEMO",
                }
            ],
            "users": [
                {
                    "id": "user-a",
                    "email": "user@example.test",
                    "role": "viewer",
                    "active": True,
                }
            ],
        }

    async def load_scope(self, tenant_id: str, user_id: str) -> ManufacturingDataScope:
        self.calls.append(("load", tenant_id))
        if user_id not in {"admin-a", "user-a"} or tenant_id != "tenant-a":
            raise LookupError
        return ManufacturingDataScope(
            tenant_id,
            user_id,
            (ManufacturingLineGrant("DEMO", "A", date(2026, 1, 1), date(2026, 12, 31)),),
        )

    async def replace_user_grants(self, tenant_id: str, user_id: str, grants: tuple[object, ...]):
        self.calls.append(("replace", tenant_id))
        if user_id != "user-a" or tenant_id != "tenant-a":
            raise LookupError
        assert len(grants) == 1
        return await self.load_scope(tenant_id, user_id)


def _principal(role: str = "admin") -> Principal:
    return Principal(
        user_id="admin-a" if role == "admin" else "user-a",
        email=f"{role}@example.test",
        tenant_id="tenant-a",
        tenant_name="Tenant A",
        role=role,  # type: ignore[arg-type]
        csrf_token="csrf-token",
        session_hash="a" * 64,
    )


def _app(store: FakeAccessStore, principal: Principal) -> FastAPI:
    app = FastAPI()
    app.state.manufacturing_access_store = store
    app.dependency_overrides[current_principal] = lambda: principal
    app.include_router(router)
    return app


@pytest.mark.asyncio
async def test_admin_replaces_tenant_user_scope_and_viewer_only_reads_self() -> None:
    store = FakeAccessStore()
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal())),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as admin:
        assert (await admin.get("/manufacturing/access/catalog")).status_code == 200
        response = await admin.put(
            "/manufacturing/access/users/user-a",
            json={
                "grants": [
                    {
                        "line_id": "line-db-id",
                        "valid_from": "2026-12-01",
                        "valid_to": "2026-12-31",
                    }
                ]
            },
        )
        assert response.status_code == 200
        assert response.json()["grants"][0]["line_id"] == "A"
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("viewer"))),
        base_url="http://test",
    ) as viewer:
        assert (await viewer.get("/manufacturing/access/me")).status_code == 200
        assert (await viewer.get("/manufacturing/access/catalog")).status_code == 403


@pytest.mark.asyncio
async def test_write_requires_csrf_and_rejects_unknown_or_invalid_scope() -> None:
    store = FakeAccessStore()
    app = _app(store, _principal())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = {
            "grants": [
                {
                    "line_id": "line-db-id",
                    "valid_from": "2026-12-31",
                    "valid_to": "2026-12-01",
                }
            ]
        }
        denied = await client.put("/manufacturing/access/users/user-a", json=body)
        assert denied.status_code == 403
        invalid = await client.put(
            "/manufacturing/access/users/user-a",
            json=body,
            headers={"X-CSRF-Token": "csrf-token"},
        )
        assert invalid.status_code == 422
        unknown = await client.get("/manufacturing/access/users/other-user")
        assert unknown.status_code == 404
