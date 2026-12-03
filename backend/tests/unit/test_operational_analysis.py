"""验证跨生产、质量和设备来源的演示分析规则。"""

from datetime import date
from decimal import Decimal

import pytest
from domain_services.equipment.demo_data import demo_records as equipment_demo_records
from domain_services.equipment.models import EquipmentRecord
from domain_services.equipment.repository import InMemoryEquipmentRepository
from domain_services.equipment.service import EquipmentSummaryService
from domain_services.manufacturing.access import demo_manufacturing_scope
from domain_services.production.demo_data import demo_records as production_demo_records
from domain_services.production.models import ProductionRecord
from domain_services.production.repository import InMemoryProductionRepository
from domain_services.quality.demo_data import demo_records as quality_demo_records
from domain_services.quality.models import DefectCount, QualityInspectionRecord
from domain_services.quality.repository import InMemoryQualityRepository
from domain_services.quality.service import QualitySummaryService
from domain_services.reporting.analysis import OperationalAnalysis, OperationalAnalysisService
from domain_services.reporting.service import DailyReportService

PRODUCTION_DATE = date(2026, 12, 1)


def make_service(
    production: tuple[ProductionRecord, ...] = (),
    quality: tuple[QualityInspectionRecord, ...] = (),
    equipment: tuple[EquipmentRecord, ...] = (),
) -> OperationalAnalysisService:
    """用真实业务服务与只读仓库组合数据，避免替身绕过汇总逻辑。"""

    line_ids = tuple(
        sorted({record.line_id for record in (*production, *quality, *equipment)})
    ) or ("A", "B")
    scope = demo_manufacturing_scope(line_ids=line_ids)
    return OperationalAnalysisService(
        DailyReportService(InMemoryProductionRepository(production), scope),
        QualitySummaryService(InMemoryQualityRepository(quality), scope),
        EquipmentSummaryService(InMemoryEquipmentRepository(equipment), scope),
    )


def demo_service() -> OperationalAnalysisService:
    return make_service(production_demo_records(), quality_demo_records(), equipment_demo_records())


def issue_codes(analysis: OperationalAnalysis) -> tuple[str, ...]:
    # 这项断言检查业务输出，不把消息的中文措辞作为稳定接口。
    return tuple(issue.code for issue in analysis.issues)


@pytest.mark.asyncio
async def test_demo_line_a_combines_sources_and_reports_three_thresholds() -> None:
    analysis = await demo_service().analyze(PRODUCTION_DATE, "A")

    assert analysis.has_data
    assert analysis.production is not None
    assert analysis.production.planned_quantity == 180
    assert analysis.production.produced_quantity == 170
    assert analysis.production.good_quantity == 161
    assert analysis.production.attainment_percent == Decimal("94.44")
    assert analysis.quality is not None
    assert analysis.quality.inspected_quantity == 170
    assert analysis.quality.first_pass_good_quantity == 161
    assert analysis.quality.defect_quantity == 9
    assert analysis.quality.first_pass_yield_percent == Decimal("94.71")
    assert analysis.equipment is not None
    assert analysis.equipment.scheduled_minutes == 960
    assert analysis.equipment.downtime_minutes == 30
    assert analysis.equipment.availability_percent == Decimal("96.88")
    assert issue_codes(analysis) == (
        "PRODUCTION_ATTAINMENT_LOW",
        "QUALITY_YIELD_LOW",
        "EQUIPMENT_AVAILABILITY_LOW",
    )


@pytest.mark.asyncio
async def test_date_and_line_filter_prevent_other_records_from_affecting_analysis() -> None:
    service = demo_service()
    line_b = await service.analyze(PRODUCTION_DATE, " B ")
    assert line_b.production is not None
    assert line_b.production.produced_quantity == 100
    assert line_b.quality is not None
    assert line_b.quality.first_pass_yield_percent == Decimal("95.00")
    assert line_b.equipment is not None
    assert line_b.equipment.availability_percent == Decimal("93.75")
    assert issue_codes(line_b) == (
        "PRODUCTION_ATTAINMENT_LOW",
        "EQUIPMENT_AVAILABILITY_LOW",
    )

    previous_day = await service.analyze(date(2026, 11, 30), "A")
    assert previous_day.production is not None
    assert previous_day.production.produced_quantity == 96
    assert previous_day.quality is not None
    assert previous_day.quality.inspected_quantity == 96
    assert previous_day.equipment is not None
    assert previous_day.equipment.downtime_minutes == 5


