"""旧 HTTP 协议测试共用已认证请求主体，避免重复伪造数据库会话。"""

from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from forgeagent_api.auth import Principal, current_principal
from httpx import ASGITransport, AsyncClient
from platform_services.files import LocalObjectStore

TEST_TENANT_ID = "test-tenant"
TEST_USER_ID = "test-admin"
TEST_CSRF = "test-csrf-token"


class FakeIdentityStore:
    async def session_is_active(self, session_hash: str) -> bool:
        return session_hash == "a" * 64


class FakeGovernanceStore:
    def __init__(self) -> None:
        self.reports: dict[str, dict[str, object]] = {}
        self.deliveries: list[str] = []

    async def latest_report(self, tenant_id: str, run_id: str):
        return next((item for item in self.reports.values() if item["run_id"] == run_id), None)

    async def issue_report(
        self,
        tenant_id: str,
        run_id: str,
        actor: str,
        filename: str,
        object_key: str,
        content: bytes,
        approval_status: str | None,
        step_sequence: int,
    ) -> dict[str, object]:
        report = {
            "id": str(uuid4()),
            "tenant_id": tenant_id,
            "run_id": run_id,
            "version": 1,
            "filename": filename,
            "object_key": object_key,
            "size_bytes": len(content),
            "sha256": sha256(content).hexdigest(),
            "issued_by": actor,
            "approval_status": approval_status,
            "source_step_sequence": step_sequence,
        }
        self.reports[str(report["id"])] = report
        return report

    async def record_delivery(self, tenant_id: str, report_id: str, actor: str) -> None:
        self.deliveries.append(report_id)


@pytest.fixture
def authenticated_client(tmp_path: Path) -> Callable[[FastAPI], AsyncClient]:
    """这些测试仍核对原路由协议；登录/角色拒绝另由身份测试覆盖。"""

    def build(app: FastAPI) -> AsyncClient:
        principal = Principal(
            user_id=TEST_USER_ID,
            email="admin@example.test",
            tenant_id=TEST_TENANT_ID,
            tenant_name="测试租户",
            role="admin",
            csrf_token=TEST_CSRF,
            session_hash="a" * 64,
        )
        app.dependency_overrides[current_principal] = lambda: principal
        app.state.identity_store = FakeIdentityStore()
        app.state.governance_store = FakeGovernanceStore()
        app.state.report_objects = LocalObjectStore(tmp_path / str(uuid4()))
        return AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-CSRF-Token": TEST_CSRF},
        )

    return build
