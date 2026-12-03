"""将已保存的生产分析快照制作成可下载的模拟 Excel 报告。"""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import BaseModel, ConfigDict, Field, model_validator

_PERCENT_FORMAT = "0.00%"
_INTEGER_FORMAT = "#,##0"
_DATE_FORMAT = "yyyy-mm-dd"
_TEXT_FONT = "PingFang SC"
_TITLE_FILL = PatternFill("solid", fgColor="173431")
_SECTION_FILL = PatternFill("solid", fgColor="DDEEE6")
_HEADER_FILL = PatternFill("solid", fgColor="EDF4F0")
_BORDER = Border(bottom=Side(style="hair", color="DCE7DF"))


class _SnapshotModel(BaseModel):
    """拒绝不认识的历史字段，避免损坏的 Step 生成看似正常的报表。"""

    model_config = ConfigDict(extra="forbid")


class ProductionReportMetrics(_SnapshotModel):
    planned_quantity: int = Field(ge=0, strict=True)
    produced_quantity: int = Field(ge=0, strict=True)
    good_quantity: int = Field(ge=0, strict=True)
    downtime_minutes: int = Field(ge=0, strict=True)
    attainment_percent: Decimal | None = Field(ge=0, allow_inf_nan=False)
    first_pass_yield_percent: Decimal | None = Field(ge=0, le=100, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_quantities(self) -> "ProductionReportMetrics":
        if self.good_quantity > self.produced_quantity:
            raise ValueError("good_quantity cannot exceed produced_quantity")
        return self


class DefectReportCount(_SnapshotModel):
    reason: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0, strict=True)


class QualityReportMetrics(_SnapshotModel):
    inspected_quantity: int = Field(ge=0, strict=True)
    first_pass_good_quantity: int = Field(ge=0, strict=True)
    defect_quantity: int = Field(ge=0, strict=True)
    first_pass_yield_percent: Decimal | None = Field(ge=0, le=100, allow_inf_nan=False)
    defect_counts: list[DefectReportCount]

    @model_validator(mode="after")
    def check_quantities(self) -> "QualityReportMetrics":
        if self.first_pass_good_quantity + self.defect_quantity != self.inspected_quantity:
            raise ValueError("quality quantities do not reconcile")
        if sum(item.quantity for item in self.defect_counts) != self.defect_quantity:
            raise ValueError("defect counts do not reconcile")
        return self


class EquipmentReportBreakdown(_SnapshotModel):
    line_id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    equipment_id: str = Field(min_length=1, max_length=100)
    scheduled_minutes: int = Field(ge=0, strict=True)
    downtime_minutes: int = Field(ge=0, strict=True)
    incident_count: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def check_minutes(self) -> "EquipmentReportBreakdown":
        if self.downtime_minutes > self.scheduled_minutes:
            raise ValueError("equipment downtime cannot exceed scheduled minutes")
        return self


class EquipmentReportMetrics(_SnapshotModel):
    scheduled_minutes: int = Field(ge=0, strict=True)
    downtime_minutes: int = Field(ge=0, strict=True)
    incident_count: int = Field(ge=0, strict=True)
    availability_percent: Decimal | None = Field(ge=0, le=100, allow_inf_nan=False)
    by_equipment: list[EquipmentReportBreakdown]

    @model_validator(mode="after")
    def check_totals(self) -> "EquipmentReportMetrics":
        if self.downtime_minutes > self.scheduled_minutes:
            raise ValueError("equipment downtime cannot exceed scheduled minutes")
        if sum(item.scheduled_minutes for item in self.by_equipment) != self.scheduled_minutes:
            raise ValueError("equipment scheduled minutes do not reconcile")
        if sum(item.downtime_minutes for item in self.by_equipment) != self.downtime_minutes:
            raise ValueError("equipment downtime minutes do not reconcile")
        if sum(item.incident_count for item in self.by_equipment) != self.incident_count:
            raise ValueError("equipment incident counts do not reconcile")
        return self


class ReportIssue(_SnapshotModel):
    code: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=32)
    message: str = Field(min_length=1, max_length=1000)


class ManufacturingScopeSnapshot(_SnapshotModel):
    """生成报告时保留 Tool 实际查询过的工厂和产线；旧快照可为空。"""

    factory_ids: list[str]
    line_ids: list[str]


class ManufacturingSourceSnapshot(_SnapshotModel):
    """只接受 Tool 已保存的来源元数据，下载时不重新查询外部系统。"""

    system: str = Field(min_length=1, max_length=200)
    dataset: str = Field(min_length=1, max_length=200)
    snapshot_id: str = Field(min_length=1, max_length=200)
    generated_at: datetime
    record_count: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def require_timezone(self) -> "ManufacturingSourceSnapshot":
        if self.generated_at.tzinfo is None:
            raise ValueError("source generated_at must be timezone-aware")
        return self