@pytest.mark.asyncio
async def test_rates_equal_to_thresholds_do_not_create_alerts() -> None:
    production = ProductionRecord(PRODUCTION_DATE, "T", "day", 400, 380, 361, 3)
    quality = QualityInspectionRecord(
        PRODUCTION_DATE, "T", "day", 380, 361, (DefectCount("外观", 19),)
    )
    equipment = EquipmentRecord(PRODUCTION_DATE, "T", "E-T", "day", 100, 3, 1)

    analysis = await make_service((production,), (quality,), (equipment,)).analyze(
        PRODUCTION_DATE, "T"
    )

    assert analysis.production is not None
    assert analysis.production.attainment_percent == Decimal("95.00")
    assert analysis.quality is not None
    assert analysis.quality.first_pass_yield_percent == Decimal("95.00")
    assert analysis.equipment is not None
    assert analysis.equipment.availability_percent == Decimal("97.00")
    assert analysis.issues == ()


@pytest.mark.asyncio
async def test_all_sources_absent_is_distinct_from_present_zero_denominators() -> None:
    absent = await demo_service().analyze(date(2026, 12, 2), "A")
    assert not absent.has_data
    assert absent.production is None
    assert absent.quality is None
    assert absent.equipment is None
    assert issue_codes(absent) == (
        "PRODUCTION_DATA_MISSING",
        "QUALITY_DATA_MISSING",
        "EQUIPMENT_DATA_MISSING",
    )

    zero = await make_service(
        (ProductionRecord(PRODUCTION_DATE, "Z", "day", 0, 0, 0, 0),),
        (QualityInspectionRecord(PRODUCTION_DATE, "Z", "day", 0, 0, ()),),
        (EquipmentRecord(PRODUCTION_DATE, "Z", "E-Z", "day", 0, 0, 0),),
    ).analyze(PRODUCTION_DATE, "Z")
    assert zero.has_data
    assert zero.production is not None
    assert zero.production.attainment_percent is None
    assert zero.quality is not None
    assert zero.quality.first_pass_yield_percent is None
    assert zero.equipment is not None
    assert zero.equipment.availability_percent is None
    assert zero.issues == ()


@pytest.mark.asyncio
async def test_missing_source_is_reported_without_a_fabricated_low_rate() -> None:
    analysis = await make_service(
        (ProductionRecord(PRODUCTION_DATE, "P", "day", 20, 20, 20, 0),),
        equipment=(EquipmentRecord(PRODUCTION_DATE, "P", "E-P", "day", 100, 0, 0),),
    ).analyze(PRODUCTION_DATE, "P")

    assert analysis.has_data
    assert analysis.quality is None
    assert issue_codes(analysis) == ("QUALITY_DATA_MISSING",)
    assert analysis.issues[0].category == "data_gap"


@pytest.mark.asyncio
async def test_quality_and_production_quantity_mismatch_is_a_consistency_issue() -> None:
    analysis = await make_service(
        (ProductionRecord(PRODUCTION_DATE, "X", "day", 100, 100, 99, 0),),
        (QualityInspectionRecord(PRODUCTION_DATE, "X", "day", 100, 100, ()),),
        (EquipmentRecord(PRODUCTION_DATE, "X", "E-X", "day", 100, 0, 0),),
    ).analyze(PRODUCTION_DATE, "X")

    assert issue_codes(analysis) == ("QUALITY_PRODUCTION_MISMATCH",)
    assert analysis.issues[0].category == "consistency"


@pytest.mark.parametrize(
    ("production_date", "line_id"),
    [("2026-12-01", "A"), (PRODUCTION_DATE, " "), (PRODUCTION_DATE, True)],
)
@pytest.mark.asyncio
async def test_direct_service_rejects_invalid_scope(
    production_date: object, line_id: object
) -> None:
    with pytest.raises(ValueError):
        await demo_service().analyze(production_date, line_id)  # type: ignore[arg-type]
