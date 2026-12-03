"""M6.3 治理配置 API 的白名单、角色、CSRF 与租户协议。"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.governance_configs import router
from httpx import ASGITransport, AsyncClient


class FakeGovernanceStore:
    def __init__(self) -> None:
        self.workflow_id = str(uuid4())
        self.policy_id = str(uuid4())
        self.agent_id = str(uuid4())
        self.agent_version_id = str(uuid4())
        self.workflow_status = "draft"
        self.policy_status = "draft"
        self.tenant_id = "tenant-a"
        self.calls: list[tuple[str, str, str | None]] = []

    async def list_workflows(self, tenant_id: str):
        self.calls.append(("list_workflows", tenant_id, None))
        return [self._workflow()] if tenant_id == self.tenant_id else []

    async def list_policies(self, tenant_id: str):
        self.calls.append(("list_policies", tenant_id, None))
        return [self._policy()] if tenant_id == self.tenant_id else []

    async def create_workflow(self, tenant_id: str, adapter_key: str):
        self.calls.append(("create_workflow", tenant_id, None))
        if adapter_key != "manufacturing_approval_v1":
            raise ValueError
        return self._workflow()

    async def create_policy(self, tenant_id: str, policy_key: str):
        self.calls.append(("create_policy", tenant_id, None))
        if policy_key not in {
            "manufacturing_standard_v1",
            "manufacturing_admin_only_v1",
        }:
            raise ValueError
        return self._policy()

    async def publish_workflow(self, version_id: str, tenant_id: str, actor: str):
        self._check(version_id, self.workflow_id, tenant_id)
        self.calls.append(("publish_workflow", tenant_id, actor))
        self.workflow_status = "published"
        return self._workflow()

    async def disable_workflow(self, version_id: str, tenant_id: str, actor: str):
        self._check(version_id, self.workflow_id, tenant_id)
        self.calls.append(("disable_workflow", tenant_id, actor))
        self.workflow_status = "disabled"
        return self._workflow()

    async def publish_policy(self, version_id: str, tenant_id: str, actor: str):
        self._check(version_id, self.policy_id, tenant_id)
        self.calls.append(("publish_policy", tenant_id, actor))
        self.policy_status = "published"
        return self._policy()

    async def disable_policy(self, version_id: str, tenant_id: str, actor: str):
        self._check(version_id, self.policy_id, tenant_id)
        self.calls.append(("disable_policy", tenant_id, actor))
        self.policy_status = "disabled"
        return self._policy()

    async def replace_agent_governance(
        self,
        agent_id: str,
        version_id: str,
        tenant_id: str,
        workflow_version_id: str,
        policy_version_id: str,
        actor: str,
    ):
        self.calls.append(("bind", tenant_id, actor))
        if (
            agent_id != self.agent_id
            or version_id != self.agent_version_id
            or workflow_version_id != self.workflow_id
            or policy_version_id != self.policy_id
            or tenant_id != self.tenant_id
        ):
            raise LookupError
        if self.workflow_status != "published" or self.policy_status != "published":
            raise ValueError
        return {"workflow": self._workflow(), "policy": self._policy()}

    async def list_audit(self, tenant_id: str, limit: int):
        self.calls.append(("audit", tenant_id, None))
        return [{"action": "published"}][:limit]

    def _check(self, actual: str, expected: str, tenant_id: str) -> None:
        if actual != expected or tenant_id != self.tenant_id:
            raise LookupError

    def _workflow(self):
        return {"id": self.workflow_id, "status": self.workflow_status}

    def _policy(self):
        return {"id": self.policy_id, "status": self.policy_status}


def _principal(role: str = "admin", tenant_id: str = "tenant-a") -> Principal:
    return Principal(
        user_id="admin-1",
        email="admin@example.test",
        tenant_id=tenant_id,
        tenant_name="测试租户",
        role=role,  # type: ignore[arg-type]
        csrf_token="csrf-token",
        session_hash="a" * 64,
    )


def _app(store: FakeGovernanceStore, principal: Principal) -> FastAPI:
    app = FastAPI()
    app.state.governance_config_store = store
    app.dependency_overrides[current_principal] = lambda: principal
    app.include_router(router)
    return app


@pytest.mark.asyncio
async def test_admin_lifecycle_uses_tenant_actor_and_server_catalog() -> None:
    store = FakeGovernanceStore()
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal())),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as client:
        catalog = await client.get("/governance-configs/catalog")
        assert catalog.status_code == 200
        assert catalog.json()["workflows"][0]["adapter_key"] == "manufacturing_approval_v1"
        workflow = await client.post(
            "/governance-configs/workflow-versions",
            json={"adapter_key": "manufacturing_approval_v1"},
        )
        policy = await client.post(
            "/governance-configs/policy-versions",
            json={"policy_key": "manufacturing_admin_only_v1"},
        )
        assert workflow.status_code == policy.status_code == 201
        assert (
            await client.post(f"/governance-configs/workflow-versions/{store.workflow_id}/publish")
        ).status_code == 200
        assert (
            await client.post(f"/governance-configs/policy-versions/{store.policy_id}/publish")
        ).status_code == 200
        bound = await client.put(
            f"/governance-configs/agents/{store.agent_id}/versions/{store.agent_version_id}",
            json={
                "workflow_version_id": store.workflow_id,
                "policy_version_id": store.policy_id,
            },
        )
        assert bound.status_code == 200
        assert (await client.get("/governance-configs/audit")).json()["items"]
    assert all(tenant == "tenant-a" for _, tenant, _ in store.calls)
    assert all(
        actor == "admin-1"
        for action, _, actor in store.calls
        if action in {"bind", "publish_workflow", "publish_policy"}
    )


@pytest.mark.asyncio
async def test_mutations_reject_non_admin_csrf_and_executable_payloads() -> None:
    store = FakeGovernanceStore()
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal("viewer"))),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as viewer:
        assert (await viewer.get("/governance-configs/catalog")).status_code == 403
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, _principal())),
        base_url="http://test",
    ) as admin:
        path = "/governance-configs/workflow-versions"
        assert (
            await admin.post(path, json={"adapter_key": "manufacturing_approval_v1"})
        ).status_code == 403
        for body in (
            {"adapter_key": "arbitrary_graph"},
            {"adapter_key": "manufacturing_approval_v1", "python": "import os"},
            {"adapter_key": "manufacturing_approval_v1", "url": "https://example.test"},
        ):
            assert (
                await admin.post(path, json=body, headers={"X-CSRF-Token": "csrf-token"})
            ).status_code == 422
