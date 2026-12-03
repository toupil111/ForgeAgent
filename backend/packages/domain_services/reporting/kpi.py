"""从已校验的班次记录汇总生产日报 KPI。"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from domain_services.production.models import ProductionRecord

_TWO_DECIMAL_PLACES = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class DailyKpis:
    """日报汇总结果；比率缺少有效分母时用 None 表示不可计算。"""

    planned_quantity: int
    produced_quantity: int
    good_quantity: int
    downtime_minutes: int
    attainment_percent: Decimal | None
    first_pass_yield_percent: Decimal | None


def _percentage(numerator: int, denominator: int) -> Decimal | None:
    if denominator == 0:
        return None
    # 先汇总再相除，避免对每个班次百分比取简单平均造成统计偏差。
    return (Decimal(numerator) * 100 / Decimal(denominator)).quantize(
        _TWO_DECIMAL_PLACES, rounding=ROUND_HALF_UP
    )


def calculate_daily_kpis(records: Sequence[ProductionRecord]) -> DailyKpis | None:
    """聚合查询结果；无记录与记录存在但产量为零是两种不同状态。"""

    if not records:
        return None
    production_date = records[0].production_date
    if any(record.production_date != production_date for record in records):
        raise ValueError("Daily KPI records must have the same production_date")

    planned = sum(record.planned_quantity for record in records)
    produced = sum(record.produced_quantity for record in records)
    good = sum(record.good_quantity for record in records)
    downtime = sum(record.downtime_minutes for record in records)
    return DailyKpis(
        planned_quantity=planned,
        produced_quantity=produced,
        good_quantity=good,
        downtime_minutes=downtime,
        attainment_percent=_percentage(produced, planned),
        first_pass_yield_percent=_percentage(good, produced),
    )
