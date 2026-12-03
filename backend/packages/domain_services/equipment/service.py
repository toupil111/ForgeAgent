"""按设备分钟汇总可用率；不依赖 Agent Runtime。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from domain_services.equipment.models import EquipmentRecord
from domain_services.equipment.repository import EquipmentRepository
from domain_services.manufacturing.access import ManufacturingDataScope
from domain_services.manufacturing.source import ManufacturingSourceEvidence

_TWO_DECIMAL_PLACES = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class EquipmentBreakdown:
    """区分产线和设备，避免跨产线同名设备被误合并。"""

    line_id: str
    equipment_id: str
    scheduled_minutes: int
    downtime_minutes: int
    incident_count: int


@dataclass(frozen=True, slots=True)
class EquipmentSummary:
    """设备累计分钟摘要；没有有效计划分钟时可用率为 None。"""

    scheduled_minutes: int
    downtime_minutes: int
    incident_count: int
    availability_percent: Decimal | None
    by_equipment: tuple[EquipmentBreakdown, ...]


def calculate_equipment_summary(records: Sequence[EquipmentRecord]) -> EquipmentSummary | None:
    """先求分钟合计，再算设备可用率；空记录与零计划分钟分开处理。"""
    if not records:
        return None
    production_date = records[0].production_date
    if any(record.production_date != production_date for record in records):
        raise ValueError("Equipment summary records must have the same production_date")

    scheduled = sum(record.scheduled_minutes for record in records)
    downtime = sum(record.downtime_minutes for record in records)
    incidents = sum(record.incident_count for record in records)
    availability = None
    if scheduled > 0:
        availability = (Decimal(scheduled - downtime) * 100 / Decimal(scheduled)).quantize(
            _TWO_DECIMAL_PLACES, rounding=ROUND_HALF_UP
        )

    # 设备 ID 可能只在产线内唯一，因此使用复合键；排序让报告与测试稳定。
    totals: dict[tuple[str, str], list[int]] = {}
    for record in records:
        key = (record.line_id, record.equipment_id)
        counters = totals.setdefault(key, [0, 0, 0])
        counters[0] += record.scheduled_minutes
        counters[1] += record.downtime_minutes
        counters[2] += record.incident_count

    by_equipment = tuple(
        sorted(
            (
                EquipmentBreakdown(line_id, equipment_id, *values)
                for (line_id, equipment_id), values in totals.items()
            ),
            key=lambda item: (-item.downtime_minutes, item.line_id, item.equipment_id),
        )
    )
    return EquipmentSummary(scheduled, downtime, incidents, availability, by_equipment)


class EquipmentSummaryService:
    """通过只读端口查设备记录，再调用确定性的汇总函数。"""

    def __init__(self, repository: EquipmentRepository, data_scope: ManufacturingDataScope) -> None:
        self.repository = repository
        self.data_scope = data_scope

    async def query(
        self, production_date: date, line_id: str | None = None
    ) -> "EquipmentQueryResult":
        batch = await self.repository.list_records(
            self.data_scope.authorize(production_date, line_id)
        )
        return EquipmentQueryResult(
            calculate_equipment_summary(batch.records),
            batch.sources,
        )

    async def summarize(
        self, production_date: date, line_id: str | None = None
    ) -> EquipmentSummary | None:
        return (await self.query(production_date, line_id)).summary


@dataclass(frozen=True, slots=True)
class EquipmentQueryResult:
    """设备汇总与来源证据保持同一生命周期。"""

    summary: EquipmentSummary | None
    sources: tuple[ManufacturingSourceEvidence, ...]