class AnalysisReportSnapshot(_SnapshotModel):
    """从 Tool Step 的 JSONB 解码；报表不重新查询或计算制造业务数据。"""

    date: date
    line_id: str | None = Field(
        default=None, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$"
    )
    data_scope: ManufacturingScopeSnapshot | None = None
    data_sources: list[ManufacturingSourceSnapshot] = Field(default_factory=list, max_length=20)
    found: bool = Field(strict=True)
    production: ProductionReportMetrics | None
    quality: QualityReportMetrics | None
    equipment: EquipmentReportMetrics | None
    issues: list[ReportIssue]

    @model_validator(mode="after")
    def check_found(self) -> "AnalysisReportSnapshot":
        has_source = any(
            source is not None for source in (self.production, self.quality, self.equipment)
        )
        if self.found != has_source:
            raise ValueError("found must match the presence of business data")
        source_keys = [(item.system, item.dataset, item.snapshot_id) for item in self.data_sources]
        if len(source_keys) != len(set(source_keys)):
            raise ValueError("data source evidence must be unique")
        return self


def _text(sheet: Worksheet, row: int, column: int, value: str) -> None:
    """显式写成字符串，防止历史文本以 `=` 开头时被 Excel 作为公式执行。"""

    cell = sheet.cell(row, column, value)
    cell.data_type = "s"
    cell.number_format = "@"
    cell.font = Font(name=_TEXT_FONT, size=10, color="243D35")
    cell.alignment = Alignment(vertical="center", wrap_text=True)


def _section(sheet: Worksheet, row: int, title: str) -> int:
    sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
    cell = sheet.cell(row, 1)
    _text(sheet, row, 1, title)
    for column in range(1, 6):
        sheet.cell(row, column).fill = _SECTION_FILL
    cell.font = Font(name=_TEXT_FONT, size=11, bold=True, color="173431")
    cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[row].height = 25
    return row + 1


def _metric(sheet: Worksheet, row: int, label: str, value: int | Decimal | None, unit: str) -> int:
    _text(sheet, row, 1, label)
    cell = sheet.cell(row, 2)
    if value is None:
        _text(sheet, row, 2, "无法计算")
    elif isinstance(value, Decimal):
        # Tool 快照保存的是 94.44 形式的百分数，Excel 数值必须是 0.9444。
        cell.value = float(value / 100)
        cell.number_format = _PERCENT_FORMAT
    else:
        cell.value = value
        cell.number_format = _INTEGER_FORMAT
    cell.alignment = Alignment(horizontal="right", vertical="center")
    _text(sheet, row, 3, unit)
    for column in range(1, 6):
        sheet.cell(row, column).border = _BORDER
    sheet.row_dimensions[row].height = 23
    return row + 1


def _missing(sheet: Worksheet, row: int) -> int:
    _text(sheet, row, 1, "数据状态")
    _text(sheet, row, 2, "无记录")
    sheet.row_dimensions[row].height = 23
    return row + 1


def _table_header(sheet: Worksheet, row: int, labels: Sequence[str]) -> int:
    for column, label in enumerate(labels, 1):
        _text(sheet, row, column, label)
        cell = sheet.cell(row, column)
        cell.font = Font(name=_TEXT_FONT, bold=True, color="29443B")
        cell.fill = _HEADER_FILL
    sheet.row_dimensions[row].height = 23
    return row + 1


