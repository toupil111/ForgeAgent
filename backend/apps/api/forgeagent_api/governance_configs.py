"""Workflow、Policy、Agent 治理绑定与配置审计 HTTP 边界。"""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from platform_services.configuration.governance_catalog import (
    builtin_policies,
    builtin_workflows,
)
from platform_services.configuration.governance_repository import (
    PostgresGovernanceConfigStore,
)
from pydantic import BaseModel, ConfigDict

from forgeagent_api.auth import Principal, require_csrf, require_role

router = APIRouter(prefix="/governance-configs", tags=["governance-configs"])


class CreateWorkflowVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter_key: Literal["manufacturing_approval_v1"]


class CreatePolicyVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_key: Literal["manufacturing_standard_v1", "manufacturing_admin_only_v1"]


class ReplaceGovernanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_version_id: UUID
    policy_version_id: UUID


def _store(request: Request) -> PostgresGovernanceConfigStore:
    return request.app.state.governance_config_store  # type: ignore[no-any-return]


@router.get("/catalog")
async def catalog(
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    _ = principal
    return {
        "workflows": [
            {
                "adapter_key": item.key,
                "name": item.name,
                "description": item.description,
                "definition": item.definition,
            }
            for item in builtin_workflows()
        ],
        "policies": [
            {
                "policy_key": item.key,
                "name": item.name,
                "description": item.description,
                "rules": item.rules,
            }
            for item in builtin_policies()
        ],
    }


@router.get("/workflow-versions")
async def list_workflows(
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    return {"items": await _store(request).list_workflows(principal.tenant_id)}


@router.post("/workflow-versions", status_code=201)
async def create_workflow(
    body: CreateWorkflowVersionRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).create_workflow(principal.tenant_id, body.adapter_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Workflow version") from exc


@router.post("/workflow-versions/{version_id}/publish")
async def publish_workflow(
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).publish_workflow(
            str(version_id), principal.tenant_id, principal.user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Workflow version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Workflow version cannot be published") from exc


@router.post("/workflow-versions/{version_id}/disable")
async def disable_workflow(
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).disable_workflow(
            str(version_id), principal.tenant_id, principal.user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Workflow version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Workflow version cannot be disabled") from exc


@router.get("/policy-versions")
async def list_policies(
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    return {"items": await _store(request).list_policies(principal.tenant_id)}


@router.post("/policy-versions", status_code=201)
async def create_policy(
    body: CreatePolicyVersionRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).create_policy(principal.tenant_id, body.policy_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Policy version") from exc


@router.post("/policy-versions/{version_id}/publish")
async def publish_policy(
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).publish_policy(
            str(version_id), principal.tenant_id, principal.user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Policy version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Policy version cannot be published") from exc


@router.post("/policy-versions/{version_id}/disable")
async def disable_policy(
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).disable_policy(
            str(version_id), principal.tenant_id, principal.user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Policy version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Policy version cannot be disabled") from exc


@router.put("/agents/{agent_id}/versions/{version_id}")
async def replace_governance(
    agent_id: UUID,
    version_id: UUID,
    body: ReplaceGovernanceRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).replace_agent_governance(
            str(agent_id),
            str(version_id),
            principal.tenant_id,
            str(body.workflow_version_id),
            str(body.policy_version_id),
            principal.user_id,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=404, detail="Agent or governance version not found"
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Agent governance cannot be replaced") from exc


@router.get("/audit")
async def list_audit(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    return {"items": await _store(request).list_audit(principal.tenant_id, limit)}
