"""验证分析 Tool 的历史结果能生成可读、可追踪且类型正确的 Excel 报告。"""

import asyncio
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from zipfile import is_zipfile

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
from domain_services.reporting.excel_report import AnalysisReportSnapshot, render_analysis_excel
from domain_services.reporting.service import DailyReportService
from forgeagent_worker.manufacturing_demo import (
    ManufacturingDailyAnalysisTool,
    ProductionDailyKpisArguments,
)
from openpyxl import load_workbook
from pydantic import ValidationError

RUN_ID = "01010101-0202-0303-0404-050505050505"


def tool_result(production_date: date = date(2026, 12, 1)) -> dict[str, object]:
    """调用真实只读 Tool，测试报表与执行期已保存的结果协议一致。"""

    scope = demo_manufacturing_scope()
    production = DailyReportService(InMemoryProductionRepository(production_demo_records()), scope)
    quality = QualitySummaryService(InMemoryQualityRepository(quality_demo_records()), scope)
    equipment = EquipmentSummaryService(
        InMemoryEquipmentRepository(equipment_demo_records()), scope
    )
    service = OperationalAnalysisService(production, quality, equipment)
    tool = ManufacturingDailyAnalysisTool(service)
    arguments = ProductionDailyKpisArguments(production_date=production_date, line_id="A")
    return dict(asyncio.run(tool.execute(arguments)))


def workbook_from_result(result: dict[str, object]):  # type: ignore[no-untyped-def]
    snapshot = AnalysisReportSnapshot.model_validate(result)
    content = render_analysis_excel(snapshot, RUN_ID)
    assert is_zipfile(BytesIO(content))
    return load_workbook(BytesIO(content), data_only=False)


def cell_by_label(sheet, label: str, value_column: int = 2):  # type: ignore[no-untyped-def]
    for row in sheet.iter_rows():
        if row[0].value == label:
            return row[value_column - 1]
    raise AssertionError(f"Label missing from report: {label}")


def test_excel_uses_saved_analysis_values_and_typed_cells() -> None:
    workbook = workbook_from_result(tool_result())
    sheet = workbook.active
    assert sheet is not None

    assert workbook.sheetnames == ["生产分析"]
    assert sheet["A1"].value == "ForgeAgent 生产运营分析报告"
    assert "模拟数据" in sheet["A2"].value
    assert "未审批" in sheet["A2"].value
    assert isinstance(sheet["B4"].value, datetime)
    assert sheet["B4"].value.date() == date(2026, 12, 1)
    assert sheet["D4"].value == "A 产线"
    assert sheet["B5"].value == RUN_ID

    assert cell_by_label(sheet, "计划产量").value == 180
    assert cell_by_label(sheet, "实际产量").value == 170
    assert cell_by_label(sheet, "一次合格产量").value == 161
    assert cell_by_label(sheet, "检验数量").value == 170
    assert cell_by_label(sheet, "缺陷数量").value == 9
    assert cell_by_label(sheet, "设备计划运行").value == 960
    assert cell_by_label(sheet, "设备停机").value == 30
    assert cell_by_label(sheet, "停机次数").value == 2
    assert cell_by_label(sheet, "设备可用率").value == pytest.approx(0.9688)
    assert cell_by_label(sheet, "设备可用率").number_format == "0.00%"
    assert cell_by_label(sheet, "产量达成率").value == pytest.approx(0.9444)
    assert cell_by_label(sheet, "质量一次合格率").value == pytest.approx(0.9471)

    all_values = [cell.value for row in sheet.iter_rows() for cell in row]
    assert "外观划伤" in all_values
    assert 5 in all_values
    assert "E-A" in all_values
    assert "demo / equipment" in all_values
    assert "demo-2026-v1" in all_values
    assert "产量达成率 94.44% 低于 95.00%" in all_values
    assert "质量一次合格率 94.71% 低于 95.00%" in all_values
    assert "设备可用率 96.88% 低于 97.00%" in all_values
    assert not any(cell.data_type == "f" for row in sheet.iter_rows() for cell in row)


