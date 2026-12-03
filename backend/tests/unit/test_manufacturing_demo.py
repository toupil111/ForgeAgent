"""验证演示日报命令经 Registry 调用只读业务服务，而非在模型中计算 KPI。"""

import json
from collections.abc import Mapping
from datetime import date

import pytest
from domain_services.manufacturing.access import demo_manufacturing_scope
from domain_services.production.demo_data import demo_records
from domain_services.production.models import ProductionRecord
from domain_services.production.repository import InMemoryProductionRepository
from domain_services.reporting.service import DailyReportService
from forgeagent_worker.manufacturing_demo import ManufacturingDemoModel, ProductionDailyKpisTool
from harness_core.application.ports import (
    ContextTurn,
    ConversationContext,
    FinalAnswer,
    ToolCall,
    ToolObservation,
)
from harness_core.tools.registry import Registry, ToolError


def registry_with_demo_data() -> Registry:
    registry = Registry()
    service = DailyReportService(
        InMemoryProductionRepository(demo_records()), demo_manufacturing_scope()
    )
    registry.register(ProductionDailyKpisTool(service))
    return registry


@pytest.mark.asyncio
async def test_daily_tool_returns_serializable_aggregated_kpis() -> None:
    result = await registry_with_demo_data().invoke(
        "production_daily_kpis", {"production_date": "2026-12-01", "line_id": "A"}
    )

    assert result["date"] == "2026-12-01"
    assert result["line_id"] == "A"
    assert result["found"] is True
    assert result["data_sources"] == [
        {
            "system": "demo",
            "dataset": "production",
            "snapshot_id": "demo-2026-v1",
            "generated_at": "2026-12-01T00:00:00Z",
            "record_count": 2,
        }
    ]
    assert result["metrics"] == {
        "planned_quantity": 180,
        "produced_quantity": 170,
        "good_quantity": 161,
        "downtime_minutes": 30,
        "attainment_percent": "94.44",
        "first_pass_yield_percent": "94.71",
    }
    # 工具结果还要写入 PostgreSQL JSONB，不能留下 Decimal/date 对象。
    json.dumps(result)


@pytest.mark.asyncio
async def test_daily_tool_distinguishes_no_data_from_zero_quantities() -> None:
    result = await registry_with_demo_data().invoke(
        "production_daily_kpis", {"production_date": date(2026, 12, 2), "line_id": "A"}
    )

    assert result["found"] is False
    assert result["metrics"] is None


@pytest.mark.asyncio
async def test_daily_tool_preserves_undefined_rates_for_zero_quantities() -> None:
    registry = Registry()
    zero = ProductionRecord(date(2026, 12, 1), "Z", "day", 0, 0, 0, 0)
    service = DailyReportService(
        InMemoryProductionRepository((zero,)), demo_manufacturing_scope(line_ids=("Z",))
    )
    registry.register(ProductionDailyKpisTool(service))

    result = await registry.invoke(
        "production_daily_kpis", {"production_date": "2026-12-01", "line_id": "Z"}
    )
    assert result["found"] is True
    metrics = result["metrics"]
    assert isinstance(metrics, Mapping)
    assert metrics["attainment_percent"] is None
    answer = await ManufacturingDemoModel().decide(
        "生产日报 2026-12-01 Z",
        [ToolObservation(name="production_daily_kpis", result=result)],
    )
    assert isinstance(answer, FinalAnswer)
    assert "无法计算" in answer.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments",
    [
        {"production_date": "2026-99-99", "line_id": "A"},
        {"production_date": "2026-12-01", "line_id": " "},
        {"production_date": "2026-12-01", "line_id": "A", "unexpected": True},
        {"line_id": "A"},
    ],
)
async def test_registry_rejects_invalid_daily_tool_arguments(arguments: dict[str, object]) -> None:
    with pytest.raises(ToolError, match="arguments"):
        await registry_with_demo_data().invoke("production_daily_kpis", arguments)


