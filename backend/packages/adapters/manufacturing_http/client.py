"""把受控 MES / ERP HTTP 响应映射为制造领域记录。"""

from collections.abc import Sequence
from datetime import date
from typing import TypeVar
from urllib.parse import urlsplit

import httpx
from domain_services.equipment.models import EquipmentRecord
from domain_services.manufacturing.access import AuthorizedManufacturingQuery
from domain_services.manufacturing.source import (
    ManufacturingRecordBatch,
    ManufacturingSourceEvidence,
)
from domain_services.production.models import ProductionRecord
from domain_services.quality.models import DefectCount, QualityInspectionRecord
from pydantic import BaseModel, ValidationError

from adapters.manufacturing_http.contracts import (
    EquipmentStatusesEnvelope,
    ProductionActualsEnvelope,
    ProductionPlansEnvelope,
    QualityInspectionsEnvelope,
)

_EnvelopeT = TypeVar("_EnvelopeT", bound=BaseModel)
_RowT = TypeVar("_RowT", bound=BaseModel)
_MAX_RESPONSE_BYTES = 1_000_000


class ManufacturingSourceError(RuntimeError):
    """外部制造来源的受控基础异常；消息不包含远端正文或凭据。"""


class ManufacturingSourceUnavailable(ManufacturingSourceError):
    """连接、超时或远端 5xx，当前无法安全读取。"""


class ManufacturingSourceAuthenticationError(ManufacturingSourceError):
    """Worker 凭据被测试来源拒绝。"""


class ManufacturingSourceRejectedError(ManufacturingSourceError):
    """远端拒绝了已构造的只读查询。"""


class ManufacturingSourceContractError(ManufacturingSourceError):
    """响应结构、值或授权范围不符合固定合同。"""


class ManufacturingSourceReconciliationError(ManufacturingSourceError):
    """ERP 与 MES 记录无法按业务键一一对账。"""


def _base_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Manufacturing source base URL is invalid")
    return value.rstrip("/") + "/"


def _params(query: AuthorizedManufacturingQuery) -> httpx.QueryParams:
    params: list[tuple[str, str | int | float | bool | None]] = [
        ("tenant_id", query.tenant_id),
        ("production_date", query.production_date.isoformat()),
    ]
    params.extend(
        ("scope", f"{factory_id}:{line_id}") for factory_id, line_id in sorted(query.allowed_pairs)
    )
    return httpx.QueryParams(params)


def _check_scope(
    query: AuthorizedManufacturingQuery,
    *,
    tenant_id: str,
    production_date: date,
    factory_id: str,
    line_id: str,
) -> None:
    # 远端过滤不是授权边界；每一行在映射前重新核对。
    if (
        tenant_id != query.tenant_id
        or production_date != query.production_date
        or (factory_id, line_id) not in query.allowed_pairs
    ):
        raise ManufacturingSourceContractError("Manufacturing source returned an out-of-scope row")


def _unique(items: Sequence[_RowT], key_name: str) -> dict[tuple[object, ...], _RowT]:
    result: dict[tuple[object, ...], _RowT] = {}
    for item in items:
        key = (
            getattr(item, "tenant_id"),
            getattr(item, "factory_id"),
            getattr(item, "line_id"),
            getattr(item, "production_date"),
            getattr(item, "shift_id"),
        )
        if key in result:
            raise ManufacturingSourceReconciliationError(
                f"Manufacturing source has duplicate {key_name} keys"
            )
        result[key] = item
    return result


