"""独立 MES / ERP 测试进程；没有写接口，也不代表真实工厂系统。"""

import hmac
import os
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Annotated

from domain_services.equipment.demo_data import demo_records as equipment_demo_records
from domain_services.production.demo_data import demo_records as production_demo_records
from domain_services.quality.demo_data import demo_records as quality_demo_records
from fastapi import Depends, FastAPI, Header, HTTPException, Query

_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_GENERATED_AT = datetime(2026, 12, 2, tzinfo=UTC)


def _authorized(api_key: str) -> Callable[[Annotated[str | None, Header()]], None]:
    def verify(authorization: Annotated[str | None, Header()] = None) -> None:
        expected = f"Bearer {api_key}"
        if authorization is None or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="Invalid test source credential")

    return verify


def _pairs(scope: list[str]) -> frozenset[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for value in scope:
        parts = value.split(":", 1)
        if len(parts) != 2 or not all(_CODE.fullmatch(part) for part in parts):
            raise HTTPException(status_code=422, detail="Invalid manufacturing scope")
        pairs.add((parts[0], parts[1]))
    if not pairs or len(pairs) != len(scope):
        raise HTTPException(status_code=422, detail="Manufacturing scope must be unique")
    return frozenset(pairs)


def _envelope(dataset: str, items: list[dict[str, object]]) -> dict[str, object]:
    return {
        "snapshotId": f"test-{dataset}-2026-v1",
        "generatedAt": _GENERATED_AT.isoformat().replace("+00:00", "Z"),
        "items": items,
    }


def create_app(api_key: str | None = None) -> FastAPI:
    # 没有配置时使用不可猜测的禁用占位，不提供匿名测试数据。
    configured_key = api_key or os.getenv("MANUFACTURING_TEST_SOURCE_API_KEY") or "__disabled__"
    app = FastAPI(title="ForgeAgent Manufacturing Test Source", version="0.1.0")
    require_source_auth = _authorized(configured_key)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy", "kind": "local-test-source"}

    @app.get("/erp/v1/production-plans", dependencies=[Depends(require_source_auth)])
    async def production_plans(
        tenant_id: Annotated[str, Query(min_length=1, max_length=200)],
        production_date: date,
        scope: Annotated[list[str], Query(min_length=1, max_length=20)],
    ) -> dict[str, object]:
        allowed = _pairs(scope)
        items = [
            {
                "tenantId": tenant_id,
                "factoryCode": item.factory_id,
                "lineCode": item.line_id,
                "productionDate": item.production_date.isoformat(),
                "shiftCode": item.shift_id,
                "plannedQuantity": item.planned_quantity,
            }
            for item in production_demo_records(tenant_id)
            if item.production_date == production_date
            and (item.factory_id, item.line_id) in allowed
        ]
        return _envelope("erp-production-plans", items)

    @app.get("/mes/v1/production-actuals", dependencies=[Depends(require_source_auth)])
    async def production_actuals(
        tenant_id: Annotated[str, Query(min_length=1, max_length=200)],
        production_date: date,
        scope: Annotated[list[str], Query(min_length=1, max_length=20)],
    ) -> dict[str, object]:
        allowed = _pairs(scope)
        items = [
            {
                "tenantId": tenant_id,
                "factoryCode": item.factory_id,
                "lineCode": item.line_id,
                "productionDate": item.production_date.isoformat(),
                "shiftCode": item.shift_id,
                "producedQuantity": item.produced_quantity,
                "goodQuantity": item.good_quantity,
                "downtimeMinutes": item.downtime_minutes,
            }
            for item in production_demo_records(tenant_id)
            if item.production_date == production_date
            and (item.factory_id, item.line_id) in allowed
        ]
        return _envelope("mes-production-actuals", items)

    @app.get("/mes/v1/quality-inspections", dependencies=[Depends(require_source_auth)])
    async def quality_inspections(
        tenant_id: Annotated[str, Query(min_length=1, max_length=200)],
        production_date: date,
        scope: Annotated[list[str], Query(min_length=1, max_length=20)],
    ) -> dict[str, object]:
        allowed = _pairs(scope)
        items = [
            {
                "tenantId": tenant_id,
                "factoryCode": item.factory_id,
                "lineCode": item.line_id,
                "productionDate": item.production_date.isoformat(),
                "shiftCode": item.shift_id,
                "inspectedQuantity": item.inspected_quantity,
                "firstPassGoodQuantity": item.first_pass_good_quantity,
                "defects": [
                    {"reason": defect.reason, "quantity": defect.quantity}
                    for defect in item.defect_counts
                ],
            }
            for item in quality_demo_records(tenant_id)
            if item.production_date == production_date
            and (item.factory_id, item.line_id) in allowed
        ]
        return _envelope("mes-quality-inspections", items)

    @app.get("/mes/v1/equipment-statuses", dependencies=[Depends(require_source_auth)])
    async def equipment_statuses(
        tenant_id: Annotated[str, Query(min_length=1, max_length=200)],
        production_date: date,
        scope: Annotated[list[str], Query(min_length=1, max_length=20)],
    ) -> dict[str, object]:
        allowed = _pairs(scope)
        items = [
            {
                "tenantId": tenant_id,
                "factoryCode": item.factory_id,
                "lineCode": item.line_id,
                "productionDate": item.production_date.isoformat(),
                "shiftCode": item.shift_id,
                "equipmentCode": item.equipment_id,
                "scheduledMinutes": item.scheduled_minutes,
                "downtimeMinutes": item.downtime_minutes,
                "incidentCount": item.incident_count,
            }
            for item in equipment_demo_records(tenant_id)
            if item.production_date == production_date
            and (item.factory_id, item.line_id) in allowed
        ]
        return _envelope("mes-equipment-statuses", items)

    return app


app = create_app()
