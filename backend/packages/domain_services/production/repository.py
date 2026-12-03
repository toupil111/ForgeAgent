"""生产记录读取端口与本地模拟仓库；后续可替换为 MES 或数据库适配器。"""

from collections.abc import Iterable
from typing import Protocol

from domain_services.manufacturing.access import AuthorizedManufacturingQuery
from domain_services.manufacturing.source import ManufacturingRecordBatch, demo_source_evidence
from domain_services.production.models import ProductionRecord


class ProductionRepository(Protocol):
    """业务服务只依赖查询契约，不依赖具体数据来源。"""

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[ProductionRecord]: ...


class InMemoryProductionRepository:
    """保存固定样本的快照，只提供按日期与产线过滤的读取能力。"""

    def __init__(self, records: Iterable[ProductionRecord]) -> None:
        self._records = tuple(records)

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[ProductionRecord]:
        if not isinstance(query, AuthorizedManufacturingQuery):
            raise TypeError("query must be authorized before reading production records")
        records = tuple(
            record
            for record in self._records
            if record.tenant_id == query.tenant_id
            and record.production_date == query.production_date
            and (record.factory_id, record.line_id) in query.allowed_pairs
        )
        return ManufacturingRecordBatch(
            records,
            (demo_source_evidence("production", len(records)),),
        )
