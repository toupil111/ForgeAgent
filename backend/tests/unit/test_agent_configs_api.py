"""M6.1 配置管理 HTTP 协议：管理员、CSRF 和租户范围。"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from forgeagent_api.agent_configs import router
from forgeagent_api.auth import Principal, current_principal
from httpx import ASGITransport, AsyncClient


class FakeConfigStore:
    def __init__(self) -> None:
        self.agent_id = str(uuid4())
        self.prompt_id = str(uuid4())
        self.version_id = str(uuid4())
        self.tenant_id = "tenant-a"
        self.created = False
        self.status = "draft"
        self.calls: list[tuple[str, str]] = []

    async def create_agent(self, tenant_id: str, slug: str, name: str) -> dict[str, str]:
        self.calls.append(("create_agent", tenant_id))
        self.created = True
        return {"id": self.agent_id, "tenant_id": tenant_id, "slug": slug, "name": name}

    async def list_agents(self, tenant_id: str) -> list[dict[str, str]]:
        self.calls.append(("list_agents", tenant_id))
        if not self.created or tenant_id != self.tenant_id:
            return []
        return [{"id": self.agent_id, "tenant_id": tenant_id, "slug": "quality-agent"}]

    async def get_agent(self, agent_id: str, tenant_id: str) -> dict[str, object] | None:
        self.calls.append(("get_agent", tenant_id))
        if not self.created or agent_id != self.agent_id or tenant_id != self.tenant_id:
            return None
        return {
            "id": self.agent_id,
            "tenant_id": tenant_id,
            "prompts": [{"id": self.prompt_id, "content": "只查已授权数据。"}],
            "versions": [{"id": self.version_id, "status": self.status}],
        }

    async def create_prompt(
        self, agent_id: str, tenant_id: str, kind: str, content: str
    ) -> dict[str, str]:
        self.calls.append(("create_prompt", tenant_id))
        if agent_id != self.agent_id or tenant_id != self.tenant_id:
            raise LookupError("Agent not found")
        return {"id": self.prompt_id, "kind": kind, "content": content}

    async def create_version(
        self,
        agent_id: str,
        tenant_id: str,
        model_provider: str,
        model_name: str,
        prompt_version_id: str,
    ) -> dict[str, str]:
        self.calls.append(("create_version", tenant_id))
        if agent_id != self.agent_id or tenant_id != self.tenant_id:
            raise LookupError("Agent not found")
        if prompt_version_id != self.prompt_id:
            raise LookupError("Prompt not found")
        return {
            "id": self.version_id,
            "model_provider": model_provider,
            "model_name": model_name,
            "prompt_version_id": prompt_version_id,
            "status": self.status,
        }

    async def publish_version(
        self,
        agent_id: str,
        version_id: str,
        tenant_id: str,
        actor: str | None = None,
    ) -> dict[str, str]:
        assert actor == "user-1"
        self.calls.append(("publish_version", tenant_id))
        if (
            agent_id != self.agent_id
            or version_id != self.version_id
            or tenant_id != self.tenant_id
        ):
            raise LookupError("Agent version not found")
        if self.status != "draft":
            raise ValueError("Invalid transition")
        self.status = "published"
        return {"id": version_id, "status": self.status}

    async def disable_version(
        self,
        agent_id: str,
        version_id: str,
        tenant_id: str,
        actor: str | None = None,
    ) -> dict[str, str]:
        assert actor == "user-1"
        self.calls.append(("disable_version", tenant_id))
        if (
            agent_id != self.agent_id
            or version_id != self.version_id
            or tenant_id != self.tenant_id
        ):
            raise LookupError("Agent version not found")
        if self.status != "published":
            raise ValueError("Invalid transition")
        self.status = "disabled"
        return {"id": version_id, "status": self.status}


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


def _app(store: FakeConfigStore, principal: Principal) -> FastAPI:
    app = FastAPI()
    app.state.agent_config_store = store
    app.dependency_overrides[current_principal] = lambda: principal
    app.include_router(router)
    return app


@pytest.mark.asyncio
async def test_config_list_requires_authenticated_session() -> None:
    class NoSession:
        async def resolve_session(self, _token: str | None) -> None:
            return None

    app = FastAPI()
    app.state.agent_config_store = FakeConfigStore()
    app.state.identity_store = NoSession()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/agent-configs")).status_code == 401


@pytest.mark.asyncio
async def test_admin_creates_and_publishes_version_with_tenant_scope() -> None:
    store = FakeConfigStore()
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("admin"))),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as client:
        created = await client.post(
            "/agent-configs", json={"slug": "quality-agent", "name": "质量 Agent"}
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        prompt = await client.post(
            f"/agent-configs/{agent_id}/prompts",
            json={"kind": "system", "content": "只查已授权数据。"},
        )
        assert prompt.status_code == 201
        version = await client.post(
            f"/agent-configs/{agent_id}/versions",
            json={"model": "deepseek-flash", "prompt_version_id": prompt.json()["id"]},
        )
        assert version.status_code == 201
        assert version.json()["model_provider"] == "deepseek"
        published = await client.post(
            f"/agent-configs/{agent_id}/versions/{version.json()['id']}/publish"
        )
        assert published.status_code == 200
        assert published.json()["status"] == "published"
        assert (await client.get("/agent-configs")).json()["items"][0]["id"] == agent_id
        detail = await client.get(f"/agent-configs/{agent_id}")
        assert detail.status_code == 200
        assert detail.json()["prompts"][0]["content"] == "只查已授权数据。"
        disabled = await client.post(
            f"/agent-configs/{agent_id}/versions/{version.json()['id']}/disable"
        )
        assert disabled.json()["status"] == "disabled"
        assert (
            await client.post(f"/agent-configs/{agent_id}/versions/{version.json()['id']}/publish")
        ).status_code == 409
        assert all(tenant_id == "tenant-a" for _, tenant_id in store.calls)


@pytest.mark.asyncio
async def test_config_routes_enforce_role_csrf_tenant_and_schema() -> None:
    store = FakeConfigStore()
    store.created = True
    path = f"/agent-configs/{store.agent_id}"
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("viewer"))),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as viewer:
        listing = await viewer.get("/agent-configs")
        assert listing.status_code == 200
        assert "content" not in str(listing.json())
        assert (await viewer.get(path)).status_code == 403
        assert (
            await viewer.post("/agent-configs", json={"slug": "other-agent", "name": "Other"})
        ).status_code == 403

    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("admin", "tenant-b"))),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as other_tenant:
        assert (await other_tenant.get("/agent-configs")).json()["items"] == []
        assert (await other_tenant.get(path)).status_code == 404
        assert (
            await other_tenant.post(
                f"{path}/prompts", json={"kind": "system", "content": "Cross tenant"}
            )
        ).status_code == 404

    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("admin"))),
        base_url="http://test",
    ) as admin:
        assert (
            await admin.post("/agent-configs", json={"slug": "new-agent", "name": "New"})
        ).status_code == 403
        headers = {"X-CSRF-Token": "csrf-token"}
        assert (
            await admin.post(
                f"{path}/prompts",
                json={"kind": "demo_rules", "content": ""},
                headers=headers,
            )
        ).status_code == 201
        for body in (
            {"kind": "system", "content": "  "},
            {"kind": "system", "content": "Valid", "api_key": "not-allowed"},
            {"kind": "system", "content": "X" * 6001},
        ):
            assert (
                await admin.post(f"{path}/prompts", json=body, headers=headers)
            ).status_code == 422
        assert (
            await admin.post(
                f"{path}/versions",
                json={"model": "unknown", "prompt_version_id": store.prompt_id},
                headers=headers,
            )
        ).status_code == 422
