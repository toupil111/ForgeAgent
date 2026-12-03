"""审批 HTTP 契约：决定持久化、冲突响应和报告交付门槛。"""

from io import BytesIO
from typing import Any
from uuid import uuid4

import pytest
from domain_services.equipment.demo_data import demo_records as equipment_demo_records
from domain_services.equipment.repository import InMemoryEquipmentRepository
from domain_services.equipment.service import EquipmentSummaryService
from domain_services.manufacturing.access import demo_manufacturing_scope
from domain_services.production.demo_data import demo_records as production_demo_records
from domain_services.production.repository import InMemoryProductionRepository
from domain_services.quality.demo_data import demo_records as quality_demo_records
from domain_services.quality.repository import InMemoryQualityRepository
from domain_services.quality.service import QualitySummaryService
from domain_services.reporting.analysis import OperationalAnalysisService
from domain_services.reporting.service import DailyReportService
from forgeagent_api.auth import Principal, current_principal
from forgeagent_api.main import create_app
from forgeagent_worker.manufacturing_demo import ManufacturingDailyAnalysisTool
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook


class ApprovalStore:
    """模拟数据库对唯一决定与 Run 状态的约束，供 HTTP 协议测试使用。"""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.run: dict[str, Any] = {
            "status": "waiting_approval",
            "approval": {"status": "pending", "actor": None},
            "steps": [],
        }

    async def get(self, run_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        assert tenant_id == "test-tenant"
        return self.run if run_id == self.run_id else None

    async def decide_approval(
        self,
        run_id: str,
        decision: str,
        actor: str = "local_demo_reviewer",
        *,
        tenant_id: str | None = None,
    ) -> tuple[bool, str, str]:
        assert tenant_id == "test-tenant"
        if run_id != self.run_id:
            raise ValueError("Approval is not available")
        approval = self.run["approval"]
        if approval["status"] == decision:
            return False, self.run["status"], decision
        if self.run["status"] != "waiting_approval":
            raise ValueError("Approval has already been resolved")
        approval.update(status=decision, actor=actor)
        self.run["status"] = "queued"
        return True, "queued", decision

    async def cancel(self, run_id: str, *, tenant_id: str | None = None) -> bool:
        assert tenant_id == "test-tenant"
        if run_id != self.run_id or self.run["status"] != "waiting_approval":
            return False
        self.run["status"] = "cancelled"
        self.run["approval"]["status"] = "cancelled"
        return True


class ApprovalQueue:
    def __init__(self, *, fail: bool = False) -> None:
        self.items: list[str] = []
        self.fail = fail

    async def enqueue(self, run_id: str) -> None:
        if self.fail:
            raise RuntimeError("Redis unavailable")
        self.items.append(run_id)


class ReportAuditStore:
    def __init__(self) -> None:
        self.run_ids: list[str] = []

    async def record_report_generated(
        self, run_id: str, *, size_bytes: int, sha256: str, actor: str, tenant_id: str
    ) -> None:
        assert actor == "test-admin" and tenant_id == "test-tenant"
        assert size_bytes > 0
        assert len(sha256) == 64
        self.run_ids.append(run_id)


@pytest.mark.asyncio
async def test_approval_api_accepts_once_and_rejects_conflicts(authenticated_client) -> None:
    run_id = str(uuid4())
    app = create_app()
    store = ApprovalStore(run_id)
    queue = ApprovalQueue()
    app.state.run_store, app.state.run_queue = store, queue

    async with authenticated_client(app) as client:
        invalid = await client.post(f"/runs/{run_id}/approval", json={"decision": "maybe"})
        missing = await client.post(f"/runs/{uuid4()}/approval", json={"decision": "approved"})
        first = await client.post(f"/runs/{run_id}/approval", json={"decision": "approved"})
        repeated = await client.post(f"/runs/{run_id}/approval", json={"decision": "approved"})
        opposite = await client.post(f"/runs/{run_id}/approval", json={"decision": "rejected"})

    assert invalid.status_code == 422
    assert missing.status_code == 404
    assert first.status_code == 202
    assert first.json() == {"accepted": True, "status": "queued", "decision": "approved"}
    assert repeated.json() == {"accepted": False, "status": "queued", "decision": "approved"}
    assert opposite.status_code == 409
    assert queue.items == [run_id]
    assert store.run["approval"]["actor"] == "test-admin"


@pytest.mark.asyncio
async def test_rejection_and_cancellation_are_reported_as_distinct_outcomes(
    authenticated_client,
) -> None:
    run_id = str(uuid4())
    app = create_app()
    store = ApprovalStore(run_id)
    queue = ApprovalQueue()
    app.state.run_store, app.state.run_queue = store, queue
    async with authenticated_client(app) as client:
        rejected = await client.post(f"/runs/{run_id}/approval", json={"decision": "rejected"})
        assert rejected.json() == {"accepted": True, "status": "queued", "decision": "rejected"}
        assert queue.items == [run_id]

        # 独立待审批任务在取消后不能再被批准。
        store.run["status"] = "waiting_approval"
        store.run["approval"]["status"] = "pending"
        cancelled = await client.post(f"/runs/{run_id}/cancel")
        after_cancel = await client.post(f"/runs/{run_id}/approval", json={"decision": "approved"})
    assert cancelled.json() == {"cancelled": True, "status": "cancelled"}
    assert after_cancel.status_code == 409


@pytest.mark.asyncio
async def test_queue_failure_keeps_committed_decision_for_recovery(authenticated_client) -> None:
    run_id = str(uuid4())
    app = create_app()
    store = ApprovalStore(run_id)
    app.state.run_store, app.state.run_queue = store, ApprovalQueue(fail=True)
    async with authenticated_client(app) as client:
        response = await client.post(f"/runs/{run_id}/approval", json={"decision": "approved"})
        repeated = await client.post(f"/runs/{run_id}/approval", json={"decision": "approved"})
    assert response.status_code == 202
    assert response.json() == {"accepted": True, "status": "queued", "decision": "approved"}
    assert repeated.json()["accepted"] is False
    assert store.run["approval"]["status"] == "approved"


@pytest.mark.asyncio
async def test_configured_policy_can_restrict_approval_to_admin() -> None:
    run_id = str(uuid4())
    app = create_app()
    store = ApprovalStore(run_id)
    store.run["agent_version_id"] = str(uuid4())

    class GovernanceStore:
        async def load_for_run(self, agent_version_id: str, tenant_id: str):
            assert agent_version_id == store.run["agent_version_id"]
            assert tenant_id == "test-tenant"
            return {"decision_roles": ["admin"]}

    app.state.run_store = store
    app.state.run_queue = ApprovalQueue()
    app.state.governance_config_store = GovernanceStore()
    app.dependency_overrides[current_principal] = lambda: Principal(
        user_id="approver-1",
        email="approver@example.test",
        tenant_id="test-tenant",
        tenant_name="测试租户",
        role="approver",
        csrf_token="csrf-token",
        session_hash="a" * 64,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-CSRF-Token": "csrf-token"},
    ) as client:
        response = await client.post(f"/runs/{run_id}/approval", json={"decision": "approved"})
    assert response.status_code == 403
    assert store.run["approval"]["status"] == "pending"


async def _analysis_result() -> dict[str, object]:
    """调用当前业务 Tool 构造合法快照，避免手工伪造测试数据格式。"""
    scope = demo_manufacturing_scope()
    production = DailyReportService(InMemoryProductionRepository(production_demo_records()), scope)
    quality = QualitySummaryService(InMemoryQualityRepository(quality_demo_records()), scope)
    equipment = EquipmentSummaryService(
        InMemoryEquipmentRepository(equipment_demo_records()), scope
    )
    tool = ManufacturingDailyAnalysisTool(
        OperationalAnalysisService(production, quality, equipment)
    )
    args = tool.arguments_model.model_validate({"production_date": "2026-12-01", "line_id": "A"})
    return dict(await tool.execute(args))


@pytest.mark.asyncio
async def test_report_download_follows_server_approval_record(authenticated_client) -> None:
    run_id = str(uuid4())
    app = create_app()
    store = ApprovalStore(run_id)
    store.run["steps"] = [
        {
            "sequence": 1,
            "kind": "tool",
            "status": "completed",
            "payload": {"name": "manufacturing_daily_analysis", "result": await _analysis_result()},
        }
    ]
    app.state.run_store = store
    audit = ReportAuditStore()
    app.state.audit_store = audit
    async with authenticated_client(app) as client:
        pending = await client.get(f"/runs/{run_id}/report.xlsx")
        store.run["status"] = "completed"
        still_pending = await client.get(f"/runs/{run_id}/report.xlsx")
        store.run["approval"]["status"] = "approved"
        approved = await client.get(f"/runs/{run_id}/report.xlsx")
        store.run["approval"]["status"] = "rejected"
        rejected = await client.get(f"/runs/{run_id}/report.xlsx")
    assert pending.status_code == 409
    assert still_pending.status_code == 409
    assert approved.status_code == 200
    sheet = load_workbook(BytesIO(approved.content)).active
    assert sheet["A2"].value == "本地模拟数据 · 本地演示审批已通过 · 仅供学习"
    assert rejected.status_code == 409
    assert audit.run_ids == [run_id]