def test_no_data_is_distinct_from_zero_and_cannot_generate_blank_report() -> None:
    missing = AnalysisReportSnapshot.model_validate(tool_result(date(2026, 12, 2)))
    assert missing.found is False
    with pytest.raises(ValueError, match="without business data"):
        render_analysis_excel(missing, RUN_ID)

    zero_result = tool_result()
    zero_result["production"] = {
        "planned_quantity": 0,
        "produced_quantity": 0,
        "good_quantity": 0,
        "downtime_minutes": 0,
        "attainment_percent": None,
        "first_pass_yield_percent": None,
    }
    zero_result["quality"] = None
    zero_result["equipment"] = None
    zero_result["issues"] = [
        {"code": "QUALITY_DATA_MISSING", "category": "data_gap", "message": "质量数据缺失"},
        {"code": "EQUIPMENT_DATA_MISSING", "category": "data_gap", "message": "设备数据缺失"},
    ]
    sheet = workbook_from_result(zero_result).active
    assert sheet is not None
    assert cell_by_label(sheet, "计划产量").value == 0
    assert cell_by_label(sheet, "产量达成率").value == "无法计算"
    assert cell_by_label(sheet, "生产一次合格率").value == "无法计算"
    assert [cell.value for row in sheet.iter_rows() for cell in row].count("无记录") == 2


@pytest.mark.parametrize(
    "invalid_change",
    [
        lambda result: result.update(found=False),
        lambda result: result.update(line_id="../escape"),
        lambda result: result.update(date="2026-99-99"),
        lambda result: result["quality"].update(defect_quantity=10),
        lambda result: result["equipment"].update(downtime_minutes=31),
        lambda result: result["production"].update(attainment_percent="NaN"),
        lambda result: result.pop("issues"),
    ],
)
def test_malformed_history_is_rejected(invalid_change) -> None:  # type: ignore[no-untyped-def]
    result = deepcopy(tool_result())
    invalid_change(result)
    with pytest.raises(ValidationError):
        AnalysisReportSnapshot.model_validate(result)


def test_dynamic_text_is_stored_as_strings_not_excel_formulas() -> None:
    result = tool_result()
    result["issues"] = [
        {
            "code": "=1+1",
            "category": "threshold",
            "message": '=HYPERLINK("https://example.invalid", "open")',
        }
    ]
    assert isinstance(result["quality"], dict)
    result["quality"]["defect_counts"][0]["reason"] = "=2+2"
    assert isinstance(result["equipment"], dict)
    result["equipment"]["by_equipment"][0]["equipment_id"] = "=3+3"

    sheet = workbook_from_result(result).active
    assert sheet is not None
    for value in ("=1+1", '=HYPERLINK("https://example.invalid", "open")', "=2+2", "=3+3"):
        matches = [cell for row in sheet.iter_rows() for cell in row if cell.value == value]
        assert len(matches) == 1
        assert matches[0].data_type == "s"
    assert not any(cell.data_type == "f" for row in sheet.iter_rows() for cell in row)


def test_percentage_is_a_number_not_a_preformatted_text() -> None:
    sheet = workbook_from_result(tool_result()).active
    assert sheet is not None
    rate = cell_by_label(sheet, "设备可用率")
    assert isinstance(rate.value, float)
    assert Decimal(str(rate.value)) == Decimal("0.9688")
    assert rate.number_format == "0.00%"


def test_external_source_evidence_is_rendered_from_saved_snapshot() -> None:
    result = tool_result()
    result["data_sources"] = [
        {
            "system": "mes",
            "dataset": "production_actuals",
            "snapshot_id": "mes-snapshot-42",
            "generated_at": "2026-12-02T08:30:00Z",
            "record_count": 2,
        }
    ]

    sheet = workbook_from_result(result).active

    assert sheet is not None
    assert "MES/ERP 测试系统" in sheet["A2"].value
    values = [cell.value for row in sheet.iter_rows() for cell in row]
    assert "mes / production_actuals" in values
    assert "mes-snapshot-42" in values
    assert 2 in values