class HttpManufacturingSourceClient:
    """单个 Worker 使用的固定来源客户端；请求目标不能由 Run 或模型修改。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout_seconds: float = 3.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key:
            raise ValueError("Manufacturing source API key is required")
        if not 0.1 <= timeout_seconds <= 10.0:
            raise ValueError("Manufacturing source timeout must be between 0.1 and 10 seconds")
        self.base_url = _base_url(base_url)
        self._api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def _get(
        self,
        path: str,
        query: AuthorizedManufacturingQuery,
        model: type[_EnvelopeT],
    ) -> _EnvelopeT:
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                transport=self.transport,
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
                headers={"Authorization": f"Bearer {self._api_key}"},
            ) as client:
                response = await client.get(path, params=_params(query))
        except httpx.TimeoutException as exc:
            raise ManufacturingSourceUnavailable("Manufacturing source timed out") from exc
        except httpx.RequestError as exc:
            raise ManufacturingSourceUnavailable("Manufacturing source is unavailable") from exc
        if response.status_code in {401, 403}:
            raise ManufacturingSourceAuthenticationError(
                "Manufacturing source authentication failed"
            )
        if response.status_code >= 500:
            raise ManufacturingSourceUnavailable("Manufacturing source is unavailable")
        if response.status_code != 200:
            raise ManufacturingSourceRejectedError("Manufacturing source rejected the query")
        if len(response.content) > _MAX_RESPONSE_BYTES:
            raise ManufacturingSourceContractError("Manufacturing source response is too large")
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise ManufacturingSourceContractError(
                "Manufacturing source response does not match the contract"
            ) from exc

    async def production(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[ProductionRecord]:
        plans = await self._get("erp/v1/production-plans", query, ProductionPlansEnvelope)
        actuals = await self._get("mes/v1/production-actuals", query, ProductionActualsEnvelope)
        for plan_item in plans.items:
            _check_scope(
                query,
                tenant_id=plan_item.tenant_id,
                production_date=plan_item.production_date,
                factory_id=plan_item.factory_id,
                line_id=plan_item.line_id,
            )
        for actual_item in actuals.items:
            _check_scope(
                query,
                tenant_id=actual_item.tenant_id,
                production_date=actual_item.production_date,
                factory_id=actual_item.factory_id,
                line_id=actual_item.line_id,
            )
        plan_map = _unique(plans.items, "ERP plan")
        actual_map = _unique(actuals.items, "MES actual")
        if set(plan_map) != set(actual_map):
            raise ManufacturingSourceReconciliationError(
                "ERP plans and MES actuals do not have matching business keys"
            )
        records: list[ProductionRecord] = []
        for key in sorted(plan_map, key=lambda value: tuple(str(part) for part in value)):
            plan = plan_map[key]
            actual = actual_map[key]
            records.append(
                ProductionRecord(
                    production_date=actual.production_date,
                    line_id=actual.line_id,
                    shift_id=actual.shift_id,
                    planned_quantity=plan.planned_quantity,
                    produced_quantity=actual.produced_quantity,
                    good_quantity=actual.good_quantity,
                    downtime_minutes=actual.downtime_minutes,
                    tenant_id=actual.tenant_id,
                    factory_id=actual.factory_id,
                )
            )
        return ManufacturingRecordBatch(
            tuple(records),
            (
                ManufacturingSourceEvidence(
                    "erp",
                    "production_plans",
                    plans.snapshot_id,
                    plans.generated_at,
                    len(plans.items),
                ),
                ManufacturingSourceEvidence(
                    "mes",
                    "production_actuals",
                    actuals.snapshot_id,
                    actuals.generated_at,
                    len(actuals.items),
                ),
            ),
        )

    async def quality(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[QualityInspectionRecord]:
        envelope = await self._get("mes/v1/quality-inspections", query, QualityInspectionsEnvelope)
        records: list[QualityInspectionRecord] = []
        seen: set[tuple[object, ...]] = set()
        for item in envelope.items:
            _check_scope(
                query,
                tenant_id=item.tenant_id,
                production_date=item.production_date,
                factory_id=item.factory_id,
                line_id=item.line_id,
            )
            key = (
                item.tenant_id,
                item.factory_id,
                item.line_id,
                item.production_date,
                item.shift_id,
            )
            if key in seen:
                raise ManufacturingSourceContractError("MES quality response has duplicate keys")
            seen.add(key)
            try:
                records.append(
                    QualityInspectionRecord(
                        production_date=item.production_date,
                        line_id=item.line_id,
                        shift_id=item.shift_id,
                        inspected_quantity=item.inspected_quantity,
                        first_pass_good_quantity=item.first_pass_good_quantity,
                        defect_counts=tuple(
                            DefectCount(value.reason, value.quantity) for value in item.defects
                        ),
                        tenant_id=item.tenant_id,
                        factory_id=item.factory_id,
                    )
                )
            except ValueError as exc:
                raise ManufacturingSourceContractError(
                    "MES quality values violate the domain contract"
                ) from exc
        return ManufacturingRecordBatch(
            tuple(records),
            (
                ManufacturingSourceEvidence(
                    "mes",
                    "quality_inspections",
                    envelope.snapshot_id,
                    envelope.generated_at,
                    len(envelope.items),
                ),
            ),
        )

    async def equipment(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[EquipmentRecord]:
        envelope = await self._get("mes/v1/equipment-statuses", query, EquipmentStatusesEnvelope)
        records: list[EquipmentRecord] = []
        seen: set[tuple[object, ...]] = set()
        for item in envelope.items:
            _check_scope(
                query,
                tenant_id=item.tenant_id,
                production_date=item.production_date,
                factory_id=item.factory_id,
                line_id=item.line_id,
            )
            key = (
                item.tenant_id,
                item.factory_id,
                item.line_id,
                item.production_date,
                item.shift_id,
                item.equipment_id,
            )
            if key in seen:
                raise ManufacturingSourceContractError("MES equipment response has duplicate keys")
            seen.add(key)
            try:
                records.append(
                    EquipmentRecord(
                        production_date=item.production_date,
                        line_id=item.line_id,
                        equipment_id=item.equipment_id,
                        shift_id=item.shift_id,
                        scheduled_minutes=item.scheduled_minutes,
                        downtime_minutes=item.downtime_minutes,
                        incident_count=item.incident_count,
                        tenant_id=item.tenant_id,
                        factory_id=item.factory_id,
                    )
                )
            except ValueError as exc:
                raise ManufacturingSourceContractError(
                    "MES equipment values violate the domain contract"
                ) from exc
        return ManufacturingRecordBatch(
            tuple(records),
            (
                ManufacturingSourceEvidence(
                    "mes",
                    "equipment_statuses",
                    envelope.snapshot_id,
                    envelope.generated_at,
                    len(envelope.items),
                ),
            ),
        )


class HttpProductionRepository:
    def __init__(self, client: HttpManufacturingSourceClient) -> None:
        self.client = client

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[ProductionRecord]:
        return await self.client.production(query)


class HttpQualityRepository:
    def __init__(self, client: HttpManufacturingSourceClient) -> None:
        self.client = client

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[QualityInspectionRecord]:
        return await self.client.quality(query)


class HttpEquipmentRepository:
    def __init__(self, client: HttpManufacturingSourceClient) -> None:
        self.client = client

    async def list_records(
        self, query: AuthorizedManufacturingQuery
    ) -> ManufacturingRecordBatch[EquipmentRecord]:
        return await self.client.equipment(query)
