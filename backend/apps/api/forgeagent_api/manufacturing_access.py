"""制造数据目录与用户范围授权 HTTP 边界。"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from platform_services.identity.models import Principal, Role
from platform_services.manufacturing_access.repository import (
    ManufacturingGrantInput,
    PostgresManufacturingAccessStore,
)
from pydantic import BaseModel, ConfigDict, Field

from forgeagent_api.auth import current_principal, require_csrf, require_role

router = APIRouter(prefix="/manufacturing/access", tags=["manufacturing-access"])


class FactoryResponse(BaseModel):
    id: str
    code: str
    name: str


class LineResponse(BaseModel):
    id: str
    code: str
    name: str
    factory_id: str
    factory_code: str


class TenantUserResponse(BaseModel):
    id: str
    email: str
    role: Role
    active: bool


class ManufacturingCatalogResponse(BaseModel):
    factories: list[FactoryResponse]
    lines: list[LineResponse]
    users: list[TenantUserResponse]


class GrantResponse(BaseModel):
    factory_id: str
    line_id: str
    valid_from: date
    valid_to: date


class ScopeResponse(BaseModel):
    tenant_id: str
    user_id: str
    grants: list[GrantResponse]


class GrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_id: str = Field(min_length=1, max_length=200)
    valid_from: date
    valid_to: date


class ReplaceGrantsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grants: list[GrantRequest] = Field(max_length=100)


def _store(request: Request) -> PostgresManufacturingAccessStore:
    return request.app.state.manufacturing_access_store  # type: ignore[no-any-return]


def _response(scope: object) -> ScopeResponse:
    # Store 只返回领域值对象；HTTP 不暴露授权表 ID 或内部来源字段。
    from domain_services.manufacturing.access import ManufacturingDataScope

    if not isinstance(scope, ManufacturingDataScope):
        raise TypeError("Manufacturing scope store returned an invalid value")
    return ScopeResponse(
        tenant_id=scope.tenant_id,
        user_id=scope.user_id,
        grants=[
            GrantResponse(
                factory_id=grant.factory_id,
                line_id=grant.line_id,
                valid_from=grant.valid_from,
                valid_to=grant.valid_to,
            )
            for grant in scope.grants
        ],
    )


@router.get("/catalog", response_model=ManufacturingCatalogResponse)
async def catalog(
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> ManufacturingCatalogResponse:
    return ManufacturingCatalogResponse.model_validate(
        await _store(request).list_catalog(principal.tenant_id)
    )


@router.get("/me", response_model=ScopeResponse)
async def my_scope(
    request: Request,
    principal: Principal = Depends(current_principal),
) -> ScopeResponse:
    return _response(await _store(request).load_scope(principal.tenant_id, principal.user_id))


@router.get("/users/{user_id}", response_model=ScopeResponse)
async def user_scope(
    user_id: str,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> ScopeResponse:
    try:
        scope = await _store(request).load_scope(principal.tenant_id, user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="User not found") from exc
    return _response(scope)


@router.put("/users/{user_id}", response_model=ScopeResponse)
async def replace_user_scope(
    user_id: str,
    body: ReplaceGrantsRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> ScopeResponse:
    require_csrf(request, principal)
    try:
        scope = await _store(request).replace_user_grants(
            principal.tenant_id,
            user_id,
            tuple(
                ManufacturingGrantInput(item.line_id, item.valid_from, item.valid_to)
                for item in body.grants
            ),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="User or line not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _response(scope)
