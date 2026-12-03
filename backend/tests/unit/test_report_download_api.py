"""验证报告下载只使用已完成分析 Run 的历史 Tool 快照。"""

from hashlib import sha256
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
from forgeagent_api.main import create_app
from forgeagent_worker.manufacturing_demo import ManufacturingDailyAnalysisTool
from openpyxl import load_workbook


class ReportStore:
    def __init__(self, run_id: str, run: dict[str, Any]) -> None:
        self.run_id = run_id
        self.run = run

    async def get(self, run_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        assert tenant_id == "test-tenant"
        return self.run if run_id == self.run_id else None


class ReportAuditStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.events: list[tuple[str, int, str]] = []
        self.attempts = 0
        self.fail = fail

    async def record_report_generated(
        self, run_id: str, *, size_bytes: int, sha256: str, actor: str, tenant_id: str
    ) -> None:
        assert actor == "test-admin" and tenant_id == "test-tenant"
        self.attempts += 1
        if self.fail:
            raise RuntimeError("Audit database unavailable")
        self.events.append((run_id, size_bytes, sha256))


async def tool_result(production_date: str = "2026-12-01") -> dict[str, object]:
    """调用真实只读 Tool，确保 API 测试使用当前 Step 契约。"""

    scope = demo_manufacturing_scope()
    production = DailyReportService(InMemoryProductionRepository(production_demo_records()), scope)
    quality = QualitySummaryService(InMemoryQualityRepository(quality_demo_records()), scope)
    equipment = EquipmentSummaryService(
        InMemoryEquipmentRepository(equipment_demo_records()), scope
    )
    tool = ManufacturingDailyAnalysisTool(
        OperationalAnalysisService(production, quality, equipment)
    )
    arguments = tool.arguments_model.model_validate(
        {"production_date": production_date, "line_id": "A"}
    )
    return dict(await tool.execute(arguments))


def completed_run(
    result: object,
    *,
    status: str = "completed",
    tool_name: str = "manufacturing_daily_analysis",
) -> dict[str, Any]:
    return {
        "status": status,
        "steps": [
            {
                "sequence": 1,
                "kind": "tool",
                "status": "completed",
                "payload": {"name": tool_name, "result": result},
            },
            {
                "sequence": 2,
                "kind": "model",
                "status": "completed",
                "payload": {"answer": "模拟分析"},
            },
        ],
    }


@pytest.mark.asyncio
async def test_download_returns_excel_from_completed_tool_snapshot(authenticated_client) -> None:
    run_id = str(uuid4())
    app = create_app()
    app.state.run_store = ReportStore(run_id, completed_run(await tool_result()))
    audit = ReportAuditStore()
    app.state.audit_store = audit

    async with authenticated_client(app) as client:
        first = await client.get(f"/runs/{run_id}/report.xlsx")
        second = await client.get(f"/runs/{run_id}/report.xlsx")

    assert first.status_code == second.status_code == 200
    assert first.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert first.headers["content-disposition"] == (
        f'attachment; filename="forgeagent-analysis-2026-12-01-A-{run_id[:8]}.xlsx"'
    )
    assert first.headers["cache-control"] == "private, no-store"
    assert first.content[:2] == b"PK"
    workbook = load_workbook(BytesIO(first.content), data_only=False)
    values = [cell.value for row in workbook.active for cell in row]
    assert run_id in values
    assert 170 in values
    assert 960 in values
    assert any("未审批" in value for value in values if isinstance(value, str))
    second_book = load_workbook(BytesIO(second.content))
    second_values = [cell.value for row in second_book.active for cell in row]
    assert second_values == values
    # 首次签发后复用不可变版本；旧生成审计只写一次，交付另有治理审计。
    assert audit.events == [
        (run_id, len(first.content), sha256(first.content).hexdigest()),
    ]


@pytest.mark.asyncio
async def test_download_rejects_missing_incomplete_other_tool_and_no_data(
    authenticated_client,
) -> None:
    run_id = str(uuid4())
    result = await tool_result()
    app = create_app()
    store = ReportStore(run_id, completed_run(result))
    app.state.run_store = store
    audit = ReportAuditStore()
    app.state.audit_store = audit

    async with authenticated_client(app) as client:
        assert (await client.get(f"/runs/{uuid4()}/report.xlsx")).status_code == 404
        for status in ("queued", "running", "failed", "cancelled"):
            store.run = completed_run(result, status=status)
            assert (await client.get(f"/runs/{run_id}/report.xlsx")).status_code == 409
        store.run = completed_run(result, tool_name="production_daily_kpis")
        assert (await client.get(f"/runs/{run_id}/report.xlsx")).status_code == 404
        store.run = completed_run(await tool_result("2026-12-02"))
        assert (await client.get(f"/runs/{run_id}/report.xlsx")).status_code == 409
    assert audit.events == []
    assert audit.attempts == 0


@pytest.mark.asyncio
async def test_download_rejects_invalid_historical_snapshot(authenticated_client) -> None:
    run_id = str(uuid4())
    app = create_app()
    app.state.run_store = ReportStore(run_id, completed_run({"found": True}))
    audit = ReportAuditStore()
    app.state.audit_store = audit

    async with authenticated_client(app) as client:
        response = await client.get(f"/runs/{run_id}/report.xlsx")
        app.state.run_store = ReportStore(run_id, completed_run(None))
        null_result = await client.get(f"/runs/{run_id}/report.xlsx")

    assert response.status_code == 500
    assert response.json() == {"detail": "Analysis snapshot is invalid"}
    assert null_result.status_code == 500
    assert audit.attempts == 0


@pytest.mark.asyncio
async def test_download_does_not_deliver_when_audit_write_fails(authenticated_client) -> None:
    run_id = str(uuid4())
    app = create_app()
    app.state.run_store = ReportStore(run_id, completed_run(await tool_result()))
    audit = ReportAuditStore(fail=True)
    app.state.audit_store = audit

    async with authenticated_client(app) as client:
        response = await client.get(f"/runs/{run_id}/report.xlsx")

    assert response.status_code == 503
    assert response.json() == {"detail": "Report delivery audit unavailable"}
    assert response.headers["content-type"].startswith("application/json")
    assert audit.attempts == 1
    assert audit.events == []
