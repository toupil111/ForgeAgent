"""验证只读分析 Tool 的结构化结果及固定命令两轮执行。"""

import json
from collections.abc import Mapping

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
from forgeagent_worker.manufacturing_demo import (
    ManufacturingDailyAnalysisTool,
    ManufacturingDemoModel,
)
from harness_core.application.ports import FinalAnswer, ToolCall, ToolObservation
from harness_core.tools.registry import Registry, ToolError


def analysis_registry() -> Registry:
    """使用与 Worker 相同的三个模拟来源，隔离数据库和队列。"""

    scope = demo_manufacturing_scope()
    production = DailyReportService(InMemoryProductionRepository(production_demo_records()), scope)
    quality = QualitySummaryService(InMemoryQualityRepository(quality_demo_records()), scope)
    equipment = EquipmentSummaryService(
        InMemoryEquipmentRepository(equipment_demo_records()), scope
    )
    registry = Registry()
    registry.register(
        ManufacturingDailyAnalysisTool(OperationalAnalysisService(production, quality, equipment))
    )
    return registry


@pytest.mark.asyncio
async def test_analysis_tool_returns_json_serializable_three_source_summary() -> None:
    result = await analysis_registry().invoke(
        "manufacturing_daily_analysis", {"production_date": "2026-12-01", "line_id": "A"}
    )

    assert result["date"] == "2026-12-01"
    assert result["line_id"] == "A"
    assert result["found"] is True
    production = result["production"]
    quality = result["quality"]
    equipment = result["equipment"]
    assert isinstance(production, Mapping)
    assert isinstance(quality, Mapping)
    assert isinstance(equipment, Mapping)
    assert production["produced_quantity"] == 170
    assert production["good_quantity"] == 161
    assert production["attainment_percent"] == "94.44"
    assert quality["inspected_quantity"] == 170
    assert quality["defect_quantity"] == 9
    assert quality["first_pass_yield_percent"] == "94.71"
    assert quality["defect_counts"] == [
        {"reason": "外观划伤", "quantity": 5},
        {"reason": "尺寸偏差", "quantity": 4},
    ]
    assert equipment["scheduled_minutes"] == 960
    assert equipment["downtime_minutes"] == 30
    assert equipment["incident_count"] == 2
    assert equipment["availability_percent"] == "96.88"
    assert equipment["by_equipment"] == [
        {
            "line_id": "A",
            "equipment_id": "E-A",
            "scheduled_minutes": 960,
            "downtime_minutes": 30,
            "incident_count": 2,
        }
    ]
    issues = result["issues"]
    assert isinstance(issues, list)
    assert [issue["code"] for issue in issues] == [
        "PRODUCTION_ATTAINMENT_LOW",
        "QUALITY_YIELD_LOW",
        "EQUIPMENT_AVAILABILITY_LOW",
    ]
    # AgentLoop 会把工具结果存入 PostgreSQL JSONB；这里检查没有 date/Decimal 泄漏。
    json.dumps(result)


@pytest.mark.asyncio
async def test_analysis_tool_distinguishes_missing_date_from_zero_values() -> None:
    result = await analysis_registry().invoke(
        "manufacturing_daily_analysis", {"production_date": "2026-12-02", "line_id": "A"}
    )

    assert result["found"] is False
    assert result["production"] is None
    assert result["quality"] is None
    assert result["equipment"] is None
    assert [item["category"] for item in result["issues"]] == [
        "data_gap",
        "data_gap",
        "data_gap",
    ]
    answer = await ManufacturingDemoModel().decide(
        "生产分析 2026-12-02 A",
        [ToolObservation(name="manufacturing_daily_analysis", result=result)],
    )
    assert isinstance(answer, FinalAnswer)
    assert "没有生产、质量或设备记录" in answer.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments",
    [
        {"production_date": "2026-99-99", "line_id": "A"},
        {"production_date": "2026-12-01", "line_id": " "},
        {"production_date": "2026-12-01", "line_id": "A!"},
        {"production_date": "2026-12-01", "line_id": "A", "extra": "ignored?"},
        {"line_id": "A"},
    ],
)
async def test_registry_rejects_invalid_analysis_arguments(arguments: dict[str, object]) -> None:
    with pytest.raises(ToolError, match="arguments"):
        await analysis_registry().invoke("manufacturing_daily_analysis", arguments)


@pytest.mark.asyncio
async def test_explicit_analysis_command_selects_tool_and_formats_result() -> None:
    model = ManufacturingDemoModel()
    decision = await model.decide("生产分析 2026-12-01 A", [])
    assert isinstance(decision, ToolCall)
    assert decision.name == "manufacturing_daily_analysis"
    assert decision.arguments == {"production_date": "2026-12-01", "line_id": "A"}

    result = await analysis_registry().invoke(decision.name, decision.arguments)
    answer = await model.decide(
        "生产分析 2026-12-01 A",
        [ToolObservation(name=decision.name, result=result)],
    )
    assert isinstance(answer, FinalAnswer)
    for expected in ("实际 170", "一次合格 161", "缺陷 9", "96.88%", "低于 95.00%"):
        assert expected in answer.text
    assert "生产与质量汇总数量不一致" not in answer.text


@pytest.mark.asyncio
async def test_analysis_command_without_line_aggregates_all_lines() -> None:
    model = ManufacturingDemoModel()
    decision = await model.decide("生产分析 2026-12-01", [])
    assert isinstance(decision, ToolCall)
    assert decision.arguments == {"production_date": "2026-12-01", "line_id": None}

    result = await analysis_registry().invoke(decision.name, decision.arguments)
    production = result["production"]
    quality = result["quality"]
    equipment = result["equipment"]
    assert isinstance(production, Mapping)
    assert isinstance(quality, Mapping)
    assert isinstance(equipment, Mapping)
    assert production["produced_quantity"] == 270
    assert quality["inspected_quantity"] == 270
    assert equipment["scheduled_minutes"] == 1440


@pytest.mark.asyncio
async def test_unrecognized_analysis_phrase_keeps_echo_route() -> None:
    model = ManufacturingDemoModel()
    prompt = "请分析生产 2026-12-01 A"
    decision = await model.decide(prompt, [])
    assert isinstance(decision, ToolCall)
    assert decision.name == "echo"
