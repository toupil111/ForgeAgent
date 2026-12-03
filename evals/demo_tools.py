"""评估脚本共用的只读制造演示工具装配。"""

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
    ProductionDailyKpisTool,
)
from harness_core.adapters.demo import EchoTool
from harness_core.tools.registry import Registry


def demo_registry() -> Registry:
    """与 Worker 使用同类 Tool 和固定样本；不连接真实制造系统。"""
    tools = Registry()
    tools.register(EchoTool())
    scope = demo_manufacturing_scope()
    production = DailyReportService(
        InMemoryProductionRepository(production_demo_records()), scope
    )
    tools.register(ProductionDailyKpisTool(production))
    quality = QualitySummaryService(
        InMemoryQualityRepository(quality_demo_records()), scope
    )
    equipment = EquipmentSummaryService(
        InMemoryEquipmentRepository(equipment_demo_records()), scope
    )
    analysis = OperationalAnalysisService(production, quality, equipment)
    tools.register(ManufacturingDailyAnalysisTool(analysis))
    return tools
