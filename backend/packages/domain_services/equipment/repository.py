"""设备记录读取端口和固定数据仓库。"""

from collections.abc import Iterable
from typing import Protocol

from domain_services.equipment.models import EquipmentRecord
from domain_services.manufacturing.access import AuthorizedManufacturingQuery
from domain_services.manufacturing.source import ManufacturingRecordBatch, demo_source_evidence


class EquipmentRepository(Protocol):
    """业务服务只依赖筛选契约，未来可接独立设备数据源。"""

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[EquipmentRecord]: ...


class InMemoryEquipmentRepository:
    """复制一份不可变记录快照，按日期与可选产线只读筛选。"""

    def __init__(self, records: Iterable[EquipmentRecord]) -> None:
        self._records = tuple(records)

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[EquipmentRecord]:
        if not isinstance(query, AuthorizedManufacturingQuery):
            raise TypeError("query must be authorized before reading equipment records")
        records = tuple(
            record
            for record in self._records
            if record.tenant_id == query.tenant_id
            and record.production_date == query.production_date
            and (record.factory_id, record.line_id) in query.allowed_pairs
        )
        return ManufacturingRecordBatch(
            records,
            (demo_source_evidence("equipment", len(records)),),
        )
