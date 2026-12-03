"""质量记录读取端口与固定样本内存仓库。"""

from collections.abc import Iterable
from typing import Protocol

from domain_services.manufacturing.access import AuthorizedManufacturingQuery
from domain_services.manufacturing.source import ManufacturingRecordBatch, demo_source_evidence
from domain_services.quality.models import QualityInspectionRecord


class QualityRepository(Protocol):
    """允许替换数据来源，而不改变质量计算。"""

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[QualityInspectionRecord]: ...


class InMemoryQualityRepository:
    """保存只读快照，并按日期及可选产线过滤。"""

    def __init__(self, records: Iterable[QualityInspectionRecord]) -> None:
        self._records = tuple(records)

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[QualityInspectionRecord]:
        if not isinstance(query, AuthorizedManufacturingQuery):
            raise TypeError("query must be authorized before reading quality records")
        records = tuple(
            record
            for record in self._records
            if record.tenant_id == query.tenant_id
            and record.production_date == query.production_date
            and (record.factory_id, record.line_id) in query.allowed_pairs
        )
        return ManufacturingRecordBatch(
            records,
            (demo_source_evidence("quality", len(records)),),
        )
