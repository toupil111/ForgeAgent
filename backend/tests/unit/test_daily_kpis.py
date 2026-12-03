"""日报 KPI 的业务口径测试，重点验证加权汇总和缺失分母。"""

from datetime import date
from decimal import Decimal

import pytest
from domain_services.manufacturing.access import ManufacturingAccessDenied, demo_manufacturing_scope
from domain_services.production.models import ProductionRecord
from domain_services.production.repository import InMemoryProductionRepository
from domain_services.reporting.kpi import DailyKpis, calculate_daily_kpis
from domain_services.reporting.service import DailyReportService

PRODUCTION_DATE = date(2026, 12, 1)


def record(
    *,
    shift_id: str,
    planned: int,
    produced: int,
    good: int,
    downtime: int = 0,
    line_id: str = "A",
) -> ProductionRecord:
    return ProductionRecord(
        production_date=PRODUCTION_DATE,
        line_id=line_id,
        shift_id=shift_id,
        planned_quantity=planned,
        produced_quantity=produced,
        good_quantity=good,
        downtime_minutes=downtime,
    )


def test_daily_kpis_aggregate_quantities_before_calculating_percentages() -> None:
    # 第一班次达成 100%，第二班次达成 50%；整体应是 250/400，而非 75%。
    records = (
        record(shift_id="day", planned=100, produced=100, good=95, downtime=15),
        record(shift_id="night", planned=300, produced=150, good=120, downtime=20),
    )

    assert calculate_daily_kpis(records) == DailyKpis(
        planned_quantity=400,
        produced_quantity=250,
        good_quantity=215,
        downtime_minutes=35,
        attainment_percent=Decimal("62.50"),
        first_pass_yield_percent=Decimal("86.00"),
    )


def test_daily_kpis_round_half_up_and_keep_undefined_rates() -> None:
    rounded = calculate_daily_kpis((record(shift_id="day", planned=3, produced=2, good=1),))
    assert rounded is not None
    assert rounded.attainment_percent == Decimal("66.67")
    assert rounded.first_pass_yield_percent == Decimal("50.00")

    unplanned = calculate_daily_kpis((record(shift_id="day", planned=0, produced=5, good=4),))
    assert unplanned is not None
    assert unplanned.attainment_percent is None
    assert unplanned.first_pass_yield_percent == Decimal("80.00")

    no_output = calculate_daily_kpis((record(shift_id="day", planned=10, produced=0, good=0),))
    assert no_output is not None
    assert no_output.attainment_percent == Decimal("0.00")
    assert no_output.first_pass_yield_percent is None


@pytest.mark.asyncio
async def test_daily_report_service_filters_records_and_preserves_no_data() -> None:
    repository = InMemoryProductionRepository(
        (
            record(shift_id="day", planned=100, produced=90, good=85, line_id="A"),
            record(shift_id="night", planned=50, produced=40, good=36, line_id="B"),
        )
    )
    service = DailyReportService(repository, demo_manufacturing_scope())

    line_a = await service.summarize(PRODUCTION_DATE, "A")
    assert line_a is not None
    assert line_a.planned_quantity == 100
    assert line_a.produced_quantity == 90
    assert line_a.first_pass_yield_percent == Decimal("94.44")

    all_lines = await service.summarize(PRODUCTION_DATE)
    assert all_lines is not None
    assert all_lines.planned_quantity == 150
    assert all_lines.good_quantity == 121
    with pytest.raises(ManufacturingAccessDenied):
        await service.summarize(PRODUCTION_DATE, "C")
    assert await service.summarize(date(2026, 11, 30)) is None


def test_daily_kpis_return_none_when_no_records_exist() -> None:
    assert calculate_daily_kpis(()) is None


def test_daily_kpis_reject_mixed_production_dates() -> None:
    first = record(shift_id="day", planned=100, produced=90, good=85)
    another_day = ProductionRecord(date(2026, 11, 30), "A", "night", 100, 80, 75, 0)

    with pytest.raises(ValueError, match="production_date"):
        calculate_daily_kpis((first, another_day))
