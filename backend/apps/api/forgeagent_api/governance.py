"""Tenant governance API for budgets, retention, audit export, and durable reports."""

import csv
import io
from hashlib import sha256
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from platform_services.files import LocalObjectStore
from platform_services.governance.repository import PostgresGovernanceStore
from platform_services.identity.models import Principal
from pydantic import BaseModel, ConfigDict, Field

from forgeagent_api.auth import current_principal, require_csrf, require_role

router = APIRouter(tags=["governance"])


class BudgetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly_token_limit: int | None = Field(default=None, gt=0)
    monthly_cost_microusd_limit: int | None = Field(default=None, gt=0)


class RetentionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audit_min_days: int = Field(ge=30, le=3650)
    report_retention_days: int = Field(ge=30, le=3650)
    legal_hold: bool


def _json_object(value: object) -> dict[str, object]:
    """Encode an API payload while preserving its object-shaped contract."""

    encoded = jsonable_encoder(value)
    if not isinstance(encoded, dict):
        raise TypeError("API payload must encode to a JSON object")
    return cast(dict[str, object], encoded)


def _store(request: Request) -> PostgresGovernanceStore:
    return request.app.state.governance_store  # type: ignore[no-any-return]


def _objects(request: Request) -> LocalObjectStore:
    return request.app.state.report_objects  # type: ignore[no-any-return]


@router.get("/governance/budget")
async def get_budget(
    request: Request, principal: Principal = Depends(require_role("admin"))
) -> dict[str, object]:
    return _json_object(await _store(request).get_budget(principal.tenant_id))


@router.put("/governance/budget")
async def put_budget(
    body: BudgetUpdate,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    result = await _store(request).set_budget(
        principal.tenant_id,
        principal.user_id,
        body.monthly_token_limit,
        body.monthly_cost_microusd_limit,
    )
    return _json_object(result)


@router.get("/governance/retention")
async def get_retention(
    request: Request, principal: Principal = Depends(require_role("admin"))
) -> dict[str, object]:
    return _json_object(await _store(request).get_retention(principal.tenant_id))


@router.put("/governance/retention")
async def put_retention(
    body: RetentionUpdate,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    result = await _store(request).set_retention(
        principal.tenant_id,
        principal.user_id,
        body.audit_min_days,
        body.report_retention_days,
        body.legal_hold,
    )
    return _json_object(result)


@router.get("/governance/audit")
async def get_audit(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    before_id: int | None = Query(default=None, gt=0),
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    page = await _store(request).list_audit(principal.tenant_id, limit, before_id)
    page["chain_valid"] = await _store(request).verify_audit_chain(principal.tenant_id)
    return _json_object(page)


@router.get("/governance/audit/export")
async def export_audit(
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> Response:
    page = await _store(request).list_audit(principal.tenant_id, 100)
    stream = io.StringIO()
    fields = [
        "id",
        "created_at",
        "action",
        "actor",
        "resource_type",
        "resource_id",
        "previous_hash",
        "event_hash",
    ]
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(page["items"])
    return Response(
        stream.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=forgeagent-governance-audit.csv",
            "Cache-Control": "private, no-store",
        },
    )


def durable_report_response(content: bytes, report: dict[str, Any]) -> Response:
    if len(content) != report["size_bytes"] or sha256(content).hexdigest() != report["sha256"]:
        raise HTTPException(status_code=503, detail="Stored report integrity check failed")
    return Response(
        content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{report["filename"]}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-ForgeAgent-Report-Id": str(report["id"]),
            "X-ForgeAgent-Report-Version": str(report["version"]),
            "ETag": f'"{report["sha256"]}"',
        },
    )


@router.get("/reports/{report_id}/download")
async def download_report(
    report_id: str,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> Response:
    report = await _store(request).get_report(principal.tenant_id, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    try:
        content = _objects(request).read(str(report["object_key"]))
        response = durable_report_response(content, report)
        await _store(request).record_delivery(principal.tenant_id, report_id, principal.user_id)
        return response
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Stored report unavailable") from exc
