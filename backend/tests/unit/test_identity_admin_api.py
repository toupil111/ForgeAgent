"""Tenant user lifecycle API is admin-only and preserves the server tenant scope."""

from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.identity_admin import router
from httpx import ASGITransport, AsyncClient


class Store:
    def __init__(self) -> None:
        self.updated: tuple[str, str, str, bool] | None = None

    async def list_users(self, tenant_id: str) -> list[dict[str, object]]:
        assert tenant_id == "tenant-1"
        return [self.user()]

    async def update_user(
        self, tenant_id: str, user_id: str, *, role: str, active: bool, actor: str | None = None
    ) -> dict[str, object] | None:
        assert actor == "admin-1"
        self.updated = (tenant_id, user_id, role, active)
        return {**self.user(), "role": role, "active": active}

    @staticmethod
    def user() -> dict[str, object]:
        return {
            "id": "user-2",
            "email": "person@example.test",
            "role": "viewer",
            "active": True,
            "auth_source": "oidc",
            "last_identity_sync_at": None,
            "created_at": datetime(2026, 12, 3, tzinfo=UTC),
        }


def principal(role: str) -> Principal:
    return Principal(
        user_id="admin-1",
        email="admin@example.test",
        tenant_id="tenant-1",
        tenant_name="Tenant 1",
        role=role,  # type: ignore[arg-type]
        csrf_token="csrf",
        session_hash="a" * 64,
    )


def app(store: Store, role: str) -> FastAPI:
    result = FastAPI()
    result.state.identity_store = store
    result.dependency_overrides[current_principal] = lambda: principal(role)
    result.include_router(router)
    return result


@pytest.mark.asyncio
async def test_admin_lists_and_updates_only_the_current_tenant() -> None:
    store = Store()
    async with AsyncClient(
        transport=ASGITransport(app=app(store, "admin")),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf"},
    ) as client:
        listed = await client.get("/identity/users")
        assert listed.status_code == 200 and listed.json()[0]["auth_source"] == "oidc"
        updated = await client.patch(
            "/identity/users/user-2", json={"role": "operator", "active": False}
        )
        assert updated.status_code == 200
        assert store.updated == ("tenant-1", "user-2", "operator", False)


@pytest.mark.asyncio
async def test_non_admin_and_missing_csrf_are_rejected() -> None:
    store = Store()
    async with AsyncClient(
        transport=ASGITransport(app=app(store, "viewer")), base_url="http://test"
    ) as viewer:
        assert (await viewer.get("/identity/users")).status_code == 403
    async with AsyncClient(
        transport=ASGITransport(app=app(store, "admin")), base_url="http://test"
    ) as admin:
        assert (
            await admin.patch("/identity/users/user-2", json={"role": "operator", "active": False})
        ).status_code == 403
