"""质量记录汇总；业务计算不依赖 Agent、LLM 或数据库。"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from domain_services.manufacturing.access import ManufacturingDataScope
from domain_services.manufacturing.source import ManufacturingSourceEvidence
from domain_services.quality.models import DefectCount, QualityInspectionRecord
from domain_services.quality.repository import QualityRepository

_TWO_DECIMAL_PLACES = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class QualitySummary:
    """汇总结果；无有效检验分母时比率为 None。"""

    inspected_quantity: int
    first_pass_good_quantity: int
    defect_quantity: int
    first_pass_yield_percent: Decimal | None
    defect_counts: tuple[DefectCount, ...]


def calculate_quality_summary(records: Sequence[QualityInspectionRecord]) -> QualitySummary | None:
    """先合计数量，再计算比率，避免平均班次百分比造成偏差。"""

    if not records:
        return None
    production_date = records[0].production_date
    if any(record.production_date != production_date for record in records):
        raise ValueError("Quality records must have the same production_date")

    inspected = sum(record.inspected_quantity for record in records)
    good = sum(record.first_pass_good_quantity for record in records)
    counts: dict[str, int] = defaultdict(int)
    for record in records:
        for defect in record.defect_counts:
            counts[defect.reason] += defect.quantity
    yield_percent = None
    if inspected:
        yield_percent = (Decimal(good) * 100 / Decimal(inspected)).quantize(
            _TWO_DECIMAL_PLACES, rounding=ROUND_HALF_UP
        )
    return QualitySummary(
        inspected_quantity=inspected,
        first_pass_good_quantity=good,
        defect_quantity=inspected - good,
        first_pass_yield_percent=yield_percent,
        defect_counts=tuple(DefectCount(reason, counts[reason]) for reason in sorted(counts)),
    )


class QualitySummaryService:
    """查询指定范围的质量记录并返回确定性摘要。"""

    def __init__(self, repository: QualityRepository, data_scope: ManufacturingDataScope) -> None:
        self.repository = repository
        self.data_scope = data_scope

    async def query(
        self, production_date: date, line_id: str | None = None
    ) -> "QualityQueryResult":
        batch = await self.repository.list_records(
            self.data_scope.authorize(production_date, line_id)
        )
        return QualityQueryResult(calculate_quality_summary(batch.records), batch.sources)

    async def summarize(
        self, production_date: date, line_id: str | None = None
    ) -> QualitySummary | None:
        return (await self.query(production_date, line_id)).summary


@dataclass(frozen=True, slots=True)
class QualityQueryResult:
    """质量汇总与来源证据保持同一生命周期。"""

    summary: QualitySummary | None
    sources: tuple[ManufacturingSourceEvidence, ...]
