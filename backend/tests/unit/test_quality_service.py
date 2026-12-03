"""质量全检模拟口径：校验、过滤、汇总和零分母。"""

from datetime import date
from decimal import Decimal

import pytest
from domain_services.manufacturing.access import ManufacturingAccessDenied, demo_manufacturing_scope
from domain_services.production.demo_data import demo_records as production_demo_records
from domain_services.quality.demo_data import demo_records
from domain_services.quality.models import DefectCount, QualityInspectionRecord
from domain_services.quality.repository import InMemoryQualityRepository
from domain_services.quality.service import QualitySummaryService, calculate_quality_summary

PRODUCTION_DATE = date(2026, 12, 1)


@pytest.mark.asyncio
async def test_quality_summary_uses_aggregated_quantities_and_defect_reasons() -> None:
    service = QualitySummaryService(
        InMemoryQualityRepository(demo_records()), demo_manufacturing_scope()
    )

    summary = await service.summarize(PRODUCTION_DATE, "A")

    assert summary is not None
    assert summary.inspected_quantity == 170
    assert summary.first_pass_good_quantity == 161
    assert summary.defect_quantity == 9
    assert summary.first_pass_yield_percent == Decimal("94.71")
    assert summary.defect_counts == (DefectCount("外观划伤", 5), DefectCount("尺寸偏差", 4))


@pytest.mark.asyncio
async def test_quality_sample_matches_production_scope_and_filters_other_lines() -> None:
    quality_service = QualitySummaryService(
        InMemoryQualityRepository(demo_records()), demo_manufacturing_scope()
    )
    production = tuple(
        record for record in production_demo_records() if record.production_date == PRODUCTION_DATE
    )

    all_lines = await quality_service.summarize(PRODUCTION_DATE)
    assert all_lines is not None
    assert all_lines.inspected_quantity == sum(record.produced_quantity for record in production)
    assert all_lines.first_pass_good_quantity == sum(record.good_quantity for record in production)
    assert all_lines.defect_quantity == 14

    line_b = await quality_service.summarize(PRODUCTION_DATE, "B")
    assert line_b is not None
    assert line_b.first_pass_yield_percent == Decimal("95.00")
    with pytest.raises(ManufacturingAccessDenied):
        await quality_service.summarize(PRODUCTION_DATE, "C")
    assert await quality_service.summarize(date(2026, 12, 2)) is None


@pytest.mark.asyncio
async def test_quality_zero_inspection_is_distinct_from_missing_data() -> None:
    zero = QualityInspectionRecord(PRODUCTION_DATE, "Z", "day", 0, 0, ())
    service = QualitySummaryService(
        InMemoryQualityRepository((zero,)), demo_manufacturing_scope(line_ids=("Z",))
    )

    summary = await service.summarize(PRODUCTION_DATE, "Z")
    assert summary is not None
    assert summary.inspected_quantity == 0
    assert summary.first_pass_yield_percent is None
    assert summary.defect_counts == ()
    with pytest.raises(ManufacturingAccessDenied):
        await service.summarize(PRODUCTION_DATE, "A")


@pytest.mark.parametrize(
    "inspected,good,defects,error",
    [
        (-1, 0, (), "inspected_quantity"),
        (1, -1, (), "first_pass_good_quantity"),
        (1, 2, (), "cannot exceed"),
        (3, 2, (), "defect counts"),
        (3, 2, (DefectCount("外观划伤", 2),), "defect counts"),
        (
            3,
            1,
            (DefectCount("外观划伤", 1), DefectCount("外观划伤", 1)),
            "unique",
        ),
    ],
)
def test_quality_record_rejects_invalid_counts(
    inspected: int, good: int, defects: tuple[DefectCount, ...], error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        QualityInspectionRecord(PRODUCTION_DATE, "A", "day", inspected, good, defects)


def test_quality_record_and_repository_reject_invalid_identifiers_and_dates() -> None:
    with pytest.raises(ValueError, match="line_id"):
        QualityInspectionRecord(PRODUCTION_DATE, " ", "day", 0, 0, ())
    with pytest.raises(ValueError, match="shift_id"):
        QualityInspectionRecord(PRODUCTION_DATE, "A", " ", 0, 0, ())
    with pytest.raises(ValueError, match="production_date"):
        QualityInspectionRecord("2026-12-01", "A", "day", 0, 0, ())  # type: ignore[arg-type]

    scope = demo_manufacturing_scope()
    with pytest.raises(ValueError, match="line_id"):
        scope.authorize(PRODUCTION_DATE, " ")


def test_quality_summary_rejects_mixed_dates() -> None:
    records = demo_records()
    with pytest.raises(ValueError, match="production_date"):
        calculate_quality_summary((records[0], records[-1]))
