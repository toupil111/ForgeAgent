"""制造范围值对象与业务服务授权边界。"""

from datetime import date

import pytest
from domain_services.manufacturing.access import (
    ManufacturingAccessDenied,
    ManufacturingDataScope,
    ManufacturingLineGrant,
    demo_manufacturing_scope,
)
from domain_services.production.demo_data import demo_records
from domain_services.production.repository import InMemoryProductionRepository
from domain_services.reporting.service import DailyReportService
from forgeagent_worker.main import _build_registry

PRODUCTION_DATE = date(2026, 12, 1)


@pytest.mark.asyncio
async def test_all_lines_means_only_the_active_authorized_subset() -> None:
    scope = demo_manufacturing_scope(line_ids=("A",))
    service = DailyReportService(InMemoryProductionRepository(demo_records()), scope)

    summary = await service.summarize(PRODUCTION_DATE)

    assert summary is not None
    assert summary.planned_quantity == 180
    assert scope.authorize(PRODUCTION_DATE).metadata() == {
        "factory_ids": ["DEMO"],
        "line_ids": ["A"],
    }


@pytest.mark.asyncio
async def test_explicit_line_date_and_tenant_are_enforced_before_reading() -> None:
    scope = ManufacturingDataScope(
        "tenant-a",
        "user-a",
        (ManufacturingLineGrant("F1", "A", PRODUCTION_DATE, PRODUCTION_DATE),),
    )
    repository = InMemoryProductionRepository(demo_records("tenant-b", "F1"))
    # 已授权但当前租户无记录是正常空结果，不会读取 tenant-b 的相同产线。
    assert (await repository.list_records(scope.authorize(PRODUCTION_DATE, "A"))).records == ()
    with pytest.raises(ManufacturingAccessDenied):
        scope.authorize(PRODUCTION_DATE, "B")
    with pytest.raises(ManufacturingAccessDenied):
        scope.authorize(date(2026, 12, 2), "A")


@pytest.mark.asyncio
async def test_worker_registry_fails_closed_for_ungranted_line() -> None:
    registry = _build_registry(data_scope=demo_manufacturing_scope(line_ids=("A",)))

    allowed = await registry.invoke(
        "production_daily_kpis", {"production_date": "2026-12-01", "line_id": None}
    )
    assert allowed["data_scope"] == {"factory_ids": ["DEMO"], "line_ids": ["A"]}
    with pytest.raises(ManufacturingAccessDenied):
        await registry.invoke(
            "production_daily_kpis", {"production_date": "2026-12-01", "line_id": "B"}
        )
