"""Tenant administrator controls local account lifecycle and session revocation."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from platform_services.identity.models import Principal, Role
from platform_services.identity.repository import PostgresIdentityStore
from pydantic import BaseModel, ConfigDict

from forgeagent_api.auth import require_csrf, require_role

router = APIRouter(prefix="/identity/users", tags=["identity"])


class UserResponse(BaseModel):
    id: str
    email: str
    role: Role
    active: bool
    auth_source: str
    last_identity_sync_at: datetime | None
    created_at: datetime


class UpdateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role
    active: bool


def _store(request: Request) -> PostgresIdentityStore:
    return request.app.state.identity_store  # type: ignore[no-any-return]


@router.get("", response_model=list[UserResponse])
async def list_users(
    request: Request, principal: Principal = Depends(require_role("admin"))
) -> list[UserResponse]:
    return [
        UserResponse.model_validate(item)
        for item in await _store(request).list_users(principal.tenant_id)
    ]


@router.patch("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    body: UpdateUserRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> UserResponse:
    require_csrf(request, principal)
    try:
        updated = await _store(request).update_user(
            principal.tenant_id,
            user_id,
            role=body.role,
            active=body.active,
            actor=principal.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="User not found")
    return UserResponse.model_validate(updated)
