"""组合制造业务摘要并用确定性演示规则生成异常提示。"""

import asyncio
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from domain_services.equipment.service import EquipmentSummary, EquipmentSummaryService
from domain_services.manufacturing.source import (
    ManufacturingSourceEvidence,
    merge_source_evidence,
)
from domain_services.quality.service import QualitySummary, QualitySummaryService
from domain_services.reporting.kpi import DailyKpis
from domain_services.reporting.service import DailyReportService

_MIN_ATTAINMENT = Decimal("95.00")
_MIN_QUALITY_YIELD = Decimal("95.00")
_MIN_EQUIPMENT_AVAILABILITY = Decimal("97.00")


@dataclass(frozen=True, slots=True)
class AnalysisIssue:
    """可展示的规则命中；代码便于后续前端和评估稳定识别。"""

    code: str
    category: str
    message: str


@dataclass(frozen=True, slots=True)
class OperationalAnalysis:
    """保留各来源的缺失状态，避免用零值伪造完整分析。"""

    production: DailyKpis | None
    quality: QualitySummary | None
    equipment: EquipmentSummary | None
    issues: tuple[AnalysisIssue, ...]
    data_sources: tuple[ManufacturingSourceEvidence, ...] = ()

    @property
    def has_data(self) -> bool:
        return any(source is not None for source in (self.production, self.quality, self.equipment))


class OperationalAnalysisService:
    """只编排普通 Python 业务服务；不依赖模型、Tool 或 Agent Loop。"""

    def __init__(
        self,
        production: DailyReportService,
        quality: QualitySummaryService,
        equipment: EquipmentSummaryService,
    ) -> None:
        self.production = production
        self.quality = quality
        self.equipment = equipment

    async def analyze(
        self, production_date: date, line_id: str | None = None
    ) -> OperationalAnalysis:
        """按相同日期和产线查询，再依固定顺序生成异常与数据提示。"""

        if type(production_date) is not date:
            raise ValueError("production_date must be a date")
        if line_id is not None and (not isinstance(line_id, str) or not line_id.strip()):
            raise ValueError("line_id must be a non-empty string")
        normalized_line_id = line_id.strip() if line_id is not None else None

        production_result, quality_result, equipment_result = await asyncio.gather(
            self.production.query(production_date, normalized_line_id),
            self.quality.query(production_date, normalized_line_id),
            self.equipment.query(production_date, normalized_line_id),
        )
        production = production_result.kpis
        quality = quality_result.summary
        equipment = equipment_result.summary
        issues: list[AnalysisIssue] = []

        # 缺失来源是数据缺口；存在零产量的记录仍属于已查询到的数据。
        for source_name, source, label in (
            ("PRODUCTION", production, "生产"),
            ("QUALITY", quality, "质量"),
            ("EQUIPMENT", equipment, "设备"),
        ):
            if source is None:
                issues.append(
                    AnalysisIssue(f"{source_name}_DATA_MISSING", "data_gap", f"{label}数据缺失")
                )

        if production is not None and production.attainment_percent is not None:
            if production.attainment_percent < _MIN_ATTAINMENT:
                issues.append(
                    AnalysisIssue(
                        "PRODUCTION_ATTAINMENT_LOW",
                        "threshold",
                        f"产量达成率 {production.attainment_percent}% 低于 95.00%",
                    )
                )
        if quality is not None and quality.first_pass_yield_percent is not None:
            if quality.first_pass_yield_percent < _MIN_QUALITY_YIELD:
                issues.append(
                    AnalysisIssue(
                        "QUALITY_YIELD_LOW",
                        "threshold",
                        f"质量一次合格率 {quality.first_pass_yield_percent}% 低于 95.00%",
                    )
                )
        if equipment is not None and equipment.availability_percent is not None:
            if equipment.availability_percent < _MIN_EQUIPMENT_AVAILABILITY:
                issues.append(
                    AnalysisIssue(
                        "EQUIPMENT_AVAILABILITY_LOW",
                        "threshold",
                        f"设备可用率 {equipment.availability_percent}% 低于 97.00%",
                    )
                )

        # 本地样本按全检设计；真实场景需先确认抽样与返工口径才能启用此对账。
        if production is not None and quality is not None:
            if (
                production.produced_quantity != quality.inspected_quantity
                or production.good_quantity != quality.first_pass_good_quantity
            ):
                issues.append(
                    AnalysisIssue(
                        "QUALITY_PRODUCTION_MISMATCH",
                        "consistency",
                        "生产与质量汇总数量不一致，请核对检验范围",
                    )
                )

        return OperationalAnalysis(
            production,
            quality,
            equipment,
            tuple(issues),
            merge_source_evidence(
                production_result.sources,
                quality_result.sources,
                equipment_result.sources,
            ),
        )