@pytest.mark.asyncio
async def test_explicit_daily_command_selects_tool_and_formats_observation() -> None:
    model = ManufacturingDemoModel()
    decision = await model.decide("生产日报 2026-12-01 A", [])

    assert isinstance(decision, ToolCall)
    assert decision.name == "production_daily_kpis"
    assert decision.arguments == {"production_date": "2026-12-01", "line_id": "A"}

    metrics = await registry_with_demo_data().invoke(decision.name, decision.arguments)
    answer = await model.decide(
        "生产日报 2026-12-01 A",
        [ToolObservation(name=decision.name, result=metrics)],
    )
    assert isinstance(answer, FinalAnswer)
    assert "2026-12-01" in answer.text
    assert "94.44" in answer.text
    assert "94.71" in answer.text


@pytest.mark.asyncio
async def test_daily_command_without_line_reports_missing_date() -> None:
    model = ManufacturingDemoModel()
    decision = await model.decide("生产日报 2026-12-02", [])
    assert isinstance(decision, ToolCall)
    assert decision.arguments == {"production_date": "2026-12-02", "line_id": None}

    metrics = await registry_with_demo_data().invoke(decision.name, decision.arguments)
    answer = await model.decide(
        "生产日报 2026-12-02",
        [ToolObservation(name=decision.name, result=metrics)],
    )
    assert isinstance(answer, FinalAnswer)
    assert "2026-12-02" in answer.text
    assert "没有生产记录" in answer.text


@pytest.mark.asyncio
async def test_other_text_keeps_echo_behavior() -> None:
    model = ManufacturingDemoModel()
    prompt = "请生成生产日报 2026-12-01 A"
    decision = await model.decide(prompt, [])

    assert isinstance(decision, ToolCall)
    assert decision.name == "echo"
    assert decision.arguments == {"text": prompt}

    answer = await model.decide(prompt, [ToolObservation(name="echo", result={"text": prompt})])
    assert isinstance(answer, FinalAnswer)
    assert answer.text == f"演示工具返回：{prompt}"


@pytest.mark.asyncio
async def test_exact_yesterday_followup_uses_last_completed_command_only() -> None:
    context = ConversationContext(
        session_id="session-1",
        turns=(
            ContextTurn(
                "session-1", "previous-run", 1, "completed", "生产日报 2026-12-01 A", "昨日结果"
            ),
        ),
        used_chars=31,
        omitted_turns=0,
    )
    model = ManufacturingDemoModel()
    decision = await model.decide("那昨天呢？", [], context=context)
    assert decision == ToolCall(
        "production_daily_kpis", {"production_date": "2026-11-30", "line_id": "A"}
    )

    # 同样文本若没有服务端选出的会话来源，仍是普通 echo，不暗示自由语言理解。
    independent = await model.decide("那昨天呢？", [])
    assert independent == ToolCall("echo", {"text": "那昨天呢？"})


@pytest.mark.asyncio
async def test_followup_does_not_skip_an_intervening_noncommand_turn() -> None:
    context = ConversationContext(
        session_id="session-1",
        turns=(
            ContextTurn("session-1", "one", 1, "completed", "生产分析 2026-12-01 A", "分析"),
            ContextTurn("session-1", "two", 2, "completed", "你好", "演示工具返回：你好"),
        ),
        used_chars=40,
        omitted_turns=0,
    )
    decision = await ManufacturingDemoModel().decide("那昨天呢？", [], context=context)
    assert decision == ToolCall("echo", {"text": "那昨天呢？"})


@pytest.mark.asyncio
async def test_yesterday_followup_at_minimum_date_falls_back_to_echo() -> None:
    context = ConversationContext(
        session_id="session-1",
        turns=(
            ContextTurn(
                "session-1", "minimum-day", 1, "completed", "生产日报 0001-01-01 A", "无记录"
            ),
        ),
        used_chars=30,
        omitted_turns=0,
    )
    decision = await ManufacturingDemoModel().decide("那昨天呢？", [], context=context)
    assert decision == ToolCall("echo", {"text": "那昨天呢？"})