def render_analysis_excel(
    snapshot: AnalysisReportSnapshot, run_id: str, *, approved: bool = False
) -> bytes:
    """用已保存快照即时生成工作簿；没有数据的 Run 不生成空白报告。"""

    if not snapshot.found:
        raise ValueError("Cannot render a report without business data")

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "生产分析"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A7"
    for column_letter, width in {"A": 37, "B": 24, "C": 22, "D": 22, "E": 24}.items():
        sheet.column_dimensions[column_letter].width = width

    sheet.merge_cells("A1:E1")
    _text(sheet, 1, 1, "ForgeAgent 生产运营分析报告")
    for column in range(1, 6):
        sheet.cell(1, column).fill = _TITLE_FILL
    sheet["A1"].font = Font(name=_TEXT_FONT, size=18, bold=True, color="FFFFFF")
    sheet["A1"].alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 38
    sheet.merge_cells("A2:E2")
    approval_label = "本地演示审批已通过" if approved else "未审批"
    source_label = (
        "本地 MES/ERP 测试系统"
        if any(item.system != "demo" for item in snapshot.data_sources)
        else "本地模拟数据"
    )
    _text(sheet, 2, 1, f"{source_label} · {approval_label} · 仅供学习")
    sheet["A2"].font = Font(name=_TEXT_FONT, size=10, color="7B4A2F")
    sheet.row_dimensions[2].height = 24

    _text(sheet, 4, 1, "生产日期")
    sheet["B4"] = snapshot.date
    sheet["B4"].number_format = _DATE_FORMAT
    _text(sheet, 4, 3, "产线范围")
    if snapshot.data_scope is not None:
        actual_lines = "、".join(snapshot.data_scope.line_ids)
        scope_label = f"{actual_lines} 产线" if actual_lines else "无授权产线"
    else:
        scope_label = f"{snapshot.line_id} 产线" if snapshot.line_id else "全部产线"
    _text(sheet, 4, 4, scope_label)
    _text(sheet, 5, 1, "Run ID")
    sheet.merge_cells("B5:E5")
    _text(sheet, 5, 2, run_id)

    row = _section(sheet, 7, "生产摘要")
    if snapshot.production is None:
        row = _missing(sheet, row)
    else:
        production = snapshot.production
        for label, value, unit in (
            ("计划产量", production.planned_quantity, "件"),
            ("实际产量", production.produced_quantity, "件"),
            ("一次合格产量", production.good_quantity, "件"),
            ("产线停机", production.downtime_minutes, "分钟"),
            ("产量达成率", production.attainment_percent, ""),
            ("生产一次合格率", production.first_pass_yield_percent, ""),
        ):
            row = _metric(sheet, row, label, value, unit)

    row = _section(sheet, row + 1, "质量摘要")
    if snapshot.quality is None:
        row = _missing(sheet, row)
    else:
        quality = snapshot.quality
        for label, value, unit in (
            ("检验数量", quality.inspected_quantity, "件"),
            ("一次合格数量", quality.first_pass_good_quantity, "件"),
            ("缺陷数量", quality.defect_quantity, "件"),
            ("质量一次合格率", quality.first_pass_yield_percent, ""),
        ):
            row = _metric(sheet, row, label, value, unit)

    row = _section(sheet, row + 1, "设备摘要")
    if snapshot.equipment is None:
        row = _missing(sheet, row)
    else:
        equipment = snapshot.equipment
        for label, value, unit in (
            ("设备计划运行", equipment.scheduled_minutes, "设备分钟"),
            ("设备停机", equipment.downtime_minutes, "设备分钟"),
            ("停机次数", equipment.incident_count, "次"),
            ("设备可用率", equipment.availability_percent, ""),
        ):
            row = _metric(sheet, row, label, value, unit)

    row = _section(sheet, row + 1, "异常与提示")
    if snapshot.issues:
        row = _table_header(sheet, row, ("规则代码", "类别", "提示", "", ""))
        for issue in snapshot.issues:
            _text(sheet, row, 1, issue.code)
            _text(sheet, row, 2, issue.category)
            sheet.merge_cells(start_row=row, start_column=3, end_row=row, end_column=5)
            _text(sheet, row, 3, issue.message)
            sheet.row_dimensions[row].height = 35
            row += 1
    else:
        _text(sheet, row, 1, "未触发演示阈值")
        row += 1

    row = _section(sheet, row + 1, "缺陷原因")
    if snapshot.quality is None or not snapshot.quality.defect_counts:
        _text(sheet, row, 1, "无缺陷原因记录")
        row += 1
    else:
        row = _table_header(sheet, row, ("原因", "数量（件）", "", "", ""))
        for defect in snapshot.quality.defect_counts:
            _text(sheet, row, 1, defect.reason)
            sheet.cell(row, 2, defect.quantity).number_format = _INTEGER_FORMAT
            row += 1

    row = _section(sheet, row + 1, "设备明细")
    if snapshot.equipment is None or not snapshot.equipment.by_equipment:
        _text(sheet, row, 1, "无设备明细记录")
        row += 1
    else:
        row = _table_header(
            sheet, row, ("产线", "设备", "计划运行（分钟）", "停机（分钟）", "停机次数")
        )
        for item in snapshot.equipment.by_equipment:
            _text(sheet, row, 1, item.line_id)
            _text(sheet, row, 2, item.equipment_id)
            for column, value in (
                (3, item.scheduled_minutes),
                (4, item.downtime_minutes),
                (5, item.incident_count),
            ):
                sheet.cell(row, column, value).number_format = _INTEGER_FORMAT
            row += 1

    row = _section(sheet, row + 1, "数据来源")
    if not snapshot.data_sources:
        _text(sheet, row, 1, "历史快照未记录来源")
        row += 1
    else:
        row = _table_header(sheet, row, ("系统 / 数据集", "快照标识", "生成时间", "记录数", ""))
        for source in snapshot.data_sources:
            _text(sheet, row, 1, f"{source.system} / {source.dataset}")
            _text(sheet, row, 2, source.snapshot_id)
            _text(sheet, row, 3, source.generated_at.isoformat())
            sheet.cell(row, 4, source.record_count).number_format = _INTEGER_FORMAT
            row += 1

    sheet.print_options.horizontalCentered = True
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.orientation = "landscape"
    sheet.print_area = f"A1:E{row - 1}"

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
