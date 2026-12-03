"""租户内只读 Tool 版本配置；适配器实现及参数 Schema 均由服务端提供。"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from platform_services.configuration.tool_catalog import builtin_adapters
from platform_services.configuration.tool_repository import PostgresToolConfigStore
from pydantic import BaseModel, ConfigDict, Field

from forgeagent_api.auth import Principal, current_principal, require_csrf, require_role

router = APIRouter(prefix="/tool-configs", tags=["tool-configs"])


class CreateToolVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter_key: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_]*$")
    timeout_seconds: float = Field(gt=0, le=60, allow_inf_nan=False)


def _store(request: Request) -> PostgresToolConfigStore:
    return request.app.state.tool_config_store  # type: ignore[no-any-return]


@router.get("/adapters")
async def list_adapters(
    principal: Principal = Depends(current_principal),
) -> dict[str, object]:
    """列出服务端实现的只读适配器；不返回可执行位置或凭据。"""
    _ = principal
    return {
        "items": [
            {
                "adapter_key": item.key,
                "description": item.description,
                "arguments_schema": item.arguments_schema,
                "default_timeout_seconds": item.default_timeout_seconds,
                "max_timeout_seconds": item.max_timeout_seconds,
                "access_scope": "tenant_agent_version",
                "read_only": True,
            }
            for item in builtin_adapters()
        ]
    }


@router.get("/versions")
async def list_tool_versions(
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    """版本配置按当前管理员所属租户过滤。"""
    return {"items": await _store(request).list_versions(principal.tenant_id)}


@router.get("/versions/{version_id}")
async def get_tool_version(
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    result = await _store(request).get_version(str(version_id), principal.tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Tool version not found")
    return result


@router.post("/versions", status_code=201)
async def create_tool_version(
    body: CreateToolVersionRequest,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    """仅选择已编译的只读适配器；Schema 由服务端生成。"""
    require_csrf(request, principal)
    try:
        return await _store(request).create_version(
            principal.tenant_id, body.adapter_key, body.timeout_seconds
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Tool version") from exc


@router.post("/versions/{version_id}/publish")
async def publish_tool_version(
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).publish_version(str(version_id), principal.tenant_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Tool version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Tool version cannot be published") from exc


@router.post("/versions/{version_id}/disable")
async def disable_tool_version(
    version_id: UUID,
    request: Request,
    principal: Principal = Depends(require_role("admin")),
) -> dict[str, object]:
    require_csrf(request, principal)
    try:
        return await _store(request).disable_version(str(version_id), principal.tenant_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Tool version not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Tool version cannot be disabled") from exc
