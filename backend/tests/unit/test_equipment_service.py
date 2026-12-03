"""验证设备分钟口径、只读过滤和异常输入边界。"""

from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal

import pytest
from domain_services.equipment.demo_data import demo_records
from domain_services.equipment.models import EquipmentRecord
from domain_services.equipment.repository import InMemoryEquipmentRepository
from domain_services.equipment.service import (
    EquipmentBreakdown,
    EquipmentSummary,
    EquipmentSummaryService,
    calculate_equipment_summary,
)
from domain_services.manufacturing.access import ManufacturingAccessDenied, demo_manufacturing_scope

PRODUCTION_DATE = date(2026, 12, 1)


@pytest.mark.asyncio
async def test_demo_summary_filters_line_and_aggregates_machine_minutes() -> None:
    service = EquipmentSummaryService(
        InMemoryEquipmentRepository(demo_records()), demo_manufacturing_scope()
    )

    assert await service.summarize(PRODUCTION_DATE, "A") == EquipmentSummary(
        scheduled_minutes=960,
        downtime_minutes=30,
        incident_count=2,
        availability_percent=Decimal("96.88"),
        by_equipment=(EquipmentBreakdown("A", "E-A", 960, 30, 2),),
    )
    all_lines = await service.summarize(PRODUCTION_DATE)
    assert all_lines is not None
    assert all_lines.scheduled_minutes == 1440
    assert all_lines.downtime_minutes == 60
    assert all_lines.availability_percent == Decimal("95.83")
    assert [(item.line_id, item.equipment_id) for item in all_lines.by_equipment] == [
        ("A", "E-A"),
        ("B", "E-B"),
    ]
    with pytest.raises(ManufacturingAccessDenied):
        await service.summarize(PRODUCTION_DATE, "C")


def test_summary_uses_totals_not_average_of_shift_rates_and_sorts_breakdown() -> None:
    records = (
        EquipmentRecord(PRODUCTION_DATE, "B", "SHARED", "day", 100, 50, 2),
        EquipmentRecord(PRODUCTION_DATE, "A", "SHARED", "day", 300, 0, 0),
        EquipmentRecord(PRODUCTION_DATE, "B", "SHARED", "night", 100, 25, 1),
    )

    summary = calculate_equipment_summary(records)

    assert summary is not None
    # 汇总后得到 (500 - 75) / 500 = 85%，不能平均三个班次的可用率。
    assert summary.availability_percent == Decimal("85.00")
    assert summary.by_equipment == (
        EquipmentBreakdown("B", "SHARED", 200, 75, 3),
        EquipmentBreakdown("A", "SHARED", 300, 0, 0),
    )


def test_zero_schedule_is_distinct_from_no_records() -> None:
    zero = EquipmentRecord(PRODUCTION_DATE, "Z", "E-Z", "day", 0, 0, 0)

    summary = calculate_equipment_summary((zero,))

    assert summary is not None
    assert summary.availability_percent is None
    assert summary.scheduled_minutes == 0
    assert calculate_equipment_summary(()) is None


def test_summary_rejects_mixed_dates() -> None:
    records = (
        EquipmentRecord(PRODUCTION_DATE, "A", "E-A", "day", 100, 5, 1),
        EquipmentRecord(date(2026, 11, 30), "A", "E-A", "night", 100, 5, 1),
    )
    with pytest.raises(ValueError, match="production_date"):
        calculate_equipment_summary(records)


@pytest.mark.asyncio
async def test_repository_snapshots_records_and_validates_filters() -> None:
    original = list(demo_records())
    repository = InMemoryEquipmentRepository(original)
    original.clear()

    scope = demo_manufacturing_scope()
    batch = await repository.list_records(scope.authorize(PRODUCTION_DATE, " A "))
    result = batch.records

    assert len(result) == 2
    assert isinstance(result, tuple)
    assert result[0].equipment_id == "E-A"
    with pytest.raises(FrozenInstanceError):
        result[0].downtime_minutes = 999  # type: ignore[misc]
    with pytest.raises(ValueError, match="production_date"):
        scope.authorize("2026-12-01")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="line_id"):
        scope.authorize(PRODUCTION_DATE, " ")


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("production_date", "2026-12-01"),
        ("line_id", " "),
        ("equipment_id", ""),
        ("shift_id", " "),
        ("scheduled_minutes", -1),
        ("downtime_minutes", -1),
        ("incident_count", -1),
        ("scheduled_minutes", True),
        ("downtime_minutes", 1.5),
        ("incident_count", False),
    ],
)
def test_record_rejects_invalid_fields(field_name: str, invalid_value: object) -> None:
    fields: dict[str, object] = {
        "production_date": PRODUCTION_DATE,
        "line_id": "A",
        "equipment_id": "E-A",
        "shift_id": "day",
        "scheduled_minutes": 480,
        "downtime_minutes": 20,
        "incident_count": 1,
    }
    fields[field_name] = invalid_value
    with pytest.raises(ValueError):
        EquipmentRecord(**fields)  # type: ignore[arg-type]


def test_record_rejects_downtime_longer_than_schedule() -> None:
    with pytest.raises(ValueError, match="downtime_minutes"):
        EquipmentRecord(PRODUCTION_DATE, "A", "E-A", "day", 20, 21, 1)
