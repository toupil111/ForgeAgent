"""M6.2 Tool 配置 API 的身份、租户和严格请求协议。"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from forgeagent_api.agent_configs import router as agent_router
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.tool_configs import router as tool_router
from httpx import ASGITransport, AsyncClient


class FakeToolStore:
    def __init__(self) -> None:
        self.tenant_id = "tenant-a"
        self.version_id = str(uuid4())
        self.agent_id = str(uuid4())
        self.agent_version_id = str(uuid4())
        self.status = "draft"
        self.created = False
        self.calls: list[tuple[str, str]] = []

    async def list_versions(self, tenant_id: str) -> list[dict[str, object]]:
        self.calls.append(("list", tenant_id))
        return [self._version()] if self.created and tenant_id == self.tenant_id else []

    async def get_version(self, version_id: str, tenant_id: str) -> dict[str, object] | None:
        self.calls.append(("get", tenant_id))
        if not self.created or version_id != self.version_id or tenant_id != self.tenant_id:
            return None
        return self._version()

    async def create_version(
        self, tenant_id: str, adapter_key: str, timeout_seconds: float
    ) -> dict[str, object]:
        self.calls.append(("create", tenant_id))
        if adapter_key != "echo" or not 0 < timeout_seconds <= 10:
            raise ValueError("Unsupported adapter or timeout")
        self.created = True
        return self._version()

    async def publish_version(self, version_id: str, tenant_id: str) -> dict[str, object]:
        self.calls.append(("publish", tenant_id))
        self._check(version_id, tenant_id)
        if self.status != "draft":
            raise ValueError("Invalid transition")
        self.status = "published"
        return self._version()

    async def disable_version(self, version_id: str, tenant_id: str) -> dict[str, object]:
        self.calls.append(("disable", tenant_id))
        self._check(version_id, tenant_id)
        if self.status != "published":
            raise ValueError("Invalid transition")
        self.status = "disabled"
        return self._version()

    async def replace_agent_tools(
        self,
        agent_id: str,
        agent_version_id: str,
        tenant_id: str,
        tool_version_ids: list[str],
    ) -> list[dict[str, object]]:
        self.calls.append(("replace", tenant_id))
        if (
            agent_id != self.agent_id
            or agent_version_id != self.agent_version_id
            or tenant_id != self.tenant_id
            or tool_version_ids != [self.version_id]
        ):
            raise LookupError("Version not found")
        if self.status != "published":
            raise ValueError("Tool must be published")
        return [self._version()]

    def _check(self, version_id: str, tenant_id: str) -> None:
        if not self.created or version_id != self.version_id or tenant_id != self.tenant_id:
            raise LookupError("Tool version not found")

    def _version(self) -> dict[str, object]:
        return {
            "id": self.version_id,
            "tenant_id": self.tenant_id,
            "adapter_key": "echo",
            "timeout_seconds": 2.0,
            "status": self.status,
        }


def _principal(role: str, tenant_id: str = "tenant-a") -> Principal:
    return Principal(
        user_id="user-1",
        email="user@example.test",
        tenant_id=tenant_id,
        tenant_name="测试租户",
        role=role,  # type: ignore[arg-type]
        csrf_token="csrf-token",
        session_hash="a" * 64,
    )


def _app(store: FakeToolStore, principal: Principal) -> FastAPI:
    app = FastAPI()
    app.state.tool_config_store = store
    app.dependency_overrides[current_principal] = lambda: principal
    app.include_router(tool_router)
    app.include_router(agent_router)
    return app


@pytest.mark.asyncio
async def test_tool_routes_require_session_and_admin_role() -> None:
    class NoSession:
        async def resolve_session(self, _token: str | None) -> None:
            return None

    app = FastAPI()
    app.state.identity_store = NoSession()
    app.state.tool_config_store = FakeToolStore()
    app.include_router(tool_router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/tool-configs/adapters")).status_code == 401
        assert (await client.get("/tool-configs/versions")).status_code == 401

    store = FakeToolStore()
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("viewer"))),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as viewer:
        adapters = await viewer.get("/tool-configs/adapters")
        assert adapters.status_code == 200
        assert {item["adapter_key"] for item in adapters.json()["items"]} == {
            "echo",
            "knowledge_search",
            "production_daily_kpis",
            "manufacturing_daily_analysis",
        }
        assert (await viewer.get("/tool-configs/versions")).status_code == 403
        assert (
            await viewer.post(
                "/tool-configs/versions", json={"adapter_key": "echo", "timeout_seconds": 2}
            )
        ).status_code == 403


@pytest.mark.asyncio
async def test_admin_tool_version_lifecycle_and_tenant_scope() -> None:
    store = FakeToolStore()
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("admin"))),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as admin:
        created = await admin.post(
            "/tool-configs/versions", json={"adapter_key": "echo", "timeout_seconds": 2}
        )
        assert created.status_code == 201
        version_id = created.json()["id"]
        assert (await admin.get("/tool-configs/versions")).json()["items"][0]["id"] == version_id
        assert (await admin.get(f"/tool-configs/versions/{version_id}")).status_code == 200
        published = await admin.post(f"/tool-configs/versions/{version_id}/publish")
        assert published.json()["status"] == "published"
        bound = await admin.put(
            f"/agent-configs/{store.agent_id}/versions/{store.agent_version_id}/tools",
            json={"tool_version_ids": [version_id]},
        )
        assert bound.status_code == 200
        assert bound.json()["items"][0]["id"] == version_id
        disabled = await admin.post(f"/tool-configs/versions/{version_id}/disable")
        assert disabled.json()["status"] == "disabled"
        assert (await admin.post(f"/tool-configs/versions/{version_id}/publish")).status_code == 409
        assert (
            await admin.put(
                f"/agent-configs/{store.agent_id}/versions/{store.agent_version_id}/tools",
                json={"tool_version_ids": [version_id]},
            )
        ).status_code == 409
        assert all(tenant_id == "tenant-a" for _, tenant_id in store.calls)

    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("admin", "tenant-b"))),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as other:
        assert (await other.get("/tool-configs/versions")).json()["items"] == []
        assert (await other.get(f"/tool-configs/versions/{store.version_id}")).status_code == 404
        assert (
            await other.post(f"/tool-configs/versions/{store.version_id}/disable")
        ).status_code == 404
        assert (
            await other.put(
                f"/agent-configs/{store.agent_id}/versions/{store.agent_version_id}/tools",
                json={"tool_version_ids": [store.version_id]},
            )
        ).status_code == 404


@pytest.mark.asyncio
async def test_tool_mutations_enforce_csrf_and_reject_untrusted_configuration() -> None:
    store = FakeToolStore()
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("admin"))),
        base_url="http://test",
    ) as admin:
        path = "/tool-configs/versions"
        valid = {"adapter_key": "echo", "timeout_seconds": 2}
        assert (await admin.post(path, json=valid)).status_code == 403
        headers = {"X-CSRF-Token": "csrf-token"}
        for body in (
            {"adapter_key": "unknown", "timeout_seconds": 2},
            {"adapter_key": "echo", "timeout_seconds": 11},
            {"adapter_key": "echo", "timeout_seconds": 2, "url": "http://localhost"},
            {"adapter_key": "echo", "timeout_seconds": 2, "arguments_schema": {}},
            {"adapter_key": "echo", "timeout_seconds": 0},
        ):
            assert (await admin.post(path, json=body, headers=headers)).status_code == 422
        assert (
            await admin.put(
                f"/agent-configs/{store.agent_id}/versions/{store.agent_version_id}/tools",
                json={"tool_version_ids": [store.version_id], "shell_command": "id"},
                headers=headers,
            )
        ).status_code == 422
        assert (
            await admin.put(
                f"/agent-configs/{store.agent_id}/versions/{store.agent_version_id}/tools",
                json={"tool_version_ids": [store.version_id]},
            )
        ).status_code == 403
