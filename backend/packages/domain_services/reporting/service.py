"""生产日报应用服务：组合只读生产查询和确定性 KPI 汇总。"""

from dataclasses import dataclass
from datetime import date

from domain_services.manufacturing.access import (
    AuthorizedManufacturingQuery,
    ManufacturingDataScope,
)
from domain_services.manufacturing.source import ManufacturingSourceEvidence
from domain_services.production.repository import ProductionRepository
from domain_services.reporting.kpi import DailyKpis, calculate_daily_kpis


class DailyReportService:
    """依赖生产查询端口，未来可替换内存仓库为数据库或 MES 适配器。"""

    def __init__(
        self, repository: ProductionRepository, data_scope: ManufacturingDataScope
    ) -> None:
        self.repository = repository
        self.data_scope = data_scope

    def authorize(
        self, production_date: date, line_id: str | None = None
    ) -> AuthorizedManufacturingQuery:
        return self.data_scope.authorize(production_date, line_id)

    async def query(self, production_date: date, line_id: str | None = None) -> "DailyReportResult":
        """查询指定生产日和可选产线，再计算日报指标。"""

        authorized = self.authorize(production_date, line_id)
        batch = await self.repository.list_records(authorized)
        return DailyReportResult(
            authorized=authorized,
            kpis=calculate_daily_kpis(batch.records),
            sources=batch.sources,
        )

    async def summarize(
        self, production_date: date, line_id: str | None = None
    ) -> DailyKpis | None:
        """兼容调用方只关心 KPI 的场景；来源证据由 query 返回。"""

        return (await self.query(production_date, line_id)).kpis


@dataclass(frozen=True, slots=True)
class DailyReportResult:
    """日报计算结果及其授权范围、外部来源证据。"""

    authorized: AuthorizedManufacturingQuery
    kpis: DailyKpis | None
    sources: tuple[ManufacturingSourceEvidence, ...]
