"""验证模拟生产记录的输入边界与只读查询。"""

from dataclasses import FrozenInstanceError
from datetime import date

import pytest
from domain_services.manufacturing.access import demo_manufacturing_scope
from domain_services.production.demo_data import demo_records
from domain_services.production.models import ProductionRecord
from domain_services.production.repository import InMemoryProductionRepository


@pytest.mark.asyncio
async def test_query_filters_date_and_line_without_mutating_records() -> None:
    repository = InMemoryProductionRepository(demo_records())
    scope = demo_manufacturing_scope()

    all_lines = (await repository.list_records(scope.authorize(date(2026, 12, 1)))).records
    a_line = (await repository.list_records(scope.authorize(date(2026, 12, 1), " A "))).records

    assert len(all_lines) == 3
    assert [(record.line_id, record.shift_id) for record in a_line] == [
        ("A", "day"),
        ("A", "night"),
    ]
    assert (await repository.list_records(scope.authorize(date(2026, 11, 30), "A"))).records[
        0
    ].produced_quantity == 96
    assert (await repository.list_records(scope.authorize(date(2026, 12, 2)))).records == ()
    assert isinstance(a_line, tuple)
    with pytest.raises(FrozenInstanceError):
        a_line[0].produced_quantity = 0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("planned_quantity", -1),
        ("produced_quantity", -1),
        ("good_quantity", -1),
        ("downtime_minutes", -1),
        ("planned_quantity", True),
        ("line_id", " "),
        ("shift_id", ""),
    ],
)
def test_record_rejects_invalid_values(field_name: str, invalid_value: object) -> None:
    fields: dict[str, object] = {
        "production_date": date(2026, 12, 1),
        "line_id": "A",
        "shift_id": "day",
        "planned_quantity": 100,
        "produced_quantity": 90,
        "good_quantity": 85,
        "downtime_minutes": 20,
    }
    fields[field_name] = invalid_value
    with pytest.raises(ValueError):
        ProductionRecord(**fields)  # type: ignore[arg-type]


def test_record_rejects_good_quantity_above_output() -> None:
    with pytest.raises(ValueError, match="good_quantity"):
        ProductionRecord(date(2026, 12, 1), "A", "day", 100, 90, 91, 20)


def test_query_rejects_ambiguous_inputs() -> None:
    scope = demo_manufacturing_scope()
    with pytest.raises(ValueError, match="line_id"):
        scope.authorize(date(2026, 12, 1), " ")
